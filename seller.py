#!/usr/bin/env python3
"""Check one x402 seller: who pays it, and are the payers independent of it?

    python3 seller.py --network stellar:pubnet --address G... [--max-pages 5] [--max-payers 40] [--out f.json]

Works for any Stellar account, listed in the Bazaar or not. Reads the account's own operations from Horizon, newest
first, and sorts every successful `transfer` of Circle USDC into it:

  self / dust        the account paying itself / under 0.001 USDC: counted apart, as everywhere in this repo;
  facilitator        a known facilitator paid the fee;
  other_sponsor      another third account paid it. Both have the shape of an x402 settlement: the payer authorized the
                     transfer and somebody else submitted it. Both are `settled`. Whoever runs the relay, the question
                     here is who the payer is, and a seller's own relay does not make its payers less real;
  payer_paid, seller_paid    see feepayers.py: ordinary transfers, shown, never added to `settled`.

Then every settled payer gets one of three answers, from who created the two accounts (links.py):

  linked       the seller created the payer, the payer created the seller, or one account created both; also when the
               seller created an account that created the payer (or the other way round), up to links.STEPS creations;
  not_linked   both creators are known and none of the above holds;
  not_known    a creator could not be read: a contract (C...), an account Horizon shows no `create_account` for
               (public Horizon's history starts on 21.11.2025, read 29.12.2026), or a payer past --max-payers. Never counted
               as independent.

The check sees who created an account, not who sent it money later, and a creator that both sides share only further
up is not called a link.
Exit 0 ok · 2 not a G... account address · 3 Horizon unreachable · 4 no such account on this network.
"""
import argparse
import json
import sys
import time
import urllib.error

import bazaar
import classify
import feepayers
import history
import horizon
import links

STATES = ("linked", "not_linked", "not_known")
SETTLED = ("facilitator", "other_sponsor")  # a third account paid the fee


def crawl(network, seller, max_pages=5, get=horizon.get, pause=0.3):
    """The account's USDC transfers in, newest operations first; returns (rows, pages read, reached the start?)."""
    rows, cur = [], ""
    for page_no in range(1, max_pages + 1):
        page = get(f"{horizon.HORIZON[network]}/accounts/{seller}/operations?order=desc&limit={history.PAGE}"
                   "&join=transactions" + (f"&cursor={cur}" if cur else ""))
        recs = page["_embedded"]["records"]
        rows += feepayers.transfers_in(network, seller, recs)
        if len(recs) < history.PAGE:
            return rows, page_no, True
        cur = recs[-1]["paging_token"]
        time.sleep(pause)
    return rows, max_pages, False


def settled_payers(seller, rows, known):
    """Distinct payers of the settled rows, busiest first (then by address)."""
    n = {}
    for key, (fee, sender, units, _at) in unique(rows).items():
        if counts(seller, fee, sender, units, known) in SETTLED:
            n[sender] = n.get(sender, 0) + 1
    return sorted(n, key=lambda a: (-n[a], a))


def unique(rows):
    """{key: (fee payer, sender, units, time)}: the same transfer on two overlapping pages is one transfer."""
    out = {}
    for fee, sender, units, at, key in rows:
        out.setdefault(key, (fee, sender, units, at))
    return out


def counts(seller, fee, sender, units, known):
    """'self', 'dust' or the feepayers kind of one transfer."""
    if sender == seller:
        return "self"
    if units < classify.DUST_FLOOR:
        return "dust"
    return feepayers.fee_kind(fee, sender, seller, known)


def state(payer, seller, creators):
    """(state, kind of link or None) for a payer of `seller`."""
    kind = links.link(payer, seller, creators)
    if kind:
        return "linked", kind
    if creators.get(payer) is None or creators.get(seller) is None:
        return "not_known", None
    return "not_linked", None


def report(seller, rows, creators, known):
    out = {"seller": seller, "transfers_in": 0, "self": 0, "dust": 0, **{k: 0 for k in feepayers.KINDS},
           "settled": 0, "settled_usdc": 0, "first": None, "last": None,
           **{s: {"payments": 0, "usdc": 0, "payers": 0} for s in STATES}, "payers": []}
    payers = {}
    for fee, sender, units, at in unique(rows).values():
        out["transfers_in"] += 1
        kind = counts(seller, fee, sender, units, known)
        out[kind] += 1
        if kind not in SETTLED:
            continue
        out["settled"] += 1
        out["settled_usdc"] += units
        out["first"] = min(out["first"] or at, at)
        out["last"] = max(out["last"] or at, at)
        p = payers.setdefault(sender, {"payer": sender, "payments": 0, "usdc": 0, "first": at, "last": at})
        p["payments"] += 1
        p["usdc"] += units
        p["first"], p["last"] = min(p["first"], at), max(p["last"], at)
    for p in sorted(payers.values(), key=lambda p: (-p["payments"], p["payer"])):
        p["state"], p["link"] = state(p["payer"], seller, creators)
        s = out[p["state"]]
        s["payments"] += p["payments"]
        s["usdc"] += p["usdc"]
        s["payers"] += 1
        out["payers"].append(dict(p, usdc=classify.fmt_amount(p["usdc"])))
    for s in STATES:
        out[s]["usdc"] = classify.fmt_amount(out[s]["usdc"])
    out["settled_usdc"] = classify.fmt_amount(out["settled_usdc"])
    return out


def check(network, seller, max_pages=5, max_payers=40, get=horizon.get, pause=0.3):
    known = history.FACILITATORS[network]
    rows, pages, complete = crawl(network, seller, max_pages, get, pause)
    payers = settled_payers(seller, rows, known)[:max_payers]
    creators = links.fill_chains(network, {seller, *payers}, {}, get, pause) if payers else {}
    return dict(network=network, pages=pages, complete=complete, **report(seller, rows, creators, known))


def main(argv=None, get=horizon.get, pause=0.3):
    ap = argparse.ArgumentParser()
    ap.add_argument("--network", required=True, choices=classify.NETWORKS)
    ap.add_argument("--address", required=True)
    ap.add_argument("--max-pages", type=int, default=5)
    ap.add_argument("--max-payers", type=int, default=40)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    if not (a.address.startswith("G") and bazaar.valid_strkey(a.address)):
        print("not a Stellar account address (G..., 56 characters, valid checksum)", file=sys.stderr)
        return 2
    try:
        out = check(a.network, a.address, a.max_pages, a.max_payers, get, pause)
    except urllib.error.HTTPError as e:
        print(f"Horizon answered HTTP {e.code}", file=sys.stderr)
        return 4 if e.code == 404 else 3
    except Exception as e:  # noqa: BLE001
        print(f"Horizon unreachable: {type(e).__name__}", file=sys.stderr)
        return 3
    if a.out:
        with open(a.out, "w") as f:
            json.dump(out, f, indent=1)
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
