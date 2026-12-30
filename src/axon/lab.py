"""The lab book: every signal the strategies give, taken, with no limits.

The paper book is the rehearsal for live money: ₹10 crore (since 30 Dec 2026; was ₹1 crore), its allocations, its brakes, its
cost test and its market filter. Its results are the ones the pass tests and the LIVE
decision use. But those rules also hide what the strategies would have done: a trade the
cost test refused, or one the VIX filter or the daily loss stop held back, is never seen.

The lab takes all of them, side by side with the paper book:
- the same signals, prices, simulated fills and full costs as the paper book;
- each trade sized as the paper book would size it (the same rupee risk), so the costs and
  the market impact stay realistic; the lab's own money (₹100 crore) never runs out;
- no limit on the number of trades, open positions or stocks per sector, no allocation,
  no cost test, no market filter, no brakes, no daily loss stop, no pass test;
- each trade is labelled with what the paper book did with the same signal: "taken", or the
  rule that stopped it ("cost test failed", "market filter: ...", ...).

So `python -m axon lab` shows, for every rule, what the trades it stopped would have made:
which rules save money, which only cost it, and which strategies fail and how. The lab
never places a real order, never sends an alert, and keeps its own file (data/lab.sqlite3),
so nothing in it can touch the paper or live books. The kill switch and the restricted list
still apply: the first is the owner's stop, the second a compliance list.
"""

from __future__ import annotations

import copy
import json
import logging
import math
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from axon.clock import IST
from axon.costs import CostModel
from axon.ledger import Ledger
from axon.models import Instrument, Mode, OrderIntent, Part, Position, Quote, Side, Signal
from axon.sizing import size_position

log = logging.getLogger(__name__)

BOOK = "lab"
LAB_CAPITAL = 1_000_000_000.0  # ₹100 crore: the lab's money never limits a trade
SIZING_CAPITAL = 100_000_000.0  # trades are sized on the paper book's value; this when it has none


def default_path(db_path: Path) -> Path:
    return Path(db_path).with_name("lab.sqlite3")


def paper_tag(outcome: str) -> str:
    """What the paper book did with the signal, from its outcome line."""
    if outcome.startswith("BUY"):
        return "taken"
    if outcome.startswith("skip ") and ": " in outcome:
        reason = outcome.split(": ", 1)[1]
    else:
        reason = outcome
    # numbers make each line unique; the rule is what matters
    for cut in (" (", " ["):
        if cut in reason and not reason.startswith("market filter"):
            reason = reason.split(cut, 1)[0]
    return reason.strip() or "not taken"


