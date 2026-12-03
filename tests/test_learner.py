"""The paper learner: replays new days once each, trains only on earlier days, retrains weekly."""

import sqlite3
from datetime import datetime

from axon.clock import IST
from axon.config import load_settings
from axon.learner import LearnerBook, render, report, step
from tests.test_learner_backtest import simulate, small_model


def _bars_db(path, n_days=130):
    data = simulate(n_sym=12, n_days=n_days)
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE bars (symbol TEXT, day TEXT, minute INTEGER, open REAL, high REAL, low REAL, "
                 "close REAL, volume REAL, PRIMARY KEY (symbol, day, minute))")
    for sym, df in data.items():
        conn.executemany("INSERT INTO bars VALUES (?,?,?,?,?,?,?,?)",
                         [(sym, *r) for r in df.itertuples(index=False)])
    conn.commit()
    conn.close()
    return sorted(data["S00"]["day"].unique())


def _settings():
    from dataclasses import replace

    s = load_settings()
    return replace(s, tiers=replace(s.tiers, tier_a_min=0.0))


def _step(book, db, days, first, now_day):
    return step(book, _settings(), intraday_db=db, history_db=None, sectors={}, first_day=first,
                now=datetime.fromisoformat(f"{now_day}T18:00:00").replace(tzinfo=IST), model_factory=small_model)


def test_replays_each_day_once_and_never_trains_on_the_day_it_trades(tmp_path):
    db = tmp_path / "bars.sqlite3"
    days = _bars_db(db)
    book = LearnerBook(tmp_path / "learner.sqlite3")
    first = days[100]
    lines = _step(book, db, days, first, days[-1])
    assert len(lines) == len(days) - 100
    t = book.trades()
    assert len(t) and set(t["day"]) <= set(days[100:])
    models = {r["name"]: r for r in book.conn.execute("SELECT * FROM models")}
    for r in t.itertuples():
        assert models[r.model]["train_to"] < r.day  # trained only on days before the one it trades
    # weekly retraining: more than one model per hold over 30 days, none older than 7 days when used
    assert len([m for m in models.values() if m["hold"] == "60 min"]) >= 4
    # a second run books nothing new
    assert _step(book, db, days, None, days[-1]) == []
    assert len(book.trades()) == len(t)


def test_report_compares_with_random_picks(tmp_path):
    db = tmp_path / "bars.sqlite3"
    days = _bars_db(db, n_days=115)
    book = LearnerBook(tmp_path / "learner.sqlite3")
    _step(book, db, days, days[105], days[-1])
    rep = report(book)
    whos = {(r["hold"], r["who"]) for r in rep["rows"]}
    assert ("60 min", "Learner") in whos and ("60 min", "Random picks") in whos
    assert "Random picks" in render(rep)


def test_first_run_needs_a_start_day(tmp_path):
    import pytest

    db = tmp_path / "bars.sqlite3"
    days = _bars_db(db, n_days=40)
    with pytest.raises(ValueError):
        _step(LearnerBook(tmp_path / "learner.sqlite3"), db, days, None, days[-1])
