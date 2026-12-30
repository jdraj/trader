import pytest

from trader import automation, db, market, paper, strategies
from trader.errors import TraderError
from trader.strategy import Costs, costs_for

FREE = Costs(per_order=0, percent=0, per_unit=0, slippage_bps=0)


@pytest.fixture
def acct(fake_market):
    return paper.create_account("Test", "USD", 10_000, FREE)["id"]


def roles(a, status="open"):
    return {o["role"]: o for o in paper.orders(a) if o["status"] == status}


def test_market_order_fills_now_and_round_trip_counts_costs(fake_market):
    a = paper.create_account("Costs", "USD", 10_000, Costs(per_order=1, percent=0.1, per_unit=0, slippage_bps=10))["id"]
    o = paper.place(a, "AAPL", "buy", "market", 10)
    assert o["status"] == "filled" and o["fill_price"] == pytest.approx(100.1) and o["fees"] == pytest.approx(2.001)
    c = paper.close_position(a, "AAPL")
    x = paper.account(a)
    assert not x["positions"] and x["cash"] == pytest.approx(10_000 + c["realized"] - o["fees"])


def test_closed_market_waits_and_never_uses_an_old_price(fake_market, acct):
    fake_market.sleep(3600)
    assert paper.place(acct, "AAPL", "buy", "market", 1)["status"] == "open"
    paper.process("AAPL")
    assert paper.account(acct)["positions"] == []
    fake_market.rows += [(100,) * 4] * 60 + [(107, 108, 106, 107)]
    fake_market.sleep(60)
    paper.process("AAPL")
    assert paper.orders(acct)[0]["fill_price"] == 107


def test_limit_ignores_lows_from_before_the_order(fake_market, acct):
    fake_market.bar(100, 100, 80, 100)
    paper.place(acct, "AAPL", "buy", "limit", 1, 90)
    paper.process("AAPL")
    assert roles(acct)["entry"]["status"] == "open"
    fake_market.bar(95, 96, 89, 95)
    paper.process("AAPL")
    assert roles(acct, "filled")["entry"]["fill_price"] == 90


def test_bracket_stop_fills_and_cancels_target(fake_market, acct):
    paper.place(acct, "AAPL", "buy", "market", 10, stop_loss=95, take_profit=110)
    assert set(roles(acct)) == {"stop", "target"}
    fake_market.bar(100, 111, 94, 100)  # touches both: assume the loss
    paper.process("AAPL")
    x = paper.account(acct)
    assert x["cash"] == 9950 and not x["positions"] and roles(acct) == {}
    assert roles(acct, "cancelled")["target"]


def test_catches_up_bar_by_bar_after_a_break(fake_market, acct):
    paper.place(acct, "AAPL", "buy", "market", 10, stop_loss=95, take_profit=110)
    for b in [(100, 101, 99, 100), (100, 112, 100, 111), (111, 111, 90, 90)]:
        fake_market.bar(*b)
    paper.process("AAPL")
    assert roles(acct, "filled")["target"]["fill_price"] == 110


def test_no_borrowing_long_or_short(fake_market, acct):
    for side in ("buy", "sell"):
        with pytest.raises(TraderError, match="buying power"):
            paper.place(acct, "AAPL", side, "market", 101)
    paper.place(acct, "AAPL", "sell", "market", 100)
    with pytest.raises(TraderError, match="buying power"):
        paper.place(acct, "MSFT", "buy", "market", 10)
    fake_market.bar(100, 100, 90, 90)
    paper.process("AAPL")
    assert paper.account(acct)["equity"] == 11_000
    paper.close_position(acct, "AAPL")
    assert paper.account(acct)["cash"] == 11_000


def test_partial_sell_shrinks_protection_and_flip_removes_it(fake_market, acct):
    paper.place(acct, "AAPL", "buy", "market", 10, stop_loss=95)
    paper.place(acct, "AAPL", "sell", "market", 4)
    assert roles(acct)["stop"]["qty"] == 6
    paper.place(acct, "AAPL", "sell", "market", 9)
    x = paper.account(acct)
    assert x["positions"][0]["qty"] == -3 and roles(acct) == {}


def test_protect_moves_levels_and_checks_sides(fake_market, acct):
    paper.place(acct, "AAPL", "buy", "market", 10, stop_loss=95, take_profit=110)
    paper.protect(acct, "AAPL", 97, None)
    assert set(roles(acct)) == {"stop"} and roles(acct)["stop"]["price"] == 97
    with pytest.raises(TraderError, match="below"):
        paper.protect(acct, "AAPL", 105, None)
    assert roles(acct)["stop"]["price"] == 97


def test_wrong_currency_and_bad_inputs(fake_market, acct):
    for kw in ({"qty": 0}, {"qty": 1.00005}, {"qty": 0.04}, {"qty": float("nan")}, {"qty": 1, "stop_loss": 120}, {"qty": 1, "take_profit": 90}):
        with pytest.raises(TraderError):
            paper.place(acct, "AAPL", "buy", "market", **kw)
    fake_market.currency = "MYR"
    with pytest.raises(TraderError, match="MYR"):
        paper.place(acct, "1155.KL", "buy", "market", 100)


def test_equity_history(fake_market, acct):
    paper.place(acct, "AAPL", "buy", "market", 10)
    fake_market.rows.append((110,) * 4)
    fake_market.sleep(400)
    paper.tick()
    assert [p["value"] for p in paper.history(acct)] == [10_000, 10_100]


ABOVE = lambda v: {"conditions": [{"left": {"kind": "price", "field": "close"}, "op": "above", "right": {"kind": "number", "value": v}}]}