class Lab:
    def __init__(self, ledger: Ledger, broker, costs: CostModel, restricted=frozenset()):
        self.ledger = ledger
        self.broker = broker
        self.costs = costs
        self.restricted = restricted

    # ------------------------------------------------------------------ money
    def ensure_funded(self, now: datetime) -> None:
        if self.ledger.book_state(BOOK)["units"] <= 0:
            self.ledger.record_cash_flow(BOOK, "deposit", LAB_CAPITAL, now, "lab book: no money limit")

    def positions(self, part: Part) -> List[Position]:
        return self.ledger.open_positions(BOOK, part)

    def mark(self, quotes: Dict[str, Quote], now: datetime) -> None:
        if quotes:
            self.ledger.update_marks({s: q.price for s, q in quotes.items()}, book=BOOK, ts=now)

    # ------------------------------------------------------------------ exits
    def exits(self, strategy, part: Part, view, now: datetime) -> List[str]:
        held = self.positions(part)
        if not held:
            return []
        out = []
        for r in strategy.exits(held, view):
            p = next((x for x in held if x.id == r.position_id), None)
            quote = view.quotes.get(p.symbol) if p else None
            if p is None or quote is None:
                continue
            out.append(self._sell(p, r.reason, quote, now, r.quantity, r.meta))
        return out

    def _sell(self, p: Position, reason: str, quote: Quote, now: datetime, quantity: Optional[int],
              meta: Optional[dict]) -> str:
        qty = p.quantity if quantity is None else max(1, min(quantity, p.quantity))
        inst = Instrument(p.symbol, p.token, p.exchange, p.meta.get("sector", ""))
        intent = OrderIntent(p.part, Mode.PAPER, inst, Side.SELL, qty, quote.price, reason=reason, position_id=p.id)
        expected = self.costs.one_side(Side.SELL, intent.product, quote.price, qty, p.exchange).total
        res = self.broker.place(intent, quote)
        if res.status != "FILLED":
            return f"lab: exit failed {p.symbol}: {res.status}"
        pnl = self.ledger.reduce_position(p.id, qty, ts=now, price=res.fill_price, costs=res.charges, reason=reason)
        if qty < p.quantity and meta:
            self.ledger.update_position_meta(p.id, **meta)
        self.ledger.record_order(ts=now, book=BOOK, part=p.part, symbol=p.symbol, side="SELL", quantity=qty,
                                 order_type="MARKET", reference_price=quote.price, status=res.status,
                                 broker_order_id=res.broker_order_id, fill_price=res.fill_price,
                                 filled_quantity=qty, expected_cost=expected,
                                 actual_cost=res.charges + (quote.price - res.fill_price) * qty, reason=reason,
                                 position_id=p.id, message=res.message)
        return f"lab: SELL {qty} {p.symbol} @ {res.fill_price:.2f} ({reason}); P&L {pnl:+.2f}"

    # ------------------------------------------------------------------ entries
    def enter(self, signal: Signal, paper_outcome: str, *, strategy, rules, sizing_capital: float,
              adtv: Optional[float], quote: Optional[Quote], now: datetime, kill_switch: bool,
              once_per_day: bool = False) -> str:
        sym = signal.instrument.symbol
        if kill_switch:
            return f"lab: skip {sym}: kill switch on"
        if sym in self.restricted:
            return f"lab: skip {sym}: restricted list"
        if any(p.symbol == sym for p in self.positions(signal.part)):
            return f"lab: skip {sym}: already held"
        if once_per_day and sym in self.ledger.symbols_entered_today(BOOK, signal.part, now.astimezone(IST).date()):
            return f"lab: skip {sym}: already traded today"
        signal = copy.copy(signal)
        size = size_position(capital=sizing_capital or SIZING_CAPITAL, price=signal.price, stop=signal.stop,
                             risk_pct=rules.risk_pct, capital_cap_pct=rules.capital_cap_pct, adtv=adtv,
                             adtv_cap_pct=rules.adtv_cap_pct)
        qty = size.quantity
        if qty < 1:
            return f"lab: skip {sym}: size rounds to zero ({size.limited_by})"
        planned_risk = qty * (signal.price - signal.stop)
        intent = OrderIntent(signal.part, Mode.PAPER, signal.instrument, Side.BUY, qty, signal.price,
                             stop=signal.stop, target=signal.target, reason=signal.reason)
        passes, rt_cost = self.costs.passes_cost_test(intent.product, signal.price, qty, planned_risk,
                                                      signal.instrument.exchange)
        if signal.target is None and hasattr(strategy, "target_for") and planned_risk > 0:
            signal.target = strategy.target_for(signal, rt_cost / planned_risk)
            intent.target = signal.target
        quote = quote or Quote(sym, signal.price, now)
        expected = self.costs.one_side(Side.BUY, intent.product, signal.price, qty, signal.instrument.exchange).total
        res = self.broker.place(intent, quote)
        if res.status != "FILLED":
            return f"lab: skip {sym}: order {res.status}"
        fill_qty = res.filled_quantity or qty
        meta = {"reason": signal.reason, "sector": signal.instrument.sector, "original_quantity": fill_qty,
                "paper": paper_tag(paper_outcome), "planned_risk": round(planned_risk, 2),
                "cost_to_risk": round(rt_cost / planned_risk, 4) if planned_risk > 0 else None,
                "passes_cost_test": passes, "score": signal.score}
        pid = self.ledger.open_position(ts=now, book=BOOK, part=signal.part, symbol=sym,
                                        token=signal.instrument.token, exchange=signal.instrument.exchange,
                                        quantity=fill_qty, price=res.fill_price, costs=res.charges,
                                        stop=signal.stop, target=signal.target, meta=meta)
        self.ledger.record_order(ts=now, book=BOOK, part=signal.part, symbol=sym, side="BUY", quantity=fill_qty,
                                 order_type="MARKET", reference_price=signal.price, status=res.status,
                                 broker_order_id=res.broker_order_id, fill_price=res.fill_price,
                                 filled_quantity=fill_qty, expected_cost=expected,
                                 actual_cost=res.charges + (res.fill_price - signal.price) * fill_qty,
                                 reason=signal.reason, position_id=pid, message=res.message)
        return f"lab: BUY {fill_qty} {sym} @ {res.fill_price:.2f} (paper: {meta['paper']})"


