"""Part 1 (core) and Part 2 (swing), plus the spec items built with them: partial sales,
savings rate, live gates, pass-test step-downs and the -15% brake leaving the core alone."""

from __future__ import annotations

import dataclasses
from datetime import date, datetime, timedelta
from typing import List

import pytest

from axon.clock import IST
from axon.costs import CostModel
from axon.evaluation import pass_test
from axon.market_filter import FilterState
from axon.models import Candle, Instrument, Mode, Part, Signal
from axon.modes import ModeChangeRefused, change_mode
from axon.report import build_daily_report, monthly_review
from axon.strategies.core import (CoreAssets, Fundamentals, StockCandidate, class_drift, failed_twice,
                                  passes_screen, plan_core)
from axon.strategies.swing_trend import SwingTrendStrategy
from tests.conftest import CORE_ETFS, FUNDAMENTALS_HEADER, MONDAY, SYMBOLS, at

WEDNESDAY = MONDAY + timedelta(days=2)  # Tuesday 24 Nov is a holiday


def daily_trend(end: datetime = MONDAY, n: int = 270, start: float = 700.0, step: float = 1.0,
                spread: float = 15.0) -> List[Candle]:
    """Weekday daily candles ending the trading day before `end`: a steady uptrend, then a
    five-day pullback towards the 20-day average."""
    days, d = [], end.date() - timedelta(days=1)
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    days.reverse()
    closes = [start + step * i for i in range(n - 5)]
    top = closes[-1]
    closes += [top - 5, top - 10, top - 13, top - 11, top - 7]
    return [Candle(datetime.combine(day, datetime.min.time(), IST).replace(hour=9, minute=15),
                   c, c + spread, c - spread, c, 1e6) for day, c in zip(days, closes)]


@pytest.fixture
def swing(system):
    """Swing on paper, intraday off, AAA-EQ set up for an entry."""
    system.ledger.set_mode(Part.INTRADAY, Mode.OFF, at(8, 0), "test")
    system.ledger.set_mode(Part.SWING, Mode.PAPER, at(8, 0), "test")
    system.data.daily["AAA-EQ"] = daily_trend()
    system.data.price_override["AAA-EQ"] = system.data.daily["AAA-EQ"][-1].high + 12
    return system


def swing_positions(ax):
    return ax.ledger.open_positions("paper", Part.SWING)


# ------------------------------------------------------------------ swing
def test_swing_buys_once_a_day_at_its_decision_time(swing):
    swing.engine.run_cycle(at(10, 20))
    assert swing_positions(swing) == []  # before 15:15 swing only watches its stops
    swing.engine.run_cycle(at(15, 15))
    pos = swing_positions(swing)
    assert [p.symbol for p in pos] == ["AAA-EQ"]
    p = pos[0]
    order = [o for o in swing.ledger.orders() if o["side"] == "BUY"][0]
    assert order["part"] == "swing"
    risk_per_share = p.entry_price - p.stop
    assert 3 * 14 < risk_per_share < 3 * 40  # 3 x daily ATR (candles span about 30)
    # target set by costs: between 2R and 3R above the signal price
    assert 2 * risk_per_share * 0.95 < p.target - p.entry_price < 3 * risk_per_share * 1.05
    # capital cap: at most 10% of capital per position
    assert p.quantity * p.entry_price <= 100_000 * 1.01
    swing.engine.run_cycle(at(15, 20))
    assert len(swing_positions(swing)) == 1  # one decision a day


def test_swing_sells_half_at_target_then_trails_under_the_20_day_average(swing):
    # the rules before 30 Dec 2026 (still settings); the owner's hold-winners rule: test_swing_hold_winners.py
    strat = swing.engine.strategies[Part.SWING]
    strat.r = dataclasses.replace(strat.r, hold_winners=False, trail_start_pct=0.0)
    swing.engine.run_cycle(at(15, 15))
    p = swing_positions(swing)[0]
    qty = p.quantity
    swing.data.price_override["AAA-EQ"] = p.target + 1
    swing.engine.run_cycle(at(10, 0, WEDNESDAY))
    p = swing_positions(swing)[0]
    assert p.quantity == qty - qty // 2 and p.meta["half_sold"]
    assert swing.ledger.closed_positions("paper") == []
    # still above the 20-day average: the rest keeps running
    swing.engine.run_cycle(at(15, 15, WEDNESDAY))
    assert swing_positions(swing)
    # a close under the 20-day average sells the rest, and the trade counts once
    swing.data.price_override["AAA-EQ"] = p.stop + 1
    swing.engine.run_cycle(at(15, 15, WEDNESDAY + timedelta(days=1)))
    assert swing_positions(swing) == []
    closed = swing.ledger.closed_positions("paper", Part.SWING)
    assert len(closed) == 1 and closed[0]["exit_reason"].startswith("trail")
    assert closed[0]["realized_pnl"] > 0


