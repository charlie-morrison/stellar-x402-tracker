#!/usr/bin/env python3
"""Mutation check: break classify.py / horizon.py / bazaar.py / history.py / scval.py / mpp.py / archive.py / feepayers.py / links.py /
mpp_operators.py / wallets.py / seller.py / onchain.py / gate.py / docs/tracker.mjs / docs/mpp.mjs / docs/seller.mjs / docs/gate.mjs / docs/guard.mjs one way at a
time on a temp copy; that module's offline test (test_parity.py for the browser port, needs node) must fail for every mutant.
Exit 0 = all red, 1 = a survivor, 2 = a mutant did not apply, 4 = an unmutated copy fails.
`python3 mutants.py archive` runs only the mutants whose name contains "archive" (the control still runs every test);
`--jobs 4` runs four at a time, each in its own copy."""
import argparse
import concurrent.futures
import os
import queue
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
    ("mint counted", "horizon.py", "if (ch.get(\"type\") != \"transfer\" or", "if (False or"),
    ("any token", "horizon.py", "or ch.get(\"asset_code\") != token\n", "or False\n"),
    ("key without change index", "horizon.py", "tx=f\"{tx_hash}:{i}:{j}\"", "tx=f\"{tx_hash}:{i}\""),
    ("payer/payee swapped", "horizon.py", "payer=ch[\"from\"], payee=ch[\"to\"]", "payer=ch[\"to\"], payee=ch[\"from\"]"),
    ("horizon: gzip not asked for", "horizon.py", ', "Accept-Encoding": "gzip"}', '}'),
    ("horizon: plain answer unpacked", "horizon.py", 'if r.headers.get("Content-Encoding") == "gzip" else body', 'if True else body'),
    ("horizon: gzip answer not unpacked", "horizon.py", 'if r.headers.get("Content-Encoding") == "gzip" else body', 'if False else body'),
    ("facilitator lost", "horizon.py", "facilitator=op.get(\"source_account\", \"\")", "facilitator=\"\""),
    ("bazaar: checksum skipped", "bazaar.py", "return crc16_xmodem(raw[:33]) == int.from_bytes(raw[33:], \"little\")", "return True"),
    ("bazaar: checksum byte order", "bazaar.py", "int.from_bytes(raw[33:], \"little\")", "int.from_bytes(raw[33:], \"big\")"),
    ("bazaar: crc polynomial", "bazaar.py", "^ 0x1021)", "^ 0x8005)"),
    ("bazaar: version byte unchecked", "bazaar.py", "if len(raw) != 35 or raw[0] != STRKEY_VERSION[addr[0]]:", "if len(raw) != 35:"),
    ("bazaar: any network", "bazaar.py", "if not net.startswith(\"stellar:\"):", "if False:"),
    ("bazaar: bad payTo kept", "bazaar.py", "if not valid_strkey(pay):", "if False:"),
    ("bazaar: resources repeated", "bazaar.py", "if url not in res:", "if True:"),
    ("bazaar: earlier sellers dropped", "bazaar.py", "kept = keep(found, a.keep) if a.keep else 0", "kept = 0"),
    ("bazaar: empty crawl hidden by the old list", "bazaar.py", "if not seen:", "if not found:"),
    ("bazaar: kept address unchecked", "bazaar.py", "if valid_strkey(addr) and addr not in", "if addr not in"),
    ("bazaar: kept address hides its resource", "bazaar.py", "and addr not in found.get(net, {}):", "and True:"),
    ("bazaar: line break in a resource", "bazaar.py", "{' '.join(u.split())}", "{u}"),
    ("bazaar: gzip not asked for", "bazaar.py", '"Accept-Encoding": "gzip"', '"X-Nothing": "1"'),
    ("bazaar: resource lines not comments", "bazaar.py", "lines += [f\"#   {' '", "lines += [f\"   {' '"),
    ('js: self check dropped', 'docs/tracker.mjs', 'if (p.payer === p.payee) return "self";', 'if (false) return "self";'),
    ('js: dust floor inclusive', 'docs/tracker.mjs', 'if (p.amount < dustFloor) return "dust";', 'if (p.amount <= dustFloor) return "dust";'),
    ('js: floor 0.01 USDC', 'docs/tracker.mjs', 'DUST_FLOOR = 10000n;', 'DUST_FLOOR = 100000n;'),
    ('js: listed check on payer', 'docs/tracker.mjs', 'if (listed.has(p.payee)) return "x402";', 'if (listed.has(p.payer)) return "x402";'),
    ('js: networks mixed', 'docs/tracker.mjs', 'if (p.network !== network) throw', 'if (false) throw'),
    ('js: unknown network allowed', 'docs/tracker.mjs', 'if (!NETWORKS.includes(network)) throw', 'if (false) throw'),
    ('js: duplicates counted', 'docs/tracker.mjs', 'if (seen.has(p.tx)) continue;', 'if (false) continue;'),
    ('js: dust in clean numbers', 'docs/tracker.mjs', 'if (kind === "self" || kind === "dust") continue;', 'if (kind === "self") continue;'),
    ('js: clean volume not added', 'docs/tracker.mjs', 's.clean_volume += p.amount;', ';'),
    ('js: payee set from payer', 'docs/tracker.mjs', 'payees.add(p.payee);', 'payees.add(p.payer);'),
    ('js: contract prefix G', 'docs/tracker.mjs', 'return addr.startsWith("C");', 'return addr.startsWith("G");'),
    ('js: fmt no zero padding', 'docs/tracker.mjs', '.padStart(decimals, "0")', ''),
    ('js: fmt drops sign', 'docs/tracker.mjs', '`${neg ? "-" : ""}', '`${""}'),
    ('js: amount via float', 'docs/tracker.mjs', 'const units = BigInt(whole) * 10n ** BigInt(decimals) + BigInt((frac || "0").padEnd(decimals, "0"));', 'const units = BigInt(Math.round(parseFloat(body) * 10 ** decimals));'),
    ('js: extra decimals allowed', 'docs/tracker.mjs', 'frac.length > decimals)', 'frac.length > decimals + 1)'),
    ('js: sign dropped', 'docs/tracker.mjs', 'return neg ? -units : units;', 'return units;'),
    ('js: failed tx kept', 'docs/tracker.mjs', '|| !op.transaction_successful) return;', '|| false) return;'),
    ('js: any op type', 'docs/tracker.mjs', 'if (op.type !== "invoke_host_function" ||', 'if (false ||'),
    ('js: mint counted', 'docs/tracker.mjs', 'if (ch.type !== "transfer" ||', 'if (false ||'),
    ('js: any token', 'docs/tracker.mjs', '|| ch.asset_code !== token ||', '|| false ||'),
    ('js: key without change index', 'docs/tracker.mjs', 'tx: `${txHash}:${i}:${j}`', 'tx: `${txHash}:${i}`'),
    ('js: payer/payee swapped', 'docs/tracker.mjs', 'payer: ch.from, payee: ch.to,', 'payer: ch.to, payee: ch.from,'),
    ('js: facilitator lost', 'docs/tracker.mjs', 'facilitator: op.source_account || ""', 'facilitator: ""'),
    ('js: comment lines kept', 'docs/tracker.mjs', '.filter((x) => x && !x.startsWith("#"))', '.filter((x) => x)'),
    ('history: issuer unchecked', 'history.py', ' or ch.get("asset_issuer") != USDC_ISSUER[network] or ch.get("to") != payee', ' or ch.get("to") != payee'),
    ('history: payee unchecked', 'history.py', ' or ch.get("to") != payee\n', '\n'),
    ('history: any fee payer', 'history.py', 'or not third_party(payer_of_fee, ch.get("from"), payee, facilitators)):', '):'),
    ('history: only listed facilitators', 'history.py', 'and (fee_payer in facilitators or fee_payer not in (sender, payee))', 'and fee_payer in facilitators'),
    ('history: payer submits', 'history.py', 'fee_payer not in (sender, payee)', 'fee_payer != payee'),
    ('history: seller submits', 'history.py', 'fee_payer not in (sender, payee)', 'fee_payer != sender'),
    ('history: facilitator paying is not settled', 'history.py', '(fee_payer in facilitators or fee_payer not in (sender, payee))', '(fee_payer not in (sender, payee))'),
    ('history: unnamed fee payer counts', 'history.py', 'return bool(fee_payer) and', 'return'),
    ('history: old-rule cursors kept', 'history.py', 'if cursors.pop("_rule", None) != RULE:', 'if cursors.pop("_rule", None) and False:'),
    ('history: rule not saved', 'history.py', 'json.dump(dict(cursors, _rule=RULE), f', 'json.dump(cursors, f'),
    ('history: fee payer = source', 'history.py', 'payer_of_fee = tx.get("fee_account") or tx.get("source_account", "")', 'payer_of_fee = tx.get("source_account", "")'),
    ('history: failed op kept', 'history.py', 'or not op.get("transaction_successful"):', 'or False:'),
    ('history: any op type', 'history.py', 'if op.get("type") != "invoke_host_function" or', 'if False or'),
    ('history: op index 1-based', 'history.py', '(int(op_id) & 0xFFF) - 1', '(int(op_id) & 0xFFF)'),
    ('history: cursor not saved', 'history.py', 'cursors[payee] = recs[-1]["paging_token"]', 'pass'),
    ('history: duplicates written', 'history.py', 'if p.tx in known:\n                            continue', 'if False:\n                            continue'),
    ('history: one page per payee', 'history.py', 'if len(recs) < PAGE:', 'if True:'),
    ('history: max pages ignored', 'history.py', 'if pages >= max_pages:', 'if False:'),
    ('history: days unsorted', 'history.py', 'for day in sorted(by_day):', 'for day in by_day:'),
    ('history: month buckets', 'history.py', 'by_day.setdefault(at[:10], [])', 'by_day.setdefault(at[:7], [])'),
    ('history: load keeps duplicates', 'history.py', 'if r["tx"] in seen:\n                    continue', 'if False:\n                    continue'),
    ('history: months count volume as count', 'history.py', 'out[day[:7]] = (c + s["x402"], v + horizon.amount_units(s["x402_volume"]))', 'out[day[:7]] = (c + s["raw"], v + horizon.amount_units(s["x402_volume"]))'),
    ('history: months unsorted', 'history.py', 'return [(m, c, v) for m, (c, v) in sorted(out.items())]', 'return [(m, c, v) for m, (c, v) in out.items()]'),
    ('js: months by day', 'docs/tracker.mjs', 'out.set(day.slice(0, 7), [c + s.x402, v + amountUnits(s.x402_volume)]);', 'out.set(day.slice(0, 10), [c + s.x402, v + amountUnits(s.x402_volume)]);'),
    ('js: months volume dropped', 'docs/tracker.mjs', '[c + s.x402, v + amountUnits(s.x402_volume)]', '[c + s.x402, v]'),
    ('js: months unsorted', 'docs/tracker.mjs', 'return [...out.keys()].sort().map(', 'return [...out.keys()].map('),
    ('issuer unchecked', 'horizon.py', '\n                    or ch.get("asset_issuer") != ISSUERS.get((network, token))):', '):'),
    ('js: issuer unchecked', 'docs/tracker.mjs', ' || ch.asset_issuer !== ISSUERS[`${network}|${token}`]) return;', ') return;'),
    ('scval: i128 high word dropped', 'scval.py', 'hi, lo = r.i64(), r.u64()\n        return (hi << 64) | lo', 'hi, lo = r.i64(), r.u64()\n        return lo'),
    ('scval: i128 high word unsigned', 'scval.py', 'hi, lo = r.i64(), r.u64()', 'hi, lo = r.u64(), r.u64()'),
    ('scval: padding not skipped', 'scval.py', '        self.take(-n % 4)\n', '        pass\n'),
    ('scval: trailing bytes allowed', 'scval.py', 'if r.i != len(r.b):', 'if False:'),
    ('scval: crc polynomial', 'scval.py', '^ 0x1021)', '^ 0x8005)'),
    ('scval: checksum unchecked', 'scval.py', 'if struct.pack("<H", crc16(payload)) != crc:', 'if False:'),
    ('scval: crc byte order', 'scval.py', 'payload += struct.pack("<H", crc16(payload))', 'payload += struct.pack(">H", crc16(payload))'),
    ('scval: account as contract', 'scval.py', 'return strkey(V_ACCOUNT, r.take(32))', 'return strkey(V_CONTRACT, r.take(32))'),
    ('scval: vec presence flag ignored', 'scval.py', 'if not r.u32():\n            return None\n        return [scval(r)', 'return [scval(r)'),
    ('scval: pool address unsupported', 'scval.py', '    if t == 4:\n        return strkey(V_POOL', '    if False:\n        return strkey(V_POOL'),
    ('mpp: open shape unchecked', 'mpp.py', 'set(v) != OPEN_KEYS or ', ''),
    ('mpp: undecodable open raises', 'mpp.py', '        except ValueError:\n            skipped += 1\n            continue', '        except KeyError:\n            skipped += 1\n            continue'),
    ('mpp: unmatched not counted', 'mpp.py', 'unmatched += 1', 'pass'),
    ('mpp: recipient unchecked', 'mpp.py', 'if v["to"] != c["to"] or ', 'if '),
    ('mpp: duplicates counted', 'mpp.py', 'if e["id"] in seen:\n            continue', 'if False:\n            continue'),
    ('mpp: payer = recipient', 'mpp.py', '"payer": c["from"]', '"payer": c["to"]'),
    ('mpp: token names not per network', 'mpp.py', 'names = TOKENS[network]', 'names = TOKENS["stellar:testnet"]'),
    ('mpp: unknown network allowed', 'mpp.py', 'if network not in classify.NETWORKS:\n        raise', 'if False:\n        raise'),
    ('mpp: unknown token with 7 decimals', 'mpp.py', 'if k in KNOWN', 'if True'),
    ('mpp: funders from recipients', 'mpp.py', '"funders": len({c["from"] for', '"funders": len({c["to"] for'),
    ('mpp: scan stops after one page', 'mpp.py', 'if last >= r["latestLedger"] - 1 and len(r["events"]) < 1000:', 'if True:'),
    ('mpp: full last page not re-asked', 'mpp.py', ' and len(r["events"]) < 1000:', ':'),
    ('mpp: cursor not used', 'mpp.py', '        params = {"filters": [flt], "pagination": {"limit": 1000, "cursor": cursor}}', '        pass'),
    ('mpp: starts at the latest ledger', 'mpp.py', 'start = h["oldestLedger"] + START_MARGIN', 'start = h["latestLedger"] - 1'),
    ('mpp: token may be an account', 'mpp.py', 'not _addr(v["token"], "C")', 'not _addr(v["token"])'),
    ('mpp: negative deposit allowed', 'mpp.py', 'or not isinstance(v["amount"], int) or v["amount"] < 0):', 'or not isinstance(v["amount"], int)):'),
    ('mpp: zero withdraw counted', 'mpp.py', 'v["amount"] <= 0:', 'v["amount"] < 0:'),
    ('js-mpp: i128 high word dropped', 'docs/mpp.mjs', 'if (t === 10) { const hi = r.i64(), lo = r.u64(); return (hi << 64n) | lo; }', 'if (t === 10) { const hi = r.i64(), lo = r.u64(); return lo; }'),
    ('js-mpp: i128 high word unsigned', 'docs/mpp.mjs', 'if (t === 10) { const hi = r.i64(),', 'if (t === 10) { const hi = r.u64(),'),
    ('js-mpp: padding not skipped', 'docs/mpp.mjs', 'this.take((4 - (n % 4)) % 4);', ';'),
    ('js-mpp: trailing bytes allowed', 'docs/mpp.mjs', 'if (r.i !== bytes.length) throw', 'if (false) throw'),
    ('js-mpp: crc polynomial', 'docs/mpp.mjs', '^ 0x1021', '^ 0x8005'),
    ('js-mpp: crc byte order', 'docs/mpp.mjs', 'payload.push(c & 0xff, c >> 8);', 'payload.push(c >> 8, c & 0xff);'),
    ('js-mpp: account as contract', 'docs/mpp.mjs', 'return strkey(V_ACCOUNT, r.take(32));', 'return strkey(V_CONTRACT, r.take(32));'),
    ('js-mpp: pool address unsupported', 'docs/mpp.mjs', 'if (t === 4) return strkey(V_POOL', 'if (false) return strkey(V_POOL'),
    ('js-mpp: vec presence flag ignored', 'docs/mpp.mjs', 'if (t === 16) {\n    if (!r.u32()) return null;', 'if (t === 16) {'),
    ('js-mpp: symbol without padding', 'docs/mpp.mjs', 'new Uint8Array(8 + raw.length + ((4 - (raw.length % 4)) % 4))', 'new Uint8Array(8 + raw.length)'),
    ('js-mpp: open shape unchecked', 'docs/mpp.mjs', 'if (!sameKeys(v, OPEN_KEYS) || ', 'if ('),
    ('js-mpp: token may be an account', 'docs/mpp.mjs', '!isAddr(v.token, "C")', '!isAddr(v.token)'),
    ('js-mpp: negative deposit allowed', 'docs/mpp.mjs', '|| !isInt(v.amount) || BigInt(v.amount) < 0n) { skipped++', '|| !isInt(v.amount)) { skipped++'),
    ('js-mpp: unmatched not counted', 'docs/mpp.mjs', 'if (c === undefined) { unmatched++; continue; }', 'if (c === undefined) { continue; }'),
    ('js-mpp: recipient unchecked', 'docs/mpp.mjs', 'if (v.to !== c.to || ', 'if ('),
    ('js-mpp: zero withdraw counted', 'docs/mpp.mjs', 'BigInt(v.amount) <= 0n) continue;', 'BigInt(v.amount) < 0n) continue;'),
    ('js-mpp: duplicates counted', 'docs/mpp.mjs', 'if (seen.has(e.id)) continue;', 'if (false) continue;'),
    ('js-mpp: payer = recipient', 'docs/mpp.mjs', 'payer: c.from,', 'payer: c.to,'),
    ('js-mpp: token names not per network', 'docs/mpp.mjs', 'const names = TOKENS[network];', 'const names = TOKENS["stellar:testnet"];'),
    ('js-mpp: unknown network allowed', 'docs/mpp.mjs', 'if (!NETWORKS.includes(network)) throw', 'if (false) throw'),
    ('js-mpp: unknown token with 7 decimals', 'docs/mpp.mjs', 'out[k] = KNOWN.has(k) ?', 'out[k] = true ?'),
    ('js-mpp: funders from recipients', 'docs/mpp.mjs', 'funders: new Set(cs.map((c) => c.from)).size', 'funders: new Set(cs.map((c) => c.to)).size'),
    ('js-mpp: scan stops after one page', 'docs/mpp.mjs', 'if (last >= r.latestLedger - 1 && r.events.length < 1000) return', 'if (true) return'),
    ('js-mpp: full last page not re-asked', 'docs/mpp.mjs', ' && r.events.length < 1000) return', ') return'),
    ('js-mpp: cursor not used', 'docs/mpp.mjs', 'params = { filters: [flt], pagination: { limit: 1000, cursor } };', ';'),
    ('js-mpp: starts at the latest ledger', 'docs/mpp.mjs', 'const start = h.oldestLedger + START_MARGIN;', 'const start = h.latestLedger - 1;'),
    ("archive: conflict ignored", "archive.py", "elif old != rec:\n            conflicts += 1", "elif False:\n            conflicts += 1"),
    ("archive: conflict still writes", "archive.py", "if c1 or c2:", "if False:"),
    ("archive: new event dropped", "archive.py", "store[rec[\"id\"]] = rec\n", "pass\n"),
    ("archive: list withdraw kept", "archive.py", "return isinstance(v, dict) and set(v) == mpp.WITHDRAW_KEYS", "return True"),
    ("archive: any open kept", "archive.py", "return bool(mpp.channels([e])[0])", "return True"),
    ("archive: extra fields kept", "archive.py", "rec = {k: e[k] for k in FIELDS}", "rec = dict(e)"),
    ("archive: unsorted save", "archive.py", "for k in sorted(store):", "for k in store:"),
    ("archive: union not intersection", "archive.py", "lo, hi = max(first, wfirst), min(last, wlast)", "lo, hi = min(first, wfirst), max(last, wlast)"),
    ("archive: adjacent ranges apart", "archive.py", "if out and a <= out[-1][1] + 1:", "if out and a <= out[-1][1]:"),
    ("archive: overlap shrinks", "archive.py", "out[-1][1] = max(out[-1][1], b)", "out[-1][1] = b"),
    ("archive: old ranges forgotten", "archive.py", "merge_ranges(old.get(\"ledgers_scanned\", []), (lo, hi))", "merge_ranges([], (lo, hi))"),
    ("archive: gaps off by one", "archive.py", "\"gaps\": max(len(ranges) - 1, 0)", "\"gaps\": len(ranges)"),
    ("archive: empty window allowed", "archive.py", "if hi < lo:", "if False:"),
    ("archive: kept events not loaded", "archive.py", "store[e[\"id\"]] = e\n", "pass\n"),
    ("fee: failed kept", "feepayers.py", "or not op.get(\"transaction_successful\"):", "or False:"),
    ("fee: any op type", "feepayers.py", "if op.get(\"type\") != \"invoke_host_function\" or", "if False or"),
    ("fee: mint counted", "feepayers.py", "if (ch.get(\"type\") != \"transfer\" or", "if (False or"),
    ("fee: any issuer", "feepayers.py", "or ch.get(\"asset_issuer\") != history.USDC_ISSUER[network] or", "or False or"),
    ("fee: any recipient", "feepayers.py", " or ch.get(\"to\") != seller):", "):"),
    ("fee: inner source over fee account", "feepayers.py", "fee = tx.get(\"fee_account\") or tx.get(\"source_account\", \"\")", "fee = tx.get(\"source_account\", \"\")"),
    ("fee: payer check before known", "feepayers.py", "    if fee_payer in known:\n        return \"facilitator\"\n    if fee_payer == sender:\n        return \"payer_paid\"",
     "    if fee_payer == sender:\n        return \"payer_paid\"\n    if fee_payer in known:\n        return \"facilitator\""),
    ("fee: payer_paid dropped", "feepayers.py", "if fee_payer == sender:", "if False:"),
    ("fee: seller_paid dropped", "feepayers.py", "if fee_payer == seller:", "if False:"),
    ("fee: duplicates counted", "feepayers.py", "if key in seen:", "if False:"),
    ("fee: payers from seller", "feepayers.py", "s[\"payers\"].add(sender)", "s[\"payers\"].add(seller)"),
    ("fee: first is the newest", "feepayers.py", "min(s[\"first\"], at)", "max(s[\"first\"], at)"),
    ("fee: volume not added", "feepayers.py", "s[\"units\"] += units", "s[\"units\"] += 0"),
    ("fee: lightest first", "feepayers.py", "key=lambda r: (-r[\"transfers\"], r[\"fee_payer\"])", "key=lambda r: (r[\"transfers\"], r[\"fee_payer\"])"),
    ("fee: stops after one page", "feepayers.py", "if len(recs) < history.PAGE:", "if True:"),
    ("fee: cursor not advanced", "feepayers.py", "cur = recs[-1][\"paging_token\"]", "pass"),
    ("fee: max pages ignored", "feepayers.py", "if pages >= max_pages:", "if False:"),
    ("fee: change index dropped", "feepayers.py", "{history.op_index(op['id'])}:{j}\"", "{history.op_index(op['id'])}\""),
    ('links: seller-created check off', 'links.py', 'if cp is not None and cp == seller:', 'if False:'),
    ('links: payer-created check off', 'links.py', 'if cs is not None and cs == payer:', 'if False:'),
    ('links: same creator off', 'links.py', 'if cp is not None and cp == cs:', 'if False:'),
    ('links: unknown creators link', 'links.py', 'if cp is not None and cp == cs:', 'if cp == cs:'),
    ('links: kinds swapped', 'links.py', 'return "seller_created_payer"', 'return "payer_created_seller"'),
    ('links: seller further up not seen', 'links.py', 'if seller in ancestors(payer, creators):', 'if False:'),
    ('links: payer further up not seen', 'links.py', 'if payer in ancestors(seller, creators):', 'if False:'),
    ('links: any shared ancestor links', 'links.py', 'if seller in ancestors(payer, creators):', 'if set([seller, *ancestors(seller, creators)]) & set(ancestors(payer, creators)):'),
    ('links: five creations up', 'links.py', 'while len(out) < STEPS and', 'while len(out) <= STEPS and'),
    ('links: three creations read', 'links.py', 'for _ in range(STEPS):', 'for _ in range(STEPS - 1):'),
    ('links: five creations read', 'links.py', 'for _ in range(STEPS):', 'for _ in range(STEPS + 1):'),
    ('links: walk stops at a cached account', 'links.py', 'level = {cache[a] for a in level if cache[a] is not None}', 'level = {cache[a] for a in level if cache[a] is not None and cache[a] not in cache}'),
    ('links: history reads one creation up', 'links.py', 'fill_chains(a.network, {x for', 'fill_creators(a.network, {x for'),
    ('links: any first op', 'links.py', 'if recs and recs[0].get("type") == "create_account" and recs[0].get("account") == account:', 'if recs:'),
    ("links: other account's creator", 'links.py', ' and recs[0].get("account") == account:', ':'),
    ('links: non-x402 counted', 'links.py', 'or classify.label(p, listed) != "x402":', 'or False:'),
    ('links: duplicates counted', 'links.py', 'if p.tx in seen or', 'if False or'),
    ('links: linked volume lost', 'links.py', 'out["linked_units"] += p.amount', 'out["linked_units"] += 0'),
    ('links: independent payers from seller', 'links.py', 'out["independent_payers"].add(p.payer)', 'out["independent_payers"].add(p.payee)'),
    ('links: payer list names the payer', 'links.py', 'w["sellers"].add(p.payee)', 'w["sellers"].add(p.payer)'),
    ('links: payer list lightest first', 'links.py', 'key=lambda w: (-w["payments"],', 'key=lambda w: (w["payments"],'),
    ('links: payer list counts nothing', 'links.py', 'w["payments"] += 1', 'pass'),
    ('links: unknown creator is independent', 'links.py', 'if kind is None and (creators.get(p.payer) is None or creators.get(p.payee) is None):', 'if False:'),
    ('links: seller creator unknown', 'links.py', '(creators.get(p.payer) is None or creators.get(p.payee) is None):', '(creators.get(p.payer) is None):'),
    ('links: unknown volume lost', 'links.py', 'out["not_known_units"] += p.amount', 'pass'),
    ('links: unknown payers from seller', 'links.py', 'out["not_known_payers"].add(p.payer)', 'out["not_known_payers"].add(p.payee)'),
    ('links: every relay is the known one', 'links.py', 'if p.facilitator in history.FACILITATORS[p.network]:', 'if True:'),
    ('links: cache ignored', 'links.py', 'if a in cache:', 'if False:'),
    ('links: pairs lightest first', 'links.py', 'key=lambda r: (-r["payments"],', 'key=lambda r: (r["payments"],'),
    ('links: contract asks Horizon', 'links.py', 'if account.startswith("C"):  # contract', 'if False:  # contract'),
    ('links: contract payers not counted', 'links.py', 'out["contract_payer_payments"] += 1', 'pass'),
    ('links: contract count on seller', 'links.py', 'if p.payer.startswith("C"):', 'if p.payee.startswith("C"):'),
    ('links: error to stdout', 'links.py', '), file=sys.stderr)', '))'),
    ('links: default get not Horizon', 'links.py', 'get = get or horizon.get', 'get = get or (lambda u: {"_embedded": {"records": []}})'),
    ("mpp: no start margin", "mpp.py", "START_MARGIN = 20 ", "START_MARGIN = 1 "),
    ("mpp: more topics ignored", "mpp.py", '(["**"] if more_topics else [])', "[]"),
    ("js-mpp: no start margin", "docs/mpp.mjs", "const START_MARGIN = 20;", "const START_MARGIN = 1;"),
    ("wallets: string argument as u32", "wallets.py", 'struct.pack(">I", 18) + address_xdr(a)', 'struct.pack(">I", 3) + address_xdr(a)[4:8]'),
    ("wallets: name not padded", "wallets.py", 'name + b"\\0" * (-len(name) % 4)', "name"),
    ("wallets: accounts accepted", "wallets.py", "if version != scval.V_CONTRACT:", "if False:"),
    ("wallets: sim error ignored", "wallets.py", 'if "error" in res:', 'if "err" in res:'),
    ("wallets: no spending-limit getter", "wallets.py", '("get_spending_limit_data", "spending_limit"), ', ""),
    ("wallets: no recipients getter", "wallets.py", '("get_recipients", "recipients"), ', ""),
    ("wallets: no threshold getter", "wallets.py", ', ("get_threshold", "threshold"))', ")"),
    ("wallets: unknown policy is a threshold", "wallets.py", 'return {"address": policy, "kind": "other"}', 'return {"address": policy, "kind": "threshold"}'),
    ("wallets: getter without the wallet", "wallets.py", "getter, (rule_id, wallet)", "getter, (rule_id, policy)"),
    ("wallets: gap ends the read", "wallets.py", "                    continue\n                raise", "                    break\n                raise"),
    ("wallets: any sim error is a gap", "wallets.py", "if NOT_FOUND in str(e):", "if True:"),
    ("wallets: missing rules unsaid", "wallets.py", "None if len(rules) == count else f", "None if True else f"),
    ("wallets: reads past the count", "wallets.py", "if len(rules) == count:\n                break", "if False:\n                break"),
    ("wallets: weakest policy of a rule", "wallets.py", "return max((p[\"kind\"]", "return min((p[\"kind\"]"),
    ("wallets: strongest rule decides", "wallets.py", "return min((rule_kind(r)", "return max((rule_kind(r)"),
    ("wallets: unread wallet gets a status", "wallets.py", 'if why:\n        return "not_readable"', 'if False:\n        return "not_readable"'),
    ("wallets: rules for other contracts count", "wallets.py", 'or r["covers"] == ["CallContract", USDC[network]])', 'or r["covers"][0] == "CallContract")'),
    ("wallets: USDC rules skipped", "wallets.py", ' or r["covers"] == ["CallContract", USDC[network]])', ")"),
    ("wallets: expired rules count", "wallets.py", 'and (r["valid_until"] is None or r["valid_until"] >= ledger)', ""),
    ("wallets: last ledger is expired", "wallets.py", 'r["valid_until"] >= ledger', 'r["valid_until"] > ledger'),
    ("wallets: no rule is no policy", "wallets.py", 'return "no_rule"', 'return "no_policy"'),
    ("wallets: why dropped", "wallets.py", 'w["why"] = why', "pass"),
    ("wallets: account payers counted", "wallets.py", ' or not p.payer.startswith("C"):', ":"),
    ("wallets: non-x402 counted", "wallets.py", 'or classify.label(p, listed) != "x402"', "or False"),
    ("wallets: duplicates counted", "wallets.py", "if p.tx in seen or", "if False or"),
    ("wallets: first of two rule lists", "wallets.py", "if raw.count(key) != 1:", "if raw.count(key) < 1:"),
    ("wallets: any value as rule ids", "wallets.py", "return ids if isinstance(ids, list) and all(type(i) is int for i in ids) else None", "return ids"),
    ("wallets: bool as rule id", "wallets.py", "type(i) is int", "isinstance(i, int)"),
    ("wallets: one of several rules", "wallets.py", 'if ids == [r["id"]]]', 'if r["id"] in (ids or [])]'),
    ("wallets: units not summed", "wallets.py", "sum(p.amount for p in pays)", "pays[0].amount"),
    ("wallets: envelope by row key", "wallets.py", 'envelope(p.tx.split(":")[0])', "envelope(p.tx)"),
    ("wallets: old event shape skipped", "wallets.py", ', {"policies", "signers"})', ",)"),
    ("wallets: new event shape skipped", "wallets.py", '({"policy_ids", "signer_ids"}, ', "("),
    ("wallets: any event shape", "wallets.py", "and any(k <= set(v) for k in RULE_KEYS):", "and True:"),
    ("wallets: policy on every rule", "wallets.py", 'some_policy += any(', 'some_policy += all('),
    ("wallets: accounts counted per limit", "wallets.py", 'len({x["address"] for x in limits})', "len(limits)"),
    ("wallets: only the first rule's limit", "wallets.py", 'for r in w["rules"] for p in r["policies"] if p["kind"] == "spending_limit"]', 'for r in w["rules"][:2] for p in r["policies"] if p["kind"] == "spending_limit"]'),
    ("wallets: only the first policy's limit", "wallets.py", 'for p in r["policies"] if p["kind"] == "spending_limit"]', 'for p in r["policies"][:1] if p["kind"] == "spending_limit"]'),
    ("wallets: spent shown as the limit", "wallets.py", '{"units": value["spending_limit"]', '{"units": value["cached_total_spent"]'),
    ("wallets: limit shown as spent", "wallets.py", '"spent_units": value["cached_total_spent"]', '"spent_units": value["spending_limit"]'),
    ("wallets: error to stdout", "wallets.py", "), file=sys.stderr)", "))"),
    ("wallets: recent always", "wallets.py", "if a.recent:", "if True:"),
    ("seller: self counted as paid", "seller.py", "if sender == seller:", "if False:"),
    ("seller: dust settled", "seller.py", "if units < classify.DUST_FLOOR:", "if False:"),
    ("seller: dust floor inclusive", "seller.py", "if units < classify.DUST_FLOOR:", "if units <= classify.DUST_FLOOR:"),
    ("seller: other relays not settled", "seller.py", 'SETTLED = ("facilitator", "other_sponsor")', 'SETTLED = ("facilitator",)'),
    ("seller: known facilitator not settled", "seller.py", 'SETTLED = ("facilitator", "other_sponsor")', 'SETTLED = ("other_sponsor",)'),
    ("seller: ordinary transfers settled", "seller.py", 'SETTLED = ("facilitator", "other_sponsor")', 'SETTLED = ("facilitator", "other_sponsor", "payer_paid")'),
    ("seller: seller-paid transfers settled", "seller.py", 'SETTLED = ("facilitator", "other_sponsor")', 'SETTLED = ("facilitator", "other_sponsor", "seller_paid")'),
    ("seller: creators read for the facilitator's payers only", "seller.py", 'units, known) in SETTLED:', 'units, known) == "facilitator":'),
    ("seller: overlap counted twice", "seller.py", "out.setdefault(key, (fee, sender, units, at))", "out[(key, len(out))] = (fee, sender, units, at)"),
    ("seller: unknown creator is independent", "seller.py", "if creators.get(payer) is None or creators.get(seller) is None:", "if False:"),
    ("seller: unknown seller creator ignored", "seller.py", "if creators.get(payer) is None or creators.get(seller) is None:", "if creators.get(payer) is None:"),
    ("seller: link lost", "seller.py", "    if kind:\n        return \"linked\", kind", "    if False:\n        return \"linked\", kind"),
    ("seller: oldest first", "seller.py", "order=desc&limit=", "order=asc&limit="),
    ("seller: no transactions joined", "seller.py", '"&join=transactions" + ', '"" + '),
    ("seller: cursor not moved", "seller.py", 'cur = recs[-1]["paging_token"]', 'cur = ""'),
    ("seller: cut crawl called complete", "seller.py", "return rows, max_pages, False", "return rows, max_pages, True"),
    ("seller: payer cap ignored", "seller.py", "known)[:max_payers]", "known)"),
    ("seller: quiet payers looked up first", "seller.py", "return sorted(n, key=lambda a: (-n[a], a))", "return sorted(n, key=lambda a: (n[a], a))"),
    ("seller: one creation up", "seller.py", "links.fill_chains(network,", "links.fill_creators(network,"),
    ("seller: seller's creator not read", "seller.py", "{seller, *payers}", "{*payers}"),
    ("seller: creators read for nobody", "seller.py", "{}, get, pause) if payers else {}", "{}, get, pause)"),
    ("seller: payers by volume", "seller.py", 'key=lambda p: (-p["payments"], p["payer"])', 'key=lambda p: (-p["usdc"], p["payer"])'),
    ("seller: first is last", "seller.py", 'out["first"] = min(out["first"] or at, at)', 'out["first"] = max(out["first"] or at, at)'),
    ("seller: payer last not moved", "seller.py", 'max(p["last"], at)', 'p["last"]'),
    ("seller: state volume lost", "seller.py", 's["usdc"] += p["usdc"]', 's["usdc"] += 0'),
    ("seller: checksum skipped", "seller.py", 'if not (a.address.startswith("G") and bazaar.valid_strkey(a.address)):', 'if not (a.address.startswith("G") and len(a.address) == 56):'),
    ("seller: contract address accepted", "seller.py", 'if not (a.address.startswith("G") and bazaar.valid_strkey(a.address)):', 'if not bazaar.valid_strkey(a.address):'),
    ("seller: every HTTP error is a missing account", "seller.py", "return 4 if e.code == 404 else 3", "return 4"),
    ("seller: dead Horizon exits 0", "seller.py", 'print(f"Horizon unreachable: {type(e).__name__}", file=sys.stderr)\n        return 3', 'print(f"Horizon unreachable: {type(e).__name__}", file=sys.stderr)\n        return 0'),
    ("js-seller: other relays not settled", "docs/seller.mjs", 'const SETTLED = new Set(["facilitator", "other_sponsor"]);', 'const SETTLED = new Set(["facilitator"]);'),
    ("js-seller: known facilitator not settled", "docs/seller.mjs", 'const SETTLED = new Set(["facilitator", "other_sponsor"]);', 'const SETTLED = new Set(["other_sponsor"]);'),
    ("js-seller: ordinary transfers settled", "docs/seller.mjs", 'const SETTLED = new Set(["facilitator", "other_sponsor"]);', 'const SETTLED = new Set(["facilitator", "other_sponsor", "payer_paid"]);'),
    ("js-seller: creators read for the facilitator's payers only", "docs/seller.mjs", 'if (SETTLED.has(counts(seller, r, known))) n.set', 'if (counts(seller, r, known) === "facilitator") n.set'),
    ("js-seller: self counted as paid", "docs/seller.mjs", 'if (r.sender === seller) return "self";', ''),
    ("js-seller: dust floor inclusive", "docs/seller.mjs", 'if (r.units < DUST_FLOOR) return "dust";', 'if (r.units <= DUST_FLOOR) return "dust";'),
    ("js-seller: facilitator check off", "docs/seller.mjs", 'if (known.has(feePayer)) return "facilitator";', ''),
    ("js-seller: any issuer", "docs/seller.mjs", 'ch.asset_issuer !== ISSUERS[`${network}|USDC`]', 'false'),
    ("js-seller: failed transactions kept", "docs/seller.mjs", '|| !op.transaction_successful) continue;', ') continue;'),
    ("js-seller: other payees kept", "docs/seller.mjs", '|| ch.to !== seller) return;', ') return;'),
    ("js-seller: inner source not used", "docs/seller.mjs", 'tx.fee_account || tx.source_account || ""', 'tx.fee_account || ""'),
    ("js-seller: overlap counted twice", "docs/seller.mjs", 'if (!out.has(r.key)) out.set(r.key, r);', 'out.set(r.key + out.size, r);'),
    ("js-seller: unknown creator is independent", "docs/seller.mjs", 'return ["not_known", null];', 'return ["not_linked", null];'),
    ("js-seller: same creator off", "docs/seller.mjs", 'if (cp !== null && cp === cs) return "same_creator";', ''),
    ("js-seller: seller further up not seen", "docs/seller.mjs", 'if (ancestors(payer, creators).includes(seller)) return "seller_above_payer";', ''),
    ("js-seller: payer further up not seen", "docs/seller.mjs", 'if (ancestors(seller, creators).includes(payer)) return "payer_above_seller";', ''),
    ("js-seller: five creations up", "docs/seller.mjs", 'a !== null && out.length < STEPS;', 'a !== null && out.length <= STEPS;'),
    ("js-seller: three creations read", "docs/seller.mjs", 'step <= STEPS; step++', 'step < STEPS; step++'),
    ("js-seller: creators read twice", "docs/seller.mjs", 'if (a in creators) continue;', ''),
    ("page: no words for a link", "docs/app.mjs", 'seller_above_payer: "no: ', 'seller_above: "no: '),
    ("js-seller: contract asks Horizon", "docs/seller.mjs", 'if (account.startsWith("C")) return null;', ''),
    ("js-seller: any first operation", "docs/seller.mjs", 'recs[0].type === "create_account" && recs[0].account === account ?', 'true ?'),
    ("js-seller: cut crawl called complete", "docs/seller.mjs", 'if (recs.length < PAGE) complete = true;', 'complete = true;'),
    ("js-seller: payer cap ignored", "docs/seller.mjs", '.slice(0, maxPayers)', ''),
    ("js-app: unknown payers left out", "docs/app.mjs", "(l.not_known ? ", "(false ? "),
    ("js-app: old file prints undefined", "docs/app.mjs", '(l.by_known_facilitator === undefined ? "" :', '(false ? "" :'),
    ("js-app: relays are all payments", "docs/app.mjs", "${l.x402 - l.by_known_facilitator} through other relays", "${l.x402} through other relays"),
    ("js-app: top three are all payers", "docs/app.mjs", ".slice(0, 3).reduce((x, w)", ".reduce((x, w)"),
    ("js-seller: this seller counted as other", "docs/seller.mjs", '.filter((s) => s !== address)', ''),
    ("js-seller: first payer's sellers", "docs/seller.mjs", '.find((r) => r.payer === payer)', '.find((r) => true)'),
    ("js-seller: checksum skipped", "docs/seller.mjs", 'return strkey(V_ACCOUNT, raw.slice(1, 33)) === addr;', 'return true;'),
    ("onchain: independent from linked", "onchain.py", '"independent": out["not_linked"]["payments"]', '"independent": out["linked"]["payments"]'),
    ("onchain: not known counted as independent", "onchain.py", '"independent": out["not_linked"]["payments"]', '"independent": out["not_linked"]["payments"] + out["not_known"]["payments"]'),
    ("onchain: linked and not known swapped", "onchain.py", '"linked": out["linked"]["payments"], "not_known": out["not_known"]["payments"]', '"linked": out["not_known"]["payments"], "not_known": out["linked"]["payments"]'),
    ("onchain: payments passed as payers", "onchain.py", 'out["not_linked"]["payers"], "checked_at"', 'out["not_linked"]["payments"], "checked_at"'),
    ("onchain: linked payers count too", "onchain.py", 'out["not_linked"]["payers"], "checked_at"', 'out["not_linked"]["payers"] + out["linked"]["payers"], "checked_at"'),
    ("onchain: field renamed", "onchain.py", '"checked_at": checked_at}', '"checked": checked_at}'),
    ("onchain: time after the check", "onchain.py", "return record(check(network, address, max_pages), began)", "return record(check(network, address, max_pages), int(now()))"),
    ("onchain: failure not reported", "onchain.py", "[a for a, r in zip(sellers, got) if r is None]", "[]"),
    ("onchain: failure stays quiet", "onchain.py", 'print(f"{address}: {type(e).__name__}", file=sys.stderr)', "pass"),
    ("onchain: eight at once", "onchain.py", "ThreadPoolExecutor(4)", "ThreadPoolExecutor(8)"),
    ("onchain: one at a time", "onchain.py", "ThreadPoolExecutor(4)", "ThreadPoolExecutor(1)"),
    ("onchain: batch of thirty", "onchain.py", "MAX_BATCH = 20", "MAX_BATCH = 30"),
    ("onchain: batch limit off by one", "onchain.py", "if len(sellers) > MAX_BATCH:", "if len(sellers) >= MAX_BATCH:"),
    ("onchain: comments kept", "onchain.py", 'line.split("#")[0].strip()', "line.strip()"),
    ("onchain: page limit ignored", "onchain.py", "check_all(a.network, sellers, a.max_pages, check, now)", "check_all(a.network, sellers, 10, check, now)"),
    ("onchain: empty file written", "onchain.py", "    if not records:\n        return 3", "    if False:\n        return 3"),
    ("onchain: partial run exits 0", "onchain.py", "return 5 if failed else 0", "return 0"),
    ("wallets: account argument typed as a contract", "wallets.py", 'return struct.pack(">II", 0, 0) + raw', 'return struct.pack(">I", 1) + raw'),
    ("gate: another registry accepted", "gate.py", 'if policy["registry"] != REGISTRY:', "if False:"),
    ("gate: any contract error is a refusal", "gate.py", "if not code or int(code.group(1)) not in REASONS:", "if not code:"),
    ("gate: refusal shown as pay", "gate.py", "out.update(pay=False,", "out.update(pay=True,"),
    ("gate: refusal exits 0", "gate.py", 'return 0 if out["pay"] else 4', "return 0"),
    ("gate: checksum skipped", "gate.py", "if not bazaar.valid_strkey(a.seller):", "if len(a.seller) != 56:"),
    ("gate: the wallet's own check", "gate.py", '"get_check", (seller,)', '"get_check", (WALLET,)'),
    ("gate: age as minimum", "gate.py", 'policy["min_independent_payers"], "max_age_secs"', 'policy["max_age_secs"], "max_age_secs"'),
    ("gate: codes swapped", "gate.py", '3: "CheckTooOld", 4: "TooFewIndependentPayers"', '3: "TooFewIndependentPayers", 4: "CheckTooOld"'),
    ("gate: another rule", "gate.py", "RULE = 0 ", "RULE = 1 "),
    ("gate: dead RPC exits 0", "gate.py", "file=sys.stderr)\n        return 3", "file=sys.stderr)\n        return 0"),
    ("js-gate: another registry accepted", "docs/gate.mjs", "if (policy.registry !== REGISTRY)", "if (false)"),
    ("js-gate: any contract error is a refusal", "docs/gate.mjs", "if (!code || !(code in REASONS)) throw e;", "if (!code) throw e;"),
    ("js-gate: refusal shown as pay", "docs/gate.mjs", "Object.assign(out, { pay: false,", "Object.assign(out, { pay: true,"),
    ("js-gate: checksum skipped", "docs/gate.mjs", "if (strkey(account ? V_ACCOUNT : V_CONTRACT, key) !== addr)", "if (false)"),
    ("js-gate: account typed as a contract", "docs/gate.mjs", "return account ? [", "return false ? ["),
    ("js-gate: account called as a contract", "docs/gate.mjs", 'if (contract[0] !== "C") throw', "if (false) throw"),
    ("js-gate: name not padded", "docs/gate.mjs", "...new Array((4 - (name.length % 4)) % 4).fill(0),", ""),
    ("js-gate: name padded to a full word more", "docs/gate.mjs", "(4 - (name.length % 4)) % 4)", "4 - (name.length % 4))"),
    ("js-gate: the wallet asked about itself", "docs/gate.mjs", '"would_pay", [RULE, WALLET, seller]', '"would_pay", [RULE, WALLET, WALLET]'),
    ("guard: no check passes", "docs/guard.mjs", 'if (!check) return "SellerNotChecked";', 'if (!check) return null;'),
    ("guard: age limit exclusive", "docs/guard.mjs", "Number(check.checked_at) <= maxAgeSecs)", "Number(check.checked_at) < maxAgeSecs)"),
    ("guard: missing time passes", "docs/guard.mjs", "if (!(nowSecs - Number(check.checked_at) <= maxAgeSecs))", "if (nowSecs - Number(check.checked_at) > maxAgeSecs)"),
    ("guard: missing payers pass", "docs/guard.mjs", "if (!(Number(check.independent_payers) >= minIndependentPayers))", "if (Number(check.independent_payers) < minIndependentPayers)"),
    ("guard: one payer more", "docs/guard.mjs", "Number(check.independent_payers) >= minIndependentPayers", "Number(check.independent_payers) > minIndependentPayers"),
    ("guard: linked payers count", "docs/guard.mjs", "independent_payers: r.not_linked.payers", "independent_payers: r.not_linked.payers + r.linked.payers"),
    ("guard: unknown payers count", "docs/guard.mjs", "independent_payers: r.not_linked.payers", "independent_payers: r.not_linked.payers + r.not_known.payers"),
    ("guard: contract payee sent to Horizon", "docs/guard.mjs", "if (!seller.validAccount(address)) return null;", ""),
    ("guard: record of the payment's network", "docs/guard.mjs", "seller.check(MAINNET, address, getJSON)", 'seller.check("stellar:testnet", address, getJSON)'),
    ("guard: registry always asked", "docs/guard.mjs", '["registry", registry, () =>', '["registry", true, () =>'),
    ("guard: live always asked", "docs/guard.mjs", '["live", live, () =>', '["live", true, () =>'),
    ("guard: no answer pays", "docs/guard.mjs", "last ??= out(source, null, `NoAnswer: ${String(e?.message ?? e).slice(0, 200)}`);", "last ??= out(source, null, null);"),
    ("guard: a failure hides the old answer", "docs/guard.mjs", "last ??= out(", "last = out("),
    ("guard: every refusal read again", "docs/guard.mjs", 'if (last.pay || last.reason === "TooFewIndependentPayers") return last;', "if (last.pay) return last;"),
    ("guard: first answer is final", "docs/guard.mjs", 'if (last.pay || last.reason === "TooFewIndependentPayers") return last;', "return last;"),
    ("guard: both sources off allowed", "docs/guard.mjs", "if (!registry && !live) throw", "if (false) throw"),
    ("guard: limits of 0 allowed", "docs/guard.mjs", "if (!Number.isInteger(n) || n < 1)", "if (!Number.isInteger(n))"),
    ("guard: limits not checked when made", "docs/guard.mjs", "  valid(opts); // a bad number", "  // a bad number"),
    ("guard: other networks pass", "docs/guard.mjs", 'otherNetworks = "refuse", cacheSecs', 'otherNetworks = "allow", cacheSecs'),
    ("guard: typo in otherNetworks accepted", "docs/guard.mjs", 'if (!["refuse", "allow"].includes(otherNetworks)) throw', "if (false) throw"),
    ("guard: every network judged", "docs/guard.mjs", "if (!networks.includes(network)) {", "if (false) {"),
    ("guard: refusal not passed on", "docs/guard.mjs", "return d.pay ? undefined : { abort: true, reason: explain(d) };", "return undefined;"),
    ("guard: kept forever", "docs/guard.mjs", "if (!d || now() - d.at >= cacheSecs) {", "if (!d) {"),
    ("guard: kept a second too long", "docs/guard.mjs", "now() - d.at >= cacheSecs", "now() - d.at > cacheSecs"),
    ("guard: nothing kept", "docs/guard.mjs", "if (d.check) kept.set(payTo, d);", ""),
    ("guard: a missing answer kept", "docs/guard.mjs", "if (d.check) kept.set(payTo, d);", "kept.set(payTo, d);"),
    ("guard: one answer for all sellers", "docs/guard.mjs", "let d = kept.get(payTo);", "let d = [...kept.values()][0];"),
    ("operators: contract payer is itself", "mpp_operators.py", "return senders[chan[\"tx\"]] if chan[\"from\"].startswith(\"C\") else chan[\"from\"]",
     "return chan[\"from\"]"),
    ("operators: sender for every payer", "mpp_operators.py", "return senders[chan[\"tx\"]] if chan[\"from\"].startswith(\"C\") else chan[\"from\"]",
     "return senders.get(chan[\"tx\"], chan[\"from\"])"),
    ("operators: fee account as sender", "mpp_operators.py", "[\"source_account\"]",
     "[\"fee_account\"]"),
    ("operators: nothing joined", "mpp_operators.py", "            parent[find(a)] = find(c)",
     "            pass"),
    ("operators: any shared creator joins", "mpp_operators.py", "    parent = {a: a for a in accounts}",
     "    accounts = set(accounts) | {creators[a] for a in accounts if creators.get(a)}\n    parent = {a: a for a in accounts}"),
    ("operators: created recipient not own", "mpp_operators.py", "or rep.get(creators.get(to)) == rep[who[k]]",
     ""),
    ("operators: recipient as creator not own", "mpp_operators.py", "or any(creators.get(a) == to and rep[a] == rep[who[k]] for a in rep)",
     ""),
    ("operators: any operator's creator is own", "mpp_operators.py", "creators.get(a) == to and rep[a] == rep[who[k]] for a in rep",
     "creators.get(a) == to for a in rep"),
    ("operators: self payment not own", "mpp_operators.py", "rep.get(to) == rep[who[k]] or",
     ""),
    ("operators: by_sender counts keys", "mpp_operators.py", "c[\"from\"].startswith(\"C\")\n        to",
     "c[\"from\"].startswith(\"G\")\n        to"),
    ("operators: quietest first", "mpp_operators.py", "rows.sort(key=lambda o: (-o[\"channels\"], o[\"accounts\"]))",
     "rows.sort(key=lambda o: (o[\"channels\"], o[\"accounts\"]))"),
    ("operators: payers counted as operators", "mpp_operators.py", "\"operators\": len(rows)",
     "\"operators\": len({c[\"from\"] for c in chans.values()})"),
    ("operators: senders asked again", "mpp_operators.py", "and c[\"tx\"] not in senders:",
     ":"),
    ("operators: keys' senders asked too", "mpp_operators.py", "if c[\"from\"].startswith(\"C\") and c[\"tx\"]",
     "if c[\"tx\"]"),
    ("operators: recipients' creators not read", "mpp_operators.py", " | {c[\"to\"] for c in chans.values()}\n        links",
     "\n        links"),
    ("operators: Horizon failure exits 0", "mpp_operators.py", "        return 3\n    if a.out:",
     "        return 0\n    if a.out:"),
    ("operators: testnet allowed", "mpp_operators.py", "choices=[\"stellar:pubnet\"]",
     "choices=[\"stellar:pubnet\", \"stellar:testnet\"]"),
]


