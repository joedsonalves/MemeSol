"""What the mirror must refuse, and why each refusal exists."""

from __future__ import annotations

import pytest

from sol import mirror, positions, store, wallets
from sol.settings import FIELDS, Settings

TARGET = "83kvTTxTJN5UDUTE2qutkVNqRmx2qkabNhPx8smLdsbN"
TOKEN = "9oXA1VWKNiYDYa6VKHBFFBBvZdvuhw1b2eD5Aka7YrVt"


def make_settings(**overrides):
    values = {f.key: f.default for f in FIELDS}
    values.update({k.upper(): v for k, v in overrides.items()})
    return Settings(values)


@pytest.fixture()
def conn():
    connection = store.connect(":memory:")
    wallets.add(connection, TARGET, label="Target 1")
    yield connection
    connection.close()


def add_event(conn, *, event_type="buy", token=TOKEN, tx="tx1", age_sec=10,
              amount=1000.0, cost=500.0, price=0.5):
    store.insert(conn, "target_activity", {
        "tx_hash": tx, "address": TARGET, "event_type": event_type,
        "token_address": token, "symbol": "FLAME", "token_amount": amount,
        "cost_usd": cost, "price_usd": price, "timestamp": store.now() - age_sec,
        "seen_at": store.now(),
    })


def test_a_fresh_buy_becomes_a_trigger(conn):
    add_event(conn)
    triggers = mirror.scan(conn, make_settings(), check_safety=False)
    assert len(triggers) == 1
    assert triggers[0].token_address == TOKEN
    assert triggers[0].ticket_usd == 50.0


def test_a_small_buy_is_below_the_conviction_floor(conn):
    add_event(conn, cost=20.0)
    assert mirror.scan(conn, make_settings(min_target_buy_usd=150), check_safety=False) == []
    assert mirror.recent_skips(conn)[0]["reason"] == "below_conviction"


def test_a_big_buy_clears_the_conviction_floor(conn):
    add_event(conn, cost=2000.0)
    assert len(mirror.scan(conn, make_settings(min_target_buy_usd=150), check_safety=False)) == 1


def test_a_conviction_floor_of_zero_copies_every_size(conn):
    add_event(conn, cost=1.0)
    assert len(mirror.scan(conn, make_settings(min_target_buy_usd=0), check_safety=False)) == 1


def test_a_transfer_in_is_never_copied(conn):
    # An airdrop looks exactly like a buy in the stream and means nothing.
    add_event(conn, event_type="transferIn")
    assert mirror.scan(conn, make_settings(), check_safety=False) == []


def test_a_sell_is_not_a_buy_signal(conn):
    add_event(conn, event_type="sell")
    assert mirror.scan(conn, make_settings(), check_safety=False) == []


def test_a_stale_signal_is_dropped_not_chased(conn):
    add_event(conn, age_sec=600)
    assert mirror.scan(conn, make_settings(max_signal_age_sec=120), check_safety=False) == []
    assert mirror.recent_skips(conn)[0]["reason"] == "too_late"


def test_age_zero_means_never_drop(conn):
    add_event(conn, age_sec=99999)
    assert len(mirror.scan(conn, make_settings(max_signal_age_sec=0), check_safety=False)) == 1


def test_a_token_already_held_is_not_bought_again(conn):
    positions.open_position(conn, token_address=TOKEN, symbol="FLAME", qty=1,
                            entry_price=1, entry_cost_usd=50)
    add_event(conn)
    assert mirror.scan(conn, make_settings(), check_safety=False) == []
    assert mirror.recent_skips(conn)[0]["reason"] == "already_holding"


def test_the_position_cap_refuses_and_says_so(conn):
    for i in range(2):
        positions.open_position(conn, token_address=f"held{i}", symbol="X", qty=1,
                                entry_price=1, entry_cost_usd=10)
    add_event(conn)
    assert mirror.scan(conn, make_settings(max_open_positions=2), check_safety=False) == []
    assert mirror.recent_skips(conn)[0]["reason"] == "position_cap"


