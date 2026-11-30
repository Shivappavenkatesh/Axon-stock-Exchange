"""The intraday scorecard on simulated bars: it must find a planted edge and invent none.

Simulated results say nothing about real edges; they check the machinery.
"""

import numpy as np
import pandas as pd

from axon.config import load_settings
from research.intraday_scorecard import _exit, regime_labels, run, score

MINUTES = list(range(555, 930, 5))  # 09:15 .. 15:25


def simulate(n_sym=12, n_days=90, edge=0.0, seed=7):
    """Random-walk bars; if edge > 0, a stock with a hot (4x volume) green first bar drifts up."""
    rng = np.random.default_rng(seed)
    days = [d.date().isoformat() for d in pd.bdate_range("2025-06-02", periods=n_days)]
    out = {}
    for s in range(n_sym):
        px, rows = 500 * rng.uniform(0.5, 2), []
        for d in days:
            px *= 1 + rng.normal(0, 0.006)
            hot = rng.random() < 0.10
            base, drift = 50_000 * (4 if hot else 1), 0.0
            for k, m in enumerate(MINUTES):
                o = px
                c = px * (1 + rng.normal(drift, 0.004 if k == 0 else 0.0018))
                h = max(o, c) * (1 + abs(rng.normal(0, 0.0008)))
                l = min(o, c) * (1 - abs(rng.normal(0, 0.0008)))
                rows.append((d, m, o, h, l, c, base * (3 if k == 0 else 1) * rng.uniform(0.6, 1.4)))
                px = c
                if k == 0 and hot and c > o:
                    drift = edge
        out[f"S{s:02d}"] = pd.DataFrame(rows, columns=["day", "minute", "open", "high", "low", "close", "volume"])
    return out


def _scorecard(edge):
    data = simulate(edge=edge)
    trades = run(lambda s: data[s], sorted(data), None, tier_min=0.0)
    return trades, score(trades, load_settings()).set_index("engine")


def test_random_prices_have_no_edge_before_costs():
    trades, _ = _scorecard(0.0)
    t = trades.assign(g=(trades["exit"] / trades["entry"] - 1) * trades["side"] * 100)
    assert len(t) > 500
    assert abs(t["g"].mean()) < 0.05, "no engine may find money in a random walk"


def test_a_planted_orb_edge_is_found_by_orb_long_only():
    _, s = _scorecard(0.0006)
    assert s.loc["ORB long (all)", "gross_out"] > 1.0
    assert s.loc["ORB long (top 1)", "gross_out"] > 1.0
    assert s.loc["VWAP reversion", "gross_out"] < 0.3


def test_stop_is_assumed_before_target_in_the_same_bar():
    o, h, l, c = (np.array(x, float) for x in ([100, 100], [100, 103], [100, 97], [100, 100]))
    px, why = _exit(o, h, l, c, np.array([600, 605]), 1, 1, stop=98, target=102)
    assert (px, why) == (98, "stop")


def test_regime_uses_the_previous_day():
    close = pd.Series([100.0] * 150 + [80.0] * 5, index=[f"d{i:03d}" for i in range(155)])
    lab = regime_labels(close)
    assert lab["d150"] != "Bear" and lab["d151"] == "Bear"
