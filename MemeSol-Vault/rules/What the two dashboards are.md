---
tags: [rule, operations]
---

# What the two dashboards are

| | port | start |
|---|---|---|
| **MemeSol** | **8600** | `python -m sol.web` |
| **Memetic** | **8700** | `python -m metic.web` |

Runners: `python -m sol.runner --loop` and `python -m metic.runner --loop`.

Both are started **by hand**, never on boot. `start.bat` in each project
refuses to launch a duplicate by checking the port with netstat.

Claude starts the processes when they need restarting after a change;
Joedson only refreshes the browser tab. He cannot reload something Claude is
running — he said so directly, and it is worth remembering before writing
"reload the page" in a message.

## A note on the process list

On this machine `python` resolves to a shim in the hermes venv which
re-executes the uv interpreter as a **child**. A single runner therefore shows
as **two** `python.exe` entries with a parent/child relationship. That is not
a duplicate runner — check `ParentProcessId` before killing anything.
