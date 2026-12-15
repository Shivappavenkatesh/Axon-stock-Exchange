"""Price history and backtests that replay through the real engine."""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta

import pytest

from axon.backtest import apply_overrides, render_report, run_backtest
from axon.clock import IST
from axon.history import NIFTY, HistoricalMarketData, HistoryStore, check_quality, download
from axon.models import Candle, Instrument, Part
from tests.conftest import CORE_ETFS, SYMBOLS


def weekdays(start: date, n: int):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def bar(d: date, close: float, spread: float = 0.02, vol: float = 1e6) -> Candle:
    return Candle(datetime.combine(d, time(9, 15), IST), close * (1 - spread / 4), close * (1 + spread),
                  close * (1 - spread), close, vol)


def fill_store(store: HistoryStore, days, seed_shift: float = 0.0):
    """Trending, wavy prices so swing finds pullbacks; volumes put every stock in tier A."""
    for k, sym in enumerate(SYMBOLS):
        bars = []
        for i, d in enumerate(days):
            trend = 500 * (1.0012 ** i)
            wave = 1 + 0.04 * math.sin(i / (6 + k) + seed_shift)
            bars.append(bar(d, trend * wave, spread=0.004, vol=2e6))  # daily range like a large cap
        store.save(sym, bars)
    for _, sym, _ in CORE_ETFS:
        store.save(sym, [bar(d, 100 * (1.0003 ** i), 0.005, 5e7) for i, d in enumerate(days)])
    store.save(NIFTY.symbol, [bar(d, 20000 * (1.0004 ** i), 0.01) for i, d in enumerate(days)])


@pytest.fixture
def store(tmp_path):
    s = HistoryStore(tmp_path / "history.sqlite3")
    fill_store(s, weekdays(date(2023, 1, 2), 520))
    return s


def test_replay_prices_follow_the_time_of_day(store):
    src = HistoricalMarketData(store, ["AAA-EQ"])
    d = src.trading_days("AAA-EQ")[300]
    b = src._bar("AAA-EQ", d)
    inst = Instrument("AAA-EQ", "1")
    at = lambda h, m: datetime.combine(d, time(h, m), IST)  # noqa: E731
    assert [src.quote(inst, at(*t)).price for t in ((9, 20), (11, 0), (13, 30), (15, 15))] == \
           [b.open, b.low, b.high, b.close]
    history = src.daily_candles(inst, at(15, 15), 260)
    assert len(history) == 260 and history[-1].start.date() < d, "no look-ahead: bars before today only"


def test_download_uses_windows_and_is_incremental(tmp_path):
    s = HistoryStore(tmp_path / "h.sqlite3")
    calls = []

    class Client:
        def get_candles(self, inst, interval, a, b):
            calls.append((a.date(), b.date()))
            return [bar(d, 100) for d in weekdays(a.date(), 400) if d <= b.date()]

    inst = Instrument("AAA-EQ", "1")
    download(s, Client(), [inst], date(2016, 1, 1), date(2026, 1, 1))
    assert len(calls) == 2 and calls[0][1] - calls[0][0] == timedelta(days=1900)
    assert calls[1][0] == calls[0][1] + timedelta(days=1), "windows touch, no gap"
    calls.clear()
    assert download(s, Client(), [inst], date(2016, 1, 1), date(2026, 1, 1))["AAA-EQ"].startswith("ok")
    assert calls and calls[0][0] > date(2017, 1, 1), "second run starts after what is stored"


def test_quality_check_finds_gaps_jumps_and_bad_bars(tmp_path):
    s = HistoryStore(tmp_path / "q.sqlite3")
    days = weekdays(date(2024, 1, 1), 30)
    bars = [bar(d, 100) for d in days]
    bars[10] = bar(days[10], 160)                       # +60%: looks like a missed adjustment
    bars[11] = bar(days[11], 125)                       # -22%: a big but plausible real move
    del bars[20]                                        # a missing day
    bars[5] = Candle(bars[5].start, 100, 90, 95, 100, 1)  # high below low
    s.save("AAA-EQ", bars)
    kinds = {i.kind for i in check_quality(s, days)}
    assert kinds == {"gap", "jump", "big move", "bad bar"}


