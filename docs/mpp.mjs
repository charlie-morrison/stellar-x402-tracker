// Browser port of scval.py + mpp.py: MPP session payments (one-way payment channels) from Stellar RPC contract
// events. Held to the Python by test_parity.py. Integers that can exceed 2^53 (u64, i64, u128, i128) are BigInt.

const ALPHA = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
export const V_ACCOUNT = 6 << 3, V_CONTRACT = 2 << 3, V_POOL = 11 << 3;

export function crc16(bytes) {
  let crc = 0;
  for (const b of bytes) {
    crc ^= b << 8;
    for (let i = 0; i < 8; i++) crc = (crc & 0x8000 ? (crc << 1) ^ 0x1021 : crc << 1) & 0xffff;
  }
  return crc;
}

export function strkey(version, raw) {
  const payload = [version, ...raw];
  const c = crc16(payload);
  payload.push(c & 0xff, c >> 8);
  let bits = payload.map((b) => b.toString(2).padStart(8, "0")).join("");
  bits += "0".repeat((5 - (bits.length % 5)) % 5);
  let out = "";
  for (let i = 0; i < bits.length; i += 5) out += ALPHA[parseInt(bits.slice(i, i + 5), 2)];
  return out;
}

class Reader {
  constructor(bytes) { this.b = bytes; this.i = 0; this.v = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength); }
  take(n) {
    if (this.i + n > this.b.length) throw new Error("xdr too short");
    const out = this.b.subarray(this.i, this.i + n);
    this.i += n;
    return out;
  }
  u32() { this.take(4); return this.v.getUint32(this.i - 4); }
  i32() { this.take(4); return this.v.getInt32(this.i - 4); }
  u64() { this.take(8); return this.v.getBigUint64(this.i - 8); }
  i64() { this.take(8); return this.v.getBigInt64(this.i - 8); }
  opaque() {
    const n = this.u32();
    const out = this.take(n);
    this.take((4 - (n % 4)) % 4);
    return out;
  }
}

function address(r) {
  const t = r.u32();
  if (t === 0) {
    if (r.u32() !== 0) throw new Error("unknown public key type");
    return strkey(V_ACCOUNT, r.take(32));
  }
  if (t === 1) return strkey(V_CONTRACT, r.take(32));
  if (t === 4) return strkey(V_POOL, r.take(32));
  throw new Error(`unsupported address type ${t}`);
}

