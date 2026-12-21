"""The live feed's 5-minute bars, saved to disk during the day so a restart does not lose them.

Why: the bars live in memory. When the PC restarts mid-session (power cuts on 2, 4 and 17 Dec
2026), the new feed covers only from its reconnect on, and every stock's earlier bars must come
from price-history requests, which Angel One refuses at the volume of the 1,000-stock list.

  BarJournal.record   every minute (a background thread): the bars each connection fully
                      covered since the last save, with the window they cover, appended to
                      data/feed_bars/YYYY-MM-DD.jsonl and forced to disk (fsync)
  BarJournal.add      morning bars fetched from price history, kept for a later restart too
  BarJournal.before   after a restart: the saved bars before the new feed's coverage, and how
                      many bars of that span are missing (the gap while the PC was down)

Only windows the feed fully covered are written, so a saved bar is as complete as a live one.
A torn last line (power lost mid-write) is skipped when the file is read. Files older than
KEEP_DAYS are deleted.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from axon.clock import IST, MARKET_CLOSE, now_ist
from axon.models import Candle

log = logging.getLogger(__name__)

BAR = timedelta(minutes=5)
GRACE = timedelta(seconds=5)   # a bar counts as finished 5 s after its end (late snapshots)
SAVE_EVERY = 60.0              # seconds between saves
KEEP_DAYS = 7
MAX_GAP_BARS = 2               # the data check (DataGuard) accepts up to 2 missing bars in a row


def _hm(ts: datetime) -> str:
    return f"{ts.astimezone(IST):%H:%M}"


def _at(day: date, hm: str) -> datetime:
    h, m = hm.split(":")
    return datetime.combine(day, time(int(h), int(m)), IST)


def _merge(windows: List[Tuple[datetime, datetime]]) -> List[Tuple[datetime, datetime]]:
    out: List[Tuple[datetime, datetime]] = []
    for a, b in sorted(windows):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


class BarJournal:
    def __init__(self, folder: Path | str, clock: Callable[[], datetime] = now_ist):
        self.folder = Path(folder)
        self.clock = clock
        self._lock = threading.RLock()
        self._day: Optional[date] = None
        self._windows: Dict[str, List[Tuple[datetime, datetime]]] = {}
        self._bars: Dict[str, Dict[datetime, Candle]] = {}
        self.restored = 0  # stocks with bars read back from today's file

    # ------------------------------------------------------------------ the day's file
    def path(self, day: date) -> Path:
        return self.folder / f"{day:%Y-%m-%d}.jsonl"

    def _load(self, day: date) -> None:
        if self._day == day:
            return
        self._day = day
        self._windows, self._bars = {}, {}
        p = self.path(day)
        if p.exists():
            bad = 0
            for line in p.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                    self._apply(str(row["k"]), _at(day, row["w"][0]), _at(day, row["w"][1]),
                                [Candle(_at(day, b[0]), *map(float, b[1:6])) for b in row["b"]])
                except (ValueError, KeyError, IndexError, TypeError):
                    bad += 1  # a line cut short by a power loss
            self.restored = len(self._bars)
            if self._windows:
                ends = [w[-1][1] for w in self._windows.values() if w]
                log.info("saved feed bars restored: %d stocks, up to %s%s", self.restored, _hm(max(ends)),
                         f" ({bad} unreadable lines skipped)" if bad else "")
        self._prune(day)

    def _prune(self, day: date) -> None:
        if not self.folder.exists():
            return
        for f in self.folder.glob("*.jsonl"):
            try:
                if (day - date.fromisoformat(f.stem)).days > KEEP_DAYS:
                    f.unlink()
            except (ValueError, OSError):
                pass

    def _apply(self, token: str, frm: datetime, to: datetime, bars: Sequence[Candle]) -> None:
        if to <= frm:
            return
        self._windows[token] = _merge(self._windows.get(token, []) + [(frm, to)])
        kept = self._bars.setdefault(token, {})
        for b in bars:
            if frm <= b.start < to:
                kept[b.start] = b

    def _write(self, day: date, rows: List[dict], sync: bool) -> None:
        if not rows:
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        text = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)
        with open(self.path(day), "a", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            if sync:
                os.fsync(f.fileno())

    @staticmethod
    def _row(token: str, frm: datetime, to: datetime, bars: Sequence[Candle]) -> dict:
        return {"k": token, "w": [_hm(frm), _hm(to)],
                "b": [[_hm(b.start), b.open, b.high, b.low, b.close, b.volume] for b in bars]}

    def _uncovered_from(self, token: str, frm: datetime) -> datetime:
        """The first moment at or after `frm` that this stock's saved windows do not cover."""
        for a, b in self._windows.get(token, []):
            if a <= frm < b:
                return b
        return frm

    # ------------------------------------------------------------------ writers
    def record(self, stream, now: Optional[datetime] = None) -> int:
        """Save the bars each stock's connection fully covered since the last save. Returns the
        number of stocks written."""
        from axon.stream import bar_start, coverage, session_open

        now = (now or self.clock()).astimezone(IST)
        day = now.date()
        upto = min(bar_start(now - GRACE), datetime.combine(day, MARKET_CLOSE, IST))
        if upto <= session_open(now):
            return 0
        rows = []
        with self._lock:
            self._load(day)
            for token in stream.tokens:
                cov = coverage(stream, now, token, check=False)
                if cov is None:
                    continue
                frm = self._uncovered_from(token, cov)
                if frm >= upto:
                    continue
                bars = [b for b in stream.bars(token, now) if frm <= b.start < upto]
                self._apply(token, frm, upto, bars)
                rows.append(self._row(token, frm, upto, bars))
            self._write(day, rows, sync=True)
        return len(rows)

    def add(self, token: str, bars: Sequence[Candle], frm: datetime, to: datetime) -> None:
        """Keep bars that came from price history (complete for [frm, to))."""
        day = frm.astimezone(IST).date()
        token = str(token)
        with self._lock:
            self._load(day)
            new_from = self._uncovered_from(token, frm)
            if new_from >= to:
                return
            kept = [b for b in bars if new_from <= b.start < to]
            self._apply(token, new_from, to, kept)
            self._write(day, [self._row(token, new_from, to, kept)], sync=False)

    # ------------------------------------------------------------------ readers
    def before(self, token: str, open_: datetime, cov: datetime) -> Tuple[List[Candle], int]:
        """Saved bars in [open_, cov), and how many bars of that span no saved window covers."""
        day = open_.astimezone(IST).date()
        token = str(token)
        with self._lock:
            self._load(day)
            missing = timedelta(0)
            t = open_
            for a, b in self._windows.get(token, []):
                if b <= t:
                    continue
                if a >= cov:
                    break
                if a > t:
                    missing += a - t
                t = max(t, b)
                if t >= cov:
                    break
            if t < cov:
                missing += cov - t
            bars = sorted((b for s, b in self._bars.get(token, {}).items() if open_ <= s < cov),
                          key=lambda c: c.start)
        n_missing = -(-int(missing.total_seconds()) // int(BAR.total_seconds()))
        return bars, n_missing

    def bars(self, token: str, day: date) -> List[Candle]:
        """Every saved bar of the day for one stock (all inside fully covered windows)."""
        with self._lock:
            self._load(day)
            return sorted(self._bars.get(str(token), {}).values(), key=lambda c: c.start)


class JournalSaver:
    """Calls `journal.record(stream)` every SAVE_EVERY seconds on its own thread."""

    def __init__(self, journal: BarJournal, stream, every: float = SAVE_EVERY):
        self.journal, self.stream, self.every = journal, stream, every
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.last_error = ""

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="axon-feed-journal", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
        self.save()  # the last finished bars

    def save(self) -> None:
        try:
            self.journal.record(self.stream)
            self.last_error = ""
        except Exception as exc:  # noqa: BLE001 - a failed save must not stop the feed
            if str(exc) != self.last_error:
                log.warning("feed bars not saved to disk: %s", exc)
            self.last_error = str(exc)

    def _run(self) -> None:
        while not self._stop.wait(self.every):
            self.save()
