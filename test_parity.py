"""The live page (docs/tracker.mjs) must report exactly what the Python CLI reports.

Runs classify.summarize, horizon.amount_units and horizon.payments_from_ops next to their JS ports through
parity_cli.mjs (needs `node` on PATH) on the same inputs and fails on any difference.
    python3 -m unittest test_parity
"""
import base64
import dataclasses
import glob
import json
import os
import random
import shutil
import subprocess
import unittest

import bazaar
import classify
import gate
import history
import horizon
import links
import mpp
import scval
import seller
import test_gate
import test_seller
import wallets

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


def norm(v):
    """Python values in the shape parity_cli.mjs answers: every integer as a string."""
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return v
    if isinstance(v, int):
        return str(v)
    if isinstance(v, list):
        return [norm(x) for x in v]
    if isinstance(v, dict):
        return {k: norm(x) for k, x in v.items()}
    raise TypeError(type(v))


import base64  # noqa: E402
import struct  # noqa: E402


def _xdr_sym(s):
    raw = s.encode()
    return struct.pack(">II", 15, len(raw)) + raw + b"\0" * (-len(raw) % 4)


def _xdr_val(v):
    """Encode the few ScVal kinds a channel event uses: int -> i128, 'G…'/'C…' strkey -> address, bytes -> bytes."""
    if isinstance(v, int):
        return struct.pack(">Iq", 10, v >> 64) + struct.pack(">Q", v & ((1 << 64) - 1))
    if isinstance(v, bytes):
        return struct.pack(">II", 13, len(v)) + v + b"\0" * (-len(v) % 4)
    ver, raw = scval.strkey_raw(v)
    if ver == scval.V_ACCOUNT:
        return struct.pack(">III", 18, 0, 0) + raw
    return struct.pack(">II", 18, 1) + raw


def craft(event, fields):
    """A copy of a real event whose data is a map with these fields (keys sorted, as the contract writes them)."""
    body = struct.pack(">III", 17, 1, len(fields)) + b"".join(_xdr_sym(k) + _xdr_val(fields[k]) for k in sorted(fields))
    e = dict(event)
    e["value"] = base64.b64encode(body).decode()
    return e


def py_mpp(opens, withdraws, network):
    chans, skipped = mpp.channels(opens)
    rows, unmatched = mpp.settlements(withdraws, chans)
    try:
        summary = mpp.summarize(chans, rows, network)
    except ValueError:
        summary = "ERR"
    return norm({"chans": chans, "skipped": skipped, "rows": rows, "unmatched": unmatched, "summary": summary})


def py_decode(b64):
    try:
        return norm(scval.decode(b64))
    except ValueError:
        return "ERR"


