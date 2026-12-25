"""Offline tests for onchain.py: seller checks turned into the registry contract's records.
    python3 test_onchain.py
"""
import contextlib
import io
import json
import os
import re
import tempfile
import threading
import time
import unittest

import classify
import onchain
import seller

NET = "stellar:pubnet"
HERE = os.path.dirname(os.path.abspath(__file__))
S1 = "GDNJXCKW7ZM7GEEVP674TWPU26YJNBQ2FI4ZIPRKTPTNUEJMDHFJWWRL"
S2 = "GBIX2M7HNL2G2VYU5KZ446OSN55ZWHS3WBEUP4JTLS6R34VXIGTDOAFI"
FAC = "GA5SXMFJTUPTZRIEKM6XZLCYOZRMUEE6KGAHL3GXDBG64DYOUIWYIF3M"


def result(address, not_linked=(4, 2), linked=(3, 1), not_known=(2, 2)):
    """What seller.check() returns, cut to the fields a record needs; each part is (payments, payers)."""
    parts = {"not_linked": not_linked, "linked": linked, "not_known": not_known}
    return {"seller": address, "settled": sum(p for p, _ in parts.values()),
            **{k: {"payments": p, "usdc": "0", "payers": n} for k, (p, n) in parts.items()}}


class Clock:
    """Each call is a second later."""

    def __init__(self, start):
        self.t = start

    def __call__(self):
        self.t += 1
        return self.t + 0.9


def run(listed, check, *args, now=lambda: 1000.9):
    """main() on a list file; returns (exit code, records written or None, stdout, stderr)."""
    with tempfile.TemporaryDirectory() as td:
        path, out = os.path.join(td, "listed.txt"), os.path.join(td, "checks.json")
        with open(path, "w") as f:
            f.write(listed)
        so, se = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(so), contextlib.redirect_stderr(se):
            try:
                rc = onchain.main(["--network", NET, "--listed", path, "--out", out, *args], check, now)
            except SystemExit as e:
                rc = e.code
        written = None
        if os.path.exists(out):
            with open(out) as f:
                written = json.load(f)
        return rc, written, so.getvalue(), se.getvalue()


class Record(unittest.TestCase):
    def test_every_field_from_its_own_part(self):
        self.assertEqual(onchain.record(result(S1), 77), {
            "seller": S1, "settled": 9, "independent": 4, "linked": 3, "not_known": 2, "independent_payers": 2,
            "checked_at": 77})

    def test_fields_are_the_contracts_fields(self):
        with open(os.path.join(HERE, "contracts", "seller-check", "src", "lib.rs")) as f:
            struct = f.read().split("pub struct SellerCheck {")[1].split("}")[0]
        fields = re.findall(r"^\s*pub (\w+):", struct, re.M)
        self.assertEqual(len(fields), 7)
        self.assertEqual(sorted(onchain.record(result(S1), 1)), sorted(fields))

    def test_batch_limit_is_the_contracts_limit(self):
        with open(os.path.join(HERE, "contracts", "seller-registry", "src", "lib.rs")) as f:
            self.assertEqual(re.search(r"MAX_BATCH: u32 = (\d+);", f.read()).group(1), str(onchain.MAX_BATCH))

    def test_a_real_seller_report_passes_the_contracts_count_rule(self):
        # the rule in seller-registry `validate`, on rows a real report() is built from
        rows = [(FAC, "GPAYER1", 10_000, "2026-12-01T00:00:00Z", "a"), (FAC, "GPAYER1", 10_000, "2026-12-02T00:00:00Z", "b"),
                (FAC, "GPAYER2", 10_000, "2026-12-03T00:00:00Z", "c"), (FAC, "CWALLET", 10_000, "2026-12-04T00:00:00Z", "d")]
        creators = {S1: "GX", "GPAYER1": "GY", "GPAYER2": S1, "CWALLET": None}
        r = onchain.record(seller.report(S1, rows, creators, {FAC}), 1)
        self.assertEqual((r["settled"], r["independent"], r["linked"], r["not_known"], r["independent_payers"]),
                         (4, 2, 1, 1, 1))
        self.assertEqual(r["independent"] + r["linked"] + r["not_known"], r["settled"])
        self.assertTrue(all(isinstance(v, int) for k, v in r.items() if k != "seller"))