def test_automation_trades_new_bars_only_and_can_be_stopped(fake_market, acct):
    spec = strategies.parse({"entry": ABOVE(99), "exit": ABOVE(200), "stop": {"type": "percent", "value": 10}, "sizing": {"type": "equity_percent", "value": 50}})
    s = strategies.save("Test", spec, "you")
    for _ in range(3):
        fake_market.bar(100, 100, 100, 100)
    auto = automation.start(s["id"], acct, "AAPL", "1m")
    automation.tick()
    assert not paper.account(acct)["positions"]
    with pytest.raises(TraderError, match="already trades"):
        automation.start(s["id"], acct, "AAPL", "1m")
    fake_market.bar(100, 100, 100, 100)
    automation.tick()
    p = paper.account(acct)["positions"][0]
    assert p["qty"] == 50 and roles(acct)["stop"]["price"] == 90
    fake_market.bar(250, 250, 250, 250)
    fake_market.bar(250, 250, 250, 250)
    automation.tick()
    assert not paper.account(acct)["positions"]
    assert automation.stop(auto["id"]) == 1
    fake_market.bar(100, 100, 100, 100)
    fake_market.bar(100, 100, 100, 100)
    automation.tick()
    assert not paper.account(acct)["positions"]


def test_ai_code_needs_approval_of_that_exact_code():
    code = "def signals(df, ta):\n    return df.close > 0, df.close < 0\n"
    s = strategies.save("AI", strategies.parse({"kind": "python", "code": code}), "ai")
    with pytest.raises(TraderError, match="approve"):
        strategies.runnable(s["id"])
    strategies.save("AI", strategies.parse(s["spec"]), "you", s["id"])
    assert strategies.runnable(s["id"])
    strategies.save("AI", strategies.parse({"kind": "python", "code": code + "# changed"}), "ai", s["id"])
    with pytest.raises(TraderError, match="approve"):
        strategies.runnable(s["id"])


def test_deleting_an_account_removes_everything(fake_market, acct):
    paper.place(acct, "AAPL", "buy", "market", 1, stop_loss=90)
    paper.delete_account(acct)
    assert not db.rows("SELECT * FROM orders") and not db.rows("SELECT * FROM positions")


def test_share_fees_do_not_apply_to_crypto_or_forex():
    shares = Costs(per_order=3)
    assert [costs_for(s, shares).per_order for s in ("AAPL", "BRK-B", "1155.KL", "BTC-USD", "MYR=X")] == [3, 3, 3, 0, 0]


def test_parts_of_a_us_share(fake_market, acct):
    o = paper.place(acct, "AAPL", "buy", "market", 0.1234, stop_loss=90)
    assert o["status"] == "filled" and roles(acct)["stop"]["qty"] == 0.1234
    paper.place(acct, "AAPL", "sell", "market", 0.0234)  # less than the least value, but it only sells what is held
    assert paper.account(acct)["positions"][0]["qty"] == 0.1 and roles(acct)["stop"]["qty"] == 0.1
    paper.close_position(acct, "AAPL")
    x = paper.account(acct)
    assert not x["positions"] and not roles(acct) and x["cash"] == pytest.approx(10_000)


def test_parts_of_a_share_have_a_least_value_and_are_never_short(fake_market, acct):
    with pytest.raises(TraderError, match="at least USD 5"):
        paper.place(acct, "AAPL", "buy", "limit", 0.05, 99)
    with pytest.raises(TraderError, match="sold short"):
        paper.place(acct, "AAPL", "sell", "market", 0.5)
    paper.place(acct, "AAPL", "buy", "market", 0.5)
    with pytest.raises(TraderError, match="sold short"):
        paper.place(acct, "AAPL", "sell", "market", 0.75)
    paper.place(acct, "AAPL", "sell", "limit", 0.5, 105)
    paper.close_position(acct, "AAPL")
    fake_market.bar(106, 106, 106, 106)
    paper.process("AAPL")  # the shares were sold in the meantime
    assert "sold short" in roles(acct, "rejected")["entry"]["reason"] and not paper.account(acct)["positions"]


@pytest.mark.parametrize("symbol,currency,kind,parts", [("AAPL", "USD", "stock", True), ("BRK-B", "USD", "stock", True), ("SPY", "USD", "etf", True), ("CSPX.L", "USD", "etf", False),
                                                        ("1155.KL", "MYR", "stock", False), ("^GSPC", "USD", "index", False), ("BTC-USD", "USD", "crypto", False)])
def test_which_symbols_come_in_parts(symbol, currency, kind, parts):
    info = market.Instrument(symbol, symbol, currency, "UTC", kind, "Test", "")
    assert info.fractional is parts and info.sizes(False) == (info.lot, 0)
    assert info.lot == (100 if ".KL" in symbol else 0.0001 if kind == "crypto" else 1)  # what Moomoo orders use


def test_small_orders_have_a_smaller_fee():
    c = Costs(per_order=0.99, percent=0, per_unit=0)
    assert c.fee(0.1, 100) == pytest.approx(0.099) and c.fee(0.5, 1000) == 0.99 and c.fee(1, 5) == 0.99
    for cash in (6, 60, 99.5, 100.5, 101, 500):
        q = c.affordable(cash, 100)
        assert q * 100 + c.fee(q, 100) <= cash + 1e-9 and q * 100 > cash - 1.05


def test_an_automation_buys_part_of_a_share(fake_market):
    a = paper.create_account("Small", "USD", 50)["id"]
    s = strategies.save("Always in", strategies.parse({"entry": ABOVE(1), "stop": {"type": "percent", "value": 5}}), "you")
    automation.start(s["id"], a, "AAPL", "1m")
    fake_market.bar(100, 100, 100, 100)
    fake_market.bar(100, 100, 100, 100)
    automation.tick()
    p = paper.account(a)["positions"]
    assert p and 0.48 < p[0]["qty"] < 0.5
