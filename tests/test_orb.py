"""Opening-range breakout on stocks in play: the paper's measures, the live strategy, the
5-minute history store, the backtest's fills, and the engine wiring."""

from __future__ import annotations

import dataclasses
from datetime import date, datetime, time, timedelta

import pytest

from tests.conftest import MONDAY, SYMBOLS, FakeData, RecordingBroker, at
from axon.clock import IST
from axon.config import OrbRules, load_settings
from axon.context import build
from axon.intraday_history import IntradayStore, download, quiet_hours
from axon.market_filter import FilterState
from axon.models import Candle, Instrument, Mode, Part, Position, Quote
from axon.orb_backtest import Candidate, simulate
from axon.strategies.base import MarketView
from axon.strategies.orb import (OpeningRangeBreakoutStrategy, OrbPlanner, Setup, direction, in_play, or_value,
                                 setup_from, summarise)

RULES = OrbRules()


def session(day: date, first=(100.0, 101.0, 99.5, 100.8), first_volume=1000.0, closes=None, volume=1000.0,
            spread=0.1, start=time(9, 15), bars=75):
    """A day of 5-minute candles: the opening candle `first` (o, h, l, c), then candles whose
    open is the previous close and whose close follows `closes` (held at the last value)."""
    t = datetime.combine(day, start, IST)
    o, h, lo, c = first
    out = [Candle(t, o, h, lo, c, first_volume)]
    closes = list(closes or [])
    prev = c
    for i in range(1, bars):
        close = closes[i - 1] if i - 1 < len(closes) else (closes[-1] if closes else prev)
        out.append(Candle(t + timedelta(minutes=5 * i), prev, max(prev, close) + spread, min(prev, close) - spread,
                          close, volume))
        prev = close
    return out


def weekdays_before(day: date, n: int):
    out, d = [], day - timedelta(days=1)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return sorted(out)


def history(store: IntradayStore, symbol: str, before: date, n: int = 20, range_pct: float = 2.0):
    """`n` quiet weekdays of history: flat at 100, a daily range of `range_pct`%."""
    half = range_pct / 2
    for d in weekdays_before(before, n):
        store.save(symbol, session(d, first=(100.0, 100.0 + half, 100.0 - half, 100.0), closes=[100.0]))
    store.mark(Instrument(symbol, "1"), before - timedelta(days=1))


# ---------------------------------------------------------------------- the paper's measures
def test_the_first_candle_sets_the_direction_and_a_doji_allows_nothing():
    assert direction(100, 101) == 1 and direction(100, 99) == -1 and direction(100, 100) == 0


def test_stocks_in_play_are_the_most_active_above_average():
    rules = dataclasses.replace(RULES, top=2)
    assert in_play({"A": 3.0, "B": 0.9, "C": 1.5, "D": 2.0}, rules) == ["A", "D"]
    assert in_play({"B": 0.99}, rules) == [], "below its own average is not in play"


def test_setup_is_the_previous_14_days_atr_and_opening_volume():
    store = IntradayStore(":memory:")
    history(store, "AAA-EQ", MONDAY.date(), n=15, range_pct=2.0)
    days = store.days("AAA-EQ")
    summaries = [summarise(d, days[d]) for d in sorted(days)]
    s = setup_from(summaries, RULES)
    assert s is not None and s.atr_pct == pytest.approx(0.02, rel=0.05)
    assert s.avg_or_value == pytest.approx(1000.0 * 100.0, rel=0.01)
    assert not s.blocked
    assert setup_from(summaries[1:], RULES) is None, "14 days give 13 true ranges: not enough"


def test_relative_volume_uses_traded_value_so_a_split_does_not_fake_activity():
    before = Candle(MONDAY, 200, 202, 198, 200, 1000)
    after = Candle(MONDAY, 100, 101, 99, 100, 2000)  # 1:2 split: twice the shares, same rupees
    assert or_value(before) == pytest.approx(or_value(after))


