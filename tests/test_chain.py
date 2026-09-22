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


# --- the cursor ----------------------------------------------------------

def _feed(monkeypatch, sigs, fail=()):
    """Signatures newest first, as the RPC returns them; `fail` raise 429."""
    from sol.errors import MemeSolError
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

    monkeypatch.setattr(chain, "signatures", signatures)
    monkeypatch.setattr(chain, "transaction", transaction)
    return read


def test_a_clean_pass_moves_the_cursor_to_the_newest(monkeypatch):
    _feed(monkeypatch, ["s3", "s2", "s1"])
    trades, cursor, _ = chain.new_trades("rpc", WALLET)
    assert [t.signature for t in trades] == ["s1", "s2", "s3"]
    assert cursor == "s3"


def test_a_transaction_that_could_not_be_read_is_not_skipped(monkeypatch):
    # The cursor jumped to the newest signature whatever happened, so a 429 on
    # one transaction lost that trade for good.
    _feed(monkeypatch, ["s3", "s2", "s1"], fail={"s2"})
    trades, cursor, _ = chain.new_trades("rpc", WALLET)
    assert [t.signature for t in trades] == ["s1"]
    assert cursor == "s1"

    # The next pass, with the RPC recovered, picks up exactly what was missed.
    _feed(monkeypatch, ["s3", "s2", "s1"])
    trades, cursor, _ = chain.new_trades("rpc", WALLET, since=cursor)
    assert [t.signature for t in trades] == ["s2", "s3"]
    assert cursor == "s3"


def test_a_failure_on_the_oldest_leaves_the_cursor_where_it_was(monkeypatch):
    _feed(monkeypatch, ["s3", "s2", "s1", "s0"], fail={"s1"})
    trades, cursor, _ = chain.new_trades("rpc", WALLET, since="s0")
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
    _, cursor, stuck = chain.new_trades("rpc", WALLET)
    assert cursor == "s1"
    assert "s2" in stuck and "429" in stuck


def test_a_clean_walk_reports_nothing(monkeypatch):
    _feed(monkeypatch, ["s2", "s1"])
    assert chain.new_trades("rpc", WALLET)[2] == ""
