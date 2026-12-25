#!/usr/bin/env python3
"""Would the demo wallet on testnet pay this seller? Asks the deployed contracts; needs no key and sends nothing.

    python3 gate.py --seller G...

Three read-only calls through Stellar RPC `simulateTransaction`: the policy's settings for the demo wallet's rule
(`get_seller_policy`), the registry's last check of the seller (`get_check`), and the policy's own answer (`would_pay`).
The answer is the contract's. This script repeats none of its rules, it only puts a name to the error code.
Exit 0 it would pay · 4 it would refuse · 2 not a G... or C... address · 3 RPC unreachable or an unexpected answer.
"""
import argparse
import json
import re
import sys

import bazaar
import wallets

NET = "stellar:testnet"
REGISTRY = "CCMZAYZGO3ELI6OXAOD4ER3G6GP2UUJ4V4BGN3MBJOHLRXGJIUR6SDXI"
POLICY = "CC6LIQWGJB2LBRSBKDSUAA4L24FHT5RY4GY5BXZ6ZFCENZEM4GS2P6H7"
WALLET = "CDZPQMDJKHB6OJ7L4TGMKHJM4YKZ7UQVKVS2F2PFDBFHYJIHQHCN54M5"
RULE = 0  # the demo wallet's only rule
# SellerPolicyError in contracts/seller-policy/src/lib.rs: the ones would_pay can answer with
REASONS = {2: "SellerNotChecked", 3: "CheckTooOld", 4: "TooFewIndependentPayers"}


def ask(seller, rpc=None):
    """{seller, pay, code, reason, min_independent_payers, max_age_secs, check}; raises if the contracts do not answer."""
    policy = wallets.simulate(NET, POLICY, "get_seller_policy", (RULE, WALLET), rpc)[0]
    if policy["registry"] != REGISTRY:
        raise ValueError("the policy reads another registry")
    out = {"seller": seller, "pay": True, "code": None, "reason": None,
           "min_independent_payers": policy["min_independent_payers"], "max_age_secs": policy["max_age_secs"],
           "check": wallets.simulate(NET, REGISTRY, "get_check", (seller,), rpc)[0]}
    try:
        wallets.simulate(NET, POLICY, "would_pay", (RULE, WALLET, seller), rpc)
    except wallets.SimError as e:
        code = re.search(r"Error\(Contract, #(\d+)\)", str(e))
        if not code or int(code.group(1)) not in REASONS:
            raise
        out.update(pay=False, code=int(code.group(1)), reason=REASONS[int(code.group(1))])
    return out


def main(argv=None, rpc=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--seller", required=True)
    a = ap.parse_args(argv)
    if not bazaar.valid_strkey(a.seller):
        print("not a Stellar address (G... or C..., 56 characters, valid checksum)", file=sys.stderr)
        return 2
    try:
        out = ask(a.seller, rpc)
    except Exception as e:  # noqa: BLE001
        print(f"no answer from the contracts: {type(e).__name__}: {str(e)[:200]}", file=sys.stderr)
        return 3
    print(json.dumps(out, indent=1))
    return 0 if out["pay"] else 4


if __name__ == "__main__":
    sys.exit(main())
