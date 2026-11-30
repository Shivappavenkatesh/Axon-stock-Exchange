"""Bonus issues and stock splits seen in the price of a held stock.

On 30 Nov 2026 Tech Mahindra went ex-bonus (1:1): the price halved overnight (1,815 to
904) while every holder's share count doubled. Axon knew nothing of it, read the halved
price as a crash through the stop and sold the swing position, booking a false loss of
₹5.15 lakh (the bonus shares, worth as much again, were never counted).

A bonus or split moves the price by a fixed ratio, so the first price after one gives it
away: a move of 25% or more between two marks that matches a standard ratio within 2%.
Large caps do not otherwise open 50% or 33% lower. When the move matches, the position is
adjusted the way the depository adjusts the holding: more shares, and entry, stop and
target scaled by the ratio, so its value and its risk are unchanged. A move of 25% or more
that matches no ratio is reported, but left to the stop: that may be a real crash.

No corporate-actions feed is used: Angel One's API has none, and NSE's website refuses
automated clients. The alert says to check the exchange's announcement.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from typing import List, Optional, Sequence

from axon.models import Candle

MIN_MOVE = 0.25    # a smaller move is left alone
TOLERANCE = 0.02   # how close the price ratio must be to a standard one


@dataclass(frozen=True)
class Adjustment:
    label: str        # "bonus 1:1", "split 1:5"
    qty_num: int      # new quantity = floor(quantity * qty_num / qty_den)
    qty_den: int

    @property
    def price_factor(self) -> float:
        return self.qty_den / self.qty_num


# the ratios Indian companies actually use (a bonus a:b gives a new shares for every b held;
# a split 1:n turns one share into n). Kept short on purpose: every extra ratio is one more
# real crash that could be mistaken for a bonus. Listed so that the bonus comes first where
# a bonus and a split move the price alike (the holding is adjusted the same either way).
STANDARD: List[Adjustment] = [
    Adjustment("bonus 1:1 or split 1:2", 2, 1),  # price x 1/2
    Adjustment("bonus 2:1", 3, 1),     # x 1/3
    Adjustment("bonus 3:1", 4, 1),     # x 1/4
    Adjustment("bonus 4:1 or split 1:5", 5, 1),  # x 1/5
    Adjustment("bonus 1:2", 3, 2),     # x 2/3
    Adjustment("bonus 3:2", 5, 2),     # x 2/5
    Adjustment("split 1:10", 10, 1),   # x 1/10
]


def detect(previous: Optional[float], price: Optional[float]) -> Optional[Adjustment]:
    """The bonus or split that explains a move from `previous` to `price`, or None."""
    if not previous or not price or previous <= 0 or price <= 0:
        return None
    ratio = price / previous
    if ratio > 1 - MIN_MOVE:
        return None
    best = min(STANDARD, key=lambda a: abs(ratio / a.price_factor - 1))
    return best if abs(ratio / best.price_factor - 1) <= TOLERANCE else None


def adjust_candles(candles: Sequence[Candle], actions: Sequence[dict]) -> List[Candle]:
    """Daily candles from before each recorded action, scaled by its price factor, so that
    averages and highs compare with today's price (Angel One's history is not adjusted)."""
    out = list(candles)
    for a in actions:
        f = a.get("price_factor")
        if not f:
            continue
        day = datetime.fromisoformat(a["ts"]).date()
        out = [replace(c, open=c.open * f, high=c.high * f, low=c.low * f, close=c.close * f,
                       volume=c.volume / f)
               if c.start.date() < day else c for c in out]
    return out


def big_move(previous: Optional[float], price: Optional[float]) -> bool:
    """A fall of 25% or more, or a rise of a third or more, between two marks."""
    if not previous or not price or previous <= 0:
        return False
    ratio = price / previous
    return ratio <= 1 - MIN_MOVE or ratio >= 1 / (1 - MIN_MOVE)
