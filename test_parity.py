"""The live page (docs/tracker.mjs) must report exactly what the Python CLI reports.

Runs classify.summarize, horizon.amount_units and horizon.payments_from_ops next to their JS ports through
parity_cli.mjs (needs `node` on PATH) on the same inputs and fails on any difference.
    python3 -m unittest test_parity
"""
import dataclasses
import glob
import json
import os
import random
import shutil
import subprocess
import unittest

import classify
import history
import horizon

HERE = os.path.dirname(os.path.abspath(__file__))
A = ["GAPAYERAAA", "GAPAYERBBB", "CSMARTCCC", "GPAYEEDDD", "GPAYEEEEE", "CSELLERFFF"]


def js(job):
    p = subprocess.run(["node", os.path.join(HERE, "parity_cli.mjs")], input=json.dumps(job), capture_output=True,
                       text=True, timeout=60, cwd=HERE)
    if p.returncode != 0:
        raise AssertionError(f"parity_cli failed: {p.stderr[-400:]}")
    return json.loads(p.stdout)


def py_summary(rows, listed, network, dust):
    try:
        s = classify.summarize(rows, listed, network, dust)
    except ValueError:
        return {"error": "ERR"}
    return {k: (str(v) if k.endswith("_volume") else v) for k, v in s.items()}


