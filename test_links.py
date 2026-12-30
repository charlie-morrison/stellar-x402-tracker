"""Offline tests for links.py: account-creation links between payers and sellers, with a fake Horizon.
    python3 test_links.py
The addresses and creators in REAL are the ones measured on mainnet on 20.12.2026 (seller GDNJXC... created payer
GBA2DD...; GB7THT... and GBCVQC... share the creator GCSY7S...).
"""
import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import classify
import links

NET = "stellar:pubnet"
SELLER = "GDNJXCKW7ZM7GEEVP674TWPU26YJNBQ2FI4ZIPRKTPTNUEJMDHFJWWRL"
PAYER = "GBA2DDJ4KQXQCGNB7RUU5I2BK5SXROJFUNZV7EZ4XUS7RXFOXEPNY6O4"
S2, P2, C2 = ("GB7THTEVT2T7CZQ5TFUOIQSI32XCJ7BHWS35OBTAI2V4FNL7BXZZ2GM2",
              "GBCVQCNFWPM3GDO4GPT4YEQ42ZHPY67QTJA3WN5ERQIKQDXKBX62SLNJ", "GCSY7S")
IND = "GCEOU7BS"  # an independent payer (its creator funded neither side)
CONTRACT = "CCOEGPMGIO77TWTXNBAW47UGHQYLCMBWKJELZFIPN6H7NDCE3GVOLKDC"  # contract payer seen on mainnet 21.12.2026
RELAY = "GD6ZLGJJ"  # the seller's own relay: created by PAYER, which SELLER created (Horizon, 20.12.2026)
REAL = {SELLER: "GBN6I2F3", PAYER: SELLER, S2: C2, P2: C2, IND: "GBQXHYYF", "GIND2": "GIND2FUNDER",
        **{top: None for top in ("GBN6I2F3", C2, "GBQXHYYF", "GIND2FUNDER")}}  # the walk up ends there in this table
LISTED = {SELLER, S2}


def pay(tx, payer, payee, amount=10_000):
    return classify.Payment(network=NET, tx=tx, payer=payer, payee=payee, amount=amount, facilitator="GA5SX")


def fake_get(first_ops):
    calls = []

    def get(url):
        calls.append(url)
        acct = url.split("/accounts/")[1].split("/")[0]
        return {"_embedded": {"records": first_ops.get(acct, [])}}
    return get, calls


class Link(unittest.TestCase):
    def test_each_kind(self):
        self.assertEqual(links.link(PAYER, SELLER, REAL), "seller_created_payer")
        self.assertEqual(links.link(SELLER, PAYER, REAL), "payer_created_seller")
        self.assertEqual(links.link(P2, S2, REAL), "same_creator")
        self.assertIsNone(links.link(IND, SELLER, REAL))

    def test_unknown_creators_never_link(self):
        self.assertIsNone(links.link("GX", "GY", {"GX": None, "GY": None}))
        self.assertIsNone(links.link("GX", "GY", {}))
        self.assertIsNone(links.link("GX", "GY", {"GX": "GP", "GP": None, "GY": None}))

    def test_through_another_account(self):
        chain = dict(REAL, **{RELAY: PAYER})
        self.assertEqual(links.link(RELAY, SELLER, chain), "seller_above_payer")  # SELLER -> PAYER -> RELAY
        self.assertEqual(links.link(SELLER, RELAY, chain), "payer_above_seller")
        self.assertIsNone(links.link(RELAY, S2, chain))

    def test_as_far_as_four_creations(self):
        up = {f"G{i}": f"G{i + 1}" for i in range(9)}  # G1 created G0, G2 created G1, ...
        self.assertEqual(links.ancestors("G0", up), ["G1", "G2", "G3", "G4"])
        self.assertEqual(links.ancestors("G7", up), ["G8", "G9"])
        self.assertEqual(links.ancestors("GX", up), [])
        self.assertEqual([links.link("G0", f"G{i}", up) for i in (1, 2, 4, 5)],
                         ["seller_created_payer", "seller_above_payer", "seller_above_payer", None])
        self.assertEqual([links.link(f"G{i}", "G0", up) for i in (1, 2, 4, 5)],
                         ["payer_created_seller", "payer_above_seller", "payer_above_seller", None])

    def test_shared_ancestor_further_up_is_no_link(self):
        # a service creates accounts for everybody; only one creator for both sides counts
        up = {"GP": "GM", "GM": "GSERVICE", "GS": "GSERVICE", "GT": "GN", "GN": "GSERVICE"}
        self.assertIsNone(links.link("GP", "GS", up))
        self.assertIsNone(links.link("GP", "GT", up))
        self.assertEqual(links.link("GM", "GS", up), "same_creator")

    def test_closed_and_reopened_account_does_not_loop(self):
        self.assertEqual(links.ancestors("GA", {"GA": "GB", "GB": "GA"}), ["GB", "GA", "GB", "GA"])


