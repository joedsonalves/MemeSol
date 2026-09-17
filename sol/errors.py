"""The errors, so that nothing fails silently into a zero.

The rule behind this file: a call that did not succeed must never be
indistinguishable from a call that succeeded and found nothing. A target wallet
whose holdings could not be read is not a target wallet holding nothing, and
the difference decides whether the bot thinks it stopped trading.
"""

from __future__ import annotations


class MemeSolError(Exception):
    """Base for everything this project raises on purpose."""


class NotConfigured(MemeSolError):
    """`gmgn-cli` is missing, or its API key was never applied."""


class CliFailed(MemeSolError):
    """`gmgn-cli` ran and returned a failure."""

    def __init__(self, command: str, code: int, stderr: str) -> None:
        super().__init__(f"{command} exited {code}: {stderr.strip()[:500]}")
        self.command = command
        self.code = code
        self.stderr = stderr


class BadResponse(MemeSolError):
    """The CLI succeeded but the payload was not what the caller needs."""


class RateLimited(MemeSolError):
    """GMGN returned 429. `reset_at` is when it is worth trying again."""

    def __init__(self, message: str, reset_at: int | None = None) -> None:
        super().__init__(message)
        self.reset_at = reset_at


class TradingRefused(MemeSolError):
    """A local guard stopped a trade before any call went out.

    The daily spend cap, the open-position cap, a missing safety reading, or
    live trading not being enabled. Always carries the reason, because the log
    of refused trades is as interesting as the log of taken ones.
    """
