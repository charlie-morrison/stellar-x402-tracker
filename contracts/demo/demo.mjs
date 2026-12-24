#!/usr/bin/env node
// Testnet demo of the seller policy, end to end: an agent key, a smart account it may spend from, real refusals.
//
//   node demo.mjs deploy --policy C… --registry C… --wasm-hash <demo-wallet> [--min-payers 2] [--max-age-days 7]
//   node demo.mjs pay    --wallet C… --to G… [--amount 0.008]
//
// The agent's secret key comes from the environment (AGENT_SECRET, a testnet key). Testnet XLM stands in for USDC.
// `pay` sends a transfer FROM THE SMART ACCOUNT, authorized by the agent key alone. The wallet's one rule covers calls
// to that token and carries the seller policy, so the registry's record of the payee decides. A refused payment never
// reaches the ledger: the network refuses it in simulation, and the script prints the policy's reason.
// Exit 0 paid / deployed · 2 usage · 4 refused by the policy · 1 anything else.
import { parseArgs } from "node:util";
import {
  Address, Asset, BASE_FEE, Contract, Keypair, Networks, Operation, TransactionBuilder, authorizeEntry, nativeToScVal,
  rpc, xdr,
} from "@stellar/stellar-sdk";

const PASSPHRASE = Networks.TESTNET;
const TOKEN = Asset.native().contractId(PASSPHRASE);
const RULE = 0; // the only rule the demo wallet has
// SellerPolicyError in contracts/seller-policy/src/lib.rs
const REASONS = {
  1: "NotAllowed", 2: "SellerNotChecked", 3: "CheckTooOld", 4: "TooFewIndependentPayers", 5: "NotInstalled",
};

const server = new rpc.Server(process.env.STELLAR_RPC ?? "https://soroban-testnet.stellar.org");
const sym = (s) => nativeToScVal(s, { type: "symbol" });
const addr = (a) => new Address(a).toScVal();
const vec = (...items) => xdr.ScVal.scvVec(items);
// A Soroban struct or map: entries sorted by key. Every map here has symbol keys, or one entry.
const map = (...pairs) => xdr.ScVal.scvMap(pairs.map(([key, val]) => new xdr.ScMapEntry({ key, val })));
const struct = (fields) => map(...Object.keys(fields).sort().map((k) => [sym(k), fields[k]]));

/** The network's own error only says that authorization failed. The contract that refused, and its code, are in the
 * diagnostic events: the first error event is the one raised, the rest repeat it on the way up. */
class Refused extends Error {
  constructor(sim) {
    super(sim.error);
    for (const { event } of JSON.parse(JSON.stringify(sim.events ?? []))) {
      const [topic, value] = event.body.v0.topics;
      if (topic?.symbol !== "error" || value?.error?.contract === undefined) continue;
      Object.assign(this, { by: event.contract_id, code: value.error.contract });
      return;
    }
  }
}

async function build(source, operation) {
  const account = await server.getAccount(source.publicKey());
  return new TransactionBuilder(account, { fee: BASE_FEE, networkPassphrase: PASSPHRASE })
    .addOperation(operation).setTimeout(60).build();
}

async function simulate(tx) {
  const sim = await server.simulateTransaction(tx);
  if (rpc.Api.isSimulationError(sim)) throw new Refused(sim);
  return sim;
}

async function send(tx, sim, source) {
  const ready = rpc.assembleTransaction(tx, sim).build();
  ready.sign(source);
  const sent = await server.sendTransaction(ready);
  if (sent.status !== "PENDING") throw new Error(`not accepted: ${sent.status}`);
  const done = await server.pollTransaction(sent.hash, { attempts: 30 });
  if (done.status !== "SUCCESS") throw new Error(`${done.status}: ${sent.hash}`);
  return { hash: sent.hash, value: done.returnValue };
}

