# 2026-09-17 — The repository gets its floor

## What I decided

MemeSol is the narrow one. Solana only, one or two target wallets, buy what
they buy. No token scoring — MemeAlpha and MemeOmega already spent two projects
proving how little the token's own first-minute data separates a winner from a
corpse.

Bankroll: **$1,000**.

## What I did

- Wrote [[../PRD.md|the PRD]] before writing a line of code, including the two
  mirror modes I am not shipping yet, so the schema is built for them now.
- Set the working agreement in `CLAUDE.md`: English in the repository,
  first-person commits, no tool trailers, one pull request per change.
- Opened this vault with four ADRs and two rules.
- Generated the GMGN API key pair with `gmgn-cli config`. The public key is
  registered at `gmgn.ai/ai?chain=sol&tab=api_management`; **Enable Trading**
  has to be on or the sell button is decoration.

## What is still open

- The first target, `83kvTTxTJN5UDUTE2qutkVNqRmx2qkabNhPx8smLdsbN`, has not
  been read once. Everything downstream depends on that reading being right,
  so the next priority is its numbers on screen and trusted.
- Ticket size at $1,000 is unchosen. Ten tickets or twenty changes whether
  friction matters or decides the outcome.
