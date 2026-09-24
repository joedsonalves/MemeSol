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

    def signatures(url, wallet, limit=20, until="", before=""):
        out = []
        started = not before
        for s in sigs:
            if not started:
                started = s == before
                continue
            if s == until:
                break
            out.append({"signature": s, "err": None})
        return out[:limit]

    monkeypatch.setattr(chain, "signatures", signatures)
    return _reads(monkeypatch, fail)


def _reads(monkeypatch, fail=()):
    """Stub only the transaction reads: every one a buy. Returns what was read."""
    read = []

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


def test_the_reader_reads_at_confirmed_not_finalized(monkeypatch):
    # The node's default is `finalized`, 32 slots - 12.7s - behind `confirmed`:
    # every trade reached the mirror thirteen seconds late. The listing and the
    # read must agree, or a listed transaction comes back null.
    asked = []

    def rpc(url, method, params, timeout=25):
        asked.append(params[1])
        return None

    monkeypatch.setattr(chain, "_rpc", rpc)
    chain.signatures("rpc", WALLET)
    chain.transaction("rpc", "sig")
    assert [a["commitment"] for a in asked] == ["confirmed", "confirmed"]


def _served(monkeypatch, sigs, missing, listed_ago=5):
    """Listed signatures with their block time; `missing` are listed but the
    node serves null for them."""
    import time as _time
    at = int(_time.time()) - listed_ago

    def signatures(url, wallet, limit=20, until="", before=""):
        out = []
        for s in sigs:
            if s == until:
                break
            out.append({"signature": s, "err": None, "blockTime": at})
        return out[:limit]

    def transactions(url, wanted):
        got = {}
        for s in wanted:
            if s in missing:
                got[s] = None
                continue
            t = tx(before=0, after=10, sol_delta=-0.5)
            t["transaction"]["signatures"] = [s]
            got[s] = t
        return got, ""

    monkeypatch.setattr(chain, "signatures", signatures)
    monkeypatch.setattr(chain, "transactions", transactions)


def test_a_transaction_listed_but_not_served_yet_is_waited_for(monkeypatch):
    # A null was "no such transaction", and the cursor walked past it - at
    # `confirmed`, the node that serves it can be a moment behind the one
    # that listed it, and that trade was gone without a word.
    _served(monkeypatch, ["s3", "s2", "s1"], missing={"s2"})
    trades, cursor, stuck, _ = chain.new_trades("rpc", WALLET)
    assert [t.signature for t in trades] == ["s1"]
    assert cursor == "s1"
    assert stuck.startswith("waiting for the node")

    _served(monkeypatch, ["s3", "s2", "s1"], missing=set())
    trades, cursor, stuck, _ = chain.new_trades("rpc", WALLET, since=cursor)
    assert [t.signature for t in trades] == ["s2", "s3"]
    assert (cursor, stuck) == ("s3", "")


def test_a_transaction_never_served_is_let_go_after_the_grace_and_said(monkeypatch):
    _served(monkeypatch, ["s3", "s2", "s1"], missing={"s2"},
            listed_ago=chain.MISSING_GRACE_SEC + 60)
    trades, cursor, stuck, _ = chain.new_trades("rpc", WALLET)
    assert [t.signature for t in trades] == ["s1", "s3"]
    assert cursor == "s3"
    assert stuck.startswith("gave up on s2")


_REAL_POST = chain._post       # before the offline fixture replaces it


