// Used by test_parity.py: read one JSON job on stdin, answer with the browser module's result on stdout.
// {"op":"summarize","rows":[...],"listed":[...],"network":"...","dust":"10000"} -> summary (BigInts as strings;
//                                                     no "dust" = the module default)
// {"op":"amounts","texts":[...]}                                              -> units as strings, or "ERR"
// {"op":"ops","network":"...","tx":"...","ops":[...]}                         -> rows (amount as string)
// {"op":"fmt","units":[...]} -> fmtAmount strings · {"op":"listed","text":"..."} -> sorted payees
// {"op":"months","daily":{...}} -> [[month, count, volume]]
// {"op":"batch","jobs":[...]}                                                -> one answer per job, in order
import { summarize, amountUnits, paymentsFromOps, fmtAmount, parseListed, months } from "./docs/tracker.mjs";

const job = JSON.parse(await new Promise((res) => {
  let buf = "";
  process.stdin.on("data", (c) => (buf += c));
  process.stdin.on("end", () => res(buf));
}));
const big = (o) => JSON.stringify(o, (k, v) => (typeof v === "bigint" ? v.toString() : v));

function answer(job) {
  if (job.op === "batch") return job.jobs.map(answer);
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

console.log(big(answer(job)));
