"""Known-event calendar: dates that move stocks and are announced in advance.

Axon does not read news. It keeps a short calendar from trusted sources instead (RBI,
the Finance Ministry, the Election Commission, company results dates from NSE/BSE board
meeting notices) and steps aside from NEW satellite entries around them. Open positions are
not sold because of an event (that rule is untested); the morning brief names upcoming
events so a person can decide.

data/events.csv:
    date,kind,symbol,name
    2026-12-04,market,,RBI policy decision
    2027-01-28,results,TCS-EQ,Q3 results

kind   market   affects every stock (RBI policy, Union Budget, election counting day)
       results  one stock's results (symbol required)

Rules (settings: AXON_EVENT_FILTER, AXON_RESULTS_LOOKAHEAD_DAYS):
- swing (decides at 15:15, so a new position is held overnight): no new entry when a market
  event falls on the next trading day, or when the stock's results fall within the next
  N trading days (default 5);
- intraday: no new entry on a market event day, or on the stock's results day and the
  trading day after (results often come after the close);
- the core is never blocked (it invests savings for years; a date does not change that).
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from axon.clock import TradingCalendar
from axon.models import Part

KINDS = ("market", "results")


@dataclass(frozen=True)
class Event:
    day: date
    kind: str
    symbol: str
    name: str

    def describe(self) -> str:
        who = f"{self.symbol} " if self.symbol else ""
        return f"{self.day:%a %d %b}: {who}{self.name}"


class EventCalendar:
    def __init__(self, events: Iterable[Event] = ()):
        self.events: List[Event] = sorted(events, key=lambda e: (e.day, e.symbol))
        self._market: Dict[date, List[Event]] = {}
        self._results: Dict[str, List[date]] = {}
        for e in self.events:
            if e.kind == "market":
                self._market.setdefault(e.day, []).append(e)
            else:
                self._results.setdefault(e.symbol, []).append(e.day)

    @classmethod
    def from_files(cls, *paths: Path) -> "EventCalendar":
        """events.csv (by hand) plus the results calendar the Data agent keeps (axon/nse_feeds.py)."""
        return cls([e for p in paths for e in cls.from_file(p).events])

    @classmethod
    def from_file(cls, path: Path) -> "EventCalendar":
        if not Path(path).exists():
            return cls()
        out = []
        with open(path, encoding="utf-8") as fh:
            rows = (line for line in fh if line.strip() and not line.lstrip().startswith("#"))
            for n, row in enumerate(csv.DictReader(rows), start=2):
                kind = (row.get("kind") or "").strip().lower()
                symbol = (row.get("symbol") or "").strip().upper()
                if kind not in KINDS:
                    raise ValueError(f"{path}: row {n}: kind must be one of {KINDS}, not {kind!r}")
                if kind == "results" and not symbol:
                    raise ValueError(f"{path}: row {n}: a results row needs a symbol")
                out.append(Event(date.fromisoformat(row["date"].strip()), kind, symbol,
                                 (row.get("name") or kind).strip()))
        return cls(out)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _next_trading_days(cal: TradingCalendar, day: date, n: int) -> List[date]:
        out, cursor = [], day
        while len(out) < n:
            cursor += timedelta(days=1)
            if cal.is_trading_day(cursor):
                out.append(cursor)
        return out

    @staticmethod
    def _previous_trading_day(cal: TradingCalendar, day: date) -> date:
        cursor = day - timedelta(days=1)
        while not cal.is_trading_day(cursor):
            cursor -= timedelta(days=1)
        return cursor

    # ------------------------------------------------------------------ the rule
    def block_reason(self, part: Part, symbol: str, day: date, cal: TradingCalendar,
                     results_lookahead: int) -> Optional[str]:
        """Why a NEW entry in `part` for `symbol` on `day` should wait, or None."""
        if part is Part.SWING:
            nxt = self._next_trading_days(cal, day, max(1, results_lookahead))
            for e in self._market.get(nxt[0], []):
                return f"market event next trading day ({e.describe()})"
            for d in self._results.get(symbol, []) if results_lookahead > 0 else []:
                if day <= d <= nxt[-1]:
                    return f"results within {results_lookahead} trading days ({d:%a %d %b})"
        elif part is Part.INTRADAY:
            for e in self._market.get(day, []):
                return f"market event today ({e.name})"
            prev = self._previous_trading_day(cal, day)
            for d in self._results.get(symbol, []):
                if d in (day, prev):
                    return f"results {'today' if d == day else 'yesterday'} ({d:%d %b})"
        return None

    # ------------------------------------------------------------------ the brief
    def upcoming(self, day: date, cal: TradingCalendar, held: Iterable[str], market_days: int = 3,
                 results_days: int = 5) -> List[str]:
        lines = []
        window = self._next_trading_days(cal, day, max(market_days, results_days))
        mkt_until, res_until = window[market_days - 1], window[results_days - 1]
        for e in self.events:
            if e.kind == "market" and day <= e.day <= mkt_until:
                lines.append(f"event {e.describe()}")
        for sym in sorted(set(held)):
            for d in self._results.get(sym, []):
                if day <= d <= res_until:
                    lines.append(f"results for held {sym} on {d:%a %d %b}")
        return lines

    def horizon(self) -> Tuple[Optional[date], Optional[date]]:
        """Last market event and last results date on file (an empty future means a stale file)."""
        m = max(self._market) if self._market else None
        r = max((d for ds in self._results.values() for d in ds), default=None)
        return m, r
