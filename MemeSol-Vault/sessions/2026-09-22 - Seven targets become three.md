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

## Still open

- Exits see a fresh price about once a minute. A free batched feed would fix
  that, but one feed has to price both ends of a trade, so it is a decision,
  not a patch.
- Every exit threshold is set to 0 today. The two paper positions leave only
  when 3idd sells or I press the button.
