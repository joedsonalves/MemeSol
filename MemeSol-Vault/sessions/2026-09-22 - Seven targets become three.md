---
tags: [session]
date: 2026-09-22
---

# 2026-09-22 — seven targets become three

Joedson had added seven targets and asked me to drop the worst four and find
bugs. Pull requests #59 to #67.

## The four that went

`2YXx`, `3UZT`, `HUK4`, `89rQ` — one operator split across four wallets,
trading the same tokens in the same second, holding 2.1 hours. See
[[../traps/Four targets were one wallet]]. Removed, not paused: they have no
positions, and their history stays in the snapshot tables.

## The three that stayed (7d, read fresh after the stats fix)

| target | realised | ROI | win rate | avg hold | best single token |
|---|---|---|---|---|---|
| Target 1 `83kv` | $19.6k | 1,254% | 57% | ~108h | PAID 54.9x |
| Found 3idd | $23.8k | 1,364% | 29% | ~206h | JEANPHIL 658x |
| Found BJu6 | $11.6k | 36% | 32% | ~45h | FLEX 180x |

All three hold for days. BJu6 is the weakest of them and the one to watch.

## What was broken

1. **Stats batching answered for one wallet** (#61) —
   [[../traps/A batch that answers for one]].
2. **One GMGN refusal ended the whole cycle** (#63). Pricing hit the hourly
   ceiling first; the single `try` then skipped the free chain watch and the
   exit engine for the rest of the hour. 4,399 lines of "rate limited,
   waiting 0s".
3. **Pricing alone was 900 calls an hour** (#64) — two positions, every 8s
   cycle, against a ceiling of 250. Now paced into what polling leaves: about
   one sweep a minute at today's size.
4. **A rate limit was recorded as a safety verdict** (#65), dropping the signal.
5. **The chain cursor skipped transactions it failed to read** (#66) — every
   public-RPC 429 lost a trade.
6. **The dashboard said "waiting for the stop-win"** with the stop-win off, on
   positions that follow the target's sells (#62). Joedson spotted it.
7. Smaller: chain-copied positions had no symbol (#67), a removed target stayed
   "tracked" in Find (#60), `MODE_HELP` was defined twice (#59).

## Second half: is it really copying each wallet?

Joedson asked whether proportional was really active, wanted a chart and
contract button on every token, pointed out that FEE PAID was missing from
the capital panel, and asked that GMGN be kept for what cannot be done any
other way - Memetic and MemeOmega already watch wallets without it.
Pull requests #69 to #82.

**What the method check found, worst first:**

1. **Two of three targets were invisible** (#69) — their transactions are
   version 1 and the reader asked for version 0. See
   [[../traps/Version 1 transactions were invisible]]. The audit counted what
   was lost over 48 hours: BJu6 198 trades, Target 1 five (two 3-SOL buys and
   a 50% sell among them). After the fix BJu6's trades arrive 10-16 seconds
   after they happen.
2. **The runner was off from 05:58 to 17:25**, and on restart the reader
   skipped everything older than the ten newest transactions (#82). 3idd's
   17-SOL buy at 17:10 was never read. A sell skipped that way would have
   orphaned a position under proportional mode. The backlog now drains in
   order.
3. **The GMGN walk rewrote exact chain fractions** (#70): 34.7% became 7.2%.
4. **USDC was read as a position** (#71): a swap into USDC would have been
   copied as a buy.
5. **A top-up was copied as a new entry** (#72) — App is one. See
   [[../traps/A top-up is not a new position]].
6. **The paper fill charged the whole 30% tolerance** and no fee at all
   (#74). See [[../traps/The paper fill charged the whole slippage tolerance]].
7. **Copied sells were rounded to whole percents** (#75): 2.4% sold 2%.

**What moved off GMGN** ([[../decisions/ADR 005 - GMGN for judgement, public infrastructure for surveillance]]):
prices and the SOL price to Jupiter (#73), the safety check's liquidity, name
and freeze authority to Jupiter first (#77), transaction reads batched five to
a request (#78), holdings every ten minutes instead of two (#80). GMGN fell
from about 130 calls an hour to about 30.

**Added:** chart and contract links on every token (#76), Fees paid on the
capital panel and a Fees column on positions (#74), the target's network fee
on its flow (#71), `scripts/audit_copy.py` (#81).

## Is proportional active?

Yes, on all three targets, and now it is proportional to the exact fraction:

- **sells** — the target sells X% of its holding, I sell X% of mine (exact
  in paper; whole percents live, because the swap takes whole percents).
  Under 1% is dust and ignored; 98.5% and above is the full exit.
- **scale-ins into a position I hold** — the same fraction, but paid only
  from the operation's idle cash, which exists only after a copied sell. The
  first top-up after my entry is refused, by design (PRD 5.5, the operation
  envelope).
- **the entry itself is not proportional** — it is my stake (5% of the
  bankroll), whatever the target spent.

## What the audit says about BJu6

It is not copyable under these rules. It builds positions in tranches of
about $4.58 each, one top-up of ~1% after another, and sells in blocks of
$40-150. Its first buy of any token is a $5 tranche, far under the $150
conviction floor, so it will never open a position. Its 505 buys in seven days
are the tranches.

## Still open

- Every exit threshold is set to 0 today. The two paper positions leave only
  when 3idd sells or I press the button.
- Memetic's reader has the same version 0 bug. Reported, not fixed from here.
- BJu6: pause it, or accept that it will only ever be watched.
