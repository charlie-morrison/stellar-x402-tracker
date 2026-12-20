#!/usr/bin/env python3
"""Are a payer and its seller joined by account creation? A check on the seller-side x402 history.

    python3 links.py --network stellar:pubnet --data data --listed listed/listed-stellar-pubnet.txt [--out f.json]

Every Stellar account starts with a `create_account` operation that names its funder. If the seller funded the
payer, the payer funded the seller, or one account funded both, the two are linked: often a seller testing its own
endpoint, sometimes one operator on both sides. A link is not proof of anything, but such a payment is not
independent demand either, so the x402 history is reported twice: all x402 payments, and those whose payer and
seller are not linked.

Creators are read once per account (`/accounts/<a>/operations?order=asc&limit=1`) and kept in
`<data>/<network>/creators.json`; an account whose first operation is not `create_account` (or that Horizon does not
know) gets null. Exit 0 ok · 3 Horizon unreachable (the cache keeps what was read).
"""
import argparse
import json
import os
import sys
import time

import classify
import history
import horizon

KINDS = ("seller_created_payer", "payer_created_seller", "same_creator")


def creator_of(network, account, get=horizon.get):
    recs = get(f"{horizon.HORIZON[network]}/accounts/{account}/operations?order=asc&limit=1")["_embedded"]["records"]
    if recs and recs[0].get("type") == "create_account" and recs[0].get("account") == account:
        return recs[0].get("funder")
    return None


def link(payer, seller, creators):
    """The kind of creation link between payer and seller, or None."""
    cp, cs = creators.get(payer), creators.get(seller)
    if cp is not None and cp == seller:
        return "seller_created_payer"
    if cs is not None and cs == payer:
        return "payer_created_seller"
    if cp is not None and cp == cs:
        return "same_creator"
    return None


def summarize(payments, listed, creators):
    """x402 payments split into linked and independent; pairs listed busiest first. Keys counted once."""
    seen, out = set(), {"x402": 0, "x402_units": 0, "independent": 0, "independent_units": 0,
                        "linked": {k: 0 for k in KINDS}, "linked_units": 0, "independent_payers": set()}
    pairs = {}
    for p in payments:
        if p.tx in seen or classify.label(p, listed) != "x402":
            continue
        seen.add(p.tx)
        out["x402"] += 1
        out["x402_units"] += p.amount
        kind = link(p.payer, p.payee, creators)
        if kind is None:
            out["independent"] += 1
            out["independent_units"] += p.amount
            out["independent_payers"].add(p.payer)
            continue
        out["linked"][kind] += 1
        out["linked_units"] += p.amount
        pr = pairs.setdefault((p.payer, p.payee), {"payer": p.payer, "seller": p.payee, "link": kind, "payments": 0})
        pr["payments"] += 1
    for k in ("x402_units", "independent_units", "linked_units"):
        out[k] = classify.fmt_amount(out[k])
    out["independent_payers"] = len(out["independent_payers"])
    out["linked_pairs"] = sorted(pairs.values(), key=lambda r: (-r["payments"], r["payer"], r["seller"]))
    return out


def load_creators(path):
    return json.load(open(path)) if os.path.exists(path) else {}


def fill_creators(network, accounts, cache, get=horizon.get, pause=0.15):
    """Read the creator of every account not in `cache` yet (mutates and returns it)."""
    for a in sorted(accounts):
        if a in cache:
            continue
        cache[a] = creator_of(network, a, get)
        time.sleep(pause)
    return cache


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--network", required=True, choices=classify.NETWORKS)
    ap.add_argument("--data", required=True)
    ap.add_argument("--listed", required=True)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    d = os.path.join(a.data, a.network.replace(":", "-"))
    with open(a.listed) as f:
        listed = {l.split("#")[0].strip() for l in f if l.split("#")[0].strip()}
    payments = [p for p, _ in history.load_rows(os.path.join(d, "payments.jsonl"))]
    cpath = os.path.join(d, "creators.json")
    cache = load_creators(cpath)
    try:
        fill_creators(a.network, {x for p in payments for x in (p.payer, p.payee)}, cache)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": f"{type(e).__name__}: {e}"[:300]}))
        return 3
    finally:
        with open(cpath, "w") as f:
            json.dump(cache, f, indent=1, sort_keys=True)
    out = dict(network=a.network, **summarize(payments, listed, cache))
    if a.out:
        with open(a.out, "w") as f:
            json.dump(out, f, indent=1)
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
