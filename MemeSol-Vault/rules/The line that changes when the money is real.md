# The line that changes when the money is real

`LIVE_TRADING` is the line. Off, MemeSol is a research tool. On, it spends my
bankroll without asking.

**Everything else runs identically on both sides of that line.** Paper mode is
not a different code path with different rules — it takes every decision, sizes
every ticket, arms every stop and records every one of them. The only thing it
skips is the submission. That is deliberate: a paper mode that behaves
differently teaches me nothing about what live mode will do.

## Before the switch goes on

1. **Two weeks of paper**, with the fill delay and the entry-price gap measured
   against the target's own entries. If its edge does not survive the trip, the
   switch changes nothing worth having.
2. **The key has Enable Trading on.** Created without 2FA, it reads only, and
   the sell button is decoration — see
   [[../decisions/ADR 003 - gmgn-cli is the only door to GMGN]].
3. **`MAX_DAILY_SPEND_USD` is set, and enforced locally** before any call goes
   out. Not as a limit I trust GMGN to apply.
4. **The sell button has been used** in paper mode, and it closed the position
   at once. It is the escape hatch; it has to work before I need it.
5. **Ticket size is a number I chose**, not a leftover default. With $1,000,
   the difference between ten tickets and twenty is the difference between
   friction mattering and friction deciding the result.

## While it is on

- Nothing counts as a position until the order status is `confirmed`. A failed
  or expired swap that gets recorded as a position leaves the exit engine
  guarding something I do not own.
- The dashboard binds to localhost. A trading dashboard on `0.0.0.0` is someone
  else's sell button.
- The private key stays in `~/.config/gmgn/.env`. This repository never reads
  it, never logs it, never puts it in the database.

## What a live trade sends to GMGN (as built, reviewed 2026-09-22)

Both locks must be open: `LIVE_TRADING` on in the dashboard and
`MEMESOL_ALLOW_LIVE=1` in the runner's environment. Then, per copied buy:

1. safety: Jupiter's token facts, then `gmgn-cli token info` (honeypot, rug ratio)
2. `gmgn-cli portfolio info` — the wallet bound to the key (`--from`)
3. `gmgn-cli swap --chain sol --from <wallet> --input-token So111…112
   --output-token <mint> --amount <lamports> --slippage <SLIPPAGE_PCT>
   --anti-mev [--priority-fee <PRIORITY_FEE>]`
4. `gmgn-cli order get --chain sol --order-id <id>` every 3s until
   `confirmed` / `failed` / `expired`, for up to 90s
5. the position is recorded from the report's `output_amount` and `gas_usd`

A sell is the same with `--input-token <mint> --output-token So111…112
--percent <1-100>`; the SOL received is valued with Jupiter's SOL price.

## Found missing in that review — fix before the switch goes on

- **No wallet is bound to the API key**: `portfolio info` answers
  `{"wallets":[]}`. Beyond read-only, there is nothing to trade from.
- **A confirmation that times out or is rate-limited is recorded as a failed
  buy**, though the swap may land seconds later: real tokens in the wallet
  and no position guarding them. A sell that times out leaves the position
  open in the database after the tokens are gone. Needs reconciliation
  against the order (and the wallet) before either is final.
- **Up to ~30 `order get` calls per trade** at one every 3s, against a
  ceiling of 250 an hour.
- **`portfolio info` on every trade** — the bound wallet does not change; it
  can be read once.
- **The slippage tolerance is 30%.** Paper models the pool's impact; live
  would accept a fill up to 30% off.
- **Live sells round to whole percents** (the swap takes no fraction).
- **No safety net while the PC is off.** The runner was down from 05:58 to
  17:25 one day. `gmgn.trailing_condition()` exists to attach GMGN's own
  trailing stop to a buy (`--condition-orders`), and nothing uses it yet.
- **Settings that are fine on paper and not with money**: the daily spend cap
  (0 = off), max open positions (0 = unlimited) and every exit rule at 0.
