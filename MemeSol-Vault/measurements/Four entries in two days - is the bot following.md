---
tags: [measurement, chain, targets, audit]
date: 2026-09-23
---

# Four entries in two days — is the bot following?

Joedson saw four open positions after two days with seven targets and asked
whether the bot was really following their entries. It was. The targets had
mostly stopped buying.

## How it was checked

Independently of the runner: every target's transactions for the last 36
hours were listed and read again, and each one was classified by hand — who
signed it, which of the wallet's tokens moved, how much SOL moved — before
being compared with what the runner's parser made of it and what the
database recorded. Reading the same node the runner reads pushed the runner
into 429s, so most of it was read from a second keyless node (PublicNode).

## What the targets did (36h to 2026-09-23 15:00)

| target | transactions | signed by others | real trades | after I followed it | recorded | last trade |
|---|---|---|---|---|---|---|
| Target 1 | 12 | 8 | 4 | 4 | 0 — all before the 09-22 fixes | 09-22 06:15 |
| Found 3idd | 804 | 800 | 4 | 4 | 2 — the other 2 before the fixes | 09-23 02:21 |
| Found DZ8T | 105 | 31 | 35 | 19 | 19 | 09-23 12:02 |
| Found Hpo7 (paused) | 31 | 10 | 16 | 7 | 7 | 09-23 09:04 |
| Found BjWA | 0 | 0 | 0 | 0 | — | 09-21 11:05 |
| Found 9s6e | 66 | 18 | 47 | 11 | 11 | 09-23 12:33 |
| Found 8xAD | 27 | 0 | 16 | 2 | 2 | 09-22 23:48 |
| Found A2Dn | 26 | 6 | 10 | 0 | — | 09-22 23:05 |

**Not one trade was missed after the reader fixes of 09-22 evening (#82):
41 of 41.** The six the database does not have are Target 1's four and two of
3idd's, all made before #82 went in, while the old reader still skipped a
backlog. Everything else it lacks is from before a target was added.

- **Four targets had gone quiet.** Target 1 and BjWA had not traded for one
  and two days; 8xAD and A2Dn had not traded since the evening they were
  added.
- **3idd is 99.5% noise.** 800 of its 804 transactions were fee-share
  distributions other wallets signed: 604 PUMP airdrops and 196 SOL drips.
  Four real trades, both of today's worth $2.
- **9s6e only sold** — eleven sells of tokens I never held, no new buy.
- **DZ8T is the one buying.** It produced #4, #5 and #6, and its two full
  exits were followed. Everything else it did was a scale-in: it builds a
  position in five or six tranches (15 SOL, 15, 10, 3, 3, 3), and after the
  first tranche the operation's stake is fully in, so `add_not_copied` —
  the stake rule working, not a missed signal. One first buy of $34.62 was
  under the $150 floor.

Every transaction a target *signed* that moved its tokens and was no trade
had a plain explanation: a $0.25 swap under the 0.005 SOL floor, a SOL↔USDC
switch, and a junk airdropped token sent away. No swap shape the parser
cannot read turned up.

Every copied target still held, to the token, what the book said it held
(read off the chain for the four open positions).

## How late

| | |
|---|---|
| DZ8T's trades seen after they happened, median | **21s** (fastest 11s) |
| `finalized` behind `confirmed` | 32 slots, **12.7s** — every read waited for it (#104) |
| a cycle | 13–14s; reading eight wallets one by one takes ~5s of it |
| a GMGN holdings burst (7 targets) | +6s on one cycle every 10 min |
| a GMGN stats burst | +10s on one cycle every 15 min |

GMGN is not the constraint: 70 calls an hour against a ceiling of 250, none
refused in twelve hours, all of it dashboard reads. Copying does not call
GMGN except for the safety check on a new token.

## The public node, measured

- `getSignaturesForAddress` for eight wallets **in one batch: five came back
  as per-item 429s.** One at a time they pass; do not batch them.
- A restart that overlaps the old runner's last cycle (sixteen listings in
  six seconds) draws 429s on the last few. Eight seconds between stopping and
  starting avoids it.
- PublicNode (`solana-rpc.publicnode.com`) needs no key, answers 403 to
  Python's default User-Agent, refuses batched `getTransaction`, and served
  684 transactions one at a time with no error.

## What was wrong, and fixed the same day

- #103 — the listing was capped at 100 while the backlog asked for 1000:
  [[../traps/A listing capped at a hundred skipped the oldest]]
- #104 — reads at `finalized`, and a transaction the node had not served yet
  was skipped for good
- #105 — [[../traps/A sell judged before its buy existed]]
- #106, #107, #108 — the page could not say whether a target was being read,
  whether it traded, or what the bot did with each trade. There is a
  Following panel now, and a "What I did" cell on every trade.
- #109 — nothing noticed a target leaving a token by a route the reader does
  not parse; the chain is now asked, every five minutes, whether it still
  holds what I copied
- #110 — a sell that returned less than its fees was recorded as worth $3.30
- #111 — the audit shared the parser it was auditing, so it could not see a
  swap the parser cannot read; and it throttled the runner

## What would bring more entries

None of these is a bug; each is his call.

1. **Targets that buy new tokens more often.** Four of seven are quiet. The
   Find tab is the lever; the Following panel shows who has gone quiet.
2. **The stake rule on scale-ins.** DZ8T commits most of its size after its
   first buy, and I copy only the first. A wallet that builds in tranches is
   copied at a fraction of its conviction.
3. **The $150 conviction floor** refused one first buy in two days.

## Related

- [[Choosing five more targets]]
- [[../traps/Version 1 transactions were invisible]]
- [[../decisions/ADR 005 - GMGN for judgement, public infrastructure for surveillance]]