def test_swing_per_trade_take_profit_when_set_exits_in_full(swing):
    strat = swing.engine.strategies[Part.SWING]
    strat.r = dataclasses.replace(strat.r, take_profit_pct=5.0)  # off by default
    swing.engine.run_cycle(at(15, 15))
    p = swing_positions(swing)[0]
    swing.data.price_override["AAA-EQ"] = round(p.entry_price * 1.04, 2)
    swing.engine.run_cycle(at(10, 0, WEDNESDAY))
    assert swing_positions(swing), "up 4%: still held"
    swing.data.price_override["AAA-EQ"] = round(p.entry_price * 1.051, 2)
    swing.engine.run_cycle(at(10, 5, WEDNESDAY))  # checked on every cycle, not only at 15:15
    assert swing_positions(swing) == []
    closed = swing.ledger.closed_positions("paper", Part.SWING)
    assert len(closed) == 1 and closed[0]["exit_reason"].startswith("take profit: up 5.1%")
    assert closed[0]["realized_pnl"] > 0


def test_swing_stop_is_checked_on_every_cycle(swing):
    swing.engine.run_cycle(at(15, 15))
    p = swing_positions(swing)[0]
    swing.data.price_override["AAA-EQ"] = p.stop - 1
    swing.engine.run_cycle(at(9, 30, WEDNESDAY))
    assert swing_positions(swing) == []
    assert swing.ledger.closed_positions("paper")[0]["exit_reason"].startswith("stop-loss")


def test_swing_time_stop_after_15_trading_days(swing):
    swing.engine.run_cycle(at(15, 15))
    day = MONDAY
    for _ in range(14):
        day += timedelta(days=1)
        while not swing.calendar.is_trading_day(day.date()):
            day += timedelta(days=1)
    swing.engine.run_cycle(at(15, 15, day))
    assert swing_positions(swing), "14 trading days: still held"
    day += timedelta(days=1)
    while not swing.calendar.is_trading_day(day.date()):
        day += timedelta(days=1)
    swing.engine.run_cycle(at(15, 15, day))
    assert swing_positions(swing) == []
    assert swing.ledger.closed_positions("paper")[0]["exit_reason"].startswith("time stop")


def test_swing_setup_needs_trend_pullback_and_trigger(swing):
    strat = SwingTrendStrategy(swing.settings.swing, swing.calendar)
    inst = Instrument("AAA-EQ", "1")
    daily = daily_trend()
    assert strat.evaluate(inst, daily, daily[-1].high + 1) is not None
    assert strat.evaluate(inst, daily, daily[-1].high - 1) is None, "no close above the previous high"
    tight = [dataclasses.replace(c, high=c.close + 0.5, low=c.close - 0.5) for c in daily[:-5]] + [
        dataclasses.replace(c, high=c.close + 40, low=c.close + 39) for c in daily[-5:]]
    assert strat.evaluate(inst, tight, tight[-1].high + 1) is None, "no pullback to the 20-day average"
    downtrend = daily_trend(start=1200, step=-1)
    assert strat.evaluate(inst, downtrend, downtrend[-1].high + 1) is None, "price under its 200-day average"
    assert strat.evaluate(inst, daily[:150], daily[-1].high + 1) is None, "needs 200 days of history"


def test_swing_target_r_is_set_by_costs(system):
    strat = SwingTrendStrategy(system.settings.swing, system.calendar)
    assert strat.target_r(0.05) == 2.0
    assert strat.target_r(0.15) == pytest.approx(2.5)
    assert strat.target_r(0.2) == 3.0