class CheckAll(unittest.TestCase):
    def test_failed_sellers_are_named_and_left_out(self):
        def check(network, address, max_pages):
            if address == S1:
                raise OSError("down")
            return result(address)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            records, failed = onchain.check_all(NET, [S1, S2], 3, check, lambda: 5)
        self.assertEqual([r["seller"] for r in records], [S2])
        self.assertEqual(failed, [S1])
        self.assertEqual(err.getvalue(), f"{S1}: OSError\n")

    def test_time_is_when_the_check_began(self):
        # a payment made while the check runs may be missing from it, so the record must not claim a later time
        clock = Clock(100)

        def check(network, address, max_pages):
            clock(), clock()
            return result(address)
        records, _ = onchain.check_all(NET, [S1], 3, check, clock)
        self.assertEqual(records[0]["checked_at"], 101)

    def test_no_more_than_four_at_once(self):
        lock, running, peak = threading.Lock(), [0], [0]

        def check(network, address, max_pages):
            with lock:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
            time.sleep(0.05)
            with lock:
                running[0] -= 1
            return result(address)
        records, _ = onchain.check_all(NET, [f"G{i}" for i in range(12)], 3, check, lambda: 5)
        self.assertEqual([r["seller"] for r in records], [f"G{i}" for i in range(12)])  # in the order asked
        self.assertEqual(peak[0], 4)


class Main(unittest.TestCase):
    def test_list_file_comments_blanks_and_repeats(self):
        asked = []

        def check(network, address, max_pages):
            asked.append((network, address, max_pages))
            return result(address)
        rc, written, out, _ = run(f"# header\n{S1}\n\n#   https://x.example\n{S2}  # note\n{S1}\n", check,
                                  "--max-pages", "7")
        self.assertEqual(rc, 0)
        self.assertEqual(sorted(asked), [(NET, S2, 7), (NET, S1, 7)])
        self.assertEqual([r["seller"] for r in written], [S2, S1])
        self.assertEqual({r["checked_at"] for r in written}, {1000})
        self.assertEqual(json.loads(out), {"written": 2, "failed": []})

    def test_some_failed_the_rest_is_written(self):
        def check(network, address, max_pages):
            if address == S2:
                raise ValueError("bad page")
            return result(address)
        rc, written, out, err = run(f"{S1}\n{S2}\n", check)
        self.assertEqual((rc, [r["seller"] for r in written]), (5, [S1]))
        self.assertEqual(json.loads(out), {"written": 1, "failed": [S2]})
        self.assertIn(S2, err)

    def test_none_read_nothing_written(self):
        def check(network, address, max_pages):
            raise OSError("down")
        rc, written, out, _ = run(f"{S1}\n{S2}\n", check)
        self.assertEqual((rc, written, out), (3, None, ""))

    def test_one_call_takes_twenty(self):
        ok = "".join(f"G{i:02}\n" for i in range(onchain.MAX_BATCH))
        rc, written, _, _ = run(ok, lambda n, a, p: result(a))
        self.assertEqual((rc, len(written)), (0, onchain.MAX_BATCH))
        asked = []
        rc, written, _, err = run(ok + "G99\n", lambda n, a, p: asked.append(a) or result(a))
        self.assertEqual((rc, written, asked), (2, None, []))
        self.assertIn("21 sellers", err)

    def test_the_shipped_list_fits_one_call(self):
        with open(os.path.join(HERE, "listed", "listed-stellar-pubnet.txt")) as f:
            listed = f.read()
        rc, written, _, _ = run(listed, lambda n, a, p: result(a))
        self.assertEqual(rc, 0)
        self.assertGreaterEqual(len(written), 10)
        self.assertIn(NET, classify.NETWORKS)


if __name__ == "__main__":
    unittest.main()
