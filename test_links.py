"""Offline tests for links.py: account-creation links between payers and sellers, with a fake Horizon.
    python3 test_links.py
The addresses and creators in REAL are the ones measured on mainnet on 20.12.2026 (seller GDNJXC... created payer
GBA2DD...; GB7THT... and GBCVQC... share the creator GCSY7S...).
"""
import json
import os
import tempfile
import unittest

import classify
import links

NET = "stellar:pubnet"
SELLER = "GDNJXCKW7ZM7GEEVP674TWPU26YJNBQ2FI4ZIPRKTPTNUEJMDHFJWWRL"
PAYER = "GBA2DDJ4KQXQCGNB7RUU5I2BK5SXROJFUNZV7EZ4XUS7RXFOXEPNY6O4"
S2, P2, C2 = ("GB7THTEVT2T7CZQ5TFUOIQSI32XCJ7BHWS35OBTAI2V4FNL7BXZZ2GM2",
              "GBCVQCNFWPM3GDO4GPT4YEQ42ZHPY67QTJA3WN5ERQIKQDXKBX62SLNJ", "GCSY7S")
IND = "GCEOU7BS"  # an independent payer (its creator funded neither side)
REAL = {SELLER: "GBN6I2F3", PAYER: SELLER, S2: C2, P2: C2, IND: "GBQXHYYF"}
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

    def test_cache_read_once(self):
        get, calls = fake_get({PAYER: [{"type": "create_account", "account": PAYER, "funder": SELLER}]})
        cache = {SELLER: "GBN6I2F3"}
        links.fill_creators(NET, {PAYER, SELLER}, cache, get=get, pause=0)
        links.fill_creators(NET, {PAYER, SELLER}, cache, get=get, pause=0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(cache, {SELLER: "GBN6I2F3", PAYER: SELLER})


class Summary(unittest.TestCase):
    def rows(self):
        return ([pay(f"a{i}:0:0", PAYER, SELLER) for i in range(3)] + [pay("b:0:0", P2, S2, 20_000)]
                + [pay(f"c{i}:0:0", IND, SELLER, 30_000) for i in range(2)] + [pay("g:0:0", "GIND2", SELLER)]
                + [pay("d:0:0", SELLER, SELLER), pay("e:0:0", IND, SELLER, 5), pay("f:0:0", IND, "GNOTLISTED")])

    def test_split(self):
        s = links.summarize(self.rows(), LISTED, REAL)
        # self, dust and relay rows are not x402 and are skipped
        self.assertEqual((s["x402"], s["x402_units"]), (7, "0.0120000"))
        self.assertEqual(s["linked"], {"seller_created_payer": 3, "payer_created_seller": 0, "same_creator": 1})
        self.assertEqual(s["linked_units"], "0.0050000")
        self.assertEqual((s["independent"], s["independent_units"], s["independent_payers"]), (3, "0.0070000", 2))
        self.assertEqual(s["x402"], s["independent"] + sum(s["linked"].values()))

    def test_pairs_busiest_first(self):
        s = links.summarize(self.rows(), LISTED, REAL)
        self.assertEqual([(p["payer"], p["seller"], p["link"], p["payments"]) for p in s["linked_pairs"]],
                         [(PAYER, SELLER, "seller_created_payer", 3), (P2, S2, "same_creator", 1)])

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

    def rows_cli(self):
        return [pay("a:0:0", PAYER, SELLER), pay("c:0:0", IND, SELLER)]


if __name__ == "__main__":
    unittest.main()
