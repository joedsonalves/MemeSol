# CLAUDE.md — working notes for MemeSol

## What this is

A copy-trader on Solana and, since ADR 006, on Robinhood Chain. It watches a
few hand-picked profitable wallets, buys what they just bought, and exits on
rules I control. See [`PRD.md`](PRD.md) for the whole product and
`MemeSol-Vault/` for everything that was decided and why.

Two siblings came before it: MemeAlpha scores signals, MemeOmega measures
newborn launches. MemeSol asks neither question — the target wallet is the
filter.

## Before touching anything

Open the vault note for the area first. `MemeSol-Vault/traps/` in particular:
every file in there is a mistake that already happened and cost real money or
a wrong number on the dashboard.

## Conventions in this repository

- **Language: English.** Commits, pull requests, code, comments, docs and vault
  notes. (We talk in Portuguese; the repository does not.)
- **Commits in the first person**, as the author speaking — what I did and why,
  not a changelog line.
- **Commits are co-authored.** Every commit ends with exactly one trailer:

      Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>

  Nothing else — no generated-with links, no session URLs, no second trailer.
  The prose stays mine; the trailer is the credit.
- **One pull request per change.** Branch → commit → pull request → merge, even
  for a one-line change. **Never commit to `main`** — a commit that never
  travelled through a merged pull request does not count for anything.
- **Pull request bodies carry no trailer.** The co-authorship lives in the
  commit, which is where it is read from.
- **Secrets never enter the repository.** `.env` is gitignored and stays that
  way; `.env.example` carries every field, empty. The trading private key lives
  in `~/.config/gmgn/.env` and is never read by this code.
- **Nothing that governs money is a constant.** Every threshold is a setting,
  editable live in the dashboard.

## Architecture

- `sol/config.py` — paths and environment. Read once, no side effects.
- `sol/store.py` — sqlite3, no ORM. Target snapshots are append-only: a wrong
  reading is corrected by writing a new row, never by overwriting the old one.
- `sol/settings.py` — the live settings, persisted and editable from the
  dashboard. `0` means "rule off" for every exit threshold.
- `sol/gmgn.py` — the only place that shells out to `gmgn-cli`. Every failure
  becomes a typed error; an empty result is never silently a zero.
- `sol/chains.py` — the chain registry: what pays for a trade, what an address
  looks like, which RPC to read. A chain is data, not a fork of the code, and
  every target, trade, position and order carries its chain (ADR 006).
- `sol/chain.py` — the Solana reader: signatures and transactions straight
  off a public RPC at `confirmed`, one cursor per target.
- `sol/evm.py` — the EVM reader: `eth_getLogs` for every target at once, then
  receipts. A trade needs a payment leg; the chain is full of airdrops.
- `sol/prices.py` — Jupiter on Solana, DexScreener elsewhere. One ruler per
  trade.
- `sol/cash.py` and `sol/sizing.py` — one universal bankroll compounds; each
  chain spends only its own cash. The Robinhood floor is moved in paper and
  only announced in live: this code never bridges.
- `sol/wallets.py` — the tracked targets, their chain, allocation and mirror
  mode.
- `sol/tracker.py` — polls a target's holdings, activity and stats, and writes
  the snapshot the dashboard reads.
- `sol/mirror.py` — turns the target's transactions into triggers. Every skipped
  trigger is recorded with its reason.
- `sol/positions.py` — my positions and their P&L.
- `sol/exits.py` — the exit state machine: the stop-win arms the trailing stop,
  it does not sell. Precedence is manual → stop-loss → trailing → time-stop.
- `sol/trade.py` — submission. Nothing is a position until the order is
  `confirmed`.
- `sol/runner.py` — the cycle, ordered by perishability: an exit that is late
  costs more than a trigger that is late.
- `sol/web.py` — the dashboard, `http.server`, no framework and no build step.

## Money rules that are not negotiable

1. `LIVE_TRADING` is off by default. Paper mode runs every decision identically
   and records it; only submission is skipped.
2. The manual sell button always wins, over every armed rule.
3. A stop-loss must never lose a tick to a time-stop.
4. `MAX_DAILY_SPEND_USD` is checked locally, before any call goes out.

## Testing

`pytest -q`. Every test encodes a real mistake — a trailing stop that trailed
from the wrong peak, a zero threshold read as "sell immediately" instead of
"rule off", a failed swap counted as a position. If one fails, a number
somewhere is lying.

- **Read the exit code, not the summary.** Nothing is committed on a piped
  test run: `pytest | tail -1 && git commit` once merged a `main` that could
  not import the runner (`traps/A test run read through a pipe hid six errors`).
- **No test touches `data/`.** `conftest.py` gives every test its own
  database and log; the running bot shares this machine.

## GMGN

`gmgn-cli` is the only interface; the site requires login and cannot be
scraped. `gmgn-cli config --check` exits 0 when the key is configured. Trading
requires the key to have been created with **Enable Trading** on (2FA).
IPv6 is not supported — a 401 with valid credentials usually means that.
