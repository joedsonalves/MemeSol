"""Reading an EVM target off its RPC (ADR 006): logs, receipts, balances."""

from __future__ import annotations

import pytest

from sol import chain as solchain
from sol import evm, store

W = "0x7e3ba68c49561aae7c23c1d20fef0f1d7615a3ad"
OTHER = "0x50f27cdb650879a41fb07038bf2b818845c20e17"
POOL = "0x1111111111111111111111111111111111111111"
RELAYER = "0x2222222222222222222222222222222222222222"
TOKEN = "0x39dbed3a0000000000000000000000000000aaaa"
TOKEN2 = "0xc4f730330000000000000000000000000000bbbb"
WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
USDG = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
E18 = 10 ** 18


def pad(address):
    return "0x" + "0" * 24 + address[2:]


def transfer(token, frm, to, raw, tx="0xtx1", block=100, index=0):
    return {"address": token, "topics": [evm.TRANSFER, pad(frm), pad(to)],
            "data": hex(raw), "transactionHash": tx, "blockNumber": hex(block),
            "logIndex": hex(index)}


def weth_event(kind, raw, holder=POOL):
    return {"address": WETH, "topics": [kind, pad(holder)], "data": hex(raw)}


def receipt(logs, status=1, sender=W, tx="0xtx1", gas=0, price=0):
    return {"transactionHash": tx, "status": hex(status), "from": sender, "logs": logs,
            "gasUsed": hex(gas), "effectiveGasPrice": hex(price)}


def parse(rc, **kw):
    kw.setdefault("native_wei", None)
    kw.setdefault("token_decimals", {TOKEN: 18, TOKEN2: 18, WETH: 18, USDG: 6})
    kw.setdefault("balances_before", {})
    kw.setdefault("timestamp", 1_790_000_000)
    kw.setdefault("min_eth", 0.001)
    return evm.parse(rc, W, "robinhood", **kw)


def test_a_buy_paid_in_native_eth_is_a_buy_of_that_token():
    rc = receipt([transfer(TOKEN, POOL, W, 1_000 * E18)])
    (trade,) = parse(rc, native_wei=-2 * E18, balances_before={TOKEN: 0})
    assert (trade.side, trade.mint, trade.amount, trade.quote) == ("buy", TOKEN, 1000.0, "ETH")
    assert trade.sol_delta == pytest.approx(-2.0)
    assert trade.fraction is None                      # a first buy has no fraction


def test_a_sell_paid_by_an_internal_call_is_read_off_the_balance():
    # Native ETH has no log: the router pays the wallet by an internal call.
    rc = receipt([transfer(TOKEN, W, POOL, 250 * E18)])
    (trade,) = parse(rc, native_wei=int(0.8 * E18), balances_before={TOKEN: 1_000 * E18})
    assert (trade.side, trade.fraction) == ("sell", 0.25)
    assert trade.balance_before == 1000.0 and trade.balance_after == 750.0
    assert trade.value_usd(2600.0) == pytest.approx(0.8 * 2600.0)


def test_a_buy_paid_in_usdg_carries_its_dollars():
    rc = receipt([transfer(USDG, W, POOL, 500 * 10 ** 6), transfer(TOKEN, POOL, W, 10 * E18)])
    (trade,) = parse(rc, native_wei=0, balances_before={TOKEN: 0})
    assert (trade.side, trade.quote) == ("buy", "USDG")
    assert trade.value_usd(2600.0) == pytest.approx(500.0)


def test_weth_counts_as_eth_the_way_wsol_counts_as_sol():
    rc = receipt([transfer(WETH, W, POOL, E18), transfer(TOKEN, POOL, W, 10 * E18)])
    (trade,) = parse(rc, native_wei=0, balances_before={TOKEN: 0})
    assert trade.quote == "ETH" and trade.sol_delta == pytest.approx(-1.0)


def test_an_airdrop_is_not_a_trade():
    # 29 transfers in over eight hours on one finalist; every one a drop to
    # sixty wallets at once, paid for by nobody.
    rc = receipt([transfer(TOKEN, RELAYER, W, 10 ** 16)], sender=RELAYER)
    assert parse(rc, native_wei=0) == []


