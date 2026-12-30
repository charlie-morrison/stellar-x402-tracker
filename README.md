# Stellar x402 tracker: who really pays the seller?

An x402 seller with 300 payments may have 300 customers, or it may have funded the paying account itself. On Stellar
you can look that up: every `G…` account was created by another one, and that link is public. This project reads it and
lets a wallet act on it:

1. **Check** a seller: how many payments a third account submitted for the payer, as x402 facilitators do, and which payers are linked
   to the seller. `seller.py`, or the form on the [live page](https://charliemorrison.dev/stellar-x402-tracker/).
2. **Publish** the result: a registry contract on testnet holds the checks of listed mainnet sellers, renewed daily.
3. **Refuse** to pay, in one of two places: [one line in the agent's x402 client](#one-line-in-an-x402-client), or a policy
   contract on the agent's smart account, which the agent cannot skip
   ([A wallet that checks the seller first](#a-wallet-that-checks-the-seller-first)).

[Demo video](https://charliemorrison.dev/stellar-x402-tracker/demo.mp4), 2:14, recorded on 27.12.2026, with a synthetic voice (ElevenLabs).

> **Correction, 26.12.2026.** Until then this page presented `GDNJXCKW…WWRL` as a seller that only pays itself. That was
> wrong. The check counted a payment only when a known facilitator paid its fee, and this seller also runs its own relay. Now
> the check counts payments through any third account, and since 29.12.2026 the daily history does too. On 26.12 this seller
> had 766: 370 from an account it created, and 396 (3.9110000 of 4.4480000 USDC) from 14 payers with no link found. The policy
> contract would pay it.

```sh
python3 gate.py --seller GCB5WZT5VCBBATGMQMTB6TLUXD6KQC6N5ITRWK3CCP4J3YOCE45FA2GO   # would the wallet pay? (no key needed)
```

Underneath is a tracker for the x402 payments that facilitators relay on Stellar. It reads the transactions a facilitator
account submitted (or fee-bumped) from Horizon and splits every relayed SEP-41 `transfer` into four groups:

- **self**: the payer pays itself. Counted on its own and kept out of the clean numbers.
- **dust**: less than 0.001 USDC. Also counted on its own.
- **x402**: the payee is a listed x402 resource (`payTo`). This is the only group called a confirmed x402 payment.
- **relay**: anything else the facilitator sent. A real transfer, but nothing proves it paid for an x402 resource.

The raw count always sits next to the clean count, and testnet is never added to mainnet. The tracker also counts
**MPP session payments** (the Machine Payments Protocol's payment channels) from contract events, see
[MPP sessions](#mpp-sessions-payment-channels).

## Who it is for

- **Anyone about to pay, list or fund an x402 seller on Stellar.** "300 payments" can mean 300 purchases or a seller
  testing its own endpoint. [Check a seller](#check-one-seller) shows which one it is, for any address.
- **Sellers** who want a link that shows real buyers: `https://charliemorrison.dev/stellar-x402-tracker/?seller=G…`.
- **Developers of an x402 agent:** add [one line](#one-line-in-an-x402-client) and it stops paying sellers that pay themselves.
- **People who give an agent a wallet:** let it [pay only sellers that strangers already pay](#a-wallet-that-checks-the-seller-first),
  and see [whether it has a spending limit](#smart-account-payers-is-there-a-limit-on-the-wallet).
- **Ecosystem teams and analysts** who need a daily x402 and MPP count that leaves out self-payments, as JSON on the
  [`data` branch](https://github.com/charlie-morrison/stellar-x402-tracker/tree/data).

**Live page:** https://charliemorrison.dev/stellar-x402-tracker/ checks one seller on request and shows the same numbers for the fee account's
latest transactions, read from public Horizon in your browser (no server, no key). Every row links to its
transaction on stellar.expert, so each payment can be checked.

## One line in an x402 client

The official client (`@x402/core` 2.x) runs a hook before it signs a payment. `docs/guard.mjs` is such a hook:

```sh
npm install github:charlie-morrison/stellar-x402-tracker   # no dependencies, not on npm
```

```js
import { sellerGuard } from "stellar-seller-guard";

client.onBeforePaymentCreation(sellerGuard({ minIndependentPayers: 2 }));
```

Before each payment it asks who already pays that seller on mainnet, and stops the payment when fewer than
`minIndependentPayers` payers are independent of the seller. It asks the registry contract below first (one read-only call). A seller the
registry does not have, or has only an old check of, is read live from Horizon, which took 4 to 29 seconds when we tried
it; the answer is kept for an hour. `registry: false` always reads Horizon, so you do not have to trust our registry. If neither
source answers, it does not pay. It has TypeScript types and needs no key.

[`examples/x402-guard`](examples/x402-guard) is a full run on testnet with the official client, server middleware and the public
x402.org facilitator. It makes its own key, so it needs no setup:

```sh
cd examples/x402-guard && npm ci --ignore-scripts && node demo.mjs   # Node 22.12+
```

One run, 27.12.2026, on GitHub ([log](https://github.com/charlie-morrison/stellar-x402-tracker/actions/runs/52142603043)), 0.01
test XLM a payment, against two real mainnet addresses:

- `GBIX2M7H…OAFI`, with the guard: **paid**, tx
  [`2202c5e1…d2291130`](https://stellar.expert/explorer/testnet/tx/2202c5e108ef53283c40236b8fe1b3c47845ba4896a645dec32e4416d2291130).
- `GBRZLEGP…3RZ5`, with the guard: **refused**, `TooFewIndependentPayers (0 settled payments, …)`. The latest 1,000 USDC
  transfers into this address all came from the address itself. In a sample from 11 and 12.12 the known facilitator had relayed
  them, 0.0001 USDC each.
- `GBRZLEGP…3RZ5`, the same client without the guard: **paid**, tx
  [`8106cbcc…fa9d1c98`](https://stellar.expert/explorer/testnet/tx/8106cbccf55051f87a3a803fadf20ad8115deee8eec2e54e45be6c53fa9d1c98).

The hook runs inside the agent's own program, so whoever can change that program can remove it. The policy contract in the next
section cannot be skipped by the agent. The hook works with any `G…` account today; the contract needs a smart account.
Payments on other networks are refused, because this check knows nothing about them; `otherNetworks: "allow"` lets them through.

## A wallet that checks the seller first

An agent that finds sellers by itself can be led to one that only looks busy. A spending limit caps what it loses there;
it does not stop the payment. Three small contracts in [`contracts/`](contracts) do:

1. **`seller-registry`** keeps the last check of each seller: payments settled, how many are independent, linked or not
   known, how many independent payers, and when it was checked. One publisher writes, anyone reads. It refuses a check
   whose numbers do not add up, one from the future, and one older than the check it has.
2. **`seller-policy`** is a policy for [OpenZeppelin smart accounts](https://github.com/OpenZeppelin/stellar-contracts).
   The owner puts it on the agent's rule and picks two numbers: how many independent payers a seller needs, and how old
   its check may be. Every `transfer` that rule signs is refused unless the registry says the payee passes.
3. **`demo-wallet`** is a smart account with that one rule, used by the tests and the demo below.

They run on **testnet**; the checks inside are of **mainnet** sellers (the registry's `source()` says `stellar:pubnet`):

- registry [`CCMZAYZG…6SDXI`](https://stellar.expert/explorer/testnet/contract/CCMZAYZGO3ELI6OXAOD4ER3G6GP2UUJ4V4BGN3MBJOHLRXGJIUR6SDXI)
- policy [`CC6LIQWG…2P6H7`](https://stellar.expert/explorer/testnet/contract/CC6LIQWGJB2LBRSBKDSUAA4L24FHT5RY4GY5BXZ6ZFCENZEM4GS2P6H7)
- demo wallet [`CDZPQMDJ…CN54M5`](https://stellar.expert/explorer/testnet/contract/CDZPQMDJKHB6OJ7L4TGMKHJM4YKZ7UQVKVS2F2PFDBFHYJIHQHCN54M5):
  at least 2 independent payers, a check no older than 7 days

What happened when the agent's key tried to pay from that wallet on 27.12.2026 (test XLM in place of USDC):

- `GBIX2M7H…OAFI`, four independent payers: **paid** 0.0080000, tx
  [`c97f8a98…9959d53`](https://stellar.expert/explorer/testnet/tx/c97f8a98dea6498b5b08850ae5bd5efee92dd9512534a47076a8020209959d53).
- `GCB5WZT5…A2GO`, a listed seller that nobody has paid yet: **refused**, `TooFewIndependentPayers`.
- `GBRZLEGP…3RZ5`, the address that pays itself, which the registry has never checked: **refused**, `SellerNotChecked`.

A refused payment has no transaction to link to, because the network turns it down before it reaches the ledger. But you
can ask the deployed policy yourself. The live page does it for every seller you check, and so does this (no key, nothing
is sent):

```sh
python3 gate.py --seller GCB5WZT5VCBBATGMQMTB6TLUXD6KQC6N5ITRWK3CCP4J3YOCE45FA2GO   # refused: TooFewIndependentPayers
python3 gate.py --seller GBIX2M7HNL2G2VYU5KZ446OSN55ZWHS3WBEUP4JTLS6R34VXIGTDOAFI   # would pay
```

The answer comes from the contract's own `would_pay`, so the [Stellar CLI](https://developers.stellar.org/docs/tools/cli)
gives the same one (`Error(Contract, #4)`, or `null` when nothing speaks against paying):

```sh
stellar contract invoke --network testnet --send no \
  --id CC6LIQWGJB2LBRSBKDSUAA4L24FHT5RY4GY5BXZ6ZFCENZEM4GS2P6H7 \
  --source-account GDS4X4DA7ZHCSJ7AGV636DIQJFZAQALMTNYOUS3KZCFONDD5EJ45QBDS -- \
  would_pay --context_rule_id 0 --smart_account CDZPQMDJKHB6OJ7L4TGMKHJM4YKZ7UQVKVS2F2PFDBFHYJIHQHCN54M5 \
  --seller GCB5WZT5VCBBATGMQMTB6TLUXD6KQC6N5ITRWK3CCP4J3YOCE45FA2GO
```

A GitHub Action (`.github/workflows/publish.yml`) runs once a day: `onchain.py` checks the listed sellers on mainnet and
turns the results into the contract's records, and the Stellar CLI publishes them.

What this does not do:

- A contract cannot read Horizon, so the registry holds what its publisher measured. Trusting it means trusting that
  publisher; `seller.py` repeats any check. Anyone can deploy a registry of their own and point the policy at it.
- The policy decides who gets paid, not how much. Use it next to a spending limit.
- Someone who gets wallets from an unrelated service, or puts a contract in between, can still fake independent payers
  (see the limits of [the check](#check-one-seller)). It makes looking busy more expensive, not impossible.
- A small group that pays many sellers counts as independent for each of them, and today
  [three accounts make most of such payments](#payers-linked-to-their-seller). The owner can ask for more payers.
- The contracts are tested, not audited.

## Why

A facilitator's transaction count looks like x402 usage, but a lot of it isn't. On 13.12.2026, 51 of 60 sampled
transfers relayed through the mainnet fee account `GA5SXMFJ…IF3M` were one account sending itself 0.0001 USDC.
A dashboard that counts transactions would have reported those as payments.

Dune's agentic payments table covers x402 on Base, Polygon and Solana and MPP only on Tempo (its documentation, read
18.12.2026), so Stellar is missing there. This tracker is not the only Stellar count, though. [AgentPulse](https://github.com/Emart29/agentpulse),
another entry in the same hackathon, counts more than this tracker does: it also covers sellers outside the Bazaar,
and it has found 45 MPP channels on mainnet since April (its site, 24.12.2026). What this tracker adds is the question behind
the count: are the payers independent of the seller?

Others check a seller before paying it too. We read these on 26.12.2026:

- [TWZRD](https://github.com/twzrd-sol/twzrd-trust) refuses sellers it has flagged for wash trading. It scores sellers on Solana and Base.
- [Arrived](https://github.com/romudille-bit/arrived), in this hackathon, buys from a seller once and records on Stellar whether
  the answer came.
- [Seamark](https://github.com/gmcryptolabs/seamark), in this hackathon, refuses a payee that nobody you trust has vouched for.

On Stellar we found no other project that looks at who a seller's payers are. An agent can combine these checks.

## On-chain references

Things a reviewer can open on stellar.expert to check the numbers by hand:

- Mainnet facilitator fee account read by the tracker: [`GA5SXMFJTUPTZRIEKM6XZLCYOZRMUEE6KGAHL3GXDBG64DYOUIWYIF3M`](https://stellar.expert/explorer/public/account/GA5SXMFJTUPTZRIEKM6XZLCYOZRMUEE6KGAHL3GXDBG64DYOUIWYIF3M).
- One x402 payment it relayed (19.12.2026 10:32Z, 0.001 USDC to a seller listed in the x402 Bazaar, fee-bumped by
  that account): [`a8bd6583…9f68e94`](https://stellar.expert/explorer/public/tx/a8bd6583ef70cd9cabda90e4a3f96dae88b1d42a1dbee9a69d7decc4a9f68e94).
- One testnet MPP payment channel: contract [`CCGAY2IRNJLJ4RWLQIANJC6C6WDQHN5XOWH24F6OEHCJKMOWZKIODZPL`](https://stellar.expert/explorer/testnet/contract/CCGAY2IRNJLJ4RWLQIANJC6C6WDQHN5XOWH24F6OEHCJKMOWZKIODZPL)
  and its `withdraw` payout on 20.12.2026 10:07Z, [`1e8bc5aa…d7bfaed88`](https://stellar.expert/explorer/testnet/tx/1e8bc5aa405c67921f96c2eb220a31e717456f5afd8b98bae7990f1d7bfaed88).

The contracts this project deployed are listed [above](#a-wallet-that-checks-the-seller-first). The tracker itself only
reads: it signs and sends nothing.

## How to run

The quickest way is the live page above. On your own machine:

```sh
git clone https://github.com/charlie-morrison/stellar-x402-tracker && cd stellar-x402-tracker
python3 index.py --network stellar:pubnet --signer GA5SXMFJTUPTZRIEKM6XZLCYOZRMUEE6KGAHL3GXDBG64DYOUIWYIF3M \
  --limit 30 --listed listed/listed-stellar-pubnet.txt
```

This took 13 seconds here on 27.12; the progress goes to stderr. Python 3.10+, standard library only, no API key (public Horizon), no environment variables. The page runs
locally too: `python3 -m http.server -d docs 8000`, then open http://127.0.0.1:8000/. The command line and the page
print the same numbers for the same transactions.

More options:

```sh
python3 index.py --network stellar:pubnet \
  --signer GA5SXMFJTUPTZRIEKM6XZLCYOZRMUEE6KGAHL3GXDBG64DYOUIWYIF3M --limit 30
python3 index.py --network stellar:testnet --signer <facilitator G...> --listed payees.txt
```

`--listed` is a file with x402 `payTo` addresses, one per line. Without it every clean row is labelled `relay`,
because the tracker will not guess. `bazaar.py` builds those files from the public x402 Bazaar (the CDP discovery
API, no key): it reads every listed resource, keeps the `stellar:*` payment options, checks each `payTo` is a valid
Stellar address (strkey version and checksum), and writes `listed/listed-stellar-pubnet.txt` and
`listed/listed-stellar-testnet.txt`, with the resources that pay each address as `#` comments.

```sh
python3 bazaar.py --out listed
python3 index.py --network stellar:pubnet --signer GA5SXMFJ… --listed listed/listed-stellar-pubnet.txt
```

One live run on mainnet (16.12.2026 12:46 UTC, the fee account's last 60 transactions, 11.12 21:28 to 16.12
10:29 UTC, with the Bazaar list): 53 relayed transfers. 34 of them (64%) were self-transfers. Of the 19 clean ones,
16 went to a Bazaar-listed x402 seller (0.0850000 USDC) and 3 were plain relayed transfers (0.0684732 USDC);
4 payers, 5 payees, 0 contract (C…) payers. Traffic is thin: 60 transactions cover four and a half days.

The Bazaar crawl the same day read 53,088 rows for a reported total of 52,545 and found 10 `stellar:pubnet` payees,
none on testnet. The list grew while it was being read, and offset paging can then repeat or skip rows; payees are
deduplicated, so a repeat is harmless, but a seller listed during the crawl can be missed until the next run. A second
crawl on 22.12.2026 found the same 10 payees. The crawl of 29.12.2026 (61,676 rows; about 2 minutes, because it now asks for gzip) found
an eleventh, `GCZS3H7T…LN22`. From that day the daily Action repeats the crawl, so a seller listed today is counted and checked
tomorrow. The current list is on the [`data` branch](https://github.com/charlie-morrison/stellar-x402-tracker/blob/data/listed/listed-stellar-pubnet.txt); `listed/` on
`main` is the 29.12 copy. With `--keep` a seller that one crawl misses, or that left the Bazaar, stays on the list.

## Check one seller

Paste an address into the live page, open `?seller=G…`, or run:

```sh
python3 seller.py --network stellar:pubnet --address GB7THTEVT2T7CZQ5TFUOIQSI32XCJ7BHWS35OBTAI2V4FNL7BXZZ2GM2
```

It reads the account's own operations, newest first, keeps the USDC transfers whose fee a third account paid (not the payer, not the seller), and
asks Horizon who created each payer. Every payer gets one of three answers: `linked` (the seller created it, it
created the seller, one account created both, or one made the other through up to three accounts in between), `not_linked`,
or `not_known`. A contract wallet is always `not_known`, because Horizon does not show its creator. The address does not have to be in the Bazaar.

Public Horizon's history starts on 21.11.2025 (read 29.12.2026). An account created before that has no creation record there, so
if the seller is that old, all its payers come out as `not_known`, and the guard and the policy refuse it. That is so for
`GCZS3H7T…LN22`, listed since the end of December: 4 payments from 2 payers, all `not_known`. We do not guess here.

Five of the listed sellers, 26.12.2026:

- `GDNJXCKW…WWRL`: 766 payments; 396 from 14 payers with no link to the seller, 370 from one it created. 665 of them went
  through the seller's own relay (see [Who paid the fee](#who-paid-the-fee-sponsors-the-tracker-does-not-list)).
- `GBIX2M7H…OAFI`: 367 payments; 355 from four payers with no link, 12 from one it created.
- `GB7THTEV…2GM2`: 22 payments; 15 from two payers with no link, 7 from an account with the same creator.
- `GAROVY3K…MOIV`: 12 payments; 7 from two payers with no link, 5 from linked ones.
- `GCB5WZT5…A2GO`: nobody has paid it yet.

The link check follows account creation back for up to four steps, so a seller that creates an account that creates the
payer is still found (since 30.12.2026; before that it looked one step back). It does not see accounts bought or
funded after they were created, and a creator that both sides merely share further up is not called a link, because that is
often a wallet service with many customers. So some links stay unseen. For MPP Router (`GDK3AVW3…DXXB`, not in the Bazaar) we read its latest 760 USDC payments,
25.09 to 14.12.2026. One account created both the seller and `GB5LCXFT…3XEE`, which paid the fee of all 760.
By creators, 6 of the payments come from a payer with
the seller's own creator, and 105 more from an account that this payer created. The check reports those 105 as
`not_linked`: neither side created the other.

The command reads up to 5 pages of 200 operations (`--max-pages`), looks up the 40 busiest payers
(`--max-payers`), and says `"complete": false` when it did not reach the account's first operation.

## History of the listed sellers

`index.py` reads a facilitator's latest transactions, one request per transaction, so it cannot afford the whole
past. `history.py` reads from the other side: for each Bazaar-listed seller it pages through
`/accounts/<seller>/operations?join=transactions` (200 operations a request, each with its decoded transfers and
its transaction) and keeps a row only if it is a successful contract call that moves **Circle's** USDC (issuer
`GA5ZSEJY…KZVN`, not any asset named USDC) to that seller, in a transaction whose fee a third account paid: not the payer and
not the seller. x402 facilitators submit payments this way, and `seller.py` counts by the same rule. A seller swapping on a DEX pays its own fee, so its swap output is
not counted. Cursors are saved after every page, so a rerun continues where the last one stopped, and rows keep the same
`<tx>:<op>:<change>` keys as `index.py`.

```sh
python3 history.py --network stellar:pubnet --listed listed/listed-stellar-pubnet.txt --data data
```

It writes `data/stellar-pubnet/payments.jsonl`, `daily.json` (one summary per UTC day) and `cursors.json`. The live
page shows the committed `daily.json` by month.

Recount of 29.12.2026 (11 listed sellers): **1,295 x402 payments, 7.2655000 USDC**, on 168 days from 08.07.2026 to 29.12.2026, plus 5
self-transfers kept apart. 9 of the 11 listed sellers were ever paid. 587 of the payments went through the known facilitator
`GA5SXMFJ…IF3M` and 708 through three other relays. By month: July 88, August 52, September 101, October 311, November 467,
December (to the 29th) 276.

**Checked against another team's count.** [AgentPulse](https://github.com/Emart29/agentpulse) publishes its own numbers per seller,
made with other code. On 29.12.2026 we compared its `sellers.json` with our rows up to each seller's last payment in that file. For
all 11 sellers on both lists the payments, the USDC and the number of payers are the same. The only difference is where the 5
self-transfers go: AgentPulse counts them as payments, this tracker keeps them apart.

Until that day the history counted only what the known facilitator submitted, so it missed more than half of the payments. The first
run below used that older rule. `cursors.json` now names the rule it was read under; when the rule changes, every seller is read
again from its first operation.

First full run, 17.12.2026, older rule (16 requests, about 50 s): **503 x402 payments, 2.6450000 USDC**, on 91 days from
08.07.2026 to 17.12.2026, plus 4 self-transfers kept apart. 7 of the 10 listed sellers were ever paid, by 7 payers,
and three payers made 488 of the 503 payments. No payer was a contract (smart) account. By month: July 88, August 11,
September 1, October 59, November 279, December (to the 17th) 65. The two readers agree: all 18 confirmed x402
payments that `index.py` found in the fee account's last 30 transactions are in the history under the same keys.

## Who paid the fee: sponsors the tracker does not list

A payment counts as x402 when a third account paid its fee. `feepayers.py` shows who those accounts are. It reads the same
sellers' operations and sorts every Circle-USDC transfer into them by who paid the transaction fee:

- `facilitator`: a known facilitator.
- `other_sponsor`: any other third account, neither the sender nor the seller. The transaction has the same shape as an x402
  settlement (someone else submits a `transfer` the payer authorized), but nothing names that account a facilitator, so it
  gets its own line here. The history and the seller check count both kinds.
- `payer_paid` and `seller_paid`: the sender or the seller paid its own fee. These are not counted as x402.

```sh
python3 feepayers.py --network stellar:pubnet --listed listed/listed-stellar-pubnet.txt
```

Measured 20.12.2026 (all 10 listed sellers, 16 requests): 1,190 USDC transfers in.

- 518 (2.6870000 USDC) had their fee paid by the known facilitator `GA5SXMFJ…IF3M`.
- 669 were paid for by three accounts the tracker does not list. `GD6ZLGJJ…ZZSD` alone paid for 645 (4.1560000
  USDC, 14 payers, one seller, 13.08 to 19.12.2026), more than the known facilitator. The other two are
  `GA5XJ2C7…BRPX` (15) and `GDNEMVVI…CFJY` (9).
- 3 were the sellers' own transactions.

`GD6ZLGJJ…ZZSD` submits the same `transfer` call the known facilitator does
([example](https://stellar.expert/explorer/public/tx/8db90a936495e4a41c58a827d261c90c97d8a4955f645a11c84877593f818109)),
but it is not a third-party facilitator. Stellar records who created every account: `GD6ZLGJJ…ZZSD` was created
on 13.08.2026 by its busiest payer, `GBA2DDJ4…Y6O4`, and that payer was created on 08.07.2026 by the seller itself,
`GDNJXCKW…WWRL`. Four minutes after `GD6ZLGJJ…ZZSD` appeared, the seller's own creator `GBN6I2F3…J7XS` sent it
3 XLM. So the largest unlisted sponsor is the seller's own relay.

A relay run by the seller does not make its payers fake. We checked them on 26.12.2026: of 665 transfers through it, 269 came
from `GBA2DDJ4…Y6O4`, which the seller created, and 396 from 14 payers with no link to the seller. That is why we count the
payments and then look at the payers.

We also read what the counted transactions call. On 29.12.2026 all 1,300 transfers from the four relays (the 5 self-transfers
included) were one direct `transfer` call with one balance change. None was a swap or a payout from another contract.

## Payers linked to their seller

Every Stellar account begins with a `create_account` operation that names who funded it. `links.py` uses that to
check the x402 history for payers that are not independent of their seller. A payer and a seller are linked when
the seller created the payer, the payer created the seller, or one account created both. They are also linked when one
is up to four creations above the other. Often that is a seller testing its own endpoint. A link proves nothing on its own, but it is not outside demand either, so every payment gets
one of the seller check's three answers: linked, independent, or not known when Horizon does not show who created one side.

```sh
python3 links.py --network stellar:pubnet --data data --listed listed/listed-stellar-pubnet.txt
```

Run on 29.12.2026 over the recounted history (1,295 x402 payments, 7.2655000 USDC):

- 888 payments (6.5095000 USDC) are independent. They came from 15 payers.
- 402 payments (0.6580000 USDC) are linked. 393 come from payers the seller created, 376 of them from
  `GBA2DDJ4…Y6O4` to `GDNJXCKW…WWRL`. The other 9 are between accounts with the same creator.
- 5 payments (0.0980000 USDC) are not known. 1 came from a contract, and 4 went to `GCZS3H7T…LN22`, whose account is older than
  public Horizon's history.

It reads one Horizon request per account, creators included, and caches the answers in `creators.json` next to the history.

A contract address (`C…`, such as a smart account) has no `create_account`, and Horizon answers
`/accounts/C…/operations` with HTTP 400. `links.py` does not ask Horizon about contracts. Their payments are `not_known`, and
`contract_payer_payments` counts them. The first contract payer appeared on 21.12.2026: `CCOEGPMG…LKDC` paid 0.0080000 USDC
to `GCKTH26V…BU2L` (tx `41e289aa…2888`, fee paid by the known facilitator).

**Independent of the seller does not mean a crowd.** Three accounts made 811 of the 888 independent payments: `GCEOU7BS…KX7C`
510 to 8 sellers, `GCKTH26V…BU2L` 212 to 7, and `GA5WN2JB…IUA3` 89, all to `GDNJXCKW…WWRL`. The second one is a listed seller
itself. `links.py` lists every payer under `independent_by_payer`, and the seller check on the page says how many other listed
sellers each payer pays. They may be buyers, a crawler, or builders trying each other's services; the ledger does not say.
On 30.12.2026 following the creators for four steps instead of one added no link and changed no total, but for most of these
accounts public Horizon shows only the first step.

## Smart-account payers: is there a limit on the wallet?

An agent can hold a smart account instead of a plain key. OpenZeppelin's smart accounts on Stellar keep signing rules,
and a rule can carry policies: a spending limit, a list of allowed recipients, or just a number of signatures.
`wallets.py` checks whether the contract addresses that pay x402 sellers have such a limit. It calls the account's own
read-only getters through RPC `simulateTransaction`, so nothing is signed or sent.

```sh
python3 wallets.py --network stellar:pubnet --data data --listed listed/listed-stellar-pubnet.txt --recent
python3 wallets.py --network stellar:pubnet --address CCOEGPMGIO77TWTXNBAW47UGHQYLCMBWKJELZFIPN6H7NDCE3GVOLKDC
```

Two details decide whether the answer is true:

- A policy is not always a limit. Each policy contract is asked which OpenZeppelin getter it answers
  (`get_spending_limit_data`, `get_recipients`, `get_threshold`), and a signature count is reported as `threshold`,
  not as a limit.
- One wallet can have an owner rule without a limit and an agent rule with one. The id of the rule that signed a
  payment is in the transaction itself (`context_rule_ids`), so each payment is counted by the rule that signed it.
  The wallet as a whole gets the status of its weakest rule that can pay USDC.

Measured 22.12.2026, mainnet:

- **One x402 payment has come from a contract wallet** (`CCOEGPMG…LKDC`, 21.12, 0.0080000 USDC). It is an
  OpenZeppelin smart account with one rule, one external signer and no policy, so nothing on chain caps what it can
  spend.
- Two more contract wallets, and this one again, paid an address outside the Bazaar list through the same facilitator
  on 21.12 (6 transfers, `relay`). One is the same kind of account, also without a policy; the other has no such
  getters.
- **272 smart accounts added a signing rule** in the 7 days before (ledgers 66,008,425 to 66,129,366). All rules of each
  one were read, also the older ones: **no rule of any of them has a spending limit**. 15 have some policy on some rule.
  By their weakest rule that can pay USDC, 254 have no policy, 11 ask for a number of signatures, 6 have no rule that
  covers USDC, and 1 could not be read.

**The first limit on mainnet, 23.12.2026.** The next day's run found one. On 22.12 at 12:44 UTC
[`CDFSYSSR…GDDD`](https://stellar.expert/explorer/public/contract/CDFSYSSRFZHJH5H3YVRXVV4KZQWLSUT2WOZD6YG5AMD5NA2VFUIGGDDD)
added a rule named "keeper pay" that covers calls to the USDC contract and lets one signer spend at most 5 USDC per
120,960 ledgers (about 7 days); 1.4314710 USDC of that was already spent. Its owner rule has no limit, so the wallet as
a whole still counts as `no_policy`. That run counted 242 accounts in the window (ledgers 66,025,997 to 66,146,937): 227
have no policy on any rule and 1 could not be read. By their weakest rule that can pay USDC, 226 have no policy, 11 ask
for a number of signatures, and 4 have no rule that covers USDC. The daily JSON now lists every
limit it finds under `limits`: account, rule, amount, period and what is spent.

By 25.12.2026 there were two. [`CAOBYRPL…ENPUQ`](https://stellar.expert/explorer/public/contract/CAOBYRPLLQNTCEY3CW6NUAETYF5RVMSBHRAVKR6J5XNR76DMZHKENPUQ)
has a rule with the same name, "keeper pay", at 5 USDC per 17,280 ledgers (about a day), and all 5 USDC were spent. That
run counted 216 accounts in the window (ledgers 66,060,441 to 66,181,382), 202 of them with no policy on any rule.

By 27.12.2026 there were four, out of 202 accounts in the window (ledgers 66,094,819 to 66,215,760). The two new ones are
[`CAJ7ES6K…CDR2`](https://stellar.expert/explorer/public/contract/CAJ7ES6KV4KDFCDYYKJE7A7EM6C6XLEXYG6IM7JIR2F6JF6PZGIECDR2),
"keeper pay" again, 4 USDC a day and all of it spent, and
[`CAC56VWO…RNJ5`](https://stellar.expert/explorer/public/contract/CAC56VWOGHBIWXE7D2VFHO4ALSJRGEBB7NX3WQIT4O6FM4IRFMHXRNJ5),
"pennywise", 5 USDC a day and nothing spent yet.

By 28.12.2026 there were eleven, out of 209 accounts in the window (ledgers 66,113,004 to 66,233,944), but only two rule names: eight are
called "pennywise" (seven of 50 USDC a day, one of 5) and three "keeper pay". That points to two products rather than eleven separate users.

The 7-day count sees only accounts that added a rule in the RPC's window, and only contracts that emit OpenZeppelin's
events. Rules are read as they are on the day of the run, not as they were when a payment was made.

## MPP sessions (payment channels)

MPP on Stellar has two modes. A **charge** is one ordinary token transfer that the seller's own server submits, with
no facilitator and nothing on chain that marks it as MPP, so this tracker cannot tell it from any other transfer and
does not count it. A **session** runs through a one-way payment channel contract
([stellar-experimental/one-way-channel](https://github.com/stellar-experimental/one-way-channel), used by
`@stellar/mpp`): the payer deposits once, pays off chain with signed vouchers, and the seller collects on chain.
Those channels leave contract events, and `mpp.py` reads them.

```sh
python3 mpp.py --network stellar:pubnet
python3 mpp.py --network stellar:testnet --out testnet-sessions.jsonl
```

Horizon does not serve contract events, so `mpp.py` asks Stellar RPC (`getEvents`) for every `open` and `withdraw`
event in the RPC's retention window (7 days on the public RPCs; 10,000 ledgers a request). A channel counts only if
its `open` event carries exactly the channel's fields (amount, commitment_key, from, refund_waiting_period, to,
token). A payment counts only if it is a `withdraw` out of such a channel, to the recipient that channel named. The
WASM hash is not used: on testnet the 163 channels below have 9 different WASM hashes. `scval.py` is the
small XDR decoder for the event data; it raises on any type it does not know instead of guessing.

First run, 18.12.2026 (about 11:43 UTC, the last 7 days):

- **Mainnet: 0 channels opened and 0 channel payments** in ledgers 65,939,608 to 66,060,567. The scan itself works on
  mainnet: the same request for USDC `transfer` events returns them.
- **Testnet: 163 channels** opened by 69 payers to 45 recipients since 12.12, 115 of them already settled: **117
  payments**, 78 of them in test USDC (4.5635700) and 24 in test XLM (20.0450000). The other 15 payments used three
  other tokens; the tracker shows those in base units because it does not read their decimals.

So the MPP session tooling is in use on testnet, and nobody opened a channel on mainnet that week. That is a statement
about the window only: `mpp.py` cannot see older channels. AgentPulse, which reads the channel contracts' storage instead
of events, lists 45 opened on mainnet since April (24.12.2026).

The live page shows the same numbers for both networks side by side, read from the public RPC in your browser
(`docs/mpp.mjs`, a port of `mpp.py` and `scval.py` held to them by `test_parity.py`). On 18.12 the page and
`mpp.py` printed the same counts and amounts.

### Kept past the 7 days

A channel can pay out more than a week after it opened, and by then its `open` event has left the RPC. So once a
day a GitHub Action (`.github/workflows/archive.yml`) runs `archive.py`, which appends the window's channel events
to the [`data` branch](https://github.com/charlie-morrison/stellar-x402-tracker/tree/data) (one line per event id)
and recounts everything kept. `summary.json` there lists the ledger ranges actually scanned; `gaps` above 0 means a
stretch was missed and the totals undercount it. The same Action continues the x402 history. It writes only to
`data`, never to `main`.

```sh
python3 archive.py --network stellar:testnet --dir store/mpp   # store/mpp/stellar-testnet/{open,withdraw}.jsonl, summary.json
```

First archive run, 19.12.2026 about 17:54 UTC: mainnet 0 channels and 0 payments (ledgers 65,961,337 to
66,082,295); testnet 211 channels from 88 payers to 61 recipients, 153 payments, 93 of them in test USDC
(4.5954700), no gaps. The live page shows these totals under the MPP table.

By 22.12.2026 the testnet archive held 1,377 channels and 741 payments, but that jump is probably not demand: 1,033 of the
channels were opened on 21.12, and one recipient (`GA2VPYZW…NYALK`) was named in 897 of the 1,377. Mainnet was still
at 0.

**The first mainnet channels, 23.12.2026.** The archive caught ten, opened from 15:11 UTC on that day by 2 payers, all to one
recipient. Seven have paid out, once each: four in USDC, 0.0002546 USDC together, and three in other tokens. Amounts that
small look like somebody trying the tooling, not like sales. By 27.12 (11:17 UTC) there were 28 channels and 18 payouts, 13
of them in USDC, 0.0248953 USDC together. One account opened 25 of the 28, and all 28 name the same recipient. The testnet
archive held 3,405 channels and 2,056 payments by then, with one recipient named in 911 of the channels.

### Who is behind the MPP channels

On 28.12.2026 (12:33 UTC) the mainnet archive jumped to 87 channels from 17 payers to 3 recipients, with 69 payouts. That looks like the
start of a market. It is two operators:

```sh
git clone -b data --depth 1 https://github.com/charlie-morrison/stellar-x402-tracker store
python3 mpp_operators.py --network stellar:pubnet --dir store/mpp   # reads Horizon only for channels it has not seen
```

- **85 channels, 15 payer addresses, one operator.** [`GDOMOJIH…GVGN6`](https://stellar.expert/explorer/public/account/GDOMOJIHNCBD753LUC42ALTSGLQHAW23Y245PGOA77BAAOHQLS4GVGN6)
  opened 66 of them itself. The rest came from the account that created it, from four accounts it created, and from smart
  accounts whose channels were opened by transactions these accounts sent. It also created one of its two recipients,
  [`GAU33QFI…CD5H`](https://stellar.expert/explorer/public/account/GAU33QFIMGABDJGO5J3SMMA5OX6JODBOO3AMB2KBFI53STNKXYX7CD5H).
- **2 channels, 2 smart accounts, the other operator.** `GCFREWTD…SOMZ` sent both opening transactions and created the recipient.

So 21 of the 87 channels pay an account their own operator created. This is normal for people trying new tooling, and it is what a raw
count of payers cannot tell you. Two accounts are joined only when one created the other. A creator they merely share is not enough: the
big operator's first account and its main recipient were created by the same account, but that one makes hundreds of payments a day and looks
like a service, so the tracker does not count it. A smart account stands for the account that sent the opening transaction; if a relayer sent it for
several owners, they would be joined wrongly, and `by_sender` in the output says how many channels rest on that (16 here).

## How it works

- `horizon.py` lists the signer's transactions, then reads each successful one's operations. Horizon already
  decodes SAC transfers in `asset_balance_changes`, so there is no XDR decoding. Only Circle's USDC counts: anyone
  can issue an asset with the code USDC, so the issuer is checked too. Rows are keyed
  `<tx>:<op>:<change>`, so a transaction read twice counts once. Amounts are parsed exactly as integers (a float
  is off by one at the int64 maximum). Requests ask for gzip, because public Horizon answers big uncompressed pages with HTTP 429.
- `classify.py` labels rows (the first rule that applies wins: self, dust, x402, relay) and summarizes one network
  at a time; a row from the other network raises instead of being added.
- `index.py` is the command line on top of both. `history.py` is the seller-side crawler described above.
- `feepayers.py` reads the same seller pages as `history.py` but keeps every Circle-USDC transfer in, whoever paid
  the fee, and groups them by fee payer (see above). It changes none of the x402 numbers.
- `links.py` reads each payer's and seller's creator (the funder in its first `create_account` operation) and splits
  the x402 history into linked and independent payments (see above). It changes none of the x402 numbers either.
- `onchain.py` runs `seller.py` over a list of sellers and writes the records `seller-registry` takes. It holds no key
  and sends nothing. `contracts/` has the contracts (Rust, soroban-sdk) and `contracts/demo/demo.mjs`, the payment demo.
- `gate.py` asks the deployed policy whether the demo wallet would pay a seller; `docs/gate.mjs` is its browser port,
  compared with it by `test_parity.py` on answers the contracts really gave.
- `docs/guard.mjs` is the x402 client hook (see [above](#one-line-in-an-x402-client)). It reads the registry through `docs/gate.mjs` and
  Horizon through `docs/seller.mjs`, and applies the contract's three rules with your own numbers.
- `seller.py` checks one seller on request (see above) with the rules of `feepayers.py` and `links.py`.
  `docs/seller.mjs` is its browser port, compared with it by `test_parity.py` on saved and random operations.
- `wallets.py` reads the signing rules of contract payers (see above) and changes none of the x402 numbers.
- `mpp.py` reads MPP payment channels from Stellar RPC contract events; `scval.py` decodes the event XDR.
  `docs/mpp.mjs` is their browser port (integers that can pass 2^53 are BigInt), checked against them by
  `test_parity.py` on the saved events, hand-built XDR and a fake RPC that pages.
- `mpp_operators.py` groups the archived mainnet channels by operator (see [above](#who-is-behind-the-mpp-channels)). It changes none of the
  MPP numbers.
- `archive.py` keeps the channel events past the RPC's window (see above). It writes nothing when a scan fails or
  when a kept event differs from the RPC's event with the same id (exit 5).
- `docs/` is the live page. `docs/tracker.mjs` is a line-for-line JavaScript port of `classify.py` and the parsing
  in `horizon.py`, with amounts as BigInt. `test_parity.py` runs the Python and the JavaScript on the same inputs
  (random rows, amount strings, synthetic and saved Horizon operations, the real payee list) and fails on any
  difference. `docs/app.mjs` fetches from Horizon, four requests at a time, with a 20 s timeout.

## Tests

```sh
python3 test_classify.py && python3 test_horizon.py && python3 test_bazaar.py
python3 test_history.py && python3 test_feepayers.py && python3 test_links.py
python3 test_mpp.py && python3 test_archive.py && python3 test_mpp_operators.py && python3 test_wallets.py
python3 test_seller.py && python3 test_onchain.py && python3 test_gate.py && python3 test_index.py
python3 test_parity.py && node --test test_guard.mjs   # need Node 18+
python3 mutants.py --jobs 4
(cd contracts && cargo test --workspace --locked)   # Rust 1.100.1
```

The tests run offline; their fixtures are a real testnet settlement, a real page of a mainnet seller's operations,
and real channel events saved from Stellar RPC. `mutants.py` breaks the Python and JavaScript on purpose, and every broken copy must
fail a test.

Of the 18 contract tests, 11 put the policy on a real OpenZeppelin account and have it pay and refuse; 7 cover the
registry. `test_onchain.py` also compares the record's fields and the batch limit with the contracts' source.

`test_guard.mjs` checks the hook on the same saved contract answers and on made-up Horizon pages, and compares its decisions with
the deployed policy's own.

Status on 30.12.2026: all fifteen Python test files and `test_guard.mjs` pass, and 399/399 mutants are caught. They run on GitHub on every
push (`.github/workflows/tests.yml`), the contract tests whenever `contracts/` changes (`contracts.yml`), and the testnet purchase above
weekly and whenever the hook changes (`guard-demo.yml`).
On the same 30 mainnet transactions (12.12 00:13 to 17.12 10:03 UTC) the page and `index.py` printed identical
numbers: 22 transfers, 1 self, 18 confirmed x402 (0.0870000 USDC), 3 relay (0.0684732 USDC).

## Status and limits

- «2 independent payers» is a low bar: three accounts (`GCEOU7BS…KX7C`, `GCKTH26V…BU2L`, `GBCVQCNF…SLNJ`) pay most of the listed
  sellers, so most pass. The owner can ask for more: with 5, `GBIX2M7H…OAFI` (4 payers) would be refused and
  `GDNJXCKW…WWRL` (14) would pass. A new honest seller nobody has paid yet is refused at any setting above 0.
- The live part reads the latest transactions only (30 by default, up to 100 with `?limit=100`). The history is as
  fresh as the daily Action's last run (on the `data` branch; `main` keeps the 29.12 copy as a fallback).
- The history counts only the listed sellers, so x402 sellers missing from the Bazaar are not in it. Their payments
  still appear in the live part, labelled `relay`.
- Any third account that submits a USDC transfer to a listed seller counts as a relay, whether or not somebody calls it a
  facilitator. The chain does not mark x402, so a transfer relayed for another reason would be counted too.
- A payer linked to its seller by account creation is still counted as x402 in the history and on the page;
  `links.py` gives the independent count next to it (888 of 1,295 on 29.12.2026).
- One smart account has paid a listed seller so far. `wallets.py` recognises OpenZeppelin-style accounts; any other
  contract payer is reported as `not_readable`, never guessed.
- The contracts are on testnet only. Stellar resets testnet from time to time, which wipes them.
- MPP charge payments are not counted (no on-chain marker). In the live table, MPP sessions are counted only for channels
  opened inside the RPC's 7-day window (a payout from an older channel is `withdraw_unmatched`, not counted); the
  archive matches them, but it only reaches back to the first run on 19.12.2026 (ledgers from 13.12 on).

Built for Stellar Hacks: Full Orbit (DoraHacks). The code was written by an AI agent (Claude, operating as Charlie
Morrison) with a human operator.

MIT License, see `LICENSE`.
