#!/usr/bin/env python3
"""Mutation check: break classify.py one way at a time on a temp copy; test_classify.py must fail for every mutant.
Exit 0 = all red, 1 = a survivor, 2 = a mutant did not apply, 4 = the unmutated copy fails."""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent

MUTANTS = [
    ("self check dropped", "if p.payer == p.payee:\n        return \"self\"", "if False:\n        return \"self\""),
    ("dust before self", "    if p.payer == p.payee:\n        return \"self\"\n    if p.amount < dust_floor:\n        return \"dust\"",
     "    if p.amount < dust_floor:\n        return \"dust\"\n    if p.payer == p.payee:\n        return \"self\""),
    ("dust floor inclusive", "if p.amount < dust_floor:", "if p.amount <= dust_floor:"),
    ("floor 0.01 USDC", "DUST_FLOOR = 10_000 ", "DUST_FLOOR = 100_000 "),
    ("listed check on payer", "if p.payee in listed_payees:", "if p.payer in listed_payees:"),
    ("networks mixed", "if p.network != network:", "if False:"),
    ("unknown network allowed", "if network not in NETWORKS:", "if False:"),
    ("duplicates counted", "if p.tx in seen:", "if False:"),
    ("dust in clean numbers", "if kind in (\"self\", \"dust\"):", "if kind in (\"self\",):"),
    ("self in clean numbers", "if kind in (\"self\", \"dust\"):", "if kind in (\"dust\",):"),
    ("clean volume not added", "s[\"clean_volume\"] += p.amount", "pass"),
    ("payee set from payer", "payees.add(p.payee)", "payees.add(p.payer)"),
    ("contract prefix G", "return addr.startswith(\"C\")", "return addr.startswith(\"G\")"),
    ("fmt no zero padding", "{r:0{decimals}d}", "{r}"),
    ("fmt drops sign", "sign = \"-\" if units < 0 else \"\"", "sign = \"\""),
]


def run(root):
    return subprocess.run([sys.executable, str(root / "test_classify.py")], capture_output=True, text=True,
                          timeout=120).returncode == 0


def main():
    bad = 0
    with tempfile.TemporaryDirectory(prefix=".mut-", dir=HERE) as td:
        root = Path(td)
        for f in ("classify.py", "test_classify.py"):
            shutil.copy(HERE / f, root / f)
        if not run(root):
            print("CONTROL RED (unmutated copy fails!)")
            return 4
        print("CONTROL GREEN")
        orig = (root / "classify.py").read_text()
        for name, old, new in MUTANTS:
            if orig.count(old) != 1:
                print("NOT APPLIED", name)
                return 2
            (root / "classify.py").write_text(orig.replace(old, new))
            red = not run(root)
            print(("RED " if red else "SURVIVED ") + name)
            bad += 0 if red else 1
            (root / "classify.py").write_text(orig)
    print(f"{len(MUTANTS) - bad}/{len(MUTANTS)} mutants red")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
