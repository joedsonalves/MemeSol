# 2026-09-20 — The first real read of a target

## Where it got to

Phases 0 and 1 are done. The bot reads its target, the dashboard shows
everything, and the exit engine is written and tested. Nothing has traded, on
paper or otherwise — the only thing standing between here and paper trading is
a fresh signal, and every buy the target made was days old by the time the bot
first looked.

Those seven refusals are the system working:

    refused: too_late x7

## What the target turned out to be

`83kvTTxTJN5UDUTE2qutkVNqRmx2qkabNhPx8smLdsbN`, read live:

- **+$89,328 realized over 7 days**, P&L ratio **1.80**, **100% win rate** on 20
  tokens, **987 SOL** still liquid, tagged `arbitrager` and `axiom`.
- **Average holding period: 60 hours.**

That last number changed a setting. This is not a scalper, and a time-stop
measured in minutes would have cut every position long before the target itself
was done. The time-stop ships **off**, and the dashboard shows the average hold
next to each target so the setting is judged against the wallet being copied
rather than against a habit.

It also holds several tokens GMGN flags as honeypots — tokenised stocks like
`PLTR` and `BRK.B`, which are transfer-restricted by design and trip naive
simulators. Worth remembering before treating that flag as proof of anything on
an RWA contract.

## What went wrong, and is now written down

Four traps, all found in one afternoon:

- [[../traps/A successful response that contains 429]] — the worst of them.
- [[../traps/The payload spells event types differently from the docs]]
- [[../traps/A half-sold position shrinks the day's spending]]
- [[../traps/The heartbeat error that would not go away]]

Plus one that never reached the vault because it was fixed in the same hour:
`subprocess` could not find `gmgn-cli` on Windows, because npm installs it as
`gmgn-cli.CMD` and `shell=False` does not consult PATHEXT. Resolved with
`shutil.which`, and deliberately **not** with `shell=True` — that would put
token addresses onto a command line in the one module that also submits trades.

## The key

The API key is **read-only**. Enable Trading needs 2FA bound to a fixed IP,
which is not available yet. Until it is, the sell button and live orders cannot
work — everything else can, and paper mode runs the identical decisions.

## Next

1. **Catch a live signal.** Leave the runner looping and see a trigger fire
   inside the age gate.
2. **Measure the fill delay and the entry-price gap** — the two numbers that
   decide whether the target's edge survives the trip.
3. **Choose the ticket size** from that, instead of leaving the $50 placeholder.
4. Then `follow_exit`, then `proportional` — the fractions are already being
   recorded correctly.
