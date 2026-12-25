"""Offline tests for wallets.py on real answers saved on 22.12.2026 (fixtures/wallets-20261222.json).
    python3 test_wallets.py
The fake RPC answers only the exact requests that were recorded, so a wrongly encoded call fails here too.
"""
import base64
import contextlib
import copy
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import classify
import scval
import wallets

FIX = json.loads((Path(__file__).resolve().parent / "fixtures" / "wallets-20261222.json").read_text())
MAIN, TEST = "stellar:pubnet", "stellar:testnet"
PASSKEY, THRESHOLD, SAC, AGENT = (FIX["wallets"][k][1] for k in ("passkey", "threshold", "sac", "agent"))
SELLER = "GCKTH26VNR4H4WLCXS5DX6563XRQQXWP5QKQWFD6CHOGTZJ2N5GKBU2L"
USDC = wallets.USDC[MAIN]


def fake(method, params):
    assert method == "simulateTransaction", method
    return FIX["rpc"][params["transaction"]]


def pay(tx, payer, payee=SELLER, amount=80_000):
    return classify.Payment(network=MAIN, tx=tx, payer=payer, payee=payee, amount=amount, facilitator="GA5SX")


LIMIT = {"units": 50_000_000, "period_ledgers": 120_960, "spent_units": 14_314_710}


def rule(rid=0, covers=("Default",), kinds=(), valid_until=None):
    return {"id": rid, "name": "r", "covers": list(covers), "signers": ["External"], "valid_until": valid_until,
            "policies": [dict({"address": "C", "kind": k}, **({"limit": LIMIT} if k == "spending_limit" else {}))
                         for k in kinds]}


class RealWallets(unittest.TestCase):
    def test_passkey_wallet_without_policy(self):
        w = wallets.inspect(MAIN, PASSKEY, fake)
        self.assertEqual((w["status"], w["address"]), ("no_policy", PASSKEY))
        self.assertEqual(w["rules"], [{"id": 0, "name": "multisig", "covers": ["Default"], "signers": ["External"],
                                       "policies": [], "valid_until": None}])
        self.assertNotIn("why", w)
        self.assertGreater(w["ledger"], 66_000_000)

    def test_threshold_is_not_a_limit(self):
        w = wallets.inspect(MAIN, THRESHOLD, fake)
        self.assertEqual(w["status"], "threshold")
        self.assertEqual([p["kind"] for p in w["rules"][0]["policies"]], ["threshold"])

    def test_agent_wallet_owner_rule_is_the_weakest(self):
        w = wallets.inspect(TEST, AGENT, fake)
        self.assertEqual([r["id"] for r in w["rules"]], [0, 1, 2, 3])
        self.assertEqual([r["name"] for r in w["rules"]], ["admin", "daily-spend", "co-sign", "contacts"])
        self.assertEqual([wallets.rule_kind(r) for r in w["rules"]],
                         ["no_policy", "spending_limit", "other", "other"])
        self.assertEqual(w["status"], "no_policy")
        self.assertEqual(wallets.used_kind(w, [1]), "spending_limit")
        limits = [(r["name"], p["limit"]) for r in w["rules"] for p in r["policies"] if "limit" in p]
        self.assertEqual(limits, [("daily-spend", {"units": 800_000_000, "period_ledgers": 17_048,
                                                   "spent_units": 350_000_000})])

    def test_not_a_smart_account(self):
        w = wallets.inspect(MAIN, SAC, fake)
        self.assertEqual((w["status"], w["rules"]), ("not_readable", []))
        self.assertIn("HostError", w["why"])

    def test_rule_signed_in_a_real_payment(self):
        self.assertEqual(wallets.rules_used(FIX["envelope"]), [0])


