"""Owner, 31 Dec 2026: intraday holds winners - no 2 ATR target; it sells on a 5-minute close below
VWAP, the stop or 14:45 (research/intraday_hold_winners.py). Every book: paper equals LIVE (charter)."""

import dataclasses

from axon.config import IntradayRules, load_settings
from axon.models import Mode, Part, Signal
from tests.conftest import at


def test_intraday_has_no_target_in_every_book_by_default(system):
    assert IntradayRules().use_target is False and load_settings().intraday.use_target is False
    eng = system.engine
    eng.s = dataclasses.replace(eng.s, intraday=dataclasses.replace(eng.s.intraday, use_target=False))
    assert eng._no_target(Part.INTRADAY, Mode.PAPER)
    assert eng._no_target(Part.INTRADAY, Mode.LIVE)  # paper equals LIVE
    assert not eng._no_target(Part.SWING, Mode.PAPER)
    eng.s = dataclasses.replace(eng.s, intraday=dataclasses.replace(eng.s.intraday, use_target=True))
    assert not eng._no_target(Part.INTRADAY, Mode.PAPER)


def test_a_paper_intraday_buy_is_opened_without_a_target(system):
    eng = system.engine
    eng.s = dataclasses.replace(eng.s, intraday=dataclasses.replace(eng.s.intraday, use_target=False))
    inst = eng.candidates(Part.INTRADAY)[0]
    sig = Signal(Part.INTRADAY, inst, 1000.0, 950.0, 1100.0, 1.0, "test")   # wide stop: passes the cost test
    out = eng._enter(sig, Mode.PAPER, at(10, 20), eng.risk.evaluate_brakes("paper", at(10, 20)), {})
    assert out.startswith("BUY") and "target" not in out
    pos = [p for p in system.ledger.open_positions("paper") if p.symbol == inst.symbol]
    assert pos and pos[0].target is None
