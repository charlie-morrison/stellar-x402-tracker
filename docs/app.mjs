// Live page: reads the facilitator's latest transactions from public Horizon in the browser, labels every
// relayed USDC transfer with tracker.mjs (the tested port of classify.py) and shows the numbers; reads MPP payment
// channels from public Stellar RPC with mpp.mjs (the tested port of mpp.py). No server, no key, no analytics.
import { summarize, paymentsFromOps, parseListed, fmtAmount, label, months } from "./tracker.mjs";
import * as mpp from "./mpp.mjs";
import * as seller from "./seller.mjs";
import * as gate from "./gate.mjs";

const NET = {
  "stellar:pubnet": {
    horizon: "https://horizon.stellar.org",
    explorer: "https://stellar.expert/explorer/public/tx/",
    signer: "GA5SXMFJTUPTZRIEKM6XZLCYOZRMUEE6KGAHL3GXDBG64DYOUIWYIF3M", // fee account of the listed sellers' payments
  },
};
const RAW = "https://raw.githubusercontent.com/charlie-morrison/stellar-x402-tracker";
// the daily Action (.github/workflows/archive.yml) keeps these on the `data` branch; main holds the 29.12 copy
const DAILY = [`${RAW}/data/history/stellar-pubnet/daily.json`, `${RAW}/main/data/stellar-pubnet/daily.json`];
const LISTED = [`${RAW}/data/listed/listed-stellar-pubnet.txt`, `${RAW}/main/listed/listed-stellar-pubnet.txt`]; // the Bazaar's sellers
const ARCHIVE = { "stellar:pubnet": `${RAW}/data/mpp/stellar-pubnet/summary.json`,
  "stellar:testnet": `${RAW}/data/mpp/stellar-testnet/summary.json` };
const CHECKS = { wallets: `${RAW}/data/checks/stellar-pubnet-wallets.json`, links: `${RAW}/data/checks/stellar-pubnet-links.json`, fees: `${RAW}/data/checks/stellar-pubnet-feepayers.json`,
  operators: `${RAW}/data/checks/stellar-pubnet-mpp-operators.json` };
const TIMEOUT_MS = 20000;
const $ = (id) => document.getElementById(id);

async function getJSON(url, ms = TIMEOUT_MS) {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), ms);
  try {
    const r = await fetch(url, { signal: ctl.signal, headers: { Accept: "application/json" } });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return await r.json();
  } finally {
    clearTimeout(t);
  }
}

async function getText(url) {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), TIMEOUT_MS);
  try {
    const r = await fetch(url, { signal: ctl.signal });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return await r.text();
  } finally {
    clearTimeout(t);
  }
}

// a few requests at a time: public Horizon rate-limits bursts
async function pool(items, n, fn) {
  const out = new Array(items.length);
  let next = 0;
  async function worker() {
    while (next < items.length) {
      const i = next++;
      out[i] = await fn(items[i], i);
    }
  }
  await Promise.all(Array.from({ length: Math.min(n, items.length) }, worker));
  return out;
}

const short = (a) => (a.length > 12 ? `${a.slice(0, 5)}…${a.slice(-4)}` : a);

const listedSellers = async () => parseListed(await getText(LISTED[0]).catch(() => getText(LISTED[1])));

export async function run(network = "stellar:pubnet", limit = 30, onProgress = () => {}) {
  const net = NET[network];
  const listed = await listedSellers();
  const page = await getJSON(`${net.horizon}/accounts/${net.signer}/transactions?order=desc&limit=${limit}`);
  const recs = page._embedded.records;
  let done = 0;
  const perTx = await pool(recs, 4, async (t) => {
    if (!t.successful) return { failed: true, rows: [] };
    const ops = await getJSON(`${net.horizon}/transactions/${t.hash}/operations?limit=200`);
    onProgress(++done, recs.length);
    return { failed: false, rows: paymentsFromOps(network, t.hash, ops._embedded.records).map((r) => ({ ...r, at: t.created_at })) };
  });
  const rows = perTx.flatMap((x) => x.rows);
  const s = summarize(rows, listed, network);
  s.window = recs.length ? [recs[recs.length - 1].created_at, recs[0].created_at] : [];
  s.txs_read = recs.length;
  s.txs_failed = perTx.filter((x) => x.failed).length;
  s.listed = listed.size;
  return { s, rows: rows.map((r) => ({ ...r, kind: label(r, listed) })), net };
}

