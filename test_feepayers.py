"""Offline tests for feepayers.py: a saved mainnet seller page (20.12.2026) and a fake Horizon for paging.
    python3 test_feepayers.py
"""
import copy
import json
import os
import unittest

import feepayers
import history

HERE = os.path.dirname(os.path.abspath(__file__))
NET = "stellar:pubnet"
SELLER = "GDNJXCKW7ZM7GEEVP674TWPU26YJNBQ2FI4ZIPRKTPTNUEJMDHFJWWRL"
OTHER = "GD6ZLGJJYRWVZBXTG57YDUBATVKOHACYZYQUKMB6UH4EYYITLRCYZZSD"
KNOWN = history.FACILITATORS[NET]
FAC = "GA5SXMFJTUPTZRIEKM6XZLCYOZRMUEE6KGAHL3GXDBG64DYOUIWYIF3M"


def page():
    with open(os.path.join(HERE, "fixtures", f"pubnet-payee-ops-{SELLER}.json")) as f:
        return json.load(f)["_embedded"]["records"]


def rows(recs, seller=SELLER):
    return [(seller, *t) for t in feepayers.transfers_in(NET, seller, recs)]


def by_payer(entries):
    return {e["fee_payer"]: e for e in entries}


class Transfers(unittest.TestCase):
    def test_saved_page(self):
        t = feepayers.transfers_in(NET, SELLER, page())
        # 11 records: 8 USDC transfers in (6 fee paid by GD6ZLGJJ, 2 by the known facilitator), 2 classic
        # payments, 1 claimable balance
        self.assertEqual(len(t), 8)
        self.assertEqual(sorted(f for f, *_ in t), sorted([OTHER] * 6 + [FAC] * 2))
        self.assertEqual(sum(u for _, _, u, _, _ in t), 6 * 10_000 + 100_000 + 250_000)
        self.assertEqual(len({k for *_, k in t}), 8)
        self.assertTrue(all(k.endswith(":0:0") for *_, k in t))

    def test_sender_is_the_token_sender(self):
        senders = {s for _, s, _, _, _ in feepayers.transfers_in(NET, SELLER, page())}
        self.assertNotIn(SELLER, senders)
        self.assertEqual(len(senders), 2)

    def test_failed_wrong_issuer_wrong_payee_skipped(self):
        recs = [r for r in page() if r["type"] == "invoke_host_function"]
        failed, fake, elsewhere, mint, classic = (copy.deepcopy(recs[0]) for _ in range(5))
        failed["transaction_successful"] = False
        classic["type"] = "payment"  # only Soroban (invoke_host_function) transfers are x402-shaped
        fake["asset_balance_changes"][0]["asset_issuer"] = "G" + "A" * 55
        elsewhere["asset_balance_changes"][0]["to"] = FAC
        mint["asset_balance_changes"][0]["type"] = "mint"
        for r in (failed, fake, elsewhere, mint, classic):
            self.assertEqual(feepayers.transfers_in(NET, SELLER, [r]), [])
        self.assertEqual(len(feepayers.transfers_in(NET, SELLER, [recs[0]])), 1)

    def test_fee_from_source_when_not_fee_bumped(self):
        r = copy.deepcopy([x for x in page() if x["type"] == "invoke_host_function"][0])
        r["transaction"].pop("fee_account", None)
        r["transaction"]["source_account"] = "GCSRC"
        self.assertEqual(feepayers.transfers_in(NET, SELLER, [r])[0][0], "GCSRC")


class Kinds(unittest.TestCase):
    def test_each_kind(self):
        self.assertEqual(feepayers.fee_kind(FAC, "GP", SELLER, KNOWN), "facilitator")
        self.assertEqual(feepayers.fee_kind("GP", "GP", SELLER, KNOWN), "payer_paid")
        self.assertEqual(feepayers.fee_kind(SELLER, "GP", SELLER, KNOWN), "seller_paid")
        self.assertEqual(feepayers.fee_kind(OTHER, "GP", SELLER, KNOWN), "other_sponsor")

    def test_known_wins_over_sender(self):
        self.assertEqual(feepayers.fee_kind(FAC, FAC, SELLER, KNOWN), "facilitator")