class Rules(unittest.TestCase):
    def one(self, *rules, ledger=100, net=MAIN):
        return wallets.status(net, list(rules), ledger)

    def test_weakest_rule_decides(self):
        self.assertEqual(self.one(rule(kinds=["spending_limit"])), "spending_limit")
        self.assertEqual(self.one(rule(kinds=["spending_limit"]), rule(1, kinds=["threshold"])), "threshold")
        self.assertEqual(self.one(rule(kinds=["spending_limit"]), rule(1, kinds=["recipients"])), "recipients")
        self.assertEqual(self.one(rule(kinds=["recipients"]), rule(1, kinds=["other"])), "other")
        self.assertEqual(self.one(rule(kinds=["threshold"]), rule(1)), "no_policy")

    def test_strongest_policy_of_a_rule(self):
        self.assertEqual(self.one(rule(kinds=["threshold", "spending_limit", "other"])), "spending_limit")

    def test_only_rules_that_cover_usdc(self):
        self.assertEqual(self.one(rule(covers=["CallContract", USDC], kinds=["spending_limit"])), "spending_limit")
        self.assertEqual(self.one(rule(covers=["CallContract", "COTHER"])), "no_rule")
        self.assertEqual(self.one(rule(covers=["CreateContract", "ab"])), "no_rule")
        self.assertEqual(self.one(rule(covers=["CallContract", USDC]), net=TEST), "no_rule")  # mainnet USDC on testnet

    def test_expired(self):
        self.assertEqual(self.one(rule(valid_until=100)), "no_policy")  # last ledger it is valid in
        self.assertEqual(self.one(rule(valid_until=99)), "no_rule")
        self.assertEqual(self.one(rule(valid_until=99), rule(1, kinds=["spending_limit"])), "spending_limit")
        self.assertEqual(self.one(), "no_rule")

    def test_unread_rules_never_get_a_status(self):
        self.assertEqual(wallets.status(MAIN, [rule(kinds=["spending_limit"])], 100, "found 1 of 2 rules"), "not_readable")


class ReadRules(unittest.TestCase):
    def sim(self, count, ids):
        def simulate(network, contract, function, args=(), rpc=None):
            asked.append(args)
            if function == "get_context_rules_count":
                return count, 7
            if args[0] not in ids:
                raise wallets.SimError("HostError: Error(Contract, #3000)\n\nEvent log")
            return {"id": args[0], "name": "x", "context_type": ["Default"], "signers": [["Delegated", "G"]],
                    "policies": [], "valid_until": None}, 8
        asked = []
        return mock.patch.object(wallets, "simulate", simulate), asked

    def test_gaps_left_by_removed_rules(self):
        patch, asked = self.sim(2, {0, 5})
        with patch:
            rules, ledger, why = wallets.read_rules(MAIN, PASSKEY)
        self.assertEqual(([r["id"] for r in rules], ledger, why), ([0, 5], 8, None))
        self.assertEqual(len(asked), 7)  # the count, then ids 0..5 and no further

    def test_missing_rule_is_said(self):
        patch, asked = self.sim(2, {0})
        with patch:
            w = wallets.inspect(MAIN, PASSKEY)
        self.assertEqual((w["status"], w["why"]), ("not_readable", "found 1 of 2 rules"))
        self.assertEqual(len(asked), 1 + wallets.MAX_IDS)

    def test_other_error_is_said(self):
        def simulate(network, contract, function, args=(), rpc=None):
            if function == "get_context_rules_count":
                return 1, 7
            raise wallets.SimError("HostError: Error(Budget, ExceededLimit)\n\nEvent log")
        with mock.patch.object(wallets, "simulate", simulate):
            w = wallets.inspect(MAIN, PASSKEY)
        self.assertEqual((w["status"], w["why"]), ("not_readable", "HostError: Error(Budget, ExceededLimit)"))

    def test_policy_kinds(self):
        asked = []

        def answers(getter):
            def simulate(network, contract, function, args=(), rpc=None):
                asked.append((contract, function, args))
                if function != getter:
                    raise wallets.SimError("no")
                return {"spending_limit": 5, "period_ledgers": 6, "cached_total_spent": 4, "spending_history": []}, 7
            return simulate
        for getter, kind in (("get_spending_limit_data", "spending_limit"), ("get_recipients", "recipients"),
                             ("get_threshold", "threshold"), ("nothing", "other")):
            with mock.patch.object(wallets, "simulate", answers(getter)):
                want = {"address": "CPOLICY", "kind": kind}
                if kind == "spending_limit":
                    want["limit"] = {"units": 5, "period_ledgers": 6, "spent_units": 4}
                self.assertEqual(wallets.policy_info(MAIN, PASSKEY, 3, "CPOLICY"), want)
        self.assertEqual(asked[0], ("CPOLICY", "get_spending_limit_data", (3, PASSKEY)))


