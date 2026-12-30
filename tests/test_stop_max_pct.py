"""Owner, 30 Dec 2026: a stop may be capped at a % below the buy price (intraday 1%; swing off)."""

from axon.config import IntradayRules, SwingRules
from axon.sizing import capped_stop


def test_intraday_caps_at_1_pct_swing_does_not():
    assert IntradayRules().stop_max_pct == 1.0 and SwingRules().stop_max_pct == 0.0
    assert capped_stop(100.0, 97.5, 0.0) == 97.5


def test_a_wide_stop_is_moved_up_to_1_pct():
    # SHUKRAMED on 30 Dec: bought 95.98, ATR stop 93.59 (2.5% below)
    assert round(capped_stop(95.98, 93.59, 1.0), 2) == 95.02


def test_a_stop_already_tighter_is_kept():
    assert capped_stop(100.0, 99.5, 1.0) == 99.5
