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
6. **What it pays with** — added after the first five: at least 80% of its
   volume paid in SOL. Missing at first, and it let CAcP in (below).

## What was measured

| wallet | 7d realised | first buys ≥ $150 | tiny buys | best | hold | verdict |
|---|---|---|---|---|---|---|
| **ECnH8T** | $53.5k | 12/13 | 0 | 111x, 3 moonshots | ~9 days | added |
| **DZ8Tps** | $48.5k | 11/11 | 0 | 265x | ~9h | added |
| **CAcPyB** | $54.3k | 2/2 ($1,735) | 0 | 68x | ~8 days | added, then **replaced**: paid in SOL for only ~22% of its volume |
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

## The currency check, the same night

Joedson asked whether every target traded only with SOL. GMGN's activity
carries each trade's quote token; by volume of their last 50 trades:

| target | paid in SOL | what else |
|---|---|---|
| Target 1 | ~91% of memecoin volume | a little MET, tokenized stocks |
| ECnH | ~85% | DOGE, PEPE swaps |
| 3idd | ~77% | USDC, PUMP |
| DZ8T | ~56% | 29% USDC, ARM, AAPLx |
| Hpo7 | ~56% | USDC and many token-for-token swaps |
| mDR9 | memecoins 100%, but 60% of volume is OMFG against USDC | |
| CAcP | **~22%** | paid with MSFTx (a tokenized Microsoft share) and USDC |

GMGN splits a routed swap into legs, so its "token" share runs high for
everyone; the chain is the better ruler, and each target's card now carries
it ("Paid in SOL", #91, amber under 80%).

**CAcP was replaced by BjWA5R** — 100% of its volume in SOL, 6/7 first buys
over $150, ~134h holds, best 34x, no tokens of its own, no clone. FJG2gx was
the only other candidate over 80% SOL, with half its entries under the floor.

The check also found the reader's blind spot: a token swapped straight into
another token was not a trade to it, so a target leaving a copied position
that way would never have been seen leaving. Fixed in #90.

**First chain readings on the cards** (small samples, 2-8 trades each): 3idd,
DZ8T and BjWA 100% SOL; ECnH 46%, mDR9 0%, Hpo7 0% - the last three mostly
USDC. Amber is a prompt to look, not a verdict; the sample is days, not weeks.

## Three more swapped for SOL traders

The cards and a chain re-read agreed: ECnH, mDR9 and Hpo7 paid mostly in
USDC. Joedson asked for SOL wallets in their place. Screened sixteen with
GMGN, then checked the finalists on the chain with the runner's own parser,
which is what changed the answer twice:

| wallet | on the chain | verdict |
|---|---|---|
| **9s6e4f** | 35 trades, all SOL; no tokens of its own | **added** |
| **8xADTj** | 22 trades, all SOL; no tokens of its own | **added** |
| **A2DnUc** | 22 trades, all SOL (GMGN had said 62%); no tokens of its own | **added** |
| CMQgBR | 10 of 12 trades token-for-token (GMGN had said 99% SOL) | refused |
| 8vwTtv | 15 of 15 in USDC | refused |
| 3C97Fc | 1 trade in 64 transactions, in USDC | refused |
| FJG2gx | all SOL, but **launched 242 tokens** | refused |
| 7rnTq4 | all SOL, but **launched 174 tokens** | refused |
| 6nG3H1 | all SOL, but launched 4 tokens and idle two days | refused |
| 66yZAU | a quarter token-for-token, launched one | refused |

GMGN's per-leg quote is a screen, not a verdict: it called CMQgBR a SOL
trader and A2DnUc not. The chain decides.

Hpo7 had a position open (AQUA, copied 17s behind it), so it was **paused,
not removed** — paused now means no new entries while its open positions keep
following its sells (#93). Remove it once AQUA is closed.