def test_a_big_overnight_gap_blocks_the_stock():
    store = IntradayStore(":memory:")
    history(store, "AAA-EQ", MONDAY.date(), n=15)
    last = weekdays_before(MONDAY.date(), 1)[0]
    store.save("AAA-EQ", session(last, first=(50.0, 50.5, 49.5, 50.0), closes=[50.0]))  # a 1:2 split
    days = store.days("AAA-EQ")
    s = setup_from([summarise(d, days[d]) for d in sorted(days)], RULES)
    assert s is not None and "gap" in s.blocked


def test_special_sessions_are_not_trading_history():
    d = MONDAY.date()
    assert summarise(d, session(d, start=time(18, 15))) is None, "Muhurat trading starts in the evening"
    assert summarise(d, session(d, bars=20)) is None, "a short session"
    assert summarise(d, session(d)) is not None


# ---------------------------------------------------------------------- the live strategy
def _setups(symbols=SYMBOLS, atr_pct=0.02, avg=100_000.0):
    return {s: Setup(atr_pct, avg, MONDAY.date() - timedelta(days=3)) for s in symbols}


def _view(now, firsts, prices, candidates=SYMBOLS):
    """firsts: symbol -> (o, h, l, c, volume) of the 09:15 candle."""
    intraday = {}
    for sym, (o, h, lo, c, v) in firsts.items():
        intraday[sym] = [Candle(at(9, 15), o, h, lo, c, v), Candle(at(9, 20), c, h, lo, c, 500)]
    quotes = {s: Quote(s, p, now) for s, p in prices.items()}
    return MarketView(now=now, quotes=quotes, intraday=intraday, candidates=list(candidates))


def _insts(symbols=SYMBOLS):
    return [Instrument(s, str(i + 1)) for i, s in enumerate(symbols)]


def test_a_rising_opening_range_in_play_buys_the_breakout_with_a_tenth_of_atr_stop():
    strat = OpeningRangeBreakoutStrategy(RULES, lambda d: _setups())
    firsts = {"AAA-EQ": (100, 101, 99.5, 100.8, 3000),   # rising, 3x volume
              "BBB-EQ": (100, 100.5, 98, 98.5, 4000),    # falling: a short only
              "CCC-EQ": (100, 101, 99.5, 100.5, 1500),   # rising, 1.5x, not broken out
              "DDD-EQ": (100, 101, 99.5, 100.5, 500)}    # below average: not in play
    view = _view(at(9, 30), firsts, {"AAA-EQ": 101.5, "BBB-EQ": 97.0, "CCC-EQ": 100.9, "DDD-EQ": 102.0})
    signals = strat.entries(_insts(), view)
    assert [s.instrument.symbol for s in signals] == ["AAA-EQ"]
    sig = signals[0]
    assert sig.stop == pytest.approx(101.5 * (1 - 0.1 * 0.02), abs=0.01)
    assert sig.target is None, "held to the close: no profit target"
    assert "in play #2" in sig.reason, "BBB-EQ is #1 (4x); the ranking ignores direction, as the paper"


def test_no_entry_before_the_opening_range_closes_or_after_three():
    strat = OpeningRangeBreakoutStrategy(RULES, lambda d: _setups())
    firsts = {"AAA-EQ": (100, 101, 99.5, 100.8, 3000)}
    assert strat.entries(_insts(), _view(at(9, 15), firsts, {"AAA-EQ": 102})) == []
    assert strat.entries(_insts(), _view(at(15, 0), firsts, {"AAA-EQ": 102})) == []


def test_the_ranking_is_fixed_for_the_day_and_then_only_the_picks_need_candles():
    strat = OpeningRangeBreakoutStrategy(dataclasses.replace(RULES, top=1), lambda d: _setups())
    assert strat.candle_screen(at(9, 20))("DDD-EQ", None), "before the ranking: every stock needs candles"
    firsts = {s: (100, 101, 99.5, 100.8, v) for s, v in zip(SYMBOLS, (3000, 2000, 1500, 1200))}
    strat.entries(_insts(), _view(at(9, 20), firsts, {}))
    screen = strat.candle_screen(at(9, 25))
    assert screen("AAA-EQ", None) and not screen("BBB-EQ", None)
    later = {s: (100, 101, 99.5, 100.8, 9000 if s == "DDD-EQ" else 1000) for s in SYMBOLS}
    assert strat.ranking(_insts(), _view(at(9, 30), later, {})) == ["AAA-EQ"], "fixed at the first full view"