function render({ s, rows, net }) {
  const usd = (v) => `${fmtAmount(v)} USDC`;
  $("window").textContent = s.window.length ? `${s.window[0]} → ${s.window[1]} (UTC)` : "no transactions";
  const cells = [
    ["Transactions read", s.txs_read], ["Failed (skipped)", s.txs_failed], ["USDC transfers", s.raw],
    ["Self-transfers (excluded)", s.self], ["Dust < 0.001 (excluded)", s.dust], ["Clean transfers", s.clean],
    ["Confirmed x402", `${s.x402} · ${usd(s.x402_volume)}`], ["Relay, payee not listed", `${s.relay} · ${usd(s.relay_volume)}`],
    ["Clean volume", usd(s.clean_volume)], ["Payers / payees", `${s.payers} / ${s.payees}`],
    ["Contract (smart-account) payers", s.contract_payers], ["Listed x402 payees", s.listed],
  ];
  $("numbers").replaceChildren(...cells.map(([k, v]) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `<th></th><td></td>`;
    tr.children[0].textContent = k;
    tr.children[1].textContent = String(v);
    return tr;
  }));
  $("rows").replaceChildren(...rows.map((r) => {
    const tr = document.createElement("tr");
    tr.className = r.kind;
    const hash = r.tx.split(":")[0];
    tr.innerHTML = `<td></td><td></td><td></td><td></td><td class="num"></td><td><a target="_blank" rel="noopener"></a></td>`;
    tr.children[0].textContent = r.at.replace("T", " ").replace("Z", "");
    tr.children[1].textContent = r.kind;
    tr.children[2].textContent = short(r.payer);
    tr.children[2].title = r.payer;
    tr.children[3].textContent = short(r.payee);
    tr.children[3].title = r.payee;
    tr.children[4].textContent = fmtAmount(r.amount);
    const a = tr.children[5].firstChild;
    a.href = net.explorer + hash;
    a.textContent = short(hash);
    return tr;
  }));
}

// the committed history (history.py's last run), not live: fetched separately so the live part never waits on it
async function history() {
  try {
    let daily, from = "data branch";
    try {
      daily = await getJSON(DAILY[0]);
    } catch {
      daily = await getJSON(DAILY[1]);
      from = "main, 29.12 copy";
    }
    const days = Object.keys(daily).filter((d) => daily[d].x402).sort();
    const ms = months(daily);
    const total = ms.reduce((a, [, c]) => a + c, 0);
    const vol = ms.reduce((a, [, , v]) => a + v, 0n);
    $("hist-sum").textContent = `${total} x402 payments, ${fmtAmount(vol)} USDC, on ${days.length} days from ${days[0]} `
      + `to ${days[days.length - 1]} (the last day in the data; read from the ${from}).`;
    $("hist").replaceChildren(...ms.map(([m, c, v]) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `<td></td><td class="num"></td><td class="num"></td>`;
      tr.children[0].textContent = m;
      tr.children[1].textContent = String(c);
      tr.children[2].textContent = fmtAmount(v);
      return tr;
    }));
  } catch (e) {
    $("hist-sum").textContent = `Could not load the history file (${e.name === "AbortError" ? "timed out" : e.message}).`;
  }
}

async function rpcCall(url, method, params) {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), TIMEOUT_MS);
  try {
    const body = { jsonrpc: "2.0", id: 1, method, ...(params ? { params } : {}) };
    const r = await fetch(url, { method: "POST", signal: ctl.signal, headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body) });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const d = await r.json();
    if (d.error) throw new Error(`RPC ${d.error.message || d.error.code}`);
    return d.result;
  } finally {
    clearTimeout(t);
  }
}

