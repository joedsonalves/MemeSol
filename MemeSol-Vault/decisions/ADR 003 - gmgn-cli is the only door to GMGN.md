# ADR 003 — `gmgn-cli` is the only door to GMGN

**Status:** accepted · **Date:** 2026-09-17

## Context

MemeSol needs four things from GMGN: what a target holds, what it just did, how
profitable it is, and the ability to buy and sell. The website shows all of it,
and none of it is reachable without a login — the pages render behind a session
and return no structured data to a fetch.

GMGN's OpenAPI is reachable, but it is signed: requests are authenticated with
an Ed25519 key pair whose public half is registered when the API key is created.

## Decision

Every call goes through **`gmgn-cli`**, shelled out from `sol/gmgn.py`, and
nothing else in the codebase talks to GMGN.

- Setup is `gmgn-cli config`, which prints a link carrying the generated public
  key; the key is created at `https://gmgn.ai/ai?chain=sol&tab=api_management`
  and applied with `gmgn-cli config --apply <KEY>`.
- **Enable Trading must be on** (it asks for 2FA) or the key can only read, and
  the sell button is decoration.
- Credentials live in `~/.config/gmgn/.env`. The private key never leaves the
  machine — the CLI signs locally and sends only the signature. This repository
  never reads it.

## What was refused

- **Scraping gmgn.ai.** Login-walled, and a layout change breaks the bot
  silently at the worst possible moment.
- **Re-implementing the signing in Python.** It would put the private key in
  this process, in tracebacks, and eventually in a log line.

## Consequences

- One wrapper module owns subprocess handling, JSON parsing, typed errors and
  rate-limit backoff. An empty result is an error, never a zero — a wallet that
  "holds nothing" because a call failed would show as a target that stopped
  trading.
- Rate limits are a plan-based leaky bucket (Free 5/5, Plus 20/20, Pro 50/50).
  The polling cadence is therefore a setting, not a constant.
- On 429, read `X-RateLimit-Reset` and wait. Retrying extends the ban by five
  seconds a time, up to five minutes.
- **IPv6 is not supported.** A 401 or 403 with valid credentials is usually
  traffic leaving over IPv6, not a bad key.
