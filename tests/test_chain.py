"""Reading a trade off the chain. The fraction here is a fact, not a guess."""

from __future__ import annotations

import pytest

from sol import chain
from sol.errors import MemeSolError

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


# --- the cursor ----------------------------------------------------------

def _feed(monkeypatch, sigs, fail=()):
    """Signatures newest first, as the RPC returns them; `fail` raise 429."""
    read = []

    def signatures(url, wallet, limit=20, until=""):
        out = []
        for s in sigs:
            if s == until:
                break
            out.append({"signature": s, "err": None})
        return out[:limit]

    def transaction(url, signature):
        read.append(signature)
        if signature in fail:
            raise MemeSolError("RPC getTransaction: HTTP 429")
        t = tx(before=0, after=10, sol_delta=-0.5)
        t["transaction"]["signatures"] = [signature]
        return t

    def transactions(url, sigs):
        got = {}
        for s in sigs:
            try:
                got[s] = transaction(url, s)
            except MemeSolError as exc:
                return got, str(exc)
        return got, ""

    monkeypatch.setattr(chain, "signatures", signatures)
    monkeypatch.setattr(chain, "transactions", transactions)
    return read


def test_a_clean_pass_moves_the_cursor_to_the_newest(monkeypatch):
    _feed(monkeypatch, ["s3", "s2", "s1"])
    trades, cursor, _, _ = chain.new_trades("rpc", WALLET)
    assert [t.signature for t in trades] == ["s1", "s2", "s3"]
    assert cursor == "s3"


def test_a_transaction_that_could_not_be_read_is_not_skipped(monkeypatch):
    # The cursor jumped to the newest signature whatever happened, so a 429 on
    # one transaction lost that trade for good.
    _feed(monkeypatch, ["s3", "s2", "s1"], fail={"s2"})
    trades, cursor, _, _ = chain.new_trades("rpc", WALLET)
    assert [t.signature for t in trades] == ["s1"]
    assert cursor == "s1"

    # The next pass, with the RPC recovered, picks up exactly what was missed.
    _feed(monkeypatch, ["s3", "s2", "s1"])
    trades, cursor, _, _ = chain.new_trades("rpc", WALLET, since=cursor)
    assert [t.signature for t in trades] == ["s2", "s3"]
    assert cursor == "s3"


def test_a_failure_on_the_oldest_leaves_the_cursor_where_it_was(monkeypatch):
    _feed(monkeypatch, ["s3", "s2", "s1", "s0"], fail={"s1"})
    trades, cursor, _, _ = chain.new_trades("rpc", WALLET, since="s0")
    assert trades == []
    assert cursor == "s0"


def test_the_reader_asks_for_version_1_transactions(monkeypatch):
    # Asking for version 0 made every v1 transaction an error, and two of three
    # targets sign v1. Their trades went unrecorded for two days.
    asked = {}

    def rpc(url, method, params, timeout=25):
        asked.update(params[1])
        return None

    monkeypatch.setattr(chain, "_rpc", rpc)
    chain.transaction("rpc", "sig")
    assert asked["maxSupportedTransactionVersion"] >= 1


def test_why_the_walk_stopped_is_returned(monkeypatch):
    _feed(monkeypatch, ["s3", "s2", "s1"], fail={"s2"})
    _, cursor, stuck, _ = chain.new_trades("rpc", WALLET)
    assert cursor == "s1"
    assert "s2" in stuck and "429" in stuck


def test_a_clean_walk_reports_nothing(monkeypatch):
    _feed(monkeypatch, ["s2", "s1"])
    assert chain.new_trades("rpc", WALLET)[2] == ""


# --- what paid for it ------------------------------------------------------

def tx_legs(pre: dict, post: dict, native_delta: float, fee_lamports: int = 5000):
    """A transaction from token balances per mint, before and after."""
    lam = chain.LAMPORTS

    def rows(held):
        return [{"owner": WALLET, "mint": m, "uiTokenAmount": {"uiAmount": a}}
                for m, a in held.items()]

    return {
        "blockTime": 1789900000,
        "transaction": {"signatures": ["sig1"],
                        "message": {"accountKeys": [{"pubkey": WALLET}]}},
        "meta": {"err": None, "fee": fee_lamports,
                 "preBalances": [10 * lam],
                 "postBalances": [int((10 + native_delta) * lam)],
                 "preTokenBalances": rows(pre), "postTokenBalances": rows(post)},
    }


def test_parking_profit_in_usdc_is_not_a_buy():
    # 3idd swapped USDC back to SOL and it was recorded as a sell of a token.
    # The other direction would have been copied as a buy.
    to_usdc = tx_legs({}, {chain.USDC: 500.0}, native_delta=-2.5)
    from_usdc = tx_legs({chain.USDC: 135.77}, {}, native_delta=+0.6)
    assert chain.parse_trade(to_usdc, WALLET) is None
    assert chain.parse_trade(from_usdc, WALLET) is None


def test_a_buy_paid_from_a_standing_wsol_account_is_a_trade():
    # The native balance moves by the fee alone, which read as "no SOL moved".
    paid = tx_legs({chain.WSOL: 3.0}, {chain.WSOL: 2.0, MINT: 1000.0},
                   native_delta=-0.00001)
    trade = chain.parse_trade(paid, WALLET)
    assert trade is not None and trade.side == "buy"
    assert trade.sol_spent == pytest.approx(1.00001)


