#!/usr/bin/env python3
"""Offline tests for archive.py on the real testnet events saved 18.12.2026, with a fake RPC scan. Exit 0 = all pass."""
import copy
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import archive  # noqa: E402
import mpp  # noqa: E402

FX = json.loads((HERE / "fixtures" / "mpp-events-20261218.json").read_text())
NET = "stellar:testnet"
fails = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


def fake_scan(lo, hi, events=FX):
    """An RPC whose retention window is ledgers lo..hi."""
    def scan(url, topic):
        return [e for e in events[topic] if lo <= e["ledger"] <= hi], lo, hi
    return scan


def files(root):
    d = os.path.join(root, "stellar-testnet")
    return {n: open(os.path.join(d, n)).read() for n in sorted(os.listdir(d))}


def lines(root, name):
    return [json.loads(x) for x in files(root)[name].splitlines()]


ALL = (6_198_000, 6_249_000)
DAY1 = (6_198_000, 6_239_651)   # opens 6,206,363 and 6,239,651; the list-shaped withdraw
DAY2 = (6_239_652, 6_249_000)   # the withdraw of the channel opened at 6,239,651 + two later channels and their withdraws

with tempfile.TemporaryDirectory() as td:
    # one scan over everything == mpp.py on the same events
    rc, s = archive.run(NET, os.path.join(td, "a"), "x", scan=fake_scan(*ALL), now="T")
    chans, _ = mpp.channels(FX["open"])
    rows, _ = mpp.settlements(FX["withdraw"], chans)
    ref = mpp.summarize(chans, rows, NET)
    check("rc 0", rc == 0)
    check("same counts as mpp.py", all(s[k] == ref[k] for k in ref))
    check("4 channels, 3 payments", (s["channels_opened"], s["payments"]) == (4, 3))
    kept_w = lines(os.path.join(td, "a"), "withdraw.jsonl")
    check("list-shaped withdraw not kept", len(kept_w) == 3 and all(archive.is_withdraw(e) for e in kept_w))
    kept_o = lines(os.path.join(td, "a"), "open.jsonl")
    check("only channel-shaped opens kept", len(kept_o) == 4)
    check("records hold exactly FIELDS", all(set(e) == set(archive.FIELDS) for e in kept_o + kept_w))
    check("sorted by id", [e["id"] for e in kept_w] == sorted(e["id"] for e in kept_w)
          and [e["id"] for e in kept_o] == sorted(e["id"] for e in kept_o))
    check("added counts", s["added"] == {"open": 4, "withdraw": 3})
    saved = json.loads(files(os.path.join(td, "a"))["summary.json"])
    check("summary.json written without 'added'", "added" not in saved and saved["payments"] == 3)
    check("one range, no gap", saved["ledgers_scanned"] == [list(ALL)] and saved["gaps"] == 0)

    # rerun over the same window: nothing new, same files
    before = files(os.path.join(td, "a"))
    rc, s = archive.run(NET, os.path.join(td, "a"), "x", scan=fake_scan(*ALL), now="T")
    check("rerun adds nothing", rc == 0 and s["added"] == {"open": 0, "withdraw": 0})
    check("rerun leaves files identical", files(os.path.join(td, "a")) == before)

    # the point of the archive: day 2 alone misses a payment whose channel opened on day 1
    rc, s2 = archive.run(NET, os.path.join(td, "b"), "x", scan=fake_scan(*DAY2), now="T")
    check("day 2 alone: 2 payments, 1 unmatched", (s2["payments"], s2["withdraw_unmatched"]) == (2, 1))
    archive.run(NET, os.path.join(td, "c"), "x", scan=fake_scan(*DAY1), now="T")
    rc, s3 = archive.run(NET, os.path.join(td, "c"), "x", scan=fake_scan(*DAY2), now="T")
    check("day 1 then day 2: 3 payments, 0 unmatched", (s3["payments"], s3["withdraw_unmatched"]) == (3, 0))
    check("day 1 then day 2 == one scan", all(s3[k] == ref[k] for k in ref))
    check("adjacent ranges join", s3["ledgers_scanned"] == [list(ALL)] and s3["gaps"] == 0)

    # a missed stretch shows up as a gap
    archive.run(NET, os.path.join(td, "d"), "x", scan=fake_scan(6_198_000, 6_239_000), now="T")
    rc, s4 = archive.run(NET, os.path.join(td, "d"), "x", scan=fake_scan(6_240_000, 6_249_000), now="T")
    check("gap counted", s4["gaps"] == 1 and s4["ledgers_scanned"] == [[6_198_000, 6_239_000], [6_240_000, 6_249_000]])

    # an open event of another shape (here: a withdraw's {amount, to} map) is not a channel and is not kept;
    # events arriving newest first are still saved in id order
    odd = copy.deepcopy(FX)
    fake = copy.deepcopy(odd["open"][0])
    fake["id"] = "0026656126112129024-0000000009"
    fake["value"] = next(e for e in FX["withdraw"] if archive.is_withdraw(e))["value"]
    odd["open"].append(fake)
    odd["open"].reverse()
    odd["withdraw"].reverse()
    rc, s7 = archive.run(NET, os.path.join(td, "g"), "x", scan=fake_scan(*ALL, events=odd), now="T")
    check("open of another shape not kept", s7["added"]["open"] == 4
          and fake["id"] not in [e["id"] for e in lines(os.path.join(td, "g"), "open.jsonl")])
    check("reversed input saved in id order", files(os.path.join(td, "g")) == files(os.path.join(td, "a")))

    # a kept event that differs from the RPC's: rc 5, nothing written
    root = os.path.join(td, "a")
    before = files(root)
    bad = copy.deepcopy(FX)
    for e in bad["withdraw"]:
        if archive.is_withdraw(e):
            e["txHash"] = "0" * 64
            break
    rc, s5 = archive.run(NET, root, "x", scan=fake_scan(*ALL, events=bad), now="T2")
    check("conflict -> rc 5", rc == 5 and s5 == {"conflicts": 1})
    check("conflict writes nothing", files(root) == before)

    # an RPC failure in the second scan writes nothing
    def broken(url, topic):
        if topic == "withdraw":
            raise RuntimeError("rpc down")
        return fake_scan(*ALL)(url, topic)
    try:
        archive.run(NET, root, "x", scan=broken, now="T3")
        raised = False
    except RuntimeError:
        raised = True
    check("rpc failure raises", raised)
    check("rpc failure writes nothing", files(root) == before)

    # the window both scans covered, not the union
    def skew(url, topic):
        return (fake_scan(6_198_000, 6_249_000) if topic == "open" else fake_scan(6_198_010, 6_248_990))(url, topic)
    rc, s6 = archive.run(NET, os.path.join(td, "e"), "x", scan=skew, now="T")
    check("range = intersection of both scans", s6["ledgers_scanned"] == [[6_198_010, 6_248_990]])

    def empty(url, topic):
        return [], 100, 99
    try:
        archive.run(NET, os.path.join(td, "f"), "x", scan=empty, now="T")
        raised = False
    except RuntimeError:
        raised = True
    check("empty window raises", raised)

check("merge_ranges overlap", archive.merge_ranges([[1, 5]], (3, 9)) == [[1, 9]])
check("merge_ranges inside", archive.merge_ranges([[1, 9]], (3, 5)) == [[1, 9]])
check("merge_ranges apart", archive.merge_ranges([[10, 20]], (1, 5)) == [[1, 5], [10, 20]])
check("merge_ranges adjacent", archive.merge_ranges([[1, 5]], (6, 7)) == [[1, 7]])
check("merge_ranges one apart", archive.merge_ranges([[1, 5]], (7, 8)) == [[1, 5], [7, 8]])

print("ALL PASS" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