def test_swing_limits_open_positions_and_sectors(system):
    import dataclasses

    from axon.risk import RiskEngine

    # off by default in the paper phase (0 = no limit); still enforced when set
    s = dataclasses.replace(system.settings, swing=dataclasses.replace(system.settings.swing, max_open=10,
                                                                         max_per_sector=3))
    risk = RiskEngine(s, system.ledger)
    now = at(15, 15)
    for i in range(3):
        system.ledger.open_position(ts=now, book="paper", part=Part.SWING, symbol=f"S{i}-EQ", token=str(i),
                                    exchange="NSE", quantity=1, price=100, costs=0, stop=90, target=120,
                                    meta={"sector": "IT"})
    sig = Signal(Part.SWING, Instrument("NEW-EQ", "9", "NSE", "IT"), 100, 90, None, 1, "t")
    a = risk.approve_entry(sig, "paper", now, risk.current_brakes("paper"), 1_000_000)
    assert not a.ok and "3 positions in IT" in a.reason
    other = Signal(Part.SWING, Instrument("NEW-EQ", "9", "NSE", "Auto"), 100, 90, None, 1, "t")
    assert risk.approve_entry(other, "paper", now, risk.current_brakes("paper"), 1_000_000).ok
    for i in range(3, 10):
        system.ledger.open_position(ts=now, book="paper", part=Part.SWING, symbol=f"S{i}-EQ", token=str(i),
                                    exchange="NSE", quantity=1, price=100, costs=0, stop=90, target=120,
                                    meta={"sector": f"X{i}"})
    a = risk.approve_entry(other, "paper", now, risk.current_brakes("paper"), 1_000_000)
    assert not a.ok and "10 open positions" in a.reason
    assert RiskEngine(system.settings, system.ledger).approve_entry(sig, "paper", now, risk.current_brakes("paper"),
                                                                    1_000_000).ok  # no limits by default


def test_swing_bear_market_blocks_new_buys(swing):
    swing.engine._filter_override = None
    swing.data.daily["NIFTY 50"] = daily_trend(start=26000, step=-5)
    result = swing.engine.run_cycle(at(15, 15))
    part = [p for p in result.parts if p.part == "swing"][0]
    assert any("below its 200-day average" in s for s in part.skipped)
    assert swing_positions(swing) == []


def test_swing_steps_back_to_paper_after_failing_30_live_trades(swing):
    ledger = swing.ledger
    ts = MONDAY - timedelta(days=60)
    for i in range(30):
        pid = ledger.open_position(ts=ts, book="live", part=Part.SWING, symbol=f"L{i}-EQ", token="1", exchange="NSE",
                                   quantity=1, price=100, costs=0, stop=None, target=None)
        ledger.close_position(pid, ts=ts + timedelta(days=1), price=99, costs=0, reason="t")
    ledger.set_mode(Part.SWING, Mode.LIVE, at(8, 0), "test")
    ledger.record_cash_flow("live", "deposit", 100_000, at(8, 0))
    swing.engine.run_cycle(at(15, 15))
    assert ledger.get_mode(Part.SWING) is Mode.PAPER
    assert swing.live.calls == []
    assert any("back to PAPER" in m for m in swing.sent)


# ------------------------------------------------------------------ core plan
ASSETS = CoreAssets(Instrument("NIFTYETF-EQ", "101"), None, Instrument("GOLDETF-EQ", "102"),
                    Instrument("LIQUIDETF-EQ", "103"))


def fundamentals(symbol, roe=20.0, de=0.1, growth=15.0, fcf=1.0, pe=20.0, p90=40.0, cap="large", sector="",
                 as_of=date(2026, 10, 30), median=25.0, eps5=1.0):
    return Fundamentals(symbol, as_of, roe, de, growth, fcf, pe, p90, cap, sector, median, eps5)


def cand(symbol, price=1000.0, adtv=1e10, **kw):
    return StockCandidate(Instrument(symbol, "1", "NSE", kw.get("sector", "")), price, adtv, "A",
                          fundamentals(symbol, **kw))


def plan(sleeve, candidates=(), stage=0, parked=0.0, held=None, hold_only=None, to_sell=(), system=None):
    from axon.config import CoreRules, CostSchedule

    return plan_core(sleeve=sleeve, parked=parked, rules=CoreRules(), assets=ASSETS, candidates=list(candidates),
                     held_values=held or {}, hold_only=hold_only or {}, to_sell=set(to_sell), crash_stage=stage,
                     costs=CostModel(CostSchedule()))


def test_core_mix_is_50_25_25_and_parked_money_goes_to_debt():
    p = plan(600_000, parked=400_000)
    assert p.targets["NIFTYETF-EQ"] == pytest.approx(300_000)
    assert p.targets["GOLDETF-EQ"] == pytest.approx(150_000)
    assert p.targets["LIQUIDETF-EQ"] == pytest.approx(150_000 + 400_000)