// MPP sessions: payment channels opened and settled in the RPC's 7-day window, mainnet and testnet side by side
async function mppNet(network) {
  const cell = (k) => $(`mpp-${network === "stellar:pubnet" ? "main" : "test"}-${k}`);
  try {
    const url = mpp.RPC[network];
    const progress = (topic) => (last, first, latest) => {
      cell("status").textContent = `reading ${topic} events: ${Math.min(100, Math.round(((last - first) / Math.max(1, latest - first)) * 100))}%`;
    };
    const opens = await mpp.scan(url, "open", rpcCall, progress("open"));
    const withdraws = await mpp.scan(url, "withdraw", rpcCall, progress("withdraw"));
    const { chans } = mpp.channels(opens.events);
    const { rows, unmatched } = mpp.settlements(withdraws.events, chans);
    const s = mpp.summarize(chans, rows, network);
    const entries = Object.entries(s.by_token);
    const known = entries.filter(([, v]) => v.volume !== undefined), other = entries.filter(([, v]) => v.volume === undefined);
    const tokens = [...known, ...other].map(([k, v]) => (v.volume !== undefined
      ? `${v.payments} in ${k} (${v.volume})` : `${v.payments} in ${short(k)} (${v.volume_base_units} base units)`));
    cell("channels").textContent = String(s.channels_opened);
    cell("people").textContent = `${s.funders} / ${s.recipients}`;
    cell("settled").textContent = String(s.channels_settled);
    cell("payments").textContent = String(s.payments);
    cell("tokens").textContent = tokens.length ? tokens.join("\n") : "–";
    cell("status").textContent = `ledgers ${opens.first}–${opens.last}` + (unmatched ? `, ${unmatched} payouts of older channels not counted` : "");
  } catch (e) {
    cell("status").textContent = `could not read the RPC (${e.name === "AbortError" ? "timed out" : e.message})`;
    cell("status").className = "error";
  }
}

// MPP events kept by the daily Action past the RPC's 7 days: totals over everything kept so far
async function archive() {
  const part = async (network, name) => {
    try {
      const s = await getJSON(ARCHIVE[network]);
      const r = s.ledgers_scanned, gaps = s.gaps ? `, ${s.gaps} gap(s) never scanned` : ", no gaps";
      return `${name}: ${s.channels_opened} channels, ${s.payments} payments, ledgers ${r[0][0]}–${r[r.length - 1][1]}${gaps}`
        + ` (updated ${s.updated})`;
    } catch (e) {
      return `${name}: could not load (${e.name === "AbortError" ? "timed out" : e.message})`;
    }
  };
  const [m, t] = await Promise.all([part("stellar:pubnet", "mainnet"), part("stellar:testnet", "testnet")]);
  $("mpp-archive").textContent = `${m}. ${t}.`;
  try { // mpp_operators.py: payer addresses joined only when one account created the other
    const o = await getJSON(CHECKS.operators), one = o.operators === 1;
    $("mpp-operators").textContent = `On mainnet, ${o.payers} addresses opened these ${o.channels} channels, but they trace back to `
      + `${o.operators} operator${one ? "" : "s"}${o.operators > 1 ? `: ${o.by_operator.map((b) => b.channels).join(" + ")} channels` : ""}. `
      + `${o.own_recipient} of the channels pay an account that the same operator created. Last one opened ${o.last_open}.`;
  } catch (e) {
    $("mpp-operators").textContent = `Operators behind the mainnet channels: could not load (${e.name === "AbortError" ? "timed out" : e.message}).`;
  }
}

