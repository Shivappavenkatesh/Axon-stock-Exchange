"""Part 2: swing trend (spec rules).

Decisions are made once a day, at the decision time (15:15 by default), on the near-close
price: the spec's rules are written on daily closes, and an order placed after 15:30 would
only fill the next morning (review fix: see docs/AXON_SPEC_STATUS.md).

Entry (tier A and B, market filter on):
  setup    price above its 50-day and 200-day averages, the 50-day above the 200-day, the
           price within 10% of its 52-week high, and a pullback to the 20-day average within
           the last 5 sessions (a low at or within 1% above it)
  trigger  price above the previous day's high
Stop     3 x daily ATR below entry. Checked on every cycle, so a stop is never late.

The trend filter, the 52-week-high condition and the 3x stop were adopted on 22 Nov 2026
(variant E in docs/research/2026-11-22-swing-and-core-mix.md); the spec's original rules
lost money in both halves of 2018-2026. Each is a setting in SwingRules.
Profit   optional: sell everything once up take_profit_pct on entry (off by default).
Target   sell half at a target in R; R is set by costs (2R when costs are under 0.1R,
         rising to 3R when they approach 0.2R). Checked on every cycle.
Trail    after the half is sold, sell the rest on a close under the 20-day average.
Time     sell after 15 trading days if neither the stop nor the target was hit.

Ranking uses only prices (finding 9): strength against the 200-day average.
"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional, Sequence

from axon.sizing import capped_stop
from axon.clock import IST, TradingCalendar, parse_hhmm
from axon.config import SwingRules
from axon.indicators import atr, sma
from axon.models import Candle, ExitRequest, Instrument, Part, Position, Signal
from axon.strategies.base import MarketView, take_profit


class SwingTrendStrategy:
    part = Part.SWING

    def __init__(self, rules: SwingRules, calendar: TradingCalendar):
        self.r = rules
        self.calendar = calendar
        self.decision_time = parse_hhmm(rules.decision_time)

    def entry_window_open(self, now: datetime) -> bool:
        return now.astimezone(IST).time() >= self.decision_time

    def history_needed(self) -> int:
        return self.r.daily_history_days

    # ------------------------------------------------------------------ targets
    def target_r(self, cost_to_risk: float) -> float:
        """2R when costs are under 0.1R, rising in a straight line to 3R at 0.2R."""
        r = self.r
        if cost_to_risk <= r.cost_r_low:
            return r.target_r_low
        if cost_to_risk >= r.cost_r_high:
            return r.target_r_high
        span = (cost_to_risk - r.cost_r_low) / (r.cost_r_high - r.cost_r_low)
        return r.target_r_low + span * (r.target_r_high - r.target_r_low)

    def target_for(self, signal: Signal, cost_to_risk: float) -> float:
        if self.r.target_pct > 0:  # a fixed % target (research setting; off in the live rules)
            return round(signal.price * (1 + self.r.target_pct / 100.0), 2)
        return round(signal.price + self.target_r(cost_to_risk) * (signal.price - signal.stop), 2)

    # ------------------------------------------------------------------ exits
    def exits(self, positions: Sequence[Position], view: MarketView) -> List[ExitRequest]:
        out: List[ExitRequest] = []
        for pos in positions:
            if pos.part is not Part.SWING:
                continue
            quote = view.quotes.get(pos.symbol)
            if quote is None:
                continue
            price = quote.price
            half_sold = bool(pos.meta.get("half_sold"))
            if pos.stop is not None and price <= pos.stop:
                out.append(ExitRequest(pos.id, f"stop-loss hit ({price:.2f} <= {pos.stop:.2f})"))
                continue
            tp = take_profit(pos, price, self.r.take_profit_pct)
            if tp is not None:
                out.append(tp)
                continue
            if not self.r.hold_winners and not half_sold and pos.target is not None and price >= pos.target:
                half = pos.quantity // 2
                if half >= 1:
                    out.append(ExitRequest(pos.id, f"target hit ({price:.2f} >= {pos.target:.2f}): half sold",
                                           quantity=half, meta={"half_sold": True}))
                else:
                    out.append(ExitRequest(pos.id, f"target hit ({price:.2f} >= {pos.target:.2f})"))
                continue
            if not view.decision:
                continue
            daily = view.daily.get(pos.symbol) or []
            avg20 = sma([c.close for c in daily], self.r.sma_fast)
            trail = self._trail(pos, price, daily, avg20)
            if trail is not None:
                if trail:
                    out.append(ExitRequest(pos.id, trail))
                continue
            if half_sold:
                avg20 = sma([c.close for c in daily], self.r.sma_fast)
                if avg20 is not None and price < avg20:
                    out.append(ExitRequest(pos.id, f"trail: close under the 20-day average "
                                                   f"({price:.2f} < {avg20:.2f})"))
                continue
            held = self.calendar.trading_days_between(pos.entry_ts.astimezone(IST).date(),
                                                      view.now.astimezone(IST).date())
            growing = price > pos.entry_price and avg20 is not None and price >= avg20
            if held >= self.r.time_stop_days and not (self.r.hold_winners and growing):
                out.append(ExitRequest(pos.id, f"time stop: {held} trading days without stop or target"))
        return out

    def _trail(self, pos: Position, price: float, daily: Sequence[Candle], avg20: Optional[float]):
        """The owner's trail (30 Dec 2026). None: not trailing yet. "": trailing, hold.
        Otherwise the reason to sell everything."""
        r = self.r
        if r.trail_start_pct <= 0 or pos.entry_price <= 0:
            return None
        start = pos.entry_ts.astimezone(IST).date()
        closes = [c.close for c in daily if c.start.astimezone(IST).date() >= start] + [price]
        peak = max(closes)
        if peak < pos.entry_price * (1 + r.trail_start_pct / 100.0) - 1e-6:  # 100 x 1.10 is 110.0000...01
            return None
        up = (peak / pos.entry_price - 1) * 100.0
        if r.trail_pct > 0:
            level = peak * (1 - r.trail_pct / 100.0)
            if price <= level + 1e-6:
                return (f"trail: {(1 - price / peak) * 100:.1f}% below the high {peak:.2f} "
                        f"(up {up:.1f}% at the high; sells at {r.trail_pct:g}% down)")
            return ""
        if avg20 is not None and price < avg20:
            return f"trail: close under the 20-day average ({price:.2f} < {avg20:.2f}) after a high up {up:.1f}%"
        return ""

    # ------------------------------------------------------------------ entries
    def entries(self, candidates: Sequence[Instrument], view: MarketView) -> List[Signal]:
        if not view.decision:
            return []
        signals = []
        for inst in candidates:
            quote = view.quotes.get(inst.symbol)
            if quote is None:
                continue
            sig = self.evaluate(inst, view.daily.get(inst.symbol) or [], quote.price)
            if sig is not None:
                signals.append(sig)
        return sorted(signals, key=lambda s: s.score, reverse=True)

    def explain(self, inst: Instrument, view: MarketView) -> str:
        """Why `inst` gave no signal this decision (first failed rule), for the peer review."""
        quote = view.quotes.get(inst.symbol)
        if quote is None:
            return "no price"
        why: List[str] = []
        self.evaluate(inst, view.daily.get(inst.symbol) or [], quote.price, why)
        return why[0] if why else ""

    def evaluate(self, inst: Instrument, daily: Sequence[Candle], price: float,
                 why: Optional[List[str]] = None) -> Optional[Signal]:
        """The entry rules. `why`, when given, receives the first rule that failed and its values
        (decision capture for the peer review); it never changes the result."""
        def no(text: str) -> None:
            if why is not None:
                why.append(text)
            return None

        r = self.r
        if len(daily) < r.sma_slow:
            return no(f"history: {len(daily)} of {r.sma_slow} days")
        closes = [c.close for c in daily]
        avg20, avg50, avg200 = sma(closes, r.sma_fast), sma(closes, r.sma_mid), sma(closes, r.sma_slow)
        if None in (avg20, avg50, avg200):
            return no("moving averages unavailable")
        if not (price > avg50 and price > avg200):
            return no(f"trend: price {price:.2f} not above the 50-day {avg50:.2f} and 200-day {avg200:.2f} averages")
        if r.require_ma_stack and not avg50 > avg200:
            return no(f"trend: 50-day average {avg50:.2f} not above the 200-day {avg200:.2f}")
        if r.near_high_pct > 0:
            year_high = max(c.high for c in daily[-252:])
            if price < year_high * (1 - r.near_high_pct / 100.0):
                return no(f"52-week high: price {price:.2f} more than {r.near_high_pct:g}% below {year_high:.2f}")
        recent = daily[-r.pullback_lookback:]
        touch = avg20 * (1 + r.pullback_tolerance_pct / 100.0)
        if min(c.low for c in recent) > touch:
            return no(f"pullback: no low within {r.pullback_tolerance_pct:g}% of the 20-day average {avg20:.2f} "
                      f"in {r.pullback_lookback} sessions")
        prev_high = daily[-1].high
        if price <= prev_high:
            return no(f"trigger: price {price:.2f} not above the previous high {prev_high:.2f}")
        a = atr(daily, r.atr_period)
        if a is None or a <= 0:
            return no("ATR unavailable")
        stop = price - r.stop_atr * a
        stop = round(capped_stop(price, stop, r.stop_max_pct), 2)
        if stop <= 0:
            return no("stop at or below zero")
        score = price / avg200 - 1.0
        return Signal(Part.SWING, inst, price, stop, None, score,
                      f"pullback to 20-day average, close above previous high {prev_high:.2f}")
