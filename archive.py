#!/usr/bin/env python3
"""Keep MPP channel events past Stellar RPC's 7-day retention, and count over everything kept.

    python3 archive.py --network stellar:pubnet|stellar:testnet --dir DIR [--rpc URL]

The public RPCs keep contract events for 7 days. A channel opened 8 days ago that pays out today cannot be matched
from one scan, so mpp.py reports that payment as `withdraw_unmatched` and leaves it out. Run once a day (the repo's
GitHub Action does it and commits the files to the `data` branch), this appends the current window's events to
`DIR/stellar-pubnet/` or `DIR/stellar-testnet/`:

  - `open.jsonl`: open events with the exact one-way-channel shape (mpp.channels accepts them),
  - `withdraw.jsonl`: withdraw events whose data is the map {amount, to}, matched or not yet,
  - `summary.json`: mpp.summarize over everything kept, plus the ledger ranges actually scanned.

One line per event id; a rerun over the same window adds nothing. Ledger ranges are merged, so `gaps` > 0 says a
stretch was never scanned (the Action missed more than 7 days) and the totals undercount it.
Exit 0 ok · 3 RPC unreachable or odd (nothing written) · 5 a kept event differs from the RPC's event with the same id
(nothing written).
"""
import argparse
import json
import os
import sys
import time

import classify
import mpp
import scval

FIELDS = ("id", "ledger", "ledgerClosedAt", "contractId", "txHash", "topic", "value")


def is_channel_open(e):
    return bool(mpp.channels([e])[0])


def is_withdraw(e):
    try:
        v = scval.decode(e["value"])
    except ValueError:
        return False
    return isinstance(v, dict) and set(v) == mpp.WITHDRAW_KEYS


def load(path):
    store = {}
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                if line.strip():
                    e = json.loads(line)
                    store[e["id"]] = e
    return store


def merge(store, events, keep):
    """Add events that pass `keep` and are new. Returns (added, conflicts); a conflict is a kept id with other data."""
    added = conflicts = 0
    for e in events:
        if not keep(e):
            continue
        rec = {k: e[k] for k in FIELDS}
        old = store.get(rec["id"])
        if old is None:
            store[rec["id"]] = rec
            added += 1
        elif old != rec:
            conflicts += 1
    return added, conflicts


def save(path, store):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        for k in sorted(store):
            f.write(json.dumps(store[k], sort_keys=True) + "\n")
    os.replace(tmp, path)


def merge_ranges(ranges, new):
    """Union of closed ledger ranges [a, b]; adjacent ranges join."""
    out = []
    for a, b in sorted([list(r) for r in ranges] + [list(new)]):
        if out and a <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def summary(opens, withdraws, network, ranges, now):
    chans, _ = mpp.channels(list(opens.values()))
    rows, unmatched = mpp.settlements(sorted(withdraws.values(), key=lambda e: e["id"]), chans)
    s = mpp.summarize(chans, rows, network)
    s.update({"ledgers_scanned": ranges, "gaps": max(len(ranges) - 1, 0), "withdraw_unmatched": unmatched,
              "first_open": min((c["at"] for c in chans.values()), default=None),
              "last_payment": max((r["at"] for r in rows), default=None), "updated": now})
    return s


def run(network, root, url, scan=mpp.scan, now=None):
    d = os.path.join(root, network.replace(":", "-"))  # history.py's layout; no ":" in paths or URLs
    os.makedirs(d, exist_ok=True)
    opens, withdraws = load(os.path.join(d, "open.jsonl")), load(os.path.join(d, "withdraw.jsonl"))
    old = {}
    if os.path.exists(os.path.join(d, "summary.json")):
        with open(os.path.join(d, "summary.json")) as f:
            old = json.load(f)
    new_opens, first, last = scan(url, "open")
    new_withdraws, wfirst, wlast = scan(url, "withdraw")
    # the window both scans covered; the second scan starts at most a few ledgers later
    lo, hi = max(first, wfirst), min(last, wlast)
    if hi < lo:
        raise RuntimeError(f"empty window {lo}-{hi}")
    a1, c1 = merge(opens, new_opens, is_channel_open)
    a2, c2 = merge(withdraws, new_withdraws, is_withdraw)
    if c1 or c2:
        return 5, {"conflicts": c1 + c2}
    ranges = merge_ranges(old.get("ledgers_scanned", []), (lo, hi))
    s = summary(opens, withdraws, network, ranges, now or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    save(os.path.join(d, "open.jsonl"), opens)
    save(os.path.join(d, "withdraw.jsonl"), withdraws)
    tmp = os.path.join(d, "summary.json.tmp")
    with open(tmp, "w") as f:
        json.dump(s, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, os.path.join(d, "summary.json"))
    s["added"] = {"open": a1, "withdraw": a2}
    return 0, s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--network", required=True, choices=classify.NETWORKS)
    ap.add_argument("--dir", required=True)
    ap.add_argument("--rpc")
    a = ap.parse_args()
    try:
        rc, s = run(a.network, a.dir, a.rpc or mpp.RPC[a.network])
    except Exception as e:  # noqa: BLE001
        print("rpc failed:", type(e).__name__, str(e)[:200], file=sys.stderr)
        return 3
    print(json.dumps(s, indent=1))
    return rc


if __name__ == "__main__":
    sys.exit(main())
