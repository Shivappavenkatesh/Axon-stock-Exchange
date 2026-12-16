"""Part 3, second strategy: 5-minute opening-range breakout on stocks in play.

Source: Zarattini, Barbon and Aziz (2024), "A Profitable Day Trading Strategy For The U.S.
Equity Market" (SSRN 4729284), sections 2 and 4. Their rules, with NSE session times:

  opening range   the first 5-minute candle, 09:15-09:20
  stocks in play  relative volume = opening-range volume / its average over the previous
                  14 days; at least 1.0, and only the most in play (the paper: top 20 of
                  about 7,000 US stocks; here top 5 of the universe)
  direction       a rising first candle allows only a long, a falling one only a short, a
                  doji (open = close) neither
  entry           a breakout of the opening-range high (long) or low (short), at any time
  stop            10% of the 14-day ATR from the entry price
  exit            the stop, or the end of the session (here 15:15); the paper has no profit target,
                  Axon allows an optional take-profit (take_profit_pct, off by default)

Differences from the paper, on purpose:
- relative volume uses traded value (rupees), not shares: Angel One's 5-minute history may
  not be adjusted for splits, and a split doubles the share count but not the value;
- ATR is a % of the price, for the same reason, and a stock is skipped for 14 days after an
  overnight gap of more than 25% (a split or bonus);
- Axon trades the long side only (paper and live positions are long-only so far); the
  backtest measures both sides, so the cost of that choice is known;
- Axon checks prices every 5 minutes instead of resting a stop order at the exchange; the
  backtest measures both (orb_backtest.py);
- sizing, the 3-trades-a-day limit, the cost test, the VIX filter and the daily loss stop
  are Axon's own intraday rules, as for the VWAP strategy.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Callable, Dict, List, Optional, Sequence

from axon.clock import IST, MARKET_OPEN, parse_hhmm
from axon.config import OrbRules
from axon.models import Candle, ExitRequest, Instrument, Part, Position, Signal
from axon.strategies.base import MarketView, take_profit

OR_END = time(9, 20)           # the opening range is the 09:15 candle; trading starts when it closes
MIN_SESSION_BARS = 50          # a normal session has 75; fewer is a special session (e.g. Muhurat)
COVERAGE_TO_FIX_RANKING = 0.8  # the day's ranking is fixed once 80% of the candidates are seen


# ---------------------------------------------------------------------- the paper's measures
@dataclass(frozen=True)
class DaySummary:
    """One stock's day, from its 5-minute candles."""

    day: date
    open: float
    high: float
    low: float
    close: float
    or_open: float
    or_high: float
    or_low: float
    or_close: float
    or_value: float  # traded value in the opening range, rupees


@dataclass(frozen=True)
class Setup:
    """What is known about a stock before the open: from the previous `lookback_days` days."""

    atr_pct: float        # 14-day ATR as a fraction of the price
    avg_or_value: float   # average opening-range traded value
    last_day: date        # the latest day it was measured on
    blocked: str = ""     # why it must not trade today ("" = may trade)


def or_value(c: Candle) -> float:
    """Traded value of a candle, rupees (volume times its typical price)."""
    return c.volume * (c.open + c.high + c.low + c.close) / 4.0


def direction(open_: float, close: float) -> int:
    """+1 rising first candle (long only), -1 falling (short only), 0 doji (no trade)."""
    return 1 if close > open_ else -1 if close < open_ else 0


def summarise(day: date, bars: Sequence[Candle]) -> Optional[DaySummary]:
    """None for a day without a normal session opening at 09:15."""
    if len(bars) < MIN_SESSION_BARS or bars[0].start.astimezone(IST).time() != MARKET_OPEN:
        return None
    first = bars[0]
    return DaySummary(day, first.open, max(b.high for b in bars), min(b.low for b in bars), bars[-1].close,
                      first.open, first.high, first.low, first.close, or_value(first))