# ---------------------------------------------------------------------- the report
def report(ledger: Ledger, start=None, end=None) -> dict:
    """Closed lab trades by part and by what the paper book did with the signal."""
    rows = [r for r in ledger.closed_positions(BOOK)
            if (start is None or r["exit_ts"][:10] >= start.isoformat())
            and (end is None or r["exit_ts"][:10] <= end.isoformat())]
    groups: Dict[tuple, list] = defaultdict(list)
    for r in rows:
        meta = r.get("meta") or {}
        if isinstance(meta, str):
            meta = json.loads(meta or "{}")
        risk = meta.get("planned_risk") or 0.0
        pnl = r["realized_pnl"] or 0.0
        item = {"pnl": pnl, "r": pnl / risk if risk > 0 else math.nan}
        groups[(r["part"], meta.get("paper", "unknown"))].append(item)
        groups[(r["part"], "all")].append(item)
    out = []
    for (part, tag), items in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1] != "all", -len(kv[1]))):
        rs = [i["r"] for i in items if not math.isnan(i["r"])]
        out.append({"part": part, "paper": tag, "trades": len(items),
                    "win_pct": round(100.0 * sum(1 for i in items if i["pnl"] > 0) / len(items), 1),
                    "avg_r": round(sum(rs) / len(rs), 3) if rs else None,
                    "net": round(sum(i["pnl"] for i in items), 2)})
    open_now = ledger.open_positions(BOOK)
    return {"rows": out, "closed": len(rows), "open": len(open_now)}


def render(rep: dict) -> str:
    lines = [f"Lab book: {rep['closed']} closed trades, {rep['open']} open", "",
             f"{'part':<9} {'paper book did':<44} {'trades':>6} {'win %':>6} {'avg R':>7} {'net ₹':>12}"]
    for r in rep["rows"]:
        avg = f"{r['avg_r']:+.3f}" if r["avg_r"] is not None else "-"
        label = "ALL SIGNALS" if r["paper"] == "all" else r["paper"][:44]
        lines.append(f"{r['part']:<9} {label:<44} {r['trades']:>6} {r['win_pct']:>6.1f} {avg:>7} {r['net']:>12,.0f}")
    lines += ["", "A rule earns its place when the trades it stopped lose money (negative avg R)."]
    return "\n".join(lines)


def held_instruments(lab: Optional[Lab], part: Part, known: Sequence[str]):
    """Lab positions in `part` whose symbols are not already being priced."""
    if lab is None:
        return []
    seen = set(known)
    out = []
    for p in lab.positions(part):
        if p.symbol not in seen:
            seen.add(p.symbol)
            out.append(Instrument(p.symbol, p.token, p.exchange, p.meta.get("sector", "")))
    return out
