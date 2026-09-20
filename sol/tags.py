"""What GMGN's wallet tags mean.

A tag like `wash_trader` or `rat_trader` changes whether a wallet is worth
following at all, and I was reading them off the screen without knowing which
ones were warnings. So they are written down here, and the dashboard shows the
definition on hover.

Three kinds of tag get mixed together in the same list, which is most of why
they were confusing:

- **Behaviour** — what GMGN's own analysis says this wallet does. These are the
  ones that matter: `smart_degen` is a compliment, `wash_trader` is not.
- **Reputation** — how the wallet is regarded rather than how it trades.
- **Terminal** — which trading front-end it places orders through. Says almost
  nothing about skill; it is closer to knowing someone's broker.

`source` marks where each definition came from. `docs` is GMGN's own
documentation; `inferred` is my reading from the name and from how the tag
behaves in the data, and should be treated as weaker.
"""

from __future__ import annotations

DOCS = "https://docs.gmgn.ai/index/featured-icon-definition"

#: tag -> (kind, verdict, definition, source)
#: `verdict` is how the tag should colour a decision: good / neutral / bad.
TAGS: dict[str, tuple[str, str, str, str]] = {
    # --- behaviour --------------------------------------------------------
    "smart_degen": ("behaviour", "good",
                    "Smart money: a wallet GMGN's own analysis finds consistently "
                    "profitable across its trades. The tag worth having.", "docs"),
    "app_smart_money": ("behaviour", "good",
                        "Smart money as identified inside GMGN's app, same idea as "
                        "smart_degen from a different surface.", "inferred"),
    "pump_smart": ("behaviour", "good",
                   "Consistently profitable specifically on Pump.fun tokens.", "docs"),
    "launchpad_smart": ("behaviour", "good",
                        "Profitable specifically on launchpad tokens - buying new "
                        "launches rather than established coins.", "inferred"),
    "arbitrager": ("behaviour", "neutral",
                   "Trades the same asset across venues or pools for the spread. "
                   "Often genuinely profitable, but the edge is speed and routing - "
                   "which is exactly the part a copy-trader cannot reproduce.",
                   "inferred"),
    "sniper": ("behaviour", "neutral",
               "Buys in the earliest blocks after a pool opens. Real skill, and "
               "almost impossible to copy: by the time the trade is visible to me "
               "the edge is already spent.", "docs"),
    "wash_trader": ("behaviour", "bad",
                    "Trades with itself to manufacture volume. Its numbers describe "
                    "activity that was never a real market, so any P&L on top of "
                    "them is suspect.", "inferred"),
    "rat_trader": ("behaviour", "bad",
                   "Insider-style trading - positions taken before information is "
                   "public.", "docs"),
    "bundler": ("behaviour", "bad",
                "Bundles several wallets' buys into one block. A launch-mechanics "
                "wallet, not a trader.", "docs"),
    "dex_bot": ("behaviour", "bad",
                "Automated wallet, typically running sandwich attacks on other "
                "people's transactions.", "docs"),
    "scammer": ("behaviour", "bad",
                "A pattern of buying tokens that go on to rug.", "docs"),
    "dev": ("behaviour", "bad",
            "The token creator's own wallet. Profit here is the house's profit, "
            "not a trader's.", "docs"),
    "insider": ("behaviour", "bad",
                "Acquired tokens before public availability.", "docs"),
    "transfer_in": ("behaviour", "neutral",
                    "Its position arrived by transfer rather than by buying. "
                    "Nothing to copy - there was no trade.", "docs"),
    "fresh_wallet": ("behaviour", "neutral",
                     "A newly created address. No history means no record; it may "
                     "also be someone's new wallet rather than a new trader.",
                     "docs"),
    "fomo": ("behaviour", "neutral",
             "Buys into tokens that are already running. Not automatically bad - "
             "momentum is a real strategy - but it is the hardest style to copy: "
             "by the time I see the buy, the move it was chasing is further along "
             "for me than it was for them.", "inferred"),
    "paper_hand": ("behaviour", "neutral",
                   "Holds for very short periods.", "docs"),
    "diamond_hand": ("behaviour", "neutral",
                     "Holds positions long term.", "docs"),

    # --- reputation -------------------------------------------------------
    "kol": ("reputation", "neutral",
            "A Key Opinion Leader: an X account verified on GMGN. Influence is "
            "not edge - a KOL's buy moves the price partly because they bought, "
            "which is the trade I would be arriving late to.", "docs"),
    "renowned": ("reputation", "neutral",
                 "A publicly known wallet - a fund, a figure, a named trader.",
                 "docs"),
    "top_followed": ("reputation", "neutral",
                     "Among the most-followed wallets on GMGN. Popularity, not "
                     "performance - and a crowded wallet is a crowded trade.",
                     "inferred"),
    "top_renamed": ("reputation", "neutral",
                    "Among the most-renamed wallets - many people have given it a "
                    "nickname, so many people are watching it.", "inferred"),
    "bluechip_owner": ("reputation", "neutral",
                       "Holds established tokens rather than only new launches.",
                       "docs"),
    "whale": ("reputation", "neutral",
              "Large balance. Size is not skill, and a whale's position sizing is "
              "not reproducible on $1,000.", "docs"),

    # --- terminal ---------------------------------------------------------
    "gmgn": ("terminal", "neutral", "Trades through GMGN itself.", "inferred"),
    "gmgn_go": ("terminal", "neutral", "Trades through the GMGN Go app.", "inferred"),
    "axiom": ("terminal", "neutral", "Trades through the Axiom terminal.", "inferred"),
    "padre": ("terminal", "neutral", "Trades through the Padre terminal.", "inferred"),
    "photon": ("terminal", "neutral", "Trades through the Photon terminal.", "inferred"),
    "bullx": ("terminal", "neutral", "Trades through the BullX terminal.", "inferred"),
    "trojan": ("terminal", "neutral", "Trades through the Trojan bot.", "inferred"),
    "bloom": ("terminal", "neutral", "Trades through the Bloom bot.", "inferred"),
    "maestro": ("terminal", "neutral", "Trades through the Maestro bot.", "inferred"),
    "nova": ("terminal", "neutral", "Trades through the Nova terminal.", "inferred"),
    "pepeboost": ("terminal", "neutral", "Trades through the Pepeboost bot.", "inferred"),
}

#: What a tag being unknown should look like, rather than a blank tooltip.
UNKNOWN = ("unknown", "neutral",
           "Not a tag I have a definition for yet. GMGN adds these over time - "
           "worth looking up before it decides anything.", "none")


def describe(tag: str) -> dict:
    kind, verdict, text, source = TAGS.get(tag.strip().lower(), UNKNOWN)
    return {"tag": tag, "kind": kind, "verdict": verdict,
            "text": text, "source": source}


def glossary() -> dict[str, dict]:
    return {tag: describe(tag) for tag in TAGS}


def worst(tags: str) -> str:
    """The most negative verdict among a wallet's tags.

    A single `bad` tag outweighs any number of flattering ones: being called
    smart money does not undo being called a wash trader.
    """
    found = [describe(t)["verdict"] for t in (tags or "").split(",") if t.strip()]
    if "bad" in found:
        return "bad"
    if "good" in found:
        return "good"
    return "neutral"
