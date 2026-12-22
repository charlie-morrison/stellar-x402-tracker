#!/usr/bin/env python3
"""Offline tests for scval.py and mpp.py on real events saved from Stellar RPC (18.12.2026). Exit 0 = all pass."""
import base64
import copy
import json
import struct
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import mpp  # noqa: E402
import scval  # noqa: E402

FX = json.loads((HERE / "fixtures" / "mpp-events-20261218.json").read_text())
fails = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


def raises(fn, exc=ValueError):
    try:
        fn()
    except exc:
        return True
    return False


def b64(raw):
    return base64.b64encode(raw).decode()


U = lambda n: struct.pack(">I", n)  # noqa: E731

def _xdr_sym(s):
    raw = s.encode()
    return struct.pack(">II", 15, len(raw)) + raw + b"\0" * (-len(raw) % 4)


def _xdr_val(v):
    """Encode the few ScVal kinds a channel event uses: int -> i128, 'G…'/'C…' strkey -> address, bytes -> bytes."""
    if isinstance(v, int):
        return struct.pack(">Iq", 10, v >> 64) + struct.pack(">Q", v & ((1 << 64) - 1))
    if isinstance(v, bytes):
        return struct.pack(">II", 13, len(v)) + v + b"\0" * (-len(v) % 4)
    ver, raw = scval.strkey_raw(v)
    if ver == scval.V_ACCOUNT:
        return struct.pack(">III", 18, 0, 0) + raw
    return struct.pack(">II", 18, 1) + raw


def craft(event, fields):
    """A copy of a real event whose data is a map with these fields (keys sorted, as the contract writes them)."""
    body = struct.pack(">III", 17, 1, len(fields)) + b"".join(_xdr_sym(k) + _xdr_val(fields[k]) for k in sorted(fields))
    e = dict(event)
    e["value"] = base64.b64encode(body).decode()
    return e


# --- scval: numbers and shapes built by hand ---
check("u32", scval.decode(b64(U(3) + U(7))) == 7)
check("i32 negative", scval.decode(b64(U(4) + struct.pack(">i", -5))) == -5)
check("i128 small", scval.decode(b64(U(10) + struct.pack(">qQ", 0, 45_635_700))) == 45_635_700)
check("i128 uses the high word", scval.decode(b64(U(10) + struct.pack(">qQ", 1, 0))) == 1 << 64)
check("i128 negative", scval.decode(b64(U(10) + struct.pack(">qQ", -1, (1 << 64) - 3))) == -3)
check("u128 high word", scval.decode(b64(U(9) + struct.pack(">QQ", 2, 1))) == (2 << 64) + 1)
check("symbol with padding", scval.decode(scval.symbol_b64("close")) == "close")
check("symbol_b64 open", scval.symbol_b64("open") == "AAAADwAAAARvcGVu")
check("symbol_b64 withdraw", scval.symbol_b64("withdraw") == "AAAADwAAAAh3aXRoZHJhdw==")
check("bytes as hex", scval.decode(b64(U(13) + U(3) + b"\x01\x02\x03\x00")) == "010203")
check("vec", scval.decode(b64(U(16) + U(1) + U(2) + U(3) + U(1) + U(3) + U(2))) == [1, 2])
check("trailing bytes rejected", raises(lambda: scval.decode(b64(U(3) + U(7) + U(0)))))
check("short xdr rejected", raises(lambda: scval.decode(b64(U(3) + b"\x00"))))
check("unknown type rejected", raises(lambda: scval.decode(b64(U(99)))))
check("muxed address type rejected", raises(lambda: scval.decode(b64(U(18) + U(2) + b"\0" * 40))))

# --- strkeys ---
G = "GCKIMUT7GYHTAIVXQMAZDSFXPK3C462RLAD3HRXPOELIUYH627NDVOHY"
ver, raw = scval.strkey_raw(G)
check("G round trip", ver == scval.V_ACCOUNT and scval.strkey(ver, raw) == G)
C = "CBIELTK6YBZJU5UP2WWQEUCYKLPU6AUNZ2BQ4WWFEIE3USCIHMXQDAMA"
check("C round trip", scval.strkey(*scval.strkey_raw(C)) == C and scval.strkey_raw(C)[0] == scval.V_CONTRACT)
bad = G[:-1] + ("A" if G[-1] != "A" else "B")
check("bad checksum rejected", raises(lambda: scval.strkey_raw(bad)))
check("crc16 xmodem vector", scval.crc16(b"123456789") == 0x31C3)

