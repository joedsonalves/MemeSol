# MemeSol — Product Requirements Document

**Status:** draft v1 · **Owner:** Joedson Alves · **Written:** 2026-09-17
**Chain:** Solana only · **Bankroll:** $1,000 USD · **Data & execution:** GMGN OpenAPI via `gmgn-cli`

---

## 1. The problem

MemeAlpha scores signals. MemeOmega measures newborn launches. Both try to
answer *"is this token good?"* from the token's own data — and both spend most
of their effort on tokens nobody competent ever touched.

There is a shortcut that skips the question entirely: **some wallets are
consistently profitable, and they are visible on-chain**. If a wallet with a
real record buys something, that is a stronger statement than any metric I can
compute about the token in its first sixty seconds.

MemeSol does not try to be smart. It tries to be **fast and obedient**: watch a
very small number of proven wallets, and buy what they buy, seconds after they
buy it.

## 2. What MemeSol is

> A Solana copy-trader that mirrors the newest buys of one or two hand-picked
> profitable wallets, sizes every entry against a fixed bankroll, and exits on
> rules I control — with a manual sell button that always wins.

### Non-goals (v1)

| Not doing | Why |
|---|---|
| Multi-chain | Solana has the flow, and GMGN's Solana coverage is the deepest. |
| Automatic discovery of profitable wallets | I pick the targets by hand first. Automation comes only once I know what a good target looks like in numbers. |
| Token scoring / safety modelling | The target wallet *is* the filter. A thin safety floor stays, nothing more. |
| More than a handful of concurrent positions | A $1,000 bankroll cannot carry twenty tickets and still matter. |

## 3. Who it is for

One user: me. Running locally on Windows, next to a terminal, watching a
dashboard on `localhost`. No accounts, no multi-tenancy, no cloud.

## 4. The core loop

```
watch target wallet  ->  it bought something new  ->  safety floor  ->  size it
      ->  buy  ->  position opens  ->  exit rules run every few seconds
      ->  stop-win / trailing / stop-loss / time-stop / my sell button
```

Every step is observable in the dashboard, and every automatic decision is
recorded with the numbers that produced it.

## 5. Requirements

### 5.1 Targets (tracked wallets)

| # | Requirement |
|---|---|
| T1 | Wallets are added **manually**, by address, from the dashboard. |
| T2 | The design assumes **1–2 active targets**, but the count is configuration, not a constant — adding a fifth must require no code change. |
| T3 | Seed target: `83kvTTxTJN5UDUTE2qutkVNqRmx2qkabNhPx8smLdsbN`. |
| T4 | Each target can be **paused** without being deleted — its history stays, it just stops triggering buys. |
| T5 | Each target carries its own **allocation** (how much of the bankroll its signals may spend) and its own **mirror mode**. |
| T6 | ✅ The **Find** tab proposes candidates: it harvests the wallets behind GMGN's Smart Money and KOL trade streams, prices them in one batched call, applies the Find gates, and shortlists the survivors. Every rejection is kept with its reason. **Adding one is always a click I make** — after verifying it and opening it on GMGN myself. |
| T7 | Any wallet, target or candidate, can be **audited**: on-chain evidence gathered deterministically, then judged by Claude through the CLI session on this machine. A pass earns a seal; it is a heuristic read, never proof. |

### 5.2 What the dashboard must show

**Per target wallet:**

| Panel | Contents |
|---|---|
| Profitability | realized P&L, unrealized P&L, total P&L, P&L ratio, win rate, total spend — over 1d / 7d / 30d |
| Holdings | every token the wallet currently holds, with **quantity held**, current USD value, cost basis and per-token profit |
| Per-token activity | **buy count, sell count, transfer-in count, transfer-out count** for every token |
| Recent flow | the raw stream of its buys, sells and transfers, newest first, with timestamps, amounts and prices |

**Per my position:**

| Panel | Contents |
|---|---|
| Position | token, quantity, entry price, entry cost, current price, current value, unrealized P&L in $ and % |
| Provenance | which target triggered it, at what price the target entered, how many seconds behind them I was |
| Exit state | which rules are armed, the trailing peak and the current trailing floor, time remaining on the time-stop |
| Action | a **SELL button** that sells the whole position immediately, plus partial-sell buttons (25 / 50 / 75%) |

**Global:** bankroll, deployed capital, free capital, realized P&L to date, open
position count, and the runner's heartbeat (last cycle, last error).

### 5.3 Entry rules

