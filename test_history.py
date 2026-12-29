"""Offline tests for history.py: a saved mainnet seller page (17.12.2026) and a fake Horizon for paging/resume.
    python3 test_history.py
"""
import copy
import glob
import json
import os
import shutil
import tempfile
import unittest

import feepayers
import history
import seller

HERE = os.path.dirname(os.path.abspath(__file__))
NET = "stellar:pubnet"
PAYEE = "GBIX2M7HNL2G2VYU5KZ446OSN55ZWHS3WBEUP4JTLS6R34VXIGTDOAFI"
FAC = history.FACILITATORS[NET]


def page():
    with open(os.path.join(HERE, "fixtures", f"pubnet-payee-ops-{PAYEE}.json")) as f:
        return json.load(f)["_embedded"]["records"]


class Rows(unittest.TestCase):
    def test_saved_page(self):
        rows = history.rows_from_payee_ops(NET, PAYEE, page(), FAC)
        # 15 operations: 4 account setup, 2 payments, 1 seller's own DEX swap, 8 relayed USDC payments
        self.assertEqual(len(rows), 8)
        self.assertEqual(sum(p.amount for p, _ in rows), 140_000)  # 0.001*2 + 0.002*6 USDC
        self.assertTrue(all(p.payee == PAYEE and p.facilitator in FAC for p, _ in rows))
        relayed = [r for r in page() if r["type"] == "invoke_host_function" and r["transaction"]["fee_account"] in FAC]
        self.assertEqual([at for _, at in rows], [r["created_at"] for r in relayed])
        self.assertEqual(len({p.tx for p, _ in rows}), 8)

    def test_swap_paid_by_seller_is_not_a_payment(self):
        recs = page()
        swap = [r for r in recs if r["type"] == "invoke_host_function" and r["transaction"]["fee_account"] == PAYEE]
        self.assertEqual(len(swap), 1)
        self.assertEqual(history.rows_from_payee_ops(NET, PAYEE, swap, FAC), [])
        # the swap carries one USDC transfer to the payee, so only the fee payer keeps it out
        self.assertEqual(len(history.rows_from_payee_ops(NET, PAYEE, swap, {PAYEE})), 1)

    def test_filters(self):
        base = [r for r in page() if r["type"] == "invoke_host_function" and r["transaction"]["fee_account"] in FAC][0]

        def one(mod):
            r = copy.deepcopy(base)
            mod(r)
            return history.rows_from_payee_ops(NET, PAYEE, [r], FAC)
        self.assertEqual(len(one(lambda r: None)), 1)
        self.assertEqual(one(lambda r: r.update(transaction_successful=False)), [])
        self.assertEqual(one(lambda r: r.update(type="payment")), [])
        self.assertEqual(one(lambda r: r["asset_balance_changes"][0].update(asset_issuer="GFAKEISSUER")), [])
        self.assertEqual(one(lambda r: r["asset_balance_changes"][0].update(asset_code="EURC")), [])
        self.assertEqual(one(lambda r: r["asset_balance_changes"][0].update(type="mint")), [])
        self.assertEqual(one(lambda r: r["asset_balance_changes"][0].update(to="GSOMEONEELSE")), [])
        payer = base["asset_balance_changes"][0]["from"]
        self.assertEqual(one(lambda r: r["transaction"].update(fee_account=payer)), [])  # the payer sent it himself
        self.assertEqual(one(lambda r: r["transaction"].update(fee_account=PAYEE)), [])  # the seller sent it
        self.assertEqual(one(lambda r: r.pop("transaction")), [])  # nobody named: not counted
        relay = one(lambda r: r["transaction"].update(fee_account="GSOMERELAY"))  # a relay nobody listed counts
        self.assertEqual([p.facilitator for p, _ in relay], ["GSOMERELAY"])

        def source_pays(r):  # no fee account named: the source account paid
            r["transaction"].pop("fee_account")
            r["transaction"]["source_account"] = payer
        self.assertEqual(one(source_pays), [])
        self.assertEqual(history.rows_from_payee_ops("stellar:testnet", PAYEE, [base], FAC), [])  # mainnet issuer

    def test_same_rule_as_the_seller_check(self):
        for fee in ("GFAC", "GRELAY", "GPAYER", "GSELLER", ""):
            for sender in ("GPAYER", "GFAC"):
                kind = feepayers.fee_kind(fee, sender, "GSELLER", {"GFAC"})
                self.assertEqual(history.third_party(fee, sender, "GSELLER", {"GFAC"}),
                                 bool(fee) and kind in seller.SETTLED, (fee, sender))

    def test_op_index_matches_index_py_keys(self):
        path = glob.glob(os.path.join(HERE, "fixtures", "testnet-ops-*.json"))[0]
        with open(path) as f:
            ops = json.load(f)
        for i, op in enumerate(ops):
            self.assertEqual(history.op_index(op["id"]), i)

    def test_daily(self):
        rows = history.rows_from_payee_ops(NET, PAYEE, page(), FAC)
        d = history.daily(list(reversed(rows)), {PAYEE}, NET)
        self.assertEqual(list(d), sorted({at[:10] for _, at in rows}))
        # the saved page covers one day, so also feed several days out of order
        p = rows[0][0]
        mixed = [(p, "2026-12-03T10:00:00Z"), (p, "2026-11-30T23:59:59Z"), (p, "2026-12-01T00:00:00Z")]
        self.assertEqual(list(history.daily(mixed, {PAYEE}, NET)), ["2026-11-30", "2026-12-01", "2026-12-03"])
        self.assertEqual(sum(s["x402"] for s in d.values()), 8)
        self.assertEqual(sum(s["raw"] for s in d.values()), 8)


