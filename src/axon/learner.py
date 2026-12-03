"""Paper learner: the walk-forward model of research/learner_backtest.py, run forward on new days.

Every evening (after the 16:00 end of the download quiet hours) the day's 5-minute bars are
added to data/intraday.sqlite3 and each new trading day is replayed decision by decision:
at 09:30, 10:00, ... 13:00 the model sees only bars that had closed by then, exactly as in
the backtest (the same code), and books the trades it would have made. Two holds run side
by side (60 minutes, and to the 14:45 forced exit), each beside a control that makes the
same number of picks at random, so luck and costs are measured on the same days.

Learning: a model is retrained on the 24 months before the day it trades once it is more
than 7 days old (weekly). It never sees the day it trades.

Fills are the decision bar's open, as in the backtest, with Angel One charges at Rs 1 lakh a
trade and 0.05% slippage a side. Nothing here places an order, touches the paper or live
books, or changes a rule: it is a record of what the model would have done.

  python -m axon learner daily     download today's bars, replay new days, send the summary
  python -m axon learner step      replay new days from bars already stored
  python -m axon learner report    results so far
"""

from __future__ import annotations

import logging
import pickle
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from axon.clock import IST

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:  # the research package sits beside src/
    sys.path.insert(0, str(_ROOT))

from research.intraday_scorecard import nifty_regime  # noqa: E402
from research.learner_backtest import (  # noqa: E402
    FEATURES, LABELS, TRAIN_MONTHS, build_rows, cost_trades, default_model, select,
)

log = logging.getLogger(__name__)

NOTIONAL = 100_000.0
SLIP = 0.05
RETRAIN_DAYS = 7
FEATURE_WARMUP_DAYS = 60  # calendar days of bars the features of one day need (20-day volatility, 14-day volume)

