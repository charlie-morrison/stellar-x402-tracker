#!/usr/bin/env python3
"""History of x402 payments to the Bazaar-listed sellers, read from each seller's side, resumable, per UTC day.

    python3 history.py --network stellar:pubnet --listed listed/listed-stellar-pubnet.txt --data data [--max-pages 50]

Reading every facilitator transaction costs one request per transaction (index.py). The seller's side is cheaper:
`/accounts/<payee>/operations?join=transactions` returns 200 operations per request, each with its decoded token
movements and its transaction (so the fee payer is known without another request). Measured 17.12.2026 on mainnet.

A row is kept only if all of these hold (anything else is not an x402 payment we can vouch for):
  - a successful `invoke_host_function` operation,
  - a `transfer` of USDC from the network's real USDC issuer (Circle), not any asset that calls itself USDC,
  - to the listed payee,
  - in a transaction whose fee a third account paid: a known facilitator or any other relay, not the payer and not the
    seller (a seller swapping on a DEX pays its own fee). seller.py counts by the same rule. Until 29.12.2026 only the
    known facilitator counted here, which left out more than half of the payments: one seller runs its own relay.
Row keys are `<tx>:<op index>:<change index>`, the same keys index.py builds, so the two never double count.

State lives in `<data>/<network>/`: `cursors.json` (last paging token per payee), `payments.jsonl` (one row per
line) and `daily.json` (classify.summarize per UTC day). A rerun continues from the cursors; cursors saved under another
counting rule (`_rule`) are dropped, so every seller is read again from its first operation.
Exit 0 ok · 3 Horizon unreachable (cursors saved up to the last full page).
"""
import argparse
import json
import os
import sys
import time

import classify
import horizon

USDC_ISSUER = {net: horizon.ISSUERS[(net, "USDC")] for net in classify.NETWORKS}
FACILITATORS = {"stellar:pubnet": {"GA5SXMFJTUPTZRIEKM6XZLCYOZRMUEE6KGAHL3GXDBG64DYOUIWYIF3M"},
                "stellar:testnet": {"GC6CSXBV4C6RL3HEDTW57KXYXSSXKAWKGYDEOSATXM3XNKXSR2VRYN3K",
                                    "GC5OLUZ4WANPN6VT7YGTK2SRMZG762KOVKJXHWIO4K57UBASO2FMNRET"}}
PAGE = 200
RULE = "fee paid by a third account"  # kept in cursors.json: a page read under another rule must be read again


def op_index(op_id):
    """Horizon operation ids are TOIDs: the low 12 bits are the operation's 1-based place in its transaction."""
    return (int(op_id) & 0xFFF) - 1


def third_party(fee_payer, sender, payee, facilitators):
    """Did a third account submit the transfer? The same answer as feepayers.fee_kind() in seller.SETTLED; a fee payer
    Horizon did not name is not counted."""
    return bool(fee_payer) and (fee_payer in facilitators or fee_payer not in (sender, payee))


def rows_from_payee_ops(network, payee, records, facilitators):
    """[(Payment, created_at)] for the x402 payments to `payee` in one page of joined operations."""
    out = []
    for op in records:
        if op.get("type") != "invoke_host_function" or not op.get("transaction_successful"):
            continue
        tx = op.get("transaction") or {}
        payer_of_fee = tx.get("fee_account") or tx.get("source_account", "")
        for j, ch in enumerate(op.get("asset_balance_changes") or []):
            if (ch.get("type") != "transfer" or ch.get("asset_code") != "USDC"
                    or ch.get("asset_issuer") != USDC_ISSUER[network] or ch.get("to") != payee
                    or not third_party(payer_of_fee, ch.get("from"), payee, facilitators)):
                continue
            p = classify.Payment(network=network, tx=f"{op['transaction_hash']}:{op_index(op['id'])}:{j}",
                                 payer=ch["from"], payee=payee, amount=horizon.amount_units(ch["amount"]),
                                 facilitator=payer_of_fee)
            out.append((p, op["created_at"]))
    return out


