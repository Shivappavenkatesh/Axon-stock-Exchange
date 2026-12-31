"""What every stock is doing today: stocks outside the lists that are moving (owner, 30 Dec 2026).

The candidate lists are built from the last 20 days of trading. The owner: "while data helps, we
also need to check how they are behaving on a given day." The live feed sends every stock on the
market list (2,735 on 30 Dec 2026) with its price, the day's volume and the day's VWAP, so each
cycle can see which stocks are trading far more than they normally do.

  find()          stocks moving today: traded value so far >= ₹5 crore and >= 5x the normal pace
                  for this time of day (20-day median value x the share of the session gone)
  MarketTape      every feed stock's 5-minute bars for the day, with the exchange's VWAP and the
                  day's volume at each bar, saved at the close (data/market_tape.sqlite3): the
                  history needed to test how such stocks behave during the day

Moving-today stocks go to the lab book, and since 31 Dec 2026 (owner) to paper intraday too
(axon/engine.py `_movers_cycle`, setting `intraday.movers`), with the same checks as listed stocks. The research behind the caution: thinly traded stocks that surge do
worse than average afterwards (Nov 2025-Dec 2026, docs/research/2026-12-30-moving-today.md).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from axon.clock import IST, MARKET_OPEN
from axon.models import Candle, Instrument

MIN_VALUE = 5e7            # ₹5 crore traded so far today
MIN_PACE = 5.0             # x the normal pace for this time of day
SESSION_MINUTES = 375      # 09:15 to 15:30
NEAR_UPPER_LIMIT = 0.98    # at or within 2% of the upper price limit: no sellers, not bought
MAX_MOVERS = 50            # checked per cycle, fastest first


@dataclass(frozen=True)
class Mover:
    instrument: Instrument
    name: str
    price: float
    prev_close: Optional[float]
    value: float           # traded so far today, ₹
    normal: Optional[float]  # 20-day median daily value, ₹
    pace: float            # value / (normal x share of the session gone)

    @property
    def change_pct(self) -> Optional[float]:
        return (self.price / self.prev_close - 1) * 100 if self.prev_close else None


def session_share(now: datetime) -> float:
    """Share of the trading session gone, at least one bar's worth."""
    now = now.astimezone(IST)
    opened = datetime.combine(now.date(), MARKET_OPEN, IST)
    gone = (now - opened).total_seconds() / 60.0
    return min(1.0, max(5.0 / SESSION_MINUTES, gone / SESSION_MINUTES))


def traded_value(day_volume: Optional[float], vwap: Optional[float], price: float) -> float:
    return (day_volume or 0.0) * (vwap or price)


def pace(value: float, normal: Optional[float], now: datetime) -> float:
    if not normal or normal <= 0:
        return float("inf")  # never traded enough to have a normal: anything today is unusual
    return value / (normal * session_share(now))


def find(stats: Dict[str, Tuple[float, datetime, Optional[float], Optional[float], Optional[float]]],
         names: Dict[str, Tuple[str, str]], normals: Dict[str, float], now: datetime, *,
         exclude: Iterable[str] = (), blocked: Iterable[str] = (), min_value: float = MIN_VALUE,
         min_pace: float = MIN_PACE) -> List[Mover]:
    """Shares (-EQ) trading >= `min_value` today at >= `min_pace` x normal, fastest first.
    `stats` is BarBuilder.day_stats; `names` token -> (symbol, name); `normals` symbol -> 20-day
    median value; `exclude` the stocks already on a list; `blocked` surveillance and restricted."""
    skip = set(exclude) | set(blocked)
    out = []
    for token, (price, _ts, prev, volume, vwap) in stats.items():
        sym, name = names.get(str(token), ("", ""))
        if not sym.endswith("-EQ") or sym in skip or price <= 0:
            continue
        value = traded_value(volume, vwap, price)
        if value < min_value:
            continue
        normal = normals.get(sym)
        p = pace(value, normal, now)
        if p >= min_pace:
            out.append(Mover(Instrument(sym, str(token), "NSE", ""), name, price, prev, value, normal, p))
    return sorted(out, key=lambda m: -m.pace)


def at_upper_limit(price: float, upper: Optional[float]) -> bool:
    return bool(upper) and price >= upper * NEAR_UPPER_LIMIT


