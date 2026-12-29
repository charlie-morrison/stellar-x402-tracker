#!/usr/bin/env python3
"""Offline tests for horizon.py on a saved Horizon answer (testnet, 14.12.2026). Exit 0 = all pass."""
import copy
import gzip
import io
import json
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import horizon as h  # noqa: E402

fails = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


def raises(fn):
    try:
        fn()
    except ValueError:
        return True
    return False


# exact amounts
check("0.0100000 -> 100000", h.amount_units("0.0100000") == 100_000)
check("1 -> 10^7", h.amount_units("1") == 10_000_000)
check("short fraction padded", h.amount_units("2.5") == 25_000_000)
check("negative", h.amount_units("-0.0000001") == -1)
check("float would truncate 0.0000003", h.amount_units("0.0000003") == 3)
check("int64 max stroops exact", h.amount_units("922337203685.4775807") == 9223372036854775807)
check("too many decimals rejected", raises(lambda: h.amount_units("0.00000001")))
check("garbage rejected", raises(lambda: h.amount_units("1e3")))

# the real settlement saved from horizon-testnet (facilitator GC6CSX..., 14.12.2026 16:02:03Z)
fx = next((HERE / "fixtures").glob("testnet-ops-*.json"))
TX = fx.stem.split("-")[-1]
ops = json.loads(fx.read_text())
rows = h.payments_from_ops("stellar:testnet", TX, ops)
check("one transfer row", len(rows) == 1)
r = rows[0]
check("payer from Horizon", r.payer == "GCLNYY5VM3R2ZPOV4DGDVHW6SGBBUQ3HWHF6A23ZRPAX2YMD7DJET5RU")
check("payee from Horizon", r.payee == "GB2KHYIMT4DZJTBMRYNB46P674FKIWJALG6HC7RWC4OBUCUTGB73OWSQ")
check("amount 0.01 USDC", r.amount == 100_000)
check("facilitator = op source", r.facilitator == "GC6CSXBV4C6RL3HEDTW57KXYXSSXKAWKGYDEOSATXM3XNKXSR2VRYN3K")
check("row key = tx:op:change", r.tx == f"{TX}:0:0")
check("network kept", r.network == "stellar:testnet")

# filters
failed = copy.deepcopy(ops)
failed[0]["transaction_successful"] = False
check("failed tx gives no rows", h.payments_from_ops("stellar:testnet", TX, failed) == [])
other = copy.deepcopy(ops)
other[0]["type"] = "payment"
check("non-invoke op ignored", h.payments_from_ops("stellar:testnet", TX, other) == [])
mint = copy.deepcopy(ops)
mint[0]["asset_balance_changes"][0]["type"] = "mint"
check("mint is not a transfer", h.payments_from_ops("stellar:testnet", TX, mint) == [])
check("other token ignored", h.payments_from_ops("stellar:testnet", TX, ops, token="EURC") == [])
two = copy.deepcopy(ops)
two[0]["asset_balance_changes"].append(dict(two[0]["asset_balance_changes"][0], amount="0.5000000"))
rr = h.payments_from_ops("stellar:testnet", TX, two)
check("two transfers in one op = two keys", [x.tx for x in rr] == [f"{TX}:0:0", f"{TX}:0:1"])
check("second amount", rr[1].amount == 5_000_000)
fake = copy.deepcopy(ops)
fake[0]["asset_balance_changes"][0]["asset_issuer"] = "GDFAKEUSDCISSUERXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX"
check("USDC from another issuer ignored", h.payments_from_ops("stellar:testnet", TX, fake) == [])
other_code = copy.deepcopy(ops)
other_code[0]["asset_balance_changes"][0]["asset_code"] = "EURC"  # same issuer, another asset
check("another code from the USDC issuer ignored", h.payments_from_ops("stellar:testnet", TX, other_code) == [])
check("testnet USDC is not mainnet USDC", h.payments_from_ops("stellar:pubnet", TX, ops) == [])
check("no balance changes field", h.payments_from_ops("stellar:testnet", TX, [dict(ops[0], asset_balance_changes=None)]) == [])

# get(): asks for gzip, reads a compressed and a plain answer, retries once after a failure
asked, answers = [], []


class Answer(io.BytesIO):
    headers = {}


def fake_open(req, timeout):
    asked.append(req.get_header("Accept-encoding"))
    a = answers.pop(0)
    if isinstance(a, Exception):
        raise a
    return a


packed, plain = Answer(gzip.compress(b'{"ok": 1}')), Answer(b'{"ok": 2}')
packed.headers = {"Content-Encoding": "gzip"}
real = h.urllib.request.urlopen, h.time.sleep
h.urllib.request.urlopen, h.time.sleep = fake_open, lambda s: None
answers[:] = [packed, OSError("429"), plain]
check("gzip answer read", h.get("https://x") == {"ok": 1})
check("plain answer read after a retry", h.get("https://x") == {"ok": 2})
check("every request asks for gzip", asked == ["gzip"] * 3)
h.urllib.request.urlopen, h.time.sleep = real

print(f"{len(fails)} failed" if fails else "all passed")
sys.exit(1 if fails else 0)
