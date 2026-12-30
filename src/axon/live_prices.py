"""Live prices for the monitor's Market page (29 Dec 2026).

The live feed holds each stock's latest price in memory (BarBuilder.last_prices). The monitor is
a separate, read-only process with no broker connection, so a small thread here writes a
snapshot to disk every SNAPSHOT_EVERY seconds:

  data/feed_bars/live_prices.json
    {"as_of": "2026-12-29T13:20:05+05:30",
     "rows": [["RELIANCE-EQ", "RELIANCE INDUSTRIES LTD", 1251.4, 1240.0, "13:20:04"], ...]}

  one row per stock the feed has priced today: symbol, name, price, yesterday's close (or null),
  time of the last trade. Written to a temporary file and renamed, so the monitor never reads a
  half-written file. The stocks are the market list (universe_builder.py, top 2,900 of NSE + BSE
  by traded value) plus the swing and intraday lists. Watching only: nothing here trades.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from axon.clock import IST, now_ist

log = logging.getLogger(__name__)

SNAPSHOT_EVERY = 15.0  # seconds
FILE_NAME = "live_prices.json"


def snapshot_path(feed_bars_dir: Path) -> Path:
    return Path(feed_bars_dir) / FILE_NAME


def write_snapshot(path: Path, prices: Dict[str, Tuple[float, datetime, Optional[float]]],
                   names: Dict[str, Tuple[str, str]], now: datetime) -> int:
    """Write the snapshot; `names` maps token -> (symbol, name). Returns the rows written."""
    rows: List[list] = []
    for token, (price, ts, close) in prices.items():
        sym, name = names.get(token, ("", ""))
        if not sym:
            continue  # the Nifty index and anything else not on a list
        rows.append([sym, name, round(price, 2), round(close, 2) if close else None,
                     f"{ts.astimezone(IST):%H:%M:%S}"])
    rows.sort(key=lambda r: r[0])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump({"as_of": now.astimezone(IST).isoformat(timespec="seconds"), "rows": rows}, f)
    os.replace(tmp, path)
    return len(rows)


def read_snapshot(path: Path) -> dict:
    """{"as_of": datetime or None, "rows": [...]}; empty when there is no readable file."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return {"as_of": datetime.fromisoformat(data["as_of"]), "rows": list(data.get("rows", []))}
    except (OSError, ValueError, KeyError, TypeError):
        return {"as_of": None, "rows": []}


class PriceSnapshot:
    """Writes the snapshot every SNAPSHOT_EVERY seconds while the feed runs."""

    def __init__(self, path: Path, builder, names: Dict[str, Tuple[str, str]],
                 every: float = SNAPSHOT_EVERY, clock: Callable[[], datetime] = now_ist):
        self.path, self.builder, self.names, self.every, self.clock = Path(path), builder, names, every, clock
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def save(self) -> int:
        prices = self.builder.last_prices()
        if not prices:
            return 0  # before the first trade: keep the last session's file
        return write_snapshot(self.path, prices, self.names, self.clock())

    def _run(self) -> None:
        while not self._stop.wait(self.every):
            try:
                self.save()
            except Exception as exc:  # noqa: BLE001 - the page shows the snapshot's age
                log.warning("live price snapshot not saved: %s", exc)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="axon-live-prices", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        try:
            self.save()  # the closing prices
        except Exception as exc:  # noqa: BLE001
            log.warning("live price snapshot not saved at stop: %s", exc)