def test_a_partial_scan_does_not_fix_the_ranking():
    strat = OpeningRangeBreakoutStrategy(RULES, lambda d: _setups())
    firsts = {"AAA-EQ": (100, 101, 99.5, 100.8, 3000)}  # 1 of 4 candidates loaded
    strat.entries(_insts(["AAA-EQ"]), _view(at(9, 20), firsts, {}))
    assert strat.candle_screen(at(9, 25))("DDD-EQ", None), "the next cycle scans everything again"


def test_exits_are_the_stop_and_the_end_of_the_session():
    strat = OpeningRangeBreakoutStrategy(RULES, lambda d: {})
    pos = Position(1, "paper", Part.INTRADAY, "AAA-EQ", "1", "NSE", 10, 101.5, at(9, 30), 101.3, None)
    hit = strat.exits([pos], MarketView(at(10, 0), {"AAA-EQ": Quote("AAA-EQ", 101.2, at(10, 0))}, {}))
    assert hit and "stop-loss" in hit[0].reason
    held = strat.exits([pos], MarketView(at(15, 10), {"AAA-EQ": Quote("AAA-EQ", 110, at(15, 10))}, {}))
    assert held == [], "no target: a winner runs"
    closed = strat.exits([pos], MarketView(at(15, 15), {"AAA-EQ": Quote("AAA-EQ", 110, at(15, 15))}, {}))
    assert closed and "end of session" in closed[0].reason


# ---------------------------------------------------------------------- backtest fills
def _cand(side=1, or_high=101.0, or_low=99.5, atr_pct=0.02):
    return Candidate("AAA-EQ", MONDAY.date(), 3.0, side, or_high, or_low, atr_pct, 1e10)


def test_a_candle_through_entry_and_stop_is_bounded_both_ways():
    d = MONDAY.date()
    bars = session(d, closes=[100.9])
    # the 09:20 candle breaks 101 and touches 100.7 but closes at 101.05: which came first is unknown
    bars[1] = Candle(bars[1].start, 100.8, 101.2, 100.7, 101.05, 2000)
    for i in range(2, len(bars)):
        bars[i] = Candle(bars[i].start, 101.05 + (i - 2) * 0.05, 101.15 + (i - 2) * 0.05,
                         101.0 + (i - 2) * 0.05, 101.1 + (i - 2) * 0.05, 1000)
    best = simulate(bars, _cand(), 0.002, "orders-best", 900, 915)
    worst = simulate(bars, _cand(), 0.002, "orders-worst", 900, 915)
    assert best.entry == 101.0 and not best.stopped and best.exit_min == 915
    assert worst.stopped and worst.exit == pytest.approx(101.0 * 0.998)


def test_a_stop_order_entry_on_a_gap_fills_at_the_open():
    d = MONDAY.date()
    bars = session(d, closes=[100.9, 103.0])
    bars[2] = Candle(bars[2].start, 102.0, 103.2, 101.9, 103.0, 2000)
    got = simulate(bars, _cand(), 0.002, "orders-best", 900, 915)
    assert got.entry == 102.0


def test_cycles_enter_and_exit_at_five_minute_closes():
    d = MONDAY.date()
    bars = session(d, closes=[100.9, 101.5, 101.4, 101.0])
    got = simulate(bars, _cand(), 0.002, "cycles", 900, 915)
    assert got.entry == 101.5 and got.entry_min == 9 * 60 + 30
    assert got.stopped and got.exit == 101.0, "101.0 is below 101.5 x 0.998 = 101.297"


