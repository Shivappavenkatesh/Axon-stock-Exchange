"""Pass and deletion tests (spec: each part proves its edge after costs and tax)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Optional

from axon.config import TaxRates
from axon.ledger import Ledger
from axon.models import Part
from axon.tax import estimated_tax

REQUIRED_TRADES = {Part.INTRADAY: 60, Part.SWING: 30}  # step-down tests (spec)
LUCKY_DAYS = {Part.INTRADAY: 3, Part.SWING: 0}
# the LIVE gate (15 Dec 2026): a longer paper record and the Intraday Scope's bars
LIVE_GATE_TRADES = {Part.INTRADAY: 60, Part.SWING: 60}
MIN_NET_PCT = 0.30          # average profit a trade after costs and tax, % of the position
MIN_PROFIT_FACTOR = 1.3


@dataclass(frozen=True)
class PassTest:
    part: Part
    book: str
    trades: int
    required: int
    avg_net: float              # average profit per trade after costs and estimated tax
    avg_net_without_best_days: float
    passed: bool
    reason: str
    net_pct: float = 0.0        # average profit a trade after costs and tax, % of the position
    profit_factor: float = 0.0  # gross wins / gross losses, after costs


def pass_test(ledger: Ledger, part: Part, book: str = "paper", rates: Optional[TaxRates] = None,
              live_gate: bool = False) -> PassTest:
    """Average profit per trade after costs and estimated tax. Tax is netted per financial
    year (losses set off against gains, axon/tax.py). The rupee averages share it equally across
    trades; the % a trade shares it by trade size, so a small trade is not charged a big
    trade's tax.
    live_gate: the stricter test before LIVE (more trades, net >= 0.30% a trade, PF > 1.3)."""
    closed = ledger.closed_positions(book, part)
    required = (LIVE_GATE_TRADES if live_gate else REQUIRED_TRADES).get(part, 30)
    pnls, values, by_day = [], [], defaultdict(list)
    for p in closed:
        pnl = p["realized_pnl"] or 0.0
        pnls.append(pnl)
        values.append(abs(p["entry_price"] * p["quantity"]) or 1.0)
        by_day[(p["exit_ts"] or "")[:10]].append(pnl)
    n = len(pnls)
    tax = estimated_tax(ledger, book, rates or TaxRates(), part) if n else 0.0
    per_trade_tax = tax / n if n else 0.0
    avg = (sum(pnls) - tax) / n if n else 0.0
    drop = LUCKY_DAYS.get(part, 0)
    best_days = sorted(by_day, key=lambda d: sum(by_day[d]), reverse=True)[:drop]
    rest = [v for d, vals in by_day.items() if d not in best_days for v in vals]
    avg_rest = sum(rest) / len(rest) - per_trade_tax if rest else 0.0
    total_value = sum(values)
    net_pct = sum((v - tax * w / total_value) / w for v, w in zip(pnls, values)) / n * 100 if n else 0.0
    losses = -sum(v for v in pnls if v < 0)
    pf = sum(v for v in pnls if v > 0) / losses if losses > 0 else (float("inf") if n else 0.0)

    def result(passed: bool, reason: str) -> PassTest:
        return PassTest(part, book, n, required, avg, avg_rest, passed, reason, net_pct, pf)

    if n < required:
        return result(False, f"{n} of {required} trades so far")
    if avg <= 0:
        return result(False, "average profit per trade after costs is not positive")
    if drop and avg_rest <= 0:
        return result(False, f"profit depends on the best {drop} days")
    if live_gate and net_pct < MIN_NET_PCT:
        return result(False, f"average {net_pct:+.2f}% a trade after costs and tax, below {MIN_NET_PCT:.2f}%")
    if live_gate and pf <= MIN_PROFIT_FACTOR:
        return result(False, f"profit factor {pf:.2f}, not above {MIN_PROFIT_FACTOR}")
    return result(True, "passed")
