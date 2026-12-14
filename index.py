#!/usr/bin/env python3
"""Read the latest transactions a facilitator submitted (or fee-bumped) and print honest numbers for them.

    python3 index.py --network stellar:testnet --signer GC6CSX... [--limit 20] [--listed payees.txt]

One request lists the signer's transactions, then one request per successful tx reads its operations (Horizon does
not list relayed invokes under the fee account's own operations, measured 13.12). `--listed` is a file of x402
payTo addresses (one per line) for the 'x402' label; without it every clean row is 'relay'.
Exit 0 ok · 3 Horizon unreachable.
"""
import argparse
import json
import sys
import time

import classify
import horizon


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--network", required=True, choices=classify.NETWORKS)
    ap.add_argument("--signer", required=True)
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--listed")
    a = ap.parse_args()
    listed = set()
    if a.listed:
        listed = {x.strip() for x in open(a.listed) if x.strip() and not x.startswith("#")}
    base = horizon.HORIZON[a.network]
    try:
        txs = horizon.get(f"{base}/accounts/{a.signer}/transactions?order=desc&limit={min(a.limit, 200)}")
    except Exception as e:  # noqa: BLE001
        print("horizon unreachable:", type(e).__name__, file=sys.stderr)
        return 3
    recs = txs["_embedded"]["records"]
    rows, skipped = [], 0
    for t in recs:
        if not t.get("successful"):
            skipped += 1
            continue
        ops = horizon.get(f"{base}/transactions/{t['hash']}/operations?limit=200")["_embedded"]["records"]
        rows += horizon.payments_from_ops(a.network, t["hash"], ops)
        time.sleep(0.3)
    s = classify.summarize(rows, listed, a.network)
    s["window"] = [recs[-1]["created_at"], recs[0]["created_at"]] if recs else []
    s["txs_read"], s["txs_failed"] = len(recs), skipped
    for k in ("clean_volume", "x402_volume", "relay_volume"):
        s[k] = classify.fmt_amount(s[k])
    print(json.dumps(s, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
