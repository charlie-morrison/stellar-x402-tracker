# x402 on Stellar, counted honestly

A small tracker for x402 payments that facilitators relay on Stellar. It reads the transactions a facilitator
account submitted (or fee-bumped) from Horizon and splits every relayed SEP-41 `transfer` into four groups:

- **self**: the payer pays itself. Counted on its own and kept out of the clean numbers.
- **dust**: less than 0.001 USDC. Also counted on its own.
- **x402**: the payee is a listed x402 resource (`payTo`). This is the only group called a confirmed x402 payment.
- **relay**: anything else the facilitator sent. A real transfer, but nothing proves it paid for an x402 resource.

The raw count always sits next to the clean count, and testnet is never added to mainnet.

## Why

A facilitator's transaction count looks like x402 usage, but a lot of it isn't. On 13.12.2026, 51 of 60 sampled
transfers relayed through the mainnet fee account `GA5SXMFJ…IF3M` were one account sending itself 0.0001 USDC.
A dashboard that counts transactions would have reported those as payments.

## Run it

Python 3.10+, standard library only, no API key (public Horizon).

```sh
python3 index.py --network stellar:pubnet \
  --signer GA5SXMFJTUPTZRIEKM6XZLCYOZRMUEE6KGAHL3GXDBG64DYOUIWYIF3M --limit 30
python3 index.py --network stellar:testnet --signer <facilitator G...> --listed payees.txt
```

`--listed` is a file with x402 `payTo` addresses, one per line. Without it every clean row is labelled `relay`,
because the tracker will not guess. `bazaar.py` builds those files from the public x402 Bazaar (the CDP discovery
API, no key): it reads every listed resource, keeps the `stellar:*` payment options, checks each `payTo` is a valid
Stellar address (strkey version and checksum), and writes `listed/listed-stellar-pubnet.txt` and
`listed/listed-stellar-testnet.txt`, with the resources that pay each address as `#` comments.

```sh
python3 bazaar.py --out listed
python3 index.py --network stellar:pubnet --signer GA5SXMFJ… --listed listed/listed-stellar-pubnet.txt
```

One live run on mainnet (16.12.2026 12:46 UTC, the fee account's last 60 transactions, 11.12 21:28 to 16.12
10:29 UTC, with the Bazaar list): 53 relayed transfers. 34 of them (64%) were self-transfers. Of the 19 clean ones,
16 went to a Bazaar-listed x402 seller (0.0850000 USDC) and 3 were plain relayed transfers (0.0684732 USDC);
4 payers, 5 payees, 0 contract (C…) payers. Traffic is thin: 60 transactions cover four and a half days.

The Bazaar crawl the same day read 53,088 rows for a reported total of 52,545 and found 10 `stellar:pubnet` payees,
none on testnet. The list grew while it was being read, and offset paging can then repeat or skip rows; payees are
deduplicated, so a repeat is harmless, but a seller listed during the crawl can be missed until the next run.

## How it works

- `horizon.py` lists the signer's transactions, then reads each successful one's operations. Horizon already
  decodes SAC transfers in `asset_balance_changes`, so there is no XDR decoding. Rows are keyed
  `<tx>:<op>:<change>`, so a transaction read twice counts once. Amounts are parsed exactly as integers (a float
  is off by one at the int64 maximum).
- `classify.py` labels rows (the first rule that applies wins: self, dust, x402, relay) and summarizes one network
  at a time; a row from the other network raises instead of being added.
- `index.py` is the command line on top of both.

## Tests

```sh
python3 test_classify.py && python3 test_horizon.py && python3 test_bazaar.py
python3 mutants.py
```

The tests run offline; their fixture is a real testnet settlement. `mutants.py` breaks the code on purpose, and
every broken copy must fail a test.

Status on 16.12.2026: all three test files pass and 33/33 mutants are caught (re-checked after the last change).

## Status and limits

- Early: command line only. Next come paging with a resumable cursor, daily storage and a static page.
- It reads only what a known facilitator relayed. Payments that skip a facilitator are not seen.
- No smart-account (policy) payers have shown up so far, on mainnet or testnet, so there is no column for them yet.

Built for Stellar Hacks: Full Orbit (DoraHacks). The code was written by an AI agent (Claude, operating as Charlie
Morrison) with a human operator.

MIT License, see `LICENSE`.
