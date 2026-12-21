"""Estimated tax with loss set-off (the tax ledger). Confirm treatment with a CA.

Gains and losses are netted within each financial year (April to March), separately for:
  intraday  speculative business income, at the slab rate in settings (TaxRates.intraday_pct)
  stcg      short-term capital gains on delivery (held a year or less)
  ltcg      long-term capital gains, after the yearly exemption
A short-term loss may also be set off against long-term gains in the same year. Losses
carried forward to later years are not modelled (conservative).

The per-trade est_tax stored on each tax event (tax on that trade's gain alone) is kept for
the trade list; totals and pass tests use this netted figure instead.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Dict, Optional

from axon.config import TaxRates
from axon.ledger import Ledger
from axon.models import Part

LTCG_EXEMPTION = 125_000.0  # per financial year


def financial_year(d: date) -> str:
    start = d.year if d.month >= 4 else d.year - 1
    return f"FY{start}-{(start + 1) % 100:02d}"


def gains_by_year(ledger: Ledger, book: str, part: Optional[Part] = None) -> Dict[str, Dict[str, float]]:
    sql, args = "SELECT ts, category, gain FROM tax_events WHERE book=?", [book]
    if part:
        sql += " AND part=?"
        args.append(part.value)
    out: Dict[str, Dict[str, float]] = defaultdict(lambda: {"intraday": 0.0, "stcg": 0.0, "ltcg": 0.0})
    for r in ledger._q(sql, tuple(args)):
        out[financial_year(date.fromisoformat(r["ts"][:10]))][r["category"]] += float(r["gain"])
    return dict(out)


def tax_for_year(g: Dict[str, float], rates: TaxRates, exemption: float = LTCG_EXEMPTION) -> float:
    intraday = max(0.0, g["intraday"]) * rates.intraday_pct / 100.0
    stcg, ltcg = g["stcg"], g["ltcg"]
    if stcg < 0:  # a short-term loss can be set off against long-term gains
        ltcg, stcg = ltcg + stcg, 0.0
    return intraday + stcg * rates.stcg_pct / 100.0 + max(0.0, ltcg - exemption) * rates.ltcg_pct / 100.0


def estimated_tax(ledger: Ledger, book: str, rates: TaxRates, part: Optional[Part] = None) -> float:
    """Total estimated tax, netted per financial year. For one part the yearly LTCG exemption
    is not applied (it belongs to the whole book), so a part's figure is a little cautious."""
    exemption = LTCG_EXEMPTION if part is None else 0.0
    return sum(tax_for_year(g, rates, exemption) for g in gains_by_year(ledger, book, part).values())