def test_the_short_side_mirrors_the_long():
    d = MONDAY.date()
    bars = session(d, first=(100.0, 100.5, 99.0, 99.2), closes=[98.5, 98.0])
    got = simulate(bars, _cand(side=-1, or_high=100.5, or_low=99.0), 0.002, "orders-best", 900, 915)
    assert got.side == -1 and got.entry == pytest.approx(99.0) and got.exit_min == 915
    assert got.exit < got.entry, "a falling day pays the short"


def test_no_breakout_no_trade():
    d = MONDAY.date()
    bars = session(d, closes=[100.5])
    for f in ("orders-best", "orders-worst", "cycles"):
        assert simulate(bars, _cand(), 0.002, f, 900, 915) is None


# ---------------------------------------------------------------------- 5-minute history
class FakeCandleClient:
    def __init__(self):
        self.calls = []

    def get_candles(self, inst, interval, start, end, patient=True):
        self.calls.append((inst.symbol, interval, start.date(), end.date()))
        d = end.date()
        while d.weekday() > 4:
            d -= timedelta(days=1)
        return session(d)  # the last weekday of the window


def test_research_downloads_never_run_in_trading_hours():
    store = IntradayStore(":memory:")
    client = FakeCandleClient()
    weekday_10am = datetime(2026, 11, 23, 10, 0, tzinfo=IST)
    assert quiet_hours(weekday_10am) and not quiet_hours(weekday_10am.replace(hour=22))
    out = download(store, client, [Instrument("AAA-EQ", "1")], date(2026, 1, 1), date(2026, 11, 20),
                   clock=lambda: weekday_10am, sleep=lambda s: None)
    assert client.calls == [] and out["AAA-EQ"].startswith("stopped")


def test_downloads_run_in_60_day_windows_and_resume():
    store = IntradayStore(":memory:")
    client = FakeCandleClient()
    night = lambda: datetime(2026, 11, 23, 22, 0, tzinfo=IST)  # noqa: E731
    download(store, client, [Instrument("AAA-EQ", "1")], date(2026, 1, 1), date(2026, 4, 30), clock=night,
             sleep=lambda s: None)
    assert [c[1] for c in client.calls] == ["FIVE_MINUTE"] * 2
    assert (client.calls[0][3] - client.calls[0][2]).days == 59
    assert store.done_to("AAA-EQ") == date(2026, 4, 30)
    client.calls.clear()
    download(store, client, [Instrument("AAA-EQ", "1")], date(2026, 1, 1), date(2026, 4, 30), clock=night,
             sleep=lambda s: None)
    assert client.calls == [], "nothing left to fetch"


def test_planner_tops_up_only_stale_stocks_before_the_open():
    store = IntradayStore(":memory:")
    day = MONDAY.date()
    for s in SYMBOLS[:3]:
        history(store, s, day)            # complete up to yesterday
    history(store, "DDD-EQ", day - timedelta(days=7))  # a week behind
    planner = OrbPlanner(store, RULES, _insts())
    client = FakeCandleClient()
    msg = planner.refresh(client, at(8, 45))
    assert [c[0] for c in client.calls] == ["DDD-EQ"], "one request, for the stale stock only"
    assert "setups for 4 of 4" in msg


def test_a_setup_older_than_a_week_is_not_used():
    store = IntradayStore(":memory:")
    history(store, "AAA-EQ", MONDAY.date() - timedelta(days=14))
    assert OrbPlanner(store, RULES, _insts(["AAA-EQ"])).setups(MONDAY.date()) == {}


# ---------------------------------------------------------------------- settings and engine
def test_the_strategy_setting_is_checked(monkeypatch):
    monkeypatch.setenv("AXON_INTRADAY_STRATEGY", "breakout")
    with pytest.raises(ValueError):
        load_settings()
    monkeypatch.setenv("AXON_INTRADAY_STRATEGY", "ORB")
    assert load_settings().intraday_strategy == "orb"


