"""The live settings: everything that governs money, editable while it runs.

Nothing in this project hard-codes a threshold. Every number that decides a
trade is declared here, persisted in sqlite, and editable from the dashboard
with effect on the next cycle - no restart, no edit to the source.

**`0` means the rule is off** for every exit threshold. That convention is not
decoration: the naive reading of a zero is catastrophic in a different way for
each field - a stop-loss at 0% closes every position on its first red tick, a
time-stop at 0 minutes sells everything immediately. Callers must therefore
write `if s.stoploss_pct and ...`, never `if ...`. See the vault note
`rules/Zero means the rule is off` and its trap.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from . import store


@dataclass(frozen=True)
class Field:
    key: str
    group: str
    kind: str          # int / float / bool / text / choice
    default: Any
    label: str
    help: str
    unit: str = ""
    choices: tuple = ()     # for kind="choice": the only accepted values


#: Declaration order is display order in the dashboard.
FIELDS: tuple[Field, ...] = (
    # --- capital ---------------------------------------------------------
    Field("BANKROLL_USD", "Capital", "float", 1000.0, "Bankroll",
          "The whole account. Every size is measured against this.", "$"),
    Field("STAKE_MODE", "Capital", "choice", "fixed", "Stake mode",
          "Which of the two fields below is actually used. This is the "
          "hierarchy: on 'fixed' the Ticket is the stake and Stake percent is "
          "ignored entirely; on 'percent' it is the other way round. The "
          "unused one is not a fallback and is never consulted.",
          choices=("fixed", "percent")),
    Field("TICKET_USD", "Capital", "float", 50.0, "Ticket (fixed mode)",
          "What one copied buy spends while Stake mode is 'fixed'. Set it to 0 "
          "and the stake is zero, so every single buy is refused with "
          "'no_stake' - that is the off switch for copying, not a default. "
          "At a $1,000 bankroll, fewer and bigger tickets beat many small "
          "ones: friction does not scale down.", "$"),
    Field("STAKE_PCT", "Capital", "float", 5.0, "Stake (percent mode)",
          "Share of the bankroll one copied buy spends while Stake mode is "
          "'percent'. Ignored on 'fixed'. This is the setting that compounds: "
          "5% of a bankroll that grows is a stake that grows with it.", "%"),
    Field("STAKE_MAX_USD", "Capital", "float", 0.0, "Stake ceiling",
          "No single stake may exceed this, however large the bankroll grows. "
          "0 = no ceiling.", "$"),
    Field("COMPOUND", "Capital", "bool", True, "Compound",
          "Measure the percentage against the bankroll plus everything realized "
          "since, so wins raise the stake and losses lower it. Off = always "
          "measure against the starting figure."),
    Field("MAX_OPEN_POSITIONS", "Capital", "int", 6, "Max open positions",
          "How many positions may be open at once, across every target. "
          "0 = no limit."),
    Field("MAX_DAILY_SPEND_USD", "Capital", "float", 300.0, "Daily spend cap",
          "A hard brake: the most I may spend opening positions in any rolling "
          "24 hours. It counts what was spent, not what is still held, so "
          "taking profit does not hand the money back. Checked here, before "
          "any call goes out - never left to GMGN to enforce. 0 = no cap.", "$"),
    Field("ROBINHOOD_CASH_PCT", "Capital", "float", 30.0, "Robinhood cash floor",
          "Keep at least this share of the universal bankroll as free cash on "
          "Robinhood Chain, so its targets' buys can be copied. When it runs "
          "short, cash moves over from the chain holding the most. In paper "
          "the move is made, less the bridge fee below; in live it cannot be - "
          "GMGN swaps inside a chain and does not bridge - so the dashboard "
          "says how much ETH to bridge and from where. 0 = off.", "%"),
    Field("BRIDGE_FEE_PCT", "Capital", "float", 0.5, "Bridge fee",
          "What moving cash between chains costs, as a share of what is moved "
          "- charged on every paper conversion, so the paper account pays the "
          "friction a real bridge would. Relay and Across charge well under "
          "this on a quiet day.", "%"),

    # --- entry -----------------------------------------------------------
    Field("MAX_SIGNAL_AGE_SEC", "Entry", "int", 120, "Max signal age",
          "Drop a trigger older than this instead of chasing it. Copying late "
          "is worse than not copying. 0 = never drop.", "s"),
    Field("MIN_TARGET_BUY_USD", "Entry", "float", 150.0, "Min conviction",
          "Only copy a buy where the target itself spent at least this much. A "
          "wallet putting $20 into something is not telling me the same thing "
          "as one putting $2,000 in. 0 = copy every size.", "$"),
    Field("COPY_SCALE_INS", "Entry", "bool", False, "Enter on a scale-in",
          "Open a position when the target adds to a token it ALREADY held, "
          "not only when it opens a new one. Off = new positions only, which "
          "is what the mirror modes promise: a target topping up something it "
          "bought days ago is managing an old trade, and most of its position "
          "sits at a price I will never get. Positions I already hold follow "
          "its scale-ins through proportional mode either way."),
    Field("MIN_LIQUIDITY_USD", "Entry", "float", 5000.0, "Min liquidity",
          "Refuse a token thinner than this - I have to be able to sell it "
          "again. 0 = no floor.", "$"),
    Field("MAX_RUG_RATIO", "Entry", "float", 0.5, "Max rug ratio",
          "GMGN's rug ratio ceiling. 0 = do not check."),
    Field("MAX_TAX_PCT", "Entry", "float", 10.0, "Max token tax",
          "Refuse an EVM token - Robinhood Chain - whose buy or sell tax is "
          "above this. A token that keeps 10% of every sale eats a 10% gain "
          "before it starts; Solana has no such thing. 0 = do not check.", "%"),
    Field("SLIPPAGE_PCT", "Entry", "int", 30, "Slippage",
          "Price tolerance on a swap, 0-100.", "%"),
    Field("ANTI_MEV", "Entry", "bool", True, "Anti-MEV",
          "Route through protected channels. Recommended on."),

    # --- exit ------------------------------------------------------------
    Field("STOPWIN_PCT", "Exit", "float", 100.0, "Stop-win",
          "Unrealized gain, as a percentage of entry cost, that ARMS the "
          "trailing stop. It does not sell. 0 = off.", "%"),
    Field("STOPWIN_USD", "Exit", "float", 0.0, "Stop-win (absolute)",
          "Same trigger expressed in dollars of gain. Whichever of the two "
          "hits first arms the trail. 0 = off.", "$"),
    Field("TRAILING_PCT", "Exit", "float", 30.0, "Trailing stop",
          "Once armed, sell when the price falls this far below its peak. "
          "Wide on purpose - 10% is noise on a memecoin. 0 = off.", "%"),
    Field("STOPLOSS_PCT", "Exit", "float", 35.0, "Stop-loss",
          "Sell at this unrealized loss, as a percentage of entry cost. "
          "0 = off.", "%"),
    Field("BIG_BAG_EXIT_PCT", "Exit", "float", 5.0, "All out when its bag is big",
          "When what the target still holds in a token is worth more than "
          "this share of the token's liquidity, its FIRST sell closes my whole "
          "position - even if it sells only 10%. A bag that size moves the "
          "price on its own: Found 3idd holds about $1,460 of avatar against "
          "$17,400 of liquidity, so its sell alone drops the price around 17%, "
          "and a copy that follows it sells into that drop. Applies to "
          "proportional and follow_exit, the modes that copy its sells. "
          "0 = off.", "%"),
    Field("UNSEEN_EXIT_CHECK_MIN", "Exit", "float", 5.0, "Check the target still holds",
          "Every this many minutes, read off the chain whether each target still "
          "holds the tokens I copied from it. When it no longer does and I never "
          "saw it sell - a swap the reader cannot parse, a gap in the reading, a "
          "bag moved to another wallet - my position follows it out, once a "
          "second reading a minute later agrees. Proportional and follow_exit "
          "only, the modes that copy its exits. The chain read is free; no GMGN "
          "call. 0 = off.", "min"),
    Field("NET_STOPLOSS_PCT", "Exit", "float", 70.0, "GMGN safety stop",
          "A stop-loss that GMGN holds on its own servers for every live buy, so "
          "it still acts when this PC is off - the runner once was, for eleven "
          "hours. Sells everything if the price falls this far below entry. "
          "Deep on purpose: it is a disaster brake, not an exit strategy, and a "
          "tight one would cut the runners this bot is hunting. When the bot "
          "sells everything itself, it cancels this order. Live only. 0 = off.",
          "%"),
    Field("TIMESTOP_MIN", "Exit", "float", 0.0, "Time-stop",
          "Sell after this many minutes regardless of price. 0 = off.", "min"),

    # --- finding new targets ---------------------------------------------
    Field("FIND_PERIOD", "Find", "choice", "7d", "Measured over",
          "The window the finder judges a candidate on. 7d rewards wallets hot "
          "right now; 30d rewards ones that have kept it up.",
          choices=("1d", "7d", "30d", "all")),
    Field("FIND_TRENDING_TOKENS", "Find", "int", 30, "Trending tokens to mine",
          "The deepest source of candidates: for each trending token, the "
          "wallets that made the most money on it. Costs one call per token, "
          "so this is the setting that decides how long a sweep takes. "
          "0 = skip this source and use the trade streams only."),
    Field("FIND_BACKGROUND", "Find", "bool", True, "Mine in the background",
          "Keep working the queue a little each cycle instead of only when I "
          "press the button. This is how the candidate list fills up: slowly, "
          "without ever bursting into a rate limit."),
    Field("FIND_INTERVAL_SEC", "Find", "int", 180, "Find every",
          "How often the background finder is allowed to do anything at all. "
          "This is the setting that makes it slow: the cycle runs every few "
          "seconds, so bounding the finder per cycle is not a rate limit - "
          "two calls per cycle at an eight-second cycle is 900 calls an hour.", "s"),
    Field("FIND_CALLS_PER_CYCLE", "Find", "int", 2, "Find calls per turn",
          "How many calls the finder may spend each time its interval comes "
          "round. Low on purpose - copying a trade is always more urgent than "
          "finding a new wallet to copy."),
    Field("FIND_TRADERS_PER_TOKEN", "Find", "int", 50, "Traders per token",
          "How deep to read each token's profit ranking. Free, in call terms - "
          "one call returns up to 100 either way."),
    Field("FIND_MOONSHOT_X", "Find", "float", 10.0, "A moonshot is",
          "The multiple that counts as a big shot. 10 = a token that returned "
          "ten times what it cost. A wallet that buys at a $20k market cap and "
          "sells at $2m did 100x - a 9,900% return on that one token.", "x"),
    Field("FIND_MIN_BEST_MULTIPLE", "Find", "float", 0.0, "Min best multiple",
          "Require the wallet to have landed at least one token at this "
          "multiple. This is the gate that finds big-shot hunters rather than "
          "scalpers: blended ROI hides them, because one 100x alongside fifty "
          "small losses averages down to nothing. 0 = do not require one.", "x"),
    Field("FIND_MIN_HOLD_HOURS", "Find", "float", 0.0, "Min average hold",
          "Filter out wallets that are in and out within minutes. A big-shot "
          "hunter holds; a scalper does not. 0 = any holding period.", "h"),
    Field("FIND_RANK_BY", "Find", "choice", "realized", "Rank the shortlist by",
          "realized = most money made. roi = best return on cost. "
          "best_multiple = biggest single-token result. moonshots = most "
          "tokens above the moonshot bar. The last two are the ones that "
          "surface big-shot hunters.",
          choices=("realized", "roi", "best_multiple", "moonshots")),
    Field("FIND_MIN_REALIZED_USD", "Find", "float", 5000.0, "Min realised profit",
          "Money actually taken off the table in the period, not paper gains. "
          "0 = no floor.", "$"),
    Field("FIND_MIN_ROI", "Find", "float", 0.25, "Min return on cost",
          "Realised profit divided by what was spent to make it. 0.25 = +25%. "
          "A wallet can make five figures and still be barely profitable if it "
          "turned over millions to do it. 0 = no floor."),
    Field("FIND_MIN_SELLS", "Find", "int", 5, "Min sells",
          "A wallet that has never sold has never proven anything - its profit "
          "is a price, not a result. 0 = no floor."),
    Field("FIND_MAX_BUYS", "Find", "int", 800, "Max buys",
          "Above this the wallet is trading faster than I can copy; my fills "
          "would never land where its did. 0 = no ceiling."),

    # --- chains (ADR 006) ------------------------------------------------
    Field("CHAIN_SOL", "Chains", "bool", True, "Solana",
          "Copy Solana targets. Off = no new entries on Solana; positions "
          "already open keep following their targets out, the way a paused "
          "target's do."),
    Field("CHAIN_ROBINHOOD", "Chains", "bool", True, "Robinhood Chain",
          "Copy Robinhood Chain targets - paid in ETH, which has to be on "
          "Robinhood Chain; SOL cannot pay there. Off = no new entries on "
          "Robinhood; positions already open keep following their targets."),
    Field("ROBINHOOD_RPC_URL", "Chains", "text", "", "Robinhood RPC",
          "Empty uses Robinhood's public endpoint, "
          "https://rpc.mainnet.chain.robinhood.com, which is rate-limited. "
          "Alchemy and others run production ones."),
    Field("MIN_TRADE_ETH", "Chains", "float", 0.001, "Min ETH for a trade",
          "On Robinhood, the smallest ETH or WETH leg that counts as paying "
          "for a trade. Below it, a token that arrived is an airdrop, not a "
          "buy - the chain is full of them.", "ETH"),

    # --- execution -------------------------------------------------------
    Field("LIVE_TRADING", "Execution", "bool", False, "Live trading",
          "Off = paper. Every decision still runs and is recorded; only the "
          "submission is skipped. Also needs MEMESOL_ALLOW_LIVE=1."),
    Field("MAX_CALLS_PER_HOUR", "Execution", "int", 250, "Hourly call ceiling",
          "A hard cap on GMGN calls per hour, independent of the per-second "
          "budget. The per-second bucket cannot stop a loop that runs every "
          "eight seconds from making 900 calls an hour - it says yes to each "
          "one, correctly. This is what counts the hours. 0 = no ceiling.", "/h"),
    Field("GMGN_PLAN", "Execution", "text", "free", "GMGN plan",
          "free / plus / pro. Sets the local rate budget, which refuses a call "
          "before GMGN does - their refusal is a five-minute ban."),
    Field("WATCH_CHAIN", "Execution", "bool", True, "Watch the chain directly",
          "Read what targets do from a Solana RPC instead of polling GMGN for "
          "it. This is what makes several targets possible: GMGN costs 180 "
          "calls an hour per wallet, the chain costs one free call per wallet "
          "per poll. It also gives the exact fraction of a position sold, and "
          "never shows an airdrop as a trade."),
    Field("RPC_URL", "Execution", "text", "", "Solana RPC",
          "Empty uses Solana's public endpoint, which needs no key and is "
          "fine for a few wallets. Point it at a Helius, QuickNode or Triton "
          "endpoint to poll harder without being throttled."),
    Field("MIN_TRADE_SOL", "Execution", "float", 0.005, "Min SOL for a trade",
          "A swap moves SOL. Below this, whatever the chain shows was a reward "
          "claim, a staking receipt or a transfer the wallet signed - not a "
          "position to mirror. The first live sweep found four of these.", "SOL"),
    Field("SOL_PRICE_TTL_SEC", "Execution", "int", 300, "SOL price cache",
          "The chain says how much SOL moved, not how many dollars. One "
          "cached Jupiter price turns one into the other - this is how long "
          "that price is trusted for.", "s"),
    Field("AUTO_PACE", "Execution", "bool", True, "Fit the hourly ceiling",
          "Stretch the polling intervals automatically so that however many "
          "targets are being followed, the calls stay inside the hourly "
          "ceiling. Off = use the intervals below exactly as written, and "
          "accept the bans if there are too many targets for them."),
    Field("POLL_SEC", "Execution", "int", 20, "Activity poll interval",
          "How often a target's transactions are re-read. This is the one that "
          "decides how late I am to a trade.", "s"),
    Field("HOLDINGS_POLL_SEC", "Execution", "int", 600, "Holdings interval",
          "How often a target's positions are re-read from GMGN, for the P&L "
          "per token on the dashboard. With the chain watching, no copy "
          "decision reads it - the chain gives every balance exactly, at the "
          "moment of the trade - so it only needs to be fresh enough to look "
          "at. Every read is one GMGN call per target and fifty rows.", "s"),
    Field("STATS_POLL_SEC", "Execution", "int", 900, "Stats interval",
          "How often a target's profitability is re-read. It moves over days, "
          "not seconds, and it is the most expensive call I make.", "s"),
    Field("PRICE_POLL_SEC", "Execution", "int", 8, "Position price interval",
          "How often open positions are re-priced. An exit that is late costs "
          "more than a trigger that is late. One free Jupiter call prices up "
          "to fifty positions, so this costs no GMGN calls at all.", "s"),
    Field("FEE_PCT", "Execution", "float", 1.0, "Fee per swap",
          "What one swap costs beyond the price: GMGN's service fee, the "
          "priority fee and the anti-MEV tip, as a share of the swap. Charged "
          "on every paper buy and every paper sell, and shown as Fees paid. "
          "A live trade records what its order report says instead. At a $50 "
          "ticket friction does not scale down, which is why this is never "
          "0 by default.", "%"),
    Field("PRIORITY_FEE", "Execution", "float", 0.0, "Priority fee",
          "Extra SOL paid for inclusion. 0 = let GMGN decide - except on a buy "
          "that carries the GMGN safety stop, where GMGN requires at least "
          "0.00001.", "SOL"),
    Field("TIP_FEE", "Execution", "float", 0.00001, "Tip fee",
          "SOL tip for the block builder. GMGN requires at least 0.00001 on a "
          "buy that carries the GMGN safety stop.", "SOL"),
)

BY_KEY = {f.key: f for f in FIELDS}
GROUPS = tuple(dict.fromkeys(f.group for f in FIELDS))


def _cast(field: Field, raw: Any) -> Any:
    if field.kind == "choice":
        value = str(raw).strip().lower()
        return value if value in field.choices else field.default
    try:
        if field.kind == "int":
            return int(float(raw))
        if field.kind == "float":
            return float(raw)
        if field.kind == "bool":
            return str(raw).strip().lower() in ("1", "true", "on", "yes")
        return str(raw)
    except (TypeError, ValueError):
        return field.default


class Settings:
    """A snapshot of the settings, read once per cycle.

    Read once and passed down rather than queried per decision, so that every
    rule inside a single cycle judges a position against the same numbers. A
    setting changed halfway through a cycle takes effect on the next one.
    """

    def __init__(self, values: dict[str, Any]) -> None:
        self._values = values

    def __getattr__(self, name: str) -> Any:
        key = name.upper()
        if key in self._values:
            return self._values[key]
        raise AttributeError(name)

    def __getitem__(self, key: str) -> Any:
        return self._values[key.upper()]

    def as_dict(self) -> dict[str, Any]:
        return dict(self._values)

    # Convenience for the rules that read as a pair.
    @property
    def stopwin_enabled(self) -> bool:
        return bool(self._values["STOPWIN_PCT"] or self._values["STOPWIN_USD"])


def load(conn: sqlite3.Connection) -> Settings:
    stored = {r["key"]: r["value"] for r in store.rows(conn, "SELECT key, value FROM settings")}
    values: dict[str, Any] = {}
    for field in FIELDS:
        values[field.key] = _cast(field, stored[field.key]) if field.key in stored else field.default
    return Settings(values)


def save(conn: sqlite3.Connection, updates: dict[str, Any]) -> list[str]:
    """Persist the settings that are known and changed. Returns what changed."""
    changed: list[str] = []
    current = load(conn)
    for key, raw in updates.items():
        key = key.upper()
        field = BY_KEY.get(key)
        if field is None:
            continue
        value = _cast(field, raw)
        if value == current[key]:
            continue
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
        changed.append(key)
    return changed


def reset(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM settings")


def describe() -> list[dict]:
    """The field declarations, for the dashboard to render a form from."""
    return [
        {
            "key": f.key, "group": f.group, "kind": f.kind, "default": f.default,
            "label": f.label, "help": f.help, "unit": f.unit,
            "choices": list(f.choices),
            "off_at_zero": f.group == "Exit" and f.kind in ("int", "float"),
        }
        for f in FIELDS
    ]