// links.py's daily JSON in one sentence; `not_known` and `by_known_facilitator` are absent from files written before 29.12.2026
export function linkText(l) {
  const top = (l.independent_by_payer || []).slice(0, 3).reduce((x, w) => x + w.payments, 0);
  const linked = Object.values(l.linked).reduce((x, y) => x + y, 0);
  return `Of ${l.x402} x402 payments in the history`
    + (l.by_known_facilitator === undefined ? "" : ` (${l.by_known_facilitator} through the facilitator below, `
      + `${l.x402 - l.by_known_facilitator} through other relays)`)
    + `, ${l.independent} (${l.independent_units} USDC) come from ${plural(l.independent_payers, "independent payer")}`
    + (l.independent_payers > 3 && top ? `, and the three busiest of them made ${top}` : "")
    + `; ${linked} (${l.linked_units} USDC) come from payers linked to their seller by account creation`
    + (l.not_known ? `; for ${plural(l.not_known, "payment")} (${l.not_known_units} USDC) Horizon does not show who created `
      + "one of the two sides, so we claim nothing" : "");
}

// links.py and feepayers.py output from the daily Action: shown as written, nothing is added to the x402 numbers
async function checks() {
  const why = (e) => (e.name === "AbortError" ? "timed out" : e.message);
  let a, b;
  try {
    a = linkText(await getJSON(CHECKS.links));
  } catch (e) {
    a = `Linked payers: could not load (${why(e)})`;
  }
  try {
    const f = await getJSON(CHECKS.fees);
    const t = f.totals || {};
    b = `USDC transfers into the listed sellers by who paid the fee: known facilitator ${t.facilitator || 0}, `
      + `other relays ${t.other_sponsor || 0} (both count as x402), the payer ${t.payer_paid || 0}, `
      + `the seller ${t.seller_paid || 0} (not counted)`
      + (f.complete ? "" : " (crawl incomplete)");
  } catch (e) {
    b = `Fee payers: could not load (${why(e)})`;
  }
  $("checks").textContent = `${a}. ${b}.`;
}

const LEDGER_S = 5; // a mainnet ledger closes about every 5 s (7 days = 120,960 ledgers)
const USDC_CONTRACT = "CCW67TSZV3SSS2HXMBQ5JFGCKJNXKZM7UQUWUZPUTHXSTZLEO7SJMI75";
const plural = (n, word) => `${n} ${word}${+n === 1 ? "" : "s"}`;
// « (5.0000000 USDC per about 7 days on CDFSY…GDDD)»: only rules for calls to USDC, the token of the others is unknown
export function limitText(limits = []) {
  const usdc = limits.filter((l) => l.covers[0] === "CallContract" && l.covers[1] === USDC_CONTRACT);
  if (!usdc.length) return "";
  return ` (${usdc.slice(0, 3).map((l) => `${fmtAmount(BigInt(l.units))} USDC per about ${plural(+((l.period_ledgers * LEDGER_S) / 86400).toFixed(1), "day")} on `
    + short(l.address)).join("; ")}${usdc.length > 3 ? "; …" : ""})`;
}

async function wallets() {
  try {
    const w = await getJSON(CHECKS.wallets);
    const u = w.payments_by_rule_used;
    let t = `x402 payments from contract wallets: ${w.payments}, from ${plural(w.contract_payers, "wallet")}. Signed under a rule with `
      + `a spending limit: ${u.spending_limit}; with a list of allowed recipients: ${u.recipients}; without any policy: ${u.no_policy}.`;
    const r = w.recent;
    if (r) {
      const unread = r.by_status.not_readable;
      t += ` Across Stellar mainnet, ${r.accounts} smart accounts added a signing rule in the 7 days before the last daily run. `
        + `${r.limit_on_some_rule} of them ${r.limit_on_some_rule === 1 ? "has" : "have"} a spending limit on any rule${limitText(r.limits)}, and ${r.accounts - r.policy_on_some_rule - unread} have no policy at all`
        + (unread ? ` (${unread} could not be read).` : ".");
    }
    $("wallets").textContent = t;
  } catch (e) {
    $("wallets").textContent = `Could not load (${e.name === "AbortError" ? "timed out" : e.message}).`;
  }
}

