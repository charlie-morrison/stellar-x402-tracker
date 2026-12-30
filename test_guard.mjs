// Offline tests for docs/guard.mjs, on answers the testnet contracts really gave and on made-up Horizon pages.
//   node --test test_guard.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { afterEach, test } from "node:test";
import * as gate from "./docs/gate.mjs";
import { checkSeller, judge, sellerGuard } from "./docs/guard.mjs";
import { FACILITATORS } from "./docs/seller.mjs";
import { ISSUERS } from "./docs/tracker.mjs";

const SAVED = JSON.parse(readFileSync(new URL("./fixtures/testnet-gate.json", import.meta.url)));
const GOOD = "GBIX2M7HNL2G2VYU5KZ446OSN55ZWHS3WBEUP4JTLS6R34VXIGTDOAFI";
const LINKED = "GDNJXCKW7ZM7GEEVP674TWPU26YJNBQ2FI4ZIPRKTPTNUEJMDHFJWWRL";
const UNKNOWN = "GDK3AVW3YE6UL3J4WLNKBMP65KSY32YPUKIOC6PXW65XJ3LEG3YIDXXB";
const DAY = 86400;
const saved = async (method, params) => { assert.ok(params.transaction in SAVED); return SAVED[params.transaction]; };
const down = async () => { throw new Error("down"); };
// for sources that must stay untouched: checkSeller turns a failing source into "no answer", so count the calls too
let touched = 0;
const nobody = async () => { touched++; throw new Error("asked"); };
afterEach(() => { assert.equal(touched, 0, "asked a source it should have left alone"); });
const checkedAt = Number((await gate.ask(GOOD, saved)).check.checked_at);
const soon = () => checkedAt + 60;

// Horizon for one seller: every payer sends one settled payment; `creators` says who created each account
function horizon(address, creators) {
  const payers = Object.keys(creators).filter((a) => a !== address);
  const asked = [];
  const getJSON = async (url) => {
    asked.push(url);
    const account = /accounts\/(\w+)\//.exec(url)[1];
    if (url.includes("order=asc")) {
      return { _embedded: { records: [creators[account] ? { type: "create_account", account, funder: creators[account] } : { type: "payment" }] } };
    }
    assert.equal(account, address);
    assert.ok(url.startsWith("https://horizon.stellar.org/")); // mainnet, whatever network the payment is on
    return { _embedded: { records: payers.map((from, i) => ({ id: String((i + 1) * 4096 + 1), type: "invoke_host_function",
      transaction_successful: true, transaction_hash: `t${i}`, created_at: "2026-12-25T00:00:00Z",
      transaction: { fee_account: [...FACILITATORS["stellar:pubnet"]][0] },
      asset_balance_changes: [{ type: "transfer", asset_code: "USDC", asset_issuer: ISSUERS["stellar:pubnet|USDC"], from,
        to: address, amount: "0.0100000" }] })) } };
  };
  return { getJSON, asked };
}

test("judge: the contract's three rules, in its order, with its limits", () => {
  const c = (independent_payers, checked_at) => ({ independent_payers, checked_at });
  assert.equal(judge(null, 2, DAY, 1e9), "SellerNotChecked");
  assert.equal(judge(c(2, 1e9 - DAY), 2, DAY, 1e9), null); // exactly at both limits: pay
  assert.equal(judge(c(2, 1e9 - DAY - 1), 2, DAY, 1e9), "CheckTooOld");
  assert.equal(judge(c(1, 1e9), 2, DAY, 1e9), "TooFewIndependentPayers");
  assert.equal(judge(c(0, 0), 2, DAY, 1e9), "CheckTooOld");
  assert.equal(judge(c(2n, BigInt(1e9)), 2, DAY, 1e9), null); // u64 is decoded as a BigInt
});

test("judge: an unreadable number refuses", () => {
  assert.equal(judge({ independent_payers: 5 }, 2, DAY, 1e9), "CheckTooOld");
  assert.equal(judge({ checked_at: 1e9 }, 2, DAY, 1e9), "TooFewIndependentPayers");
});

test("same answers as the deployed policy", async () => {
  for (const s of [GOOD, LINKED, UNKNOWN]) {
    const g = await gate.ask(s, saved);
    const d = await checkSeller(s, { call: saved, live: false, now: soon, getJSON: nobody,
      minIndependentPayers: g.min_independent_payers, maxAgeSecs: Number(g.max_age_secs) });
    assert.deepEqual([d.seller, d.pay, d.reason, d.source], [s, g.pay, g.reason, "registry"]);
    assert.deepEqual(d.check, g.check);
  }
});

test("a fresh registry answer needs no second reading", async () => {
  assert.equal((await checkSeller(GOOD, { call: saved, now: soon, getJSON: nobody })).pay, true);
  assert.equal((await checkSeller(LINKED, { call: saved, now: soon, getJSON: nobody })).pay, false);
  assert.equal((await checkSeller(GOOD, { call: saved, now: soon, getJSON: nobody, minIndependentPayers: 1000 })).reason, "TooFewIndependentPayers");
});

