"""Do the top candidates pick better? (owner, 30 Dec 2026). The peer review compares the top 5
signals of each cycle with the other signals, and, for each factor recorded with a signal, the
higher half with the lower half. Nothing here changes a trade: sizing waits for the evidence."""

from __future__ import annotations

import json

from axon.decisions import build_rows
from axon.models import Instrument, Part, Signal
from axon.peer_aggregate import _dynamic_comparisons, day_values
from axon.peer_review import factors_of, signal_splits
from tests.conftest import at


def _items():
    # ranks 1-8; the top 5 net +1, the others -1; higher pace goes with the better trades
    return [{"net": 1.0 if r <= 5 else -1.0, "rank": r, "score": 10 - r,
             "factors": {"pace": 10 - r, "change": 1.0, "sector": 0.5}} for r in range(1, 9)]


def test_top_5_against_the_other_signals_and_each_factors_halves():
    s = signal_splits(_items())
    assert s["top 5"] == [1.0] * 5 and s["other signals"] == [-1.0] * 3
    assert sum(s["pace: higher half"]) > sum(s["pace: lower half"])
    assert "change: higher half" not in s, "a factor with one value for every stock cannot be split"


def test_the_signal_rows_carry_their_factors():
    inst = Instrument("AAA-EQ", "1")
    sig = Signal(Part.INTRADAY, inst, 100.0, 99.0, 102.0, 3.2, "steady climb above VWAP")
    rows = build_rows(now=at(10, 20), book="paper", part="intraday", strategy="intraday_vwap", universe=[inst],
                      eligible=["AAA-EQ"], scan={}, evaluated=["AAA-EQ"], signals=[(sig, "BUY 10 AAA-EQ")],
                      factors={"AAA-EQ": {"pace": 6.5, "change": 2.1, "sector": 0.4}})
    assert factors_of(rows[0]) == {"pace": 6.5, "change": 2.1, "sector": 0.4}


def test_the_aggregate_compares_top_5_and_the_factors_day_by_day():
    report = {"intraday": {"splits": {"top 5": {"n": 5, "mean": 1.0}, "other signals": {"n": 3, "mean": -1.0},
                                      "pace: higher half": {"n": 4, "mean": 0.5},
                                      "pace: lower half": {"n": 4, "mean": 0.0}}},
              "swing": {"matured": {"5": {"from": "2026-12-23", "summary": {
                  "top 5": {"n": 5, "mean": 2.0}, "other signals": {"n": 9, "mean": 0.5}}}}}}
    v = day_values(report)
    assert v["split: top 5"] == 1.0 and v["swing 5d: split: other signals"] == 0.5
    names = [c[0] for c in _dynamic_comparisons([v])]
    assert "top 5 vs other signals" in names and "pace: higher vs lower half" in names
    assert "swing 5d top 5 vs other signals" in names


def test_the_engine_records_todays_factors_for_each_signal(system):
    system.data.set_climb("AAA-EQ")
    system.engine._sectors.update({"AAA-EQ": "Banks", "BBB-EQ": "Banks", "CCC-EQ": "Banks", "DDD-EQ": "Banks"})
    system.engine.today = lambda now: {
        "AAA-EQ": {"change": 2.0, "value": 9e7, "pace": 3.0}, "BBB-EQ": {"change": 1.0, "value": 1e7, "pace": 1.0},
        "CCC-EQ": {"change": 0.5, "value": 1e7, "pace": 1.0}, "DDD-EQ": {"change": -0.3, "value": 1e7, "pace": 1.0}}
    system.engine.run_cycle(at(10, 20))
    rows = [r for r in system.ledger.decisions("paper", at(10, 20).date(), Part.INTRADAY) if r["symbol"] == "AAA-EQ"]
    f = factors_of(next(r for r in rows if r["detail"]))
    assert f["change"] == 2.0 and f["pace"] == 3.0 and abs(f["sector"] - 0.4) < 1e-9
