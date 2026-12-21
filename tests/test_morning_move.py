import numpy as np
import pandas as pd

from research import morning_move as mm


def _day(prices, start=555):
    """5-minute bars where each bar opens at the previous close and moves to the next price."""
    rows = []
    for i, (a, b) in enumerate(zip(prices[:-1], prices[1:])):
        rows.append(dict(minute=start + 5 * i, open=a, high=max(a, b), low=min(a, b), close=b, volume=1000))
    return pd.DataFrame(rows)


def test_morning_numbers_use_only_bars_before_1030():
    # 15 morning bars rising 100 -> 103, then flat at 103 until 14:45, then a jump the trade must not see
    prices = list(np.linspace(100, 103, 16)) + [103.0] * 52 + [120.0] * 10
    f = mm.day_facts(_day(prices))
    assert abs(f["mm"] - 0.03) < 1e-9
    entry, exit_, why = f["t_nostop"]
    assert entry == 103.0                  # the 10:30 bar's open
    assert exit_ == 103.0 and why == "time"  # out at the 14:45 open, before the jump


def test_stop_at_morning_low_and_breakout():
    up = list(np.linspace(100, 102, 16))                        # morning high 102, low 100
    crash = up + [101.0, 99.0] + [99.0] * 60
    f = mm.day_facts(_day(crash))
    assert f["t_stop"][1] == 100.0 and f["t_stop"][2] == "stop"
    assert "t_break" not in f                                   # never above 102 after 10:30
    brk = up + [101.0, 102.5, 104.0] + [104.0] * 60
    g = mm.day_facts(_day(brk))
    assert g["t_break"][0] == 102.0                             # filled at the morning high
    assert g["t_break"][2] == "time" and g["t_break"][1] == 104.0


def test_engines_pick_top3_per_day():
    rows = []
    for i, move in enumerate([0.05, 0.04, 0.03, 0.02, -0.01]):
        rows.append(dict(symbol=f"S{i}", day="2024-01-02", tier_a=True, mm=move, mvol_ratio=1.0,
                         t_stop=(100.0, 101.0, "time"), t_nostop=(100.0, 101.0, "time"), t_break=np.nan))
    t = mm.engines(pd.DataFrame(rows))
    top = t[t["engine"] == mm.ENGINES[0]]
    assert sorted(top["symbol"]) == ["S0", "S1", "S2"]
    assert list(t[t["engine"] == mm.ENGINES[6]]["symbol"]) == ["S4"]
    assert len(t[t["engine"] == mm.ENGINES[3]]) == 0            # no breakout trades
