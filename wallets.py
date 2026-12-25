#!/usr/bin/env python3
"""Do the smart accounts that pay x402 sellers have a spending limit on them?

    python3 wallets.py --network stellar:pubnet --data data --listed listed/listed-stellar-pubnet.txt [--recent] [--out f.json]
    python3 wallets.py --network stellar:pubnet --address C...      # inspect one wallet, no history needed

A payer with a contract address (C...) can be a smart account. OpenZeppelin's smart accounts keep «context rules»:
each rule says which calls it covers (every call, or calls to one contract), who signs, and which policy contracts
must agree. This reads those rules through the account's own getters, `get_context_rules_count` and
`get_context_rule`, with Stellar RPC `simulateTransaction`: nothing is signed and nothing is sent.

A policy is not always a limit: the most common one only counts signatures. So each policy is asked which getter of
OpenZeppelin's policies it answers: `get_spending_limit_data` (spending_limit), `get_recipients` (recipients),
`get_threshold` (threshold: a number or weight of signatures), none of them (other).

Status of a wallet = its weakest rule that could authorize a USDC payment, because the payer picks the rule:
  no_policy       such a rule has no policy at all
  threshold       such a rule only asks for enough signatures
  other           such a rule has a policy this tool does not know, and no limit
  recipients      such a rule limits who gets paid, not how much
  spending_limit  every such rule has a spending limit
  no_rule         no rule in force covers a USDC transfer now
  not_readable    the contract has no such getters, or not every rule was found
The owner's key often has a rule without a limit and the agent's key a second one with a limit, so each payment is
also reported by the rule that signed it: its id is in the signed `context_rule_ids` of the transaction.
A rule could authorize the payment if it covers every call or calls to the USDC contract, and has not expired. The
rules are read as they are now, not as they were when the payment was made.

--recent adds every smart account on the network that added a context rule in the RPC's window (7 days), found by its
`context_rule_added` events; all rules of each one are read.
Exit 0 ok · 3 RPC unreachable or answered in an unexpected shape (nothing is written).
"""
import argparse
import base64
import concurrent.futures
import json
import os
import struct
import sys

import classify
import history
import horizon
import mpp
import scval

RANK = ("no_policy", "threshold", "other", "recipients", "spending_limit")  # weakest first
STATUSES = RANK + ("no_rule", "not_readable")
GETTERS = (("get_spending_limit_data", "spending_limit"), ("get_recipients", "recipients"), ("get_threshold", "threshold"))
RULE_KEYS = ({"policy_ids", "signer_ids"}, {"policies", "signers"})  # context_rule_added, newer and older contracts
USDC = {net: next(a for a, code in t.items() if code == "USDC") for net, t in mpp.TOKENS.items()}
NOT_FOUND = "Error(Contract, #3000)"  # OpenZeppelin SmartAccountError::ContextRuleNotFound
MAX_IDS = 100  # rule ids only grow and removed rules leave gaps, so stop somewhere


class SimError(Exception):
    """The simulated call itself failed (as opposed to the RPC)."""


def contract_raw(addr):
    version, raw = scval.strkey_raw(addr)
    if version != scval.V_CONTRACT:
        raise ValueError("not a contract address")
    return raw


def address_xdr(addr):
    """ScAddress of an account (G...) or a contract (C...)."""
    version, raw = scval.strkey_raw(addr)
    if version == scval.V_ACCOUNT:
        return struct.pack(">II", 0, 0) + raw
    return struct.pack(">I", 1) + contract_raw(addr)


def call_xdr(contract, function, args=()):
    """Base64 TransactionEnvelope calling `function`; an int argument is a u32, a string an address.
    Unsigned, all-zero source: simulation only."""
    raw = contract_raw(contract)
    argv = [struct.pack(">II", 3, a) if isinstance(a, int) else struct.pack(">I", 18) + address_xdr(a) for a in args]
    name = function.encode()
    return base64.b64encode(
        struct.pack(">II", 2, 0) + bytes(32)      # envelope v1; source: ed25519, zero key
        + struct.pack(">Iq", 100, 1)              # fee, sequence number
        + struct.pack(">II", 0, 0)                # no preconditions, no memo
        + struct.pack(">III", 1, 0, 24)           # one operation, no source of its own, InvokeHostFunction
        + struct.pack(">II", 0, 1) + raw          # InvokeContract; address type: contract
        + struct.pack(">I", len(name)) + name + b"\0" * (-len(name) % 4)
        + struct.pack(">I", len(argv)) + b"".join(argv)
        + struct.pack(">III", 0, 0, 0)            # no auth entries, ext 0, no signatures
    ).decode()


