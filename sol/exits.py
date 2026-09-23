"""The exit engine: one pure decision per position, per tick.

`decide()` takes a marked position and a settings snapshot and returns what
should happen. It touches nothing - no database, no network, no clock beyond
the one handed to it - so every rule in here is testable with a dictionary,
and the traps that cost money elsewhere are cheap to encode as tests.

**The shape of the rules**

    open ──stop-win reached──▶ trailing ──price falls TRAILING_PCT from peak──▶ sold
      │                           │
      └──stop-loss / time-stop────┴──▶ sold

The stop-win does not sell (ADR 002). It marks the moment the trade became a
winner and hands the position to the trailing stop, which keeps the upside open
and puts a floor under the profit.

**Precedence**, when more than one rule fires on the same tick:

    manual > stop_loss > trailing > time_stop

Manual is not decided here - it is a command, and it is executed before this
engine runs at all. A stop-loss must never lose a tick to a time-stop: both
sell, but the stop-loss means the position is falling and the time-stop only
means it is old.

**Zero means off.** Every threshold is guarded by `if value and ...`. The naive
reading of each zero is catastrophic in its own way: a stop-loss at 0% closes
every position on its first red tick, a time-stop at 0 minutes sells everything
immediately, and a trailing stop at 0% sells on any fall below the peak, which
is every tick. See the vault trap.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

HOLD = "hold"
ARM = "arm"
PEAK = "peak"
SELL = "sell"


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str = ""
    detail: str = ""
    price: float = 0.0

    def __bool__(self) -> bool:
        return self.action != HOLD


def stopwin_reached(position: dict, s: Any) -> tuple[bool, str]:
    """Has the stop-win fired? Percentage or absolute, whichever comes first."""
    if s.stopwin_pct and position["pnl_pct"] >= s.stopwin_pct:
        return True, f"+{position['pnl_pct']:.1f}% >= stop-win {s.stopwin_pct:g}%"
    if s.stopwin_usd and position["pnl_usd"] >= s.stopwin_usd:
        return True, f"+${position['pnl_usd']:.2f} >= stop-win ${s.stopwin_usd:g}"
    return False, ""


def bag_note(s: Any, mode: str, bag_pct: float | None) -> str:
    """The big-bag rule, in words, when it is armed on a position; else empty."""
    if not (s.big_bag_exit_pct and mode in ("proportional", "follow_exit")):
        return ""
    if bag_pct is None or bag_pct <= s.big_bag_exit_pct:
        return ""
    return (f"its bag is {bag_pct:.0f}% of the liquidity - "
            f"all out on its first sell")


def watching(position: dict, s: Any, mode: str = "", source: str = "",
             bag_pct: float | None = None, paused: bool = False) -> str:
    """What will take this position out, in words, for the dashboard.

    The line under every open position used to be "waiting for the stop-win"
    whatever was true: with the stop-win at 0 and the target copied in
    `proportional`, nothing was waiting for a stop-win at all - the position
    leaves when the target sells. A label that names a rule which is off is
    how I end up trusting a guard that does not exist.

    `mode` is the source target's mirror mode, empty when that target is no
    longer followed - in which case its sells are no longer being copied
    either, and that is worth saying.
    """
    who = source or "the target"
    parts: list[str] = []
    if position.get("state") == "open":
        if s.stopwin_pct:
            parts.append(f"stop-win at +{s.stopwin_pct:g}%")
        if s.stopwin_usd:
            parts.append(f"stop-win at +${s.stopwin_usd:g}")
    if s.stoploss_pct:
        parts.append(f"stop-loss at -{abs(s.stoploss_pct):g}%")
    note = bag_note(s, mode, bag_pct)
    if note:
        parts.append(note)
    held = " (paused - no new entries)" if paused else ""
    if mode == "proportional":
        parts.insert(0, f"copying {who}'s sells{held}")
    elif mode == "follow_exit":
        parts.insert(0, f"leaves when {who} leaves{held}")
    elif not mode and position.get("source_address"):
        parts.insert(0, f"{who} is no longer followed - its sells are not copied")
    if not parts:
        return "no exit rule is on - only the sell button closes this"
    return " · ".join(parts)


def decide(position: dict, s: Any) -> Decision:
    """What should happen to this position right now.

    `position` is a row passed through `positions.mark()`, so it carries
    `price_now`, `pnl_pct`, `pnl_usd`, `peak_drawdown_pct` and `age_sec`.
    """
    price = position["price_now"]
    if not price:
        # No usable price this tick. Holding is the only honest answer: a
        # missing price is not a fall, and treating it as one would sell the
        # whole book on a bad API response.
        return Decision(HOLD, "no_price", "no usable price this tick")

    # 1. Stop-loss. First, always - it is the only rule that means the position
    #    is actively going wrong.
    if s.stoploss_pct and position["pnl_pct"] <= -abs(s.stoploss_pct):
        return Decision(SELL, "stop_loss",
                        f"{position['pnl_pct']:.1f}% <= -{abs(s.stoploss_pct):g}%", price)

    # 2. Trailing, once armed.
    if position["state"] == "trailing":
        peak = position["peak_price"] or price
        if price > peak:
            return Decision(PEAK, "new_peak", f"new high {price:.8g}", price)
        if s.trailing_pct and position["peak_drawdown_pct"] >= s.trailing_pct:
            return Decision(
                SELL, "trailing",
                f"-{position['peak_drawdown_pct']:.1f}% from peak {peak:.8g} "
                f"(trail {s.trailing_pct:g}%)", price)

    # 3. The stop-win, which arms the trail instead of selling.
    elif position["state"] == "open":
        reached, why = stopwin_reached(position, s)
        if reached:
            if s.trailing_pct:
                return Decision(ARM, "stop_win", why, price)
            # Trailing switched off: with nothing to hand the position to, the
            # stop-win has to be an exit or it would mean nothing at all.
            return Decision(SELL, "stop_win", f"{why}; trailing is off", price)

    # 4. Time-stop, last. It only means the position is old.
    if s.timestop_min and position["age_sec"] >= s.timestop_min * 60:
        return Decision(SELL, "time_stop",
                        f"open {position['age_sec'] / 60:.1f}min >= "
                        f"{s.timestop_min:g}min", price)

    return Decision(HOLD)


def describe(s: Any) -> list[dict]:
    """How the rules currently stand, for the dashboard to render honestly.

    A disabled rule is shown as off rather than as `0`, because a zero on a
    screen invites exactly the misreading this whole convention exists to
    prevent.
    """
    rows = [
        {"rule": "Stop-win", "on": bool(s.stopwin_pct or s.stopwin_usd),
         "value": (f"+{s.stopwin_pct:g}%" if s.stopwin_pct else "")
                  + (" or " if s.stopwin_pct and s.stopwin_usd else "")
                  + (f"+${s.stopwin_usd:g}" if s.stopwin_usd else ""),
         "note": "arms the trailing stop, does not sell"},
        {"rule": "Trailing stop", "on": bool(s.trailing_pct),
         "value": f"{s.trailing_pct:g}% from peak",
         "note": "active only once the stop-win has armed it"},
        {"rule": "Stop-loss", "on": bool(s.stoploss_pct),
         "value": f"-{abs(s.stoploss_pct):g}%",
         "note": "checked before every other rule"},
        {"rule": "Time-stop", "on": bool(s.timestop_min),
         "value": f"{s.timestop_min:g} min",
         "note": "checked last; being old is the weakest reason to sell"},
        # The two rules added later were in Settings but not here, and this
        # table is where anyone looks first for what can sell a position.
        {"rule": "All out when its bag is big", "on": bool(s.big_bag_exit_pct),
         "value": f"bag > {s.big_bag_exit_pct:g}% of liquidity",
         "note": "the target's first sell closes everything (proportional, follow_exit)"},
        {"rule": "Check the target still holds", "on": bool(s.unseen_exit_check_min),
         "value": f"every {s.unseen_exit_check_min:g} min",
         "note": "out when the target left without a sell I saw (proportional, follow_exit)"},
        {"rule": "GMGN safety stop", "on": bool(s.net_stoploss_pct),
         "value": f"-{abs(s.net_stoploss_pct):g}%",
         "note": "held by GMGN, acts even with this PC off; live trades only"},
    ]
    for row in rows:
        if not row["on"]:
            row["value"] = "off"
    return rows


#: Modes where the target decides the exits, so my own rules being off is a
#: choice rather than an oversight.
MIMETIC_MODES = ("follow_exit", "proportional")


def warnings(s: Any, targets: Any = ()) -> list[str]:
    """Settings that are on but cannot do anything, in plain language.

    A rule that silently never runs is worse than one that is off, because the
    screen says it is protecting me. The first of these is the trap I set for
    myself: the trailing stop is armed *by* the stop-win, so a trail set
    without a stop-win never arms and never sells.

    `targets` matters for the second one. "Nothing will ever sell" is only a
    problem where *nothing else* is deciding the exits - on a mimetic target
    the wallet is, and warning about it there is noise I would learn to ignore,
    which is how a warning system stops working.
    """
    found: list[str] = []

    if s.trailing_pct and not (s.stopwin_pct or s.stopwin_usd):
        found.append(
            f"The trailing stop is set to {s.trailing_pct:g}% but it can never "
            "arm: the stop-win is what arms it, and the stop-win is off. Right "
            "now nothing will trail. Set a stop-win to switch the trail on, or "
            "set the trailing stop to 0 so the screen stops implying it is "
            "protecting the position."
        )

    if not any((s.stopwin_pct, s.stopwin_usd, s.stoploss_pct, s.timestop_min)):
        stranded = [t for t in (targets or [])
                    if t.get("active") and t.get("mirror_mode") not in MIMETIC_MODES]
        if stranded:
            names = ", ".join(t.get("label") or t["address"][:6] for t in stranded)
            found.append(
                "Every exit rule is off, and "
                f"{names} {'is' if len(stranded) == 1 else 'are'} on newest_buy - "
                "which copies the entry and then leaves the exit entirely to me. "
                "Nothing will ever sell those positions on its own; the sell "
                f"button is the only way out. Either switch "
                f"{'that target' if len(stranded) == 1 else 'those targets'} to "
                "follow_exit or proportional, or set an exit rule."
            )

    if s.stoploss_pct and s.timestop_min and s.timestop_min < 1:
        found.append(
            f"The time-stop is {s.timestop_min:g} minutes, which will close "
            "positions before the stop-loss has a chance to matter."
        )

    return found