def test_core_small_capital_holds_only_etfs():
    # ₹10,000 book: core ₹6,000; a stock position would fail the 0.5% cost test
    p = plan(6_000, [cand("AAA-EQ", price=500)])
    assert "AAA-EQ" not in p.targets
    assert sum(p.targets.values()) == pytest.approx(6_000)


def test_core_large_capital_buys_screened_stocks_within_limits():
    sectors = ["IT", "IT", "IT", "IT", "Auto", "Bank", "Bank", "Pharma"]
    cands = [cand(f"S{i}-EQ", sector=sectors[i % len(sectors)], cap="small" if i < 6 else "large")
             for i in range(40)]
    sleeve = 60_000_000  # ₹10 crore book
    p = plan(sleeve, cands)
    stocks = {s: v for s, v in p.targets.items() if p.roles[s] == "stock"}
    assert 15 <= len(stocks) <= 30
    assert max(stocks.values()) <= sleeve * 0.10 + 1
    by_sector = {}
    for c in cands:
        if c.instrument.symbol in stocks:
            by_sector[c.fundamentals.sector] = by_sector.get(c.fundamentals.sector, 0) + stocks[c.instrument.symbol]
    assert max(by_sector.values()) <= sleeve * 0.25 + 1
    small = sum(v for s, v in stocks.items() if int(s[1:-3]) < 6)
    assert small <= sleeve * 0.20 + 1
    equity = sum(v for s, v in p.targets.items() if p.asset_class(s) == "equity")
    assert equity == pytest.approx(sleeve * 0.50)


def test_core_stock_capacity_is_2_percent_of_adtv():
    p = plan(60_000_000, [cand("AAA-EQ", adtv=10_000_000)])
    assert p.targets["AAA-EQ"] == pytest.approx(200_000)


def test_core_valuation_guard_parks_the_money_in_debt():
    p = plan(60_000_000, [cand("AAA-EQ", pe=45, p90=40)])
    assert "AAA-EQ" not in p.targets
    assert p.targets["LIQUIDETF-EQ"] > 60_000_000 * 0.15
    assert any("top 10%" in n for n in p.notes)


def test_core_crash_buying_moves_thirds_of_the_debt():
    base = plan(600_000)
    one = plan(600_000, stage=1)
    two = plan(600_000, stage=2)
    assert one.targets["LIQUIDETF-EQ"] == pytest.approx(base.targets["LIQUIDETF-EQ"] * 2 / 3)
    assert two.targets["LIQUIDETF-EQ"] == pytest.approx(base.targets["LIQUIDETF-EQ"] / 3)
    assert two.targets["NIFTYETF-EQ"] == pytest.approx(600_000 * (0.50 + 0.25 * 2 / 3))


def test_core_screen_and_two_quarter_rule():
    from axon.config import CoreRules

    rules = CoreRules()
    assert passes_screen(fundamentals("A"), rules)
    assert not passes_screen(fundamentals("A", roe=14), rules)
    assert not passes_screen(fundamentals("A", de=0.6), rules)
    assert not passes_screen(fundamentals("A", fcf=None), rules)
    assert not failed_twice([{"passed": 0}, {"passed": 1}])
    assert failed_twice([{"passed": 0}, {"passed": 0}, {"passed": 1}])


def test_class_drift():
    p = plan(1_000_000)
    assert class_drift(p, {"NIFTYETF-EQ": 500_000, "GOLDETF-EQ": 250_000, "LIQUIDETF-EQ": 250_000}) < 0.01
    assert class_drift(p, {"NIFTYETF-EQ": 600_000, "GOLDETF-EQ": 200_000, "LIQUIDETF-EQ": 200_000}) == \
        pytest.approx(10.0)


# ------------------------------------------------------------------ core in the engine
@pytest.fixture
def core(system):
    # these tests check the core's mechanics with the amounts worked out for a 60/30/10 split
    assert system.engine.s.capital_split is system.settings.capital_split
    system.settings.capital_split.update({Part.CORE: 60.0, Part.SWING: 30.0, Part.INTRADAY: 10.0})
    system.ledger.set_mode(Part.INTRADAY, Mode.OFF, at(8, 0), "test")
    system.ledger.set_mode(Part.CORE, Mode.PAPER, at(8, 0), "test")
    for _, sym, _ in CORE_ETFS:
        system.data.price_override[sym] = 100.0
    return system


