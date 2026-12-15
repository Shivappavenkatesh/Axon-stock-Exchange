"""Results-day drift engines: the right side, entry, stop and exit on hand-made bars."""

import numpy as np
import pandas as pd

from research.results_drift import daily_trades, intraday_trades


def _day(path):
    """5-minute bars 09:15-15:25 whose opens follow `path` (a function of the bar index)."""
    m = np.arange(555, 930, 5)
    o = np.array([path(i) for i in range(len(m))], dtype=float)
    c = np.r_[o[1:], o[-1]]
    return pd.DataFrame({"minute": m, "open": o, "high": np.maximum(o, c) + 0.1, "low": np.minimum(o, c) - 0.1,
                         "close": c, "volume": 1000.0})


def test_gap_up_that_keeps_rising_is_followed_and_faded():
    day = _day(lambda i: 103 + 0.05 * i)  # opens 3% above a 100 close and drifts up all day
    t = {x[0]: x for x in intraday_trades(day, 100.0, "after close", pd.Timestamp("2026-10-09 16:00"))}
    assert set(t) == {"Gap follow", "Gap fade", "Opening drive"}
    name, side, entry, px, why = t["Gap follow"]
    assert side == 1 and entry == day["open"][3] and why == "time" and px > entry  # 09:30 entry, out at 14:45
    assert t["Gap fade"][1] == -1 and t["Gap fade"][4] == "stop"  # short against the rise is stopped out
    assert t["Opening drive"][1] == 1


def test_small_gap_only_gives_the_opening_drive():
    day = _day(lambda i: 100.5 - 0.01 * i)
    t = intraday_trades(day, 100.0, "pre-open", pd.Timestamp("2026-10-09 08:00"))
    assert [x[0] for x in t] == ["Opening drive"]


def test_market_hours_release_enters_15_minutes_later_in_the_move():
    day = _day(lambda i: 100 - 0.2 * max(0, i - 36))  # flat until 12:15, then falls
    t = intraday_trades(day, 100.0, "market hours", pd.Timestamp("2026-10-09 12:17"))
    assert len(t) == 1
    name, side, entry, px, why = t[0]
    assert name == "Market-hours release" and side == -1
    assert entry == day.loc[day["minute"] == 755, "open"].item()  # 12:17 + 15 min -> the 12:35 bar
    assert intraday_trades(day, 100.0, "market hours", pd.Timestamp("2026-10-09 13:45")) == []  # too late


def test_daily_drift_needs_a_3pct_day_and_tier_a():
    days = [f"2026-01-{d:02d}" for d in range(1, 31)]
    close = [100.0] * 22 + [104.0] + [105.0 + i for i in range(7)]
    px = pd.DataFrame({"day": days, "close": close, "volume": 1e7})
    nifty = pd.Series(100.0, index=days)
    t = daily_trades(px, nifty, [days[22]], tier_min=1e8)
    assert [x[0] for x in t] == ["Drift 5 days"] and t[0][2:4] == (104.0, close[27])
    assert daily_trades(px, nifty, [days[22]], tier_min=1e10) == []  # not tier A
