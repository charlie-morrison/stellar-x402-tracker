"""Offline tests for mpp_operators.py: how many operators stand behind the MPP channels, with a fake Horizon.
    python3 test_mpp_operators.py
fixtures/mpp-operators-20261228.json holds 8 real mainnet channel openings with their senders and creators.
"""
import contextlib
import io
import json
import os
import tempfile
import unittest

import mpp
import mpp_operators as mo

HERE = os.path.dirname(os.path.abspath(__file__))
NET = "stellar:pubnet"
with open(os.path.join(HERE, "fixtures", "mpp-operators-20261228.json")) as f:
    REAL = json.load(f)


def chan(frm, to, tx="t", at="2026-12-28T00:00:00Z"):
    return {"from": frm, "to": to, "token": "CT", "deposit": 1, "at": at, "tx": tx}


def fake_get(senders, creators, fail_after=None):
    calls = []

    def get(url):
        if fail_after is not None and len(calls) >= fail_after:
            raise OSError("down")
        calls.append(url)
        if "/transactions/" in url:
            return {"source_account": senders[url.rsplit("/", 1)[1]], "fee_account": "GRELAY"}
        a = url.split("/accounts/")[1].split("/")[0]
        c = creators.get(a)
        return {"_embedded": {"records": [{"type": "create_account", "account": a, "funder": c}] if c else []}}
    return get, calls


def store(root, events=REAL["events"]):
    d = os.path.join(root, "stellar-pubnet")
    os.makedirs(d)
    with open(os.path.join(d, "open.jsonl"), "w") as f:
        f.writelines(json.dumps(e) + "\n" for e in events)
    return d


class Real(unittest.TestCase):
    def test_eight_real_channels_are_two_operators(self):
        chans, skipped = mpp.channels(REAL["events"])
        s = mo.summarize(chans, REAL["senders"], REAL["creators"])
        self.assertEqual((skipped, s["channels"], s["payers"], s["operators"]), (0, 8, 7, 2))
        big, small = s["by_operator"]
        self.assertEqual((big["channels"], len(big["accounts"]), len(big["payers"]), big["by_sender"]), (6, 3, 5, 2))
        self.assertEqual((small["channels"], len(small["accounts"]), len(small["payers"]), small["by_sender"]), (2, 1, 2, 2))
        # one of the big operator's channels, and both of the small one's, pay an account that operator created
        self.assertEqual((big["own_recipient"], small["own_recipient"], s["own_recipient"], s["by_sender"]), (1, 2, 3, 4))
        self.assertEqual(s["last_open"], max(e["ledgerClosedAt"] for e in REAL["events"]))


class Group(unittest.TestCase):
    def test_a_chain_of_created_accounts_is_one(self):
        for names in (("GA", "GB", "GC", "GD"), ("GD", "GC", "GB", "GA"), ("GB", "GD", "GA", "GC")):
            a, b, c, d = names
            g = mo.group({a, b, c, d}, {b: a, c: b, d: c})
            self.assertEqual(len(set(g.values())), 1, names)

    def test_two_branches_of_one_payer(self):
        g = mo.group({"GA", "GB", "GC"}, {"GB": "GA", "GC": "GA"})
        self.assertEqual(len(set(g.values())), 1)

    def test_a_shared_creator_that_opened_nothing_does_not_join(self):
        g = mo.group({"GA", "GB"}, {"GA": "GEXCHANGE", "GB": "GEXCHANGE"})
        self.assertNotEqual(g["GA"], g["GB"])

    def test_a_loop_in_the_data_ends(self):  # cannot happen on the ledger; a bad cache must not hang the daily run
        self.assertEqual(len(set(mo.group({"GA", "GB"}, {"GA": "GB", "GB": "GA"}).values())), 1)

    def test_unknown_creators_do_not_join(self):
        self.assertEqual(len(set(mo.group({"GA", "GB"}, {"GA": None, "GB": None}).values())), 2)
        self.assertEqual(len(set(mo.group({"GA", "GB"}, {}).values())), 2)


