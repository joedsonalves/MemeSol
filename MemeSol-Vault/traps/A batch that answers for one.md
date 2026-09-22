# Trap — a batch that answers for one

**Cost:** two days in which six of seven targets showed the win rate and profit
they had on the day I added them.

`gmgn-cli portfolio stats` accepts `--wallet` repeatedly and its help says
"supports multiple wallets". So profitability was read in one call for every
target, `tracker.snapshot_stats_many()`.

GMGN answers that call with **the first wallet only**, as a bare object. The
code saw a bare object, treated it as a one-row list, wrote the first target
and skipped the rest — "a wallet GMGN had nothing for is not a zero". Every
line of that was correct in isolation, and the sum was silence. Target 1 had
164 stats snapshots; every other target had the 4 it got when it was added.

Checked live on 2026-09-22: two wallets in, one out, whether the flag is
repeated or the addresses are space-separated. The CLI puts the array in the
query string; the server reads the first element.

`portfolio profits` (a POST) really does batch up to 100 wallets, which is
what made the assumption look safe. It lacks win rate, hold time and tags, so
it cannot replace stats.

**The fix:** one stats call per wallet, paced per target like holdings, and
`gmgn.stats()` refuses an answer whose `wallet_address` is not the one it
asked about.

**The general shape:** a batch endpoint is verified by counting what comes
back against what was asked, never by reading the help. A response that
contains fewer rows than questions is a failure until proven otherwise.

## Related

- [[A successful response that contains 429]]
- [[../decisions/ADR 003 - gmgn-cli is the only door to GMGN]]