def test_every_rpc_request_carries_a_user_agent(monkeypatch):
    # PublicNode answers 403 to Python's default one; RPC_URL pointed there
    # would have blinded the reader on its first call.
    import io
    import json as _json
    sent = {}

    class Answer(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(request, timeout=0):
        sent.update(request.headers)
        return Answer(_json.dumps({"result": []}).encode())

    monkeypatch.setattr(chain, "_post", _REAL_POST)
    monkeypatch.setattr(chain.urllib.request, "urlopen", urlopen)
    chain.signatures("https://rpc.example", WALLET)
    assert sent.get("User-agent", "").startswith("MemeSol")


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


def test_a_sale_that_returned_less_than_its_fees_was_worth_nothing():
    # 9s6e dumped worthless tokens and ended each one 0.028 SOL poorer; the
    # absolute value made every one a $3.30 sale.
    dump = chain.parse_trade(tx(before=1000, after=0, sol_delta=-0.028), WALLET)
    assert dump.side == "sell"
    assert dump.value_usd(sol_price=117.0) == 0.0


def test_what_a_trade_was_worth_follows_its_side():
    buy = chain.parse_trade(tx(before=0, after=500, sol_delta=-2.0), WALLET)
    sell = chain.parse_trade(tx(before=500, after=0, sol_delta=+3.0), WALLET)
    assert buy.value_usd(sol_price=100.0) == pytest.approx(200.0)
    assert sell.value_usd(sol_price=100.0) == pytest.approx(300.0)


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


def _node(monkeypatch, sigs):
    """The real `signatures()` against a node that pages the way Solana does:
    newest first, at most `limit`, starting after `before`, stopping at `until`.
    Returns the options of every listing asked for."""
    asked = []

    def rpc(url, method, params, timeout=25):
        options = params[1]
        asked.append(dict(options))
        out, started = [], not options.get("before")
        for s in sigs:
            if not started:
                started = s == options["before"]
                continue
            if s == options.get("until"):
                break
            out.append({"signature": s, "err": None})
        return out[:options["limit"]]

    monkeypatch.setattr(chain, "_rpc", rpc)
    return asked


def test_the_backlog_is_listed_a_full_page_at_a_time(monkeypatch):
    # The listing was clamped to 100 while the backlog asked for 1000.
    asked = _node(monkeypatch, [f"s{i}" for i in range(5, 0, -1)])
    chain.unread("rpc", WALLET, since="s1")
    assert asked[0]["limit"] == chain.PAGE == 1000


def test_a_backlog_over_a_hundred_starts_from_its_oldest(monkeypatch):
    # The node answers with the NEWEST `limit` after the cursor. Clamped to a
    # hundred, a wallet 150 behind started its walk at s51, and the cursor
    # stepped over s1-s50 for good - a sell among them is never copied.
    _node(monkeypatch, [f"s{i}" for i in range(150, 0, -1)] + ["s0"])
    read = _reads(monkeypatch)
    trades, cursor, stuck, behind = chain.new_trades("rpc", WALLET, since="s0")
    assert read[0] == "s1"
    assert [t.signature for t in trades][0] == "s1"
    assert (cursor, behind, stuck) == ("s10", 140, "")


def test_a_backlog_out_of_reach_is_said_not_skipped_quietly(monkeypatch):
    monkeypatch.setattr(chain, "PAGE", 10)
    _node(monkeypatch, [f"s{i}" for i in range(80, 0, -1)] + ["s0"])
    _reads(monkeypatch)
    _, _, stuck, _ = chain.new_trades("rpc", WALLET, since="s0")
    assert "out of reach" in stuck


def test_a_backlog_longer_than_a_page_is_followed_back_page_by_page(monkeypatch):
    monkeypatch.setattr(chain, "PAGE", 10)
    _node(monkeypatch, [f"s{i}" for i in range(35, 0, -1)] + ["s0"])
    rows, complete = chain.unread("rpc", WALLET, since="s0")
    assert complete and len(rows) == 35
    assert rows[-1]["signature"] == "s1"


def test_a_backlog_beyond_the_last_page_says_so(monkeypatch):
    monkeypatch.setattr(chain, "PAGE", 10)
    _node(monkeypatch, [f"s{i}" for i in range(80, 0, -1)] + ["s0"])
    rows, complete = chain.unread("rpc", WALLET, since="s0", pages=5)
    assert not complete and len(rows) == 50


def test_a_wallet_seen_for_the_first_time_starts_from_now(monkeypatch):
    # Its history is not mine to copy.
    sigs = [f"s{i}" for i in range(25, 0, -1)]
    _feed(monkeypatch, sigs)
    trades, cursor, _, _ = chain.new_trades("rpc", WALLET)
    assert cursor == "s25"
    assert [t.signature for t in trades] == [f"s{i}" for i in range(16, 26)]


# --- token-for-token swaps -----------------------------------------------------

OTHER = "PEPEtoken1111111111111111111111111111111111"


def test_a_token_for_token_swap_becomes_a_sell_and_a_buy():
    # Found Hpo7 and Found CAcP trade this way a lot; it was "too much moved".
    swap = tx_legs({MINT: 1000.0, OTHER: 0.0}, {MINT: 750.0, OTHER: 5000.0},
                   native_delta=-0.00002)
    assert chain.parse_trade(swap, WALLET) is None
    sell, buy = chain.parse_swap(swap, WALLET)
    assert (sell.side, sell.mint, sell.fraction, sell.quote) == ("sell", MINT, 0.25, OTHER)
    assert (buy.side, buy.mint, buy.quote, buy.quote_amount) == ("buy", OTHER, MINT, 250.0)
    assert sell.fee_sol > 0 and buy.fee_sol == 0      # the fee counted once


def test_leaving_a_position_by_swapping_it_away_is_a_full_exit():
    swap = tx_legs({MINT: 1000.0}, {OTHER: 5000.0}, native_delta=-0.00002)
    sell = chain.parse_swap(swap, WALLET)[0]
    assert sell.side == "sell" and sell.fraction == 1.0


def test_two_tokens_moving_the_same_way_is_not_a_swap():
    # Adding or removing liquidity, not a position change I can mirror.
    both_out = tx_legs({MINT: 1000.0, OTHER: 1000.0}, {MINT: 500.0, OTHER: 500.0},
                       native_delta=-0.00002)
    assert chain.parse_swap(both_out, WALLET) == []


def test_two_tokens_beside_a_real_sol_leg_are_still_ambiguous():
    mixed = tx_legs({MINT: 1000.0}, {OTHER: 5000.0}, native_delta=-1.5)
    assert chain.parse_swap(mixed, WALLET) == []


def test_a_single_token_trade_carries_its_quote():
    paid_sol = tx_legs({}, {MINT: 10.0}, native_delta=-0.5)
    paid_usdc = tx_legs({chain.USDC: 400.0}, {chain.USDC: 100.0, MINT: 10.0},
                        native_delta=-0.00001)
    assert chain.parse_swap(paid_sol, WALLET)[0].quote == "SOL"
    assert chain.parse_swap(paid_usdc, WALLET)[0].quote == "USDC"


def test_a_token_for_token_leg_is_valued_at_the_other_tokens_price(monkeypatch):
    from sol import store
    conn = store.connect(":memory:")
    swap = tx_legs({MINT: 1000.0}, {MINT: 750.0, OTHER: 5000.0}, native_delta=-0.00002)
    sell, buy = chain.parse_swap(swap, WALLET)
    chain.record(conn, sell, sol_price=150.0, quote_prices={OTHER: 0.002})
    chain.record(conn, buy, sol_price=150.0, quote_prices={})
    rows = {r["event_type"]: r for r in store.rows(conn, "SELECT * FROM target_activity")}
    assert rows["sell"]["cost_usd"] == pytest.approx(10.0)     # 5000 x $0.002
    assert rows["sell"]["quote"] == OTHER
    assert rows["buy"]["cost_usd"] == 0.0                      # unknown stays 0


# --- the dashboard can see how each read went ------------------------------------

def _watched(monkeypatch, *, stuck="", behind=0):
    from sol import store, wallets
    conn = store.connect(":memory:")
    wallets.add(conn, WALLET, label="T")
    monkeypatch.setattr(chain, "new_trades",
                        lambda url, wallet, since="", max_transactions=10, min_sol=0:
                        ([], "sig9", stuck, behind))
    return conn


def _target(conn):
    from sol import store
    return store.row(conn, "SELECT * FROM targets WHERE address = ?", (WALLET,))


def test_a_clean_read_is_stamped_on_the_target(monkeypatch):
    # Whether a wallet was being read at all lived only in the runner's log.
    conn = _watched(monkeypatch)
    chain.watch(conn, "rpc", WALLET, sol_price=150.0)
    target = _target(conn)
    assert target["chain_read_at"] and target["chain_note"] == ""


def test_a_read_that_stopped_short_says_why_on_the_target(monkeypatch):
    conn = _watched(monkeypatch, stuck="stopped before s2: RPC getTransaction: HTTP 429")
    chain.watch(conn, "rpc", WALLET, sol_price=150.0)
    assert "429" in _target(conn)["chain_note"]


def test_a_backlog_is_on_the_target_while_it_drains(monkeypatch):
    conn = _watched(monkeypatch, behind=140)
    chain.watch(conn, "rpc", WALLET, sol_price=150.0)
    assert _target(conn)["chain_note"] == "catching up, 140 to read"


def test_a_refused_listing_keeps_the_time_of_the_last_good_read(monkeypatch):
    conn = _watched(monkeypatch)
    chain.watch(conn, "rpc", WALLET, sol_price=150.0)
    before = _target(conn)["chain_read_at"]
    chain.note_read(conn, WALLET, "RPC getSignaturesForAddress: HTTP 429", read=False)
    target = _target(conn)
    assert target["chain_read_at"] == before and "429" in target["chain_note"]


# --- a failed transaction costs no place in the window -----------------------------

def test_a_burst_of_failed_transactions_does_not_hold_a_sell_back(monkeypatch):
    # A2Dn's bot fired 164 transactions in a minute, 162 of them failed. Ten
    # places a pass, the sell in the middle of them waited sixteen passes.
    listed = (["s9"] + [f"f{i}" for i in range(162)] + ["s1", "s0"])   # newest first
    def signatures(url, wallet, limit=20, until="", before=""):
        out = []
        for s in listed:
            if s == until:
                break
            out.append({"signature": s, "err": {"x": 1} if s.startswith("f") else None})
        return out[:limit]
    monkeypatch.setattr(chain, "signatures", signatures)
    read = _reads(monkeypatch)
    trades, cursor, stuck, behind = chain.new_trades("rpc", WALLET, since="s0")
    assert read == ["s1", "s9"]                       # the failed ones are never read
    assert [t.signature for t in trades] == ["s1", "s9"]
    assert (cursor, behind, stuck) == ("s9", 0, "")


def test_the_window_still_reads_at_most_its_share(monkeypatch):
    listed = [f"s{i}" for i in range(25, 0, -1)] + ["s0"]
    _feed(monkeypatch, listed)
    trades, cursor, _, behind = chain.new_trades("rpc", WALLET, since="s0",
                                                 max_transactions=10)
    assert len(trades) == 10 and (cursor, behind) == ("s10", 15)


# --- a connection that drops mid-answer ------------------------------------------

def test_a_connection_dropped_mid_answer_is_a_failed_read_not_a_dead_cycle(monkeypatch):
    # urllib wraps a failure to connect, not a connection that drops while the
    # answer is read: RemoteDisconnected arrived raw, went past every stage's
    # guard, and ended the cycle at 22:32 - no exits, no copies that pass.
    import http.client

    def urlopen(request, timeout=0):
        raise http.client.RemoteDisconnected("Remote end closed connection without response")

    monkeypatch.setattr(chain, "_post", _REAL_POST)
    monkeypatch.setattr(chain.urllib.request, "urlopen", urlopen)
    with pytest.raises(MemeSolError, match="RemoteDisconnected"):
        chain.signatures("https://rpc.example", WALLET)


def test_an_answer_cut_short_is_a_failed_read_too(monkeypatch):
    import http.client

    class Cut:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, *a):
            raise http.client.IncompleteRead(b"{", 100)

    monkeypatch.setattr(chain, "_post", _REAL_POST)
    monkeypatch.setattr(chain.urllib.request, "urlopen", lambda r, timeout=0: Cut())
    with pytest.raises(MemeSolError, match="IncompleteRead"):
        chain.signatures("https://rpc.example", WALLET)


def test_a_listing_gives_up_long_before_it_can_stall_the_loop(monkeypatch):
    # 25s per hung listing, four wallets in a row: 100s with no exit and no copy.
    asked = {}

    def post(url, payload, what, timeout=0):
        asked["timeout"] = timeout
        return {"result": []}

    monkeypatch.setattr(chain, "_post", post)
    chain.signatures("rpc", WALLET)
    assert asked["timeout"] <= 10
