#!/usr/bin/env python3
"""Offline tests for bazaar.py (no network): python3 test_bazaar.py"""
import contextlib
import gzip
import io
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bazaar as bz  # noqa: E402

fails = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


# Real addresses read on Horizon: the mainnet Channels fee account and a testnet x402.org signer.
G1 = "GA5SXMFJTUPTZRIEKM6XZLCYOZRMUEE6KGAHL3GXDBG64DYOUIWYIF3M"
G2 = "GC6CSXBV4C6RL3HEDTW57KXYXSSXKAWKGYDEOSATXM3XNKXSR2VRYN3K"
USDC_SAC = "CCW67TSZV3SSS2HXMBQ5JFGCKJNXKZM7UQUWUZPUTHXSTZLEO7SJMI75"  # mainnet USDC contract

check("valid account", bz.valid_strkey(G1) and bz.valid_strkey(G2))
check("valid contract", bz.valid_strkey(USDC_SAC))
flip = G1[:20] + ("A" if G1[20] != "A" else "B") + G1[21:]
check("one changed char fails the checksum", not bz.valid_strkey(flip))
check("contract prefix on an account body fails", not bz.valid_strkey("C" + G1[1:]))
check("secret seed prefix rejected", not bz.valid_strkey("S" + G1[1:]))
# Same first letter 'G' (top 5 bits of the version byte) but a wrong low 3 bits, with a CORRECT checksum:
# only the version-byte check can refuse it.
import base64  # noqa: E402
_raw = bytearray(base64.b32decode(G1))
_raw[0] = (6 << 3) | 1
_raw[33:] = bz.crc16_xmodem(bytes(_raw[:33])).to_bytes(2, "little")
WRONG_VERSION = base64.b32encode(bytes(_raw)).decode()
check("right checksum, wrong version byte rejected", WRONG_VERSION[0] == "G" and not bz.valid_strkey(WRONG_VERSION))
check("short / long / lower case / not a string rejected",
      not bz.valid_strkey(G1[:-1]) and not bz.valid_strkey(G1 + "A") and not bz.valid_strkey(G1.lower())
      and not bz.valid_strkey(None))
check("evm address rejected", not bz.valid_strkey("0x17cd53C04D707eF0Dd615EF56c633f02915a7905"))
check("crc16 xmodem known value", bz.crc16_xmodem(b"123456789") == 0x31C3)

ITEMS = [
    {"resource": "https://a.example/tool", "accepts": [
        {"network": "stellar:pubnet", "payTo": G1}, {"network": "eip155:8453", "payTo": "0xabc"}]},
    {"resource": "https://b.example/other", "accepts": [{"network": "stellar:pubnet", "payTo": G1}]},
    {"resource": "https://a.example/tool", "accepts": [{"network": "stellar:pubnet", "payTo": G1}]},
    {"resource": "https://t.example/x", "accepts": [{"network": "stellar:testnet", "payTo": G2}]},
    {"resource": "https://bad.example/x", "accepts": [{"network": "stellar:pubnet", "payTo": flip}]},
    {"resource": "https://evm.example/x", "accepts": [{"network": "base", "payTo": G2}]},
    {"resource": "https://empty.example/x"},
]
found, rejected = bz.stellar_payees(ITEMS)
check("networks kept apart", sorted(found) == ["stellar:pubnet", "stellar:testnet"])
check("one payee per address", list(found["stellar:pubnet"]) == [G1])
check("resources of a payee listed once each", found["stellar:pubnet"][G1] == ["https://a.example/tool",
                                                                              "https://b.example/other"])
check("testnet payee", found["stellar:testnet"] == {G2: ["https://t.example/x"]})
check("bad payTo rejected and counted", rejected == 1 and flip not in found["stellar:pubnet"])
check("non-stellar network ignored even with a stellar payTo", G2 not in found["stellar:pubnet"])
merged, bad1 = bz.stellar_payees(ITEMS[:2])
merged, bad2 = bz.stellar_payees(ITEMS[2:], merged)
check("page-by-page merge == one pass", merged == found and bad1 + bad2 == rejected)

