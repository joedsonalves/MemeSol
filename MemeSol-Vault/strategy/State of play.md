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

## Numbers as of 2026-09-22

| | |
|---|---|
| merged pull requests | **94** |
| tests | **213 passing**, ~0.7s |
| GMGN calls per hour | **~30** (prices and activity are off GMGN — ADR 005) |
| targets | **7 active** — Target 1, 3idd, DZ8T, BjWA, 9s6e, 8xAD, A2Dn; Hpo7 paused until AQUA closes |
| positions taken | **2, paper**, both from 3idd, both `proportional` |

## Why nothing has traded live

Paper has now traded: 3idd's buys were caught 28s and 58s after it made them,
and both paper positions are open. Live has not, for two separate reasons,
and only one is a bug:

1. **The key is read-only, and no wallet is bound to it.** `gmgn-cli` was
   configured without Enable Trading, because that requires 2FA bound to a
   fixed IP he does not have, and `portfolio info` answers `{"wallets":[]}`.
   The live path itself has gaps to close first — see
   [[The line that changes when the money is real]].
2. **No live signal has landed inside the 120s age gate.** The target holds for
   ~60 hours, so its buys are usually days old by the time we see them, and
   every trigger so far was refused `too_late`. That is the mirror working, not
   failing — but it means the copy path is still unproven end to end.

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