def simulate(network, contract, function, args=(), rpc=None):
    """(return value, latest ledger) of a read-only call. SimError if the call fails."""
    rpc = rpc or (lambda method, params: mpp.rpc_call(mpp.RPC[network], method, params))
    res = rpc("simulateTransaction", {"transaction": call_xdr(contract, function, args)})
    if "error" in res:
        raise SimError(res["error"])
    return scval.decode(res["results"][0]["xdr"]), res["latestLedger"]


def policy_info(network, wallet, rule_id, policy, rpc=None):
    """{address, kind} of one policy; a spending limit also gets `limit`: the amount allowed per period and what the
    policy says is already spent, in the token's smallest unit, and the period in ledgers."""
    for getter, kind in GETTERS:
        try:
            value, _ = simulate(network, policy, getter, (rule_id, wallet), rpc=rpc)
        except SimError:
            continue
        info = {"address": policy, "kind": kind}
        if kind == "spending_limit":
            info["limit"] = {"units": value["spending_limit"], "period_ledgers": value["period_ledgers"],
                             "spent_units": value["cached_total_spent"]}
        return info
    return {"address": policy, "kind": "other"}


def read_rules(network, contract, rpc=None):
    """(rules, ledger, why): why is None when every rule was read, else the reason they were not."""
    rules, ledger = [], None
    try:
        count, ledger = simulate(network, contract, "get_context_rules_count", rpc=rpc)
        for i in range(MAX_IDS):
            if len(rules) == count:
                break
            try:
                r, ledger = simulate(network, contract, "get_context_rule", (i,), rpc=rpc)
            except SimError as e:
                if NOT_FOUND in str(e):
                    continue
                raise
            rules.append({"id": r["id"], "name": r["name"], "covers": r["context_type"],
                          "signers": [s[0] for s in r["signers"]],
                          "policies": [policy_info(network, contract, r["id"], p, rpc) for p in r["policies"]],
                          "valid_until": r["valid_until"]})
    except SimError as e:  # no such getter, or not a smart account at all: say so, never guess a status
        return rules, ledger, str(e).split("\n")[0][:120]
    return rules, ledger, None if len(rules) == count else f"found {len(rules)} of {count} rules"


def rule_kind(rule):
    """The strongest policy on one rule."""
    return max((p["kind"] for p in rule["policies"]), key=RANK.index, default="no_policy")


def status(network, rules, ledger, why=None):
    """One of STATUSES for a USDC payment out of a wallet with these rules."""
    if why:
        return "not_readable"
    able = [r for r in rules
            if (r["covers"] == ["Default"] or r["covers"] == ["CallContract", USDC[network]])
            and (r["valid_until"] is None or r["valid_until"] >= ledger)]
    if not able:
        return "no_rule"
    return min((rule_kind(r) for r in able), key=RANK.index)


def inspect(network, contract, rpc=None):
    rules, ledger, why = read_rules(network, contract, rpc)
    w = {"address": contract, "status": status(network, rules, ledger, why), "ledger": ledger, "rules": rules}
    if why:
        w["why"] = why
    return w


def contract_payers(payments, listed):
    """Contract payer -> its x402 payments. Keys counted once."""
    seen, out = set(), {}
    for p in payments:
        if p.tx in seen or classify.label(p, listed) != "x402" or not p.payer.startswith("C"):
            continue
        seen.add(p.tx)
        out.setdefault(p.payer, []).append(p)
    return out


def tx_envelope(network, tx_hash):
    return horizon.get(f"{horizon.HORIZON[network]}/transactions/{tx_hash}")["envelope_xdr"]


