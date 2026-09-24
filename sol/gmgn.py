"""The only place that talks to GMGN.

Everything goes through the `gmgn-cli` binary (ADR 003): the website is
login-walled, and re-implementing the request signing in Python would put my
private key in this process and eventually in a traceback. The CLI signs
locally and sends only the signature.

Two rules this module exists to enforce:

1. **An empty result is never a zero.** A call that failed raises. A target
   whose holdings could not be read is not a target holding nothing, and
   letting those two look alike is how the bot decides a wallet went quiet.
2. **429 is waited out, not retried.** GMGN's limiter extends the ban by five
   seconds for every request sent during a cooldown, up to five minutes. The
   cheapest response is to stop.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from functools import lru_cache
from typing import Any

from . import budget, config, store
from .errors import BadResponse, CliFailed, MemeSolError, NotConfigured, RateLimited

#: Copied from GMGN's chain-currency table, never from memory: the last digit
#: of the SOL mint is the difference between a swap and `no route`.
SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
SOL_DECIMALS = 9

#: Set by a 429 - no call is attempted before this moment.
_cooldown_until: float = 0.0


@lru_cache(maxsize=4)
def _resolve(name: str) -> str:
    """Find the executable, including the shims npm writes on Windows.

    `npm install -g` does not put `gmgn-cli` on Windows - it puts
    `gmgn-cli.cmd`, and `subprocess` with `shell=False` will not find that by
    the bare name. Resolving it here, once, is the alternative to `shell=True`,
    which would put a user-supplied token address through a command line.
    """
    found = shutil.which(name)
    if found:
        return found
    for suffix in (".cmd", ".exe", ".bat", ".ps1"):
        found = shutil.which(name + suffix)
        if found:
            return found
    return name


def cooldown_remaining() -> int:
    """Seconds left before it is safe to call - across every process.

    The in-memory value alone was not enough. GMGN bans an **IP**, and the
    runner, the dashboard and anything I run by hand all share one. A process
    that correctly backed off could not tell the others, so they kept calling
    and extended the ban - which is why one day's log showed 36 bans that were
    really seven episodes.
    """
    local = max(0, int(_cooldown_until - time.time()))
    return max(local, store.shared_cooldown())


#: The CLI's own failure line, e.g. `failed: HTTP 429 code=429
#: error=RATE_LIMIT_BANNED`. Matched narrowly on purpose.
_RATE_LIMITED = re.compile(r"HTTP 429|code=429|RATE_LIMIT_[A-Z]+|\"code\"\s*:\s*429")


def _looks_rate_limited(blob: str) -> bool:
    return bool(_RATE_LIMITED.search(blob))


def _note_rate_limit(payload: str) -> RateLimited:
    global _cooldown_until
    reset_at = None
    match = re.search(r'"reset_at"\s*:\s*(\d+)', payload)
    if match:
        reset_at = int(match.group(1))
        _cooldown_until = float(reset_at)
    else:
        _cooldown_until = time.time() + 60
    store.note_cooldown(_cooldown_until, "gmgn")
    return RateLimited(payload.strip()[:300] or "rate limited", reset_at)


def _extract_json(text: str | None) -> Any:
    """Parse the CLI's stdout.

    `--raw` prints JSON, but a stray banner line has to be survivable - the
    alternative is a cycle dying because of a version notice.

    `text` is typed optional because it has arrived as `None` in practice: a
    process that exits 0 having written nothing. That used to surface as an
    `AttributeError` from inside the client, which is both useless to read and
    not something callers catch - they catch `MemeSolError`. An empty reply is
    a failed call, and it now says so in the one vocabulary everything here
    already speaks.
    """
    text = (text or "").strip()
    if not text:
        raise BadResponse("gmgn-cli returned nothing - exited cleanly with no output")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start = min((i for i in (text.find("{"), text.find("[")) if i != -1), default=-1)
    if start == -1:
        raise BadResponse(f"no JSON in output: {text[:200]}")
    decoder = json.JSONDecoder()
    try:
        value, _ = decoder.raw_decode(text[start:])
        return value
    except json.JSONDecodeError as exc:
        raise BadResponse(f"unparseable output: {text[:200]}") from exc


def run(*args: str, timeout: int = 60) -> Any:
    """Run `gmgn-cli` with `--raw` and return the parsed payload."""
    remaining = cooldown_remaining()
    if remaining:
        raise RateLimited(f"in cooldown for another {remaining}s", int(_cooldown_until))

    # Pay locally before asking. Being refused here costs a delay; being
    # refused by GMGN costs a five-minute ban that every retry extends.
    if not budget.take(args):
        raise RateLimited("local rate budget is empty - skipping rather than risking a ban")

    route = " ".join(args[:2])
    weight = budget.weight_of(args)
    command = [_resolve(config.GMGN_CLI), *args, "--raw"]
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, shell=False,
            # UTF-8 explicitly, because `text=True` alone decodes with the
            # console locale - cp1252 on this machine - and memecoin tickers are
            # full of emoji and CJK. One such token anywhere in a response and
            # the whole call died with a UnicodeDecodeError from inside the
            # standard library, which no caller was catching.
            encoding="utf-8", errors="replace",
        )
    except FileNotFoundError as exc:
        raise NotConfigured(
            "gmgn-cli is not on PATH - install it with `npm install -g gmgn-cli`"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise CliFailed(" ".join(args), -1, f"timed out after {timeout}s") from exc

    # Only a *failed* run is inspected for a rate limit. Scanning a successful
    # payload for "429" matches base58 addresses, transaction hashes and plain
    # numbers - it read a perfectly good page of activity as a ban once already.
    blob = f"{done.stdout}\n{done.stderr}"
    if done.returncode != 0:
        if _looks_rate_limited(blob):
            store.record_call(route, weight, "rate_limited")
            raise _note_rate_limit(blob)
        store.record_call(route, weight, "failed")
        if "401" in blob or "403" in blob:
            raise NotConfigured(
                "GMGN refused the credentials. Check `gmgn-cli config --check`, "
                "and check that traffic is not leaving over IPv6 - that is the "
                "usual cause of a 401 with a valid key."
            )
        raise CliFailed(" ".join(args), done.returncode, done.stderr or done.stdout)

    store.record_call(route, weight, "ok")
    payload = _extract_json(done.stdout)
    if isinstance(payload, dict):
        code = payload.get("code")
        if code not in (None, 0, 200):
            message = str(payload.get("message") or payload.get("error") or payload)
            if code == 429 or _looks_rate_limited(message):
                raise _note_rate_limit(json.dumps(payload))
            raise BadResponse(f"gmgn-cli {' '.join(args)}: {message[:300]}")
        if "data" in payload and isinstance(payload["data"], (dict, list)):
            return payload["data"]
    return payload


def is_configured() -> bool:
    """`config --check` exits 0 once an API key has been applied."""
    try:
        done = subprocess.run(
            [_resolve(config.GMGN_CLI), "config", "--check"],
            capture_output=True, text=True, timeout=20, shell=False,
            encoding="utf-8", errors="replace",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


# --- reading a target ----------------------------------------------------

def holdings(wallet: str, limit: int = 50, cursor: str = "",
             include_closed: bool = True, chain: str = "") -> dict:
    """What the wallet holds, with quantities and per-token trade counts.

    The response key is `list`, not `holdings` - and in activity it is
    `activities`, not `list`. Getting those two backwards produces an empty
    read that looks exactly like an idle wallet.

    `include_closed` asks for positions the wallet has fully exited, which come
    back with a balance of zero. They are not dead weight: a zero is the known
    end point the transaction walk needs to reconstruct what fraction each sell
    represented. Without them, the only positions with no fractions are exactly
    the ones that were sold - which is the data proportional mirroring is for.
    """
    # `chain`: a wallet in the finder's bank can trade on another chain
    # than the one this bot copies, and it is profiled on its own.
    args = ["portfolio", "holdings", "--chain", chain or config.CHAIN, "--wallet", wallet,
            "--limit", str(limit), "--order-by", "last_active_timestamp",
            "--direction", "desc",
            "--hide-closed", "false" if include_closed else "true"]
    if cursor:
        args += ["--cursor", cursor]
    payload = run(*args)
    if not isinstance(payload, dict):
        raise BadResponse("holdings: expected an object")
    return {"list": payload.get("list") or [], "next": payload.get("next") or ""}


def activity(wallet: str, kinds: tuple[str, ...] = ("buy", "sell", "transferIn", "transferOut"),
             limit: int = 50, cursor: str = "", token: str = "") -> dict:
    args = ["portfolio", "activity", "--chain", config.CHAIN, "--wallet", wallet,
            "--limit", str(limit)]
    for kind in kinds:
        args += ["--type", kind]
    if cursor:
        args += ["--cursor", cursor]
    if token:
        args += ["--token", token]
    payload = run(*args)
    if not isinstance(payload, dict):
        raise BadResponse("activity: expected an object")
    return {"activities": payload.get("activities") or [], "next": payload.get("next") or ""}


def tracked_trades(stream: str = "smartmoney", limit: int = 200) -> list[dict]:
    """Recent trades from GMGN's Smart Money or KOL stream.

    The source of candidate wallets: each row carries the `maker` that made the
    trade, which is the address worth looking at.
    """
    payload = run("track", stream, "--chain", config.CHAIN, "--limit", str(int(limit)))
    if isinstance(payload, dict):
        payload = payload.get("list") or payload.get("data") or []
    if not isinstance(payload, list):
        raise BadResponse(f"track {stream}: expected a list")
    return payload


def trending(interval: str = "24h", limit: int = 50) -> list[dict]:
    """The tokens moving right now."""
    payload = run("market", "trending", "--chain", config.CHAIN,
                  "--interval", interval, "--limit", str(int(limit)))
    if isinstance(payload, dict):
        payload = payload.get("rank") or payload.get("list") or payload.get("data") or []
    if not isinstance(payload, list):
        raise BadResponse("market trending: expected a list")
    return payload


def token_traders(token: str, limit: int = 50, order_by: str = "profit") -> list[dict]:
    """The wallets that made the most money on one token.

    Ordered by profit rather than by position size: I am looking for whoever
    traded it well, not whoever holds the most of it.
    """
    payload = run("token", "traders", "--chain", config.CHAIN, "--address", token,
                  "--limit", str(int(limit)), "--order-by", order_by,
                  "--direction", "desc")
    if isinstance(payload, dict):
        payload = payload.get("list") or payload.get("data") or []
    if not isinstance(payload, list):
        raise BadResponse("token traders: expected a list")
    return payload


def wallet_profits(wallets_: list[str], period: str = "7d") -> list[dict]:
    """Batch P&L for up to 100 wallets in one call.

    The whole reason screening is affordable: 100 wallets priced for the weight
    of three, against a free-plan bucket of five per second.
    """
    if not wallets_:
        return []
    args = ["portfolio", "profits", "--chain", config.CHAIN, "--period", period]
    for address in wallets_[:100]:
        args += ["--wallet", address]
    payload = run(*args, timeout=120)
    if isinstance(payload, dict):
        payload = payload.get("list") or payload.get("data") or []
    if not isinstance(payload, list):
        raise BadResponse("portfolio profits: expected a list")
    return payload


def created_tokens(wallet: str) -> dict:
    """Tokens this wallet launched itself.

    The most important question when deciding whether to copy a wallet: one
    trading profitably in coins it created is the house, not a trader.
    """
    payload = run("portfolio", "created-tokens", "--chain", config.CHAIN,
                  "--wallet", wallet)
    if isinstance(payload, list):
        return {"tokens": payload}
    if not isinstance(payload, dict):
        raise BadResponse("created-tokens: expected an object")
    return payload


def stats(wallet: str, period: str = "7d", chain: str = "") -> dict:
    """One wallet's trading statistics. One wallet per call - it does not batch.

    The CLI accepts `--wallet` repeated and the help says "supports multiple
    wallets", but the answer is the first wallet's stats alone. So the answer
    is checked against the question: stats filed under the wrong address would
    be worse than none.
    """
    payload = run("portfolio", "stats", "--chain", chain or config.CHAIN,
                  "--wallet", wallet, "--period", period)
    if isinstance(payload, list):
        payload = payload[0] if payload else {}
    if not isinstance(payload, dict):
        raise BadResponse("stats: expected an object")
    answered = payload.get("wallet_address")
    if answered and answered != wallet:
        raise BadResponse(f"stats: asked for {wallet[:6]}, got {answered[:6]}")
    return payload


# --- reading a token -----------------------------------------------------

def token_info(address: str, chain: str = "") -> dict:
    payload = run("token", "info", "--chain", chain or config.CHAIN, "--address", address)
    if isinstance(payload, list):
        payload = payload[0] if payload else {}
    if not isinstance(payload, dict):
        raise BadResponse("token info: expected an object")
    return payload


def token_security(address: str, chain: str = "") -> dict:
    payload = run("token", "security", "--chain", chain or config.CHAIN, "--address", address)
    if not isinstance(payload, dict):
        raise BadResponse("token security: expected an object")
    return payload


def price_of(address: str) -> float:
    """Current USD price, or raise. Never returns 0 for 'unknown'.

    `token info` does not return a price as a number: `price` is an object
    carrying the price alongside every window of volume and swap counts. The
    obvious `float(info["price"])` raised `TypeError` - not a `MemeSolError`,
    so nothing caught it - and it sat there unexercised until something finally
    asked for the price of SOL.
    """
    info = token_info(address)
    candidates: list[Any] = []
    for key in ("price", "price_usd", "usd_price"):
        value = info.get(key)
        if isinstance(value, dict):
            # The nested object: take its own price fields, in preference order.
            candidates += [value.get("price_usd"), value.get("price")]
        else:
            candidates.append(value)

    for value in candidates:
        if value in (None, "", 0, "0") or isinstance(value, (dict, list)):
            continue
        try:
            price = float(value)
        except (TypeError, ValueError):
            continue
        if price > 0:
            return price
    raise BadResponse(f"no usable price for {address}")


# --- trading -------------------------------------------------------------

def to_lamports(sol: float) -> int:
    return to_units(sol, SOL_DECIMALS)


def to_units(amount: float, decimals: int) -> int:
    """An amount of a currency in its smallest unit: lamports, wei."""
    return int(round(amount * 10 ** decimals))


#: Where GMGN routes a swap through its protected channels (its swap skill:
#: sol / bsc / eth). Asked for anywhere else, the flag is an error.
ANTI_MEV_CHAINS = frozenset({"sol", "bsc", "eth"})


def swap_buy(wallet: str, token: str, lamports: int, slippage: int,
             anti_mev: bool = True, priority_fee: float = 0.0,
             condition_orders: str = "", tip_fee: float = 0.0,
             sell_ratio_type: str = "", chain: str = "") -> dict:
    """Spend the chain's native currency on a token. `lamports` is its
    smallest unit - lamports on Solana, wei on an EVM chain - never whole SOL
    or ETH. The input is the chain's own native token (ADR 006)."""
    from . import chains
    ch = chains.get(chain or config.CHAIN)
    # `--yes`: without it the CLI waits at an interactive prompt that a
    # program never answers, and every live buy would hang until it timed out.
    # The CLI accepts it only with GMGN_ALLOW_AUTOMATED_TRADES=1 set by the
    # operator; `trade.live_allowed` checks that before anything gets here.
    args = ["swap", "--chain", ch.id, "--from", wallet,
            "--input-token", ch.native_token, "--output-token", token,
            "--amount", str(int(lamports)), "--slippage", str(int(slippage)),
            "--yes"]
    if anti_mev and ch.id in ANTI_MEV_CHAINS:
        args.append("--anti-mev")
    # Priority fee and tip are priced in SOL: Solana-only flags.
    if priority_fee and ch.id == "sol":
        args += ["--priority-fee", str(priority_fee)]
    if tip_fee and ch.id == "sol":
        args += ["--tip-fee", str(tip_fee)]
    if condition_orders:
        args += ["--condition-orders", condition_orders]
        if sell_ratio_type:
            args += ["--sell-ratio-type", sell_ratio_type]
    return run(*args, timeout=120)


