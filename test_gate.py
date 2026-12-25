"""Offline tests for gate.py on answers the testnet contracts really gave (saved 25.12.2026) and on made-up ones.
    python3 test_gate.py
"""
import contextlib
import io
import json
import os
import re
import unittest

import gate

HERE = os.path.dirname(os.path.abspath(__file__))
GOOD = "GBIX2M7HNL2G2VYU5KZ446OSN55ZWHS3WBEUP4JTLS6R34VXIGTDOAFI"
LINKED = "GDNJXCKW7ZM7GEEVP674TWPU26YJNBQ2FI4ZIPRKTPTNUEJMDHFJWWRL"
UNKNOWN = "GDK3AVW3YE6UL3J4WLNKBMP65KSY32YPUKIOC6PXW65XJ3LEG3YIDXXB"
with open(os.path.join(HERE, "fixtures", "testnet-gate.json")) as _f:
    SAVED = json.load(_f)  # {request transaction: RPC result}


def saved(method, params):
    assert method == "simulateTransaction"
    return SAVED[params["transaction"]]


def would_pay_says(error):
    """The saved answers for GOOD, but `would_pay` (the only call after get_check) fails with `error`."""
    calls = []

    def rpc(method, params):
        calls.append(method)
        return saved(method, params) if len(calls) < 3 else {"error": error}
    return rpc


def run(seller, rpc=saved):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = gate.main(["--seller", seller], rpc)
    return rc, json.loads(out.getvalue()) if out.getvalue() else None, err.getvalue()


class SavedAnswers(unittest.TestCase):
    def test_seller_paid_by_strangers(self):
        rc, g, _ = run(GOOD)
        self.assertEqual(rc, 0)
        self.assertEqual((g["seller"], g["pay"], g["code"], g["reason"]), (GOOD, True, None, None))
        self.assertEqual((g["min_independent_payers"], g["max_age_secs"]), (2, 7 * 86400))
        self.assertEqual(g["check"]["seller"], GOOD)
        self.assertGreaterEqual(g["check"]["independent_payers"], 2)

    def test_seller_that_pays_itself(self):
        rc, g, _ = run(LINKED)
        self.assertEqual((rc, g["pay"], g["code"], g["reason"]), (4, False, 4, "TooFewIndependentPayers"))
        self.assertEqual((g["check"]["settled"], g["check"]["linked"], g["check"]["independent_payers"]), (101, 101, 0))

    def test_seller_never_checked(self):
        rc, g, _ = run(UNKNOWN)
        self.assertEqual((rc, g["pay"], g["code"], g["reason"], g["check"]), (4, False, 2, "SellerNotChecked", None))


class OtherAnswers(unittest.TestCase):
    def test_too_old(self):
        rc, g, _ = run(GOOD, would_pay_says("HostError: Error(Contract, #3)\n\nEvent log: ..."))
        self.assertEqual((rc, g["code"], g["reason"]), (4, 3, "CheckTooOld"))

    def test_an_error_that_is_no_refusal_is_no_answer(self):
        # 5 = the policy is not installed on this rule; the other two are not contract errors at all
        for error in ("HostError: Error(Contract, #5)", "HostError: Error(Storage, MissingValue)", "down"):
            rc, g, err = run(GOOD, would_pay_says(error))
            self.assertEqual((rc, g), (3, None), error)
            self.assertIn("SimError", err)

    def test_registry_changed(self):
        # the policy's settings name the registry: an answer about another one must not be shown as ours
        real, gate.REGISTRY = gate.REGISTRY, gate.WALLET
        try:
            rc, g, err = run(GOOD)
        finally:
            gate.REGISTRY = real
        self.assertEqual((rc, g), (3, None))
        self.assertIn("another registry", err)

    def test_rpc_down(self):
        def rpc(method, params):
            raise OSError("down")
        rc, g, err = run(GOOD, rpc)
        self.assertEqual((rc, g), (3, None))
        self.assertIn("OSError", err)

    def test_bad_addresses_ask_nobody(self):
        def rpc(method, params):
            raise AssertionError("asked")
        for bad in ("", "GDNJ", GOOD[:-1] + "A", "M" + GOOD[1:], "S" + GOOD[1:]):
            self.assertEqual(run(bad, rpc)[0], 2, bad)
        self.assertEqual(run(gate.WALLET, rpc)[0], 3)  # a contract can be a payee too, so this one is asked


class SameAsTheContracts(unittest.TestCase):
    def test_codes(self):
        with open(os.path.join(HERE, "contracts", "seller-policy", "src", "lib.rs")) as f:
            enum = f.read().split("pub enum SellerPolicyError {")[1].split("\n}")[0]
        codes = {int(n): name for name, n in re.findall(r"^\s*(\w+) = (\d+),", enum, re.M)}
        self.assertEqual({c: codes[c] for c in gate.REASONS}, gate.REASONS)

    def test_ids_are_the_readme_ids(self):
        with open(os.path.join(HERE, "README.md")) as f:
            readme = f.read()
        for a in (gate.REGISTRY, gate.POLICY, gate.WALLET):
            self.assertIn(f"/testnet/contract/{a}", readme)


if __name__ == "__main__":
    unittest.main()