@pytest.fixture
def orb_system(tmp_settings, tmp_path, monkeypatch):
    monkeypatch.setenv("AXON_INTRADAY_DB", str(tmp_path / "intraday.sqlite3"))
    store = IntradayStore(tmp_path / "intraday.sqlite3")
    for s in SYMBOLS:
        history(store, s, MONDAY.date(), range_pct=20.0)  # a wide ATR, so the stop passes the cost test
    store.close()
    data = FakeData()
    ax = build(dataclasses.replace(tmp_settings, intraday_strategy="orb"), alert_sender=[].append, real_data=data,
               live_broker=RecordingBroker())
    ax.engine._filter_override = lambda part, now: FilterState(True, "test: filter open")
    ax.engine._sleep = lambda seconds: None
    ax.ledger.record_cash_flow("paper", "deposit", 1_000_000, at(8, 0))
    for s in SYMBOLS:
        ax.ledger.save_adtv(s, MONDAY.date(), 1e10)
    for part in (Part.CORE, Part.SWING):
        ax.ledger.set_mode(part, Mode.OFF, at(8, 0), "test")
    ax.ledger.set_mode(Part.INTRADAY, Mode.PAPER, at(8, 0), "test")
    for s in SYMBOLS:  # opening range 100-101, rising; AAA-EQ on 3x volume breaks out at 09:25
        data.candles[s] = session(MONDAY.date(), first=(100.0, 101.0, 99.5, 100.8),
                                  first_volume=3000.0 if s == "AAA-EQ" else 500.0, closes=[100.9])
    data.candles["AAA-EQ"] = session(MONDAY.date(), first=(100.0, 101.0, 99.5, 100.8), first_volume=3000.0,
                                     closes=[101.5])
    ax.data = data
    return ax


def test_engine_buys_the_breakout_once_a_day(orb_system):
    ax = orb_system
    assert isinstance(ax.engine.strategies[Part.INTRADAY], OpeningRangeBreakoutStrategy)
    ax.data.price_override["AAA-EQ"] = 101.6
    ax.engine.run_cycle(at(9, 30))
    held = ax.ledger.open_positions("paper", Part.INTRADAY)
    assert [p.symbol for p in held] == ["AAA-EQ"]
    assert held[0].target is None and held[0].stop == pytest.approx(101.6 * (1 - 0.1 * 0.2), abs=0.05)
    ax.data.price_override["AAA-EQ"] = 95.0  # stopped out
    ax.engine.run_cycle(at(9, 35))
    assert ax.ledger.open_positions("paper", Part.INTRADAY) == []
    ax.data.price_override["AAA-EQ"] = 102.0  # above the high again: the paper trades one breakout a day
    ax.engine.run_cycle(at(9, 40))
    assert ax.ledger.open_positions("paper", Part.INTRADAY) == []


# ---------------------------------------------------------------------- monitor
def test_monitor_schedule_follows_the_intraday_strategy(system):
    from axon.web import views

    s = system.settings
    vwap = [x["text"] for x in views.day_plan(system.ledger, s, system.calendar, "paper", at(8, 0))]
    assert "Intraday entries open (VWAP rules)" in vwap
    orb = dataclasses.replace(s, intraday_strategy="orb")
    plan = views.day_plan(system.ledger, orb, system.calendar, "paper", at(8, 0))
    times = {x["text"]: x["time"] for x in plan}
    assert times["Intraday entries open (opening-range breakout)"] == "09:20"
    assert times["Every intraday position is closed"] == "15:15"
    assert [x["time"] for x in plan] == sorted(x["time"] for x in plan)
    assert views.intraday_rules(orb)["name"] == "Opening-range breakout"


def test_bar_check_tile_shows_the_opening_candle_volume(system):
    import json

    from axon.web import views

    system.ledger.log_event(at(15, 35), "bar_audit", json.dumps(
        {"stocks": 5, "bars": 370, "missing": 0, "close_diff_pct": 0.01, "high_miss_pct": 0.02,
         "low_miss_pct": 0.01, "volume_ratio": 0.98, "open_volume_ratio": 0.64, "note": ""}))
    label, text, _ = views.bar_check_tile(system.ledger)
    assert "09:15 volume ×0.64" in text