test("a seller the registry does not know is checked live", async () => {
  const h = horizon(UNKNOWN, { [UNKNOWN]: "GX", GA: "GY", GB: "GZ", GC: "GX", GD: UNKNOWN, GE: "" });
  const d = await checkSeller(UNKNOWN, { call: saved, now: soon, getJSON: h.getJSON });
  assert.deepEqual([d.pay, d.reason, d.source], [true, null, "live"]);
  assert.deepEqual(d.check, { seller: UNKNOWN, settled: 5, independent: 2, linked: 2, not_known: 1, independent_payers: 2, checked_at: soon() });
  const three = await checkSeller(UNKNOWN, { call: saved, now: soon, getJSON: h.getJSON, minIndependentPayers: 3 });
  assert.deepEqual([three.pay, three.reason], [false, "TooFewIndependentPayers"]); // linked and unknown payers do not help
});

test("a payer the seller made through a middleman is not independent", async () => {
  const h = horizon(UNKNOWN, { [UNKNOWN]: "GX", GA: "GMID", GMID: UNKNOWN, GB: "GY" });
  const d = await checkSeller(UNKNOWN, { call: saved, now: soon, getJSON: h.getJSON });
  assert.deepEqual([d.pay, d.reason, d.check.linked, d.check.independent_payers], [false, "TooFewIndependentPayers", 2, 1]);
});

test("an old check is renewed live, and stays a refusal when that fails", async () => {
  const now = () => checkedAt + 8 * DAY;
  const h = horizon(GOOD, { [GOOD]: "GX", GA: "GY", GB: "GZ" });
  assert.deepEqual([(await checkSeller(GOOD, { call: saved, now, getJSON: h.getJSON })).source, h.asked.length],
    ["live", 7]); // one page of payments, three creators and who created those
  const d = await checkSeller(GOOD, { call: saved, now, getJSON: down });
  assert.deepEqual([d.pay, d.reason, d.source], [false, "CheckTooOld", "registry"]);
});

test("no answer is no payment", async () => {
  const d = await checkSeller(GOOD, { call: down, getJSON: down });
  assert.deepEqual([d.pay, d.reason, d.check], [false, "NoAnswer: down", null]);
  const h = horizon(GOOD, { [GOOD]: "GX", GA: "GY", GB: "GZ" });
  assert.equal((await checkSeller(GOOD, { call: down, getJSON: h.getJSON })).pay, true); // the live reading stands on its own
});

test("either source can be turned off", async () => {
  const h = horizon(GOOD, { [GOOD]: "GX", GA: "GY", GB: "GZ" });
  assert.equal((await checkSeller(GOOD, { call: nobody, registry: false, getJSON: h.getJSON })).source, "live");
  const d = await checkSeller(UNKNOWN, { call: saved, live: false, now: soon, getJSON: nobody });
  assert.deepEqual([d.pay, d.reason], [false, "SellerNotChecked"]);
});

test("a contract payee outside the registry is refused without asking Horizon", async () => {
  const d = await checkSeller(gate.WALLET, { registry: false, getJSON: nobody });
  assert.deepEqual([d.pay, d.reason], [false, "SellerNotChecked"]);
});

const on = (network, payTo) => ({ selectedRequirements: { network, payTo } });

test("the hook: nothing to say when it may pay, abort with the numbers when not", async () => {
  const seen = [];
  const hook = sellerGuard({ call: saved, now: soon, getJSON: nobody, onDecision: (d) => seen.push(d.reason) });
  assert.equal(await hook(on("stellar:pubnet", GOOD)), undefined);
  const no = await hook(on("stellar:pubnet", LINKED));
  assert.equal(no.abort, true);
  assert.match(no.reason, new RegExp(`^seller ${LINKED} refused: TooFewIndependentPayers \\(101 settled payments, 101 from payers linked`));
  assert.match(no.reason, / 0 independent payers; registry check of 2026-12-2\d\)$/);
  assert.deepEqual(seen, [null, "TooFewIndependentPayers"]);
});

test("the hook refuses networks it cannot judge, unless told otherwise", async () => {
  for (const network of ["eip155:8453", "stellar:testnet"]) {
    assert.equal((await sellerGuard({ call: nobody })(on(network, GOOD))).abort, true);
    assert.equal(await sellerGuard({ call: nobody, otherNetworks: "allow" })(on(network, LINKED)), undefined);
  }
  const rehearsal = sellerGuard({ call: saved, now: soon, getJSON: nobody, networks: ["stellar:testnet"] });
  assert.equal(await rehearsal(on("stellar:testnet", GOOD)), undefined);
  assert.equal((await rehearsal(on("stellar:testnet", LINKED))).abort, true);
});

test("the hook keeps an answer for a while, but never a missing one", async () => {
  let calls = 0, up = false, t = soon();
  const hook = sellerGuard({ live: false, cacheSecs: 100, now: () => t, call: (...a) => { calls++; return up ? saved(...a) : down(); } });
  assert.match((await hook(on("stellar:pubnet", GOOD))).reason, /NoAnswer: down$/);
  up = true;
  assert.equal(await hook(on("stellar:pubnet", GOOD)), undefined);
  assert.equal(calls, 2);
  t += 99;
  await hook(on("stellar:pubnet", GOOD));
  assert.equal(calls, 2);
  assert.equal((await hook(on("stellar:pubnet", LINKED))).abort, true); // another seller gets its own answer
  t += 1;
  await hook(on("stellar:pubnet", GOOD));
  assert.equal(calls, 4);
});

test("bad settings fail when the guard is made, not at the first payment", () => {
  for (const o of [{ minIndependentPayers: 0 }, { minIndependentPayers: 1.5 }, { maxAgeSecs: 0 }, { maxAgeSecs: "7d" },
    { registry: false, live: false }, { otherNetworks: "ignore" }]) assert.throws(() => sellerGuard(o), Error, JSON.stringify(o));
});