# ---------------------------------------------------------------------- the day's tape
class MarketTape:
    """Every feed stock's bars for the day, kept for research (about 10 MB a trading day)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.execute("CREATE TABLE IF NOT EXISTS bars (symbol TEXT, day TEXT, minute INTEGER, open REAL, "
                      "high REAL, low REAL, close REAL, volume REAL, vwap REAL, day_volume REAL, "
                      "PRIMARY KEY (symbol, day, minute))")
            c.execute("CREATE TABLE IF NOT EXISTS days (symbol TEXT, day TEXT, prev_close REAL, close REAL, "
                      "day_volume REAL, vwap REAL, normal_value REAL, PRIMARY KEY (symbol, day))")

    def _conn(self):
        return sqlite3.connect(self.path)

    def save(self, day: date, rows: Sequence[Tuple[str, List[Candle]]],
             days: Sequence[Tuple[str, Optional[float], float, Optional[float], Optional[float], Optional[float]]]) -> int:
        d = day.isoformat()
        bars = [(sym, d, c.start.astimezone(IST).hour * 60 + c.start.astimezone(IST).minute, c.open, c.high, c.low,
                 c.close, c.volume, c.vwap, c.day_volume) for sym, candles in rows for c in candles]
        with self._conn() as c:
            c.executemany("INSERT OR REPLACE INTO bars VALUES (?,?,?,?,?,?,?,?,?,?)", bars)
            c.executemany("INSERT OR REPLACE INTO days VALUES (?,?,?,?,?,?,?)", [(s, d, *rest) for s, *rest in days])
        return len(bars)

    def day(self, day: date) -> Dict[str, dict]:
        with self._conn() as c:
            c.row_factory = sqlite3.Row
            return {r["symbol"]: dict(r) for r in c.execute("SELECT * FROM days WHERE day=?", (day.isoformat(),))}

    def price_at(self, symbol: str, day: date, minute: int) -> Optional[float]:
        """The close of the last bar that started before `minute` (minutes since midnight)."""
        with self._conn() as c:
            r = c.execute("SELECT close FROM bars WHERE symbol=? AND day=? AND minute<? ORDER BY minute DESC LIMIT 1",
                          (symbol, day.isoformat(), minute)).fetchone()
        return r[0] if r else None


def default_tape_path(db_path: Path) -> Path:
    return Path(db_path).with_name("market_tape.sqlite3")


def save_tape(stream, names: Dict[str, Tuple[str, str]], normals: Dict[str, float], tape: MarketTape,
              now: datetime) -> str:
    """At the close: every feed stock's bars and its day (price, volume, VWAP) into the tape."""
    if stream is None or not hasattr(stream, "builder"):
        return "market tape: live feed off, nothing saved"
    day = now.astimezone(IST).date()
    stats = stream.builder.day_stats(day)
    rows, days = [], []
    for token, (price, _ts, prev, volume, vwap) in stats.items():
        sym = names.get(str(token), ("", ""))[0]
        if not sym:
            continue
        bars = [b for b in stream.bars(token, now) if b.start.astimezone(IST).time() < time(15, 30)]
        if bars:
            rows.append((sym, bars))
        days.append((sym, prev, price, volume, vwap, normals.get(sym)))
    saved = tape.save(day, rows, days)
    return f"market tape: {saved} bars of {len(rows)} stocks, {len(days)} stocks' day saved"


def prev_closes(folder: Path, day: date) -> Dict[str, float]:
    """symbol -> the close before `day`, from the NSE daily files in data/market_files/nse: the
    day's own file (its previous-close column) when it is there, else the last file before it."""
    from axon.universe_builder import SERIES_SUFFIX, _num, _rows_nse

    nse = Path(folder) / "nse"
    files = sorted(nse.glob("nse_*.csv.zip")) if nse.exists() else []
    own = nse / f"nse_{day:%Y%m%d}.csv.zip"
    if own.exists():
        path, col = own, "PrvsClsgPric"
    else:
        earlier = [f for f in files if f.name < own.name]
        if not earlier:
            return {}
        path, col = earlier[-1], "ClsPric"
    out = {}
    for r in _rows_nse(path):
        series = (r.get("SctySrs") or "").strip()
        if series in SERIES_SUFFIX and _num(r.get(col)) > 0:
            out[f"{(r.get('TckrSymb') or '').strip()}-{SERIES_SUFFIX[series]}"] = _num(r.get(col))
    return out


def tape_from_journal(journal, names: Dict[str, str], prevs: Dict[str, float], normals: Dict[str, float],
                      tape: MarketTape, day: date) -> str:
    """The tape from the feed's saved file (axon/feed_journal.py) when the live feed is not up at
    the close (Axon restarted after the market) or for a missed day (`python -m axon tape-backfill`).
    `names` token -> symbol. The day's volume is the bars' sum and its VWAP is built from the bars
    (typical price), so both cover only what the feed saw."""
    rows, days = [], []
    for token, sym in names.items():
        bars = [b for b in journal.bars(token, day) if b.start.astimezone(IST).time() < time(15, 30)]
        if not sym or not bars:
            continue
        volume = sum(b.volume for b in bars)
        vwap = sum((b.high + b.low + b.close) / 3 * b.volume for b in bars) / volume if volume else None
        rows.append((sym, bars))
        days.append((sym, prevs.get(sym), bars[-1].close, volume, vwap, normals.get(sym)))
    saved = tape.save(day, rows, days)
    return f"market tape from the feed's saved file: {saved} bars of {len(rows)} stocks saved"
