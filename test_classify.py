#!/usr/bin/env python3
"""Offline tests for classify.py (no network). Exit 0 = all pass."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import classify as c  # noqa: E402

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


M, T = "stellar:pubnet", "stellar:testnet"
SELF = "GSELFPAYER"           # placeholder strkeys: only the first letter matters to the code
A, B, API = "GPAYERA", "GPAYERB", "GLISTEDAPI"
SMART = "CSMARTACCOUNT"
LISTED = {API}


def pay(tx, payer, payee, amount, network=M):
    return c.Payment(network=network, tx=tx, payer=payer, payee=payee, amount=amount)


# label: order and boundaries
check("self beats dust", c.label(pay("t1", SELF, SELF, 1_000), LISTED) == "self")
check("self beats listed payee", c.label(pay("t2", API, API, 50_000_000), LISTED) == "self")
check("below floor = dust", c.label(pay("t3", A, API, c.DUST_FLOOR - 1), LISTED) == "dust")
check("at floor = not dust", c.label(pay("t4", A, API, c.DUST_FLOOR), LISTED) == "x402")
check("listed payee = x402", c.label(pay("t5", A, API, 2_500_000), LISTED) == "x402")
check("unlisted payee = relay", c.label(pay("t6", A, B, 2_500_000), LISTED) == "relay")
check("dust floor is 0.001 USDC", c.DUST_FLOOR == 10_000 and c.USDC_DECIMALS == 7)
check("custom floor honoured", c.label(pay("t7", A, B, 50_000), LISTED, dust_floor=60_000) == "dust")

# the shape measured on mainnet 13.12: 51 of 60 relayed transfers were one account paying itself 0.0001 USDC
rows = [pay(f"s{i}", SELF, SELF, 1_000) for i in range(51)]
rows += [pay(f"x{i}", A, API, 300_000) for i in range(5)]          # 0.03 USDC to a listed API
rows += [pay(f"r{i}", B, A, 100_000) for i in range(3)]            # 0.01 USDC, payee not listed
rows += [pay("d0", A, B, 5_000)]                                   # 0.0005 USDC dust
s = c.summarize(rows, LISTED, M)
check("raw keeps every row", s["raw"] == 60)
check("self counted on its own", s["self"] == 51)
check("dust counted on its own", s["dust"] == 1)
check("clean = x402 + relay", s["clean"] == 8 and s["x402"] == 5 and s["relay"] == 3)
check("x402 volume", s["x402_volume"] == 1_500_000)
check("relay volume", s["relay_volume"] == 300_000)
check("clean volume = x402 + relay volume", s["clean_volume"] == 1_800_000)
check("payers from clean rows only", s["payers"] == 2)
check("payees from clean rows only", s["payees"] == 2)
check("no contract payers here", s["contract_payers"] == 0)

# one payer, three payees: the payee count must come from payees, not payers
f = c.summarize([pay("f1", A, API, 10**6), pay("f2", A, B, 10**6), pay("f3", A, "GPAYEEC", 10**6)], LISTED, M)
check("payees counted from payees", f["payees"] == 3 and f["payers"] == 1)

# networks are never mixed
check("testnet row on mainnet summary raises", raises(lambda: c.summarize([pay("m1", A, B, 10**6, T)], LISTED, M)))
check("unknown network raises", raises(lambda: c.summarize([], LISTED, "stellar:futurenet")))
check("testnet summary works on its own", c.summarize([pay("n1", A, B, 10**6, T)], LISTED, T)["clean"] == 1)

# the same transfer read twice (overlapping Horizon pages) counts once
d = c.summarize([pay("dup", A, API, 10**6), pay("dup", A, API, 10**6)], LISTED, M)
check("duplicate tx counted once", d["raw"] == 1 and d["clean_volume"] == 10**6)

# contract (C...) payers, e.g. smart accounts
k = c.summarize([pay("c1", SMART, API, 10**6), pay("c2", SMART, B, 10**6), pay("g1", A, B, 10**6)], LISTED, M)
check("contract payer counted once", k["contract_payers"] == 1 and k["payers"] == 2)
check("is_contract by strkey prefix", c.is_contract("CABC") and not c.is_contract("GABC"))
check("dust from a contract payer not counted", c.summarize([pay("c3", SMART, B, 1)], LISTED, M)["contract_payers"] == 0)

# exact formatting
check("fmt 1 USDC", c.fmt_amount(10_000_000) == "1.0000000")
check("fmt 0.0001 USDC", c.fmt_amount(1_000) == "0.0001000")
check("fmt negative", c.fmt_amount(-25_000_000) == "-2.5000000")
check("fmt other decimals", c.fmt_amount(1234, decimals=2) == "12.34")

print(f"{len(fails)} failed" if fails else "all passed")
sys.exit(1 if fails else 0)