SCHEMA = """
CREATE TABLE IF NOT EXISTS trades (
    day TEXT NOT NULL, minute INTEGER NOT NULL, symbol TEXT NOT NULL, hold TEXT NOT NULL,
    control INTEGER NOT NULL, side INTEGER NOT NULL, entry REAL NOT NULL, exit REAL NOT NULL,
    pred REAL, qty INTEGER NOT NULL, gross REAL NOT NULL, cost REAL NOT NULL, net REAL NOT NULL,
    net_pct REAL NOT NULL, model TEXT NOT NULL,
    PRIMARY KEY (day, symbol, hold, control)
);
CREATE TABLE IF NOT EXISTS models (
    name TEXT PRIMARY KEY, hold TEXT NOT NULL, trained_ts TEXT NOT NULL, train_from TEXT NOT NULL,
    train_to TEXT NOT NULL, rows INTEGER NOT NULL, path TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS days (
    day TEXT PRIMARY KEY, ts TEXT NOT NULL, candidates INTEGER NOT NULL, trades INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def default_path(db_path: Path) -> Path:
    return Path(db_path).with_name("learner.sqlite3")


class LearnerBook:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    @property
    def model_dir(self) -> Path:
        return self.path.parent / "learner_models"

    def get(self, key: str) -> Optional[str]:
        r = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r["value"] if r else None

    def set(self, key: str, value: str) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))

    def done_days(self) -> set:
        return {r["day"] for r in self.conn.execute("SELECT day FROM days")}

    def latest_model(self, hold: str, before: str) -> Optional[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM models WHERE hold=? AND train_to<? ORDER BY train_to DESC LIMIT 1",
                                 (hold, before)).fetchone()

    def trades(self) -> pd.DataFrame:
        return pd.read_sql_query("SELECT * FROM trades ORDER BY day, minute", self.conn)


# --------------------------------------------------------------------------- data
def bar_loader(intraday_db: Path | str, since: str):
    conn = sqlite3.connect(str(intraday_db))

    def load(symbol: str) -> pd.DataFrame:
        return pd.read_sql_query("SELECT day, minute, open, high, low, close, volume FROM bars "
                                 "WHERE symbol=? AND day>=? ORDER BY day, minute", conn, params=(symbol, since))
    load.symbols = lambda: [r[0] for r in conn.execute("SELECT DISTINCT symbol FROM bars ORDER BY symbol")]
    load.days = lambda: [r[0] for r in conn.execute(
        "SELECT day FROM bars GROUP BY day HAVING COUNT(DISTINCT symbol) >= 10 ORDER BY day")]
    return load


def _months_before(day: str, months: int) -> str:
    d = date.fromisoformat(day)
    y, m = divmod(d.year * 12 + d.month - 1 - months, 12)
    return date(y, m + 1, 1).isoformat()


# --------------------------------------------------------------------------- the daily step
def train(book: LearnerBook, rows: pd.DataFrame, hold: str, label: str, through: str, now: datetime,
          model_factory=default_model) -> sqlite3.Row:
    """Train on the TRAIN_MONTHS months up to and including `through` (never later) and store it."""
    start = _months_before(through, TRAIN_MONTHS - 1)
    tr = rows[(rows["day"] >= start) & (rows["day"] <= through)]
    y = tr[label].to_numpy(dtype="float64")
    lo, hi = np.nanpercentile(y, [1, 99])
    model = model_factory()
    model.fit(tr[FEATURES].to_numpy(), np.clip(y, lo, hi))
    name = f"{label}_{through}"
    book.model_dir.mkdir(parents=True, exist_ok=True)
    path = book.model_dir / f"{name}.pkl"
    path.write_bytes(pickle.dumps(model))
    with book.conn:
        book.conn.execute("INSERT OR REPLACE INTO models VALUES (?,?,?,?,?,?,?)",
                          (name, hold, now.isoformat(), str(tr["day"].min()), through, len(tr), str(path)))
    log.info("learner: trained %s on %d rows (%s to %s)", name, len(tr), tr["day"].min(), through)
    return book.conn.execute("SELECT * FROM models WHERE name=?", (name,)).fetchone()


def step(book: LearnerBook, settings, *, intraday_db: Path | str, history_db: Optional[Path | str],
         sectors: Dict[str, str], now: datetime, first_day: Optional[str] = None, model_factory=default_model,
         retrain_days: int = RETRAIN_DAYS) -> List[str]:
    """Replay every stored trading day not yet done (from `first_day`, fixed at the first run)."""
    start = book.get("first_day") or first_day
    if not start:
        raise ValueError("first run: give the first day to trade (python -m axon learner step --from YYYY-MM-DD)")
    book.set("first_day", start)
    load = bar_loader(intraday_db, "0000")
    done = book.done_days()
    todo = [d for d in load.days() if d >= start and d not in done and d <= now.astimezone(IST).date().isoformat()]
    if not todo:
        return []
    # bars from far enough back for training (if a model is due) or only for the features
    need_train = any(_retrain_due(book, hold, d, retrain_days) for hold in LABELS for d in todo)
    since = _months_before(todo[0], TRAIN_MONTHS + 1) if need_train else \
        (date.fromisoformat(todo[0]) - timedelta(days=FEATURE_WARMUP_DAYS)).isoformat()
    load = bar_loader(intraday_db, since)
    regime = nifty_regime(history_db) if history_db and Path(history_db).exists() else None
    rows = build_rows(load, load.symbols(), settings.tiers.tier_a_min, sectors, regime, since, todo[-1])
    lines = []
    for d in todo:
        today = rows[rows["day"] == d]
        n_trades = 0
        for hold, label in LABELS.items():
            m = book.latest_model(hold, d)
            if _retrain_due(book, hold, d, retrain_days):
                before = rows.loc[rows["day"] < d, "day"]
                if before.empty:
                    continue
                m = train(book, rows, hold, label, str(before.max()), now, model_factory)
            if m is None or today.empty:
                continue
            model = pickle.loads(Path(m["path"]).read_bytes())
            pred = pd.Series(model.predict(today[FEATURES].to_numpy()), index=today.index)
            picks = select(today, pred, label)
            rng = np.random.default_rng(int(d.replace("-", "")))
            noise = pd.Series(rng.permutation(pred.to_numpy()), index=today.index)
            ctrl = select(today, noise, label)
            n_trades += len(picks)
            _record(book, picks, settings, hold, 0, m["name"])
            _record(book, ctrl, settings, hold, 1, m["name"])
        with book.conn:
            book.conn.execute("INSERT OR REPLACE INTO days VALUES (?,?,?,?)",
                              (d, now.isoformat(), int(len(today)), n_trades))
        lines.append(f"learner {d}: {len(today)} candidates, {n_trades} trades")
    return lines


def _retrain_due(book: LearnerBook, hold: str, day: str, retrain_days: int) -> bool:
    m = book.latest_model(hold, day)
    return m is None or (date.fromisoformat(day) - date.fromisoformat(m["train_to"])).days > retrain_days


def _record(book: LearnerBook, picks: pd.DataFrame, settings, hold: str, control: int, model: str) -> None:
    if picks.empty:
        return
    t = cost_trades(picks, settings, SLIP, NOTIONAL)
    qty = np.maximum(1, np.floor(NOTIONAL / t["entry"])).astype(int)
    with book.conn:
        book.conn.executemany(
            "INSERT OR REPLACE INTO trades VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(r.day, int(r.minute), r.symbol, hold, control, int(r.side), float(r.entry), float(r.exit),
              float(r.pred) if control == 0 else None, int(q), float(r.gross), float(r.cost), float(r.net),
              float(r.net_pct), model) for r, q in zip(t.itertuples(), qty)])


# --------------------------------------------------------------------------- the report
def report(book: LearnerBook) -> dict:
    t = book.trades()
    out = {"first_day": book.get("first_day"), "days": len(book.done_days()), "rows": []}
    for hold in LABELS:
        for control, who in ((0, "Learner"), (1, "Random picks")):
            x = t[(t["hold"] == hold) & (t["control"] == control)]
            loss = -x.loc[x["net"] < 0, "net"].sum()
            out["rows"].append({
                "hold": hold, "who": who, "trades": len(x),
                "win_pct": float((x["net"] > 0).mean() * 100) if len(x) else float("nan"),
                "gross_pct": float((x["gross"] / (x["qty"] * x["entry"]) * 100).mean()) if len(x) else float("nan"),
                "net_pct": float(x["net_pct"].mean()) if len(x) else float("nan"),
                "pf": float(x.loc[x["net"] > 0, "net"].sum() / loss) if loss > 0 else float("nan"),
                "net": float(x["net"].sum())})
    return out


def render(rep: dict) -> str:
    f = lambda v, d=2: "-" if v != v else f"{v:+.{d}f}"
    lines = [f"Learner (paper record since {rep['first_day']}, {rep['days']} days, Rs 1 lakh a trade, after costs)"]
    for r in rep["rows"]:
        pf = "-" if r["pf"] != r["pf"] else f"{r['pf']:.2f}"
        lines.append(f"  {r['hold']:<9} {r['who']:<13} {r['trades']:>4} trades  win {f(r['win_pct'], 0)}%  "
                     f"gross {f(r['gross_pct'])}%  net {f(r['net_pct'])}%  PF {pf}  Rs {r['net']:+,.0f}")
    lines.append("  Judged after 60 trades by the same pass rules as every strategy (net >= +0.30% a trade, "
                 "PF > 1.3), and only if it beats Random picks.")
    return "\n".join(lines)