def summarize(network, payers, rpc=None, envelope=None):
    envelope = envelope or (lambda h: tx_envelope(network, h))
    by = {s: {"wallets": 0, "payments": 0, "units": 0} for s in STATUSES}
    used = dict.fromkeys(RANK + ("unknown",), 0)
    wallets = []
    for addr, pays in sorted(payers.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        w, units = inspect(network, addr, rpc), sum(p.amount for p in pays)
        b = by[w["status"]]
        b["wallets"] += 1
        b["payments"] += len(pays)
        b["units"] += units
        for p in pays:
            used[used_kind(w, rules_used(envelope(p.tx.split(":")[0])))] += 1
        wallets.append(dict(w, payments=len(pays), units=classify.fmt_amount(units)))
    for b in by.values():
        b["units"] = classify.fmt_amount(b["units"])
    return {"network": network, "contract_payers": len(wallets), "payments": sum(w["payments"] for w in wallets),
            "by_status": by, "payments_by_rule_used": used, "wallets": wallets}


def rules_used(envelope_b64):
    """The context rule ids signed in a transaction envelope, or None if there is not exactly one such list."""
    raw, key = base64.b64decode(envelope_b64), struct.pack(">II", 15, 16) + b"context_rule_ids"
    if raw.count(key) != 1:
        return None
    r = scval.Reader(raw[raw.index(key) + len(key):])
    try:
        ids = scval.scval(r)
    except ValueError:
        return None
    return ids if isinstance(ids, list) and all(type(i) is int for i in ids) else None


def used_kind(wallet, ids):
    """What guards the rule that signed the payment (as it is now); «unknown» if it cannot be told."""
    kinds = [rule_kind(r) for r in wallet["rules"] if ids == [r["id"]]]
    return kinds[0] if kinds else "unknown"


def recent(network, rpc=None, scan=None):
    """Every smart account that added a context rule in the RPC window, by what guards it now (all its rules, also
    the ones added before the window)."""
    scan = scan or (lambda topic: mpp.scan(mpp.RPC[network], topic, more_topics=True))
    events, first, last = scan("context_rule_added")
    accounts = set()
    for e in events:
        try:
            v = scval.decode(e["value"])
        except ValueError:
            continue
        if isinstance(v, dict) and "context_type" in v and any(k <= set(v) for k in RULE_KEYS):
            accounts.add(e["contractId"])
    by, some_policy, limits = dict.fromkeys(STATUSES, 0), 0, []
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for w in pool.map(lambda addr: inspect(network, addr, rpc), sorted(accounts)):
            by[w["status"]] += 1
            some_policy += any(r["policies"] for r in w["rules"])
            limits += [{"address": w["address"], "rule": r["id"], "name": r["name"], "covers": r["covers"], **p["limit"]}
                       for r in w["rules"] for p in r["policies"] if p["kind"] == "spending_limit"]
    return {"ledgers": [first, last], "accounts": len(accounts), "by_status": by,
            "policy_on_some_rule": some_policy, "limit_on_some_rule": len({x["address"] for x in limits}),
            "limits": limits}  # which rule of which account, so the count can be checked with --address


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--network", required=True, choices=classify.NETWORKS)
    ap.add_argument("--data")
    ap.add_argument("--listed")
    ap.add_argument("--address")
    ap.add_argument("--recent", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    if not a.address and not (a.data and a.listed):
        ap.error("give --address, or --data and --listed")
    try:
        if a.address:
            out = inspect(a.network, a.address)
        else:
            with open(a.listed) as f:
                listed = {l.split("#")[0].strip() for l in f if l.split("#")[0].strip()}
            path = os.path.join(a.data, a.network.replace(":", "-"), "payments.jsonl")
            out = summarize(a.network, contract_payers([p for p, _ in history.load_rows(path)], listed))
            if a.recent:
                out["recent"] = recent(a.network)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": f"{type(e).__name__}: {e}"[:300]}), file=sys.stderr)
        return 3
    if a.out:
        with open(a.out, "w") as f:
            json.dump(out, f, indent=1)
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