def setup_from(history: Sequence[DaySummary], rules: OrbRules) -> Optional[Setup]:
    """The paper's 14-day ATR and average opening-range volume, from the days before today
    (oldest first). None when there are not enough days."""
    n = rules.lookback_days
    if len(history) < n + 1:
        return None
    days = list(history[-(n + 1):])
    trs, blocked = [], ""
    for prev, cur in zip(days, days[1:]):
        pc = prev.close
        if pc <= 0:
            return None
        trs.append(max(cur.high - cur.low, abs(cur.high - pc), abs(cur.low - pc)) / pc)
        gap = abs(cur.open / pc - 1) * 100
        if gap > rules.gap_skip_pct:
            blocked = f"overnight gap of {gap:.0f}% on {cur.day} (split or bonus?)"
    values = [d.or_value for d in days[1:]]
    avg = statistics.mean(values)
    if avg <= 0:
        return None
    return Setup(statistics.mean(trs), avg, days[-1].day, blocked)


def relative_volume(today_or_value: float, setup: Setup) -> float:
    return today_or_value / setup.avg_or_value


def in_play(rvols: Dict[str, float], rules: OrbRules) -> List[str]:
    """The most in play first: relative volume at least `min_rvol`, the top `top`."""
    ranked = sorted((s for s, v in rvols.items() if v >= rules.min_rvol), key=lambda s: (-rvols[s], s))
    return ranked[:rules.top]


# ---------------------------------------------------------------------- the live strategy
class OpeningRangeBreakoutStrategy:
    """Long side of the paper's portfolio, checked every 5-minute cycle."""

    part = Part.INTRADAY
    once_per_day = True  # one breakout per stock per day: the engine skips stocks already entered

    def __init__(self, rules: OrbRules, setups: Callable[[date], Dict[str, Setup]]):
        self.r = rules
        self.setups = setups
        self.entry_end = parse_hhmm(rules.entry_end)
        self.forced_exit = parse_hhmm(rules.forced_exit)
        self._ranking: Dict[date, List[str]] = {}

    def entry_window_open(self, now: datetime) -> bool:
        t = now.astimezone(IST).time()
        return OR_END <= t < self.entry_end

    def forced_exit_due(self, now: datetime) -> bool:
        return now.astimezone(IST).time() >= self.forced_exit

    # ------------------------------------------------------------------ exits
    def exits(self, positions: Sequence[Position], view: MarketView) -> List[ExitRequest]:
        out: List[ExitRequest] = []
        forced = self.forced_exit_due(view.now)
        for pos in positions:
            if pos.part is not Part.INTRADAY:
                continue
            if forced:
                out.append(ExitRequest(pos.id, f"end of session ({self.r.forced_exit})"))
                continue
            quote = view.quotes.get(pos.symbol)
            if quote is None:
                continue
            if pos.stop is not None and quote.price <= pos.stop:
                out.append(ExitRequest(pos.id, f"stop-loss hit ({quote.price:.2f} <= {pos.stop:.2f})"))
            elif (tp := take_profit(pos, quote.price, self.r.take_profit_pct)) is not None:
                out.append(tp)
            elif pos.target is not None and quote.price >= pos.target:  # positions opened by the VWAP strategy
                out.append(ExitRequest(pos.id, f"target hit ({quote.price:.2f} >= {pos.target:.2f})"))
        return out

    # ------------------------------------------------------------------ entries
    def candle_screen(self, now: datetime) -> Callable[[str, object], bool]:
        """Which candidates need candles this cycle: all of them until the day's ranking is
        fixed (it needs every opening range), then only the stocks in play."""
        picks = self._ranking.get(now.astimezone(IST).date())
        if picks is None:
            return lambda symbol, quote: True
        chosen = set(picks)
        return lambda symbol, quote: symbol in chosen

    def ranking(self, candidates: Sequence[Instrument], view: MarketView) -> List[str]:
        """Today's stocks in play. Fixed for the day once most candidates have been seen,
        so a stock missing from one cycle's data cannot reshuffle it."""
        day = view.now.astimezone(IST).date()
        if day in self._ranking:
            return self._ranking[day]
        setups = self.setups(day)
        rvols = {}
        for inst in candidates:
            first = _opening_candle(view.intraday.get(inst.symbol), day)
            setup = setups.get(inst.symbol)
            if first is None or setup is None or setup.blocked:
                continue
            rvols[inst.symbol] = relative_volume(or_value(first), setup)
        picks = in_play(rvols, self.r)
        usable = [s for s in (view.candidates or [i.symbol for i in candidates])
                  if setups.get(s) is not None and not setups[s].blocked]
        if usable and len(rvols) >= COVERAGE_TO_FIX_RANKING * len(usable):
            self._ranking = {day: picks}
        return picks

    def explain(self, inst: Instrument, view: MarketView) -> str:
        """Why `inst` gave no signal this cycle, for the peer review."""
        day = view.now.astimezone(IST).date()
        ranked = self._ranking.get(day)
        if ranked is not None and inst.symbol not in ranked:
            return f"not in play: outside the top {self.r.top} by relative volume"
        first = _opening_candle(view.intraday.get(inst.symbol), day)
        quote = view.quotes.get(inst.symbol)
        if first is None or quote is None:
            return "no opening candle or price"
        if direction(first.open, first.close) <= 0:
            return "opening range fell or was flat: long not allowed"
        if quote.price <= first.high:
            return f"no breakout: price {quote.price:.2f} not above the opening-range high {first.high:.2f}"
        return ""

    def entries(self, candidates: Sequence[Instrument], view: MarketView) -> List[Signal]:
        if not self.entry_window_open(view.now):
            return []
        day = view.now.astimezone(IST).date()
        setups = self.setups(day)
        by_symbol = {i.symbol: i for i in candidates}
        signals = []
        for rank, sym in enumerate(self.ranking(candidates, view)):
            inst = by_symbol.get(sym)
            first = _opening_candle(view.intraday.get(sym), day)
            quote = view.quotes.get(sym)
            if inst is None or first is None or quote is None:
                continue
            if direction(first.open, first.close) <= 0:
                continue  # a falling or flat opening range allows only a short (not traded)
            if quote.price <= first.high:
                continue
            setup = setups[sym]
            stop = quote.price * (1 - self.r.stop_atr * setup.atr_pct)
            rvol = relative_volume(or_value(first), setup)
            signals.append(Signal(Part.INTRADAY, inst, quote.price, round(stop, 2), None, rvol,
                                  f"opening-range breakout above {first.high:.2f} (in play #{rank + 1}, "
                                  f"relative volume {rvol:.1f}x)"))
        return signals  # already in order of relative volume


