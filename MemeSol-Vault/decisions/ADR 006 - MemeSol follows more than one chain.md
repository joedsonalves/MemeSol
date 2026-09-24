# ADR 006 — MemeSol follows more than one chain

**Status:** accepted · **Date:** 2026-09-24

## Context

MemeSol was Solana from the bottom up: the chain reader parses SOL balance
changes, prices come from Jupiter, addresses are base58, and every GMGN call
carries `--chain sol`. Joedson measured Robinhood Chain as a place where
wallets make money this bot never sees
([[../measurements/Robinhood Chain - who profits there and what copying it takes]])
and asked for it to be built, with three more things:

- **a single bankroll** for the compounding, whatever chain the money sits on;
- Robinhood keeping **at least 30% of that bankroll** in cash for new buys,
  topped up from the chain where money is plentiful ("auto convert");
- **pausing a chain** as a whole.

## Decision

A chain is data, not a fork of the code. Every target, trade, position and
order carries its chain; a small registry (`sol/chains.py`) says, per chain,
what pays for a trade, where prices come from, what an address looks like
and which RPC to read.

| question | Solana | Robinhood Chain |
|---|---|---|
| what did the target just do | Solana RPC, signatures + transactions | Robinhood RPC, `eth_getLogs` for every EVM target at once, then receipts |
| is it a trade | one token moved and it paid SOL or a stable | one token moved and it paid or was paid ETH, WETH or USDG |
| the fraction it sold | balances in the transaction | `balanceOf` at the block, or the logs since |
| what a token is worth | Jupiter | DexScreener (30 per call) |
| safety | Jupiter facts, then GMGN | GMGN `--chain robinhood` (honeypot, taxes, rug ratio) |
| submitting | GMGN `swap --chain sol` | GMGN `swap --chain robinhood`, from the EVM wallet the key binds |

**Who sent a transaction does not decide.** Three of the four Robinhood
finalists are EIP-7702 accounts - ordinary wallets with delegated code, the
shape gas sponsorship uses - so a trade of theirs can arrive from another
address. A trade is the target's token moving *and* the target paying or
being paid; an airdrop has no payment leg and is left out, as on Solana.

**One bankroll, cash per chain.** The compounding base is the universal
bankroll: the starting figure plus everything realised on every chain. A buy
is sized on it and then clipped by the free cash on its own chain - an ETH
buy cannot be paid with SOL.

**The 30% floor is enforced in paper and announced in live.** gmgn-cli can
swap inside a chain and cannot bridge or transfer between chains, and this
code never reads a private key. So:

- in paper, the rebalancer moves cash from the chain with most of it to
  Robinhood, charging a modelled bridge fee, exactly when live would need to;
- in live, it says on the dashboard how much to bridge and from where, and
  Robinhood buys are refused for lack of cash until it arrives.

Making the conversion automatic in live would mean a second key, held by
this code, allowed to bridge. That is Joedson's decision, not a default.

**A paused chain takes no new entries.** Its open positions keep following
their targets, as a paused target's do (#93).

## Alternatives refused

- **GMGN activity for EVM targets.** One call per target per poll is the
  cost model ADR 005 left behind.
- **Blockscout's API.** It answers 403 to anything that is not a browser.
- **"The wallet signed it" as the test for a trade**, as on Solana. It would
  miss every sponsored trade of an EIP-7702 account.

## Related

- [[ADR 005 - GMGN for judgement, public infrastructure for surveillance]]
- [[ADR 004 - Mirroring is a mode, not a rewrite]]
