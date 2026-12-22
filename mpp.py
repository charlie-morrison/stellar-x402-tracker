#!/usr/bin/env python3
"""MPP session payments on Stellar: channels opened and settled, read from contract events.

    python3 mpp.py --network stellar:pubnet|stellar:testnet [--rpc URL] [--out FILE]

MPP's Stellar session intent runs on the one-way payment channel contract (stellar-experimental/one-way-channel,
used by @stellar/mpp). A channel announces itself with an `open` event whose data is a map with exactly the keys
amount, commitment_key, from, refund_waiting_period, to, token; it pays its recipient with `withdraw` events
(map: amount, to) when the recipient settles or closes. Horizon does not serve contract events, so this reads
Stellar RPC `getEvents` over the RPC's whole retention window (7 days on the public RPCs, 10,000 ledgers per
request).

What counts: a channel only from an open event of that exact shape; a payment only from a withdraw of a channel
opened in the window, paid to the recipient that channel named, for more than 0. A withdraw from a contract whose
open event is older than the window is reported as `withdraw_unmatched`, not counted. MPP *charge* payments are
plain token transfers with no on-chain marker, so they are not counted here (README, Limits).

Exit 0 ok · 3 RPC unreachable or answered in an unexpected shape.
"""
import argparse
import json
import sys
import time
import urllib.request

import classify
import scval

RPC = {"stellar:pubnet": "https://soroban-rpc.mainnet.stellar.gateway.fm",
       "stellar:testnet": "https://soroban-testnet.stellar.org"}
# Stellar Asset Contracts of USDC and XLM, as @stellar/mpp lists them (README, Constants)
TOKENS = {"stellar:pubnet": {"CCW67TSZV3SSS2HXMBQ5JFGCKJNXKZM7UQUWUZPUTHXSTZLEO7SJMI75": "USDC",
                             "CAS3J7GYLGXMF6TDJBBYYSE3HQ6BBSMLNUQ34T6TZMYMW2EVH34XOWMA": "XLM"},
          "stellar:testnet": {"CBIELTK6YBZJU5UP2WWQEUCYKLPU6AUNZ2BQ4WWFEIE3USCIHMXQDAMA": "USDC",
                              "CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC": "XLM"}}
KNOWN = {"USDC", "XLM"}  # both 7 decimals; other tokens are shown in base units (their decimals are not read)
OPEN_KEYS = {"amount", "commitment_key", "from", "refund_waiting_period", "to", "token"}
WITHDRAW_KEYS = {"amount", "to"}
LEDGERS_PER_REQUEST = 10_000
START_MARGIN = 20  # the oldest ledger moves on (one every ~5 s) before the next request, or on another RPC node


def _addr(v, prefixes="GC"):
    return isinstance(v, str) and len(v) == 56 and v[0] in prefixes


def channels(open_events):
    """contractId -> channel dict, for open events with the exact one-way-channel shape. Returns (channels, skipped)."""
    out, skipped = {}, 0
    for e in open_events:
        try:
            v = scval.decode(e["value"])
        except ValueError:
            skipped += 1
            continue
        if (not isinstance(v, dict) or set(v) != OPEN_KEYS or not _addr(v["from"]) or not _addr(v["to"])
                or not _addr(v["token"], "C") or not isinstance(v["amount"], int) or v["amount"] < 0):
            skipped += 1
            continue
        out[e["contractId"]] = {"from": v["from"], "to": v["to"], "token": v["token"], "deposit": v["amount"],
                                "at": e["ledgerClosedAt"], "tx": e["txHash"]}
    return out, skipped


