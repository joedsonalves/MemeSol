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

## What a live trade sends to GMGN (as built, 2026-09-23)

**Three locks**, all open: `LIVE_TRADING` on in the dashboard,
`MEMESOL_ALLOW_LIVE=1`, and `GMGN_ALLOW_AUTOMATED_TRADES=1` - GMGN's own, set
by the operator in his shell and never by this code (#95). Without the last
one `gmgn-cli swap` stops at an interactive prompt.

A copied buy:

1. safety: Jupiter's token facts, then `gmgn-cli token info` (honeypot, rug ratio)
2. the Solana wallet bound to the key, read once per process (#97 - the key
   binds a wallet per chain, EVM ones first)
3. `gmgn-cli swap --chain sol --from <wallet> --input-token So111…112
   --output-token <mint> --amount <lamports> --slippage <SLIPPAGE_PCT>
   --yes --anti-mev --priority-fee <≥0.00001> --tip-fee <≥0.00001>
   --condition-orders '[{"order_type":"loss_stop","price_scale":"70",…}]'
   --sell-ratio-type hold_amount` - GMGN's safety stop rides along (#98)
4. the order goes into the `orders` book, then `order get` for ~20s; if it
   is not final by then it stays **pending** and the runner re-asks every
   10s - never "failed" for being slow (#96)
5. confirmed → the position, with `gas_usd` and the stop's id

A sell is `--input-token <mint> --output-token So111…112 --percent <1-100>
--yes`, through the same book; selling everything cancels the GMGN stop
(`order strategy cancel`). Once a minute the wallet's real balance is read
off the chain, and anything that left without an order of mine is closed as
`sold_outside`.

## Before the switch goes on - what is still open

- **The wallet has 0 SOL.** The new key (trading enabled, applied
  2026-09-23) binds Solana wallet `HcEd6n…EVQS`; it needs funding.
- **Settings that are fine on paper and not with money**: the daily spend cap
  (0 = off), max open positions (0 = unlimited), every exit rule at 0 (the
  GMGN stop at 70% is the only one on).
- **The slippage tolerance is 30%.** Paper models the pool's impact; live
  would accept a fill up to 30% off.
- **Live sells round to whole percents** (the swap takes no fraction).
- **A swap costs 10 of GMGN's rate budget and the free plan's bucket holds
  5** (#118). GMGN only says the burst is "roughly floor(capacity / weight)",
  which is zero. Whether a swap is accepted on the free plan at all is
  untested - `order quote` has the same weight, needs only the API key, and
  moves no money: try it once before funding the wallet.
- The two weeks of paper in the list above have not happened yet.
