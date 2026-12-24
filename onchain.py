#!/usr/bin/env python3
"""Turn seller checks into records for the on-chain seller registry (contracts/seller-registry).

    python3 onchain.py --network stellar:pubnet --listed listed/listed-stellar-pubnet.txt --out checks.json
    stellar contract invoke --id <registry C...> --source <publisher> --network testnet -- publish --checks-file-path checks.json

Checks every listed seller with seller.py, four at a time, and writes the JSON array the contract's `publish`
takes. It holds no key and sends nothing: the publisher signs with the Stellar CLI.

A seller whose history was longer than --max-pages is still written: more pages could only add payers, so the count of
independent payers is «at least this many». A seller that could not be read is left out, and its old record stays.
Exit 0 ok · 3 no seller could be read (nothing is written) · 5 some could not (the rest is written).
"""
import argparse
import concurrent.futures
import json
import sys
import time

import classify
import seller

MAX_BATCH = 20  # the contract's limit for one call


def record(out, checked_at):
    """The contract's SellerCheck for one seller.check() result."""
    return {"seller": out["seller"], "settled": out["settled"], "independent": out["not_linked"]["payments"],
            "linked": out["linked"]["payments"], "not_known": out["not_known"]["payments"],
            "independent_payers": out["not_linked"]["payers"], "checked_at": checked_at}


def check_all(network, sellers, max_pages, check=seller.check, now=time.time):
    """(records, sellers that could not be read). A record carries the time its check began."""
    def one(address):
        began = int(now())
        try:
            return record(check(network, address, max_pages), began)
        except Exception as e:  # noqa: BLE001
            print(f"{address}: {type(e).__name__}", file=sys.stderr)
            return None

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        got = list(pool.map(one, sellers))
    return [r for r in got if r], [a for a, r in zip(sellers, got) if r is None]


def main(argv=None, check=seller.check, now=time.time):
    ap = argparse.ArgumentParser()
    ap.add_argument("--network", required=True, choices=classify.NETWORKS)
    ap.add_argument("--listed", required=True)
    ap.add_argument("--max-pages", type=int, default=10)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    with open(a.listed) as f:
        sellers = sorted({line.split("#")[0].strip() for line in f} - {""})
    if len(sellers) > MAX_BATCH:
        ap.error(f"{len(sellers)} sellers, but one publish call takes {MAX_BATCH}")
    records, failed = check_all(a.network, sellers, a.max_pages, check, now)
    if not records:
        return 3
    with open(a.out, "w") as f:
        json.dump(records, f, indent=1)
    print(json.dumps({"written": len(records), "failed": failed}))
    return 5 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