| # | Requirement |
|---|---|
| E1 | A buy is triggered when a tracked target **buys a token it did not hold before**, or adds to a position — mode-dependent (§5.5). |
| E2 | A trigger older than `MAX_SIGNAL_AGE_SEC` is dropped, not chased. Copy-trading late is worse than not trading. |
| E2b | A buy where the target itself spent less than `MIN_TARGET_BUY_USD` (default **$150**) is not copied. Size is the cheapest proxy for conviction: the same wallet risking $20 and risking $2,000 is not making the same statement. |
| E3 | Position size comes from the bankroll — see §5.6a — and is clipped by the target's allocation and the free capital. |
| E4 | Never open a second position in a token I already hold unless the mode says to scale in. |
| E5 | Respect `MAX_OPEN_POSITIONS` and `MAX_DAILY_SPEND_USD`. |
| E6 | A thin safety floor before buying: honeypot check and rug-ratio check from GMGN's inline fields. `UNKNOWN` is not a pass. |
| E7 | Every skipped trigger is recorded **with the reason**. The skip log is as interesting as the trade log. |

### 5.3a Sizing the stake

| Mode | Behaviour |
|---|---|
| `fixed` | The same dollar ticket every trade (`TICKET_USD`). Predictable, and it does not compound. |
| `percent` | `STAKE_PCT` of the bankroll. **This is the one that compounds.** |

With `COMPOUND` on, the percentage is measured against the starting bankroll
**plus everything realized since** — so wins raise the stake and losses lower
it. A percentage sizing that only ever grows is not compounding, it is a
ratchet, and a ratchet sizes up hardest right after the drawdown that should be
sizing it down.

`STAKE_MAX_USD` is the ceiling, and it is not optional thinking. 10% of $1,000
is a ticket I am comfortable with; 10% of a bankroll that grew ten times is a
position I never agreed to, arrived at by nothing but time passing.

Every stake is clipped, in order, by: the ceiling, the target's allocation, the
free capital. The reason it was clipped travels with the number, because a
ticket that came out small for an invisible reason is a ticket I will misread.

### 5.4 Exit rules

All four are configurable and **`0` means the rule is off**.

| Rule | Field | Behaviour |
|---|---|---|
| **Stop-win** | `STOPWIN_PCT` *or* `STOPWIN_USD` | When unrealized profit reaches the target — a percentage of entry cost, or an absolute USD gain — the stop-win **fires**. |
| **Trailing stop** | `TRAILING_PCT` (default **30**) | Firing the stop-win does **not** sell. It **arms a trailing stop**: from then on the peak price is tracked, and the position is sold when the price falls `TRAILING_PCT` below that peak. The upside stays open; the profit gets a floor. |
| **Stop-loss** | `STOPLOSS_PCT` | Sell when the unrealized loss reaches this percentage of entry cost. |
| **Time-stop** | `TIMESTOP_MIN` | Sell when the position has been open this many minutes, regardless of price. |
| **Manual** | — | The dashboard sell button, full or partial. Always available, always immediate, and it overrides every armed rule. |

Precedence when several fire in the same tick: **manual > stop-loss > trailing >
time-stop**. A stop-loss must never lose to a time-stop.

> **Design note — why the stop-win arms instead of sells.** Selling at +100%
> on a memecoin that goes to +2,000% is the most expensive habit in this game.
> The stop-win's job is to mark the moment the trade became a winner; the
> trailing stop's job is to make sure it stays one.

### 5.5 Mirror modes

How closely a position follows its target. Per target, configurable.

| Mode | Buy behaviour | Sell behaviour | |
|---|---|---|---|
| `newest_buy` | One stake when the target opens a new position | Exits governed only by my own rules (§5.4) | ✅ shipped |
| `follow_exit` | Same as above | **Additionally**: when the target exits a token *completely*, I sell my whole position immediately | ✅ shipped |
| `proportional` | The target adds 10% to its position, I add 10% to mine | The target sells 20% of its holding, I sell 20% of mine — **the same fraction, every time** | ✅ shipped |

Two thresholds make this survive real data: a copied sell under **1%** is dust
from a rounding difference between its balance and mine and is not worth the
gas, and anything at or above **98.5%** is treated as the full exit, because
routers leave dust behind and "sold everything" almost never reconstructs as
exactly 1.0.

#### The operation envelope

A mimicked position is an **operation**, not a trade. It is given a capital
envelope once — the stake — and then funds itself:

- a copied sell returns its proceeds to the operation's idle cash;
- a copied re-buy spends **from that idle cash**, never from a new stake.

When the target sells half and buys back an hour later, that is one operation
breathing. Treating the re-entry as a fresh signal would double the capital
committed to a position I already had — and on a wallet that scales in and out
repeatedly it would walk the whole bankroll into one token without breaking a
single rule.

A re-buy with no idle cash is refused, with that as the reason. The envelope
returns to the bankroll only when the operation closes.

