"""The one strategy interface. Strategies only propose; the engine and risk engine decide."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Protocol, Sequence

from axon.models import Candle, ExitRequest, Instrument, Part, Position, Quote, Signal


@dataclass
class MarketView:
    """What a strategy may see in one cycle: checked quotes and closed candles only.

    intraday  closed 5-minute candles for today
    daily     closed daily candles before today (today's price is the quote)
    decision  True on the part's once-a-day decision cycle (swing and core)
    candidates  every candidate symbol this cycle, including those whose data did not load
    """

    now: datetime
    quotes: Dict[str, Quote]
    intraday: Dict[str, List[Candle]]
    daily: Dict[str, List[Candle]] = field(default_factory=dict)
    decision: bool = False
    candidates: Sequence[str] = ()


class Strategy(Protocol):
    part: Part

    def exits(self, positions: Sequence[Position], view: MarketView) -> List[ExitRequest]:
        """Positions to close (or partly sell) this cycle. Called before any new entry."""
        ...

    def entries(self, candidates: Sequence[Instrument], view: MarketView) -> List[Signal]:
        """Ranked entry signals. Ranking must not use a stock's past trade results."""
        ...

    def entry_window_open(self, now: datetime) -> bool: ...


def take_profit(pos: Position, price: float, pct: float) -> Optional[ExitRequest]:
    """Sell the whole position once it is up `pct`% on its entry price (0 = off, the default:
    the 5% version's backtest was mixed, docs/research/2026-12-15-profit-targets-5pct.md)."""
    if pct <= 0 or pos.entry_price <= 0:
        return None
    level = pos.entry_price * (1 + pct / 100.0)
    if price >= level:
        gain = (price / pos.entry_price - 1) * 100.0
        return ExitRequest(pos.id, f"take profit: up {gain:.1f}% ({price:.2f} >= {level:.2f})")
    return None
