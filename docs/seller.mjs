// Browser port of seller.py (with the parts of history.py, feepayers.py and links.py it uses), kept to the Python by
// test_parity.py. Answers one question about one x402 seller: who pays it, and are the payers independent of it?
// Amounts are BigInt in USDC's smallest unit. `getJSON(url)` is passed in, so the tests run it without a network.
import { DUST_FLOOR, ISSUERS, amountUnits, fmtAmount } from "./tracker.mjs";
import { V_ACCOUNT, strkey } from "./mpp.mjs";

export const HORIZON = { "stellar:pubnet": "https://horizon.stellar.org",
  "stellar:testnet": "https://horizon-testnet.stellar.org" };
export const FACILITATORS = {
  "stellar:pubnet": new Set(["GA5SXMFJTUPTZRIEKM6XZLCYOZRMUEE6KGAHL3GXDBG64DYOUIWYIF3M"]),
  "stellar:testnet": new Set(["GC6CSXBV4C6RL3HEDTW57KXYXSSXKAWKGYDEOSATXM3XNKXSR2VRYN3K",
    "GC5OLUZ4WANPN6VT7YGTK2SRMZG762KOVKJXHWIO4K57UBASO2FMNRET"]) };
export const KINDS = ["facilitator", "other_sponsor", "payer_paid", "seller_paid"];
const SETTLED = new Set(["facilitator", "other_sponsor"]); // a third account paid the fee
export const STATES = ["linked", "not_linked", "not_known"];
const PAGE = 200;
const B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

// a G... account address with the right length, version byte and checksum
export function validAccount(addr) {
  if (typeof addr !== "string" || !/^G[A-Z2-7]{55}$/.test(addr)) return false;
  let bits = 0n;
  for (const ch of addr) bits = (bits << 5n) | BigInt(B32.indexOf(ch));
  const raw = new Uint8Array(35);
  for (let i = 34; i >= 0; i--) { raw[i] = Number(bits & 255n); bits >>= 8n; }
  return strkey(V_ACCOUNT, raw.slice(1, 33)) === addr;
}

export function feeKind(feePayer, sender, seller, known) {
  if (known.has(feePayer)) return "facilitator";
  if (feePayer === sender) return "payer_paid";
  if (feePayer === seller) return "seller_paid";
  return "other_sponsor";
}

// one row per successful Circle-USDC transfer into `seller`
export function transfersIn(network, seller, records) {
  const out = [];
  for (const op of records) {
    if (op.type !== "invoke_host_function" || !op.transaction_successful) continue;
    const tx = op.transaction || {};
    const fee = tx.fee_account || tx.source_account || "";
    (op.asset_balance_changes || []).forEach((ch, j) => {
      if (ch.type !== "transfer" || ch.asset_code !== "USDC" || ch.asset_issuer !== ISSUERS[`${network}|USDC`]
        || ch.to !== seller) return;
      out.push({ fee, sender: ch.from, units: amountUnits(ch.amount), at: op.created_at,
        key: `${op.transaction_hash}:${Number(BigInt(op.id) & 0xfffn) - 1}:${j}` });
    });
  }
  return out;
}

function unique(rows) {
  const out = new Map();
  for (const r of rows) if (!out.has(r.key)) out.set(r.key, r);
  return [...out.values()];
}

function counts(seller, r, known) {
  if (r.sender === seller) return "self";
  if (r.units < DUST_FLOOR) return "dust";
  return feeKind(r.fee, r.sender, seller, known);
}

export function settledPayers(seller, rows, known) {
  const n = new Map();
  for (const r of unique(rows)) if (SETTLED.has(counts(seller, r, known))) n.set(r.sender, (n.get(r.sender) || 0) + 1);
  return [...n.keys()].sort((a, b) => n.get(b) - n.get(a) || cmp(a, b));
}

const STEPS = 4; // links.STEPS

function ancestors(account, creators) {
  const out = [];
  for (let a = creators[account] ?? null; a !== null && out.length < STEPS; a = creators[a] ?? null) out.push(a);
  return out;
}

export function link(payer, seller, creators) {
  const cp = creators[payer] ?? null, cs = creators[seller] ?? null;
  if (cp !== null && cp === seller) return "seller_created_payer";
  if (cs !== null && cs === payer) return "payer_created_seller";
  if (cp !== null && cp === cs) return "same_creator";
  if (ancestors(payer, creators).includes(seller)) return "seller_above_payer";
  if (ancestors(seller, creators).includes(payer)) return "payer_above_seller";
  return null;
}