def test_the_daily_cap_counts_what_was_spent_not_what_is_still_held(conn):
    # The bug this encodes: a position half sold still spent its full ticket.
    pid = positions.open_position(conn, token_address="other", symbol="X", qty=1000,
                                  entry_price=0.28, entry_cost_usd=280)
    positions.close(conn, pid, price=0.5, proceeds_usd=250, reason="manual", qty_sold=500)
    add_event(conn)
    assert mirror.scan(conn, make_settings(max_daily_spend_usd=300), check_safety=False) == []
    assert mirror.recent_skips(conn)[0]["reason"] == "daily_cap"


def test_a_burst_cannot_spend_the_same_capital_twice(conn):
    add_event(conn, tx="a", token="tokenA")
    add_event(conn, tx="b", token="tokenB")
    add_event(conn, tx="c", token="tokenC")
    triggers = mirror.scan(conn, make_settings(max_open_positions=2), check_safety=False)
    assert len(triggers) == 2
    assert mirror.recent_skips(conn)[0]["reason"] == "position_cap"


def test_an_unknown_mirror_mode_refuses_loudly(conn):
    conn.execute("UPDATE targets SET mirror_mode = 'telepathy' WHERE address = ?", (TARGET,))
    add_event(conn)
    assert mirror.scan(conn, make_settings(), check_safety=False) == []
    assert mirror.recent_skips(conn)[0]["reason"] == "mode_not_implemented"


def test_a_paused_target_stops_triggering(conn):
    wallets.set_active(conn, TARGET, False)
    add_event(conn)
    assert mirror.scan(conn, make_settings(), check_safety=False) == []


def test_a_handled_event_is_not_triggered_twice(conn):
    add_event(conn)
    assert len(mirror.scan(conn, make_settings(), check_safety=False)) == 1
    assert mirror.scan(conn, make_settings(), check_safety=False) == []


def test_oldest_first_so_a_burst_keeps_its_order(conn):
    add_event(conn, tx="new", token="tokenNEW", age_sec=5)
    add_event(conn, tx="old", token="tokenOLD", age_sec=60)
    triggers = mirror.scan(conn, make_settings(max_open_positions=1), check_safety=False)
    assert [t.token_address for t in triggers] == ["tokenOLD"]


# --- several targets, one token ------------------------------------------

WALLET_B = "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU"
WALLET_C = "9WzDXwBbmkg8ZTbNMqUxvQRAyrZzDsGYdLVL9zYtAWWM"


def test_three_targets_buying_the_same_token_is_still_one_stake(conn):
    # Follow three wallets and eventually all three buy the same coin within an
    # hour - they read the same feeds. Three stakes would put triple weight on
    # exactly the trade where my targets are least independent.
    wallets.add(conn, WALLET_B, label="Target 2")
    wallets.add(conn, WALLET_C, label="Target 3")
    for i, address in enumerate((TARGET, WALLET_B, WALLET_C)):
        store.insert(conn, "target_activity", {
            "tx_hash": f"tx{i}", "address": address, "event_type": "buy",
            "token_address": TOKEN, "symbol": "EMBER", "token_amount": 100.0,
            "cost_usd": 500.0, "price_usd": 0.5,
            "timestamp": store.now() - 10, "seen_at": store.now(),
        })
    triggers = mirror.scan(conn, make_settings(), check_safety=False)
    assert len(triggers) == 1
    refusals = [s for s in mirror.recent_skips(conn) if s["reason"] == "already_holding"]
    assert len(refusals) == 2


