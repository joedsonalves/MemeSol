"""The audit's verdicts: a missed trade must never be counted as a decision."""

from __future__ import annotations

from scripts.audit_copy import classify
from sol.chain import Trade


def trade(side="buy"):
    return Trade(signature="sig", wallet="w", side=side, mint="m", amount=1.0,
                 balance_before=0.0, balance_after=1.0, fraction=None,
                 sol_delta=-1.0, timestamp=1)


def test_a_trade_the_bot_never_recorded_is_missed():
    # Two targets' trades went unrecorded for two days with nothing in the log.
    assert classify(trade(), None, None, False, False) == "missed"


def test_an_opened_position_is_a_copy():
    assert classify(trade(), {"handled": 1}, None, True, False) == "copied"


def test_a_refusal_carries_its_reason():
    assert classify(trade(), {"handled": 1}, "too_late", False, False) == "refused: too_late"


def test_a_sell_of_something_i_never_held_is_ignored_on_purpose():
    assert classify(trade("sell"), {"handled": 1}, None, False, False) == "ignored (not held)"


def test_a_sell_i_followed_is_a_copy():
    assert classify(trade("sell"), {"handled": 1}, None, False, True) == "copied"


def test_an_undecided_trade_is_waiting():
    assert classify(trade(), {"handled": 0}, None, False, False) == "waiting"


# --- what the parser could not read -----------------------------------------------

from scripts.audit_copy import signed_by, unparsed           # noqa: E402
from sol import chain                                         # noqa: E402

W = "83kvTTxTJN5UDUTE2qutkVNqRmx2qkabNhPx8smLdsbN"
A = "9oXA1VWKNiYDYa6VKHBFFBBvZdvuhw1b2eD5Aka7YrVt"
B = "PEPEtoken1111111111111111111111111111111111"


def tx(*, signer=True, pre=None, post=None, native=-0.5, err=None):
    lam = chain.LAMPORTS

    def rows(held):
        return [{"owner": W, "mint": m, "uiTokenAmount": {"uiAmount": a}}
                for m, a in (held or {}).items()]

    return {"blockTime": 1789900000,
            "transaction": {"signatures": ["s"], "message": {
                "accountKeys": [{"pubkey": W, "signer": signer}]}},
            "meta": {"err": err, "fee": 5000, "preBalances": [10 * lam],
                     "postBalances": [int((10 + native) * lam)],
                     "preTokenBalances": rows(pre), "postTokenBalances": rows(post)}}


def test_an_airdrop_someone_else_signed_is_never_the_wallets_trade():
    # 3idd: 800 transactions in a day, 99.5% of them fee-share others signed.
    drop = tx(signer=False, pre={}, post={A: 17.0}, native=0.0)
    assert not signed_by(drop, W)
    assert unparsed(drop, W, 0.005) is None


def test_a_swap_the_reader_read_is_not_listed():
    assert unparsed(tx(pre={}, post={A: 1000.0}, native=-0.5), W, 0.005) is None


def test_a_signed_swap_under_the_sol_floor_is_listed_with_why():
    dust = tx(pre={}, post={A: 7550.79}, native=-0.0028)
    why = unparsed(dust, W, 0.005)
    assert why and "under the 0.005 SOL floor" in why


def test_a_signed_swap_the_parser_cannot_split_is_listed():
    # Two tokens and a real SOL leg: the reader refuses to guess which mattered.
    both = tx(pre={A: 1000.0}, post={B: 5000.0}, native=-1.5)
    assert chain.parse_swap(both, W) == []
    assert "2 tokens moved" in unparsed(both, W, 0.005)


def test_a_failed_transaction_moved_nothing():
    failed = tx(pre={}, post={A: 1000.0}, native=-0.5, err={"x": 1})
    assert unparsed(failed, W, 0.005) is None


def test_a_trade_from_before_i_followed_the_target_is_not_a_miss():
    # The window reached back past the evening DZ8T was added, and two of its
    # older trades read as "missed" that no version of the bot was meant to see.
    old = trade()                                    # timestamp 1
    assert classify(old, None, None, False, False, followed_since=100) == "before I followed it"
    assert classify(old, None, None, False, False, followed_since=0) == "missed"