`proportional` is the end state — *seguir igual cordeiro*. The fraction is
computed against the target's **holding immediately before the transaction**,
not against its original entry, so scaling in and out compound the same way on
both sides. My own stop-loss and trailing stop keep running underneath it: if
the target rides a token to zero, I do not have to follow it there.

What the schema must already support so these become a configuration change and
not a rewrite: the target's holding balance before and after every transaction,
the fraction that implies, and a link from each of my positions to the target
position it mirrors.

### 5.6 Configuration

Everything above is editable **live in the dashboard**, persisted, and takes
effect on the next cycle without a restart. Nothing that governs money is a
constant in the source.

| Group | Fields |
|---|---|
| Capital | `BANKROLL_USD` (1000), `STAKE_MODE`, `TICKET_USD`, `STAKE_PCT`, `STAKE_MAX_USD`, `COMPOUND`, `MAX_OPEN_POSITIONS`, `MAX_DAILY_SPEND_USD` |
| Entry | `MAX_SIGNAL_AGE_SEC`, `MIN_TARGET_BUY_USD`, `MIN_LIQUIDITY_USD`, `MAX_RUG_RATIO`, `SLIPPAGE_PCT`, `ANTI_MEV` |
| Exit | `STOPWIN_PCT`, `STOPWIN_USD`, `TRAILING_PCT` (30), `STOPLOSS_PCT`, `TIMESTOP_MIN` |
| Execution | `LIVE_TRADING` (off by default — paper first), `PRIORITY_FEE`, `POLL_SEC` |

### 5.7 Safety

| # | Requirement |
|---|---|
| S1 | `LIVE_TRADING` is **off by default**. In paper mode every decision runs identically and is recorded; only submission is skipped. |
| S2 | The private key lives in `~/.config/gmgn/.env`, never in the repository, never in the database, never in a log line. |
| S3 | `MAX_DAILY_SPEND_USD` is enforced locally, before any call. |
| S4 | A failed or expired swap never counts as a position. Nothing is a position until the order status is `confirmed`. |
| S5 | The dashboard binds to localhost only. |

## 6. Data the bot depends on

All of it through `gmgn-cli` — the site requires login and cannot be scraped.

| Need | Command |
|---|---|
| What the target holds, with quantities and buy/sell/transfer counts | `portfolio holdings --chain sol --wallet <t>` |
| What the target just did | `portfolio activity --chain sol --wallet <t> --type buy --type sell --type transferIn --type transferOut` |
| Target profitability | `portfolio stats` / `portfolio profits` |
| Token price and safety | `token ...` |
| Buying and selling | `swap --chain sol ...` |
| Native stop orders | `order strategy create` — `profit_stop`, `loss_stop`, `profit_stop_trace`, `loss_stop_trace` (`drawdown_rate` is the trailing callback) |

Rate limits are a leaky bucket per plan. The polling cadence is a setting,
because the affordable cadence depends on the plan I am on.

## 7. Success criteria

| Question | Measured by |
|---|---|
| Am I actually getting filled near the target's price? | median slippage between the target's entry price and mine, per trade |
| How late am I? | median seconds between the target's transaction and my confirmed fill |
| Does the trailing stop earn its keep? | realized P&L with trailing armed vs. the counterfactual "sold at the stop-win" |
| Is the target still worth following? | its own 7-day realized P&L and win rate, on the dashboard, every day |
| Did I lose money to friction? | gas + priority fees as a share of gross P&L |

v1 is a success if, after two weeks of paper trading, the fill delay is under
thirty seconds and the copied entries reproduce the target's own entry prices
closely enough that its edge survives the trip to my wallet.

## 8. Phases

| Phase | Contents |
|---|---|
| **0 — Foundations** | Config, storage, settings, `gmgn-cli` wrapper, tracked wallets |
| **1 — Observation** | Poll the target, record holdings / activity / stats, dashboard read-only |
| **2 — Paper** | Trigger detection, sizing, exit engine, simulated fills |
| **3 — Live** | Real swaps, the sell button, native stop orders |
| **4 — Closer mirroring** | ✅ `follow_exit` and `proportional`, with the operation envelope |
| **5 — Discovery** | ✅ The Find tab proposes wallets instead of me pasting addresses |

## 9. Open questions

1. Poll or push? Polling is simple and rate-limited; if GMGN's tracking
   endpoints can push, the fill delay drops. — *to test in phase 1*
2. Does the native `loss_stop_trace` beat trailing locally? The native one
   survives my machine being off; the local one is more precise. Probably both:
   native as a safety net, local as the primary. — *to decide in phase 3*
3. What ticket size stops mattering at $1,000? Ten $100 tickets or twenty $50
   ones — friction says fewer and bigger. — *to measure in phase 2*
