# data branch: what the daily Action keeps

This branch holds data only. The code lives on `main`. Once a day `.github/workflows/archive.yml` on `main` runs:

- `archive.py`: keeps MPP payment-channel events (`open`, `withdraw`) past the public Stellar RPC's 7-day window,
  so a channel opened more than a week before it pays out still gets matched. Files: `mpp/stellar-pubnet/` and
  `mpp/stellar-testnet/`, each with `open.jsonl`, `withdraw.jsonl` (one event per line, by event id) and
  `summary.json` (totals over everything kept, plus `ledgers_scanned` and `gaps`; `gaps` > 0 means a stretch was
  never scanned and the totals miss it).
- `history.py`: continues the seller-side x402 history on mainnet from its cursors. Files:
  `history/stellar-pubnet/` (`cursors.json`, `payments.jsonl`, `daily.json`).

The first files were written on 19.12.2026 from a local run of the same scripts; `history/` was seeded with the
history kept on `main` since 17.12.2026.
