"""End-of-day peer review: time-aligned outcomes, no look-ahead, honest gaps."""

from __future__ import annotations

from datetime import datetime, timedelta

from axon.clock import IST
from axon.costs import CostModel
from axon.config import CostSchedule
from axon.models import Candle, Mode, Part
from axon.peer_review import build, intraday_outcome, render, review_swing
from tests.conftest import MONDAY, SYMBOLS, at


def bars(day: datetime, closes, start_hm=(9, 15)):
    t = day.replace(hour=start_hm[0], minute=start_hm[1], second=0, microsecond=0)
    out = []
    for c in closes:
        out.append(Candle(t, c, c + 1, c - 1, c, 1000))
        t += timedelta(minutes=5)
    return out


def test_outcome_starts_at_the_decision_and_exits_at_1445():
    day = MONDAY
    # 75 bars 09:15-15:25; a spike to 2000 at 09:15 happens before the decision and must not count
    closes = [2000.0] + [100.0] * 74
    b = bars(day, closes)
    anchor = at(10, 0)
    o = intraday_outcome(b, anchor, 100.0)
    assert o["mfe"] < 2, "the 09:15 spike is before the decision: not counted"
    exit_bar = next(x for x in b if x.start.astimezone(IST).time().strftime("%H:%M") == "14:45")
    assert o["exit"] == exit_bar.open
    assert intraday_outcome([], anchor, 100.0) is None, "no bars: unavailable, not zero"


def _decision(ts, sym, outcome, price, sector="IT", reason="r", rank=None):
    return dict(ts=ts.isoformat(), day=ts.date().isoformat(), book="paper", part="intraday", strategy="x",
                symbol=sym, sector=sector, outcome=outcome, reason=reason, detail=None, score=None, rank=rank,
                price=price, price_ts=None)


def test_report_groups_peers_and_marks_missing_data(system):
    led = system.ledger
    t1, t2 = at(10, 0), at(10, 30)
    led.record_decisions([_decision(t1, "AAA-EQ", "strategy_rule_failed", 100.0, reason="VWAP: below"),
                          _decision(t1, "BBB-EQ", "strategy_rule_failed", 200.0),
                          _decision(t1, "CCC-EQ", "missing_or_stale_data", None),
                          _decision(t1, "DDD-EQ", "strategy_rule_failed", 50.0, sector="Auto"),
                          _decision(t2, "AAA-EQ", "filled", 101.0, rank=1),
                          _decision(t2, "BBB-EQ", "cost_test", 202.0, reason="cost test failed (9 vs 20)", rank=2),
                          _decision(t2, "CCC-EQ", "missing_or_stale_data", None),
                          _decision(t2, "DDD-EQ", "strategy_rule_failed", 50.0, sector="Auto")])
    up = {"AAA-EQ": [100.0] * 9 + [110.0] * 66, "BBB-EQ": [200.0] * 9 + [190.0] * 66,
          "DDD-EQ": [50.0] * 75}
    rep = build(led, MONDAY.date(), "paper", lambda s: bars(MONDAY, up[s]) if s in up else [],
                CostModel(CostSchedule()))
    intr = rep["intraday"]
    assert intr["counts"] == {"filled": 1, "cost_test": 1, "missing_or_stale_data": 1, "strategy_rule_failed": 1}
    filled = intr["groups"]["filled"][0]
    assert filled["symbol"] == "AAA-EQ" and filled["time"] == "10:30" and filled["price"] == 101.0
    assert 8 < filled["gross"] < 9.5 and filled["net"] < filled["gross"], "from 101 at 10:30 to 110, after costs"
    blocked = intr["groups"]["qualified, not bought"][0]
    assert blocked["symbol"] == "BBB-EQ" and blocked["outcome"] == "cost_test" and blocked["net"] < 0
    assert [i["symbol"] for i in intr["groups"]["not evaluated"]] == ["CCC-EQ"]
    assert "net" not in intr["groups"]["not evaluated"][0], "no outcome invented for missing data"
    peer = intr["sector_peers"][0]
    assert peer["symbol"] == "AAA-EQ" and peer["peers"] == 1 and peer["peer_net"] < 0, "BBB-EQ, same sector"
    text = render(rep)
    assert "Not evaluated: missing_or_stale_data 1" in text and "cost_test" in text


def test_swing_outcomes_use_later_decision_prices_only():
    def row(day, sym, outcome, price):
        return dict(ts=f"{day}T15:15:00+05:30", day=day, symbol=sym, outcome=outcome, price=price, reason="r",
                    sector="", rank=None)
    days = ["2026-12-01", "2026-12-02"]
    hist = [row(days[0], "AAA-EQ", "filled", 100.0), row(days[0], "BBB-EQ", "strategy_rule_failed", 100.0),
            row(days[1], "AAA-EQ", "exposure_or_duplicate", 110.0), row(days[1], "BBB-EQ", "strategy_rule_failed", 95.0)]
    from datetime import date

    out = review_swing(hist, date(2026, 12, 2), CostModel(CostSchedule()), 1e7)
    one = out["matured"][1]
    assert one["from"] == days[0]
    assert 9 < one["summary"]["filled"]["mean"] < 10 and one["summary"]["evaluated, no signal"]["mean"] < -5
    assert "unavailable" in out["matured"][5], "not enough history: marked, not estimated"


def test_the_close_writes_a_peer_review_from_a_real_cycle(system, monkeypatch, tmp_path):
    from axon import peer_review
    from axon.intraday_history import IntradayStore

    monkeypatch.setenv("AXON_INTRADAY_DB", str(tmp_path / "intraday.sqlite3"))
    system.data.set_climb("AAA-EQ")
    system.engine.run_cycle(at(10, 20))
    store = IntradayStore(tmp_path / "intraday.sqlite3")
    store.save("AAA-EQ", bars(MONDAY, [1000.0 + i for i in range(75)]))
    paths = peer_review.run_for_day(system, at(15, 35))
    assert len(paths) == 1 and paths[0].exists()
    text = paths[0].read_text(encoding="utf-8")
    assert "AAA-EQ" in text and "filled" in text and "live feed off now" in text
    assert paths[0].with_suffix(".json").exists()


def test_with_the_feed_off_the_bars_saved_to_disk_earlier_are_used(tmp_path):
    # 22 Dec 2026: power lost at 14:57, Axon restarted at 15:54 with no live feed
    from axon.feed_journal import BarJournal
    from axon.intraday_history import IntradayStore
    from axon.models import Instrument
    from axon.peer_review import save_feed_bars

    inst = Instrument("AAA-EQ", "101", "NSE")
    morning = bars(MONDAY, [100.0 + i for i in range(12)])          # 09:15 to 10:15
    BarJournal(tmp_path / "feed").add(inst.token, morning, morning[0].start, morning[-1].start + timedelta(minutes=5))
    store = IntradayStore(tmp_path / "intraday.sqlite3")
    note = save_feed_bars(None, [inst, inst], store, at(15, 55), journal_dir=tmp_path / "feed")
    assert "12 bars of 1 stocks restored" in note
    assert len(store.days("AAA-EQ", MONDAY.date(), MONDAY.date())[MONDAY.date()]) == 12
    assert "live feed off now" in save_feed_bars(None, [inst], store, at(15, 55), journal_dir=tmp_path / "none")