def settlements(withdraw_events, chans):
    """Payments to the recipient out of known channels. Returns (rows, unmatched)."""
    rows, seen, unmatched = [], set(), 0
    for e in withdraw_events:
        try:
            v = scval.decode(e["value"])
        except ValueError:
            continue
        if not isinstance(v, dict) or set(v) != WITHDRAW_KEYS:
            continue
        c = chans.get(e["contractId"])
        if c is None:
            unmatched += 1
            continue
        if v["to"] != c["to"] or not isinstance(v["amount"], int) or v["amount"] <= 0:
            continue
        if e["id"] in seen:
            continue
        seen.add(e["id"])
        rows.append({"id": e["id"], "channel": e["contractId"], "token": c["token"], "payer": c["from"],
                     "payee": v["to"], "amount": v["amount"], "at": e["ledgerClosedAt"], "tx": e["txHash"]})
    return rows, unmatched


def summarize(chans, rows, network):
    if network not in classify.NETWORKS:
        raise ValueError(f"unknown network {network}")
    names = TOKENS[network]
    by_token = {}
    for r in rows:
        t = by_token.setdefault(names.get(r["token"], r["token"]), {"payments": 0, "volume": 0})
        t["payments"] += 1
        t["volume"] += r["amount"]
    return {"network": network, "channels_opened": len(chans),
            "funders": len({c["from"] for c in chans.values()}),
            "recipients": len({c["to"] for c in chans.values()}),
            "channels_settled": len({r["channel"] for r in rows}),
            "payments": len(rows),
            "by_token": {k: ({"payments": v["payments"], "volume": classify.fmt_amount(v["volume"])} if k in KNOWN
                             else {"payments": v["payments"], "volume_base_units": v["volume"]})
                         for k, v in sorted(by_token.items())}}


def rpc_call(url, method, params=None, tries=3):
    body = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params:
        body["params"] = params
    for i in range(tries):
        try:
            req = urllib.request.Request(url, json.dumps(body).encode(),
                                         {"Content-Type": "application/json", "User-Agent": "stellar-x402-tracker"})
            with urllib.request.urlopen(req, timeout=60) as r:
                d = json.load(r)
            if "error" in d:
                raise RuntimeError(str(d["error"])[:200])
            return d["result"]
        except Exception:  # noqa: BLE001
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))
    return None


def scan(url, topic, call=rpc_call, pause=0.3, more_topics=False):
    """Every contract event with this single symbol topic in the RPC's retention window (`more_topics`: as the
    first of several topics). Returns (events, first_ledger, last_ledger)."""
    h = call(url, "getHealth")
    start = h["oldestLedger"] + START_MARGIN
    flt = {"type": "contract", "topics": [[scval.symbol_b64(topic)] + (["**"] if more_topics else [])]}
    params = {"startLedger": start, "filters": [flt], "pagination": {"limit": 1000}}
    events, last = [], start
    for _ in range(200):
        r = call(url, "getEvents", params)
        events += r["events"]
        cursor = r.get("cursor")
        last = int(cursor.split("-")[0]) >> 32 if cursor else r["latestLedger"]
        if last >= r["latestLedger"] - 1 and len(r["events"]) < 1000:
            break
        params = {"filters": [flt], "pagination": {"limit": 1000, "cursor": cursor}}
        time.sleep(pause)
    else:
        raise RuntimeError("too many pages")
    return events, start, last


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--network", required=True, choices=classify.NETWORKS)
    ap.add_argument("--rpc")
    ap.add_argument("--out", help="write the settled payments as JSON lines")
    a = ap.parse_args()
    url = a.rpc or RPC[a.network]
    try:
        opens, first, last = scan(url, "open")
        withdraws, _, _ = scan(url, "withdraw")
    except Exception as e:  # noqa: BLE001
        print("rpc failed:", type(e).__name__, str(e)[:200], file=sys.stderr)
        return 3
    chans, skipped = channels(opens)
    rows, unmatched = settlements(withdraws, chans)
    s = summarize(chans, rows, a.network)
    s.update({"ledgers": [first, last], "open_events_other_shape": skipped, "withdraw_unmatched": unmatched,
              "first_open": min((c["at"] for c in chans.values()), default=None),
              "last_payment": max((r["at"] for r in rows), default=None)})
    if a.out:
        with open(a.out, "w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
    print(json.dumps(s, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
