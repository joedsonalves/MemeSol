"""Reading a trade off the chain. The fraction here is a fact, not a guess."""

from __future__ import annotations

from sol import chain

WALLET = "83kvTTxTJN5UDUTE2qutkVNqRmx2qkabNhPx8smLdsbN"
MINT = "9oXA1VWKNiYDYa6VKHBFFBBvZdvuhw1b2eD5Aka7YrVt"


def tx(*, before, after, sol_delta, err=None, owner=WALLET):
    lam = chain.LAMPORTS
    return {
        "blockTime": 1789900000,
        "transaction": {"signatures": ["sig1"],
                        "message": {"accountKeys": [{"pubkey": WALLET}]}},
        "meta": {
            "err": err,
            "preBalances": [10 * lam],
            "postBalances": [int((10 + sol_delta) * lam)],
            "preTokenBalances": [{"owner": owner, "mint": MINT,
                                  "uiTokenAmount": {"uiAmount": before}}],
            "postTokenBalances": [{"owner": owner, "mint": MINT,
                                   "uiTokenAmount": {"uiAmount": after}}],
        },
    }


def test_a_sell_of_a_quarter_reads_as_exactly_a_quarter():
    # The number proportional mirroring is built on. Off the chain it is two
    # fields in the same response, not a walk backwards through history.
    trade = chain.parse_trade(tx(before=1000, after=750, sol_delta=+0.5), WALLET)
    assert trade.side == "sell"
    assert trade.fraction == 0.25
    assert trade.balance_before == 1000


def test_a_full_exit_is_exactly_one():
    trade = chain.parse_trade(tx(before=1000, after=0, sol_delta=+2.0), WALLET)
    assert trade.fraction == 1.0


def test_a_first_buy_has_no_fraction():
    trade = chain.parse_trade(tx(before=0, after=500, sol_delta=-0.4), WALLET)
    assert trade.side == "buy"
    assert trade.fraction is None


def test_a_reward_claim_is_not_a_trade():
    # The live sweep found four of these: tokens arriving against no SOL at
    # all. Copying one would have spent a real ticket on somebody's airdrop.
    assert chain.parse_trade(tx(before=0, after=0.5, sol_delta=0.0), WALLET) is None


def test_a_failed_transaction_changed_nothing():
    assert chain.parse_trade(
        tx(before=1000, after=0, sol_delta=1.0, err={"x": 1}), WALLET) is None


def test_another_wallets_balance_is_not_mine():
    assert chain.parse_trade(
        tx(before=1000, after=500, sol_delta=1.0, owner="someoneelse"), WALLET) is None


def test_the_sol_floor_is_configurable():
    small = tx(before=0, after=10, sol_delta=-0.004)
    assert chain.parse_trade(small, WALLET) is None
    assert chain.parse_trade(small, WALLET, min_sol=0.001) is not None
