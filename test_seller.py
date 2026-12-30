"""Offline tests for seller.py: one seller's payers, on saved mainnet operations and a fake Horizon.
    python3 test_seller.py
"""
import contextlib
import io
import json
import os
import tempfile
import unittest
import urllib.error

import history
import horizon
import seller

NET = "stellar:pubnet"
HERE = os.path.dirname(os.path.abspath(__file__))
SELLER = "GDNJXCKW7ZM7GEEVP674TWPU26YJNBQ2FI4ZIPRKTPTNUEJMDHFJWWRL"
PAYER = "GBA2DDJ4KQXQCGNB7RUU5I2BK5SXROJFUNZV7EZ4XUS7RXFOXEPNY6O4"  # created by SELLER (Horizon, 20.12.2026)
OUTSIDER = "GCEOU7BSH7RIVZXYQJUYBS76YCTNVB63XWZGT5ZNPWMJW6MUQKN2KX7C"  # paid through the seller's own relay
S2 = "GBIX2M7HNL2G2VYU5KZ446OSN55ZWHS3WBEUP4JTLS6R34VXIGTDOAFI"
FAC = "GA5SXMFJTUPTZRIEKM6XZLCYOZRMUEE6KGAHL3GXDBG64DYOUIWYIF3M"
KNOWN = history.FACILITATORS[NET]


def saved(account):
    with open(os.path.join(HERE, "fixtures", f"pubnet-payee-ops-{account}.json")) as f:
        d = json.load(f)
    return d["_embedded"]["records"] if isinstance(d, dict) else d


def op(n, frm, to, amount="0.0100000", fee=FAC, at="2026-12-01T00:00:00Z", **over):
    """One joined operation holding one Circle-USDC transfer."""
    o = {"id": str((n << 12) + 1), "paging_token": str((n << 12) + 1), "type": "invoke_host_function",
         "transaction_successful": True, "transaction_hash": f"tx{n}", "created_at": at,
         "transaction": {"fee_account": fee, "source_account": "GINNER"},
         "asset_balance_changes": [{"type": "transfer", "from": frm, "to": to, "amount": amount, "asset_code": "USDC",
                                    "asset_issuer": history.USDC_ISSUER[NET]}]}
    o.update(over)
    return o


class FakeHorizon:
    """`ops`: {account: operations, newest first}; `creators`: {account: funder}. Answers like Horizon, page by page."""

    def __init__(self, ops, creators=None, missing=()):
        self.ops, self.creators, self.missing, self.calls = ops, creators or {}, missing, []

    def __call__(self, url):
        self.calls.append(url)
        account = url.split("/accounts/")[1].split("/")[0]
        if account in self.missing:
            raise urllib.error.HTTPError(url, 404, "not found", {}, None)
        if "order=asc&limit=1" in url:
            f = self.creators.get(account)
            recs = [{"type": "create_account", "account": account, "funder": f}] if f else []
        else:
            recs = self.ops[account]
            if "&cursor=" in url:
                cur = int(url.split("&cursor=")[1])
                recs = [o for o in recs if int(o["paging_token"]) < cur]
            recs = recs[:history.PAGE]
        return {"_embedded": {"records": recs}}


def check(h, address=SELLER, **kw):
    return seller.check(NET, address, get=h, pause=0, **kw)


class SavedOperations(unittest.TestCase):
    def test_seller_paid_by_an_account_it_created(self):
        """Real operations: 2 payments through the known facilitator, 6 through the seller's own relay."""
        r = check(FakeHorizon({SELLER: saved(SELLER)}, {PAYER: SELLER, OUTSIDER: "GBQXHYYF", SELLER: "GBN6I2F3"}))
        self.assertEqual((r["transfers_in"], r["settled"], r["facilitator"], r["other_sponsor"]), (8, 8, 2, 6))
        self.assertEqual(r["linked"], {"payments": 6, "usdc": "0.0060000", "payers": 1})
        self.assertEqual(r["not_linked"], {"payments": 2, "usdc": "0.0350000", "payers": 1})
        self.assertEqual(r["payers"], [{"payer": PAYER, "payments": 6, "usdc": "0.0060000", "state": "linked",
                                        "first": "2026-12-16T21:45:38Z", "last": "2026-12-19T23:56:35Z",
                                        "link": "seller_created_payer"},
                                       {"payer": OUTSIDER, "payments": 2, "usdc": "0.0350000", "state": "not_linked",
                                        "first": "2026-12-19T05:38:32Z", "last": "2026-12-19T18:01:48Z", "link": None}])
        self.assertTrue(r["complete"])

    def test_two_payers_one_linked(self):
        ops = saved(S2)
        a, b = sorted({c["from"] for o in ops if (o.get("transaction") or {}).get("fee_account") == FAC
                       for c in o.get("asset_balance_changes") or []})
        r = check(FakeHorizon({S2: ops}, {a: S2, b: "GOTHER", S2: "GCETHW"}), S2)
        self.assertEqual((r["settled"], r["seller_paid"]), (8, 1))  # the seller's own swap is not a payment
        self.assertEqual((r["linked"]["payers"], r["not_linked"]["payers"]), (1, 1))
        self.assertEqual(r["linked"]["payments"] + r["not_linked"]["payments"], 8)


