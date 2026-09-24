# Trap — the tests wrote into the running bot's files

**Cost:** every run of the suite, for as long as the cooldown tests existed,
set and then cleared the live bot's shared GMGN cooldown; and on 2026-09-24
five log lines the bot never wrote - a Robinhood read "stopped at block 9:
HTTP 429" - which I read as a real failure for a minute. Fixed in #133.

The runner and the suite share one machine and, until #133, one set of files.
`config.DB_PATH` and `config.LOG_PATH` point at `data/`, and nothing in the
tests pointed them elsewhere. Most tests never noticed, because they open an
in-memory database and pass it along. Two paths did not:

- `store.note_cooldown` and `store.clear_cooldown` open the database by
  themselves. The cooldown tests called them, so they wrote the **live
  bot's** cooldown row. A cooldown a test noted blocked the runner's GMGN
  calls, safety checks of fresh buys included. One a test cleared could have
  released a real ban early, and GMGN extends a ban on the next call.
- `runner.log()` appends to `LOG_PATH`. A test that exercises the stuck-read
  report (`tests/test_wire.py`, a 429 at block 9) put its line in
  `data/runner.log`, timestamped like any other.

**The fix:** an autouse fixture in `tests/conftest.py` gives every test its
own database file and its own log, before anything runs, and a test asserts
that neither path is under `data/`. Checked after a full run: the production
cooldown row was byte-for-byte unchanged and the log gained no line.

**How it was found:** the fake line named block 9, and the Robinhood chain
was at block 71 million. A log line that cannot be true is worth reading
twice before acting on it.

**The general shape:** a module that opens its own file behind a default
path is a door from the tests into production. Isolation has to be the
default of the suite, not the habit of each test.

## Related

- [[A successful response that contains 429]]
- [[A test run read through a pipe hid six errors]]