def holdings(ax):
    return {p.symbol: p for p in ax.ledger.open_positions("paper", Part.CORE)}


def test_core_invests_once_a_day_and_parks_parts_that_are_off(core):
    core.engine.run_cycle(at(9, 30))
    assert holdings(core) == {}, "core decides at 10:00"
    core.engine.run_cycle(at(10, 0))
    h = holdings(core)
    # swing and intraday are OFF: their 40% waits in the debt ETF
    value = {s: p.market_value for s, p in h.items()}
    assert value["NIFTYETF-EQ"] == pytest.approx(300_000, rel=0.01)
    assert value["GOLDETF-EQ"] == pytest.approx(150_000, rel=0.01)
    assert value["LIQUIDETF-EQ"] == pytest.approx(550_000, rel=0.01)
    assert core.ledger.book_state("paper")["cash"] >= 0
    assert all(o["part"] == "core" and o["side"] == "BUY" for o in core.ledger.orders())
    n = len(core.ledger.orders())
    core.engine.run_cycle(at(10, 5))
    assert len(core.ledger.orders()) == n


def test_core_leaves_room_for_running_satellites(core):
    core.ledger.set_mode(Part.SWING, Mode.PAPER, at(8, 0), "test")
    core.engine.run_cycle(at(10, 0))
    invested = sum(p.market_value for p in holdings(core).values())
    assert invested == pytest.approx(700_000, rel=0.01)  # 60% + intraday's 10% parked; swing's 30% stays cash
    assert core.ledger.book_state("paper")["cash"] >= 290_000


def test_core_waits_when_an_order_is_too_small_for_its_costs(tmp_settings):
    from axon.context import build
    from tests.conftest import FakeData

    data = FakeData()
    ax = build(tmp_settings, alert_sender=lambda m: None, real_data=data)
    ax.engine._filter_override = lambda part, now: FilterState(True, "test")
    for _, sym, _ in CORE_ETFS:
        data.price_override[sym] = 100.0
    ax.ledger.set_mode(Part.INTRADAY, Mode.OFF, at(8, 0), "test")
    ax.ledger.set_mode(Part.CORE, Mode.PAPER, at(8, 0), "test")
    ax.ledger.record_cash_flow("paper", "deposit", 10_000, at(8, 0))
    result = ax.engine.run_cycle(at(10, 0))
    h = {p.symbol: p for p in ax.ledger.open_positions("paper", Part.CORE)}
    assert "NIFTYETF-EQ" in h and "LIQUIDETF-EQ" in h  # ₹4,200 and ₹4,900 orders pass the 0.5% test
    assert "GOLDETF-EQ" not in h  # ₹900 waits: the ₹5 minimum brokerage is over 0.5%
    core_part = [p for p in result.parts if p.part == "core"][0]
    assert any("too small for its costs" in s for s in core_part.skipped)


def _write_fundamentals(ax, rows):
    ax.settings.fundamentals_file.write_text(FUNDAMENTALS_HEADER + "".join(rows))


def test_core_buys_screened_stocks_and_sells_after_two_failed_quarters(core):
    core.ledger.record_cash_flow("paper", "deposit", 4_000_000, at(8, 0))  # ₹50 lakh book
    core.data.price_override["AAA-EQ"] = 1000.0
    _write_fundamentals(core, ["AAA-EQ,2026-10-30,22,0.1,14,5,20,40,large,IT,25,1\n",
                               "BBB-EQ,2026-10-30,10,0.1,14,5,20,40,large,IT,25,1\n"])
    core.engine.run_cycle(at(10, 0))
    h = holdings(core)
    assert "AAA-EQ" in h and "BBB-EQ" not in h
    assert h["AAA-EQ"].market_value == pytest.approx(5_000_000 * 0.6 * 0.5 / 15, rel=0.02)
    # it fails the screen in one quarter: kept, not added to
    core.ledger.record_screen("AAA-EQ", "2026Q3", False, at(10, 0))
    _write_fundamentals(core, ["AAA-EQ,2026-11-20,12,0.1,14,5,20,40,large,IT,25,1\n"])
    core.ledger.screen_history("AAA-EQ")
    core.engine.run_cycle(at(10, 0, WEDNESDAY))
    assert "AAA-EQ" not in holdings(core)
    sell = [o for o in core.ledger.orders() if o["side"] == "SELL"][0]
    assert "two quarters" in sell["reason"]