const LINK_TEXT = { seller_created_payer: "no: the seller created this account",
  payer_created_seller: "no: this account created the seller", same_creator: "no: one account created both",
  seller_above_payer: "no: the seller created it via others", payer_above_seller: "no: it created the seller via others" };
const STATE_TEXT = { not_linked: "no link found", not_known: "not known: no creation record" };

// the seller check in words; every number comes from seller.report
export function sellerText(r) {
  const n = (c, one, many = `${one}s`) => `${c} ${c === 1 ? one : many}`;
  const span = r.complete ? "Read back to the account's first operation" : `Read the latest ${n(r.pages, "page")} of operations only`;
  let t = r.settled
    ? `${n(r.settled, "payment")} submitted by a third account (${r.facilitator} by the known facilitator), ${r.settled_usdc} USDC, ${r.first.slice(0, 10)} to ${r.last.slice(0, 10)}, `
      + `from ${n(r.payers.length, "payer")}. ${r.linked.payments} (${r.linked.usdc} USDC) came from payers linked to the seller, `
      + `${r.not_linked.payments} (${r.not_linked.usdc} USDC) from ${n(r.not_linked.payers, "payer")} with no link found`
      + (r.not_known.payments ? `, ${r.not_known.payments} from ${n(r.not_known.payers, "payer")} that could not be checked: public Horizon has no creation record of one side (a contract, or an account older than its history, which starts in November 2025)` : "") + "."
    : "No payment submitted by a third account, so none that looks like x402.";
  const apart = [[r.self, "from the seller to itself"],
    [r.dust, "under 0.001 USDC"], [r.payer_paid + r.seller_paid, "sent as an ordinary transaction by the payer or the seller"]]
    .filter(([c]) => c).map(([c, what]) => `${c} ${what}`);
  if (apart.length) t += ` Other USDC transfers in, not counted: ${apart.join("; ")}.`;
  return `${t} ${span}.`;
}

const day = (secs) => new Date(Number(secs) * 1000).toISOString().slice(0, 10);
const GATE_WHY = { 2: () => "the registry has no check of this seller (it covers the sellers listed in the Bazaar)",
  3: (g) => `the registry's last check, ${day(g.check.checked_at)}, is too old`,
  4: (g) => `the registry's check of ${day(g.check.checked_at)} counts ${g.check.independent_payers} independent payer${g.check.independent_payers === 1 ? "" : "s"}` };

// the seller policy's own answer in words; every number comes from the contracts
export function gateText(g) {
  const rule = `The wallet asks for at least ${g.min_independent_payers} independent payers and a check no older than `
    + `${+(Number(g.max_age_secs) / 86400).toFixed(1)} days.`;
  return (g.pay ? `Our demo wallet on testnet would pay this seller: the registry's check of ${day(g.check.checked_at)} counts `
    + `${g.check.independent_payers} independent payers. ` : `Our demo wallet on testnet would refuse to pay this seller: ${GATE_WHY[g.code](g)}. `) + rule;
}

async function showGate(address) {
  const p = $("check-gate");
  p.className = "";
  p.textContent = "Asking the policy contract on testnet whether our demo wallet would pay this seller…";
  try {
    const g = await gate.ask(address, (method, params) => rpcCall(mpp.RPC["stellar:testnet"], method, params));
    if ($("check-address").value.trim() !== address) return; // another seller was asked for meanwhile
    p.className = g.pay ? "pay" : "refuse";
    p.textContent = gateText(g);
  } catch (e) {
    p.textContent = `The policy contract on testnet did not answer (${e.name === "AbortError" ? "timed out" : e.message.split("\n")[0].slice(0, 120)}).`;
  }
}

// links.py's daily JSON, asked for once; without it the table just leaves the note out
let linksJson;
const dailyLinks = () => (linksJson ??= getJSON(CHECKS.links).catch(() => { linksJson = undefined; return {}; }));

