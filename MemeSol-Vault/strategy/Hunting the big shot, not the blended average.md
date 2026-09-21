---
tags: [strategy, find]
---

# Hunting the big shot, not the blended average

## What he is actually looking for

A wallet that bought at a **$20k market cap and sold at $2 million**. Not a
wallet with a good win rate, not a wallet with steady returns — one that
catches the move that changes the year.

## Why the obvious metric hides them

Blended ROI averages the 100x with the ninety small losses that preceded it. A
scalper with a 70% win rate and +3% per trade outranks it on every summary
statistic the API gives back. Sorting by total P&L or by win rate finds the
wrong wallet with great confidence.

## What measures it instead

**The biggest single shot.** The FIND tab ranks by the largest multiple a
wallet has achieved on one token, not by its average. A wallet that did one
100x and lost money overall is a better candidate than one that grinds +3%
forever, because the strategy being copied is the tail, not the mean.

## The consequence for the exit rules

This is why the stop-win **arms a trailing stop rather than selling**. Taking
the win at a fixed target is exactly what kills a 20k→2M trade. It is also why
the time-stop ships off: the target's average hold is 60 hours.

## Where this differs from Memetic

Memetic's measurements say to take profit early and often, because it trades a
different market. **Do not bring that advice here.** Both things are true at
once because they are answers to different questions.