class Counting(unittest.TestCase):
    def test_kinds(self):
        ops = [op(9, "GA", SELLER), op(8, SELLER, SELLER), op(7, "GA", SELLER, "0.0009999"),
               op(6, "GA", SELLER, fee="GSPONSOR"), op(5, "GA", SELLER, fee="GA"), op(4, "GA", SELLER, fee=SELLER),
               op(3, SELLER, "GA"), op(2, "GA", SELLER, transaction_successful=False), op(1, "GA", SELLER, "0.0010000")]
        r = check(FakeHorizon({SELLER: ops}, {"GA": "GX", SELLER: "GY"}))
        self.assertEqual({k: r[k] for k in ("transfers_in", "self", "dust", "facilitator", "other_sponsor", "payer_paid",
                                            "seller_paid", "settled", "settled_usdc")},
                         {"transfers_in": 7, "self": 1, "dust": 1, "facilitator": 2, "other_sponsor": 1, "payer_paid": 1,
                          "seller_paid": 1, "settled": 3, "settled_usdc": "0.0210000"})
        self.assertEqual(r["payers"][0]["payments"], 3)

    def test_the_relay_does_not_decide_who_is_independent(self):
        """A seller's own relay: its own payer stays linked, and the strangers it relayed are not lost."""
        ops = [op(5, "GOWN", SELLER), op(4, "GA", SELLER, fee="GRELAY"), op(3, "GB", SELLER, fee="GRELAY"),
               op(2, "GOWN", SELLER, fee="GRELAY"), op(1, "GC", SELLER, fee="GC")]
        r = check(FakeHorizon({SELLER: ops}, {"GOWN": SELLER, "GA": "GX", "GB": "GZ", "GC": "GX", SELLER: "GY"}))
        self.assertEqual((r["facilitator"], r["other_sponsor"], r["payer_paid"], r["settled"]), (1, 3, 1, 4))
        self.assertEqual((r["linked"]["payments"], r["not_linked"]["payments"], r["not_linked"]["payers"]), (2, 2, 2))
        self.assertEqual([p["payer"] for p in r["payers"]], ["GOWN", "GA", "GB"])  # GC sent an ordinary transfer

    def test_order_times_and_totals(self):
        ops = [op(6, "GB", SELLER, at="2026-12-06T00:00:00Z"), op(5, "GC", SELLER, "2.0000000", at="2026-12-05T00:00:00Z"),
               op(4, "GA", SELLER, at="2026-12-04T00:00:00Z"), op(3, "GB", SELLER, at="2026-12-03T00:00:00Z")]
        r = check(FakeHorizon({SELLER: ops}, {"GA": "G1", "GB": SELLER, "GC": "G2", SELLER: "GY"}))
        self.assertEqual([p["payer"] for p in r["payers"]], ["GB", "GA", "GC"])  # payments first, not volume
        self.assertEqual((r["first"], r["last"]), ("2026-12-03T00:00:00Z", "2026-12-06T00:00:00Z"))
        self.assertEqual((r["payers"][0]["first"], r["payers"][0]["last"]), ("2026-12-03T00:00:00Z", "2026-12-06T00:00:00Z"))
        self.assertEqual(r["linked"], {"payments": 2, "usdc": "0.0200000", "payers": 1})
        self.assertEqual(r["not_linked"], {"payments": 2, "usdc": "2.0100000", "payers": 2})

    def test_times_do_not_depend_on_row_order(self):
        rows = [(FAC, "GA", 10_000, f"2026-12-0{d}T00:00:00Z", f"k{d}") for d in (2, 1, 3)]
        r = seller.report(SELLER, rows, {}, KNOWN)
        for got in (r, r["payers"][0]):
            self.assertEqual((got["first"], got["last"]), ("2026-12-01T00:00:00Z", "2026-12-03T00:00:00Z"))

    def test_no_payments(self):
        h = FakeHorizon({SELLER: []})
        r = check(h)
        self.assertEqual((r["settled"], r["settled_usdc"], r["first"], r["payers"]), (0, "0.0000000", None, []))
        self.assertEqual(len(h.calls), 1)  # nobody to look up, so no creator is read