def _opening_candle(candles: Optional[Sequence[Candle]], day: date) -> Optional[Candle]:
    if not candles:
        return None
    first = candles[0]
    t = first.start.astimezone(IST)
    return first if t.date() == day and t.time() == MARKET_OPEN else None


# ---------------------------------------------------------------------- before the open
class OrbPlanner:
    """Each stock's setup for the day, from owned 5-minute history (data/intraday.sqlite3).
    `refresh` (at 08:45) fetches only the days missing since the last run, normally one
    request per stock; `setups` never sends a request."""

    HISTORY_DAYS = 45  # calendar days read back: enough for 14 trading days plus holidays
    MAX_AGE_DAYS = 6   # a setup whose newest day is older than this is not used
    GIVE_UP_AFTER = 5  # refusals in a row: stop fetching, use what is stored

    def __init__(self, store, rules: OrbRules, universe: Sequence[Instrument]):
        self.store = store
        self.r = rules
        self.universe = [i for i in universe if i.token]
        self._cache: Dict[date, Dict[str, Setup]] = {}

    def refresh(self, client, now: datetime) -> str:
        from axon.intraday_history import download

        today = now.astimezone(IST).date()
        yesterday = today - timedelta(days=1)
        stale = [i for i in self.universe
                 if (self.store.done_to(i.symbol) or date.min) < yesterday]
        failures, fetched = 0, 0
        for inst in stale:
            got = download(self.store, client, [inst], today - timedelta(days=self.HISTORY_DAYS), yesterday,
                           respect_quiet=False)
            if got.get(inst.symbol, "").startswith("failed"):
                failures += 1
                if failures >= self.GIVE_UP_AFTER:
                    break
            else:
                failures, fetched = 0, fetched + 1
        self._cache.pop(today, None)
        n = len(self.setups(today))
        return f"opening-range setups for {n} of {len(self.universe)} stocks ({fetched} updated)"

    def setups(self, day: date) -> Dict[str, Setup]:
        if day not in self._cache:
            out = {}
            for inst in self.universe:
                bars = self.store.days(inst.symbol, day - timedelta(days=self.HISTORY_DAYS), day - timedelta(days=1))
                summaries = [s for d in sorted(bars) if (s := summarise(d, bars[d])) is not None]
                setup = setup_from(summaries, self.r)
                if setup is not None and (day - setup.last_day).days <= self.MAX_AGE_DAYS:
                    out[inst.symbol] = setup
            self._cache = {day: out}
        return self._cache[day]