async function noteOtherSellers(address, payers) {
  const { independent_by_payer: by } = await dailyLinks();
  if ($("check-address").value.trim() !== address) return; // another seller was asked for meanwhile
  payers.forEach((p, i) => {
    const n = seller.otherSellers(by, p.payer, address);
    if (n) $("check-payers").children[i].lastChild.textContent += `; also pays ${n} other listed seller${n === 1 ? "" : "s"}`;
  });
}

async function checkSeller(address) {
  const status = (text, bad = false) => { $("check-status").textContent = text; $("check-status").className = bad ? "error" : ""; };
  $("check-result").hidden = true;
  if (!seller.validAccount(address)) {
    status(address.startsWith("C") ? "This is a contract address. Horizon keeps no payment history for contracts, so only G… accounts can be checked."
      : "Not a Stellar account address: it starts with G, has 56 characters and a valid checksum.", true);
    return;
  }
  $("check-button").disabled = true;
  try {
    const r = await seller.check("stellar:pubnet", address, (u) => getJSON(u, 45000), { onProgress: (t) => status(`Working: ${t}…`) });
    $("check-summary").textContent = sellerText(r);
    $("check-table").hidden = !r.payers.length;
    $("check-payers").replaceChildren(...r.payers.map((p) => {
      const tr = document.createElement("tr");
      tr.className = p.state;
      tr.innerHTML = `<td><a target="_blank" rel="noopener"></a></td><td class="num"></td><td class="num"></td><td></td><td></td><td></td>`;
      const a = tr.children[0].firstChild;
      a.href = `https://stellar.expert/explorer/public/${p.payer.startsWith("C") ? "contract" : "account"}/${p.payer}`;
      a.textContent = short(p.payer);
      a.title = p.payer;
      [p.payments, p.usdc, p.first.slice(0, 10), p.last.slice(0, 10), p.link ? LINK_TEXT[p.link] : STATE_TEXT[p.state]]
        .forEach((v, i) => (tr.children[i + 1].textContent = String(v)));
      return tr;
    }));
    $("check-result").hidden = false;
    showGate(address);
    noteOtherSellers(address, r.payers);
    status(`Done: ${short(address)}, read live just now.`);
    window.history.replaceState(null, "", `?seller=${address}`);
  } catch (e) {
    status(e.message === "HTTP 404" ? "No such account on Stellar mainnet."
      : `Could not read Horizon (${e.name === "AbortError" ? "timed out" : e.message}). Try again in a minute.`, true);
  } finally {
    $("check-button").disabled = false;
  }
}

async function sellerForm() {
  $("check-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    checkSeller($("check-address").value.trim());
  });
  const asked = new URLSearchParams(location.search).get("seller");
  if (asked) {
    $("check-address").value = asked;
    checkSeller(asked.trim());
  }
  try {
    const listed = await listedSellers();
    $("check-listed").replaceChildren(...[...listed].map((a) => Object.assign(document.createElement("option"), { value: a })));
  } catch { /* the list only fills the suggestions; the live part below reports the same failure */ }
}

export async function main() {
  sellerForm();
  history();
  checks();
  wallets();
  archive();
  mppNet("stellar:pubnet");
  mppNet("stellar:testnet");
  const limit = Math.min(Math.max(parseInt(new URLSearchParams(location.search).get("limit") || "30", 10) || 30, 1), 100);
  $("status").textContent = `Reading the latest ${limit} transactions from Horizon…`;
  try {
    const res = await run("stellar:pubnet", limit, (d, n) => ($("status").textContent = `Reading operations ${d}/${n}…`));
    render(res);
    $("status").textContent = `Done: ${res.s.txs_read} transactions, ${res.s.raw} USDC transfers. Read live just now.`;
  } catch (e) {
    $("status").textContent = `Could not read Horizon (${e.name === "AbortError" ? "timed out" : e.message}). Reload to try again.`;
    $("status").className = "error";
  }
}