class States(unittest.TestCase):
    def test_each(self):
        c = {"GP": "GF", "GQ": SELLER, "GR": "GY", "GN": None, SELLER: "GY"}
        self.assertEqual(seller.state("GP", SELLER, c), ("not_linked", None))
        self.assertEqual(seller.state("GQ", SELLER, c), ("linked", "seller_created_payer"))
        self.assertEqual(seller.state("GR", SELLER, c), ("linked", "same_creator"))
        self.assertEqual(seller.state("GY", SELLER, c), ("linked", "payer_created_seller"))
        self.assertEqual(seller.state("GN", SELLER, c), ("not_known", None))
        self.assertEqual(seller.state("GMISSING", SELLER, c), ("not_known", None))
        self.assertEqual(seller.state("GP", SELLER, {"GP": "GF", SELLER: None}), ("not_known", None))

    def test_contract_payer_is_not_known_and_not_asked(self):
        h = FakeHorizon({SELLER: [op(1, "CWALLET", SELLER)]}, {SELLER: "GY"})
        r = check(h)
        self.assertEqual(r["not_known"], {"payments": 1, "usdc": "0.0100000", "payers": 1})
        self.assertFalse([u for u in h.calls if "/CWALLET/" in u])

    def test_a_middleman_does_not_hide_the_seller(self):
        """The seller creates GMID, GMID creates GA and GB2 (through GB); GC only shares a far ancestor with the seller."""
        ops = [op(3, "GA", SELLER), op(2, "GB2", SELLER), op(1, "GC", SELLER)]
        h = FakeHorizon({SELLER: ops}, {"GA": "GMID", "GB2": "GB", "GB": "GMID", "GMID": SELLER, "GC": "GD", "GD": "GTOP",
                                        SELLER: "GY", "GY": "GTOP"})
        r = check(h)
        self.assertEqual({p["payer"]: p["link"] or p["state"] for p in r["payers"]},
                         {"GA": "seller_above_payer", "GB2": "seller_above_payer", "GC": "not_linked"})
        self.assertEqual((r["linked"]["payers"], r["not_linked"]["payers"]), (2, 1))
        asked = [u.split("/accounts/")[1].split("/")[0] for u in h.calls if "order=asc" in u]
        self.assertEqual(len(asked), len(set(asked)))  # one request per account

    def test_payers_past_the_cap_are_not_known(self):
        ops = [op(3, "GB", SELLER), op(2, "GB", SELLER), op(1, "GA", SELLER)]
        h = FakeHorizon({SELLER: ops}, {"GA": "G1", "GB": "G2", SELLER: "GY"})
        r = check(h, max_payers=1)
        self.assertEqual((r["not_linked"]["payments"], r["not_known"]["payments"]), (2, 1))  # the busiest is looked up


class Paging(unittest.TestCase):
    OPS = [op(n, "GA", SELLER) for n in range(450, 0, -1)]
    CREATORS = {"GA": "G1", SELLER: "GY"}

    def test_reads_to_the_start(self):
        h = FakeHorizon({SELLER: self.OPS}, self.CREATORS)
        r = check(h)
        self.assertEqual((r["pages"], r["complete"], r["settled"]), (3, True, 450))
        self.assertIn("order=desc", h.calls[0])
        self.assertIn("join=transactions", h.calls[0])

    def test_stops_at_the_cap_and_says_so(self):
        r = check(FakeHorizon({SELLER: self.OPS}, self.CREATORS), max_pages=2)
        self.assertEqual((r["pages"], r["complete"], r["settled"]), (2, False, 400))

    def test_overlapping_pages_count_once(self):
        rows, _, _ = seller.crawl(NET, SELLER, get=FakeHorizon({SELLER: self.OPS[:3]}), pause=0)
        twice = seller.report(SELLER, rows + rows, self.CREATORS, KNOWN)
        self.assertEqual((twice["transfers_in"], twice["settled"], twice["payers"][0]["payments"]), (3, 3, 3))
        self.assertEqual(seller.settled_payers(SELLER, rows[:1] * 3 + [
            (FAC, "GB", 10_000, "t", "a"), (FAC, "GB", 10_000, "t", "b")], KNOWN), ["GB", "GA"])


class CommandLine(unittest.TestCase):
    def run_main(self, h, address=SELLER, *more):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = seller.main(["--network", NET, "--address", address, *more], get=h, pause=0)
        return rc, out.getvalue(), err.getvalue()

    def test_ok_and_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "r.json")
            rc, out, _ = self.run_main(FakeHorizon({SELLER: [op(1, "GA", SELLER)]}, {"GA": "G1"}), SELLER, "--out", path)
            with open(path) as f:
                self.assertEqual(json.load(f), json.loads(out))
        self.assertEqual((rc, json.loads(out)["settled"], json.loads(out)["network"]), (0, 1, NET))

    def test_bad_address_asks_nothing(self):
        for bad in (SELLER[:-1] + "A", "hello", "CCOEGPMGIO77TWTXNBAW47UGHQYLCMBWKJELZFIPN6H7NDCE3GVOLKDC"):
            h = FakeHorizon({})
            rc, out, err = self.run_main(h, bad)
            self.assertEqual((rc, out, h.calls), (2, "", []))
            self.assertIn("not a Stellar account", err)

    def test_missing_account_and_dead_horizon(self):
        rc, out, err = self.run_main(FakeHorizon({}, missing=(SELLER,)))
        self.assertEqual((rc, out), (4, ""))
        self.assertIn("404", err)

        def dead(url):
            raise OSError("no network")
        rc, out, err = self.run_main(dead)
        self.assertEqual((rc, out), (3, ""))
        self.assertIn("OSError", err)

        def busy(url):
            raise urllib.error.HTTPError(url, 429, "slow down", {}, None)
        self.assertEqual(self.run_main(busy)[0], 3)

    def test_default_is_real_horizon(self):
        self.assertEqual(seller.check.__defaults__[2], horizon.get)


if __name__ == "__main__":
    unittest.main()
