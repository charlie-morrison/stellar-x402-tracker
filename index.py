#!/usr/bin/env python3
"""Read the latest transactions a facilitator submitted (or fee-bumped) and print honest numbers for them.

    python3 index.py --network stellar:testnet --signer GC6CSX... [--limit 20] [--listed payees.txt]

One request lists the signer's transactions, then one request per successful tx reads its operations (Horizon does
not list relayed invokes under the fee account's own operations, measured 13.12). `--listed` is a file of x402
payTo addresses (one per line) for the 'x402' label; without it every clean row is 'relay'.
Four transactions are read at a time; progress goes to stderr, the numbers to stdout.
Exit 0 ok · 3 Horizon unreachable.
"""
import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import classify
import horizon

WORKERS = 4  # public Horizon allows 3,600 requests an hour per address


def read_all(recs, network, base, get=horizon.get, pause=0.3, progress=None):
    """Payment rows of the successful transactions, in the order of `recs`, and how many failed ones were skipped."""
    good = [t for t in recs if t.get("successful")]

    def one(t):
        ops = get(f"{base}/transactions/{t['hash']}/operations?limit=200")["_embedded"]["records"]
        time.sleep(pause)
        return horizon.payments_from_ops(network, t["hash"], ops)

    rows = []
    with ThreadPoolExecutor(WORKERS) as pool:
        for n, got in enumerate(pool.map(one, good), 1):
            rows += got
            if progress:
                progress(n, len(good))
    return rows, len(recs) - len(good)


def say(n, of):
    if n % 10 == 0 or n == of:
        print(f"read {n} of {of} transactions", file=sys.stderr)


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
        recs = txs["_embedded"]["records"]
        rows, skipped = read_all(recs, a.network, base, progress=say)
    except Exception as e:  # noqa: BLE001
        print("horizon unreachable:", type(e).__name__, file=sys.stderr)
        return 3
    s = classify.summarize(rows, listed, a.network)
    s["window"] = [recs[-1]["created_at"], recs[0]["created_at"]] if recs else []
    s["txs_read"], s["txs_failed"] = len(recs), skipped
    for k in ("clean_volume", "x402_volume", "relay_volume"):
        s[k] = classify.fmt_amount(s[k])
    print(json.dumps(s, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
