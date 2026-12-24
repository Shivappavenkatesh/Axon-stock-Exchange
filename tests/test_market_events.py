"""Market-event research: expiry days and the day that reacts to an event."""
import pandas as pd

from research.market_events import diff_ci, expiry_days, reaction_days


def _days(a, b):
    return [d.date().isoformat() for d in pd.bdate_range(a, b)]


def test_expiry_last_thursday_then_tuesday_and_holiday_moves_back():
    days = _days("2025-07-01", "2025-10-31")
    days.remove("2025-07-31")  # pretend the last Thursday of July is a holiday
    assert expiry_days(days) == ["2025-07-30", "2025-08-28", "2025-09-30", "2025-10-28"]


def test_reaction_day_during_vs_after_close_and_weekend():
    days = _days("2024-06-03", "2024-06-14")
    ev = pd.DataFrame([{"date": "2024-06-04", "kind": "x", "timing": "during", "name": "a"},
                       {"date": "2024-06-12", "kind": "x", "timing": "after", "name": "b"},
                       {"date": "2024-06-08", "kind": "x", "timing": "during", "name": "c"}])  # a Saturday
    assert list(reaction_days(ev, days)["day"]) == ["2024-06-04", "2024-06-13", "2024-06-10"]


def test_diff_ci_sign():
    a = pd.DataFrame({"n": [1] * 30, "g": [-1.0] * 30})
    b = pd.DataFrame({"n": [1] * 30, "g": [0.0] * 30})
    d, lo, hi = diff_ci(a, b)
    assert d == -1.0 and hi < 0
