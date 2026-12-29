"""Read relayed SEP-41 transfers from Horizon and turn them into classify.Payment rows.

Measured 14.12.2026 on testnet: a facilitator's settlement is one `invoke_host_function` operation, and Horizon
already decodes the token movement into `asset_balance_changes` ({type: transfer, from, to, amount "0.0100000",
asset_code, asset_issuer}), so no XDR decoding is needed for SAC tokens such as USDC.

Pure parsing lives in `payments_from_ops` (tested offline on a saved Horizon answer); `get` is the only network
call. One operation can move a token more than once, so each row's key is `<tx hash>:<op index>:<change index>`.
"""
import gzip
import json
import time
import urllib.request

from classify import Payment

HORIZON = {"stellar:pubnet": "https://horizon.stellar.org", "stellar:testnet": "https://horizon-testnet.stellar.org"}
# Circle's USDC (issuers as Horizon reports them, measured 14.12 testnet / 17.12 mainnet). Anyone can issue an asset
# with the code USDC, so the code alone proves nothing.
ISSUERS = {("stellar:pubnet", "USDC"): "GA5ZSEJYB37JRC5AVCIA5MOP4RHTM335X2KGX3IHOJAPP5RE34K4KZVN",
           ("stellar:testnet", "USDC"): "GBBD47IF6LWK7P7MDEVSCWR7DPUWV3NY3DTQEVFL4NAT4AQH3ZLLFLA5"}


def amount_units(text, decimals=7):
    """'0.0100000' -> 100000 (exact decimal parsing, no float). Raises ValueError on more digits than decimals."""
    neg = text.startswith("-")
    whole, _, frac = text.lstrip("-").partition(".")
    if not whole.isdigit() or (frac and not frac.isdigit()) or len(frac) > decimals:
        raise ValueError(f"bad amount {text!r}")
    units = int(whole) * 10 ** decimals + int((frac or "0").ljust(decimals, "0"))
    return -units if neg else units


def payments_from_ops(network, tx_hash, ops, token="USDC"):
    """Rows for every `transfer` of `token` (from its real issuer) in the successful invoke_host_function operations."""
    rows = []
    for i, op in enumerate(ops):
        if op.get("type") != "invoke_host_function" or not op.get("transaction_successful"):
            continue
        for j, ch in enumerate(op.get("asset_balance_changes") or []):
            if (ch.get("type") != "transfer" or ch.get("asset_code") != token
                    or ch.get("asset_issuer") != ISSUERS.get((network, token))):
                continue
            rows.append(Payment(network=network, tx=f"{tx_hash}:{i}:{j}", payer=ch["from"], payee=ch["to"],
                                amount=amount_units(ch["amount"]), token=token,
                                facilitator=op.get("source_account", "")))
    return rows


def read_json(r):
    """The JSON body of an HTTP answer, plain or gzip (urllib does not unpack it by itself)."""
    body = r.read()
    return json.loads(gzip.decompress(body) if r.headers.get("Content-Encoding") == "gzip" else body)


def get(url, tries=3, timeout=30):
    """GET a Horizon JSON document with a short retry (public Horizon rate-limits bursts).

    Asks for gzip: on 29.12.2026 public Horizon answered pages of 200 operations with HTTP 429 and «Send 'Accept-Encoding:
    gzip' to avoid this limit»; the same request with gzip came back at once."""
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return read_json(r)
        except Exception:  # noqa: BLE001
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))
    return None
