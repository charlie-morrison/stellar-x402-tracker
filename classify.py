"""Honest numbers for x402 payments on Stellar: classify relayed SEP-41 transfers and summarize them per network.

A payment row is one SEP-41 `transfer(from, to, amount)` that a known facilitator submitted (or fee-bumped) on
Stellar. Measured 13.12.2026 on mainnet: 51 of 60 sampled relayed transfers were one account paying ITSELF
0.0001 USDC, so a naive count reports mostly fake activity. This module keeps the raw count and the clean count
side by side and never adds testnet to mainnet.

Labels, in order (the first that applies wins):
  self   payer == payee                        -> excluded from clean numbers, counted on its own
  dust   amount below the dust floor           -> excluded from clean numbers, counted on its own
  x402   payee is a listed x402 resource payTo  -> confirmed x402 payment
  relay  anything else the facilitator sent     -> relayed transfer, payee not listed as an x402 resource

Amounts are integers in the token's smallest unit (USDC on Stellar has 7 decimals: 1 USDC = 10_000_000).
"""
from dataclasses import dataclass

NETWORKS = ("stellar:pubnet", "stellar:testnet")
USDC_DECIMALS = 7
DUST_FLOOR = 10_000  # 0.001 USDC: below this a payment is counted as dust, not as volume


@dataclass(frozen=True)
class Payment:
    network: str
    tx: str
    payer: str
    payee: str
    amount: int
    token: str = "USDC"
    facilitator: str = ""


def label(p, listed_payees, dust_floor=DUST_FLOOR):
    """One of 'self', 'dust', 'x402', 'relay' (see the module docstring for the order)."""
    if p.payer == p.payee:
        return "self"
    if p.amount < dust_floor:
        return "dust"
    if p.payee in listed_payees:
        return "x402"
    return "relay"


def is_contract(addr):
    """Stellar strkeys: G... = classic account, C... = contract (e.g. a smart account)."""
    return addr.startswith("C")


def summarize(payments, listed_payees, network, dust_floor=DUST_FLOOR):
    """Numbers for ONE network. Rows from another network raise ValueError (never mixed into one number)."""
    if network not in NETWORKS:
        raise ValueError(f"unknown network {network!r}")
    s = {"network": network, "raw": 0, "self": 0, "dust": 0, "x402": 0, "relay": 0,
         "clean": 0, "clean_volume": 0, "x402_volume": 0, "relay_volume": 0,
         "payers": 0, "payees": 0, "contract_payers": 0}
    payers, payees, cpayers, seen = set(), set(), set(), set()
    for p in payments:
        if p.network != network:
            raise ValueError(f"row {p.tx} is on {p.network}, not {network}")
        if p.tx in seen:  # the same transfer read twice (overlapping pages) is counted once
            continue
        seen.add(p.tx)
        s["raw"] += 1
        kind = label(p, listed_payees, dust_floor)
        s[kind] += 1
        if kind in ("self", "dust"):
            continue
        s["clean"] += 1
        s["clean_volume"] += p.amount
        s[kind + "_volume"] += p.amount
        payers.add(p.payer)
        payees.add(p.payee)
        if is_contract(p.payer):
            cpayers.add(p.payer)
    s["payers"], s["payees"], s["contract_payers"] = len(payers), len(payees), len(cpayers)
    return s


def fmt_amount(units, decimals=USDC_DECIMALS):
    """10_000_000 -> '1.0000000' (exact, no float)."""
    sign = "-" if units < 0 else ""
    q, r = divmod(abs(units), 10 ** decimals)
    return f"{sign}{q}.{r:0{decimals}d}"
