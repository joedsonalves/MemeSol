# MemeSol — index

The brain of the project. Read before touching an area; update in the same
delivery that produced the learning.

## What this is

A copy-trader on Solana and Robinhood Chain with one question: **if I follow
a wallet that actually makes money, does its edge survive the trip to my
wallet?** It watches a few hand-picked targets, buys the newest token each of
them bought, and exits on rules I control — a stop-win that arms a 30%
trailing stop, a stop-loss, a time-stop, and a sell button that always wins.

Bankroll is **$1,000** at the start, one universal bankroll across chains for
the compounding. Live trading is **off by default** — read
[[rules/The line that changes when the money is real]] before turning it on.

> Resuming a session? Start at **[[strategy/State of play]]**.

## Current state (2026-09-24)

- **Ten active targets.** Seven on Solana, all SOL traders checked on the
  chain: Target 1, 3idd, DZ8T, BjWA, 9s6e, 8xAD, A2Dn; Hpo7 is paused, to be
  removed. See [[measurements/Choosing five more targets]]. Three on
  **Robinhood Chain** since 2026-09-24: RH 7e3b, RH 50f2, RH 56e9.
- **MemeSol follows more than one chain**
  ([[decisions/ADR 006 - MemeSol follows more than one chain]]). Robinhood
  wallets are read off the chain's own RPC with `eth_getLogs`, priced by
  DexScreener, and traded through GMGN with ETH. One **universal bankroll**
  ($936.54 on 09-24) is the compounding base. Each chain spends only its own
  cash, and Robinhood keeps **30% of the bankroll** as cash: moved from
  Solana in paper, announced in live, never bridged by this code. A chain
  can be paused as a whole.
- **The bot follows; four targets had gone quiet.** Re-read off the chain on
  2026-09-23: 41 of 41 trades made since the 09-22 reader fixes were recorded
  and decided on. Target 1, BjWA, 8xAD and A2Dn had stopped trading; DZ8T is
  the one buying. See
  [[measurements/Four entries in two days - is the bot following]]. The
  dashboard's **Following** panel shows it per target, and every trade says
  what I did about it.
- **Nineteen paper positions**, four open; -$62 realised (CLONES, a copy of
  A2Dn, made +$68 in three minutes on 09-24). Since 09-23 the copies land
  3–17s behind the target, and a second audit on 09-24 found none of its
  trades missed in 20 hours. A2Dn and 9s6e turned into minute-long flippers
  of thin tokens: A2Dn's copies filled 57–277% above its own price. Every buy
  not copied has its reason on the page ("What I did"). Paper exits run 9.1%
  below the targets' own on average: conservative, not flattering.
- **Every target runs `proportional`** (all three mirror modes ship; ADR 004).
  The exits are the target's, every exit rule of mine is at 0, and
  `UNSEEN_EXIT_CHECK_MIN` follows a target out of a token it left by a route
  the reader cannot see.
- The Solana chain is read at `confirmed`, 12.7s sooner than before; prices
  and token facts come from Jupiter; GMGN is kept for judgement at ~100
  calls an hour with eleven targets
  ([[decisions/ADR 005 - GMGN for judgement, public infrastructure for surveillance]]).
- **A trading key is applied (2026-09-23), the wallets are empty**, and live
  needs three locks — [[rules/The line that changes when the money is real]].
  Robinhood needs ETH on Robinhood Chain in `0x18cc…c9eb`.
- 74 more Robinhood wallets wait in the finder's bank for a second look
  ([[measurements/Robinhood Chain - who profits there and what copying it takes]]).
- **367 tests across 142 merged pull requests.**

## Current priority

The two numbers that decide everything exist on paper for Solana: copies land
3–58s behind the target, and fills sit a few percent from its own price.
Robinhood's paper started on 2026-09-24 and needs the same two weeks. What
limits entries is not the bot but the targets. Next: two weeks of paper on
both chains, then the money line.

## Strategy

- [[strategy/State of play]] — how it runs, the numbers, why nothing has traded
- [[strategy/Hunting the big shot, not the blended average]] — what he is
  actually looking for, and why average ROI finds the wrong wallet

## Map

- `decisions/` — what was decided, and the alternative that was refused
- `rules/` — the few rules that govern everything
- `traps/` — mistakes that already happened; each one cost something
- `strategy/` — what this is for, and where it stands
- `sessions/` — what a working session changed, newest last

**Its sibling `Memetic` has its own vault** at
`...\Memetic\Memetic\Memetic-Vault`. Findings about *what to buy and when to
sell* do not transfer between them — see
[[traps/Advice from the sibling project does not transfer]].

## Measurements

- [[measurements/What the EMBER transfers actually are]]
- [[measurements/Choosing five more targets]] — the rule for picking a target,
  and the table it was applied to
- [[measurements/Four entries in two days - is the bot following]] — 41 of 41
  trades seen since the 09-22 fixes; four targets had gone quiet
- [[measurements/Robinhood Chain - who profits there and what copying it takes]]
  — ETH pays gas, GMGN trades it, three finalists at $0.7-4.5M a month, now
  copied in paper; spam airdrops reach them hourly and are not trades

## Decisions

- [[decisions/ADR 001 - The target wallet is the filter]]
- [[decisions/ADR 002 - The stop-win arms the trailing stop, it does not sell]]
- [[decisions/ADR 003 - gmgn-cli is the only door to GMGN]]
- [[decisions/ADR 004 - Mirroring is a mode, not a rewrite]]
- [[decisions/ADR 005 - GMGN for judgement, public infrastructure for surveillance]]
- [[decisions/ADR 006 - MemeSol follows more than one chain]]

## Rules

- [[rules/Zero means the rule is off]]
- [[rules/The line that changes when the money is real]]
- [[rules/What the two dashboards are]]
- [[rules/A big bag leaves first]] — the target's first sell closes everything when its bag is over 5% of the liquidity

## Traps

- [[traps/A threshold of zero is not a threshold]]
- [[traps/A successful response that contains 429]]
- [[traps/The payload spells event types differently from the docs]]
- [[traps/A half-sold position shrinks the day's spending]]
- [[traps/The heartbeat error that would not go away]]
- [[traps/Advice from the sibling project does not transfer]]
- [[traps/Four targets were one wallet]]
- [[traps/A batch that answers for one]]
- [[traps/Version 1 transactions were invisible]]
- [[traps/The paper fill charged the whole slippage tolerance]]
- [[traps/A top-up is not a new position]]
- [[traps/A refresh wiped a setting before it was saved]]
- [[traps/A listing capped at a hundred skipped the oldest]]
- [[traps/A sell judged before its buy existed]]
- [[traps/A failed transaction held a place in the window]]
- [[traps/A dropped connection arrived raw]]
- [[traps/The tests wrote into the running bot's files]]
- [[traps/A test run read through a pipe hid six errors]]
