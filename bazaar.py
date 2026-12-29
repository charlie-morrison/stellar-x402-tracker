#!/usr/bin/env python3
"""Build the `--listed` files for index.py from the public x402 Bazaar (CDP discovery API, no key).

    python3 bazaar.py [--out DIR] [--keep DIR] [--page 1000] [--pause 2]

Pages through https://api.cdp.coinbase.com/platform/v2/x402/discovery/resources (offset/limit; the API has no
network filter, measured 13.12.2026), keeps every `accepts` entry whose network starts with `stellar:`, checks that
its `payTo` is a valid Stellar address (G... account or C... contract, with the strkey checksum), and writes one file
per network: `listed-stellar-pubnet.txt`, `listed-stellar-testnet.txt`. Each address appears once; the resources
that pay it are listed on `#` lines above it, which index.py skips.

`--keep DIR` reads the files an earlier run wrote there and keeps their addresses even if this crawl did not see them:
offset paging over a changing list can skip rows, and a seller that left the Bazaar has still been paid. So the list
only grows. The daily Action runs it this way.

Exit 0 written · 3 the API did not answer or changed shape · 4 no Stellar payee found (nothing written).
"""
import argparse
import base64
import json
import sys
import time
import urllib.request
from pathlib import Path

from horizon import HORIZON, read_json

API = "https://api.cdp.coinbase.com/platform/v2/x402/discovery/resources"
STRKEY_VERSION = {"G": 6 << 3, "C": 2 << 3}  # account id, contract id


def crc16_xmodem(data):
    crc = 0
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def valid_strkey(addr):
    """True for a well-formed G... or C... Stellar address: 56 base32 chars, right version byte, CRC16 checksum."""
    if not isinstance(addr, str) or len(addr) != 56 or addr[0] not in STRKEY_VERSION:
        return False
    try:
        raw = base64.b32decode(addr)
    except ValueError:
        return False
    if len(raw) != 35 or raw[0] != STRKEY_VERSION[addr[0]]:
        return False
    return crc16_xmodem(raw[:33]) == int.from_bytes(raw[33:], "little")


def stellar_payees(items, out=None):
    """items (Bazaar resources) -> ({network: {payTo: [resource, ...]}}, rejected count).
    Only `stellar:*` accepts count; an invalid payTo is rejected and counted, never kept.
    Pass the previous `out` to merge page after page."""
    out, rejected = ({} if out is None else out), 0
    for it in items:
        for acc in it.get("accepts") or []:
            net = acc.get("network") or ""
            if not net.startswith("stellar:"):
                continue
            pay = acc.get("payTo")
            if not valid_strkey(pay):
                rejected += 1
                continue
            res = out.setdefault(net, {}).setdefault(pay, [])
            url = it.get("resource") or ""
            if url not in res:
                res.append(url)
    return out, rejected


def render(network, payees, total, when):
    lines = [f"# x402 payTo addresses on {network} listed in the CDP Bazaar ({total} resources read, {when})",
             "# one address per line; the '#' lines above an address name the resources that pay it"]
    for pay in sorted(payees):
        # a resource is someone else's text: on one line, so it can never look like an address
        lines += [f"#   {' '.join(u.split())}" for u in sorted(payees[pay])] + [pay]
    return "\n".join(lines) + "\n"


def keep(found, folder):
    """Add the addresses of an earlier run's files to `found` ({network: {payTo: [resource]}}); returns how many."""
    n = 0
    for net in HORIZON:
        path = Path(folder) / f"listed-{net.replace(':', '-')}.txt"
        for line in path.read_text().splitlines() if path.exists() else []:
            addr = line.strip()
            if valid_strkey(addr) and addr not in found.get(net, {}):
                found.setdefault(net, {})[addr] = ["(not seen in this crawl, listed before)"]
                n += 1
    return n


def get(url, tries=3, timeout=60, wait=2):
    """GET a JSON page with a short retry: a full crawl is about 60 requests and one reset must not end it."""
    req = urllib.request.Request(url, headers={"User-Agent": "stellar-x402-tracker/0.1", "Accept": "application/json",
                                               "Accept-Encoding": "gzip"})
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return read_json(r)
        except Exception:  # noqa: BLE001
            if i == tries - 1:
                raise
            time.sleep(wait * (i + 1))
    return None


def crawl(page, pause):
    """Page through the whole Bazaar, keeping only the Stellar payees of each page (a full page set is ~200 MB of
    JSON, measured 16.12.2026). -> (found, rejected, resources read, total)."""
    found, rejected, offset, total = {}, 0, 0, None
    while total is None or offset < total:
        d = get(f"{API}?limit={page}&offset={offset}")
        batch = d["items"]
        total = d["pagination"]["total"]
        if not batch:
            break
        _, bad = stellar_payees(batch, found)
        rejected += bad
        offset += len(batch)
        print(f"read {offset}/{total} · stellar payees so far {sum(len(v) for v in found.values())}",
              file=sys.stderr, flush=True)
        time.sleep(pause)
    return found, rejected, offset, total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=".")
    ap.add_argument("--keep", help="folder with the files of an earlier run")
    ap.add_argument("--page", type=int, default=1000)
    ap.add_argument("--pause", type=float, default=2.0)
    a = ap.parse_args()
    try:
        found, rejected, read, total = crawl(a.page, a.pause)
    except Exception as e:  # noqa: BLE001
        print("bazaar unreachable or changed:", type(e).__name__, e, file=sys.stderr)
        return 3
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    seen = {n: len(p) for n, p in sorted(found.items())}
    kept = keep(found, a.keep) if a.keep else 0
    print(json.dumps({"resources_read": read, "total": total, "rejected_payto": rejected, "payees": seen,
                      "kept_from_before": kept}, indent=1))
    if not seen:  # the old list must not hide an empty crawl
        return 4
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for net, payees in found.items():
        (out / f"listed-{net.replace(':', '-')}.txt").write_text(render(net, payees, read, when))
    return 0


if __name__ == "__main__":
    sys.exit(main())