def strategy_cancel(wallet: str, order_id: str, chain: str = "") -> dict:
    """Cancel a GMGN-held strategy order - the safety stop of a closed position."""
    return run("order", "strategy", "cancel", "--chain", chain or config.CHAIN,
               "--from", wallet, "--order-id", order_id)


def swap_sell(wallet: str, token: str, percent: int, slippage: int,
              anti_mev: bool = True, priority_fee: float = 0.0,
              chain: str = "") -> dict:
    """Sell a percentage of a held token back into the chain's native currency.

    `--percent` is only legal because the input token is not a currency - it
    must never be used to spend a fraction of SOL or ETH.
    """
    from . import chains
    ch = chains.get(chain or config.CHAIN)
    args = ["swap", "--chain", ch.id, "--from", wallet,
            "--input-token", token, "--output-token", ch.native_token,
            "--percent", str(int(percent)), "--slippage", str(int(slippage)),
            "--yes"]
    if anti_mev and ch.id in ANTI_MEV_CHAINS:
        args.append("--anti-mev")
    if priority_fee and ch.id == "sol":
        args += ["--priority-fee", str(priority_fee)]
    return run(*args, timeout=120)


def order_get(order_id: str, chain: str = "") -> dict:
    payload = run("order", "get", "--chain", chain or config.CHAIN, "--order-id", order_id)
    if not isinstance(payload, dict):
        raise BadResponse("order get: expected an object")
    return payload


def wallets_bound() -> list[dict]:
    """The wallets the API key can trade from."""
    payload = run("portfolio", "info")
    if isinstance(payload, dict):
        for key in ("wallets", "list", "data"):
            if isinstance(payload.get(key), list):
                return payload[key]
        return [payload]
    return payload if isinstance(payload, list) else []


def loss_stop_condition(drop_pct: float) -> str:
    """GMGN's own stop-loss, as `--condition-orders` wants it.

    `price_scale` on a loss stop is the DROP from entry: "70" fires at 30% of
    the entry price. The helper this replaces built "100 + trigger" for a
    trailing loss stop - read as a drop, that is more than 100% and never
    fires. It was never called, which is the only reason it never cost
    anything.
    """
    return json.dumps([{
        "order_type": "loss_stop",
        "side": "sell",
        "price_scale": str(int(round(drop_pct))),
        "sell_ratio": "100",
    }])
