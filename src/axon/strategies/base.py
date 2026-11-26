"""The one strategy interface. Strategies only propose; the engine and risk engine decide."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Protocol, Sequence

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