export function state(payer, seller, creators) {
  const kind = link(payer, seller, creators);
  if (kind) return ["linked", kind];
  if ((creators[payer] ?? null) === null || (creators[seller] ?? null) === null) return ["not_known", null];
  return ["not_linked", null];
}

export function report(seller, rows, creators, known) {
  const out = { seller, transfers_in: 0, self: 0, dust: 0, facilitator: 0, other_sponsor: 0, payer_paid: 0, seller_paid: 0,
    settled: 0, settled_usdc: 0n, first: null, last: null };
  for (const s of STATES) out[s] = { payments: 0, usdc: 0n, payers: 0 };
  out.payers = [];
  const payers = new Map();
  for (const r of unique(rows)) {
    out.transfers_in += 1;
    const kind = counts(seller, r, known);
    out[kind] += 1;
    if (!SETTLED.has(kind)) continue;
    out.settled += 1;
    out.settled_usdc += r.units;
    if (out.first === null || r.at < out.first) out.first = r.at;
    if (out.last === null || r.at > out.last) out.last = r.at;
    if (!payers.has(r.sender)) payers.set(r.sender, { payer: r.sender, payments: 0, usdc: 0n, first: r.at, last: r.at });
    const p = payers.get(r.sender);
    p.payments += 1;
    p.usdc += r.units;
    if (r.at < p.first) p.first = r.at;
    if (r.at > p.last) p.last = r.at;
  }
  for (const p of [...payers.values()].sort((a, b) => b.payments - a.payments || cmp(a.payer, b.payer))) {
    [p.state, p.link] = state(p.payer, seller, creators);
    const s = out[p.state];
    s.payments += p.payments;
    s.usdc += p.usdc;
    s.payers += 1;
    out.payers.push({ ...p, usdc: fmtAmount(p.usdc) });
  }
  for (const s of STATES) out[s].usdc = fmtAmount(out[s].usdc);
  out.settled_usdc = fmtAmount(out.settled_usdc);
  return out;
}

export async function creatorOf(network, account, getJSON) {
  if (account.startsWith("C")) return null; // a contract has no create_account; Horizon answers 400
  const recs = (await getJSON(`${HORIZON[network]}/accounts/${account}/operations?order=asc&limit=1`))._embedded.records;
  return recs.length && recs[0].type === "create_account" && recs[0].account === account ? recs[0].funder ?? null : null;
}

export async function check(network, seller, getJSON, { maxPages = 5, maxPayers = 40, onProgress = () => {} } = {}) {
  const known = FACILITATORS[network];
  const rows = [];
  let cur = "", pages = 0, complete = false;
  while (pages < maxPages && !complete) {
    onProgress(`reading operations, page ${pages + 1} of at most ${maxPages}`);
    const page = await getJSON(`${HORIZON[network]}/accounts/${seller}/operations?order=desc&limit=${PAGE}`
      + "&join=transactions" + (cur ? `&cursor=${cur}` : ""));
    const recs = page._embedded.records;
    pages += 1;
    rows.push(...transfersIn(network, seller, recs));
    if (recs.length < PAGE) complete = true;
    else cur = recs[recs.length - 1].paging_token;
  }
  const payers = settledPayers(seller, rows, known).slice(0, maxPayers);
  const creators = {};
  if (payers.length) {
    let level = [seller, ...payers];
    for (let step = 1; step <= STEPS; step++) { // the accounts, then who created them, and so on
      level = [...new Set(level)].sort(cmp);
      for (const [i, a] of level.entries()) {
        if (a in creators) continue;
        onProgress(`reading who created the accounts, step ${step} of at most ${STEPS}: ${i + 1} of ${level.length}`);
        creators[a] = await creatorOf(network, a, getJSON);
      }
      level = level.map((a) => creators[a]).filter((a) => a !== null);
    }
  }
  return { network, pages, complete, ...report(seller, rows, creators, known) };
}

// how many other listed sellers this payer pays without a link to them (`independent_by_payer` of links.py's daily JSON)
export function otherSellers(byPayer, payer, address) {
  const row = (byPayer || []).find((r) => r.payer === payer);
  return row ? row.sellers.filter((s) => s !== address).length : 0;
}
