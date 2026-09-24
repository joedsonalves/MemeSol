---
tags: [measurement, robinhood, targets, find, gmgn]
date: 2026-09-24
---

# Robinhood Chain — who profits there, and what copying it takes

Joedson thinks MemeSol is missing opportunities by not trading Robinhood, and
asked for three profitable targets there and whether he would need a token
other than SOL. The answer to the second question is yes: **ETH, on Robinhood
Chain.** The first is below. MemeSol cannot copy any of them yet — it is
Solana-only from the chain reader up.

## What the chain is

| | |
|---|---|
| what | Robinhood's Ethereum L2, built on Arbitrum; public mainnet since **2026-07-01** |
| gas | **ETH** — there is no token of its own. GMGN's gas table prices its native token at $2,656.90, the price of ETH; base fee ~0.04 gwei |
| gas subsidy | Robinhood pays users' gas for 90 days, so to about October 2026. Activity may fall when it ends |
| getting ETH there | the canonical Arbitrum bridge (~10 min from Ethereum; withdrawals back take 7 days), or Relay / Across / Stargate / LiFi straight from Arbitrum One or Base |
| on GMGN | `--chain robinhood` on every command of gmgn-cli 1.6.6, **swap included**; an EVM chain, so addresses are `0x…` |
| my key | already binds EVM wallet `0x18cc…c9eb` on robinhood (and seven other EVM chains) next to the Solana one. No new key needed |

## What trades there (GMGN 24h, 2026-09-24)

Two different markets on one chain:

- **tokenized stocks** in Uniswap v3/v4 pools — NVDA ($26M volume), SPY,
  META, SPCX, GLD, GME, GOOGL, AAPL, TSLA. Not what this bot hunts;
- **launchpad memecoins** — `pons`/`pons_v2`, `longxyz`, `bankr`, `noxa`,
  `flap`. PONS at $613M market cap, AI $221M, CASHCAT $153M, and newborns a
  day old. This is the 20k→2M hunting ground.

Traders pay mostly in **USDG** (the Global Dollar stablecoin), ETH and WETH.

## How the wallets were found

1. **Harvest** (11 GMGN calls): the smart-money and KOL streams, 100 trades
   each, and the top 50 traders by profit of the eight biggest launchpad
   memecoins. 447 wallets.
2. **Screen** (5 calls — `portfolio profits` batches 100): the finder's own
   floors over 7 days, realised ≥ $5k, ROI ≥ 25%, ≥ 5 sells, ≤ 800 buys.
   105 passed. Thrown out after: one showing **$9.98 billion** realised (a
   broken price), and ~30 with **no buys at all** — tokens received and
   sold, insiders or team; there is nothing to copy.
3. **Profile** (46 calls): 7d stats, the last 50 trades, launched tokens,
   for the thirteen best; 30d stats for the seven finalists.
4. **Banked**: the 74 that passed, in the finder's bank as `robinhood`,
   shortlisted, for a second look ([[../traps/A batch that answers for one]]
   taught to count what comes back: 447 asked, 447 answered).

Survivorship is built into step 1: these are the winners of tokens that
already ran. The 30-day numbers are the check that it was not one week.

## The finalists

| wallet | 7d realised | 30d realised | 30d ROI | win | tokens 30d | >5x | avg hold | first buy (median) | last trade |
|---|---|---|---|---|---|---|---|---|---|
| `0x7e3b…a3ad` | $492k | **$4.53M** | 462% | 41% | 268 | 2 | ~22 days | $18,756 | 20h |
| `0x50f2…0e17` | $205k | **$1.34M** | 146% | 50% (67% 7d) | 406 | 1 | ~5 days | $7,438 | 10h |
| `0x56e9…9ac0` | $112k | **$711k** | 258% | 62% | 234 | 3 | ~23 days | $9,027 | 32h |
| `0xb953…875a` | $436k | $795k | 206% | 29% | 157 | 1 | ~26 days | $241 | 9h |
| `0x2f25…78da` | $82k | $513k | 176% | 49% | 249 | 4 | ~10 days | $2,027 | 42h |
| `0x1729…60b2` | $86k | $184k | 199% | 52% | 54 | 3 | ~11 days | $990 | 39h |
| `0x1cc4…a11e` | $112k | $265k | 52% | 17% | 63 | 0 | ~9 days | $5,698 | 31h |

None has launched a token of its own. The holds are long — five to
twenty-six days — which is the profile this bot is for
([[../strategy/Hunting the big shot, not the blended average]]).

**Picked: `0x7e3b…`, `0x50f2…`, `0x56e9…`.** The first rode PONS to 40.6x
($4.57M realised, still holding part) plus HMM 14.3x and CASHCAT 6.5x; the
second is the busiest - 406 tokens in 30 days, so the most entries to copy,
and it still has 38 ETH to trade with; the third has the best hit rate with
three tokens past 5x. `0x1729…` is the cleanest to copy - it pays in ETH
more than anything - and the first reserve.

**Clones:** `0x1cc4…` and `0x83a7…` made 27 trades on the same side of the
same token within 60 seconds of each other — one operator; at most one of
them, and `0x1cc4…`'s 17% hit rate says neither. `0x2f25…` and `0x153b…`
share four such trades; worth watching.

## What copying Robinhood would take

MemeSol is Solana from the bottom up: the reader parses SOL balance changes,
prices come from Jupiter (Solana only), addresses are validated as base58,
every GMGN call carries `--chain sol`. Copying a Robinhood wallet needs:

1. **ETH on Robinhood Chain** in `0x18cc…c9eb`, for gas and for the buys.
   SOL cannot pay for anything there.
2. **An EVM chain reader** for the targets: transfers and swaps from logs and
   receipts instead of SOL balance deltas, a cursor per wallet, a public RPC.
3. **A price feed that covers Robinhood** — Jupiter does not; GMGN token info
   or DexScreener.
4. **The chain through every call**: 0x addresses in `wallets`, gas in gwei
   on swaps, the safety stop (`--condition-orders` is supported on
   robinhood).
5. **Two weeks of paper there too.** The copy lag, the entry gap and the
   friction are chain-specific; nothing measured on Solana transfers.

## Related

- [[Four entries in two days - is the bot following]]
- [[Choosing five more targets]]
- [[../decisions/ADR 005 - GMGN for judgement, public infrastructure for surveillance]]