class Summary(unittest.TestCase):
    def test_saved_page(self):
        e = feepayers.summarize(rows(page()), KNOWN)
        self.assertEqual([x["fee_payer"] for x in e], [OTHER, FAC])
        o, f = by_payer(e)[OTHER], by_payer(e)[FAC]
        self.assertEqual((o["kind"], o["transfers"], o["usdc"], o["payers"], o["sellers"]),
                         ("other_sponsor", 6, "0.0390000", 2, 1))
        self.assertEqual((f["kind"], f["transfers"], f["usdc"], f["payers"]), ("facilitator", 2, "0.0020000", 1))
        self.assertLessEqual(o["first"], o["last"])
        self.assertEqual(feepayers.totals(e), {"other_sponsor": 6, "facilitator": 2})

    def test_first_and_last(self):
        e = by_payer(feepayers.summarize(rows(page()), KNOWN))[OTHER]
        times = sorted(at for f, _, _, at, _ in feepayers.transfers_in(NET, SELLER, page()) if f == OTHER)
        self.assertEqual((e["first"], e["last"]), (times[0], times[-1]))

    def test_duplicates_once(self):
        r = rows(page())
        self.assertEqual(feepayers.summarize(r + r, KNOWN), feepayers.summarize(r, KNOWN))

    def test_mixed_kinds_labelled(self):
        r = [(SELLER, "GX", "GX", 10_000, "2026-12-01T00:00:00Z", "a:0:0"),
             (SELLER, "GX", "GP", 10_000, "2026-12-02T00:00:00Z", "b:0:0")]
        self.assertEqual(feepayers.summarize(r, KNOWN)[0]["kind"], "other_sponsor+payer_paid")

    def test_sellers_counted(self):
        r = [("GS1", "GX", "GP", 1, "2026-12-01T00:00:00Z", "a:0:0"), ("GS2", "GX", "GP", 1, "2026-12-01T00:00:00Z", "b:0:0")]
        self.assertEqual(feepayers.summarize(r, KNOWN)[0]["sellers"], 2)

    def test_order_busiest_first(self):
        r = [(SELLER, "GB", "GP", 1, "t", "a:0:0"), (SELLER, "GA", "GP", 1, "t", "b:0:0"), (SELLER, "GA", "GP", 1, "t", "c:0:0")]
        self.assertEqual([x["fee_payer"] for x in feepayers.summarize(r, KNOWN)], ["GA", "GB"])


class Crawl(unittest.TestCase):
    def fake(self, pages):
        calls = []

        def get(url):
            calls.append(url)
            seller = url.split("/accounts/")[1].split("/")[0]
            i = sum(1 for c in calls if seller in c) - 1
            return {"_embedded": {"records": pages[seller][i] if i < len(pages[seller]) else []}}
        return get, calls

    def test_pages_until_short_page(self):
        full = [copy.deepcopy(page()[0]) for _ in range(history.PAGE)]
        for k, r in enumerate(full):
            r["paging_token"] = str(k)
            r["transaction_hash"] = f"h{k}"
        get, calls = self.fake({SELLER: [full, page()]})
        out, pages, complete = feepayers.crawl(NET, {SELLER}, get=get, pause=0)
        self.assertTrue(complete)
        self.assertEqual(pages, 2)
        self.assertIn("cursor=199", calls[1])
        self.assertEqual(len(out), history.PAGE + 8)

    def test_max_pages_stops(self):
        full = [copy.deepcopy(page()[0]) for _ in range(history.PAGE)]
        get, _ = self.fake({SELLER: [full, full, full]})
        out, pages, complete = feepayers.crawl(NET, {SELLER}, max_pages=2, get=get, pause=0)
        self.assertFalse(complete)
        self.assertEqual(pages, 2)


if __name__ == "__main__":
    unittest.main()
