<div align="center">

# MemeSol

**If I follow a wallet that actually makes money, does its edge survive the trip to mine?**

*A Solana copy-trader that mirrors the newest buys of one or two hand-picked profitable wallets — and exits on rules I control, starting with a stop-win that doesn't sell.*

<br>

[![License](https://img.shields.io/badge/license-MIT-22c55e?style=flat-square)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![Dependencies](https://img.shields.io/badge/dependencies-none-16a34a?style=flat-square)](#no-dependencies-on-purpose)
[![Tests](https://img.shields.io/badge/tests-367%20passing-16a34a?style=flat-square&logo=pytest&logoColor=white)](tests/)
[![Build step](https://img.shields.io/badge/build%20step-none-16a34a?style=flat-square)](#quick-start)

[![Chain](https://img.shields.io/badge/chain-Solana-14F195?style=flat-square&logo=solana&logoColor=white)](#what-it-does)
[![Data](https://img.shields.io/badge/data%20%26%20execution-GMGN%20OpenAPI-6d3bd6?style=flat-square)](#the-gmgn-key)
[![Storage](https://img.shields.io/badge/storage-SQLite-003B57?style=flat-square&logo=sqlite&logoColor=white)](sol/store.py)
[![Dashboard](https://img.shields.io/badge/dashboard-http.server-0ea5e9?style=flat-square)](sol/web.py)
[![Platform](https://img.shields.io/badge/platform-Windows%20%C2%B7%20Linux%20%C2%B7%20macOS-6b7280?style=flat-square)](#quick-start)

[![Bankroll](https://img.shields.io/badge/bankroll-%241%2C000-f59e0b?style=flat-square)](#the-money)
[![Money](https://img.shields.io/badge/money-paper%20by%20default-f59e0b?style=flat-square)](#it-does-not-spend-anything-yet)
[![Trailing](https://img.shields.io/badge/trailing%20stop-30%25%20from%20peak-ec4899?style=flat-square)](#the-exits)
[![Settings](https://img.shields.io/badge/live%20settings-59-0ea5e9?style=flat-square)](sol/settings.py)
[![Code](https://img.shields.io/badge/code-10k%20lines-64748b?style=flat-square)](sol/)
[![Vault](https://img.shields.io/badge/vault-38%20notes-7c3aed?style=flat-square&logo=obsidian&logoColor=white)](MemeSol-Vault/)
[![Status](https://img.shields.io/badge/status-phase%205%20%C2%B7%20discovery-ec4899?style=flat-square)](PRD.md#8-phases)
[![Audit](https://img.shields.io/badge/wallet%20audit-Claude-a855f7?style=flat-square)](sol/verify.py)

</div>

---

Two projects came before this one. **MemeAlpha** scores signals. **MemeOmega**
measures the first minutes of newborn tokens across six data sources. Both try
to answer *"is this token good?"* from the token's own data — and both spent
most of their effort on tokens nobody competent ever touched.

MemeSol skips the question. Some wallets are consistently profitable and they
are **visible on-chain**. If a wallet with a real record buys something, that is
a stronger statement than any metric I can compute about a token sixty seconds
old.

So this bot is not clever. It is **fast and obedient**: watch one or two proven
wallets, buy what they buy, and leave on my terms.

> The first target's own numbers, read live on the day it was added:
> **+$89,328 realized over 7 days · a P&L ratio of 1.80 · 100% win rate across
> 20 tokens · 987 SOL still liquid.** Average holding period: **60 hours** —
> which is why the time-stop ships switched off.

## What it does

| | |
|---|---|
| **Watches** | one or two hand-picked Solana wallets, added by hand, each with its own allocation and mirror mode |
| **Copies** | the newest token a target buys — sized against a fixed bankroll, never chasing a signal older than the age gate |
| **Refuses** | loudly, and writes down why: too late, already holding, position cap, daily cap, thin liquidity, honeypot |
| **Exits** | on a stop-win that *arms a 30% trailing stop* instead of selling, plus a stop-loss, a time-stop, and a sell button that always wins |
| **Finds** | candidate wallets on its own — harvested from GMGN's Smart Money and KOL streams, priced in one batched call, screened against four gates, and shortlisted for me to approve |
| **Audits** | any wallet, asking the question that matters: is this skill I can ride, or a wallet built to be copied? Evidence gathered deterministically, judged by Claude, sealed on a pass |
| **Shows** | every number on one local page: the target's profitability, what it holds, its per-token buy/sell/transfer counts, my positions, and everything I refused |

## The exits

This is the part I care most about.

```mermaid
flowchart LR
    O["open<br/><i>waiting</i>"] -->|"stop-win reached"| T["trailing<br/><i>tracking the peak</i>"]
    T -->|"falls 30% from peak"| S["sold"]
    O -->|"stop-loss"| S
    O -->|"time-stop"| S
    T -->|"stop-loss"| S
    M(["SELL button"]) --> S
    style O fill:#6d3bd6,color:#fff,stroke:none
    style T fill:#ec4899,color:#fff,stroke:none
    style S fill:#c0392b,color:#fff,stroke:none
    style M fill:#0ea5e9,color:#fff,stroke:none
```

**The stop-win does not sell.** Selling at +100% on a coin that runs to +2,000%
is the most expensive habit in this game. Reaching the stop-win only marks the
moment the trade became a winner; from there a **30% trailing stop** keeps the
upside open and puts a floor under the profit.

| Rule | Default | Behaviour |
|---|---|---|
| **Stop-win** | `+100%` or `$0` | Percentage of entry cost, or absolute gain. Whichever hits first **arms the trail**. |
| **Trailing stop** | `30%` | Sells when the price falls this far below its peak. Wide on purpose — 10% is noise on a memecoin. |
| **Stop-loss** | `-35%` | Checked **before every other rule**. |
| **Time-stop** | `off` | Checked last. Being old is the weakest reason to sell. |
| **Manual** | always | Full or partial (25 / 50 / 75%), immediate, and it overrides every armed rule. |

Precedence is `manual > stop-loss > trailing > time-stop`, and **`0` means the
rule is off** — never "sell at zero". Each of those four zeros would empty the
book in its own way, so there is a test for each one.

## Quick start

```bash
npm install -g gmgn-cli        # the only door to GMGN
gmgn-cli config                # prints a link carrying a generated public key
                               # create the key at gmgn.ai, then:
gmgn-cli config --apply <KEY>

cp .env.example .env           # nothing in here is mandatory
python -m sol.web              # the dashboard, on http://127.0.0.1:8600
python -m sol.runner --loop    # the hunt
python -m scripts.status       # where things stand, in one screen
pytest -q                      # the traps, encoded
```

On Windows, `start.bat` opens both and points a browser at the dashboard.

### No dependencies, on purpose

Python 3.11+ and the standard library. No install step, no lockfile, nothing to
break in six months.

## How a cycle runs

Ordered by what a delay actually costs — an exit that is late costs the
difference between a peak and a fall, while a holdings snapshot a minute stale
costs nothing.

```mermaid
flowchart LR
    P["re-price<br/><i>open positions</i>"] --> E["exits<br/><i>arm / trail / sell</i>"]
    E --> G["triggers<br/><i>what did the target buy</i>"]
    G --> B["buy<br/><i>sized, gated, recorded</i>"]
    B --> R["read targets<br/><i>activity · holdings · stats</i>"]
    style P fill:#0ea5e9,color:#fff,stroke:none
    style E fill:#ec4899,color:#fff,stroke:none
    style G fill:#6d3bd6,color:#fff,stroke:none
    style B fill:#16a34a,color:#fff,stroke:none
    style R fill:#64748b,color:#fff,stroke:none
```

Each read has its own cadence, because the GMGN rate budget is small: activity
every 20s (it decides how late I am), holdings every 120s, profitability every
900s.

## The dashboard

`http://127.0.0.1:8600` — one page, no framework, no build step. It binds to
localhost, because a trading dashboard on `0.0.0.0` is someone else's sell
button.

| Panel | What it shows |
|---|---|
| **Capital** | bankroll, deployed, free, open value, unrealized, realized to date, spent in 24h, and the runner's heartbeat |
| **My positions** | quantity, entry, current price, cost, value, P&L in $ and %, which target it came from, the trailing peak and floor, the time-stop countdown — and **25 / 50 / 75 / SELL** buttons |
| **Exit rules** | how the four rules currently stand, rendered as **off** rather than `0` |
| **Targets** | realized P&L, P&L ratio, win rate, buys/sells, average hold, SOL left — then every token held, **with quantity, value, cost, realized, unrealized, and its buy / sell / transfer-in / transfer-out counts** — then its recent flow, with the fraction each sell represented |
| **Find** | candidate wallets with realised P&L, ROI, buy/sell counts, their audit verdict, a link to open them on GMGN — and **add as target** |
| **Refused trades** | every trigger I did not take, and why |
| **Settings** | all 21, grouped, with help text, saved without a restart |

Adding a target is a field on the page: paste an address, label it, optionally
cap its allocation.

## The money

Bankroll **$1,000**. A fixed ticket per copied buy, capped by the open-position
limit, the daily spend cap, and optionally a per-target allocation. Every one of
those numbers is a setting, not a constant — nothing that governs money is
hard-coded in the source.

### It does not spend anything yet

`LIVE_TRADING` is **off by default**, and switching it on is not enough: it also
needs `MEMESOL_ALLOW_LIVE=1` in the environment. One is a deliberate act at the
machine, the other is a click, and a stray click must not be enough.

In paper mode every decision runs identically and is recorded — the sizing, the
gates, the exits. Only the submission is skipped. A paper mode that behaved
differently would teach me nothing about what live mode is going to do.

And nothing counts as a position until the order status is **`confirmed`**.

## Following more closely

Only the first mirror mode ships. The other two are specified, and the schema
already records what they need — every target transaction carries the balance
before it, the balance after it, and the fraction that implies.

| Mode | Buys | Sells | |
|---|---|---|---|
| `newest_buy` | fixed ticket when the target opens a new position | my rules only | ✅ **shipped** |
| `follow_exit` | same | it leaves a token completely, I leave too | 🔜 planned |
| `proportional` | it adds 10%, I add 10% | **it sells 20% of its holding, I sell 20% of mine** | 🔜 planned |

`proportional` is the end state — *seguir igual cordeiro*. It already works on
real data: my target's exit from PAID reconstructs as **10% → 25% → 25% → 25% →
50% → 100%**, and those are the percentages that mode will copy.

My own stop-loss and trailing stop keep running underneath it. If a target rides
a token to zero, I am not obliged to follow it there.

## The GMGN key

`gmgn-cli` is the only interface — the site requires a login and cannot be
scraped, and re-implementing the request signing in Python would put the private
key in this process and eventually into a log line.

- `gmgn-cli config` generates an **Ed25519 key pair** and prints a link carrying
  the public half. The key is created at
  [`gmgn.ai/ai?chain=sol&tab=api_management`](https://gmgn.ai/ai?chain=sol&tab=api_management)
  and applied with `gmgn-cli config --apply <KEY>`.
- **Reading works with a plain key. Selling needs "Enable Trading" (2FA), which
  is bound to a fixed IP** — without it the bot observes and paper-trades, and
  the sell button is decoration.
- The credentials live in `~/.config/gmgn/.env`. This repository never reads
  them.
- Rate limits are a leaky bucket per plan (Free `5/5`). MemeSol keeps the same
  bucket locally and **refuses its own call before GMGN does** — their refusal
  is a five-minute ban that every retry extends.
- **IPv6 is not supported.** A 401 with a valid key is usually that.

## Layout

```
sol/config.py      paths and environment, read once
sol/store.py       sqlite3, no ORM - snapshots append, positions update
sol/settings.py    the 59 live settings; 0 means the rule is off
sol/budget.py      the local rate bucket, so I pace myself
sol/gmgn.py        the only module that shells out to gmgn-cli
sol/wallets.py     the targets, their allocation and their mirror mode
sol/tracker.py     reading a target: activity, holdings, stats, balance walk
sol/mirror.py      which of its buys are worth copying - and why not
sol/mimic.py       following a target in and out, fraction for fraction
sol/find.py        harvesting and screening candidate wallets
sol/verify.py      the skill-or-bait audit, judged by Claude
sol/positions.py   my positions and their P&L
sol/exits.py       the exit engine, pure and fully tested
sol/trade.py       the only module that spends money
sol/runner.py      the cycle
sol/web.py         the dashboard
```

The reasoning lives in [`MemeSol-Vault/`](MemeSol-Vault/) — six ADRs, four
rules, and the traps that already cost something. Read
[`PRD.md`](PRD.md) for the whole product.

## Testing

```bash
pytest -q        # 367 passing
```

Every test encodes a real mistake: a trailing stop measured from entry instead
of from the peak, a zero threshold read as "sell now" instead of "rule off", a
missing price read as -100%, an airdrop copied as a buy, a daily cap that shrank
every time I took profit.

<div align="center">
<br>

**MIT** · built in the open, one pull request at a time

</div>
