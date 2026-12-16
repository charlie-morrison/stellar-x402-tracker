#!/usr/bin/env python3
"""Mutation check: break classify.py / horizon.py / bazaar.py one way at a time on a temp copy; that module's offline test must
fail for every mutant. Exit 0 = all red, 1 = a survivor, 2 = a mutant did not apply, 4 = an unmutated copy fails."""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent

MUTANTS = [
    ("self check dropped", "classify.py", "if p.payer == p.payee:\n        return \"self\"", "if False:\n        return \"self\""),
    ("dust before self", "classify.py", "    if p.payer == p.payee:\n        return \"self\"\n    if p.amount < dust_floor:\n        return \"dust\"",
     "    if p.amount < dust_floor:\n        return \"dust\"\n    if p.payer == p.payee:\n        return \"self\""),
    ("dust floor inclusive", "classify.py", "if p.amount < dust_floor:", "if p.amount <= dust_floor:"),
    ("floor 0.01 USDC", "classify.py", "DUST_FLOOR = 10_000 ", "DUST_FLOOR = 100_000 "),
    ("listed check on payer", "classify.py", "if p.payee in listed_payees:", "if p.payer in listed_payees:"),
    ("networks mixed", "classify.py", "if p.network != network:", "if False:"),
    ("unknown network allowed", "classify.py", "if network not in NETWORKS:", "if False:"),
    ("duplicates counted", "classify.py", "if p.tx in seen:", "if False:"),
    ("dust in clean numbers", "classify.py", "if kind in (\"self\", \"dust\"):", "if kind in (\"self\",):"),
    ("self in clean numbers", "classify.py", "if kind in (\"self\", \"dust\"):", "if kind in (\"dust\",):"),
    ("clean volume not added", "classify.py", "s[\"clean_volume\"] += p.amount", "pass"),
    ("payee set from payer", "classify.py", "payees.add(p.payee)", "payees.add(p.payer)"),
    ("contract prefix G", "classify.py", "return addr.startswith(\"C\")", "return addr.startswith(\"G\")"),
    ("fmt no zero padding", "classify.py", "{r:0{decimals}d}", "{r}"),
    ("fmt drops sign", "classify.py", "sign = \"-\" if units < 0 else \"\"", "sign = \"\""),
    ("amount via float", "horizon.py", "units = int(whole) * 10 ** decimals + int((frac or \"0\").ljust(decimals, \"0\"))",
     "units = int(float(text.lstrip(\"-\")) * 10 ** decimals)"),
    ("extra decimals allowed", "horizon.py", "or len(frac) > decimals:", "or len(frac) > decimals + 1:"),
    ("sign dropped", "horizon.py", "return -units if neg else units", "return units"),
    ("failed tx kept", "horizon.py", "or not op.get(\"transaction_successful\"):", "or False:"),
    ("any op type", "horizon.py", "if op.get(\"type\") != \"invoke_host_function\" or", "if False or"),
    ("mint counted", "horizon.py", "if ch.get(\"type\") != \"transfer\" or", "if False or"),
    ("any token", "horizon.py", "or ch.get(\"asset_code\") != token:", "or False:"),
    ("key without change index", "horizon.py", "tx=f\"{tx_hash}:{i}:{j}\"", "tx=f\"{tx_hash}:{i}\""),
    ("payer/payee swapped", "horizon.py", "payer=ch[\"from\"], payee=ch[\"to\"]", "payer=ch[\"to\"], payee=ch[\"from\"]"),
    ("facilitator lost", "horizon.py", "facilitator=op.get(\"source_account\", \"\")", "facilitator=\"\""),
    ("bazaar: checksum skipped", "bazaar.py", "return crc16_xmodem(raw[:33]) == int.from_bytes(raw[33:], \"little\")", "return True"),
    ("bazaar: checksum byte order", "bazaar.py", "int.from_bytes(raw[33:], \"little\")", "int.from_bytes(raw[33:], \"big\")"),
    ("bazaar: crc polynomial", "bazaar.py", "^ 0x1021)", "^ 0x8005)"),
    ("bazaar: version byte unchecked", "bazaar.py", "if len(raw) != 35 or raw[0] != STRKEY_VERSION[addr[0]]:", "if len(raw) != 35:"),
    ("bazaar: any network", "bazaar.py", "if not net.startswith(\"stellar:\"):", "if False:"),
    ("bazaar: bad payTo kept", "bazaar.py", "if not valid_strkey(pay):", "if False:"),
    ("bazaar: resources repeated", "bazaar.py", "if url not in res:", "if True:"),
    ("bazaar: resource lines not comments", "bazaar.py", "lines += [f\"#   {u}\"", "lines += [f\"   {u}\""),
]


TESTS = {"classify.py": "test_classify.py", "horizon.py": "test_horizon.py", "bazaar.py": "test_bazaar.py"}


def run(root, src):
    return subprocess.run([sys.executable, str(root / TESTS[src])], capture_output=True, text=True,
                          timeout=120).returncode == 0


def main():
    bad = 0
    with tempfile.TemporaryDirectory(prefix=".mut-", dir=HERE) as td:
        root = Path(td)
        for f in ("classify.py", "horizon.py", "bazaar.py", "test_classify.py", "test_horizon.py", "test_bazaar.py"):
            shutil.copy(HERE / f, root / f)
        shutil.copytree(HERE / "fixtures", root / "fixtures")
        for src in TESTS:
            if not run(root, src):
                print("CONTROL RED (unmutated copy fails!)", src)
                return 4
        print("CONTROL GREEN")
        for name, src, old, new in MUTANTS:
            orig = (root / src).read_text()
            if orig.count(old) != 1:
                print("NOT APPLIED", name)
                return 2
            (root / src).write_text(orig.replace(old, new))
            red = not run(root, src)
            print(("RED " if red else "SURVIVED ") + name)
            bad += 0 if red else 1
            (root / src).write_text(orig)
    print(f"{len(MUTANTS) - bad}/{len(MUTANTS)} mutants red")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
