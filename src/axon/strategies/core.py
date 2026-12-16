"""Part 1: core compounder (spec rules).

The core grows capital and never pays income. It holds equity, gold and debt, and is never
stopped by the portfolio brakes. Once a day (10:00 by default) it works out a target value
for every holding, then:

- sells stocks that failed the fundamental screen two quarters in a row;
- rebalances (sells what is over target, buys what is under) once a year, when any asset
  drifts 5 points from its target mix, or when a crash-buying stage is reached;
- otherwise only buys, with the money that is waiting (new savings land here first).

Targets, within the core's share of the book (50/25/25 since 22 Nov 2026; the spec said
70/15/15, which fell 18.8% in 2020 against 14.4% for 50/25/25):
  gold   25%                       gold ETF
  debt   25%, less a third at each crash stage, plus the share of any part that is not
         running in this book (its money waits here, e.g. intraday on probation)   liquid ETF
  equity 50%, plus the debt moved in by crash buying:
         stocks that pass the screen and the cost test (round trip at most 0.5% of the
         position), equal size, at most 10% of the core each, 25% per sector, 30% in mid
         caps, 20% in small caps, 2% of the stock's ADTV; the rest in the Nifty 50 ETF
         (optionally part in the Nifty Next 50 ETF).
  A stock whose P/E is in the top 10% of its own 10-year range is not bought; that money
  waits in the debt ETF (valuation guard).
  Quality on discount (16 Dec 2026): a stock not yet held is bought only when its P/E is below
  the median of its own 10-year range and at most 40; until then its money stays in the Nifty
  50 ETF. The screen also needs a profit in each of the last 5 fiscal years.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set

from axon.config import CoreRules
from axon.costs import CostModel
from axon.models import Instrument, Product

ASSET_ROLES = ("nifty50", "next50", "gold", "debt")


# ---------------------------------------------------------------------- inputs
@dataclass(frozen=True)
class CoreAssets:
    nifty50: Optional[Instrument]
    next50: Optional[Instrument]
    gold: Optional[Instrument]
    debt: Optional[Instrument]

    def by_role(self) -> Dict[str, Instrument]:
        return {r: i for r in ASSET_ROLES if (i := getattr(self, r)) is not None}

    def missing(self) -> List[str]:
        """Required ETFs with no symbol or token (Next 50 is optional)."""
        return [r for r in ("nifty50", "gold", "debt")
                if getattr(self, r) is None or not getattr(self, r).token]


def load_core_assets(path: Path) -> CoreAssets:
    found: Dict[str, Instrument] = {}
    if path.exists():
        with open(path, encoding="utf-8") as fh:
            rows = (line for line in fh if line.strip() and not line.lstrip().startswith("#"))
            for r in csv.DictReader(rows):
                role = (r.get("role") or "").strip().lower()
                symbol = (r.get("symbol") or "").strip().upper()
                if role in ASSET_ROLES and symbol:
                    found[role] = Instrument(symbol, (r.get("token") or "").strip(),
                                             (r.get("exchange") or "NSE").strip().upper(), "ETF")
    return CoreAssets(found.get("nifty50"), found.get("next50"), found.get("gold"), found.get("debt"))


@dataclass(frozen=True)
class Fundamentals:
    symbol: str
    as_of: date
    roe_pct: Optional[float]
    debt_to_equity: Optional[float]
    revenue_growth_3y_pct: Optional[float]
    free_cash_flow: Optional[float]
    pe: Optional[float]
    pe_10y_p90: Optional[float]
    cap_class: str  # large, mid or small
    sector: str = ""
    pe_10y_median: Optional[float] = None  # median of its own 10-year P/E range (quality on discount)
    eps_min_5y: Optional[float] = None     # lowest EPS of the last 5 fiscal years (> 0: profit every year)

    @property
    def quarter(self) -> str:
        return quarter_of(self.as_of)

    def on_discount(self, max_pe: float) -> bool:
        """P/E below the median of its own 10-year range, and at most max_pe. Unknown = no."""
        return (self.pe is not None and self.pe_10y_median is not None and 0 < self.pe < self.pe_10y_median
                and self.pe <= max_pe)

    @property
    def valuation_high(self) -> bool:
        """P/E in the top 10% of its own 10-year range."""
        return self.pe is not None and self.pe_10y_p90 is not None and self.pe >= self.pe_10y_p90


def _num(v) -> Optional[float]:
    try:
        return float(v) if v not in (None, "") else None
    except ValueError:
        return None


def load_fundamentals(path: Path) -> Dict[str, Fundamentals]:
    out: Dict[str, Fundamentals] = {}
    if not path.exists():
        return out
    with open(path, encoding="utf-8") as fh:
        rows = (line for line in fh if line.strip() and not line.lstrip().startswith("#"))
        for r in csv.DictReader(rows):
            symbol = (r.get("symbol") or "").strip().upper()
            if not symbol or not (r.get("as_of") or "").strip():
                continue
            out[symbol] = Fundamentals(
                symbol=symbol, as_of=date.fromisoformat(r["as_of"].strip()),
                roe_pct=_num(r.get("roe_pct")), debt_to_equity=_num(r.get("debt_to_equity")),
                revenue_growth_3y_pct=_num(r.get("revenue_growth_3y_pct")),
                free_cash_flow=_num(r.get("free_cash_flow")), pe=_num(r.get("pe")),
                pe_10y_p90=_num(r.get("pe_10y_p90")),
                cap_class=(r.get("cap_class") or "large").strip().lower(),
                sector=(r.get("sector") or "").strip(),
                pe_10y_median=_num(r.get("pe_10y_median")), eps_min_5y=_num(r.get("eps_min_5y")),
            )
    return out


def quarter_of(d: date) -> str:
    return f"{d.year}Q{(d.month - 1) // 3 + 1}"


def passes_screen(f: Fundamentals, rules: CoreRules) -> bool:
    """ROE above 15%, debt-to-equity below 0.5, 3-year revenue growth above 10%, positive FCF and
    (require_5y_profits) a profit in each of the last 5 fiscal years. A missing number fails the
    screen; eps_min_5y is checked when the file has it (research/build_fundamentals.py writes it)."""
    return (f.roe_pct is not None and f.roe_pct > rules.min_roe_pct
            and f.debt_to_equity is not None and f.debt_to_equity < rules.max_debt_to_equity
            and f.revenue_growth_3y_pct is not None and f.revenue_growth_3y_pct > rules.min_revenue_growth_3y_pct
            and f.free_cash_flow is not None and f.free_cash_flow > 0
            and not (rules.require_5y_profits and f.eps_min_5y is not None and f.eps_min_5y <= 0))


def failed_twice(history: Sequence[dict]) -> bool:
    """Sell only if the stock failed the screen in its two latest recorded quarters."""
    return len(history) >= 2 and not history[0]["passed"] and not history[1]["passed"]


# ---------------------------------------------------------------------- plan
@dataclass(frozen=True)
class StockCandidate:
    instrument: Instrument
    price: float
    adtv: Optional[float]
    tier: str
    fundamentals: Fundamentals


@dataclass
class CorePlan:
    targets: Dict[str, float]                 # rupee value per symbol
    instruments: Dict[str, Instrument]
    roles: Dict[str, str]                     # symbol -> stock / nifty50 / next50 / gold / debt
    class_targets: Dict[str, float]           # equity / gold / debt in rupees
    no_add: Set[str] = field(default_factory=set)   # held, kept, but not added to
    notes: List[str] = field(default_factory=list)

    def asset_class(self, symbol: str) -> str:
        role = self.roles.get(symbol, "stock")
        return {"gold": "gold", "debt": "debt"}.get(role, "equity")


def plan_core(*, sleeve: float, parked: float, rules: CoreRules, assets: CoreAssets,
              candidates: Sequence[StockCandidate], held_values: Dict[str, float],
              hold_only: Dict[str, StockCandidate], to_sell: Set[str], crash_stage: int,
              costs: CostModel) -> CorePlan:
    """Target value for every core holding.

    sleeve      the core's 60% of the book, in rupees
    parked      the share of parts not running in this book, in rupees (goes to the debt ETF)
    candidates  stocks that pass the screen today, best first (by ROE: no past-results bonus)
    held_values current value of each core holding
    hold_only   held stocks to keep at their current value without adding (screen failed
                once, data missing, or fundamentals stale)
    to_sell     held stocks that failed the screen two quarters running
    """
    moved = rules.debt_pct * min(max(crash_stage, 0), 2) / 3.0
    gold_t = sleeve * rules.gold_pct / 100.0
    debt_t = sleeve * (rules.debt_pct - moved) / 100.0 + parked
    equity_t = sleeve * (rules.equity_pct + moved) / 100.0

    targets: Dict[str, float] = {}
    instruments: Dict[str, Instrument] = {}
    roles: Dict[str, str] = {}
    notes: List[str] = []
    no_add: Set[str] = set()

    sector_used: Dict[str, float] = {}
    cap_used = {"mid": 0.0, "small": 0.0}
    cap_limit = {"mid": sleeve * rules.max_mid_pct / 100.0, "small": sleeve * rules.max_small_pct / 100.0}
    sector_limit = sleeve * rules.max_sector_pct / 100.0
    stock_value = 0.0

    def _sector(c: StockCandidate) -> str:
        return c.fundamentals.sector or c.instrument.sector or "unknown"

    for sym in to_sell:
        targets[sym] = 0.0
        roles[sym] = "stock"
    for sym, c in hold_only.items():
        value = held_values.get(sym, 0.0)
        targets[sym] = value
        instruments[sym] = c.instrument
        roles[sym] = "stock"
        no_add.add(sym)
        stock_value += value
        sector_used[_sector(c)] = sector_used.get(_sector(c), 0.0) + value
        if c.fundamentals.cap_class in cap_used:
            cap_used[c.fundamentals.cap_class] += value

    slots = rules.max_stocks - len(hold_only)
    pool = [c for c in candidates if c.instrument.symbol not in to_sell and c.instrument.symbol not in hold_only]
    n = max(rules.min_stocks, min(len(pool) + len(hold_only), rules.max_stocks))
    per = min(equity_t / n, sleeve * rules.max_stock_pct / 100.0) if n else 0.0
    waiting_in_debt = 0.0
    for c in pool:
        if slots <= 0 or per <= 0:
            break
        sym = c.instrument.symbol
        value = per
        if c.adtv:
            value = min(value, c.adtv * rules.adtv_cap_pct / 100.0)
        sector = _sector(c)
        value = min(value, max(0.0, sector_limit - sector_used.get(sector, 0.0)))
        cap = c.fundamentals.cap_class
        if cap in cap_used:
            value = min(value, max(0.0, cap_limit[cap] - cap_used[cap]))
        if equity_t - stock_value < value:
            value = max(0.0, equity_t - stock_value)
        qty = math.floor(value / c.price) if c.price > 0 else 0
        if qty < 1:
            continue
        rt = costs.round_trip(Product.DELIVERY, c.price, qty, c.instrument.exchange)
        if rt > rules.stock_cost_max_pct / 100.0 * qty * c.price:
            continue  # too small for its costs: the money stays in the index ETF
        held = sym in held_values
        if c.fundamentals.valuation_high and not held:
            waiting_in_debt += value
            notes.append(f"{sym}: P/E {c.fundamentals.pe:.1f} in the top 10% of its 10-year range; "
                         f"money waits in the debt ETF")
            continue
        if rules.quality_on_discount and not held and not c.fundamentals.on_discount(rules.max_pe_new_buy):
            f = c.fundamentals
            notes.append(f"{sym}: passes the screen but is not on discount (P/E {f.pe}, 10-year median "
                         f"{f.pe_10y_median}, at most {rules.max_pe_new_buy:g}); its money stays in the Nifty ETF")
            continue
        targets[sym] = value
        instruments[sym] = c.instrument
        roles[sym] = "stock"
        if c.fundamentals.valuation_high:
            no_add.add(sym)
            targets[sym] = min(value, held_values.get(sym, 0.0))
        stock_value += targets[sym]
        sector_used[sector] = sector_used.get(sector, 0.0) + targets[sym]
        if cap in cap_used:
            cap_used[cap] += targets[sym]
        slots -= 1

    etf_equity = max(0.0, equity_t - stock_value - waiting_in_debt)
    debt_t += waiting_in_debt
    by_role = assets.by_role()
    next50_value = etf_equity * rules.next50_share_pct / 100.0 if "next50" in by_role else 0.0
    for role, value in (("nifty50", etf_equity - next50_value), ("next50", next50_value),
                        ("gold", gold_t), ("debt", debt_t)):
        inst = by_role.get(role)
        if inst is None:
            if value > 0:
                notes.append(f"no {role} ETF configured; {value:,.0f} stays in cash")
            continue
        targets[inst.symbol] = targets.get(inst.symbol, 0.0) + value
        instruments[inst.symbol] = inst
        roles[inst.symbol] = role
    return CorePlan(targets, instruments, roles,
                    {"equity": equity_t, "gold": gold_t, "debt": debt_t}, no_add, notes)


def class_drift(plan: CorePlan, held_values: Dict[str, float]) -> float:
    """Largest gap, in percentage points, between the actual and target asset mix."""
    total_t = sum(plan.class_targets.values())
    total_h = sum(held_values.values())
    if total_t <= 0 or total_h <= 0:
        return 0.0
    actual = {"equity": 0.0, "gold": 0.0, "debt": 0.0}
    for sym, value in held_values.items():
        actual[plan.asset_class(sym)] += value
    return max(abs(actual[k] / total_h - plan.class_targets[k] / total_t) * 100.0 for k in actual)
