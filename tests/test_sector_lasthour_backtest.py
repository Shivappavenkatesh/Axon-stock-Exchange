"""Sector-leader and last-hour backtests on simulated bars: find planted edges, invent none."""

import numpy as np
import pandas as pd

from research.sector_lasthour_backtest import day_features, lasthour_trades, sector_trades
from research.intraday_scorecard import prepare

MINUTES = list(range(555, 930, 5))


def sim(n_sym=12, n_days=80, lasthour=0.0, sector_edge=0.0, seed=5):
    """Random walks. lasthour: the last hour follows the first half-hour's sign.
    sector_edge: a stock up by 09:30 keeps drifting up until 14:45."""
    rng = np.random.default_rng(seed)
    days = [d.date().isoformat() for d in pd.bdate_range("2025-01-01", periods=n_days)]
    feats = []
    for s in range(n_sym):
        px, rows = 100 * rng.uniform(0.5, 2), []
        for d in days:
            start = px
            for k, m in enumerate(MINUTES):
                drift = 0.0
                if m >= 885 and lasthour:
                    drift = lasthour * np.sign(px_0945 / start - 1)
                if 570 <= m < 885 and sector_edge:
                    drift = sector_edge * np.sign(px_0930 / start - 1)
                o, c = px, px * (1 + rng.normal(drift, 0.002))
                rows.append((d, m, o, max(o, c) * 1.0005, min(o, c) * 0.9995, c, 1e6))
                px = c
                if m == 580:
                    px_0945 = c
                if m == 565:
                    px_0930 = c
        df = prepare(pd.DataFrame(rows, columns=["day", "minute", "open", "high", "low", "close", "volume"]))
        feats += day_features(f"S{s}", df, {d: True for d in days})
    return pd.DataFrame(feats)


def _gross(t, prefix):
    t = t[t["variant"].str.startswith(prefix)]
    return ((t["exit"] / t["entry"] - 1) * t["side"]).mean()


def test_random_prices_give_no_last_hour_or_sector_edge():
    f = sim()
    assert abs(_gross(lasthour_trades(f), "last-hour")) < 0.0005
    sector = {f"S{i}": f"sec{i % 4}" for i in range(12)}
    assert abs(_gross(sector_trades(f, sector), "sector")) < 0.002


def test_a_planted_last_hour_edge_is_found():
    t = lasthour_trades(sim(lasthour=0.001))
    assert _gross(t, "last-hour own stock, every day, 14:45") > 0.003


def test_a_planted_sector_drift_is_found():
    sector = {f"S{i}": f"sec{i % 4}" for i in range(12)}
    t = sector_trades(sim(sector_edge=0.0005), sector)
    assert _gross(t[t["variant"].str.contains("stop none")], "sector long") > 0.01