TESTS = {"classify.py": "test_classify.py", "horizon.py": "test_horizon.py", "bazaar.py": "test_bazaar.py",
         "docs/tracker.mjs": "test_parity.py", "history.py": "test_history.py",
         "scval.py": "test_mpp.py", "mpp.py": "test_mpp.py", "docs/mpp.mjs": "test_parity.py",
         "archive.py": "test_archive.py", "feepayers.py": "test_feepayers.py", "links.py": "test_links.py", "mpp_operators.py": "test_mpp_operators.py",
         "wallets.py": "test_wallets.py", "seller.py": "test_seller.py", "docs/seller.mjs": "test_parity.py",
         "onchain.py": "test_onchain.py", "gate.py": "test_gate.py",
         "docs/gate.mjs": "test_parity.py", "docs/guard.mjs": "test_guard.mjs", "docs/app.mjs": "test_parity.py"}


# No .pyc files: Python trusts one when the source's size and its mtime in whole seconds match. A mutant that keeps the
# size, undone within the same second, would stay in force for every later test in that copy.
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}


def run(root, src):
    runner = ["node", "--test"] if TESTS[src].endswith(".mjs") else [sys.executable]
    return subprocess.run([*runner, str(root / TESTS[src])], capture_output=True, text=True,
                          timeout=120, env=ENV).returncode == 0


