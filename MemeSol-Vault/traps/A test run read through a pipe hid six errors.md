# Trap — a test run read through a pipe hid six errors

**Cost:** `main` could not import `sol.runner` from 11:19 to 11:23 on
2026-09-24, and #134's description said "362 pass" when none of the runner's
tests had even loaded. The running bot had its code from before, so it never
stopped; a start from `main` in those minutes would have failed. Fixed in
#135.

#134 was one line of intent: join a log entry onto one line. It was written
through a script whose text went through two rounds of unescaping, so each
`"\n"` in it landed in `sol/runner.py`, and in its test, as a **real line
break inside a string literal** - a `SyntaxError` in the module every cycle
runs.

The suite said so: **6 errors**, the modules that import the runner failing
to collect. The command that ran it was

```bash
python -m pytest -q 2>&1 | tail -1 && git add ... && git commit ... && gh pr merge ...
```

and a pipeline's exit status is its **last** command's. `tail` succeeded, so
`&&` went on: commit, pull request, merge. The one line I read was the
summary with "6 errors" in it, and I read it after the merge.

**The fix:** the log line joins with `str(message).splitlines()`, which needs
no escape to get wrong. The test writes its `"\r\n"` as a Python escape in a
file edited directly, not through a shell.

**The rules it left:**

- Nothing is committed on a piped test run. The suite runs on its own line,
  and its exit code is read on its own (`echo $?`), or the shell runs with
  `set -o pipefail`.
- The script that ships a change (branch → commit → PR → merge) runs with
  `set -euo pipefail` and no pipes, so any failing step stops it.
- Code that contains escapes is edited with an editor, or with a script
  written to a file first, never with a heredoc that unescapes on the way.

**The general shape:** a check whose result is only printed is not a gate.
If the next step does not depend on the exit code, the check did not run.

## Related

- [[The tests wrote into the running bot's files]]
- [[The heartbeat error that would not go away]]