def daily(rows, listed, network):
    """{UTC day: summary} for (Payment, created_at) rows; days sorted, volumes as exact strings."""
    by_day = {}
    for p, at in rows:
        by_day.setdefault(at[:10], []).append(p)
    out = {}
    for day in sorted(by_day):
        s = classify.summarize(by_day[day], listed, network)
        for k in ("clean_volume", "x402_volume", "relay_volume"):
            s[k] = classify.fmt_amount(s[k])
        out[day] = s
    return out


def months(daily_summary):
    """[(YYYY-MM, x402 payments, x402 volume units)] from daily(). Payers and payees are not additive across days,
    so a month carries counts and volume only."""
    out = {}
    for day, s in daily_summary.items():
        c, v = out.get(day[:7], (0, 0))
        out[day[:7]] = (c + s["x402"], v + horizon.amount_units(s["x402_volume"]))
    return [(m, c, v) for m, (c, v) in sorted(out.items())]


def load_rows(path):
    rows, seen = [], set()
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                r = json.loads(line)
                if r["tx"] in seen:
                    continue
                seen.add(r["tx"])
                at = r.pop("at")
                rows.append((classify.Payment(**r), at))
    return rows


def crawl(network, payees, data_dir, max_pages=50, get=horizon.get, pause=0.3):
    """Page every payee forward from its saved cursor; returns (new rows, pages read, complete?)."""
    d = os.path.join(data_dir, network.replace(":", "-"))
    os.makedirs(d, exist_ok=True)
    cpath, rpath = os.path.join(d, "cursors.json"), os.path.join(d, "payments.jsonl")
    cursors = {}
    if os.path.exists(cpath):
        with open(cpath) as f:
            cursors = json.load(f)
    if cursors.pop("_rule", None) != RULE:
        cursors = {}
    known = {p.tx for p, _ in load_rows(rpath)}
    base, facs = horizon.HORIZON[network], FACILITATORS[network]
    new, pages, complete = 0, 0, True
    try:
        for payee in sorted(payees):
            while True:
                if pages >= max_pages:
                    complete = False
                    return new, pages, complete
                cur = cursors.get(payee, "")
                page = get(f"{base}/accounts/{payee}/operations?order=asc&limit={PAGE}&join=transactions"
                           + (f"&cursor={cur}" if cur else ""))
                pages += 1
                recs = page["_embedded"]["records"]
                with open(rpath, "a") as f:
                    for p, at in rows_from_payee_ops(network, payee, recs, facs):
                        if p.tx in known:
                            continue
                        known.add(p.tx)
                        f.write(json.dumps(dict(vars(p), at=at)) + "\n")
                        new += 1
                if recs:
                    cursors[payee] = recs[-1]["paging_token"]
                    with open(cpath, "w") as f:
                        json.dump(dict(cursors, _rule=RULE), f, indent=1, sort_keys=True)
                if len(recs) < PAGE:
                    break
                time.sleep(pause)
    finally:
        rows = load_rows(rpath)
        with open(os.path.join(d, "daily.json"), "w") as f:
            json.dump(daily(rows, set(payees), network), f, indent=1)
    return new, pages, complete


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--network", required=True, choices=classify.NETWORKS)
    ap.add_argument("--listed", required=True)
    ap.add_argument("--data", default="data")
    ap.add_argument("--max-pages", type=int, default=50)
    a = ap.parse_args()
    payees = {x.strip() for x in open(a.listed) if x.strip() and not x.startswith("#")}
    try:
        new, pages, complete = crawl(a.network, payees, a.data, a.max_pages)
    except Exception as e:  # noqa: BLE001
        print("horizon unreachable:", type(e).__name__, file=sys.stderr)
        return 3
    print(json.dumps({"network": a.network, "payees": len(payees), "pages": pages, "new_rows": new,
                      "complete": complete}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
