#!/usr/bin/env python3
"""Who pays the fee for the USDC that reaches the Bazaar-listed sellers? Read from each seller's side.

    python3 feepayers.py --network stellar:pubnet --listed listed/listed-stellar-pubnet.txt [--max-pages 60] [--out f.json]

history.py and index.py count only transfers whose fee a KNOWN facilitator paid, so a facilitator nobody listed stays
invisible. This pages every listed seller's operations from the start (Horizon, join=transactions, 200 per request)
and sorts every successful SEP-41 `transfer` of Circle USDC into the seller by who paid the transaction fee:

  facilitator    a known facilitator (history.FACILITATORS) paid it: what the tracker already counts as x402;
  other_sponsor  a third account paid it: neither the sender nor the seller. Same shape as an x402 settlement
                 (someone else submits a transfer the payer authorized), but nothing names that account a
                 facilitator, so it is reported here and NOT added to the x402 numbers;
  payer_paid     the sender paid its own fee;
  seller_paid    the seller paid it (its own DEX swap, for example).

Output: one entry per fee payer with its kind, transfers, volume, distinct payers and sellers, first and last time
and one example transaction. Exit 0 ok · 3 Horizon unreachable (nothing written).
"""
import argparse
import json
import sys
import time

import classify
import history
import horizon

KINDS = ("facilitator", "other_sponsor", "payer_paid", "seller_paid")


def fee_kind(fee_payer, sender, seller, known):
    if fee_payer in known:
        return "facilitator"
    if fee_payer == sender:
        return "payer_paid"
    if fee_payer == seller:
        return "seller_paid"
    return "other_sponsor"


def transfers_in(network, seller, records):
    """[(fee payer, sender, units, created_at, tx key)] for every successful Circle-USDC transfer into `seller`."""
    out = []
    for op in records:
        if op.get("type") != "invoke_host_function" or not op.get("transaction_successful"):
            continue
        tx = op.get("transaction") or {}
        fee = tx.get("fee_account") or tx.get("source_account", "")
        for j, ch in enumerate(op.get("asset_balance_changes") or []):
            if (ch.get("type") != "transfer" or ch.get("asset_code") != "USDC"
                    or ch.get("asset_issuer") != history.USDC_ISSUER[network] or ch.get("to") != seller):
                continue
            out.append((fee, ch["from"], horizon.amount_units(ch["amount"]), op["created_at"],
                        f"{op['transaction_hash']}:{history.op_index(op['id'])}:{j}"))
    return out


def summarize(rows, known):
    """rows = [(seller, fee payer, sender, units, created_at, key)] -> fee payers, busiest first; keys counted once."""
    acc, seen = {}, set()
    for seller, fee, sender, units, at, key in rows:
        if key in seen:
            continue
        seen.add(key)
        s = acc.setdefault(fee, {"fee_payer": fee, "kinds": set(), "transfers": 0, "units": 0, "payers": set(),
                                 "sellers": set(), "first": at, "last": at, "example": key.split(":")[0]})
        s["kinds"].add(fee_kind(fee, sender, seller, known))
        s["transfers"] += 1
        s["units"] += units
        s["payers"].add(sender)
        s["sellers"].add(seller)
        s["first"], s["last"] = min(s["first"], at), max(s["last"], at)
    out = []
    for s in acc.values():
        kinds = sorted(s["kinds"], key=KINDS.index)
        out.append({"fee_payer": s["fee_payer"], "kind": kinds[0] if len(kinds) == 1 else "+".join(kinds),
                    "transfers": s["transfers"], "usdc": classify.fmt_amount(s["units"]),
                    "payers": len(s["payers"]), "sellers": len(s["sellers"]),
                    "first": s["first"], "last": s["last"], "example_tx": s["example"]})
    return sorted(out, key=lambda r: (-r["transfers"], r["fee_payer"]))


def totals(entries):
    """{kind: transfers} over summarize() entries (a fee payer with mixed kinds is counted under its own label)."""
    t = {}
    for e in entries:
        t[e["kind"]] = t.get(e["kind"], 0) + e["transfers"]
    return t


def crawl(network, sellers, max_pages=60, get=horizon.get, pause=0.3):
    """Every seller's operations from the start; returns (rows, pages read, complete?)."""
    base, rows, pages = horizon.HORIZON[network], [], 0
    for seller in sorted(sellers):
        cur = ""
        while True:
            if pages >= max_pages:
                return rows, pages, False
            page = get(f"{base}/accounts/{seller}/operations?order=asc&limit={history.PAGE}&join=transactions"
                       + (f"&cursor={cur}" if cur else ""))
            pages += 1
            recs = page["_embedded"]["records"]
            rows += [(seller, *t) for t in transfers_in(network, seller, recs)]
            if recs:
                cur = recs[-1]["paging_token"]
            if len(recs) < history.PAGE:
                break
            time.sleep(pause)
    return rows, pages, True


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--network", required=True, choices=classify.NETWORKS)
    ap.add_argument("--listed", required=True)
    ap.add_argument("--max-pages", type=int, default=60)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    with open(a.listed) as f:
        sellers = {l.split("#")[0].strip() for l in f if l.split("#")[0].strip()}
    known = history.FACILITATORS[a.network]
    try:
        rows, pages, complete = crawl(a.network, sellers, a.max_pages)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": f"{type(e).__name__}: {e}"[:300]}))
        return 3
    entries = summarize(rows, known)
    out = {"network": a.network, "sellers": len(sellers), "pages": pages, "complete": complete,
           "totals": totals(entries), "fee_payers": entries}
    if a.out:
        with open(a.out, "w") as f:
            json.dump(out, f, indent=1)
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