def test_core_keeps_a_stock_that_failed_only_once(core):
    core.ledger.record_cash_flow("paper", "deposit", 4_000_000, at(8, 0))
    core.data.price_override["AAA-EQ"] = 1000.0
    _write_fundamentals(core, ["AAA-EQ,2026-10-30,22,0.1,14,5,20,40,large,IT,25,1\n"])
    core.engine.run_cycle(at(10, 0))
    qty = holdings(core)["AAA-EQ"].quantity
    _write_fundamentals(core, ["AAA-EQ,2027-01-20,12,0.1,14,5,20,40,large,IT,25,1\n"])
    core.engine.run_cycle(at(10, 0, datetime(2027, 1, 25, 10, 0, tzinfo=IST)))
    assert holdings(core)["AAA-EQ"].quantity == qty


def test_core_never_sold_by_the_brakes(core):
    core.engine.run_cycle(at(10, 0))
    before = {s: p.quantity for s, p in holdings(core).items()}
    core.ledger.set_brake("paper", 15, 16, at(11, 0), lock=True)
    core.ledger.set_mode(Part.INTRADAY, Mode.PAPER, at(11, 0), "test")
    core.engine.run_cycle(at(11, 0))
    assert {s: p.quantity for s, p in holdings(core).items()} == before


def test_core_crash_buying_rebalances_debt_into_equity(core):
    core.engine.run_cycle(at(10, 0))
    nifty = daily_trend(start=20000, step=10)
    core.data.daily["NIFTY 50"] = nifty
    peak = max(c.high for c in nifty)
    core.data.price_override["NIFTY 50"] = peak * 0.78  # 22% below the peak
    orig_quote = core.data.quote

    def quote(inst, now):
        if inst.symbol == "NIFTY 50":
            from axon.models import Quote
            return Quote("NIFTY 50", peak * 0.78, now)
        return orig_quote(inst, now)

    core.data.quote = quote
    core.engine.run_cycle(at(10, 0, WEDNESDAY))
    assert core.ledger.core_state("paper")["crash_stage"] == 1
    h = holdings(core)
    assert h["LIQUIDETF-EQ"].market_value == pytest.approx(150_000 * 2 / 3 + 400_000, rel=0.02)
    assert any("crash buying" in m for m in core.sent)


def test_core_refuses_to_trade_with_missing_etf_tokens(core, tmp_path):
    core.settings.core_assets_file.write_text("role,symbol,token,exchange\nnifty50,NIFTYETF-EQ,,NSE\n")
    from axon.strategies.core import load_core_assets

    core.engine.core_assets = load_core_assets(core.settings.core_assets_file)
    core.engine.run_cycle(at(10, 0))
    assert holdings(core) == {}
    assert any("cannot invest" in m for m in core.sent)


def test_core_and_swing_live_gate_is_a_60_day_paper_run(core):
    core.engine.run_cycle(at(10, 0))
    for p in list(holdings(core).values()):
        core.ledger.close_position(p.id, ts=at(10, 1), price=100, costs=0, reason="test")
    core.ledger.set_mode(Part.CORE, Mode.PAPER, at(10, 2), "test")
    with pytest.raises(ModeChangeRefused, match="paper run of 60 days"):
        change_mode(ledger=core.ledger, alerter=core.alerter, settings=core.settings, part=Part.CORE,
                    new_mode=Mode.LIVE, actor="t", now=at(10, 5), confirm="LIVE core")
    change_mode(ledger=core.ledger, alerter=core.alerter, settings=core.settings, part=Part.CORE,
                new_mode=Mode.LIVE, actor="t", now=at(10, 5) + timedelta(days=61), confirm="LIVE core")
    assert core.ledger.get_mode(Part.CORE) is Mode.LIVE


