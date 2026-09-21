---
tags: [trap, method]
date: 2026-09-21
---

# Advice from the sibling project does not transfer

## What happened

Analysing Memetic's exit rules, I found that taking profit at +10% beat
trailing, and wrote: *"you hunt 20k→2M — a rule that sells at +10% kills
exactly that trade."*

Joedson corrected it immediately: **20k→2M is MemeSol.** The screenshot was
Memetic, which is built for fast in-and-out trading, where capping the upside
early is the *point*, not a flaw.

He also said he had been worried I had touched MemeSol while working on
Memetic. I had not — `git status` was clean and the last commit was from the
previous day — but the fact that he had to ask is the real cost.

## The rule

**Name the project before giving advice about a strategy.** The two bots want
opposite disciplines:

| | MemeSol | Memetic |
|---|---|---|
| holds | ~60 hours | minutes |
| target | one 100x | many small wins |
| exit | trail, never cap | take profit early |
| tokens | whatever the wallet bought | young, busy, mid-liquidity |
| dashboard | 8600 | 8700 |
| commit trailer | **yes** | **no** |

A measurement from one is evidence about the other only when the mechanism is
shared — feed behaviour, chain reading, arithmetic. Never when it is about
what to buy or when to sell.

## Also worth keeping separate

When working in one repository, say so plainly and show `git status` for the
other if there is any chance of doubt. It costs one line.