# --- real events ---
o0 = scval.decode(FX["open"][0]["value"])
check("open event decodes to the channel map", isinstance(o0, dict) and set(o0) == mpp.OPEN_KEYS)
check("open topic is the symbol open", [scval.decode(t) for t in FX["open"][0]["topic"]] == ["open"])
pool_ev = FX["pubnet_usdc_transfer_with_pool"][0]
topics = [scval.decode(t) for t in pool_ev["topic"]]
check("pubnet transfer: 4 topics, liquidity pool address",
      topics[0] == "transfer" and topics[1][0] == "L" and topics[2][0] == "G" and topics[3].startswith("USDC:"))
check("pool strkey checksum", scval.strkey_raw(topics[1])[0] == scval.V_POOL)
check("pubnet transfer amount is an int", isinstance(scval.decode(pool_ev["value"]), int))

# --- channels ---
chans, skipped = mpp.channels(FX["open"])
check("4 channels, 0 skipped", len(chans) == 4 and skipped == 0)
zero = [c for c in chans.values() if c["deposit"] == 0]
check("zero-deposit channel kept", len(zero) == 1)
m = copy.deepcopy(FX["open"][0])
m["value"] = FX["withdraw"][0]["value"]  # a real {amount, to} map: right type, wrong shape
c2, s2 = mpp.channels([m])
check("withdraw-shaped value is not a channel", c2 == {} and s2 == 1)
m2 = copy.deepcopy(FX["open"][0])
m2["value"] = b64(U(99))
check("undecodable open skipped, not raised", mpp.channels([m2]) == ({}, 1))

real = scval.decode(FX["open"][0]["value"])
real["commitment_key"] = bytes.fromhex(real["commitment_key"])
check("crafted copy of a real open decodes the same", scval.decode(craft(FX["open"][0], real)["value"]) == scval.decode(FX["open"][0]["value"]))
five = {k: v for k, v in real.items() if k != "commitment_key"}
check("open without commitment_key is not a channel", mpp.channels([craft(FX["open"][0], five)]) == ({}, 1))
check("open with an account as token is not a channel", mpp.channels([craft(FX["open"][0], dict(real, token=G))]) == ({}, 1))
check("open with a negative deposit is not a channel", mpp.channels([craft(FX["open"][0], dict(real, amount=-1))]) == ({}, 1))

# --- settlements ---
rows, unmatched = mpp.settlements(FX["withdraw"], chans)
check("3 settlements from the 3 settled channels", len(rows) == 3 and unmatched == 0)
check("every settlement goes to its channel's recipient", all(r["payee"] == chans[r["channel"]]["to"] for r in rows))
check("payer is the funder", all(r["payer"] == chans[r["channel"]]["from"] for r in rows))
rows2, _ = mpp.settlements(FX["withdraw"] + FX["withdraw"][:1], chans)
check("same event id counted once", len(rows2) == 3)
other = FX["withdraw"][-1]
check("list-shaped withdraw of another contract ignored", other["contractId"] not in chans)
moved = copy.deepcopy(FX["withdraw"][0])
target = next(c for c in chans if chans[c]["to"] != chans[moved["contractId"]]["to"])
moved["contractId"], moved["id"] = target, moved["id"] + "x"
rows3, _ = mpp.settlements([moved], chans)
check("withdraw to someone other than the recipient ignored", rows3 == [])
w0 = FX["withdraw"][0]
zero_w = craft(dict(w0, id=w0["id"] + "z"), {"amount": 0, "to": chans[w0["contractId"]]["to"]})
check("zero withdraw is not a payment", mpp.settlements([zero_w], chans) == ([], 0))
check("crafted real withdraw still counts", len(mpp.settlements([craft(dict(w0, id="k"), scval.decode(w0["value"]))], chans)[0]) == 1)
lone = copy.deepcopy(FX["withdraw"][0])
rows4, un4 = mpp.settlements([lone], {})
check("withdraw of an unknown channel = unmatched", rows4 == [] and un4 == 1)