async function deploy(agent, o) {
  const params = struct({
    registry: addr(o.registry),
    min_independent_payers: nativeToScVal(Number(o["min-payers"]), { type: "u32" }),
    max_age_secs: nativeToScVal(BigInt(o["max-age-days"]) * 86_400n, { type: "u64" }),
  });
  const tx = await build(agent, Operation.createCustomContract({
    address: new Address(agent.publicKey()),
    wasmHash: Buffer.from(o["wasm-hash"], "hex"),
    constructorArgs: [
      vec(sym("CallContract"), addr(TOKEN)),
      vec(vec(sym("Delegated"), addr(agent.publicKey()))),
      map([addr(o.policy), params]),
    ],
  }));
  const { hash, value } = await send(tx, await simulate(tx), agent);
  console.log(JSON.stringify({ wallet: Address.fromScVal(value).toString(), tx: hash }));
}

/** What the agent signs for: this account, this payload, this rule (OpenZeppelin's AuthDigestPreimage). */
const digestPreimage = (wallet, payload) => struct({
  account: addr(wallet),
  signature_payload: nativeToScVal(payload, { type: "bytes" }),
  context_rule_ids: vec(nativeToScVal(RULE, { type: "u32" })),
});

async function pay(agent, o) {
  const [whole, part = ""] = o.amount.split(".");
  const amount = nativeToScVal(BigInt(whole + part.padEnd(7, "0")), { type: "i128" });
  const transfer = (auth) => new Contract(TOKEN).call("transfer", addr(o.wallet), addr(o.to), amount);
  const first = await build(agent, transfer());
  const { result, latestLedger } = await simulate(first); // finds out what the wallet has to authorize
  let preimage;
  const signed = await authorizeEntry(result.auth[0], async (_, payload) => {
    preimage = digestPreimage(o.wallet, payload);
    const signature = struct({
      signers: map([vec(sym("Delegated"), addr(agent.publicKey())), nativeToScVal(new Uint8Array(0), { type: "bytes" })]),
      context_rule_ids: vec(nativeToScVal(RULE, { type: "u32" })),
    });
    return { signatureScVal: signature };
  }, latestLedger + 60, PASSPHRASE);
  // The agent's own consent, asked for inside the wallet's __check_auth. The agent also sends the transaction, so its
  // signature on the transaction covers this entry.
  const consent = new xdr.SorobanAuthorizationEntry({
    credentials: xdr.SorobanCredentials.sorobanCredentialsSourceAccount(),
    rootInvocation: new xdr.SorobanAuthorizedInvocation({
      function: xdr.SorobanAuthorizedFunction.sorobanAuthorizedFunctionTypeContractFn(new xdr.InvokeContractArgs({
        contractAddress: new Address(o.wallet).toScAddress(), functionName: "__check_auth", args: [preimage],
      })),
      subInvocations: [],
    }),
  });
  const { func } = first.operations[0];
  const tx = await build(agent, Operation.invokeHostFunction({ func, auth: [signed, consent] }));
  const { hash } = await send(tx, await simulate(tx), agent); // this time the network runs the policy
  console.log(JSON.stringify({ paid: o.to, amount: o.amount, tx: hash }));
}

const { positionals: [command], values: o } = parseArgs({
  allowPositionals: true,
  options: {
    policy: { type: "string" }, registry: { type: "string" }, "wasm-hash": { type: "string" },
    "min-payers": { type: "string", default: "2" }, "max-age-days": { type: "string", default: "7" },
    wallet: { type: "string" }, to: { type: "string" }, amount: { type: "string", default: "0.008" },
  },
});
const needs = { deploy: ["policy", "registry", "wasm-hash"], pay: ["wallet", "to"] }[command];
if (!needs || needs.some((k) => !o[k]) || !process.env.AGENT_SECRET || !/^\d+(\.\d{1,7})?$/.test(o.amount)) {
  console.error("usage: see the top of this file");
  process.exit(2);
}
try {
  await { deploy, pay }[command](Keypair.fromSecret(process.env.AGENT_SECRET), o);
} catch (e) {
  if (process.env.DEBUG) console.error(e);
  if (e instanceof Refused && command === "pay" && REASONS[e.code]) {
    console.log(JSON.stringify({ refused: o.to, reason: REASONS[e.code], code: e.code, by: e.by }));
    process.exit(4);
  }
  console.error(String(e.message ?? e).split("\n")[0].slice(0, 300));
  process.exit(1);
}
