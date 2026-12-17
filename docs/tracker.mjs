// Browser port of classify.py + horizon.payments_from_ops, kept line for line with the Python.
// test_parity.py runs both on the same rows and fails on any difference, so the live page and the CLI
// report the same numbers. Amounts are BigInt in the token's smallest unit (USDC on Stellar: 7 decimals).

export const NETWORKS = ["stellar:pubnet", "stellar:testnet"];
export const USDC_DECIMALS = 7;
export const DUST_FLOOR = 10000n; // 0.001 USDC
// Circle's USDC issuers (horizon.ISSUERS): an asset merely named USDC is not counted
export const ISSUERS = { "stellar:pubnet|USDC": "GA5ZSEJYB37JRC5AVCIA5MOP4RHTM335X2KGX3IHOJAPP5RE34K4KZVN",
  "stellar:testnet|USDC": "GBBD47IF6LWK7P7MDEVSCWR7DPUWV3NY3DTQEVFL4NAT4AQH3ZLLFLA5" };

export function label(p, listed, dustFloor = DUST_FLOOR) {
  if (p.payer === p.payee) return "self";
  if (p.amount < dustFloor) return "dust";
  if (listed.has(p.payee)) return "x402";
  return "relay";
}

export function isContract(addr) {
  return addr.startsWith("C");
}

export function summarize(payments, listed, network, dustFloor = DUST_FLOOR) {
  if (!NETWORKS.includes(network)) throw new Error(`unknown network ${network}`);
  const s = { network, raw: 0, self: 0, dust: 0, x402: 0, relay: 0, clean: 0,
    clean_volume: 0n, x402_volume: 0n, relay_volume: 0n, payers: 0, payees: 0, contract_payers: 0 };
  const payers = new Set(), payees = new Set(), cpayers = new Set(), seen = new Set();
  for (const p of payments) {
    if (p.network !== network) throw new Error(`row ${p.tx} is on ${p.network}, not ${network}`);
    if (seen.has(p.tx)) continue;
    seen.add(p.tx);
    s.raw += 1;
    const kind = label(p, listed, dustFloor);
    s[kind] += 1;
    if (kind === "self" || kind === "dust") continue;
    s.clean += 1;
    s.clean_volume += p.amount;
    s[kind + "_volume"] += p.amount;
    payers.add(p.payer);
    payees.add(p.payee);
    if (isContract(p.payer)) cpayers.add(p.payer);
  }
  s.payers = payers.size; s.payees = payees.size; s.contract_payers = cpayers.size;
  return s;
}

export function fmtAmount(units, decimals = USDC_DECIMALS) {
  const neg = units < 0n;
  const a = neg ? -units : units;
  const d = 10n ** BigInt(decimals);
  return `${neg ? "-" : ""}${a / d}.${(a % d).toString().padStart(decimals, "0")}`;
}

export function amountUnits(text, decimals = USDC_DECIMALS) {
  const neg = text.startsWith("-");
  const body = text.replace(/^-+/, "");
  const dot = body.indexOf(".");
  const whole = dot < 0 ? body : body.slice(0, dot);
  const frac = dot < 0 ? "" : body.slice(dot + 1);
  if (!/^[0-9]+$/.test(whole) || (frac && !/^[0-9]+$/.test(frac)) || frac.length > decimals) {
    throw new Error(`bad amount ${JSON.stringify(text)}`);
  }
  const units = BigInt(whole) * 10n ** BigInt(decimals) + BigInt((frac || "0").padEnd(decimals, "0"));
  return neg ? -units : units;
}

export function paymentsFromOps(network, txHash, ops, token = "USDC") {
  const rows = [];
  ops.forEach((op, i) => {
    if (op.type !== "invoke_host_function" || !op.transaction_successful) return;
    (op.asset_balance_changes || []).forEach((ch, j) => {
      if (ch.type !== "transfer" || ch.asset_code !== token || ch.asset_issuer !== ISSUERS[`${network}|${token}`]) return;
      rows.push({ network, tx: `${txHash}:${i}:${j}`, payer: ch.from, payee: ch.to,
        amount: amountUnits(ch.amount), token, facilitator: op.source_account || "" });
    });
  });
  return rows;
}

// port of history.months: [[YYYY-MM, x402 payments, x402 volume (BigInt)]] from daily.json, months sorted
export function months(daily) {
  const out = new Map();
  for (const [day, s] of Object.entries(daily)) {
    const [c, v] = out.get(day.slice(0, 7)) || [0, 0n];
    out.set(day.slice(0, 7), [c + s.x402, v + amountUnits(s.x402_volume)]);
  }
  return [...out.keys()].sort().map((m) => [m, out.get(m)[0], out.get(m)[1]]);
}

// listed.txt: one payTo per line, '#' lines are comments (same format as listed/*.txt in the repo)
export function parseListed(text) {
  return new Set(text.split("\n").map((x) => x.trim()).filter((x) => x && !x.startsWith("#")));
}
