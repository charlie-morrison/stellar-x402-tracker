// Used by test_parity.py: read one JSON job on stdin, answer with the browser module's result on stdout.
// {"op":"summarize","rows":[...],"listed":[...],"network":"...","dust":"10000"} -> summary (BigInts as strings;
//                                                     no "dust" = the module default)
// {"op":"amounts","texts":[...]}                                              -> units as strings, or "ERR"
// {"op":"ops","network":"...","tx":"...","ops":[...]}                         -> rows (amount as string)
// {"op":"fmt","units":[...]} -> fmtAmount strings · {"op":"listed","text":"..."} -> sorted payees
// {"op":"months","daily":{...}} -> [[month, count, volume]] · {"op":"linktext","files":[links.py JSON, ...]} -> sentences
// {"op":"batch","jobs":[...]}                                                -> one answer per job, in order
// MPP (docs/mpp.mjs), every integer answered as a string:
// {"op":"mppdecode","values":[b64...]} -> decoded values, or "ERR" · {"op":"mppsymbol","names":[...]} -> base64
// {"op":"mpp","opens":[...],"withdraws":[...],"network":"..."} -> {chans, skipped, rows, unmatched, summary|"ERR"}
// {"op":"mppscan","pages":[[events, endLedger], ...],"oldest":N,"latest":N} -> {events, first, last, calls}
// seller check (docs/seller.mjs):
// policy answer (docs/gate.mjs):
// {"op":"callxdr","calls":[[contract, fn, [args]], ...]} -> [base64 | "ERR", ...]
// {"op":"gate","sellers":[...],"answers":{transaction: RPC result}} -> [answer | "ERR", ...], integers as strings
// {"op":"accounts","texts":[...]} -> [true|false, ...] (validAccount)
// {"op":"seller","network":"...","address":"...","answers":{url: json},"maxPages":N,"maxPayers":N} -> {report, calls}
import { summarize, amountUnits, paymentsFromOps, fmtAmount, parseListed, months } from "./docs/tracker.mjs";
import * as mpp from "./docs/mpp.mjs";
import { linkText } from "./docs/app.mjs"; // imports only the modules here; the page itself starts in main()
import * as seller from "./docs/seller.mjs";
import * as gate from "./docs/gate.mjs";

const job = JSON.parse(await new Promise((res) => {
  let buf = "";
  process.stdin.on("data", (c) => (buf += c));
  process.stdin.on("end", () => res(buf));
}));
const big = (o) => JSON.stringify(o, (k, v) => (typeof v === "bigint" ? v.toString() : v));

const norm = (v) => (typeof v === "bigint" || typeof v === "number" ? String(v)
  : Array.isArray(v) ? v.map(norm)
  : v !== null && typeof v === "object" ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, norm(x)])) : v);

async function answer(job) {
  if (job.op === "batch") {
    const out = [];
    for (const j of job.jobs) out.push(await answer(j));
    return out;
  }
  if (job.op === "mppdecode") return job.values.map((b) => { try { return norm(mpp.decode(b)); } catch { return "ERR"; } });
  if (job.op === "mppsymbol") return job.names.map(mpp.symbolB64);
  if (job.op === "mpp") {
    const { chans, skipped } = mpp.channels(job.opens);
    const { rows, unmatched } = mpp.settlements(job.withdraws, chans);
    let summary;
    try { summary = mpp.summarize(chans, rows, job.network); } catch { summary = "ERR"; }
    return norm({ chans, skipped, rows, unmatched, summary });
  }
  if (job.op === "mppscan") {
    const calls = [];
    let n = 0;
    const call = async (url, method, params) => {
      calls.push([method, params]);
      if (method === "getHealth") return { oldestLedger: job.oldest, latestLedger: job.latest };
      const [events, end] = job.pages[n++];
      return { events, cursor: `${BigInt(end) << 32n}-4294967295`, latestLedger: job.latest };
    };
    try {
      const r = await mpp.scan("x", "open", call);
      return norm({ events: r.events, first: r.first, last: r.last, calls });
    } catch {
      return "ERR";
    }
  }
  if (job.op === "accounts") return job.texts.map(seller.validAccount);
  if (job.op === "callxdr") return job.calls.map(([c, fn, args]) => { try { return gate.callXdr(c, fn, args); } catch { return "ERR"; } });
  if (job.op === "gate") {
    const call = async (method, params) => {
      if (method !== "simulateTransaction" || !(params.transaction in job.answers)) throw new Error("unexpected request");
      return job.answers[params.transaction];
    };
    const out = [];
    for (const s of job.sellers) { try { out.push(norm(await gate.ask(s, call))); } catch { out.push("ERR"); } }
    return out;
  }
  if (job.op === "seller") {
    const calls = [];
    const getJSON = async (url) => {
      calls.push(url);
      if (!(url in job.answers)) throw new Error(`unexpected request ${url}`);
      return job.answers[url];
    };
    const report = await seller.check(job.network, job.address, getJSON, { maxPages: job.maxPages, maxPayers: job.maxPayers });
    return { report, calls };
  }
  if (job.op === "linktext") return job.files.map((l) => linkText(l));
  if (job.op === "others") return job.asks.map(([p, s]) => seller.otherSellers(job.byPayer, p, s));
  if (job.op === "summarize") {
    const rows = job.rows.map((r) => ({ ...r, amount: BigInt(r.amount) }));
    try {
      return job.dust === undefined ? summarize(rows, new Set(job.listed), job.network)
        : summarize(rows, new Set(job.listed), job.network, BigInt(job.dust));
    } catch (e) {
      return { error: "ERR" };
    }
  }
  if (job.op === "amounts") return job.texts.map((t) => { try { return amountUnits(t); } catch { return "ERR"; } });
  if (job.op === "ops") return paymentsFromOps(job.network, job.tx, job.ops);
  if (job.op === "fmt") return job.units.map((u) => fmtAmount(BigInt(u)));
  if (job.op === "listed") return [...parseListed(job.text)].sort();
  if (job.op === "months") return months(job.daily);
  throw new Error(`unknown op ${job.op}`);
}

console.log(big(await answer(job)));