# ------------------------------------------------------------------ ledger, reports
def test_partial_sale_and_add_keep_the_books_right(system):
    ledger, ts = system.ledger, at(10, 0)
    cash0 = ledger.book_state("paper")["cash"]
    pid = ledger.open_position(ts=ts, book="paper", part=Part.SWING, symbol="AAA-EQ", token="1", exchange="NSE",
                               quantity=10, price=100, costs=10, stop=None, target=None)
    ledger.add_to_position(pid, 10, ts=ts, price=110, costs=10)
    p = ledger.open_positions("paper")[0]
    assert p.quantity == 20 and p.entry_price == pytest.approx(105) and p.entry_costs == pytest.approx(20)
    pnl = ledger.reduce_position(pid, 5, ts=ts, price=125, costs=2, reason="half")
    assert pnl == pytest.approx(5 * 20 - 5 - 2)
    rest = ledger.reduce_position(pid, 15, ts=ts, price=95, costs=3, reason="rest")
    assert rest == pytest.approx(15 * -10 - 15 - 3)
    closed = ledger.closed_positions("paper")[0]
    assert closed["realized_pnl"] == pytest.approx(pnl + rest)
    assert ledger.book_state("paper")["cash"] == pytest.approx(cash0 + pnl + rest)


def test_savings_rate_is_the_first_number_in_every_report(system):
    settings = dataclasses.replace(system.settings, monthly_income=200_000)
    report = build_daily_report(system.ledger, MONDAY.date(), settings.monthly_income)
    from axon.report import render_markdown

    text = render_markdown(report)
    first = [line for line in text.splitlines() if line.strip()][1]
    assert first.startswith("**Savings rate 2026-11: 500%")  # ₹10 lakh deposited this month
    review = monthly_review(system.ledger, "paper", "2026-11", 200_000)
    assert review.splitlines()[1].startswith("Savings rate") and "order-to-trade ratio" in review


def test_morning_brief_shows_savings_filter_and_swing_positions(swing):
    from axon.scheduler import Scheduler

    swing.engine.run_cycle(at(15, 15))
    brief = Scheduler(swing).morning_brief(at(9, 0, WEDNESDAY))
    lines = brief.splitlines()
    assert lines[1].startswith("Savings")
    assert "market filter" in brief and "swing AAA-EQ" in brief


def test_backup_static_ip_is_accepted():
    from axon.broker.angel_one import AngelOneClient

    c = AngelOneClient(api_key="k", client_id="c", pin="p", totp_secret="t", static_ip="203.0.113.10",
                       backup_static_ip="203.0.113.11", public_ip_lookup=lambda: "203.0.113.11")
    c.verify_static_ip()


def test_pass_tests_cover_swing(system):
    assert pass_test(system.ledger, Part.SWING).required == 30
    assert pass_test(system.ledger, Part.SWING, live_gate=True).required == 60


def test_daily_history_loaded_at_the_refresh_is_reused_at_the_decision(swing):
    calls = []
    original = swing.data.daily_candles

    def counting(inst, now, days):
        calls.append(inst.symbol)
        return original(inst, now, days)

    swing.data.daily_candles = counting
    from datetime import timedelta as _td

    from axon.models import Mode
    with swing.ledger.tx() as conn:  # a normal first refresh of the day: only yesterday's figures stored
        conn.execute("UPDATE adtv SET day=?", ((MONDAY.date() - _td(days=3)).isoformat(),))
    swing.engine.refresh_liquidity(Mode.PAPER, at(8, 45))
    fetched = len(calls)
    swing.engine.run_cycle(at(15, 15))
    assert len(calls) == fetched, "the 15:15 decision reads the history cached at 08:45"
    assert swing.ledger.open_positions("paper", Part.SWING), "and still makes its decision"


def test_research_settings_can_be_switched_individually(system):
    from axon.config import SwingRules

    inst = Instrument("AAA-EQ", "1")
    daily = daily_trend()
    price = daily[-1].high + 1
    assert SwingTrendStrategy(SwingRules(), system.calendar).evaluate(inst, daily, price) is not None
    assert SwingTrendStrategy(SwingRules(require_ma_stack=True), system.calendar).evaluate(inst, daily, price)
    near = SwingTrendStrategy(SwingRules(near_high_pct=0.5), system.calendar)
    assert near.evaluate(inst, daily, price) is None, "the pullback put the price over 0.5% under its high"
    assert SwingTrendStrategy(SwingRules(near_high_pct=10), system.calendar).evaluate(inst, daily, price)


def test_a_restart_does_not_refresh_liquidity_again(swing):
    from axon.models import Mode

    calls = []
    swing.data.daily_candles = lambda inst, now, days: calls.append(inst.symbol) or []
    assert swing.engine.refresh_liquidity(Mode.PAPER, at(10, 30)) == len(SYMBOLS)
    assert calls == [], "today's figures are stored, so a restarted Axon goes straight to trading"