text = bz.render("stellar:pubnet", found["stellar:pubnet"], 7, "2026-12-16 12:00 UTC")
addr_lines = [x for x in text.splitlines() if x.strip() and not x.startswith("#")]
check("render: index.py reads exactly the addresses", addr_lines == [G1])
check("render: header names the network and the count", text.startswith("# x402 payTo addresses on stellar:pubnet")
      and "(7 resources read" in text)
check("render: resources as comments", "#   https://b.example/other" in text)

# one reset must not end the crawl; a page that never answers must
real_open, calls = bz.urllib.request.urlopen, []


class Answer(io.BytesIO):
    headers = {}


def flaky(bad, body=b'{"items": []}', headers=None):
    def urlopen(req, timeout):
        calls.append(req.get_header("Accept-encoding"))
        if len(calls) <= bad:
            raise ConnectionResetError()
        answer = Answer(body)
        answer.headers = headers or {}
        return answer
    return urlopen


bz.urllib.request.urlopen = flaky(2)
check("get: two resets, then the page", bz.get("https://h.example/p", wait=0) == {"items": []} and len(calls) == 3)
calls.clear()
bz.urllib.request.urlopen = flaky(9)
try:
    bz.get("https://h.example/p", wait=0)
    check("get: gives up after three tries", False)
except ConnectionResetError:
    check("get: gives up after three tries", len(calls) == 3)
calls.clear()
bz.urllib.request.urlopen = flaky(0, gzip.compress(b'{"items": [1]}'), {"Content-Encoding": "gzip"})
check("get: asks for gzip and unpacks it", bz.get("https://h.example/p", wait=0) == {"items": [1]} and calls == ["gzip"])
bz.urllib.request.urlopen = real_open

check("render: a resource with a line break stays one comment",
      [x for x in bz.render("stellar:pubnet", {G1: ["https://a.example/\n" + G1]}, 1, "now").splitlines()[2:]]
      == ["#   https://a.example/ " + G1, G1])


def run(found, folder, *args):
    """main() on a made-up crawl -> (exit code, the mainnet addresses it wrote or None)."""
    real, argv = bz.crawl, sys.argv
    bz.crawl, sys.argv = lambda page, pause: (found, 0, 9, 9), ["bazaar.py", "--out", str(folder / "new"), *args]
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            rc = bz.main()
    finally:
        bz.crawl, sys.argv = real, argv
    f = folder / "new" / "listed-stellar-pubnet.txt"
    return rc, [x for x in f.read_text().splitlines() if not x.startswith("#")] if f.exists() else None


NET = "stellar:pubnet"
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    (td / "old").mkdir()
    (td / "old" / "listed-stellar-pubnet.txt").write_text(bz.render(NET, {G1: ["https://old.example/a"]}, 7, "before") + "GNOTANADDRESS\n")
    keep = ("--keep", str(td / "old"))
    check("keep: an earlier address stays, a bad line does not", run({NET: {G2: ["https://new.example/"]}}, td, *keep) == (0, sorted([G1, G2])))
    text = (td / "new" / "listed-stellar-pubnet.txt").read_text()
    check("keep: says which one was not seen", f"#   (not seen in this crawl, listed before)\n{G1}\n" in text)
    check("keep: an address seen again shows its resource", run({NET: {G1: ["https://new.example/"]}}, td, *keep) == (0, [G1])
          and "not seen" not in (td / "new" / "listed-stellar-pubnet.txt").read_text())
    check("without --keep only this crawl counts", run({NET: {G2: []}}, td) == (0, [G2]))
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    (td / "listed-stellar-pubnet.txt").write_text(G1 + "\n")
    check("keep: an empty crawl writes nothing", run({}, td, "--keep", str(td)) == (4, None))
    check("keep: a missing file is no error", run({NET: {G2: []}}, td, "--keep", str(td / "none")) == (0, [G2]))

print(f"OK {len(fails)} failures" if not fails else f"FAILED: {fails}")
sys.exit(1 if fails else 0)