def test_the_refusal_names_which_target_already_holds_it(conn):
    wallets.add(conn, WALLET_B, label="Target 2")
    positions.open_position(conn, token_address=TOKEN, symbol="EMBER", qty=1,
                            entry_price=1, entry_cost_usd=50, source_address=TARGET)
    store.insert(conn, "target_activity", {
        "tx_hash": "txB", "address": WALLET_B, "event_type": "buy",
        "token_address": TOKEN, "symbol": "EMBER", "token_amount": 100.0,
        "cost_usd": 500.0, "price_usd": 0.5,
        "timestamp": store.now() - 10, "seen_at": store.now(),
    })
    assert mirror.scan(conn, make_settings(), check_safety=False) == []
    detail = mirror.recent_skips(conn)[0]["detail"]
    assert "Target 1" in detail          # the wallet that actually holds it
    assert "however many targets agree" in detail


def test_running_out_of_calls_is_not_a_safety_verdict(conn, monkeypatch):
    # A rate-limited token read came back as "could not read the token",
    # was recorded as a `safety` refusal, and the signal was gone for good.
    from sol import gmgn
    from sol.errors import RateLimited

    def refused(address):
        raise RateLimited("local rate budget is empty")

    monkeypatch.setattr(gmgn, "token_info", refused)
    add_event(conn)
    assert mirror.scan(conn, make_settings()) == []
    assert mirror.recent_skips(conn) == []
    assert len(mirror.unhandled(conn)) == 1

    # The next cycle, with calls to spare, copies it.
    monkeypatch.setattr(gmgn, "token_info",
                        lambda address: {"liquidity": 50000, "is_honeypot": 0})
    assert len(mirror.scan(conn, make_settings())) == 1


def test_a_chain_signal_gets_its_symbol_from_the_safety_read(conn, monkeypatch):
    # The chain gives a mint and no name, so positions opened as "AtcY...pump"
    # while the symbol was in the token read the safety check had just made.
    from sol import gmgn

    monkeypatch.setattr(gmgn, "token_info", lambda address: {
        "symbol": "FLAME", "liquidity": 50000, "is_honeypot": 0})
    add_event(conn)
    conn.execute("UPDATE target_activity SET symbol = ''")
    triggers = mirror.scan(conn, make_settings())
    assert triggers[0].symbol == "FLAME"
    assert store.row(conn, "SELECT symbol FROM target_activity")["symbol"] == "FLAME"


def test_a_refused_chain_signal_is_logged_with_its_symbol(conn, monkeypatch):
    from sol import gmgn

    monkeypatch.setattr(gmgn, "token_info", lambda address: {
        "symbol": "RUG", "liquidity": 50000, "is_honeypot": 1})
    add_event(conn)
    conn.execute("UPDATE target_activity SET symbol = ''")
    assert mirror.scan(conn, make_settings()) == []
    skip = mirror.recent_skips(conn)[0]
    assert (skip["reason"], skip["symbol"]) == ("safety", "RUG")


def _held_before(conn, before, fraction=None):
    conn.execute("UPDATE target_activity SET balance_before = ?, fraction = ?",
                 (before, fraction))


def test_a_top_up_of_an_old_position_is_not_a_new_entry(conn):
    # 3idd added 35% to 13.8M tokens it already held, and I opened a stake as
    # if it had just called a new token.
    add_event(conn, amount=4_894_714.58)
    _held_before(conn, 13_830_226.43, 0.3539)
    assert mirror.scan(conn, make_settings(), check_safety=False) == []
    assert mirror.recent_skips(conn)[0]["reason"] == "scale_in"


def test_a_scale_in_is_copied_when_i_ask_for_it(conn):
    add_event(conn, amount=4_894_714.58)
    _held_before(conn, 13_830_226.43, 0.3539)
    s = make_settings(copy_scale_ins=True)
    assert len(mirror.scan(conn, s, check_safety=False)) == 1


def test_dust_left_from_an_old_exit_does_not_make_a_buy_a_top_up(conn):
    add_event(conn, amount=1000.0)
    _held_before(conn, 0.5)
    assert len(mirror.scan(conn, make_settings(), check_safety=False)) == 1


def test_a_first_buy_is_a_new_position(conn):
    add_event(conn)
    _held_before(conn, 0.0)
    assert len(mirror.scan(conn, make_settings(), check_safety=False)) == 1



