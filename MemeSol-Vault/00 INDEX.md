# MemeSol — index

The brain of the project. Read before touching an area; update in the same
delivery that produced the learning.

## What this is

A Solana-only copy-trader with one question: **if I follow a wallet that
actually makes money, does its edge survive the trip to my wallet?** It watches
one or two hand-picked targets, buys the newest token each of them bought, and
exits on rules I control — a stop-win that arms a 30% trailing stop, a
stop-loss, a time-stop, and a sell button that always wins.

Bankroll is **$1,000**. Live trading is **off by default** — read
[[rules/The line that changes when the money is real]] before turning it on.

> Resuming a session? Start at **[[strategy/State of play]]**.

## Current state (2026-09-22)

- **Seven active targets**, all SOL traders checked on the chain: Target 1,
  3idd, DZ8T, BjWA, 9s6e, 8xAD, A2Dn. Hpo7 is paused until its open position
  closes. See [[measurements/Choosing five more targets]].
  Four clones and BJu6 (uncopyable $5 tranches) were removed — see
  [[sessions/2026-09-22 - Seven targets become three]].
- **The chain reader now sees all three.** Two of them sign version 1
  transactions and were invisible for two days — see
  [[traps/Version 1 transactions were invisible]]. Prices and most token facts
  come from Jupiter; GMGN is kept for judgement
  ([[decisions/ADR 005 - GMGN for judgement, public infrastructure for surveillance]]).
- **Phases 0 and 1 are done.** The bot reads its targets, the dashboard shows
  everything, and there are **237 tests across 102 merged pull requests** —
  exit engine, FIND tab, wallet verification, the tag glossary, the scorecard.
- First target `83kvTTxTJN5UDUTE2qutkVNqRmx2qkabNhPx8smLdsbN` is read live:
  +$89,328 realized over 7d, 100% win rate, **60h average hold** — which is why
  the time-stop ships off. See
  [[sessions/2026-09-20 - The first real read of a target]].
- **The API key is read-only.** Enable Trading needs 2FA bound to a fixed IP,
  which is not available yet, so live orders and the sell button cannot fire.
  Paper mode runs the identical decisions.
- Nothing has traded yet. Seven triggers were refused as `too_late` — every buy
  the target made was days old by the time the bot first looked, and the age
  gate dropped them rather than chasing.
- Mirror mode `newest_buy` is the only one shipping; the balance fractions
  `proportional` needs are already recorded correctly — my target's exit from
  PAID reconstructs as 10% → 25% → 25% → 25% → 50% → 100%. See
  [[decisions/ADR 004 - Mirroring is a mode, not a rewrite]].

## Current priority

**Catch a live signal inside the age gate**, then measure the two numbers that
decide everything: how many seconds behind the target I fill, and how far my
entry price is from its own. The ticket size stays a placeholder until those
numbers exist.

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

## Decisions

- [[decisions/ADR 001 - The target wallet is the filter]]
- [[decisions/ADR 002 - The stop-win arms the trailing stop, it does not sell]]
- [[decisions/ADR 003 - gmgn-cli is the only door to GMGN]]
- [[decisions/ADR 004 - Mirroring is a mode, not a rewrite]]
- [[decisions/ADR 005 - GMGN for judgement, public infrastructure for surveillance]]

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
