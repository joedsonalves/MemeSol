# ADR 005 — GMGN for judgement, public infrastructure for surveillance

**Status:** accepted · **Date:** 2026-09-22

## Context

GMGN's free plan allows a small hourly budget (`MAX_CALLS_PER_HOUR`, 250 by
default), and every wallet-level read costs one call per target. By the
morning of 2026-09-22 the budget was being spent like this, per hour:

| route | calls | for |
|---|---|---|
| `token info` | 83 | pricing two open positions, one call each per 8s cycle |
| `portfolio holdings` | 45–97 | the dashboard's per-token table |
| `portfolio stats` | 2–14 | P&L, win rate, hold time, tags |

Pricing alone ran past the ceiling, and a single refusal ended the whole
cycle, including the free chain watch
([[../sessions/2026-09-22 - Seven targets become three]]).

Joedson's rule when he saw it: GMGN requests are for what we cannot do any
other way. Memetic had already measured the free alternatives.

## Decision

Surveillance goes to public infrastructure; GMGN keeps only judgement.

| question | source |
|---|---|
| what did the target just do, and what fraction of its holding | Solana RPC (`chain.py`), v1 transactions, 5 per request |
| what is this token worth now | Jupiter price v3 (`prices.py`), 50 mints per call |
| what is SOL worth | Jupiter, cached |
| name, liquidity, freeze authority | Jupiter tokens v2 |
| honeypot flag, rug ratio | **GMGN** `token info` — only after Jupiter clears the token |
| a target's P&L, win rate, hold time, tags | **GMGN** `portfolio stats`, per wallet |
| a target's per-token P&L | **GMGN** `portfolio holdings`, every 10 minutes |
| finding new wallets | **GMGN** (trending, traders, batched profits) |
| submitting an order | **GMGN** `swap` |

## Rules that come with it

- **One ruler per trade.** The feed that prices a position's exits prices its
  entry. A paper fill is taken from Jupiter, and a token Jupiter cannot price
  is not entered. Before switching, both open positions and SOL were checked
  on both feeds: within 0.4% of each other.
- **Absent, never zero.** A mint with no price keeps its last one.
- **One tick is one reading.** A move of 3x or more waits one tick for a
  second reading (`suspect_price`).

## Consequences

At three targets GMGN use fell from ~130 calls an hour to ~30, and the exits
see a new price every cycle instead of every minute.

What was refused: pricing from a mix of feeds with a fallback per token. Two
feeds on one trade book the gap between them as profit; measured on 40
tokens, 14 disagreed by more than 1.5x.