# --- the safety floor: Jupiter first, GMGN for what only GMGN knows ------------

def _sources(monkeypatch, jupiter, gmgn_info):
    from sol import gmgn, prices
    from sol.errors import BadResponse
    asked = []

    def token(mint):
        if jupiter is None:
            raise BadResponse("Jupiter does not know it")
        return jupiter

    def info(mint):
        asked.append(mint)
        return gmgn_info

    monkeypatch.setattr(prices, "token", token)
    monkeypatch.setattr(gmgn, "token_info", info)
    return asked


CLEAN_JUP = {"symbol": "FLAME", "liquidity": 50000,
             "audit": {"freezeAuthorityDisabled": True, "mintAuthorityDisabled": True}}
CLEAN_GMGN = {"symbol": "FLAME", "liquidity": 50000, "is_honeypot": 0, "rug_ratio": 0.1}


def test_a_live_freeze_authority_is_refused_without_asking_gmgn(conn, monkeypatch):
    asked = _sources(monkeypatch, {**CLEAN_JUP, "audit": {"freezeAuthorityDisabled": False}},
                     CLEAN_GMGN)
    passed, why, symbol = mirror.safety_verdict(TOKEN, make_settings())
    assert not passed and "freeze" in why and symbol == "FLAME"
    assert asked == []


def test_a_thin_pool_is_refused_on_jupiters_number_alone(conn, monkeypatch):
    asked = _sources(monkeypatch, {**CLEAN_JUP, "liquidity": 900}, CLEAN_GMGN)
    passed, why, _ = mirror.safety_verdict(TOKEN, make_settings(min_liquidity_usd=5000))
    assert not passed and "900" in why
    assert asked == []


def test_gmgn_still_has_the_last_word_on_a_honeypot(conn, monkeypatch):
    asked = _sources(monkeypatch, CLEAN_JUP, {**CLEAN_GMGN, "is_honeypot": 1})
    passed, why, _ = mirror.safety_verdict(TOKEN, make_settings())
    assert (passed, why) == (False, "honeypot")
    assert asked == [TOKEN]


def test_a_token_jupiter_does_not_know_is_judged_by_gmgn_alone(conn, monkeypatch):
    _sources(monkeypatch, None, {**CLEAN_GMGN, "liquidity": 1000})
    passed, why, symbol = mirror.safety_verdict(TOKEN, make_settings(min_liquidity_usd=5000))
    assert not passed and "1,000" in why and symbol == "FLAME"


def test_both_clean_is_a_pass(conn, monkeypatch):
    _sources(monkeypatch, CLEAN_JUP, CLEAN_GMGN)
    assert mirror.safety_verdict(TOKEN, make_settings()) == (True, "ok", "FLAME")


def test_a_target_buying_the_token_it_created_is_not_copied(conn, monkeypatch):
    # A candidate with $58k of realised profit in a week had launched eleven
    # tokens and was trading one of them. Copying that buy makes me the exit.
    asked = _sources(monkeypatch, {**CLEAN_JUP, "dev": TARGET}, CLEAN_GMGN)
    passed, why, _ = mirror.safety_verdict(TOKEN, make_settings(), buyer=TARGET)
    assert not passed and "created this token" in why
    assert asked == []


def test_someone_elses_token_is_judged_as_usual(conn, monkeypatch):
    _sources(monkeypatch, {**CLEAN_JUP, "dev": "SomeoneElse"}, CLEAN_GMGN)
    assert mirror.safety_verdict(TOKEN, make_settings(), buyer=TARGET)[0]


def test_the_mirror_says_who_is_buying(conn, monkeypatch):
    _sources(monkeypatch, {**CLEAN_JUP, "dev": TARGET}, CLEAN_GMGN)
    add_event(conn)
    assert mirror.scan(conn, make_settings()) == []
    skip = mirror.recent_skips(conn)[0]
    assert skip["reason"] == "safety" and "created this token" in skip["detail"]