def test_a_buy_paid_in_usdc_carries_its_dollar_value():
    paid = tx_legs({chain.USDC: 400.0}, {chain.USDC: 100.0, MINT: 5000.0},
                   native_delta=-0.00001)
    trade = chain.parse_trade(paid, WALLET)
    assert trade is not None and trade.side == "buy"
    assert trade.value_usd(sol_price=150.0) == pytest.approx(300.0 + 0.0015)


def test_one_mint_in_two_accounts_is_summed():
    tx_ = tx_legs({}, {}, native_delta=0.5)
    tx_["meta"]["preTokenBalances"] = [
        {"owner": WALLET, "mint": MINT, "uiTokenAmount": {"uiAmount": 600.0}},
        {"owner": WALLET, "mint": MINT, "uiTokenAmount": {"uiAmount": 400.0}}]
    tx_["meta"]["postTokenBalances"] = [
        {"owner": WALLET, "mint": MINT, "uiTokenAmount": {"uiAmount": 600.0}},
        {"owner": WALLET, "mint": MINT, "uiTokenAmount": {"uiAmount": 150.0}}]
    trade = chain.parse_trade(tx_, WALLET)
    assert trade.balance_before == pytest.approx(1000.0)
    assert trade.fraction == pytest.approx(0.25)


def test_the_fee_it_paid_is_kept():
    trade = chain.parse_trade(tx_legs({}, {MINT: 10.0}, native_delta=-0.5,
                                      fee_lamports=105000), WALLET)
    assert trade.fee_sol == pytest.approx(0.000105)



# --- reading in batches ---------------------------------------------------------

def _batch_answers(monkeypatch, answers):
    """Stub the POST: `answers` is one list of items per POST, in order."""
    posts = []

    def post(url, payload, what, timeout=25):
        posts.append(payload)
        return answers[len(posts) - 1]

    monkeypatch.setattr(chain, "_post", post)
    return posts


def test_five_transactions_travel_in_one_post(monkeypatch):
    sigs = [f"s{i}" for i in range(7)]
    posts = _batch_answers(monkeypatch, [
        [{"id": i, "result": {"n": i}} for i in range(5)],
        [{"id": i, "result": {"n": 5 + i}} for i in range(2)],
    ])
    read, why = chain.transactions("rpc", sigs)
    assert len(posts) == 2 and len(posts[0]) == 5
    assert list(read) == sigs and why == ""


def test_a_throttled_item_inside_a_200_is_unread_not_empty(monkeypatch):
    # The public node answers a throttled batch with HTTP 200 and a per-item
    # 429. Reading that as "no transaction" drops a trade without a trace.
    _batch_answers(monkeypatch, [[
        {"id": 0, "result": {"n": 0}},
        {"id": 1, "error": {"code": 429, "message": "Too many requests"}},
        {"id": 2, "result": {"n": 2}},
    ]])
    read, why = chain.transactions("rpc", ["a", "b", "c"])
    assert list(read) == ["a"]          # nothing after the gap either
    assert "429" in why


def test_a_transaction_the_node_does_not_have_is_an_answer(monkeypatch):
    _batch_answers(monkeypatch, [[{"id": 0, "result": None}]])
    read, why = chain.transactions("rpc", ["gone"])
    assert read == {"gone": None} and why == ""


def test_a_batch_that_fails_outright_reads_nothing(monkeypatch):
    def post(url, payload, what, timeout=25):
        raise MemeSolError("RPC getTransaction: HTTP 429")
    monkeypatch.setattr(chain, "_post", post)
    read, why = chain.transactions("rpc", ["a", "b"])
    assert read == {} and "429" in why



# --- a backlog drains in order ----------------------------------------------------

def test_a_backlog_is_read_oldest_first_and_nothing_is_skipped(monkeypatch):
    # The runner was off for eleven hours; two buys sat behind a stream of
    # fee-share transactions and the ten-newest window never reached them.
    sigs = [f"s{i}" for i in range(25, 0, -1)] + ["s0"]      # newest first
    _feed(monkeypatch, sigs)
    seen, cursor = [], "s0"
    for _ in range(3):
        trades, cursor, _, behind = chain.new_trades("rpc", WALLET, since=cursor)
        seen += [t.signature for t in trades]
    assert seen == [f"s{i}" for i in range(1, 26)]
    assert behind == 0


def test_the_first_pass_says_how_far_behind_it_is(monkeypatch):
    sigs = [f"s{i}" for i in range(25, 0, -1)] + ["s0"]
    _feed(monkeypatch, sigs)
    trades, cursor, _, behind = chain.new_trades("rpc", WALLET, since="s0")
    assert [t.signature for t in trades][0] == "s1"
    assert (cursor, behind) == ("s10", 15)


def test_a_wallet_seen_for_the_first_time_starts_from_now(monkeypatch):
    # Its history is not mine to copy.
    sigs = [f"s{i}" for i in range(25, 0, -1)]
    _feed(monkeypatch, sigs)
    trades, cursor, _, _ = chain.new_trades("rpc", WALLET)
    assert cursor == "s25"
    assert [t.signature for t in trades] == [f"s{i}" for i in range(16, 26)]