@unittest.skipUnless(shutil.which("node"), "node not installed")
class ParityMPP(unittest.TestCase):
    with open(os.path.join(HERE, "fixtures", "mpp-events-20261218.json")) as f:
        FX = json.load(f)

    def test_decode(self):
        import base64
        import struct
        U = lambda n: struct.pack(">I", n)  # noqa: E731
        b = lambda raw: base64.b64encode(raw).decode()  # noqa: E731
        vals = [e["value"] for k in ("open", "withdraw", "pubnet_usdc_transfer_with_pool") for e in self.FX[k]]
        vals += [t for e in self.FX["pubnet_usdc_transfer_with_pool"] for t in e["topic"]]
        vals += [b(U(3) + U(7)), b(U(4) + struct.pack(">i", -5)), b(U(10) + struct.pack(">qQ", -1, (1 << 64) - 3)),
                 b(U(10) + struct.pack(">qQ", 1, 0)), b(U(9) + struct.pack(">QQ", 2, 1)), b(U(5) + struct.pack(">Q", 2**63)),
                 b(U(6) + struct.pack(">q", -2**63)), b(U(0) + U(1)), b(U(1)), b(U(13) + U(3) + b"\x01\x02\x03\x00"),
                 b(U(16) + U(1) + U(2) + U(3) + U(1) + U(3) + U(2)), b(U(16) + U(0)), b(U(17) + U(0)),
                 b(U(3) + U(7) + U(0)), b(U(3) + b"\x00"), b(U(99)), b(U(18) + U(2) + b"\0" * 40),
                 b(U(17) + U(1) + U(1) + U(3) + U(1) + U(3) + U(2)), scval.symbol_b64("close")]
        want = [py_decode(v) for v in vals]
        self.assertIn("ERR", want)
        self.assertEqual(js({"op": "mppdecode", "values": vals}), want)
        names = ["open", "withdraw", "close", "x", "abcd"]
        self.assertEqual(js({"op": "mppsymbol", "names": names}), [scval.symbol_b64(n) for n in names])

    def test_fixture_and_variants(self):
        import copy
        opens, wds = self.FX["open"], self.FX["withdraw"]
        moved = copy.deepcopy(wds[0])
        chans, _ = mpp.channels(opens)
        moved["contractId"] = next(c for c in chans if chans[c]["to"] != chans[wds[0]["contractId"]]["to"])
        moved["id"] += "x"
        wrong = copy.deepcopy(opens[0])
        wrong["value"] = wds[0]["value"]
        broken = copy.deepcopy(opens[1])
        broken["value"] = "AAAAYw=="
        real = scval.decode(opens[0]["value"])
        real["commitment_key"] = bytes.fromhex(real["commitment_key"])
        five = {k: v for k, v in real.items() if k != "commitment_key"}
        bad_opens = [craft(opens[0], five), craft(opens[0], dict(real, token=real["from"])),
                     craft(opens[0], dict(real, amount=-1))]
        w0 = wds[0]
        zero_w = craft(dict(w0, id=w0["id"] + "z"), {"amount": 0, "to": chans[w0["contractId"]]["to"]})
        two = [craft(dict(opens[0], contractId=c), dict(real, to=chans[c]["to"])) for c in list(chans)[:2]]
        cases = [(bad_opens, wds, "stellar:testnet"), (opens, [zero_w] + wds, "stellar:testnet"),
                 (two, wds, "stellar:testnet"),
                 (opens, wds, "stellar:testnet"), (opens, wds, "stellar:pubnet"), (opens, wds + wds[:1], "stellar:testnet"),
                 (opens, wds + [moved], "stellar:testnet"), (opens[1:], wds, "stellar:testnet"),
                 (opens + [wrong, broken], wds, "stellar:testnet"), ([], wds, "stellar:testnet"),
                 (opens, wds, "stellar:futurenet"), ([], [], "stellar:futurenet")]
        jobs = [{"op": "mpp", "opens": o, "withdraws": w, "network": n} for o, w, n in cases]
        want = [py_mpp(o, w, n) for o, w, n in cases]
        self.assertEqual(want[3]["summary"]["payments"], "3")  # the real fixture
        self.assertEqual([w["summary"]["channels_opened"] for w in want[:3]], ["0", "4", "2"])
        self.assertEqual(want[1]["summary"]["payments"], "3")  # the zero withdraw is not a payment
        self.assertEqual(js({"op": "batch", "jobs": jobs}), want)

    def test_scan_paging(self):
        cases = [([[[{"id": "a"}], 10_100], [[], 20_100], [[{"id": "b"}], 49_999]], 100, 50_000),
                 ([[[{"id": str(i)} for i in range(1000)], 49_999], [[{"id": "z"}], 49_999]], 100, 50_000),
                 ([[[], 5_000]], 4_000, 5_001)]
        jobs, want = [], []
        for pages, oldest, latest in cases:
            calls, it = [], iter(pages)

            def call(url, method, params=None, oldest=oldest, latest=latest, calls=calls, it=it):
                calls.append([method, params])
                if method == "getHealth":
                    return {"oldestLedger": oldest, "latestLedger": latest}
                events, end = next(it)
                return {"events": events, "cursor": f"{end << 32}-4294967295", "latestLedger": latest}
            events, first, last = mpp.scan("x", "open", call=call, pause=0)
            want.append(norm({"events": events, "first": first, "last": last,
                              "calls": [[m, p] for m, p in calls]}))
            jobs.append({"op": "mppscan", "pages": pages, "oldest": oldest, "latest": latest})
        self.assertEqual(js({"op": "batch", "jobs": jobs}), want)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class ParitySeller(unittest.TestCase):
    """docs/seller.mjs next to seller.py: the same report from the same Horizon answers, by the same requests."""

    def compare(self, cases):
        jobs, want = [], []
        for network, address, fake, pages, payers in cases:
            answers = {}

            def get(url, fake=fake, answers=answers):
                answers[url] = fake(url)
                return answers[url]
            report = seller.check(network, address, pages, payers, get, 0)
            want.append({"report": report, "calls": fake.calls})
            jobs.append({"op": "seller", "network": network, "address": address, "answers": answers, "maxPages": pages,
                         "maxPayers": payers})
        got = js({"op": "batch", "jobs": jobs})
        self.assertEqual(len(got), len(want))
        for i, (g, w) in enumerate(zip(got, want)):
            self.assertEqual(g, w, f"case {i}")
        return want

    def test_saved_operations(self):
        t = test_seller
        cases = [(t.NET, t.SELLER, t.FakeHorizon({t.SELLER: t.saved(t.SELLER)}, {t.PAYER: t.SELLER, t.SELLER: "GX"}), 5, 40),
                 (t.NET, t.S2, t.FakeHorizon({t.S2: t.saved(t.S2)}, {t.S2: "GX"}), 5, 40),
                 (t.NET, t.SELLER, t.FakeHorizon({t.SELLER: t.Paging.OPS}, t.Paging.CREATORS), 2, 40),
                 (t.NET, t.SELLER, t.FakeHorizon({t.SELLER: t.Paging.OPS}, t.Paging.CREATORS), 5, 40),
                 (t.NET, t.SELLER, t.FakeHorizon({t.SELLER: []}), 5, 40)]
        want = self.compare(cases)
        self.assertEqual([w["report"]["settled"] for w in want], [8, 8, 400, 450, 0])

    def test_random_sellers(self):
        rng, t = random.Random(20261223), test_seller
        people = ["GA", "GB", "GC", "GD", "CWALLET", t.SELLER]
        cases = []
        for _ in range(40):
            net = rng.choice(classify.NETWORKS)
            fac = sorted(history.FACILITATORS[net])[0]
            issuers = [history.USDC_ISSUER[net]] * 5 + ["GDFAKE"]
            ops = []
            for n in range(rng.randint(0, 30), 0, -1):
                o = t.op(n, rng.choice(people), rng.choice([t.SELLER] * 4 + ["GA"]),
                         rng.choice(["0.0100000", "0.0010000", "0.0009999", "12.5", "0.0000001"]),
                         rng.choice([fac, fac, fac, "GSPONSOR", "GA", t.SELLER]),
                         f"2026-12-{rng.randint(1, 23):02d}T00:00:00Z",
                         transaction_successful=rng.random() > 0.1,
                         type=rng.choice(["invoke_host_function"] * 9 + ["payment"]))
                ch = o["asset_balance_changes"][0]
                ch.update(asset_issuer=rng.choice(issuers), type=rng.choice(["transfer"] * 9 + ["mint"]),
                          asset_code=rng.choice(["USDC"] * 9 + ["EURC"]))
                if rng.random() < 0.2:  # not fee-bumped: the transaction's source paid
                    o["transaction"] = {"source_account": o["transaction"]["fee_account"]}
                o["asset_balance_changes"] = [ch] * rng.randint(1, 2)
                ops += [o] * rng.choice([1, 1, 1, 2])
            creators = {p: rng.choice([None, "GF1", "GF2", *people]) for p in people if p[0] == "G"}
            cases.append((net, t.SELLER, t.FakeHorizon({t.SELLER: ops}, creators), 5, rng.choice([1, 2, 40])))
        want = self.compare(cases)
        for s in seller.STATES:
            self.assertTrue(any(w["report"][s]["payments"] for w in want), s)

    def test_every_link_and_first_operation(self):
        t = test_seller
        people = ["GA", "GB", "GC", "GD", "GE", "GF"]
        ops = [t.op(n, p, t.SELLER) for n, p in zip(range(6, 0, -1), people)]
        first = {"GA": ("create_account", "GA", t.SELLER), "GB": ("create_account", "GB", "GBOTH"),
                 "GD": ("payment", "GD", "GBOTH"), "GE": ("create_account", "GOTHER", "GBOTH"),
                 "GF": ("create_account", "GF", "GELSE"), t.SELLER: ("create_account", t.SELLER, "GBOTH")}

        class Odd(t.FakeHorizon):
            def __call__(self, url):
                page = super().__call__(url)
                account = url.split("/accounts/")[1].split("/")[0]
                if "order=asc&limit=1" in url and account in first:
                    kind, who, funder = first[account]
                    page["_embedded"]["records"] = [{"type": kind, "account": who, "funder": funder}]
                return page
        want = self.compare([(t.NET, t.SELLER, Odd({t.SELLER: ops}), 5, 40),
                             (t.NET, t.SELLER, t.FakeHorizon({t.SELLER: ops}, {t.SELLER: "GC", "GC": "GX"}), 5, 40)])
        self.assertEqual({p["payer"]: p["link"] or p["state"] for p in want[0]["report"]["payers"]},
                         {"GA": "seller_created_payer", "GB": "same_creator", "GC": "not_known", "GD": "not_known",
                          "GE": "not_known", "GF": "not_linked"})
        self.assertEqual([p["link"] for p in want[1]["report"]["payers"] if p["payer"] == "GC"], ["payer_created_seller"])

    def test_links_through_other_accounts(self):
        t = test_seller
        chain = [t.SELLER, "GM1", "GM2", "GM3", "GFOUR", "GFIVE"]  # each created the next one
        up = {b: a for a, b in zip(chain, chain[1:])} | {t.SELLER: "GUP", "GUP": "GABOVE", "GFAR": "GX", "GX": "GABOVE"}
        payers = ["GM2", "GFOUR", "GFIVE", "GABOVE", "GFAR"]
        ops = [t.op(n, p, t.SELLER) for n, p in zip(range(5, 0, -1), payers)]
        want = self.compare([(t.NET, t.SELLER, t.FakeHorizon({t.SELLER: ops}, up), 5, 40)])
        self.assertEqual({p["payer"]: p["link"] for p in want[0]["report"]["payers"]},
                         {"GM2": "seller_above_payer", "GFOUR": "seller_above_payer", "GFIVE": None,
                          "GABOVE": "payer_above_seller", "GFAR": None})

    def test_the_page_has_words_for_every_link(self):
        with open(os.path.join(HERE, "docs", "app.mjs")) as f:
            words = f.read().split("const LINK_TEXT = {")[1].split("};")[0]
        for kind in links.KINDS:
            self.assertRegex(words, rf'\b{kind}: "no: ')

    def test_rows_out_of_order(self):
        t = test_seller
        ops = [t.op(n, "GA", t.SELLER, at=f"2026-12-0{d}T00:00:00Z") for n, d in ((3, 2), (2, 1), (1, 3))]
        self.compare([(t.NET, t.SELLER, t.FakeHorizon({t.SELLER: ops}, {"GA": "G1"}), 5, 40)])

    def test_addresses(self):
        g = test_seller.SELLER
        contract = "CCOEGPMGIO77TWTXNBAW47UGHQYLCMBWKJELZFIPN6H7NDCE3GVOLKDC"
        texts = [g, test_seller.PAYER, contract, g[:-1] + "A", g[:-1], g + "A", g.lower(), "", "G" * 56,
                 g[:20] + "1" + g[21:], g[:30] + ("A" if g[30] != "A" else "B") + g[31:]]
        want = [t.startswith("G") and bazaar.valid_strkey(t) for t in texts]
        self.assertEqual(want[:4], [True, True, False, False])
        self.assertEqual(js({"op": "accounts", "texts": texts}), want)

    def test_facilitators_are_the_same(self):
        with open(os.path.join(HERE, "docs", "seller.mjs")) as f:
            src = f.read()
        for net, known in history.FACILITATORS.items():
            for a in known:
                self.assertIn(a, src, net)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class OtherSellers(unittest.TestCase):
    """docs/seller.mjs reads links.py's own `independent_by_payer`: this seller is left out, an unknown payer gives 0."""

    def test_counts(self):
        rows = [{"payer": "GA", "payments": 5, "sellers": ["S1", "S2", "S3"]}, {"payer": "GB", "payments": 1, "sellers": ["S1"]}]
        asks = [["GA", "S1"], ["GA", "S9"], ["GB", "S1"], ["GB", "S2"], ["GC", "S1"]]
        self.assertEqual(js({"op": "others", "byPayer": rows, "asks": asks}), [2, 3, 0, 1, 0])
        self.assertEqual(js({"op": "others", "asks": asks}), [0] * 5)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class LinkText(unittest.TestCase):
    """The page's sentence about links.py's daily JSON: every payment is in exactly one group, and an older file still reads."""
    NEW = {"x402": 20, "by_known_facilitator": 6, "independent": 12, "independent_units": "0.0120000", "independent_payers": 4,
           "independent_by_payer": [{"payments": n} for n in (6, 3, 2, 1)], "linked": {"a": 4, "b": 1}, "linked_units": "0.0050000",
           "not_known": 3, "not_known_units": "0.0030000"}

    def test_sentence(self):
        one = dict(self.NEW, not_known=1, independent_payers=1, independent_by_payer=[{"payments": 12}])
        old = {k: v for k, v in self.NEW.items() if not k.startswith(("not_known", "by_known"))}
        new, single, before = js({"op": "linktext", "files": [self.NEW, one, old]})
        self.assertEqual(new, "Of 20 x402 payments in the history (6 through the facilitator below, 14 through other relays), "
                         "12 (0.0120000 USDC) come from 4 independent payers, and the three busiest of them made 11; "
                         "5 (0.0050000 USDC) come from payers linked to their seller by account creation; for 3 payments "
                         "(0.0030000 USDC) Horizon does not show who created one of the two sides, so we claim nothing")
        self.assertIn("come from 1 independent payer; 5 (", single)
        self.assertIn("; for 1 payment (", single)
        self.assertTrue(before.startswith("Of 20 x402 payments in the history, 12 ("))
        self.assertNotIn("undefined", before)
        self.assertNotIn("claim nothing", before)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class ParityGate(unittest.TestCase):
    SELLERS = [test_gate.GOOD, test_gate.LINKED, test_gate.UNKNOWN]

    def both(self, answers):
        def py(s):
            try:
                return norm(gate.ask(s, lambda method, params: answers[params["transaction"]]))
            except Exception:  # noqa: BLE001
                return "ERR"
        want = [py(s) for s in self.SELLERS]
        self.assertEqual(js({"op": "gate", "sellers": self.SELLERS, "answers": answers}), want)
        return want

    def test_saved_answers(self):
        self.assertEqual([(w["pay"], w["code"]) for w in self.both(test_gate.SAVED)],
                         [(True, None), (False, "4"), (False, "2")])

    def test_other_errors(self):
        ask = wallets.call_xdr(gate.POLICY, "would_pay", (gate.RULE, gate.WALLET, test_gate.GOOD))
        for error, want in (("HostError: Error(Contract, #3)", "3"), ("HostError: Error(Contract, #5)", None),
                            ("HostError: Error(Storage, MissingValue)", None)):
            got = self.both({**test_gate.SAVED, ask: {"error": error}})[0]
            self.assertEqual(got if want is None else got["code"], want or "ERR")

    def test_another_registry(self):
        key = wallets.call_xdr(gate.POLICY, "get_seller_policy", (gate.RULE, gate.WALLET))
        real = test_gate.SAVED[key]["results"][0]["xdr"]
        raw = scval.strkey_raw(gate.REGISTRY)[1], scval.strkey_raw(gate.WALLET)[1]
        other = base64.b64encode(base64.b64decode(real).replace(*raw)).decode()
        self.assertNotEqual(other, real)
        self.assertEqual(self.both({**test_gate.SAVED, key: {"results": [{"xdr": other}], "latestLedger": 1}}),
                         ["ERR"] * 3)

    def test_call_bytes(self):
        g, c = test_gate.GOOD, gate.WALLET
        calls = [[c, "f", []], [c, "abcd", [0, 2**32 - 1]], [c, "would_pay", [0, c, g]], [g, "f", []],
                 [c, "f", [g[:-1] + "A"]], [c, "f", ["M" + g[1:]]], [c[:-1] + "A", "f", []]]

        def py(contract, fn, args):
            try:
                return wallets.call_xdr(contract, fn, args)
            except ValueError:
                return "ERR"
        want = [py(*x) for x in calls]
        self.assertEqual([w == "ERR" for w in want], [False] * 3 + [True] * 4)
        self.assertEqual(js({"op": "callxdr", "calls": calls}), want)

    def test_same_contracts_and_reasons(self):
        with open(os.path.join(HERE, "docs", "gate.mjs")) as f:
            src = f.read()
        for name in ("REGISTRY", "POLICY", "WALLET"):
            self.assertIn(f'{name} = "{getattr(gate, name)}"', src)
        for code, reason in gate.REASONS.items():
            self.assertIn(f'{code}: "{reason}"', src)


if __name__ == "__main__":
    unittest.main()