def test_a_sponsored_trade_is_still_the_wallets_trade():
    # EIP-7702 accounts can have their trades sent by someone else; the test
    # is the wallet's balances, never who sent the transaction.
    rc = receipt([transfer(TOKEN, POOL, W, 10 * E18)], sender=RELAYER, gas=10 ** 6, price=10 ** 9)
    (trade,) = parse(rc, native_wei=-E18, balances_before={TOKEN: 0})
    assert trade.side == "buy" and trade.fee_sol == 0.0     # it paid no gas


def test_a_token_for_token_swap_is_a_sell_and_a_buy():
    rc = receipt([transfer(TOKEN, W, POOL, 30_000 * E18),
                  transfer(TOKEN2, POOL, W, 161_548 * E18)])
    sell, buy = parse(rc, native_wei=0,
                      balances_before={TOKEN: 60_000 * E18, TOKEN2: 0})
    assert (sell.side, sell.mint, sell.fraction, sell.quote) == ("sell", TOKEN, 0.5, TOKEN2)
    assert (buy.side, buy.mint, buy.quote_amount) == ("buy", TOKEN2, 30_000.0)


def test_when_the_node_forgot_the_balance_the_wrapped_eth_is_the_estimate():
    # A backlog after the bot was off: the state is gone, the receipt is not.
    rc = receipt([transfer(TOKEN, W, POOL, 100 * E18),
                  weth_event(evm.WETH_WITHDRAWAL, int(0.5 * E18))])
    (trade,) = parse(rc, native_wei=None)
    assert trade.side == "sell" and trade.sol_delta == pytest.approx(0.5)


def test_a_balance_the_node_no_longer_has_is_unknown_not_zero():
    # "Held none" would make a top-up of an old bag read as a new position.
    rc = receipt([transfer(TOKEN, POOL, W, 10 * E18)])
    (trade,) = parse(rc, native_wei=-E18, balances_before={})
    assert trade.balance_before is None and trade.fraction is None


def test_a_failed_transaction_changed_nothing():
    rc = receipt([transfer(TOKEN, POOL, W, 10 * E18)], status=0)
    assert parse(rc, native_wei=-E18) == []


# --- one pass over the node --------------------------------------------------------

class Node:
    """A fake EVM node: blocks, logs, receipts, balances - enough to walk."""

    def __init__(self, tip=200, logs=(), receipts=None, balances=None, fail=None):
        self.tip, self.logs = tip, list(logs)
        self.receipts = receipts or {}
        self.balances = balances or {}
        self.fail = fail or set()
        self.asked = []

    def answer(self, method, params):
        self.asked.append((method, params))
        if method in self.fail:
            return None, {"code": -32000, "message": f"{method} refused"}
        if method == "eth_blockNumber":
            return hex(self.tip), None
        if method == "eth_getLogs":
            f = params[0]
            lo, hi = int(f["fromBlock"], 16), int(f["toBlock"], 16)
            wanted = {t.lower() for t in (f["topics"][1] or f["topics"][2])}
            side = 1 if f["topics"][1] else 2
            return [l for l in self.logs if lo <= int(l["blockNumber"], 16) <= hi
                    and l["topics"][side].lower() in wanted], None
        if method == "eth_getTransactionReceipt":
            return self.receipts.get(params[0]), None
        if method == "eth_getBlockByNumber":
            return {"timestamp": hex(1_790_000_000 + int(params[0], 16))}, None
        if method == "eth_getBalance":
            return hex(self.balances.get((params[0], int(params[1], 16)), 0)), None
        if method == "eth_call":
            data, to = params[0]["data"], params[0]["to"]
            if data == evm.DECIMALS:
                return hex(18), None
            return hex(self.balances.get((to, int(params[1], 16) if params[1] != "latest" else "latest"), 0)), None
        return None, {"message": f"unknown {method}"}


