// Browser port of gate.py: would the demo wallet on testnet pay this seller? Three read-only calls to the deployed
// contracts through RPC `simulateTransaction`; nothing is signed or sent. Held to the Python by test_parity.py.
// `call(method, params)` is passed in, so the tests run it without a network.
import { V_ACCOUNT, V_CONTRACT, decode, strkey } from "./mpp.mjs";

export const REGISTRY = "CCMZAYZGO3ELI6OXAOD4ER3G6GP2UUJ4V4BGN3MBJOHLRXGJIUR6SDXI";
export const POLICY = "CC6LIQWGJB2LBRSBKDSUAA4L24FHT5RY4GY5BXZ6ZFCENZEM4GS2P6H7";
export const WALLET = "CDZPQMDJKHB6OJ7L4TGMKHJM4YKZ7UQVKVS2F2PFDBFHYJIHQHCN54M5";
const RULE = 0;
export const REASONS = { 2: "SellerNotChecked", 3: "CheckTooOld", 4: "TooFewIndependentPayers" };
const B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

const u32 = (n) => [(n >>> 24) & 255, (n >>> 16) & 255, (n >>> 8) & 255, n & 255];

// an ScAddress: G... (type 0, ed25519 key) or C... (type 1)
function addressXdr(addr) {
  if (typeof addr !== "string" || !/^[GC][A-Z2-7]{55}$/.test(addr)) throw new Error("not a G... or C... address");
  let bits = 0n;
  for (const ch of addr) bits = (bits << 5n) | BigInt(B32.indexOf(ch));
  const raw = new Array(35);
  for (let i = 34; i >= 0; i--) { raw[i] = Number(bits & 255n); bits >>= 8n; }
  const key = raw.slice(1, 33), account = addr[0] === "G";
  if (strkey(account ? V_ACCOUNT : V_CONTRACT, key) !== addr) throw new Error("bad checksum");
  return account ? [...u32(0), ...u32(0), ...key] : [...u32(1), ...key];
}

// base64 TransactionEnvelope calling `fn`; a number argument is a u32, a string an address. Same bytes as
// wallets.call_xdr: unsigned, all-zero source, for simulation only.
export function callXdr(contract, fn, args = []) {
  if (contract[0] !== "C") throw new Error("not a contract address");
  const name = [...new TextEncoder().encode(fn)];
  const bytes = [...u32(2), ...u32(0), ...new Array(32).fill(0), ...u32(100), ...u32(0), ...u32(1), ...u32(0), ...u32(0),
    ...u32(1), ...u32(0), ...u32(24), ...u32(0), ...addressXdr(contract),
    ...u32(name.length), ...name, ...new Array((4 - (name.length % 4)) % 4).fill(0),
    ...u32(args.length), ...args.flatMap((a) => (typeof a === "number" ? [...u32(3), ...u32(a)] : [...u32(18), ...addressXdr(a)])),
    ...u32(0), ...u32(0), ...u32(0)];
  return btoa(String.fromCharCode(...bytes));
}

export async function simulate(call, contract, fn, args) {
  const res = await call("simulateTransaction", { transaction: callXdr(contract, fn, args) });
  if (res.error !== undefined) throw Object.assign(new Error(res.error), { refused: true });
  return decode(res.results[0].xdr);
}

export async function ask(seller, call) {
  const policy = await simulate(call, POLICY, "get_seller_policy", [RULE, WALLET]);
  if (policy.registry !== REGISTRY) throw new Error("the policy reads another registry");
  const out = { seller, pay: true, code: null, reason: null, min_independent_payers: policy.min_independent_payers,
    max_age_secs: policy.max_age_secs, check: await simulate(call, REGISTRY, "get_check", [seller]) };
  try {
    await simulate(call, POLICY, "would_pay", [RULE, WALLET, seller]);
  } catch (e) {
    const code = e.refused && /Error\(Contract, #(\d+)\)/.exec(e.message)?.[1];
    if (!code || !(code in REASONS)) throw e;
    Object.assign(out, { pay: false, code: Number(code), reason: REASONS[code] });
  }
  return out;
}
