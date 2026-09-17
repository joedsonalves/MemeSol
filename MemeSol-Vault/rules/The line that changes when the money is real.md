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