FILES = ("classify.py", "horizon.py", "bazaar.py", "test_classify.py", "test_horizon.py", "test_bazaar.py",
         "test_parity.py", "parity_cli.mjs", "history.py", "test_history.py", "scval.py", "mpp.py", "test_mpp.py",
         "archive.py", "test_archive.py", "feepayers.py", "test_feepayers.py", "links.py", "test_links.py",
         "mpp_operators.py", "test_mpp_operators.py",
         "wallets.py", "test_wallets.py", "seller.py", "test_seller.py", "onchain.py", "test_onchain.py",
         "gate.py", "test_gate.py", "test_guard.mjs", "README.md")
CONTRACT_FILES = ("seller-check/src/lib.rs", "seller-registry/src/lib.rs",  # compared by test_onchain.py
                  "seller-policy/src/lib.rs")  # and by test_gate.py


def copy_to(root):
    root.mkdir()
    for f in FILES:
        shutil.copy(HERE / f, root / f)
    (root / "docs").mkdir()
    for f in ("tracker.mjs", "mpp.mjs", "seller.mjs", "gate.mjs", "guard.mjs", "app.mjs"):
        shutil.copy(HERE / "docs" / f, root / "docs" / f)
    for f in CONTRACT_FILES:
        (root / "contracts" / f).parent.mkdir(parents=True)
        shutil.copy(HERE / "contracts" / f, root / "contracts" / f)
    for d in ("fixtures", "listed", "data"):
        shutil.copytree(HERE / d, root / d)
    return root


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("only", nargs="?", default="")
    ap.add_argument("--jobs", type=int, default=1)
    a = ap.parse_args()
    chosen = [m for m in MUTANTS if a.only in m[0]]
    for name, src, old, _ in MUTANTS:
        if (HERE / src).read_text().count(old) != 1:
            print("NOT APPLIED", name)
            return 2
    with tempfile.TemporaryDirectory(prefix=".mut-", dir=HERE) as td:
        roots = queue.Queue()
        for i in range(a.jobs):  # one copy of the repo per worker, so a mutant never meets another one
            roots.put(copy_to(Path(td) / str(i)))

        def green(src):
            root = roots.get()
            try:
                return run(root, src)
            finally:
                roots.put(root)

        def red(mutant):
            name, src, old, new = mutant
            root = roots.get()
            try:
                orig = (root / src).read_text()
                (root / src).write_text(orig.replace(old, new))
                try:
                    return not run(root, src)
                finally:
                    (root / src).write_text(orig)
            finally:
                roots.put(root)

        with concurrent.futures.ThreadPoolExecutor(a.jobs) as pool:
            for src, ok in zip(TESTS, pool.map(green, TESTS)):
                if not ok:
                    print("CONTROL RED (unmutated copy fails!)", src)
                    return 4
            print("CONTROL GREEN", flush=True)
            bad = 0
            for mutant, is_red in zip(chosen, pool.map(red, chosen)):
                print(("RED " if is_red else "SURVIVED ") + mutant[0], flush=True)
                bad += not is_red
    print(f"{len(chosen) - bad}/{len(chosen)} mutants red" + (f" (only '{a.only}')" if a.only else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
