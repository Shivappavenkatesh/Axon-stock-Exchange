"""Decision capture for the peer review: every stock gets one outcome per decision cycle, with
a reason code, and the capture never changes a trading decision."""

from __future__ import annotations

from datetime import timedelta

from axon.decisions import NOT_EVALUATED, QUALIFIED, STAGE, best_of_day, classify
from axon.market_filter import FilterState
from axon.models import Mode, Part
from tests.conftest import MONDAY, SYMBOLS, at
from tests.test_parts import WEDNESDAY, daily_trend


def rows_at(system, ts, part=Part.INTRADAY):
    return [r for r in system.ledger.decisions("paper", MONDAY.date() if ts.date() == MONDAY.date() else ts.date(), part)
            if r["ts"] == ts.isoformat()]


def test_engine_outcome_texts_map_to_reason_codes():
    assert classify("BUY 10 AAA-EQ @ 1000.00 (intraday, paper)")[0] == "filled"
    assert classify("skip AAA-EQ: market filter: India VIX 22.0 above 20.0")[0] == "market_filter"
    assert classify("skip AAA-EQ: cost test failed (120 vs risk 500)")[0] == "cost_test"
    assert classify("skip AAA-EQ: intraday money all in use (room for 0 of 30 shares)")[0] == "qualified_ranked_lower"
    assert classify("skip AAA-EQ: AAA-EQ already held by swing")[0] == "exposure_or_duplicate"
    assert classify("skip AAA-EQ: already traded today")[0] == "exposure_or_duplicate"
    assert classify("skip AAA-EQ: known event: results on 18 Dec")[0] == "event_filter"
    assert classify("skip AAA-EQ: order REJECTED margin")[0] == "order_failed"
    assert classify("skip AAA-EQ: intraday halted for the day")[0] == "risk_limit"
    assert classify("skip AAA-EQ: entry window closed")[0] == "entry_window_closed"
    assert set(QUALIFIED) | set(NOT_EVALUATED) | {"strategy_rule_failed"} == set(STAGE)


def test_every_stock_gets_one_outcome_and_missing_data_is_not_a_rejection(system):
    system.data.set_climb("AAA-EQ")  # signals and is bought
    system.data.set_climb("BBB-EQ", start=2000.0, step=-2.0)  # falls under VWAP: setup fails
    # CCC-EQ and DDD-EQ have no prices at all
    system.engine.run_cycle(at(10, 20))
    rows = rows_at(system, at(10, 20))
    assert sorted(r["symbol"] for r in rows) == sorted(SYMBOLS), "one row per universe stock"
    by = {r["symbol"]: r for r in rows}
    assert by["AAA-EQ"]["outcome"] == "filled" and by["AAA-EQ"]["rank"] == 1 and by["AAA-EQ"]["price"]
    assert by["BBB-EQ"]["outcome"] == "strategy_rule_failed" and "VWAP" in by["BBB-EQ"]["reason"]
    for sym in ("CCC-EQ", "DDD-EQ"):
        assert by[sym]["outcome"] == "missing_or_stale_data", "no data is not a failed setup"


def test_a_blocked_signal_keeps_the_rule_that_blocked_it(system):
    system.data.set_climb("AAA-EQ")
    system.engine._filter_override = lambda part, now: FilterState(False, "India VIX 24.0 above 20.0")
    system.engine.run_cycle(at(10, 20))
    by = {r["symbol"]: r for r in rows_at(system, at(10, 20))}
    assert by["AAA-EQ"]["outcome"] == "market_filter" and "VIX" in by["AAA-EQ"]["reason"]
    assert by["AAA-EQ"]["outcome"] in QUALIFIED


def test_scan_stops_are_counted_as_not_evaluated(system):
    for sym in SYMBOLS:
        system.data.set_climb(sym)
    system.data.refuse_candles.add("*")
    system.engine.run_cycle(at(10, 20))
    outcomes = {r["outcome"] for r in rows_at(system, at(10, 20))}
    assert outcomes <= {"broker_rate_limit", "scan_budget"}, outcomes


def test_capture_never_changes_or_blocks_a_decision(system, tmp_path):
    import dataclasses

    from axon.context import build

    def run(ax):
        ax.data.set_climb("AAA-EQ")
        ax.data.set_climb("BBB-EQ")
        for t in (at(10, 20), at(10, 25), at(10, 30)):
            ax.engine.run_cycle(t)
        return [(o["symbol"], o["side"], o["quantity"]) for o in ax.ledger.orders()]

    normal = run(system)

    def broken(rows):
        raise RuntimeError("disk full")

    system.ledger.record_decisions = broken  # capture fails: trading must not notice
    settings = dataclasses.replace(system.settings, db_path=tmp_path / "other.sqlite3")  # its own books
    other = build(settings, alert_sender=lambda m: None, real_data=system.data, live_broker=system.live)
    other.engine._filter_override = system.engine._filter_override
    other.engine._sleep = lambda s: None
    other.engine._free_gb = lambda p: 100.0
    other.ledger.record_decisions = broken
    other.ledger.record_cash_flow("paper", "deposit", 1_000_000, MONDAY.replace(hour=8))
    for sym in SYMBOLS:
        other.ledger.save_adtv(sym, MONDAY.date(), 1e10)
    other.data = system.data
    assert normal and run(other) == normal
    assert other.ledger.decisions("paper", MONDAY.date()) == []


def test_swing_capture_keeps_the_failed_rule_and_best_of_day(system):
    system.ledger.set_mode(Part.INTRADAY, Mode.OFF, at(8, 0), "test")
    system.ledger.set_mode(Part.SWING, Mode.PAPER, at(8, 0), "test")
    system.data.daily["AAA-EQ"] = daily_trend()
    system.data.price_override["AAA-EQ"] = system.data.daily["AAA-EQ"][-1].high - 1  # no trigger
    system.engine.run_cycle(at(15, 15))
    rows = system.ledger.decisions("paper", MONDAY.date(), Part.SWING)
    by = {r["symbol"]: r for r in rows}
    assert by["AAA-EQ"]["outcome"] == "strategy_rule_failed"
    assert by["AAA-EQ"]["reason"].startswith("trigger: price")
    best = best_of_day(rows)
    assert set(best) == set(SYMBOLS)