def test_backtest_runs_the_real_engine_on_history(store, tmp_settings):
    days = HistoricalMarketData(store, [NIFTY.symbol]).trading_days()
    r = run_backtest(store, start=days[280], end=days[-1], capital=10_000_000, settings=tmp_settings)
    assert r.days == len(days) - 280
    parts = {p["part"]: p for p in r.by_part}
    assert parts["core"]["actual_pct"] > 50, "core invested its 60% in ETFs"
    assert parts["swing"]["trades"] > 0, "swing traded on the replayed history"
    assert r.series["axon"][0] > 0 and len(r.series["days"]) == r.days
    assert r.nifty_cagr_pct is not None and r.max_drawdown_pct >= 0
    assert any(k.startswith("swing:") for k in r.exits)
    text = render_report(r)
    assert "Out-of-sample check" in text and "Survivorship bias" in text


def test_backtest_is_repeatable_and_settings_can_be_changed(store, tmp_settings):
    days = HistoricalMarketData(store, [NIFTY.symbol]).trading_days()
    kw = dict(start=days[300], end=days[420], capital=5_000_000, settings=tmp_settings, parts=(Part.SWING,))
    a = run_backtest(store, **kw)
    b = run_backtest(store, **kw)
    assert a.final_value == b.final_value, "same inputs, same result"
    wide = run_backtest(store, overrides={"swing.take_profit_pct": "5"}, **kw)
    assert wide.overrides == {"swing.take_profit_pct": "5"} and wide.final_value != a.final_value
    assert apply_overrides(tmp_settings, {"swing.max_open": "5"}).swing.max_open == 5
    with pytest.raises(ValueError):
        apply_overrides(tmp_settings, {"swing.nope": "1"})


def test_debt_yield_is_accrued_and_a_lock_is_lifted_after_review(store, tmp_settings):
    src = HistoricalMarketData(store, ["LIQUIDETF-EQ"], {"LIQUIDETF-EQ": 6.0})
    flat = HistoricalMarketData(store, ["LIQUIDETF-EQ"])
    d = src.trading_days("LIQUIDETF-EQ")
    gain = (src._bar("LIQUIDETF-EQ", d[-1]).close / flat._bar("LIQUIDETF-EQ", d[-1]).close) - 1
    years = (d[-1] - d[0]).days / 365.25
    assert gain == pytest.approx(1.06 ** years - 1, rel=1e-6)

    # a market-wide fall of 25% for six weeks locks the -15% brake; after the recovery the
    # simulated review must lift it (and only once the drawdown is under the -12% level)
    days = HistoricalMarketData(store, [NIFTY.symbol]).trading_days()
    crash = set(days[360:390])
    for sym in SYMBOLS + [s for _, s, _ in CORE_ETFS] + [NIFTY.symbol]:
        store.save(sym, [Candle(b.start, b.open * f, b.high * f, b.low * f, b.close * f, b.volume)
                         for b in store.candles(sym) for f in [0.75 if b.start.date() in crash else 1.0]])
    r = run_backtest(store, start=days[280], end=days[-1], capital=10_000_000, settings=tmp_settings,
                     parts=(Part.CORE, Part.SWING), review_days=10)
    assert any(b["level"] >= 15 for b in r.brakes), f"drawdown only {r.max_drawdown_pct}%"
    assert r.reviews and all(v["drawdown_pct"] < 12 for v in r.reviews)
    assert r.reviews[0]["restarted"] > max(crash).isoformat()


def test_reports_saved_in_the_same_second_do_not_overwrite_each_other(store, tmp_settings, tmp_path):
    from axon.backtest import save_report

    days = HistoricalMarketData(store, [NIFTY.symbol]).trading_days()
    r = run_backtest(store, start=days[300], end=days[310], settings=tmp_settings, parts=(Part.CORE,))
    paths = {save_report(r, tmp_path / "rep") for _ in range(5)}
    assert len(paths) == 5 and all(p.with_suffix(".json").exists() for p in paths)
