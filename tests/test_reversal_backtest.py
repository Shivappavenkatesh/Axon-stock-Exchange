"""The reversal backtest on simulated daily prices: it must find a planted bounce and invent none."""

import numpy as np
import pandas as pd

from axon.config import load_settings
from research.reversal_backtest import add_costs, trades_for


def panels(bounce: float, n_sym=40, n_days=600, seed=3):
    """Random walks; with bounce > 0, a stock's 3-day return is partly given back over the next 3 days."""
    rng = np.random.default_rng(seed)
    r = rng.normal(0, 0.02, (n_days, n_sym))
    for t in range(3, n_days):
        r[t] -= bounce * r[t - 3:t].sum(axis=0) / 3
    days = [d.date().isoformat() for d in pd.bdate_range("2020-01-01", periods=n_days)]
    close = pd.DataFrame(100 * np.exp(np.cumsum(r, axis=0)), index=days, columns=[f"S{i}" for i in range(n_sym)])
    open_ = close.shift(1).fillna(close)
    elig = pd.DataFrame(True, index=days, columns=close.columns)
    up = pd.Series(True, index=days)
    return open_, close, elig, up


def test_random_prices_do_not_beat_the_market():
    t = trades_for(*panels(0.0), 3, 3, "all", "close")
    assert len(t) > 1000
    assert abs((t["gross"] - t["bench"]).mean()) < 0.002


def test_a_planted_bounce_is_found_and_costs_are_charged():
    t = trades_for(*panels(0.5), 3, 3, "all", "close")
    assert (t["gross"] - t["bench"]).mean() > 0.01
    c = add_costs(t, load_settings(), 0.05)
    assert 0.0015 < c["cost"].mean() < 0.004, "delivery round trip about 0.25% at ₹1 lakh"


def test_a_held_stock_is_not_bought_again():
    t = trades_for(*panels(0.0), 3, 5, "all", "close")
    days = sorted(t["day"].unique())
    pos = {d: i for i, d in enumerate(days)}
    for _, g in t.groupby("symbol"):
        gaps = np.diff([pos[d] for d in g["day"]])
        assert (gaps > 5).all()
