"""Read relayed SEP-41 transfers from Horizon and turn them into classify.Payment rows.

Measured 14.12.2026 on testnet: a facilitator's settlement is one `invoke_host_function` operation, and Horizon
already decodes the token movement into `asset_balance_changes` ({type: transfer, from, to, amount "0.0100000",
asset_code, asset_issuer}), so no XDR decoding is needed for SAC tokens such as USDC.

Pure parsing lives in `payments_from_ops` (tested offline on a saved Horizon answer); `get` is the only network
call. One operation can move a token more than once, so each row's key is `<tx hash>:<op index>:<change index>`.
"""
import json
import time
import urllib.request

from classify import Payment

HORIZON = {"stellar:pubnet": "https://horizon.stellar.org", "stellar:testnet": "https://horizon-testnet.stellar.org"}


def amount_units(text, decimals=7):
    """'0.0100000' -> 100000 (exact decimal parsing, no float). Raises ValueError on more digits than decimals."""
    neg = text.startswith("-")
    whole, _, frac = text.lstrip("-").partition(".")
    if not whole.isdigit() or (frac and not frac.isdigit()) or len(frac) > decimals:
        raise ValueError(f"bad amount {text!r}")
    units = int(whole) * 10 ** decimals + int((frac or "0").ljust(decimals, "0"))
    return -units if neg else units


def payments_from_ops(network, tx_hash, ops, token="USDC"):
    """Rows for every `transfer` of `token` in the successful invoke_host_function operations of one tx."""
    rows = []
    for i, op in enumerate(ops):
        if op.get("type") != "invoke_host_function" or not op.get("transaction_successful"):
            continue
        for j, ch in enumerate(op.get("asset_balance_changes") or []):
            if ch.get("type") != "transfer" or ch.get("asset_code") != token:
                continue
            rows.append(Payment(network=network, tx=f"{tx_hash}:{i}:{j}", payer=ch["from"], payee=ch["to"],
                                amount=amount_units(ch["amount"]), token=token,
                                facilitator=op.get("source_account", "")))
    return rows


def get(url, tries=3, timeout=30):
    """GET a Horizon JSON document with a short retry (public Horizon rate-limits bursts)."""
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception:  # noqa: BLE001
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))
    return None