def serve(monkeypatch, node):
    def post(url, payload, what, timeout=0):
        if isinstance(payload, list):
            return [{"id": p["id"], **dict(zip(("result", "error"),
                                               node.answer(p["method"], p["params"])))}
                    for p in payload]
        result, error = node.answer(payload["method"], payload["params"])
        return {"result": result, "error": error} if error else {"result": result}
    monkeypatch.setattr(solchain, "_post", post)
    evm._decimals.clear()


@pytest.fixture()
def conn():
    connection = store.connect(":memory:")
    connection.execute(
        "INSERT INTO targets (address, label, active, allocation_usd, mirror_mode, added_at, "
        "chain, last_block) VALUES (?, 'RH', 1, 0, 'proportional', 1, 'robinhood', 150)", (W,))
    yield connection
    connection.close()


def targets(conn):
    return store.rows(conn, "SELECT * FROM targets WHERE chain = 'robinhood'")


def test_a_pass_records_the_trade_on_its_chain_and_moves_the_cursor(conn, monkeypatch):
    buy = transfer(TOKEN, POOL, W, 1_000 * E18, tx="0xbuy", block=180)
    node = Node(tip=200, logs=[buy], receipts={"0xbuy": receipt([buy], tx="0xbuy")},
                balances={(W, 179): 5 * E18, (W, 180): 3 * E18})
    serve(monkeypatch, node)
    result = evm.watch(conn, "rpc", "robinhood", targets(conn), eth_price=2600.0,
                       min_eth=0.001)
    row = store.row(conn, "SELECT * FROM target_activity")
    assert result["new"] == 1 and result["stuck"] == ""
    assert (row["chain"], row["event_type"], row["token_address"]) == ("robinhood", "buy", TOKEN)
    assert row["cost_usd"] == pytest.approx(2 * 2600.0)
    assert targets(conn)[0]["last_block"] == 200


def test_every_target_is_asked_for_in_one_filter_each_way(conn, monkeypatch):
    conn.execute("INSERT INTO targets (address, label, active, allocation_usd, mirror_mode, "
                 "added_at, chain, last_block) VALUES (?, 'B', 1, 0, 'proportional', 1, "
                 "'robinhood', 150)", (OTHER,))
    node = Node(tip=200)
    serve(monkeypatch, node)
    evm.watch(conn, "rpc", "robinhood", targets(conn), eth_price=2600.0, min_eth=0.001)
    filters = [p[0]["topics"] for m, p in node.asked if m == "eth_getLogs"]
    assert len(filters) == 2
    assert {pad(W), pad(OTHER)} == set(filters[0][1]) == set(filters[1][2])


def test_a_node_that_cannot_answer_keeps_the_cursor(conn, monkeypatch):
    # Recording is idempotent; skipping is not. A range not read is read again.
    buy = transfer(TOKEN, POOL, W, E18, tx="0xbuy", block=180)
    node = Node(tip=200, logs=[buy], receipts={}, fail={"eth_getTransactionReceipt"})
    serve(monkeypatch, node)
    result = evm.watch(conn, "rpc", "robinhood", targets(conn), eth_price=2600.0,
                       min_eth=0.001)
    assert "stopped at block 151" in result["stuck"]
    assert targets(conn)[0]["last_block"] == 150


def test_a_long_backlog_is_read_a_range_at_a_time(conn, monkeypatch):
    monkeypatch.setattr(evm, "MAX_RANGE", 20)
    node = Node(tip=200)
    serve(monkeypatch, node)
    result = evm.watch(conn, "rpc", "robinhood", targets(conn), eth_price=2600.0,
                       min_eth=0.001)
    assert targets(conn)[0]["last_block"] == 170 and result["behind"] == 30


def test_a_target_seen_for_the_first_time_starts_minutes_back(conn, monkeypatch):
    conn.execute("UPDATE targets SET last_block = 0")
    node = Node(tip=10_000)
    serve(monkeypatch, node)
    evm.watch(conn, "rpc", "robinhood", targets(conn), eth_price=2600.0, min_eth=0.001)
    first = next(p[0] for m, p in node.asked if m == "eth_getLogs")
    assert int(first["fromBlock"], 16) == 10_000 - evm.FIRST_LOOKBACK + 1
