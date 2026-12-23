"""The price watch: every live price of a held stock against its stop and target, and the
Nifty 50 for a sharp move. Built 23 Dec 2026 ("anything can happen in 5 min").

The live feed already streams every price; until now only the 5-minute trading cycle looked at
them, so a stop broken at 10:01 was acted on at 10:05. The watch sits on the feed: when a price
crosses a held position's stop it asks the Trading agent for an exit check at once. The engine
gives it stops only: targets gain by waiting for the cycle (research/stop_timing.py), though
Level still takes a target.
The exit itself is the strategy's own rule (Engine.quick_exits) and goes through Risk and
Compliance like every order; the watch only decides *when* to look, never *what* to do.

The Nifty check is information only: a move of `move_pct` or more inside `window_min` minutes
sends you a message. No trading rule follows from it (research 23 Dec 2026: no shock guard
helped the engines).

Runs on the feed's thread, so on_tick does a dictionary lookup and two comparisons and hands
anything heavier to the agents.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Deque, Dict, Iterable, List, Optional, Tuple

from axon.clock import IST, MARKET_CLOSE, MARKET_OPEN

log = logging.getLogger(__name__)

RETRIGGER_SECONDS = 60   # a stock whose exit check found nothing to do is not re-checked sooner
FRESH_SECONDS = 60       # a price older than this is not used for an exit (the cycle takes over)
MOVE_ALERT_GAP = 30      # minutes between two Nifty move messages in the same direction


@dataclass(frozen=True)
class Level:
    """One held position's levels: exit check when the price is at or below `stop`, or at or
    above `target`. Either may be None."""
    symbol: str
    stop: Optional[float]
    target: Optional[float]

    def crossed(self, price: float) -> bool:
        return (self.stop is not None and price <= self.stop) or (self.target is not None and price >= self.target)


class PriceWatch:
    def __init__(self, trigger: Callable[[List[str], datetime], None],
                 alert: Optional[Callable[[str, datetime, str], None]] = None, *,
                 nifty_token: str = "99926000", move_pct: float = 1.0, window_min: int = 5):
        self.trigger = trigger            # (symbols, time) -> asks the Trading agent for quick exits
        self.alert = alert                # (text, time, key) -> a message to you
        self.nifty_token = str(nifty_token)
        self.move_pct = move_pct
        self.window = timedelta(minutes=window_min)
        self._lock = threading.Lock()
        self._levels: Dict[str, List[Level]] = {}            # token -> held positions' levels
        self._last: Dict[str, Tuple[float, datetime]] = {}   # symbol -> (latest price, time)
        self._fired: Dict[str, datetime] = {}                # token -> when its exit check was asked
        self._nifty: Deque[Tuple[datetime, float]] = deque()
        self._moved: Dict[str, datetime] = {}                # "up"/"down" -> last message
        self.triggers = 0

    # ------------------------------------------------------------------ levels
    def set_levels(self, levels: Iterable[Tuple[str, Level]]) -> None:
        """Replace the watched levels (after every cycle and every quick exit). A stock whose
        levels changed may fire again at once."""
        new: Dict[str, List[Level]] = {}
        for token, lv in levels:
            if token and (lv.stop is not None or lv.target is not None):
                new.setdefault(str(token), []).append(lv)
        with self._lock:
            changed = {t for t in set(new) | set(self._levels) if new.get(t) != self._levels.get(t)}
            self._levels = new
            for t in changed:
                self._fired.pop(t, None)

    def watched(self) -> int:
        with self._lock:
            return len(self._levels)

    def latest(self, symbol: str, now: datetime) -> Optional[float]:
        """The latest price of `symbol` if it is fresh, else None."""
        with self._lock:
            got = self._last.get(symbol)
        if got is None or abs((now - got[1]).total_seconds()) > FRESH_SECONDS:
            return None
        return got[0]

    # ------------------------------------------------------------------ the feed's thread
    def on_tick(self, token: str, ts: datetime, price: float) -> None:
        try:
            ts = ts.astimezone(IST)
            if price <= 0 or not (MARKET_OPEN <= ts.time() < MARKET_CLOSE):
                return
            token = str(token)
            if token == self.nifty_token:
                self._nifty_tick(ts, price)
                return
            fire = None
            with self._lock:
                levels = self._levels.get(token)
                if not levels:
                    return
                for lv in levels:
                    self._last[lv.symbol] = (price, ts)
                if any(lv.crossed(price) for lv in levels):
                    last = self._fired.get(token)
                    if last is None or (ts - last).total_seconds() >= RETRIGGER_SECONDS:
                        self._fired[token] = ts
                        fire = sorted({lv.symbol for lv in levels})
            if fire:
                self.triggers += 1
                self.trigger(fire, ts)
        except Exception as exc:  # noqa: BLE001 - the watch must never break the feed
            log.warning("price watch: %s", exc)

    def _nifty_tick(self, ts: datetime, price: float) -> None:
        q = self._nifty
        q.append((ts, price))
        while q and ts - q[0][0] > self.window:
            q.popleft()
        hi = max(p for _, p in q)
        lo = min(p for _, p in q)
        for way, ref in (("down", hi), ("up", lo)):
            move = (price / ref - 1) * 100
            if (move <= -self.move_pct if way == "down" else move >= self.move_pct):
                last = self._moved.get(way)
                if last is not None and (ts - last).total_seconds() < MOVE_ALERT_GAP * 60:
                    continue
                self._moved[way] = ts
                mins = max(1, round((ts - q[0][0]).total_seconds() / 60))
                text = (f"Nifty 50 {'fell' if way == 'down' else 'rose'} {abs(move):.1f}% in about {mins} min "
                        f"(now {price:,.2f}). Information only: Axon's stops are watched on every price; "
                        f"no trading rule changes.")
                log.warning(text)
                if self.alert is not None:
                    self.alert(text, ts, f"nifty-move:{way}:{ts:%Y-%m-%d %H:%M}")
