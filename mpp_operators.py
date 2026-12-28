#!/usr/bin/env python3
"""How many separate operators stand behind the MPP channels? A check on the archive's «N payers».

    python3 mpp_operators.py --network stellar:pubnet --dir store/mpp [--out f.json]

`archive.py` counts the addresses that opened channels. One person can open them from many: from a key, from smart
accounts, from fresh accounts made for the purpose. This joins addresses only on what the ledger states outright:

  - a payer that is a contract (C...) stands for the account that sent the transaction opening its channel;
  - two accounts that opened channels are one operator if one of them created the other (`create_account`).

Two accounts created by the same third one are NOT joined: on mainnet that third one is often an exchange or a wallet
service. So the count is an upper bound: accounts that share an owner without a creation link stay apart. In the other
direction, a relayer that sends the opening transactions for several smart accounts would join them; `by_sender` says
how many channels rest on that step.

`own_recipient` counts channels that pay an account of the same operator: one it created, one that created it, or
itself. Senders and creators are read once from Horizon and kept next to the events (`senders.json`, `creators.json`).
Mainnet only: on testnet friendbot creates nearly every account.
Exit 0 ok · 3 Horizon unreachable (the caches keep what was read, no output file is written).
"""
import argparse
import json
import os
import sys
import time

import archive
import horizon
import links
import mpp


def sender_of(network, tx, get=horizon.get):
    return get(f"{horizon.HORIZON[network]}/transactions/{tx}")["source_account"]


def actor(chan, senders):
    """The account that acted for this channel's payer."""
    return senders[chan["tx"]] if chan["from"].startswith("C") else chan["from"]


def group(accounts, creators):
    """account -> representative; two accounts share one if a chain of «created» steps among `accounts` joins them."""
    parent = {a: a for a in accounts}

    def find(a):
        while parent[a] != a:
            a = parent[a]
        return a

    for a in sorted(accounts):
        c = creators.get(a)
        if c in parent:
            parent[find(a)] = find(c)
    return {a: find(a) for a in accounts}


def summarize(chans, senders, creators):
    who = {k: actor(c, senders) for k, c in chans.items()}
    rep = group(set(who.values()), creators)
    ops = {}
    for k, c in chans.items():
        o = ops.setdefault(rep[who[k]], {"accounts": set(), "payers": set(), "recipients": set(), "channels": 0,
                                         "by_sender": 0, "own_recipient": 0})
        o["accounts"].add(who[k])
        o["payers"].add(c["from"])
        o["recipients"].add(c["to"])
        o["channels"] += 1
        o["by_sender"] += c["from"].startswith("C")
        to = c["to"]
        o["own_recipient"] += (rep.get(to) == rep[who[k]] or rep.get(creators.get(to)) == rep[who[k]]
                               or any(creators.get(a) == to and rep[a] == rep[who[k]] for a in rep))
    rows = [{k: sorted(v) if isinstance(v, set) else v for k, v in o.items()} for o in ops.values()]
    rows.sort(key=lambda o: (-o["channels"], o["accounts"]))
    return {"channels": len(chans), "payers": len({c["from"] for c in chans.values()}), "operators": len(rows),
            "by_sender": sum(o["by_sender"] for o in rows), "own_recipient": sum(o["own_recipient"] for o in rows),
            "last_open": max((c["at"] for c in chans.values()), default=None), "by_operator": rows}


def load(path):
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


def run(network, root, get=None, pause=0.15):
    get = get or horizon.get
    d = os.path.join(root, network.replace(":", "-"))
    chans, _ = mpp.channels(list(archive.load(os.path.join(d, "open.jsonl")).values()))
    paths = {n: os.path.join(d, n + ".json") for n in ("senders", "creators")}
    senders, creators = load(paths["senders"]), load(paths["creators"])
    try:
        for c in chans.values():
            if c["from"].startswith("C") and c["tx"] not in senders:
                senders[c["tx"]] = sender_of(network, c["tx"], get)
                time.sleep(pause)
        accounts = {actor(c, senders) for c in chans.values()} | {c["to"] for c in chans.values()}
        links.fill_creators(network, accounts, creators, get, pause)
    finally:
        for n, cache in (("senders", senders), ("creators", creators)):
            with open(paths[n], "w") as f:
                json.dump(cache, f, indent=1, sort_keys=True)
    return dict(network=network, **summarize(chans, senders, creators))


def main(argv=None, get=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--network", required=True, choices=["stellar:pubnet"])
    ap.add_argument("--dir", required=True)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    try:
        out = run(a.network, a.dir, get)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": f"{type(e).__name__}: {e}"[:300]}), file=sys.stderr)
        return 3
    if a.out:
        with open(a.out, "w") as f:
            json.dump(out, f, indent=1)
            f.write("\n")
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
