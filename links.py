#!/usr/bin/env python3
"""Are a payer and its seller joined by account creation? A check on the seller-side x402 history.

    python3 links.py --network stellar:pubnet --data data --listed listed/listed-stellar-pubnet.txt [--out f.json]

Every Stellar account starts with a `create_account` operation that names its funder. If the seller funded the
payer, the payer funded the seller, or one account funded both, the two are linked: often a seller testing its own
endpoint, sometimes one operator on both sides. A link is not proof of anything, but such a payment is not
independent demand either, so the x402 history is split the way seller.py splits one seller's payments:

  linked        one of the three links above, or the same through other accounts: the seller created an account that
                created the payer (or the other way round), up to STEPS creations apart. An ancestor that both merely
                share further up is not a link: it is often a service that creates accounts for everybody;
  independent   both creators are known and there is no such link (`not_linked` in seller.py);
  not_known     a creator could not be read, so nothing is claimed.

Creators are read once per account (`/accounts/<a>/operations?order=asc&limit=1`), then the creators of those, and kept in
`<data>/<network>/creators.json`; an account whose first operation is not `create_account` (or that Horizon does not
know) gets null. A contract address (C..., e.g. a smart account) is not a Horizon account (HTTP 400) and has no
`create_account`, so it gets null without a request; its payments are `not_known`, and `contract_payer_payments` counts them.
`by_known_facilitator` says how many of the payments a facilitator from history.FACILITATORS submitted.
Exit 0 ok · 3 Horizon unreachable (the cache keeps what was read; the error goes to stderr).
"""
import argparse
import json
import os
import sys
import time

import classify
import history
import horizon

STEPS = 4  # how many creations up from an account the check follows
KINDS = ("seller_created_payer", "payer_created_seller", "same_creator", "seller_above_payer", "payer_above_seller")


def creator_of(network, account, get=horizon.get):
    if account.startswith("C"):  # contract: no create_account, and /accounts/C... is HTTP 400
        return None
    recs = get(f"{horizon.HORIZON[network]}/accounts/{account}/operations?order=asc&limit=1")["_embedded"]["records"]
    if recs and recs[0].get("type") == "create_account" and recs[0].get("account") == account:
        return recs[0].get("funder")
    return None


def ancestors(account, creators):
    """The account's creator, that one's creator, and so on: at most STEPS, fewer when a creator is not known."""
    out = []
    while len(out) < STEPS and creators.get(account) is not None:
        account = creators[account]
        out.append(account)
    return out


def link(payer, seller, creators):
    """The kind of creation link between payer and seller, or None."""
    cp, cs = creators.get(payer), creators.get(seller)
    if cp is not None and cp == seller:
        return "seller_created_payer"
    if cs is not None and cs == payer:
        return "payer_created_seller"
    if cp is not None and cp == cs:
        return "same_creator"
    if seller in ancestors(payer, creators):
        return "seller_above_payer"
    if payer in ancestors(seller, creators):
        return "payer_above_seller"
    return None


def summarize(payments, listed, creators):
    """x402 payments split into linked and independent; pairs listed busiest first. Keys counted once."""
    seen, out = set(), {"x402": 0, "x402_units": 0, "independent": 0, "independent_units": 0,
                        "linked": {k: 0 for k in KINDS}, "linked_units": 0, "independent_payers": set(),
                        "contract_payer_payments": 0,
                        "not_known": 0, "not_known_units": 0, "not_known_payers": set(), "by_known_facilitator": 0}
    pairs, who = {}, {}
    for p in payments:
        if p.tx in seen or classify.label(p, listed) != "x402":
            continue
        seen.add(p.tx)
        out["x402"] += 1
        out["x402_units"] += p.amount
        if p.payer.startswith("C"):
            out["contract_payer_payments"] += 1
        if p.facilitator in history.FACILITATORS[p.network]:
            out["by_known_facilitator"] += 1
        kind = link(p.payer, p.payee, creators)
        if kind is None and (creators.get(p.payer) is None or creators.get(p.payee) is None):
            out["not_known"] += 1
            out["not_known_units"] += p.amount
            out["not_known_payers"].add(p.payer)
            continue
        if kind is None:
            out["independent"] += 1
            out["independent_units"] += p.amount
            out["independent_payers"].add(p.payer)
            w = who.setdefault(p.payer, {"payer": p.payer, "payments": 0, "sellers": set()})
            w["payments"] += 1
            w["sellers"].add(p.payee)
            continue
        out["linked"][kind] += 1
        out["linked_units"] += p.amount
        pr = pairs.setdefault((p.payer, p.payee), {"payer": p.payer, "seller": p.payee, "link": kind, "payments": 0})
        pr["payments"] += 1
    for k in ("x402_units", "independent_units", "linked_units", "not_known_units"):
        out[k] = classify.fmt_amount(out[k])
    for k in ("independent_payers", "not_known_payers"):
        out[k] = len(out[k])
    out["independent_by_payer"] = sorted((dict(w, sellers=sorted(w["sellers"])) for w in who.values()),
                                         key=lambda w: (-w["payments"], w["payer"]))
    out["linked_pairs"] = sorted(pairs.values(), key=lambda r: (-r["payments"], r["payer"], r["seller"]))
    return out


def load_creators(path):
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


def fill_creators(network, accounts, cache, get=None, pause=0.15):
    """Read the creator of every account not in `cache` yet (mutates and returns it)."""
    get = get or horizon.get
    for a in sorted(accounts):
        if a in cache:
            continue
        cache[a] = creator_of(network, a, get)
        time.sleep(pause)
    return cache


def fill_chains(network, accounts, cache, get=None, pause=0.15):
    """fill_creators for `accounts`, then for the accounts that created them, up to STEPS levels."""
    level = set(accounts)
    for _ in range(STEPS):
        fill_creators(network, level, cache, get, pause)
        level = {cache[a] for a in level if cache[a] is not None}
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
        fill_chains(a.network, {x for p in payments for x in (p.payer, p.payee)}, cache)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": f"{type(e).__name__}: {e}"[:300]}), file=sys.stderr)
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
