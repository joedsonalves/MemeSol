---
tags: [measurement, targets, find]
date: 2026-09-22
---

# Choosing five more targets

Joedson removed BJu6 and asked for more targets — two, then five. This is how
the five were picked, so the next choice can be argued with rather than
repeated.

## The rule, in order

1. **The profile he wants** — big single-token multiples, repeated if
   possible, held for hours to days. Not scalpers
   ([[../strategy/Hunting the big shot, not the blended average]]).
2. **Copyable, measured on its current trades, not on the finder's two-day-old
   numbers.** From GMGN `portfolio activity` (50 trades each): how many buys
   opened a *new* position, and what those first buys cost. The conviction
   floor is $150, and a wallet whose first buy is a $5 tranche will never open
   a position — that is what made BJu6 uncopyable.
3. **Not a clone** — same token, same side, within five minutes, against the
   current targets and against each other ([[../traps/Four targets were one wallet]]).
4. **Not the house** — no tokens of its own (`portfolio created-tokens`).
5. **Tags from the glossary** — `fomo` is the hardest style to copy; weighed
   against hold time.

## What was measured

| wallet | 7d realised | first buys ≥ $150 | tiny buys | best | hold | verdict |
|---|---|---|---|---|---|---|
| **ECnH8T** | $53.5k | 12/13 | 0 | 111x, 3 moonshots | ~9 days | added |
| **DZ8Tps** | $48.5k | 11/11 | 0 | 265x | ~9h | added |
| **CAcPyB** | $54.3k | 2/2 ($1,735) | 0 | 68x | ~8 days | added |
| **mDR91u** | $154k | 4/4 ($488–8,032) | 1 | 45.6x | ~110h | added, `fomo` |
| **Hpo766** | $59.6k | 12/14 | 1 | 213x | ~3h | added, `fresh_wallet` + `fomo` |
| 8R8q7H | $58k | 11/14 | 5 | 47x | ~15 days | **refused: launched 11 tokens, trades one** |
| EzfYoK | $35.7k | 5/5 | 1 | 111x | ~10h | runner-up |
| FaPWKV | $21.8k | 4/9 | 1 | 102x | ~24h | half its entries under the floor |
| HGBkUk, BLfyjC, vPNg2e, 8DP9CU | — | 0/8 – 5/17 | many | — | — | entries under the floor |
| 3WwNFi, F7J44q | — | — | many | PAID | — | idle 4–7 days; **F7J44q trades with Target 1** (6 matches) |

8R8q7H is why a rule was added (#84): a target buying a token it created is
never copied. Jupiter names the creator in the answer the safety check already
fetches.

## Watch

- **Hpo766** holds for about three hours and chases momentum. It has the
  biggest single multiple on the list, which is why it is in; if its copies
  keep arriving after the move, it is the first to pause.
- **mDR91u** makes most of its buys as top-ups, which are not entries under
  `COPY_SCALE_INS` off — expect few positions from it, but large ones.
- Seven targets on the public RPC node throttle more often. A read that is
  throttled waits one cycle and loses nothing, but a private RPC in `RPC_URL`
  would remove the wait.