class Envelope(unittest.TestCase):
    KEY = b"\0\0\0\x0f\0\0\0\x10context_rule_ids"

    def used(self, raw):
        import base64
        return wallets.rules_used(base64.b64encode(raw).decode())

    def test_list(self):
        two = b"\0\0\0\x10\0\0\0\x01\0\0\0\x02" + b"\0\0\0\x03\0\0\0\x01" + b"\0\0\0\x03\0\0\0\x04"
        self.assertEqual(self.used(b"junk" + self.KEY + two + b"tail"), [1, 4])
        self.assertIsNone(self.used(b"junk" + self.KEY + two + self.KEY + two))  # two signed lists: which one?
        self.assertIsNone(self.used(b"junk"))
        self.assertIsNone(self.used(self.KEY + b"\0\0\0\x03\0\0\0\x01"))         # not a list
        self.assertIsNone(self.used(self.KEY + b"\0\0\0\x63"))                   # unknown type
        self.assertIsNone(self.used(self.KEY + b"\0\0\0\x10\0\0\0\x01\0\0\0\x01\0\0\0\0\0\0\0\x01"))  # a bool

    def test_used_kind(self):
        w = {"rules": [rule(0), rule(2, kinds=["spending_limit"])]}
        self.assertEqual(wallets.used_kind(w, [2]), "spending_limit")
        self.assertEqual(wallets.used_kind(w, [0]), "no_policy")
        for ids in (None, [], [1], [0, 2]):  # unreadable, none, removed since, more than one context
            self.assertEqual(wallets.used_kind(w, ids), "unknown")

    def test_call_only_contracts(self):
        for bad in (SELLER, PASSKEY[:-1] + "A"):
            with self.assertRaises(ValueError):
                wallets.call_xdr(bad, "f")
        with self.assertRaises(ValueError):  # a muxed or pool address is neither an account nor a contract
            wallets.call_xdr(PASSKEY, "f", (scval.strkey(scval.V_POOL, bytes(32)),))

    def test_address_arguments(self):
        # the last 12 bytes are the empty auth list, ext and signature list
        raw = {a: scval.strkey_raw(a)[1] for a in (SELLER, PASSKEY)}
        self.assertEqual(base64.b64decode(wallets.call_xdr(PASSKEY, "f", (SELLER,)))[-56:-12],
                         b"\0\0\0\x12" + b"\0\0\0\0" + b"\0\0\0\0" + raw[SELLER])
        self.assertEqual(base64.b64decode(wallets.call_xdr(PASSKEY, "f", (PASSKEY,)))[-52:-12],
                         b"\0\0\0\x12" + b"\0\0\0\x01" + raw[PASSKEY])


class Summary(unittest.TestCase):
    ROWS = [pay("a:0:0", PASSKEY), pay("b:0:0", PASSKEY, amount=20_000), pay("c:0:0", THRESHOLD)]
    NOISE = [pay("d:0:0", SELLER.replace("GCK", "GDK")), pay("e:0:0", PASSKEY, PASSKEY), pay("f:0:0", PASSKEY, amount=5),
             pay("g:0:0", PASSKEY, "GNOTLISTED")]

    def test_contract_payers(self):
        got = wallets.contract_payers(self.ROWS + self.NOISE + self.ROWS, {SELLER, PASSKEY})
        self.assertEqual({k: [p.tx for p in v] for k, v in got.items()},
                         {PASSKEY: ["a:0:0", "b:0:0"], THRESHOLD: ["c:0:0"]})

    def test_summary(self):
        asked = []

        def envelope(tx):
            asked.append(tx)
            return FIX["envelope"] if tx != "b" else "AAAA"
        s = wallets.summarize(MAIN, wallets.contract_payers(self.ROWS, {SELLER}), fake, envelope)
        self.assertEqual((s["contract_payers"], s["payments"]), (2, 3))
        self.assertEqual(s["by_status"]["no_policy"], {"wallets": 1, "payments": 2, "units": "0.0100000"})
        self.assertEqual(s["by_status"]["threshold"], {"wallets": 1, "payments": 1, "units": "0.0080000"})
        self.assertEqual(set(s["by_status"]), set(wallets.STATUSES))
        self.assertEqual({k: v for k, v in s["payments_by_rule_used"].items() if v},
                         {"no_policy": 1, "unknown": 1, "threshold": 1})
        self.assertEqual([(w["address"], w["payments"], w["units"]) for w in s["wallets"]],
                         [(PASSKEY, 2, "0.0100000"), (THRESHOLD, 1, "0.0080000")])
        self.assertEqual(asked, ["a", "b", "c"])