# --- summary ---
s = mpp.summarize(chans, rows, "stellar:testnet")
check("summary counts", s["channels_opened"] == 4 and s["channels_settled"] == 3 and s["payments"] == 3)
usdc = sum(r["amount"] for r in rows if chans[r["channel"]]["token"] == "CBIELTK6YBZJU5UP2WWQEUCYKLPU6AUNZ2BQ4WWFEIE3USCIHMXQDAMA")
check("USDC volume exact", s["by_token"]["USDC"]["volume"] == mpp.classify.fmt_amount(usdc) and usdc > 0)
check("USDC payments 2, XLM payments 1", s["by_token"]["USDC"]["payments"] == 2 and s["by_token"]["XLM"]["payments"] == 1)
check("funders and recipients counted from channels",
      s["funders"] == len({c["from"] for c in chans.values()}) and s["recipients"] == len({c["to"] for c in chans.values()}))
two = {"C1": dict(next(iter(chans.values())), to="GA"), "C2": dict(next(iter(chans.values())), to="GB")}
s2 = mpp.summarize(two, [], "stellar:testnet")
check("one funder, two recipients", s2["funders"] == 1 and s2["recipients"] == 2 and s2["channels_settled"] == 0)
check("unknown network refused", raises(lambda: mpp.summarize(chans, rows, "stellar:futurenet")))
check("unknown network refused with nothing to count", raises(lambda: mpp.summarize({}, [], "stellar:futurenet")))
check("token names are per network", "USDC" not in mpp.summarize(chans, rows, "stellar:pubnet")["by_token"])
OTHER_SAC = "CAT2MWFREASYPFPM3RAJ56MDCFIG4HFNVCH2LJTPMKPZB7T3UBAMSLR6"  # a public testnet token contract seen on 18.12
fake = [dict(rows[0], amount=88_500)]
fake[0]["token"] = OTHER_SAC
check("unknown token in base units", mpp.summarize(chans, fake, "stellar:testnet")["by_token"][OTHER_SAC]
      == {"payments": 1, "volume_base_units": 88_500})


# --- scan paging (fake RPC) ---
def fake_rpc(pages, latest=50_000):
    calls = []

    def call(url, method, params=None):
        calls.append((method, params))
        if method == "getHealth":
            return {"oldestLedger": 100, "latestLedger": latest}
        i = sum(1 for m, _ in calls if m == "getEvents") - 1
        evs, end = pages[i]
        return {"events": evs, "cursor": f"{end << 32}-4294967295", "latestLedger": latest}
    return call, calls


call, calls = fake_rpc([([{"id": "a"}], 10_100), ([], 20_100), ([{"id": "b"}], 49_999)])
evs, first, last = mpp.scan("x", "open", call=call, pause=0)
check("scan pages until the latest ledger", [e["id"] for e in evs] == ["a", "b"] and last == 49_999)
check("scan starts 20 ledgers after the oldest, filters the topic",
      calls[1][1]["startLedger"] == 120 and calls[1][1]["filters"][0]["topics"] == [["AAAADwAAAARvcGVu"]])
check("later pages use the cursor", calls[2][1]["pagination"]["cursor"] == f"{10_100 << 32}-4294967295"
      and "startLedger" not in calls[2][1])
full = [{"id": str(i)} for i in range(1000)]
call, calls = fake_rpc([(full, 49_999), ([{"id": "z"}], 49_999)])
evs, _, _ = mpp.scan("x", "open", call=call, pause=0)
check("a full page at the end asks again", len(evs) == 1001)

call, calls = fake_rpc([([], 49_999)])
mpp.scan("x", "open", call=call, pause=0, more_topics=True)
check("more topics after the first one",
      calls[1][1]["filters"][0]["topics"] == [["AAAADwAAAARvcGVu", "**"]])

print(f"{len(fails)} failed" if fails else "all passed")
sys.exit(1 if fails else 0)