def test_a_late_start_uses_recent_stored_liquidity_instead_of_waiting(swing):
    from datetime import timedelta as _td

    from axon.models import Mode
    calls = []
    swing.data.daily_candles = lambda inst, now, days: calls.append(inst.symbol) or []
    with swing.ledger.tx() as conn:  # PC off over the weekend: the last figures are 3 days old
        conn.execute("UPDATE adtv SET day=?", ((MONDAY.date() - _td(days=3)).isoformat(),))
    assert swing.engine.refresh_liquidity(Mode.PAPER, at(10, 30)) == 0
    assert calls == [], "a late start goes straight to the feed and the cycles"


def test_a_late_start_still_refreshes_figures_that_are_too_old(swing):
    from datetime import timedelta as _td

    from axon.models import Mode
    calls = []
    swing.data.daily_candles = lambda inst, now, days: calls.append(inst.symbol) or []
    with swing.ledger.tx() as conn:  # off for two weeks: the stored averages are out of date
        conn.execute("UPDATE adtv SET day=?", ((MONDAY.date() - _td(days=14)).isoformat(),))
    swing.engine.refresh_liquidity(Mode.PAPER, at(10, 30))
    assert calls, "figures older than a week are fetched again"


def test_core_holdings_are_repriced_every_cycle_not_only_at_10(core):
    core.engine.run_cycle(at(10, 0))
    nifty = holdings(core)["NIFTYETF-EQ"]
    assert nifty.last_price == pytest.approx(100.0, rel=0.01)
    core.data.price_override["NIFTYETF-EQ"] = 90.0  # the market falls after the core's decision
    core.engine.run_cycle(at(11, 0))
    assert holdings(core)["NIFTYETF-EQ"].last_price == 90.0, "book value and brakes see the fall"
    assert core.ledger.nav("paper") < 10_000_000 - 250_000


def test_core_buys_a_new_stock_only_on_discount_and_keeps_a_held_one():
    """Quality on discount (16 Dec 2026): P/E below its 10-year median and at most 40."""
    cheap = plan(60_000_000, [cand("AAA-EQ", pe=20, median=25)])
    assert "AAA-EQ" in cheap.targets
    dear = plan(60_000_000, [cand("AAA-EQ", pe=30, median=25)])
    assert "AAA-EQ" not in dear.targets and any("not on discount" in n for n in dear.notes)
    assert dear.targets["NIFTYETF-EQ"] > cheap.targets["NIFTYETF-EQ"], "the money stays in the Nifty ETF"
    capped = plan(60_000_000, [cand("AAA-EQ", pe=60, median=90, p90=200)])
    assert "AAA-EQ" not in capped.targets, "cheap against its own past but over 40 times earnings"
    unknown = plan(60_000_000, [cand("AAA-EQ", pe=20, median=None)])
    assert "AAA-EQ" not in unknown.targets, "no 10-year range: not bought"
    held = plan(60_000_000, [cand("AAA-EQ", pe=30, median=25)], held={"AAA-EQ": 1_000_000})
    assert held.targets.get("AAA-EQ", 0) > 0, "a stock already held is kept"


def test_screen_needs_a_profit_in_each_of_the_last_5_years():
    from axon.config import CoreRules

    assert passes_screen(fundamentals("AAA-EQ", eps5=1.0), CoreRules())
    assert not passes_screen(fundamentals("AAA-EQ", eps5=-0.2), CoreRules())


def test_pass_test_shares_tax_by_trade_size(monkeypatch):
    """A tiny trade must not carry a big trade's share of the tax (HEROMOTOCO, 23 Dec 2026)."""
    import axon.evaluation as ev

    class Stub:
        def closed_positions(self, book, part):
            return [  # one Rs 1,00,000 trade +10%, one Rs 1,000 trade +10%
                {"realized_pnl": 10_000.0, "entry_price": 1000.0, "quantity": 100, "exit_ts": "2026-12-01"},
                {"realized_pnl": 100.0, "entry_price": 1000.0, "quantity": 1, "exit_ts": "2026-12-02"},
            ]

    monkeypatch.setattr(ev, "estimated_tax", lambda *a, **k: 2_020.0)  # 20% of the Rs 10,100 gain
    t = ev.pass_test(Stub(), Part.SWING)
    assert t.net_pct == pytest.approx(8.0)  # each trade keeps 10% less 2% tax; equal shares gave -96%
    assert t.avg_net == pytest.approx((10_100 - 2_020) / 2)
