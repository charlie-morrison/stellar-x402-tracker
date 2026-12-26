// An agent buys from two paid APIs with the official x402 client. The only line of ours is `sellerGuard`.
//   npm ci && node demo.mjs
// Testnet only: it makes a fresh key, funds it from friendbot and pays in test XLM through the public x402.org
// facilitator. The sellers' addresses are real mainnet sellers, so the guard reads their real record.
// Exit 0: with the guard one seller was paid and the other refused, and without it the other was paid too. 1: anything else.
import { Asset, Keypair, Networks } from "@stellar/stellar-sdk";
import { x402Client } from "@x402/core/client";
import { HTTPFacilitatorClient } from "@x402/core/server";
import { paymentMiddleware, x402ResourceServer } from "@x402/express";
import { decodePaymentResponseHeader, wrapFetchWithPayment } from "@x402/fetch";
import { createEd25519Signer } from "@x402/stellar";
import { ExactStellarScheme as ClientScheme } from "@x402/stellar/exact/client";
import { ExactStellarScheme as ServerScheme } from "@x402/stellar/exact/server";
import express from "express";
import { sellerGuard } from "../../docs/guard.mjs";

const NETWORK = "stellar:testnet";
const XLM = Asset.native().contractId(Networks.TESTNET);
const SELLERS = {
  "/paid-by-others": "GBIX2M7HNL2G2VYU5KZ446OSN55ZWHS3WBEUP4JTLS6R34VXIGTDOAFI",
  "/pays-itself": "GBRZLEGPRTI3UGG7TJLIUQ7QHGWULXGD7FN7CWYU4374WUQ5FWPG3RZ5",
};

// two paid endpoints, 0.01 test XLM each
const app = express();
app.use(paymentMiddleware(
  Object.fromEntries(Object.entries(SELLERS).map(([path, payTo]) => [`GET ${path}`, {
    accepts: { scheme: "exact", network: NETWORK, payTo, price: { asset: XLM, amount: "100000" } },
    description: "demo data", mimeType: "application/json",
  }])),
  new x402ResourceServer(new HTTPFacilitatorClient({ url: "https://x402.org/facilitator" })).register(NETWORK, new ServerScheme()),
));
for (const path of Object.keys(SELLERS)) app.get(path, (req, res) => res.json({ data: `bought from ${path}` }));
const server = app.listen(0, "127.0.0.1");
await new Promise((ok) => server.once("listening", ok));
const base = `http://127.0.0.1:${server.address().port}`;

// the agent: a new testnet key every run
const agent = Keypair.random();
const friendbot = (address) => fetch(`https://friendbot.stellar.org/?addr=${address}`, { signal: AbortSignal.timeout(60000) });
const funded = await friendbot(agent.publicKey());
if (!funded.ok) throw new Error(`friendbot answered ${funded.status}`);
// XLM cannot be sent to an account testnet does not have, and a testnet reset removes them all. 400 = it is already there.
for (const seller of Object.values(SELLERS)) {
  const made = await friendbot(seller);
  if (!made.ok && made.status !== 400) throw new Error(`friendbot answered ${made.status} for ${seller}`);
}
console.log(`agent ${agent.publicKey()} (testnet)`);

function agentClient() {
  const client = new x402Client().register(NETWORK, new ClientScheme(createEd25519Signer(agent.secret(), NETWORK)));
  client.setSpendControls({ allowedAssets: [{ network: NETWORK, asset: XLM, maxAmountPerPayment: "100000" }] });
  return client;
}
const guarded = agentClient();
guarded.onBeforePaymentCreation(sellerGuard({
  minIndependentPayers: 2,
  networks: [NETWORK], // a rehearsal: test money, judged by the same address's mainnet record. On mainnet leave this out.
}));

// the public facilitator now and then bids too low a fee and the network turns it down (txInsufficientFee): say so and
// try again. A refusal is never tried again.
async function buy(label, client, path, tries = 3) {
  let result, detail;
  try {
    const res = await wrapFetchWithPayment(fetch, client)(base + path);
    const receipt = res.headers.get("PAYMENT-RESPONSE");
    const tx = receipt && decodePaymentResponseHeader(receipt).transaction;
    result = res.ok && tx ? "paid" : `HTTP ${res.status}`;
    detail = tx ? `https://stellar.expert/explorer/testnet/tx/${tx}`
      : receipt ? decodePaymentResponseHeader(receipt).errorMessage : "the server gave no reason";
  } catch (e) {
    result = /refused: TooFewIndependentPayers/.test(e.message) ? "refused" : "error";
    detail = e.message;
  }
  console.log(`${label} ${path}: ${result}  ${detail}`);
  return result === "paid" || result === "refused" || tries === 1 ? result : buy(label, client, path, tries - 1);
}

const got = [
  await buy("with the guard   ", guarded, "/paid-by-others"),
  await buy("with the guard   ", guarded, "/pays-itself"),
  await buy("without the guard", agentClient(), "/pays-itself"), // the control: nothing else stops this payment
];
server.close();
process.exitCode = got.join() === "paid,refused,paid" ? 0 : 1;