class Months(unittest.TestCase):
    def test_months(self):
        d = {"2026-12-01": {"raw": 3, "x402": 1, "x402_volume": "0.5000000"},
             "2026-11-30": {"raw": 2, "x402": 2, "x402_volume": "0.0030000"},
             "2026-12-31": {"raw": 9, "x402": 4, "x402_volume": "0.0000001"}}
        self.assertEqual(history.months(d), [("2026-11", 2, 30_000), ("2026-12", 5, 5_000_001)])

    def test_months_of_saved_page(self):
        rows = history.rows_from_payee_ops(NET, PAYEE, page(), FAC)
        ms = history.months(history.daily(rows, {PAYEE}, NET))
        self.assertEqual(sum(c for _, c, _ in ms), 8)
        self.assertEqual(sum(v for _, _, v in ms), 140_000)


class Load(unittest.TestCase):
    def test_duplicate_lines_count_once(self):
        rows = history.rows_from_payee_ops(NET, PAYEE, page(), FAC)
        d = tempfile.mkdtemp(prefix="hist-")
        try:
            path = os.path.join(d, "payments.jsonl")
            with open(path, "w") as f:
                for p, at in rows + rows[:3]:
                    f.write(json.dumps(dict(vars(p), at=at)) + "\n")
            self.assertEqual(len(history.load_rows(path)), 8)
        finally:
            shutil.rmtree(d)


class Crawl(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="hist-")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def fake(self, recs, size):
        calls = []

        def get(url):
            calls.append(url)
            cur = url.split("cursor=")[1] if "cursor=" in url else ""
            start = next((i + 1 for i, r in enumerate(recs) if r["paging_token"] == cur), 0)
            return {"_embedded": {"records": recs[start:start + size]}}
        return get, calls

    def test_pages_resume_and_no_duplicates(self):
        recs = page()
        old = history.PAGE
        history.PAGE = 4
        try:
            get, calls = self.fake(recs, 4)
            new, pages, complete = history.crawl(NET, {PAYEE}, self.dir, max_pages=2, get=get, pause=0)
            self.assertEqual((pages, complete), (2, False))
            first = new
            new, pages, complete = history.crawl(NET, {PAYEE}, self.dir, max_pages=10, get=get, pause=0)
            self.assertTrue(complete)
            self.assertEqual(first + new, 8)
            self.assertIn(f"cursor={recs[7]['paging_token']}", calls[2])  # resumed after page 2, not from 0
            again, _, _ = history.crawl(NET, {PAYEE}, self.dir, max_pages=10, get=get, pause=0)
            self.assertEqual(again, 0)
            # a lost cursor file makes the next run read everything again: still no duplicate rows
            os.remove(os.path.join(self.dir, "stellar-pubnet", "cursors.json"))
            again, _, _ = history.crawl(NET, {PAYEE}, self.dir, max_pages=10, get=get, pause=0)
            self.assertEqual(again, 0)
        finally:
            history.PAGE = old
        d = os.path.join(self.dir, "stellar-pubnet")
        with open(os.path.join(d, "payments.jsonl")) as f:
            self.assertEqual(len(f.readlines()), 8)
        with open(os.path.join(d, "daily.json")) as f:
            self.assertEqual(sum(s["x402"] for s in json.load(f).values()), 8)

    def test_cursors_of_another_rule_are_read_again(self):
        # 29.12.2026: the rule began to count every relay; a cursor saved before it would hide the older payments
        recs, d = page(), os.path.join(self.dir, "stellar-pubnet")
        relayed = [r for r in recs if r["type"] == "invoke_host_function" and r["transaction"]["fee_account"] in FAC]
        relayed[0]["transaction"]["fee_account"] = "GSOMERELAY"
        get, calls = self.fake(recs, 200)
        os.makedirs(d)
        with open(os.path.join(d, "payments.jsonl"), "w") as f:  # what the old rule had kept: seven of the eight
            for p, at in history.rows_from_payee_ops(NET, PAYEE, recs, FAC):
                if p.facilitator in FAC:
                    f.write(json.dumps(dict(vars(p), at=at)) + "\n")
        for old_rule in ({}, {"_rule": "something else"}):
            with open(os.path.join(d, "cursors.json"), "w") as f:
                json.dump(dict(old_rule, **{PAYEE: recs[-1]["paging_token"]}), f)
            history.crawl(NET, {PAYEE}, self.dir, get=get, pause=0)
            self.assertNotIn("cursor=", calls[-1])
            self.assertEqual(len(history.load_rows(os.path.join(d, "payments.jsonl"))), 8)
        with open(os.path.join(d, "cursors.json")) as f:
            self.assertEqual(json.load(f), {"_rule": history.RULE, PAYEE: recs[-1]["paging_token"]})
        history.crawl(NET, {PAYEE}, self.dir, get=get, pause=0)
        self.assertIn("cursor=", calls[-1])  # same rule: continues

    def test_horizon_error_keeps_cursor_and_daily(self):
        recs = page()
        old = history.PAGE
        history.PAGE = 4
        n = {"c": 0}
        get_ok, _ = self.fake(recs, 4)

        def get(url):
            n["c"] += 1
            if n["c"] == 3:
                raise OSError("down")
            return get_ok(url)
        try:
            with self.assertRaises(OSError):
                history.crawl(NET, {PAYEE}, self.dir, max_pages=10, get=get, pause=0)
        finally:
            history.PAGE = old
        d = os.path.join(self.dir, "stellar-pubnet")
        with open(os.path.join(d, "cursors.json")) as f:
            self.assertEqual(json.load(f)[PAYEE], recs[7]["paging_token"])
        self.assertTrue(os.path.exists(os.path.join(d, "daily.json")))


if __name__ == "__main__":
    unittest.main()