const hex = (bytes) => [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");

function scval(r) {
  const t = r.u32();
  if (t === 0) return r.u32() !== 0;
  if (t === 1) return null;
  if (t === 3) return r.u32();
  if (t === 4) return r.i32();
  if (t === 5 || t === 7 || t === 8) return r.u64();
  if (t === 6) return r.i64();
  if (t === 9) { const hi = r.u64(), lo = r.u64(); return (hi << 64n) | lo; }
  if (t === 10) { const hi = r.i64(), lo = r.u64(); return (hi << 64n) | lo; }
  if (t === 13) return hex(r.opaque());
  if (t === 14 || t === 15) return new TextDecoder("utf-8", { fatal: true }).decode(r.opaque());
  if (t === 16) {
    if (!r.u32()) return null;
    const n = r.u32();
    const out = [];
    for (let i = 0; i < n; i++) out.push(scval(r));
    return out;
  }
  if (t === 17) {
    if (!r.u32()) return null;
    const n = r.u32();
    const out = {};
    for (let i = 0; i < n; i++) {
      const k = scval(r);
      if (typeof k !== "string") throw new Error("map key is not a symbol or string");
      out[k] = scval(r);
    }
    return out;
  }
  if (t === 18) return address(r);
  throw new Error(`unsupported scval type ${t}`);
}

export function decode(b64) {
  const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  const r = new Reader(bytes);
  const v = scval(r);
  if (r.i !== bytes.length) throw new Error("trailing bytes after scval");
  return v;
}

export function symbolB64(name) {
  const raw = new TextEncoder().encode(name);
  const bytes = new Uint8Array(8 + raw.length + ((4 - (raw.length % 4)) % 4));
  const v = new DataView(bytes.buffer);
  v.setUint32(0, 15);
  v.setUint32(4, raw.length);
  bytes.set(raw, 8);
  return btoa(String.fromCharCode(...bytes));
}

export const RPC = {
  "stellar:pubnet": "https://soroban-rpc.mainnet.stellar.gateway.fm",
  "stellar:testnet": "https://soroban-testnet.stellar.org",
};
export const TOKENS = {
  "stellar:pubnet": { CCW67TSZV3SSS2HXMBQ5JFGCKJNXKZM7UQUWUZPUTHXSTZLEO7SJMI75: "USDC",
    CAS3J7GYLGXMF6TDJBBYYSE3HQ6BBSMLNUQ34T6TZMYMW2EVH34XOWMA: "XLM" },
  "stellar:testnet": { CBIELTK6YBZJU5UP2WWQEUCYKLPU6AUNZ2BQ4WWFEIE3USCIHMXQDAMA: "USDC",
    CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC: "XLM" },
};
const KNOWN = new Set(["USDC", "XLM"]);
const OPEN_KEYS = ["amount", "commitment_key", "from", "refund_waiting_period", "to", "token"];
const WITHDRAW_KEYS = ["amount", "to"];
const NETWORKS = ["stellar:pubnet", "stellar:testnet"];

const sameKeys = (o, keys) => o !== null && typeof o === "object" && !Array.isArray(o)
  && Object.keys(o).sort().join(",") === keys.join(",");
const isAddr = (v, prefixes = "GC") => typeof v === "string" && v.length === 56 && prefixes.includes(v[0]);
const isInt = (v) => typeof v === "bigint" || (typeof v === "number" && Number.isInteger(v));

export function channels(openEvents) {
  const out = {};
  let skipped = 0;
  for (const e of openEvents) {
    let v;
    try { v = decode(e.value); } catch { skipped++; continue; }
    if (!sameKeys(v, OPEN_KEYS) || !isAddr(v.from) || !isAddr(v.to) || !isAddr(v.token, "C")
        || !isInt(v.amount) || BigInt(v.amount) < 0n) { skipped++; continue; }
    out[e.contractId] = { from: v.from, to: v.to, token: v.token, deposit: BigInt(v.amount), at: e.ledgerClosedAt, tx: e.txHash };
  }
  return { chans: out, skipped };
}

export function settlements(withdrawEvents, chans) {
  const rows = [];
  const seen = new Set();
  let unmatched = 0;
  for (const e of withdrawEvents) {
    let v;
    try { v = decode(e.value); } catch { continue; }
    if (!sameKeys(v, WITHDRAW_KEYS)) continue;
    const c = chans[e.contractId];
    if (c === undefined) { unmatched++; continue; }
    if (v.to !== c.to || !isInt(v.amount) || BigInt(v.amount) <= 0n) continue;
    if (seen.has(e.id)) continue;
    seen.add(e.id);
    rows.push({ id: e.id, channel: e.contractId, token: c.token, payer: c.from, payee: v.to, amount: BigInt(v.amount),
      at: e.ledgerClosedAt, tx: e.txHash });
  }
  return { rows, unmatched };
}

function fmt(units, decimals = 7) {
  const neg = units < 0n;
  const a = neg ? -units : units;
  const d = 10n ** BigInt(decimals);
  return `${neg ? "-" : ""}${a / d}.${(a % d).toString().padStart(decimals, "0")}`;
}

export function summarize(chans, rows, network) {
  if (!NETWORKS.includes(network)) throw new Error(`unknown network ${network}`);
  const names = TOKENS[network];
  const byToken = {};
  for (const r of rows) {
    const k = names[r.token] ?? r.token;
    const t = (byToken[k] ??= { payments: 0, volume: 0n });
    t.payments += 1;
    t.volume += r.amount;
  }
  const cs = Object.values(chans);
  const out = {};
  for (const k of Object.keys(byToken).sort()) {
    const t = byToken[k];
    out[k] = KNOWN.has(k) ? { payments: t.payments, volume: fmt(t.volume) } : { payments: t.payments, volume_base_units: t.volume };
  }
  return {
    network, channels_opened: cs.length,
    funders: new Set(cs.map((c) => c.from)).size,
    recipients: new Set(cs.map((c) => c.to)).size,
    channels_settled: new Set(rows.map((r) => r.channel)).size,
    payments: rows.length,
    by_token: out,
  };
}

const START_MARGIN = 20; // the oldest ledger moves on (one every ~5 s) before the next request, or on another RPC node

// every contract event with this single symbol topic in the RPC's retention window (10,000 ledgers a request)
export async function scan(url, topic, call, onPage = () => {}) {
  const h = await call(url, "getHealth");
  const start = h.oldestLedger + START_MARGIN;
  const flt = { type: "contract", topics: [[symbolB64(topic)]] };
  let params = { startLedger: start, filters: [flt], pagination: { limit: 1000 } };
  const events = [];
  let last = start;
  for (let page = 0; page < 200; page++) {
    const r = await call(url, "getEvents", params);
    events.push(...r.events);
    const cursor = r.cursor;
    last = cursor ? Number(BigInt(cursor.split("-")[0]) >> 32n) : r.latestLedger;
    onPage(last, start, r.latestLedger);
    if (last >= r.latestLedger - 1 && r.events.length < 1000) return { events, first: start, last };
    params = { filters: [flt], pagination: { limit: 1000, cursor } };
  }
  throw new Error("too many pages");
}