@unittest.skipUnless(shutil.which("node"), "node not installed")
class Parity(unittest.TestCase):
    def test_summarize_random(self):
        rng = random.Random(20261217)
        jobs, wants = [], []
        for case in range(40):
            network = rng.choice(classify.NETWORKS)
            rows = []
            for i in range(rng.randint(0, 25)):
                rows.append(classify.Payment(
                    network=network if rng.random() > 0.03 else ("stellar:testnet" if network == "stellar:pubnet"
                                                                 else "stellar:pubnet"),
                    tx=f"t{rng.randint(0, 30)}:{rng.randint(0, 1)}:0",
                    payer=rng.choice(A), payee=rng.choice(A),
                    amount=rng.choice([0, 1, 9_999, 10_000, 10_001, 250_000, 10**7, rng.randint(0, 10**12)])))
            listed = set(rng.sample(A, rng.randint(0, 3)))
            dust = rng.choice([0, 10_000, 100_000])
            wants.append(py_summary(rows, listed, network, dust))
            jobs.append({"op": "summarize", "rows": [dataclasses.asdict(r) for r in rows], "listed": sorted(listed),
                         "network": network, "dust": str(dust)})
        got = js({"op": "batch", "jobs": jobs})
        self.assertEqual(len(got), len(wants))
        for case, (g, w) in enumerate(zip(got, wants)):
            self.assertEqual(g, w, f"case {case}")

    def test_unknown_network_both_refuse(self):
        self.assertEqual(js({"op": "summarize", "rows": [], "listed": [], "network": "stellar:futurenet",
                             "dust": "10000"}), {"error": "ERR"})
        self.assertEqual(py_summary([], set(), "stellar:futurenet", 10_000), {"error": "ERR"})

    def test_default_dust_floor(self):
        rows = [classify.Payment("stellar:pubnet", f"d{i}", "GAPAYERAAA", "GPAYEEDDD", a)
                for i, a in enumerate([9_999, 10_000, 50_000])]
        want = py_summary(rows, set(), "stellar:pubnet", classify.DUST_FLOOR)
        got = js({"op": "summarize", "rows": [dataclasses.asdict(r) for r in rows], "listed": [],
                  "network": "stellar:pubnet"})
        self.assertEqual(got, want)

    def test_fmt_amount(self):
        units = [0, 1, 9, 10_000, 10**7, 10**7 + 1, 1_554_732, -2 * 10**7, -1, 123_456_789_123_456_7]
        self.assertEqual(js({"op": "fmt", "units": [str(u) for u in units]}), [classify.fmt_amount(u) for u in units])

    def test_synthetic_ops(self):
        def ch(frm, to, amt, code="USDC", kind="transfer", issuer=horizon.ISSUERS[("stellar:pubnet", "USDC")]):
            return {"type": kind, "from": frm, "to": to, "amount": amt, "asset_code": code, "asset_issuer": issuer}
        ops = [
            {"type": "invoke_host_function", "transaction_successful": True, "source_account": "GFACIL",
             "asset_balance_changes": [ch("GA", "GB", "0.0100000"), ch("GB", "GC", "1.5")]},
            {"type": "invoke_host_function", "transaction_successful": False, "source_account": "GFACIL",
             "asset_balance_changes": [ch("GA", "GD", "2")]},
            {"type": "payment", "transaction_successful": True, "asset_balance_changes": [ch("GA", "GE", "3")]},
            {"type": "invoke_host_function", "transaction_successful": True, "source_account": "GFACIL2",
             "asset_balance_changes": [ch("", "GF", "4", kind="mint"), ch("GA", "GG", "5", code="EURC"),
                                       ch("GH", "GI", "0.0000001"), ch("GA", "GJ", "7", issuer="GDFAKE")]},
            {"type": "invoke_host_function", "transaction_successful": True},
        ]
        want = [dict(dataclasses.asdict(r), amount=str(r.amount))
                for r in horizon.payments_from_ops("stellar:pubnet", "abc", ops)]
        self.assertEqual(len(want), 3)
        self.assertEqual(js({"op": "ops", "network": "stellar:pubnet", "tx": "abc", "ops": ops}), want)

    def test_listed_file(self):
        with open(os.path.join(HERE, "listed", "listed-stellar-pubnet.txt")) as f:
            text = f.read()
        want = sorted({x.strip() for x in text.splitlines() if x.strip() and not x.startswith("#")})  # as index.py
        self.assertTrue(want)
        self.assertEqual(js({"op": "listed", "text": text}), want)

    def test_months(self):
        with open(os.path.join(HERE, "data", "stellar-pubnet", "daily.json")) as f:
            real = json.load(f)
        # insertion order on purpose not sorted: December first
        synth = {"2026-12-01": {"x402": 1, "x402_volume": "1.5"}, "2026-11-30": {"x402": 2, "x402_volume": "0.0030000"},
                 "2026-11-02": {"x402": 0, "x402_volume": "0.0000000"}, "2026-12-31": {"x402": 4, "x402_volume": "0.0000001"}}
        for daily in (real, synth):
            want = [[m, c, str(v)] for m, c, v in history.months(daily)]
            self.assertTrue(want)
            self.assertEqual(js({"op": "months", "daily": daily}), want)

    def test_amount_text(self):
        texts = ["0.0100000", "1", "1.5", "0.0000001", "-2.0000000", "123456789.1234567", "0.00000001", "",
                 ".5", "1.", "abc", "1e3", "--1", " 1", "1,0", "99999999999999.9999999"]
        want = []
        for t in texts:
            try:
                want.append(str(horizon.amount_units(t)))
            except ValueError:
                want.append("ERR")
        self.assertEqual(js({"op": "amounts", "texts": texts}), want)

    def test_saved_horizon_answer(self):
        path = sorted(glob.glob(os.path.join(HERE, "fixtures", "testnet-ops-*.json")))[0]
        with open(path) as f:
            ops = json.load(f)  # the saved answer is the records list itself
        ops = ops["_embedded"]["records"] if isinstance(ops, dict) else ops
        tx = os.path.basename(path)[len("testnet-ops-"):-len(".json")]
        want = [dict(dataclasses.asdict(r), amount=str(r.amount))
                for r in horizon.payments_from_ops("stellar:testnet", tx, ops)]
        self.assertTrue(want, "fixture holds no transfer")
        self.assertEqual(js({"op": "ops", "network": "stellar:testnet", "tx": tx, "ops": ops}), want)


if __name__ == "__main__":
    unittest.main()