class Creator(unittest.TestCase):
    def test_create_account(self):
        get, calls = fake_get({PAYER: [{"type": "create_account", "account": PAYER, "funder": SELLER}]})
        self.assertEqual(links.creator_of(NET, PAYER, get), SELLER)
        self.assertIn("order=asc&limit=1", calls[0])
        self.assertTrue(calls[0].startswith("https://horizon.stellar.org/accounts/" + PAYER + "/operations"))

    def test_not_create_account(self):
        get, _ = fake_get({PAYER: [{"type": "payment", "account": PAYER, "funder": SELLER}], SELLER: []})
        self.assertIsNone(links.creator_of(NET, PAYER, get))
        self.assertIsNone(links.creator_of(NET, SELLER, get))

    def test_other_account_created(self):
        get, _ = fake_get({PAYER: [{"type": "create_account", "account": "GOTHER", "funder": SELLER}]})
        self.assertIsNone(links.creator_of(NET, PAYER, get))

    def test_contract_never_asked(self):
        # Horizon answers /accounts/C.../operations with HTTP 400; a contract has no create_account anyway
        get, calls = fake_get({CONTRACT: [{"type": "create_account", "account": CONTRACT, "funder": SELLER}]})
        self.assertIsNone(links.creator_of(NET, CONTRACT, get))
        self.assertEqual(calls, [])

    def test_contract_in_fill(self):
        get, calls = fake_get({PAYER: [{"type": "create_account", "account": PAYER, "funder": SELLER}]})
        cache = links.fill_creators(NET, {CONTRACT, PAYER}, {}, get=get, pause=0)
        self.assertEqual(cache, {CONTRACT: None, PAYER: SELLER})
        self.assertEqual(len(calls), 1)

    def test_cache_read_once(self):
        get, calls = fake_get({PAYER: [{"type": "create_account", "account": PAYER, "funder": SELLER}]})
        cache = {SELLER: "GBN6I2F3"}
        links.fill_creators(NET, {PAYER, SELLER}, cache, get=get, pause=0)
        links.fill_creators(NET, {PAYER, SELLER}, cache, get=get, pause=0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(cache, {SELLER: "GBN6I2F3", PAYER: SELLER})

    def test_chains_read_level_by_level(self):
        up = {f"G{i}": f"G{i + 1}" for i in range(9)}
        get, calls = fake_get({a: [{"type": "create_account", "account": a, "funder": f}] for a, f in up.items()})
        cache = links.fill_chains(NET, {"G0", "G1", "GNONE"}, {}, get=get, pause=0)
        self.assertEqual([u.split("/accounts/")[1].split("/")[0] for u in calls], ["G0", "G1", "GNONE", "G2", "G3", "G4"])
        self.assertEqual(cache, {"G0": "G1", "G1": "G2", "GNONE": None, "G2": "G3", "G3": "G4", "G4": "G5"})
        links.fill_chains(NET, {"G0", "G1", "GNONE"}, cache, get=get, pause=0)
        self.assertEqual(len(calls), 6)  # all of it came from the cache

    def test_chain_goes_on_past_a_cached_account(self):
        # caches written before 30.12.2026 hold the accounts but not who created their creators
        get, calls = fake_get({"GTOP": [{"type": "create_account", "account": "GTOP", "funder": "GTOP2"}]})
        self.assertEqual(links.fill_chains(NET, {PAYER}, {PAYER: SELLER, SELLER: "GTOP"}, get=get, pause=0),
                         {PAYER: SELLER, SELLER: "GTOP", "GTOP": "GTOP2", "GTOP2": None})
        self.assertEqual(len(calls), 2)


class Summary(unittest.TestCase):
    def rows(self):
        return ([pay(f"a{i}:0:0", PAYER, SELLER) for i in range(3)] + [pay("b:0:0", P2, S2, 20_000)]
                + [pay(f"c{i}:0:0", IND, SELLER, 30_000) for i in range(2)] + [pay("g:0:0", "GIND2", SELLER)]
                + [pay("d:0:0", SELLER, SELLER), pay("e:0:0", IND, SELLER, 5), pay("f:0:0", IND, "GNOTLISTED")])

    def test_split(self):
        s = links.summarize(self.rows(), LISTED, REAL)
        # self, dust and relay rows are not x402 and are skipped
        self.assertEqual((s["x402"], s["x402_units"]), (7, "0.0120000"))
        self.assertEqual(s["linked"], {"seller_created_payer": 3, "payer_created_seller": 0, "same_creator": 1,
                                       "seller_above_payer": 0, "payer_above_seller": 0})
        self.assertEqual(s["linked_units"], "0.0050000")
        self.assertEqual((s["independent"], s["independent_units"], s["independent_payers"]), (3, "0.0070000", 2))
        self.assertEqual(s["x402"], s["independent"] + sum(s["linked"].values()))
        self.assertEqual((s["contract_payer_payments"], s["not_known"], s["not_known_payers"]), (0, 0, 0))

    def test_unknown_creator_is_not_independent(self):
        s = links.summarize(self.rows(), LISTED, dict(REAL, **{IND: None}))
        self.assertEqual((s["not_known"], s["not_known_units"], s["not_known_payers"]), (2, "0.0060000", 1))
        self.assertEqual((s["independent"], s["independent_payers"]), (1, 1))
        self.assertEqual(s["x402"], s["independent"] + s["not_known"] + sum(s["linked"].values()))
        s = links.summarize(self.rows() + [pay("u1:0:0", IND, S2)], LISTED, dict(REAL, **{IND: None}))
        self.assertEqual((s["not_known"], s["not_known_payers"]), (3, 1))  # one payer, two sellers
        # an unknown creator of the seller hides the answer for its payers too, unless one of them created it
        s = links.summarize(self.rows(), LISTED, {k: v for k, v in REAL.items() if k != SELLER})
        self.assertEqual((s["independent"], s["linked"]["seller_created_payer"]), (0, 3))

    def test_through_another_account_is_not_independent(self):
        s = links.summarize(self.rows(), LISTED, dict(REAL, **{IND: "GMID", "GMID": SELLER}))
        self.assertEqual((s["linked"]["seller_above_payer"], s["independent"], s["independent_payers"]), (2, 1, 1))
        self.assertIn({"payer": IND, "seller": SELLER, "link": "seller_above_payer", "payments": 2}, s["linked_pairs"])

    def test_by_known_facilitator(self):
        fac = sorted(links.history.FACILITATORS[NET])[0]
        a = classify.Payment(network=NET, tx="k1:0:0", payer=IND, payee=SELLER, amount=10_000, facilitator=fac)
        self.assertEqual(links.summarize(self.rows() + [a], LISTED, REAL)["by_known_facilitator"], 1)

    def test_contract_payer(self):
        # Horizon does not show who created a contract, so its payments are not known and are also counted on their own;
        # a contract on the seller side is not a contract payer
        extra = [pay("h1:0:0", CONTRACT, SELLER, 80_000), pay("h2:0:0", CONTRACT, SELLER, 80_000),
                 pay("h3:0:0", PAYER, "CSELLER")]
        s = links.summarize(self.rows() + extra, LISTED | {"CSELLER"}, dict(REAL, **{CONTRACT: None}))
        self.assertEqual((s["x402"], s["independent"], s["not_known"], s["contract_payer_payments"]), (10, 3, 3, 2))
        self.assertEqual((s["independent_units"], s["not_known_payers"]), ("0.0070000", 2))
        self.assertEqual(links.summarize(self.rows() + extra + extra, LISTED | {"CSELLER"},
                                         dict(REAL, **{CONTRACT: None}))["contract_payer_payments"], 2)

    def test_pairs_busiest_first(self):
        s = links.summarize(self.rows(), LISTED, REAL)
        self.assertEqual([(p["payer"], p["seller"], p["link"], p["payments"]) for p in s["linked_pairs"]],
                         [(PAYER, SELLER, "seller_created_payer", 3), (P2, S2, "same_creator", 1)])

    def test_independent_payers_busiest_first(self):
        # GIND2 pays two sellers; a seller paid only by linked accounts, a self-payment and a relay row add nothing
        s = links.summarize(self.rows() + [pay("i1:0:0", "GIND2", S2), pay("i2:0:0", "GIND2", S2)], LISTED, REAL)
        self.assertEqual(s["independent_by_payer"], [
            {"payer": "GIND2", "payments": 3, "sellers": sorted([SELLER, S2])},
            {"payer": IND, "payments": 2, "sellers": [SELLER]}])
        self.assertEqual(sum(w["payments"] for w in s["independent_by_payer"]), s["independent"])
        self.assertEqual(len(s["independent_by_payer"]), s["independent_payers"])

    def test_duplicates_once(self):
        r = self.rows()
        self.assertEqual(links.summarize(r + r, LISTED, REAL), links.summarize(r, LISTED, REAL))


class Main(unittest.TestCase):
    def test_cli_writes_cache_and_summary(self):
        with tempfile.TemporaryDirectory() as td:
            d = os.path.join(td, "stellar-pubnet")
            os.makedirs(d)
            with open(os.path.join(d, "payments.jsonl"), "w") as f:
                for p in self.rows_cli():
                    f.write(json.dumps(dict(vars(p), at="2026-12-19T00:00:00Z")) + "\n")
            with open(os.path.join(d, "creators.json"), "w") as f:
                json.dump(REAL, f)
            listed = os.path.join(td, "listed.txt")
            with open(listed, "w") as f:
                f.write(SELLER + "  # seller\n")
            out = os.path.join(td, "out.json")
            self.assertEqual(links.main(["--network", NET, "--data", td, "--listed", listed, "--out", out]), 0)
            with open(out) as f:
                s = json.load(f)
            self.assertEqual((s["x402"], s["independent"], s["linked"]["seller_created_payer"]), (2, 1, 1))
            with open(os.path.join(d, "creators.json")) as f:
                self.assertEqual(json.load(f), REAL)

    def run_cli(self, rows, creators):
        td = tempfile.mkdtemp()
        d = os.path.join(td, "stellar-pubnet")
        os.makedirs(d)
        with open(os.path.join(d, "payments.jsonl"), "w") as f:
            for p in rows:
                f.write(json.dumps(dict(vars(p), at="2026-12-21T00:00:00Z")) + "\n")
        with open(os.path.join(d, "creators.json"), "w") as f:
            json.dump(creators, f)
        listed = os.path.join(td, "listed.txt")
        with open(listed, "w") as f:
            f.write(SELLER + "\n")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = links.main(["--network", NET, "--data", td, "--listed", listed, "--out", os.path.join(td, "o.json")])
        with open(os.path.join(d, "creators.json")) as f:
            cache = json.load(f)
        return rc, out.getvalue(), err.getvalue(), cache, td

    def test_cli_contract_payer_no_request(self):
        # the 21.12.2026 Action failure: a new contract payer made the run exit 3 on Horizon's HTTP 400
        with mock.patch.object(links.horizon, "get", side_effect=AssertionError("no Horizon call expected")):
            rc, out, err, cache, td = self.run_cli(self.rows_cli() + [pay("h:0:0", CONTRACT, SELLER, 80_000)], REAL)
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(json.loads(out)["contract_payer_payments"], 1)
        self.assertEqual(cache, dict(REAL, **{CONTRACT: None}))

    def test_cli_reads_the_creators_of_creators(self):
        get, calls = fake_get({"GMID": [{"type": "create_account", "account": "GMID", "funder": SELLER}]})
        with mock.patch.object(links.horizon, "get", side_effect=get):
            rc, out, err, cache, td = self.run_cli(self.rows_cli(), dict(REAL, **{IND: "GMID"}))
        self.assertEqual((rc, len(calls), cache["GMID"]), (0, 1, SELLER))
        self.assertEqual((json.loads(out)["independent"], json.loads(out)["linked"]["seller_above_payer"]), (0, 1))

    def test_cli_horizon_error(self):
        with mock.patch.object(links.horizon, "get", side_effect=OSError("HTTP Error 400: Bad Request")):
            rc, out, err, cache, td = self.run_cli(self.rows_cli() + [pay("n:0:0", "GNEWPAYER", SELLER)], REAL)
        self.assertEqual((rc, out), (3, ""))
        self.assertIn("HTTP Error 400", json.loads(err)["error"])
        self.assertEqual(cache, REAL)  # what was read is kept
        self.assertFalse(os.path.exists(os.path.join(td, "o.json")))

    def rows_cli(self):
        return [pay("a:0:0", PAYER, SELLER), pay("c:0:0", IND, SELLER)]


if __name__ == "__main__":
    unittest.main()
