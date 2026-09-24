---
tags: [strategy, state, resume-here]
date: 2026-09-22
---

# State of play — read this first when resuming

## What MemeSol is

Solana **copy-trading**. It follows one or two hand-picked profitable wallets,
buys what they just bought, and exits on rules Joedson controls. Bankroll
**$1000**.

**The goal is 20k → 2M.** He is hunting wallets that buy at a $20k market cap
and sell at $2M — not scalpers. Blended ROI hides those wallets, which is why
the FIND tab ranks by **biggest single shot**. See
[[Hunting the big shot, not the blended average]].

## MemeSol is not Memetic

Its sibling at `...\Memetic\Memetic` day-trades the fast market: in and out,
many entries per token per day, dashboard on 8700. **Findings do not transfer
between them.** Memetic's measured entry profile — young, thin, busy tokens —
is the opposite of what a 60-hour holder wants. On 2026-09-21 I gave MemeSol
advice derived from Memetic data and he corrected it.

## How it runs

- started **by hand**, never on boot; `start.bat` refuses a duplicate
- runner: `python -m sol.runner --loop`
- dashboard: `python -m sol.web` → **http://127.0.0.1:8600**
- Claude starts the processes; Joedson only refreshes the browser tab
- database `data/memesol.db`, sqlite with WAL, no ORM

## Numbers as of 2026-09-24

| | |
|---|---|
| merged pull requests | **123** |
| tests | **300 passing**, ~0.9s |
| GMGN calls per hour | **~70**, all dashboard reads (holdings, stats); copying asks GMGN only for a new token's safety check |
| targets | **7 active** — Target 1, 3idd, DZ8T, BjWA, 9s6e, 8xAD, A2Dn; Hpo7 paused until AQUA closes. Four of them quiet on 09-23 |
| positions taken | **18, paper** — 4 open; -$130 realised, most of it A2Dn's minute-long flips |

## Why nothing has traded live

Paper has traded six times - two copies of 3idd, one of Hpo7, three of
DZ8T - landing 17 to 58 seconds after the target. Live has not, for two
reasons, and neither is a bug:

1. **The key can trade now, but the wallet is empty.** A new key with Enable
   Trading was applied on 2026-09-23; it binds Solana wallet `HcEd6n…EVQS`,
   holding 0 SOL. The live path's blockers (#95-#98) are fixed; what is still
   open is in [[The line that changes when the money is real]].
2. **Paper is still the evidence stage.** Six copies landed 17–58s after the
   target - DZ8T's three 5–6% above its own price - and the audit of 2026-09-23 found the
   bot saw every trade since the 09-22 fixes
   ([[../measurements/Four entries in two days - is the bot following]]).
   Two weeks of that, with the edge measured after friction, is the bar in
   [[The line that changes when the money is real]].

## The targets

Seven. Two were there before; five were chosen on 2026-09-22. Four more were one operator split across four
wallets and were removed on 2026-09-22 — see
[[Four targets were one wallet]] and
[[2026-09-22 - Seven targets become three]].

- **Found 3idd** `3idduYUkGUHjsm8EW2aESnHtvfqcTkHLCD1hi7r24i4V` — the
  big-shot profile: 1,364% ROI over 7d on a 29% win rate, best single token
  658x. Source of both paper positions.
- **Five added on 2026-09-22** — ECnH, DZ8T, mDR9, Hpo7 and BjWA (which
  replaced CAcP the same night: it paid mostly in a tokenized Microsoft share
  and USDC). Each checked for copyable entry sizes, clones, self-launched
  tokens and what it pays with. The table and the rule are in
  [[Choosing five more targets]]. Each card shows "Paid in SOL" from the
  chain; ECnH, mDR9 and Hpo7 start amber on small samples.
- **BJu6 was removed**: it buys in ~$5 tranches, so its first buy never clears
  the conviction floor and it could never be copied.
- **Target 1** below.

`83kvTTxTJN5UDUTE2qutkVNqRmx2qkabNhPx8smLdsbN` — +$89k realised over 7d, ~100%
win rate, **average hold near 60 hours**. Not a scalper, which is why the
time-stop ships off. Its tokenised stocks (PLTR, BRK.B) flag as honeypots
because they are transfer-restricted by design. Its constant incoming
transfers are EMBER fee-sharing
([[What the EMBER transfers actually are]]).

## What is built

`config`, `store`, `settings` (48 fields), `budget`, `gmgn`, `prices`,
`wallets`, `tracker`, `mirror`, `mimic`, `positions`, `exits`, `trade`,
`chain`, `find`, `verify`, `tags`, `review`, `sizing`, `runner`, `web`.

`scripts/audit_copy.py` re-reads each target's chain history and says, trade
by trade, whether the bot missed, copied, refused or ignored it. Run it after
any change to `chain.py` - it is how two invisible targets were found.

The FIND tab discovers wallets, `verify.py` audits one through the Claude CLI
with the pink-purple gradient badge, `tags.py` holds the 35-tag glossary with
tooltips.

## What is next, in the PRD

`follow_exit` (the target leaves a token completely, we leave) then
`proportional` — it sells 20% of its holding, we sell 20%, *"seguir igual
cordeiro"*. The exact sell fractions this needs are already being recorded
correctly from the chain.
