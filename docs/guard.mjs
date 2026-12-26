// A payment guard for x402 clients: before an agent signs, ask who already pays this Stellar seller, and refuse when
// too few of the payers are independent of it. One line with the official client (@x402/core 2.x):
//
//   client.onBeforePaymentCreation(sellerGuard({ minIndependentPayers: 2 }));
//
// It first asks the seller registry (a contract on testnet holding daily checks of the listed mainnet sellers, one
// read-only call). A seller the registry does not know, or knows only from an old check, is checked live on Horizon,
// the same way as the form on the page (`registry: false` always does that, so nobody has to trust our registry).
// No answer means no payment. It holds no key, signs nothing, and has no dependencies.
import { REGISTRY, simulate } from "./gate.mjs";
import { RPC } from "./mpp.mjs";
import * as seller from "./seller.mjs";

const MAINNET = "stellar:pubnet";

// Why not to pay, or null. Same three rules in the same order as `judge` in contracts/seller-policy. The comparisons
// are written so that a missing or unreadable number refuses.
export function judge(check, minIndependentPayers, maxAgeSecs, nowSecs) {
  if (!check) return "SellerNotChecked";
  if (!(nowSecs - Number(check.checked_at) <= maxAgeSecs)) return "CheckTooOld";
  if (!(Number(check.independent_payers) >= minIndependentPayers)) return "TooFewIndependentPayers";
  return null;
}

async function fetchJSON(url, init) {
  const res = await fetch(url, { ...init, signal: AbortSignal.timeout(20000) });
  if (!res.ok) throw new Error(`HTTP ${res.status} from ${new URL(url).host}`);
  return res.json();
}

async function rpcCall(method, params) {
  const out = await fetchJSON(RPC["stellar:testnet"], { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }) });
  if (out.error) throw new Error(out.error.message);
  return out.result;
}

// seller.mjs's report in the shape the registry stores
async function liveCheck(address, getJSON, nowSecs) {
  if (!seller.validAccount(address)) return null; // a contract payee: Horizon cannot say who created it
  const r = await seller.check(MAINNET, address, getJSON);
  return { seller: address, settled: r.settled, independent: r.not_linked.payments, linked: r.linked.payments,
    not_known: r.not_known.payments, independent_payers: r.not_linked.payers, checked_at: nowSecs };
}

function valid({ minIndependentPayers = 2, maxAgeSecs = 7 * 86400, registry = true, live = true }) {
  for (const n of [minIndependentPayers, maxAgeSecs]) {
    if (!Number.isInteger(n) || n < 1) throw new Error("minIndependentPayers and maxAgeSecs must be whole numbers above 0");
  }
  if (!registry && !live) throw new Error("registry and live are both off: nothing is left to ask");
  return { minIndependentPayers, maxAgeSecs, registry, live };
}

// {seller, pay, reason, source: "registry" | "live" | null, check}; `reason` is null when nothing speaks against paying
export async function checkSeller(address, { call = rpcCall, getJSON = fetchJSON,
  now = () => Math.floor(Date.now() / 1000), ...opts } = {}) {
  const { minIndependentPayers, maxAgeSecs, registry, live } = valid(opts);
  const out = (source, check, reason) => ({ seller: address, pay: reason === null, reason, source, check });
  let last = null;
  for (const [source, on, read] of [
    ["registry", registry, () => simulate(call, REGISTRY, "get_check", [address])],
    ["live", live, () => liveCheck(address, getJSON, now())],
  ]) {
    if (!on) continue;
    try {
      const check = await read();
      last = out(source, check, judge(check, minIndependentPayers, maxAgeSecs, now()));
    } catch (e) {
      // keep an earlier answer ("too old") over a later failure to improve on it
      last ??= out(source, null, `NoAnswer: ${String(e?.message ?? e).slice(0, 200)}`);
      continue;
    }
    if (last.pay || last.reason === "TooFewIndependentPayers") return last;
  }
  return last;
}

export function explain(d) {
  const c = d.check;
  return `seller ${d.seller} refused: ${d.reason}` + (c ? ` (${c.settled} settled payments, ${c.linked} from payers linked to `
    + `the seller, ${c.independent_payers} independent payers; ${d.source} check of ${new Date(Number(c.checked_at) * 1000).toISOString().slice(0, 10)})` : "");
}

// The hook. `networks`: whose payments are judged; the evidence is always the seller address's record on mainnet.
// Payments on any other network are refused too, unless `otherNetworks: "allow"`: this check knows nothing about them.
// A decision is kept for `cacheSecs`, a missing answer is not. `onDecision` sees every decision, for logs.
export function sellerGuard({ networks = [MAINNET], otherNetworks = "refuse", cacheSecs = 3600, onDecision = () => {}, ...opts } = {}) {
  if (!["refuse", "allow"].includes(otherNetworks)) throw new Error('otherNetworks must be "refuse" or "allow"');
  valid(opts); // a bad number should fail here, not at the first payment
  const now = opts.now ?? (() => Math.floor(Date.now() / 1000));
  const kept = new Map();
  return async ({ selectedRequirements: { network, payTo } }) => {
    if (!networks.includes(network)) {
      return otherNetworks === "allow" ? undefined
        : { abort: true, reason: `seller ${payTo} refused: this check does not cover payments on ${network}` };
    }
    let d = kept.get(payTo);
    if (!d || now() - d.at >= cacheSecs) {
      d = { ...await checkSeller(payTo, opts), at: now() };
      if (d.check) kept.set(payTo, d);
    }
    onDecision(d);
    return d.pay ? undefined : { abort: true, reason: explain(d) };
  };
}
