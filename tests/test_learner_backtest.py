"""The learner on simulated bars: it must find a planted pattern and invent none in random prices.

Simulated results say nothing about real edges; they check the machinery (no look-ahead, the
walk-forward, the selection and the scoring).
"""

import numpy as np
import pandas as pd

from axon.config import load_settings
from research.learner_backtest import FEATURES, build_rows, evaluate, select, walk_forward

MINUTES = list(range(555, 930, 5))  # 09:15 .. 15:25


def simulate(n_sym=12, n_days=150, edge=0.0, seed=3):
    """Random-walk bars. With edge > 0, a stock up over the last 30 minutes keeps drifting up for
    the next hour (and down after a fall): a pattern only visible in past bars."""
    rng = np.random.default_rng(seed)
    days = [d.date().isoformat() for d in pd.bdate_range("2024-01-01", periods=n_days)]
    out = {}
    for s in range(n_sym):
        px, rows = 500 * rng.uniform(0.5, 2), []
        for d in days:
            px *= 1 + rng.normal(0, 0.006)
            closes = []
            for k, m in enumerate(MINUTES):
                drift = 0.0
                if edge and len(closes) >= 7:
                    drift = edge * np.sign(closes[-1] / closes[-7] - 1)
                o = px
                c = px * (1 + drift + rng.normal(0, 0.002))
                h = max(o, c) * (1 + abs(rng.normal(0, 0.0005)))
                l = min(o, c) * (1 - abs(rng.normal(0, 0.0005)))
                rows.append((d, m, o, h, l, c, 50_000 * rng.uniform(0.6, 1.4)))
                closes.append(c)
                px = c
        out[f"S{s:02d}"] = pd.DataFrame(rows, columns=["day", "minute", "open", "high", "low", "close", "volume"])
    return out


def small_model():
    from sklearn.ensemble import HistGradientBoostingRegressor
    return HistGradientBoostingRegressor(max_iter=60, max_depth=3, min_samples_leaf=50, random_state=0)


def _rows(edge):
    data = simulate(edge=edge)
    load = data.__getitem__
    return build_rows(load, sorted(data), tier_min=0.0, sectors={s: "A" if s < "S06" else "B" for s in data})


def _learner(res, name="Learner (60 min)", notional=100_000.0):
    return next(r for r in res["engines"] if r["engine"] == name and r["notional"] == notional)


def test_features_use_only_the_past():
    rows = _rows(0.0)
    assert set(FEATURES) <= set(rows.columns)
    # the 09:30 decision sees only the 09:15-09:25 bars: a 5-minute return exists, a 15-minute one cannot
    first = rows[rows["minute"] == 570]
    assert first["r1"].notna().all() and first["r3"].isna().all()
    assert rows.loc[rows["minute"] == 630, "r12"].notna().all()
    # the label starts at the entry (the decision bar's open), never before
    assert (rows["entry"] > 0).all() and rows["y60"].notna().all()


def test_finds_nothing_in_random_prices():
    settings = load_settings()
    res = evaluate(_rows(0.0), settings, train_months=3, model_factory=small_model)
    ic_first, ic_last = res["ic"]["60 min"]
    assert abs(ic_last) < 0.05
    r = _learner(res)
    assert not r["passes"]
    # few trades clear the hurdle in noise (it predicts ~0), and they earn no more than chance
    assert r["trades_in"] + r["trades_out"] < 200
    assert r["net_out"] < 0.30


def test_finds_a_planted_pattern():
    settings = load_settings()
    res = evaluate(_rows(0.0008), settings, train_months=3, model_factory=small_model)
    ic_first, ic_last = res["ic"]["60 min"]
    assert ic_last > 0.10
    learner, rnd = _learner(res), _learner(res, "Random picks (60 min)")
    assert learner["net_out"] > 0.30 > rnd["net_out"]
    assert learner["trades_out"] >= 60


def test_walk_forward_never_trades_its_training_months():
    rows = _rows(0.0)
    pred = walk_forward(rows, "y60", train_months=3, model_factory=small_model)
    months = sorted(rows["month"].unique())
    assert pred[rows["month"].isin(months[:3])].isna().all()
    assert pred[rows["month"].isin(months[3:])].notna().all()


def test_select_respects_hurdle_slots_and_one_trade_a_day():
    rows = pd.DataFrame({"symbol": ["A", "B", "C", "D", "A"], "day": ["d1"] * 4 + ["d1"],
                         "minute": [570, 570, 570, 570, 600], "entry": [100.0] * 5, "exit60": [101.0] * 5,
                         "exiteod": [102.0] * 5})
    pred = pd.Series([0.5, 0.1, -0.4, 0.3, 0.9])
    t = select(rows, pred, "y60", hurdle=0.2, per_slot=1)
    # A long at 09:30 (strongest long), C short; B under the hurdle; D beyond the slot; A again at 10:00 refused
    assert sorted(zip(t["symbol"], t["side"])) == [("A", 1), ("C", -1)]
