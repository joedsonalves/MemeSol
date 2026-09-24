---
tags: [strategy, state, resume-here]
date: 2026-09-24
---

# State of play — read this first when resuming

## What MemeSol is

**Copy-trading** on Solana and, since 2026-09-24, on Robinhood Chain. It
follows a few hand-picked profitable wallets, buys what they just bought, and
exits on rules Joedson controls. Bankroll **$1000** at the start; the stakes
compound on the **universal bankroll**, every chain together
([[../decisions/ADR 006 - MemeSol follows more than one chain]]).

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
- runner: `python -m sol.runner --loop`; its first line names the mode, the
  universal bankroll and the next stake
- dashboard: `python -m sol.web` → **http://127.0.0.1:8600**
- Claude starts the processes; Joedson only refreshes the browser tab. A
  restart waits for a heartbeat tick and leaves 8 seconds between stop and
  start, so two runners never share the public nodes
- database `data/memesol.db`, sqlite with WAL, no ORM; the tests never touch
  it ([[../traps/The tests wrote into the running bot's files]])

## Numbers as of 2026-09-24

| | |
|---|---|
| merged pull requests | **142** |
| tests | **367 passing**, ~2.7s |
| GMGN calls per hour | **~100** with eleven targets, all dashboard reads (holdings, stats); copying asks GMGN only for a new token's safety check. 0 refused |
| targets | **10 active**: seven on Solana (Target 1, 3idd, DZ8T, BjWA, 9s6e, 8xAD, A2Dn; Hpo7 paused) and three on Robinhood (RH 7e3b, RH 50f2, RH 56e9) |
| positions taken | **19, paper**, 4 open; **-$62 realised** — CLONES made +$68 in three minutes on 09-24 |
| universal bankroll | **$936.54**; Solana $485.83 free + $189.81 deployed, Robinhood $260.90 free (its 30% floor, moved in paper) |

## How faithful paper is

Fifteen copied exits compared with the target's own sell they followed:
mine were **9.1% below** its price on average, and above it four times, by
at most 8.5%. The paper exit is priced by Jupiter, which advances every ~9
seconds, so right after a big sell it can still show the price before it -
that is how CLONES's exit sat 8.5% above the target's. On balance the model
is conservative, not flattering.

## Why nothing has traded live

Paper has traded nineteen times, landing 3 to 58 seconds after the target.
Live has not, for two reasons, and neither is a bug:

1. **The key can trade, but the wallets are empty.** A key with Enable
   Trading was applied on 2026-09-23; it binds Solana wallet `HcEd6n…EVQS`
   (0 SOL) and EVM wallet `0x18cc…c9eb`, which needs **ETH on Robinhood
   Chain** for anything there. This code never bridges: in live, the
   dashboard says how much to move and from where. What is still open is in
   [[The line that changes when the money is real]].
2. **Paper is still the evidence stage** — on Robinhood it started on
   2026-09-24. Two weeks of it on each chain, with the edge measured after
   friction, is the bar in [[The line that changes when the money is real]].

## The targets

**Solana — seven.** Two were there before; five were chosen on 2026-09-22.
Four more were one operator split across four wallets and were removed on
2026-09-22 — see [[Four targets were one wallet]] and
[[2026-09-22 - Seven targets become three]].

- **Found 3idd** `3idduYUkGUHjsm8EW2aESnHtvfqcTkHLCD1hi7r24i4V` — the
  big-shot profile: 1,364% ROI over 7d on a 29% win rate, best single token
  658x.
- **Chosen on 2026-09-22** — each checked for copyable entry sizes, clones,
  self-launched tokens and what it pays with ([[Choosing five more targets]]).
  A2Dn and 9s6e later turned into minute-long flippers of thin tokens;
  pausing them is his call. Hpo7 is paused, to be removed.
- **Target 1** `83kvTTxTJN5UDUTE2qutkVNqRmx2qkabNhPx8smLdsbN` — +$89k
  realised over 7d, ~100% win rate, **average hold near 60 hours**. Its
  constant incoming transfers are EMBER fee-sharing
  ([[What the EMBER transfers actually are]]).

**Robinhood Chain — three**, the finalists of
[[Robinhood Chain - who profits there and what copying it takes]]:
`0x7e3b…a3ad` ($4.53M realised in 30 days), `0x50f2…0e17` (406 tokens in
30 days) and `0x56e9…9ac0` (62% win rate). Holds of five to twenty-six days.
In their first hours: two token-for-token swaps by RH 7e3b, both top-ups of
a token it already held, so not copied; and spam airdrops several times an
hour, which are not trades. 74 more Robinhood wallets wait in the finder's
bank.

## What is built

`config`, `store`, `settings`, `budget`, `gmgn`, `chains` (the chain
registry), `chain` (the Solana reader), `evm` (the EVM reader), `prices`
(Jupiter, DexScreener), `wallets`, `tracker`, `mirror`, `mimic`, `positions`,
`exits`, `trade`, `orders`, `cash` (cash per chain, the Robinhood floor),
`sizing`, `find`, `verify`, `tags`, `review`, `runner`, `web`.

A chain can be paused as a whole (`CHAIN_SOL`, `CHAIN_ROBINHOOD`): no new
entries on it, while its open positions keep following their targets.

`scripts/audit_copy.py` re-reads each Solana target's chain history and
says, trade by trade, whether the bot missed, copied, refused or ignored it.
Run it after any change to `chain.py`.

## What is next

- **Two weeks of paper on both chains**, then the money line.
- **Fund the wallets** only after that: SOL in `HcEd6n…`, ETH on Robinhood
  Chain in `0x18cc…`.
- His calls, still open: pausing A2Dn and 9s6e, removing Hpo7, and whether
  the stake rule should let tranche-builders like DZ8T in.
- Watch the public Robinhood node: its refusals are counted and summarised
  once an hour in the runner's log. A private RPC URL goes in
  `ROBINHOOD_RPC_URL` if they grow.
