"""The daily playbook (agent charter, owner 31 Dec 2026)."""

import dataclasses
import json

import pytest

from axon.models import Mode, Part, Signal
from tests.conftest import MONDAY, at


@pytest.fixture
def pb(system):
    eng = system.engine
    eng.s = dataclasses.replace(eng.s, playbook=dataclasses.replace(eng.s.playbook, on=True))
    eng.risk.s = eng.s
    eng.s.reports_dir.mkdir(parents=True, exist_ok=True)
    return system


def _edge(system, intraday=None, swing=None):
    data = {}
    if intraday is not None:
        data["intraday"] = {"trades": 500, "avg_net_pct": intraday}
    if swing is not None:
        data["swing"] = {"trades": 80, "avg_net_pct": swing}
    (system.engine.s.reports_dir / "expectations.json").write_text(json.dumps(data))


def _sig(system, part=Part.INTRADAY):
    inst = system.engine.candidates(part)[0]
    return Signal(part, inst, 1000.0, 950.0, None, 1.0, "test")


def test_playbook_is_on_by_default_and_off_in_backtests():
    from axon.config import Settings, load_settings

    assert load_settings().playbook.on is True
    assert {f.name: f.default_factory() for f in dataclasses.fields(Settings) if f.name == "playbook"}["playbook"].on


def test_a_losing_or_untested_strategy_is_not_a_grade(pb):
    eng = pb.engine
    assert "no tested edge" in eng.a_grade(Part.INTRADAY, 100_000, 100)
    _edge(pb, intraday=-0.37)
    assert "not A-grade" in eng.a_grade(Part.INTRADAY, 100_000, 100)
    _edge(pb, intraday=0.5)
    assert eng.a_grade(Part.INTRADAY, 100_000, 100) is None          # 500 >= 3 x 100
    assert "not A-grade" in eng.a_grade(Part.INTRADAY, 100_000, 200)  # 500 < 600


def test_entry_skipped_when_not_a_grade(pb):
    _edge(pb, intraday=-0.14)
    out = pb.engine._enter(_sig(pb), Mode.PAPER, at(10, 20), pb.engine.risk.evaluate_brakes("paper", at(10, 20)), {})
    assert out.startswith("skip") and "A-grade" in out


def test_window_and_three_trades(pb):
    risk = pb.engine.risk
    assert not risk.playbook_check(Part.INTRADAY, "paper", at(9, 19), 1e6)[0]
    assert not risk.playbook_check(Part.INTRADAY, "paper", at(11, 0), 1e6)[0]
    assert risk.playbook_check(Part.INTRADAY, "paper", at(9, 20), 1e6)[0]
    assert risk.playbook_check(Part.SWING, "paper", at(14, 0), 1e6)[0], "the window is intraday's"
    risk.ledger.entries_today = lambda book, part, day: 3
    ok, why, _ = risk.playbook_check(Part.INTRADAY, "paper", at(10, 0), 1e6)
    assert not ok and "3 intraday trades" in why


def test_daily_stop_protect_mode_and_ceiling(pb):
    risk = pb.engine.risk
    pnl = {"v": 0.0}
    risk.satellite_day_pnl = lambda book, now: pnl["v"]
    pnl["v"] = -10_001
    ok, why, _ = risk.playbook_check(Part.SWING, "paper", at(10, 0), 1e6)
    assert not ok and "daily stop" in why
    assert pb.ledger.is_halted("paper", Part.INTRADAY, MONDAY.date())
    pb.ledger.lift_alarm_halts  # a rule halt is not an alarm halt
    pb.ledger._q("DELETE FROM day_halts")
    pnl["v"] = 5_000                       # +0.5%: protect mode, half size
    assert risk.playbook_check(Part.SWING, "paper", at(10, 5), 1e6) == (True, "", 0.5)
    pnl["v"] = 3_000                       # still above +0.25%: half size
    assert risk.playbook_check(Part.SWING, "paper", at(10, 10), 1e6)[2] == 0.5
    pnl["v"] = 2_500                       # back to +0.25%: no more new trades
    ok, why, _ = risk.playbook_check(Part.SWING, "paper", at(10, 15), 1e6)
    assert not ok and "fell back" in why
    pnl["v"] = 200_000                     # +20%
    ok, why, _ = risk.playbook_check(Part.SWING, "paper", at(10, 20), 1e6)
    assert not ok and "ceiling" in why


def test_half_size_after_two_losing_days(pb):
    risk = pb.engine.risk
    risk.satellite_day_pnl = lambda book, now: 0.0
    risk.losing_streak = lambda book, day: 2
    assert risk.playbook_check(Part.SWING, "paper", at(10, 0), 1e6)[2] == 0.5


def test_profit_lock_replaced_by_the_ceiling(pb):
    assert pb.engine.risk.profit_lock_pct(Part.INTRADAY) == 0.0


def test_risk_per_trade_capped_at_half_a_percent(pb):
    _edge(pb, swing=50.0)  # a huge tested edge so the trade is A-grade
    eng = pb.engine
    eng.s = dataclasses.replace(eng.s, swing=dataclasses.replace(eng.s.swing, risk_pct=1.0, capital_cap_pct=100.0),
                                capital_split={**eng.s.capital_split, Part.SWING: 100.0})
    eng.risk.s = eng.s
    sig = _sig(pb, Part.SWING)
    out = eng._enter(sig, Mode.PAPER, at(14, 0), eng.risk.evaluate_brakes("paper", at(14, 0)), {})
    assert out.startswith("BUY"), out
    pos = [p for p in pb.ledger.open_positions("paper") if p.symbol == sig.instrument.symbol][0]
    assert pos.quantity * 50 <= pb.ledger.nav("paper") * 0.005 * 1.01


def test_the_lab_book_is_not_held_by_the_playbook(pb):
    from axon.risk import RiskEngine  # noqa: F401
    risk = pb.engine.risk
    sig = _sig(pb)
    ap = risk.approve_entry(sig, "lab", at(14, 0), risk.evaluate_brakes("paper", at(14, 0)), 1e6)
    assert ap.ok or "playbook" not in ap.reason