class Summary(unittest.TestCase):
    def own(self, to, creators, frm="GA"):
        return mo.summarize({"c1": chan(frm, to)}, {}, creators)["own_recipient"]

    def test_own_recipient_each_way(self):
        self.assertEqual(self.own("GR", {"GR": "GA"}), 1)  # the payer created the recipient
        self.assertEqual(self.own("GR", {"GA": "GR"}), 1)  # the recipient created the payer
        self.assertEqual(self.own("GA", {}), 1)  # the payer pays itself
        self.assertEqual(self.own("GR", {"GR": "GX", "GA": "GX"}), 0)  # only a shared creator
        self.assertEqual(self.own("GR", {}), 0)

    def test_own_recipient_through_another_account_of_the_operator(self):
        chans = {"c1": chan("GA", "GR"), "c2": chan("GB", "GZ")}
        s = mo.summarize(chans, {}, {"GB": "GA", "GR": "GB"})
        self.assertEqual((s["operators"], s["own_recipient"]), (1, 1))

    def test_another_operators_recipient_is_not_own(self):
        chans = {"c1": chan("GA", "GR"), "c2": chan("GB", "GZ")}
        s = mo.summarize(chans, {}, {"GR": "GB"})  # GB created GR, but it is GA that pays GR
        self.assertEqual((s["operators"], s["own_recipient"]), (2, 0))
        s = mo.summarize(chans, {}, {"GB": "GR"})  # GR created GB, not GA
        self.assertEqual((s["operators"], s["own_recipient"]), (2, 0))

    def test_contract_payer_stands_for_its_sender(self):
        chans = {"c1": chan("CW1", "GR", "t1"), "c2": chan("CW2", "GR", "t2"), "c3": chan("GA", "GR", "t3")}
        s = mo.summarize(chans, {"t1": "GA", "t2": "GB", "t3": "GWRONG"}, {})
        self.assertEqual((s["payers"], s["operators"], s["by_sender"]), (3, 2, 2))
        self.assertEqual(s["by_operator"][0]["accounts"], ["GA"])  # a key payer is itself, not the sender
        self.assertEqual(s["by_operator"][0]["payers"], ["CW1", "GA"])

    def test_busiest_first_and_empty(self):
        chans = {"c1": chan("GA", "GR"), "c2": chan("GB", "GR"), "c3": chan("GB", "GR")}
        self.assertEqual([o["accounts"] for o in mo.summarize(chans, {}, {})["by_operator"]], [["GB"], ["GA"]])
        s = mo.summarize({}, {}, {})
        self.assertEqual((s["channels"], s["operators"], s["last_open"], s["by_operator"]), (0, 0, None, []))


class Run(unittest.TestCase):
    def test_reads_once_then_from_the_cache(self):
        get, calls = fake_get(REAL["senders"], REAL["creators"])
        with tempfile.TemporaryDirectory() as root:
            store(root)
            first = mo.run(NET, root, get, pause=0)
            asked = [u for u in calls if "/transactions/" in u]
            self.assertEqual(len(asked), len(REAL["senders"]))  # contract payers only
            self.assertTrue(all(u.startswith("https://horizon.stellar.org/transactions/") for u in asked))
            n = len(calls)
            self.assertEqual(mo.run(NET, root, get, pause=0), first)
            self.assertEqual(len(calls), n)
        self.assertEqual((first["network"], first["operators"], first["own_recipient"]), (NET, 2, 3))

    def test_horizon_down_exits_3_keeps_the_cache_and_writes_no_output(self):
        get, _ = fake_get(REAL["senders"], REAL["creators"], fail_after=2)
        with tempfile.TemporaryDirectory() as root:
            d, out, err = store(root), os.path.join(root, "o.json"), io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                rc = mo.main(["--network", NET, "--dir", root, "--out", out], get)
            self.assertEqual((rc, os.path.exists(out)), (3, False))
            self.assertIn("OSError", err.getvalue())
            with open(os.path.join(d, "senders.json")) as f:
                self.assertEqual(len(json.load(f)), 2)

    def test_main_prints_and_writes_the_same(self):
        get, _ = fake_get(REAL["senders"], REAL["creators"])
        with tempfile.TemporaryDirectory() as root:
            store(root)
            path, out = os.path.join(root, "o.json"), io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(mo.main(["--network", NET, "--dir", root, "--out", path], get), 0)
            with open(path) as f:
                self.assertEqual(json.load(f), json.loads(out.getvalue()))

    def test_testnet_is_refused(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            mo.main(["--network", "stellar:testnet", "--dir", "x"])


if __name__ == "__main__":
    unittest.main()