class Recent(unittest.TestCase):
    def test_counts(self):
        ev = copy.deepcopy(FIX["events"])
        four = sorted({e["contractId"] for e in ev})
        self.assertEqual(len(four), 4)  # old and new event shape, each with and without a policy
        other = dict(ev[0], contractId=AGENT, value=scval_map({"name": "x", "context_type": "y"}))  # another shape
        broken = dict(ev[0], contractId=AGENT, value="AAAAYw==")
        topics = []

        def scan(topic):
            topics.append(topic)
            return ev + [ev[0], other, broken], 5, 9
        found = {four[0]: ("no_policy", [rule(), rule(1, kinds=["other", "spending_limit"]), rule(2, kinds=["spending_limit"])]),
                 four[1]: ("threshold", [rule(kinds=["threshold"])]), four[2]: ("no_policy", [rule()]),
                 four[3]: ("not_readable", [rule()])}

        def inspect(network, addr, rpc=None):
            return dict(zip(("status", "rules"), found[addr]), address=addr)
        with mock.patch.object(wallets, "inspect", inspect):
            r = wallets.recent(MAIN, scan=scan)
        self.assertEqual(topics, ["context_rule_added"])
        self.assertEqual((r["ledgers"], r["accounts"]), ([5, 9], 4))
        self.assertEqual({k: v for k, v in r["by_status"].items() if v},
                         {"no_policy": 2, "threshold": 1, "not_readable": 1})
        # the owner rule of the first wallet has no limit, its agent rule has one
        self.assertEqual((r["policy_on_some_rule"], r["limit_on_some_rule"]), (2, 1))
        self.assertEqual(r["limits"], [dict(address=four[0], rule=i, name="r", covers=["Default"], **LIMIT) for i in (1, 2)])


def scval_map(d):
    import base64
    import struct

    def sym(t, s):
        return struct.pack(">II", t, len(s)) + s.encode() + b"\0" * (-len(s) % 4)
    raw = struct.pack(">III", 17, 1, len(d)) + b"".join(sym(15, k) + sym(14, v) for k, v in d.items())
    return base64.b64encode(raw).decode()


class Main(unittest.TestCase):
    def run_cli(self, *args, rpc=fake):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(wallets.mpp, "rpc_call", lambda url, m, p: rpc(m, p)), \
                mock.patch.object(wallets, "tx_envelope", lambda net, h: FIX["envelope"]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = wallets.main(["--network", MAIN, *args])
        return rc, out.getvalue(), err.getvalue()

    def files(self, td):
        d = os.path.join(td, "stellar-pubnet")
        os.makedirs(d)
        with open(os.path.join(d, "payments.jsonl"), "w") as f:
            f.write(json.dumps(dict(vars(pay("a:0:0", PASSKEY)), at="2026-12-21T09:29:40Z")) + "\n")
        listed = os.path.join(td, "listed.txt")
        with open(listed, "w") as f:
            f.write(SELLER + "  # seller\n")
        return ["--data", td, "--listed", listed, "--out", os.path.join(td, "o.json")]

    def test_address(self):
        rc, out, err = self.run_cli("--address", PASSKEY)
        self.assertEqual((rc, err, json.loads(out)["status"]), (0, "", "no_policy"))

    def test_history(self):
        with tempfile.TemporaryDirectory() as td:
            args = self.files(td)
            rc, out, err = self.run_cli(*args)
            with open(args[-1]) as f:
                saved = json.load(f)
        self.assertEqual((rc, err, saved), (0, "", json.loads(out)))
        self.assertEqual((saved["contract_payers"], saved["payments_by_rule_used"]["no_policy"]), (1, 1))
        self.assertNotIn("recent", saved)

    def test_recent_flag(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(wallets, "recent", lambda net: {"accounts": 272}):
            rc, out, _ = self.run_cli(*self.files(td), "--recent")
        self.assertEqual((rc, json.loads(out)["recent"]), (0, {"accounts": 272}))

    def test_rpc_down(self):
        def down(method, params):
            raise OSError("timed out")
        with tempfile.TemporaryDirectory() as td:
            args = self.files(td)
            rc, out, err = self.run_cli(*args, rpc=down)
            self.assertFalse(os.path.exists(args[-1]))
        self.assertEqual((rc, out), (3, ""))
        self.assertIn("timed out", json.loads(err)["error"])


if __name__ == "__main__":
    unittest.main()
