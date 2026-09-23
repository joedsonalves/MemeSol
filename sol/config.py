"""Paths and environment, read once.

Nothing here has a side effect beyond creating the data directory, and nothing
here decides anything about money — that is `settings.py`, which is editable
while the bot runs. This module only answers "where do things live" and "what
did the environment say".
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def _load_dotenv(path: Path) -> None:
    """Read `.env` into the environment without overwriting what is already set.

    A real value already exported always wins over the file, so a one-off
    override on the command line behaves the way anyone would expect.
    """
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(ROOT / ".env")


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


CHAIN = _env("MEMESOL_CHAIN", "sol") or "sol"
HOST = _env("MEMESOL_HOST", "127.0.0.1") or "127.0.0.1"
PORT = int(_env("MEMESOL_PORT", "8600") or 8600)

DB_PATH = Path(_env("MEMESOL_DB") or DATA / "memesol.db")
LOG_PATH = Path(_env("MEMESOL_LOG") or DATA / "runner.log")

GMGN_CLI = _env("GMGN_CLI") or "gmgn-cli"

#: The outer safety catch. Live trading needs *both* this and the LIVE_TRADING
#: setting. One of them is a deliberate act at the machine, the other a toggle
#: in the dashboard, and a stray click on the toggle should not be enough.
ALLOW_LIVE = _env("MEMESOL_ALLOW_LIVE", "0") == "1"

#: GMGN's own catch, and the third lock. `gmgn-cli swap` asks for an
#: interactive confirmation; a program can skip it with `--yes` only when the
#: operator has set this in their own shell. This code reads it and never
#: sets it - setting it here would turn GMGN's lock into mine and leave one
#: lock where there should be two.
GMGN_AUTOMATION = _env("GMGN_ALLOW_AUTOMATED_TRADES", "0") == "1"

DATA.mkdir(parents=True, exist_ok=True)
