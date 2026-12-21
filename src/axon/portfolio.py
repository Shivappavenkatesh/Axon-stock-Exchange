"""Portfolio views built from the ledger: holdings, profit and loss, trades, performance
against the Nifty 50, and allocation. Used by the dashboard and Telegram /pnl.

Profit and loss follows the broker-app convention: unrealised P&L is current value minus
invested value (charges shown separately); realised P&L is after all charges.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime
from typing import Dict, List, Optional

from axon.ledger import START_NAV_PER_UNIT, Ledger
from axon.models import Part


def _pct(num: float, den: float) -> Optional[float]:
    return round(num / den * 100.0, 2) if den else None


def holdings(ledger: Ledger, book: str, now: datetime) -> List[dict]:
    out = []
    for p in ledger.open_positions(book):
        ltp = p.last_price or p.entry_price
        invested = p.quantity * p.entry_price
        value = p.quantity * ltp
        pnl = value - invested
        out.append({
            "id": p.id, "part": p.part.value, "symbol": p.symbol.replace("-EQ", ""), "quantity": p.quantity,
            "avg_price": round(p.entry_price, 2), "ltp": round(ltp, 2), "invested": round(invested, 2),
            "value": round(value, 2), "pnl": round(pnl, 2), "pnl_pct": _pct(pnl, invested),
            "days_held": max(0, (now.date() - p.entry_ts.date()).days),
            "stop": p.stop, "target": p.target,
            "to_stop_pct": _pct(p.stop - ltp, ltp) if p.stop else None,
            "to_target_pct": _pct(p.target - ltp, ltp) if p.target else None,
            "half_sold": bool(p.meta.get("half_sold")), "sector": p.meta.get("sector", ""),
            "reason": p.meta.get("reason", ""), "entry_costs": round(p.entry_costs, 2),
        })
    return sorted(out, key=lambda h: (h["part"], -h["value"]))


def _closed(ledger: Ledger, book: str) -> List[dict]:
    return ledger.closed_positions(book)


def trades(ledger: Ledger, book: str, limit: int = 200) -> List[dict]:
    out = []
    for c in reversed(_closed(ledger, book)):
        meta = json.loads(c.get("meta") or "{}")
        qty = meta.get("original_quantity") or c["quantity"]
        invested = qty * c["entry_price"]
        pnl = c["realized_pnl"] or 0.0
        tax = ledger.tax_for_position(c["id"])
        entry = datetime.fromisoformat(c["entry_ts"])
        exit_ = datetime.fromisoformat(c["exit_ts"])
        out.append({
            "part": c["part"], "symbol": c["symbol"].replace("-EQ", ""), "quantity": qty,
            "entry_price": round(c["entry_price"], 2), "exit_price": round(c["exit_price"] or 0, 2),
            "entry": entry.isoformat(), "exit": exit_.isoformat(), "days": (exit_.date() - entry.date()).days,
            "pnl": round(pnl, 2), "pnl_pct": _pct(pnl, invested), "est_tax": round(tax, 2),
            "net_after_tax": round(pnl - tax, 2), "reason": c["exit_reason"] or "",
            "partial": bool(meta.get("partials")),
        })
        if len(out) >= limit:
            break
    return out


def orders(ledger: Ledger, book: str, limit: int = 200) -> List[dict]:
    rows = ledger.orders(book)[-limit:]
    return [{
        "ts": o["ts"], "part": o["part"], "symbol": o["symbol"].replace("-EQ", ""), "side": o["side"],
        "quantity": o["filled_quantity"] or o["quantity"], "type": o["order_type"],
        "price": round(o["fill_price"] or o["reference_price"] or 0, 2), "status": o["status"],
        "costs": round(o["actual_cost"] or o["expected_cost"] or 0, 2), "reason": o["reason"] or "",
        "message": o["message"] or "",
    } for o in reversed(rows)]


def _prev_close_npu(ledger: Ledger, book: str, today: date) -> Optional[float]:
    rows = ledger._q("SELECT nav_per_unit FROM nav_history WHERE book=? AND substr(ts,1,10)<? "
                     "ORDER BY ts DESC LIMIT 1", (book, today.isoformat()))
    return float(rows[0]["nav_per_unit"]) if rows else None


def summary(ledger: Ledger, book: str, now: datetime, brakes_text: str = "", rates=None) -> dict:
    state = ledger.book_state(book)
    nav = ledger.nav(book)
    npu = ledger.nav_per_unit(book)
    held = holdings(ledger, book, now)
    invested = sum(h["invested"] for h in held)
    value = sum(h["value"] for h in held)
    closed = _closed(ledger, book)
    open_partial = sum(float(r["realized_partial"] or 0) for r in
                       ledger._q("SELECT realized_partial FROM positions WHERE book=? AND status='open'", (book,)))
    realised = sum(c["realized_pnl"] or 0.0 for c in closed) + open_partial
    costs = sum((o["actual_cost"] or 0.0) for o in ledger.orders(book) if o["status"] == "FILLED")
    from axon.config import TaxRates
    from axon.tax import estimated_tax

    tax = estimated_tax(ledger, book, rates or TaxRates())  # netted per financial year
    flows = ledger._q("SELECT kind, SUM(amount) AS a FROM cash_flows WHERE book=? GROUP BY kind", (book,))
    flow = {r["kind"]: float(r["a"]) for r in flows}
    prev = _prev_close_npu(ledger, book, now.date())
    today_pnl = (npu / prev - 1.0) * nav if prev else 0.0
    peak = state["peak_nav_per_unit"] or npu
    return {
        "book": book, "value": round(nav, 2), "cash": round(state["cash"], 2),
        "invested": round(invested, 2), "current": round(value, 2),
        "unrealised": round(value - invested, 2), "unrealised_pct": _pct(value - invested, invested),
        "realised": round(realised, 2), "costs": round(costs, 2), "est_tax": round(tax, 2),
        "today_pnl": round(today_pnl, 2), "today_pct": round((npu / prev - 1) * 100, 2) if prev else 0.0,
        "deposits": round(flow.get("deposit", 0.0), 2),
        "withdrawals": round(flow.get("withdrawal", 0.0) + flow.get("payout", 0.0), 2),
        "value_per_unit": round(npu, 4), "return_pct": round((npu / START_NAV_PER_UNIT - 1) * 100, 2),
        "drawdown_pct": round(max(0.0, (peak - npu) / peak * 100) if peak else 0.0, 2),
        "brakes": brakes_text, "kill_switch": bool(ledger.kill_switch().get("active")),
        "positions": len(held),
    }


def by_part(ledger: Ledger, book: str, now: datetime, split: Dict[Part, float]) -> List[dict]:
    held = holdings(ledger, book, now)
    nav = ledger.nav(book)
    closed = _closed(ledger, book)
    costs = defaultdict(float)
    for o in ledger.orders(book):
        if o["status"] == "FILLED":
            costs[o["part"]] += o["actual_cost"] or 0.0
    out = []
    for part in Part:
        mine = [h for h in held if h["part"] == part.value]
        done = [c for c in closed if c["part"] == part.value]
        wins = [c for c in done if (c["realized_pnl"] or 0) > 0]
        value = sum(h["value"] for h in mine)
        invested = sum(h["invested"] for h in mine)
        out.append({
            "part": part.value, "target_pct": split[part], "actual_pct": _pct(value, nav) or 0.0,
            "invested": round(invested, 2), "value": round(value, 2), "unrealised": round(value - invested, 2),
            "realised": round(sum(c["realized_pnl"] or 0 for c in done), 2), "costs": round(costs[part.value], 2),
            "trades": len(done), "win_rate": _pct(len(wins), len(done)), "positions": len(mine),
        })
    return out


def core_mix(ledger: Ledger, book: str, roles: Dict[str, str], rules) -> dict:
    """Actual equity / gold / debt share of the core against its target mix (50/25/25 by default)."""
    values = {"equity": 0.0, "gold": 0.0, "debt": 0.0}
    for p in ledger.open_positions(book, Part.CORE):
        role = roles.get(p.symbol, "stock")
        values[{"gold": "gold", "debt": "debt"}.get(role, "equity")] += p.market_value
    total = sum(values.values())
    return {k: {"value": round(v, 2), "actual_pct": _pct(v, total) or 0.0,
                "target_pct": {"equity": rules.equity_pct, "gold": rules.gold_pct, "debt": rules.debt_pct}[k]}
            for k, v in values.items()}


def performance(ledger: Ledger, book: str) -> dict:
    """Daily value per unit against the Nifty 50, both rebased to 100 at the first common day,
    plus the drawdown series."""
    rows = ledger._q("SELECT substr(ts,1,10) AS d, nav_per_unit AS v, MAX(ts) FROM nav_history WHERE book=? "
                     "GROUP BY substr(ts,1,10) ORDER BY d", (book,))
    axon = {r["d"]: float(r["v"]) for r in rows}
    nifty = ledger.benchmark_series()
    days = sorted(axon)
    if not days:
        return {"days": [], "axon": [], "nifty": [], "drawdown": []}
    # value per unit starts at 100 on the first deposit, so it is already on the same scale as
    # the summary's return; the Nifty is rebased to 100 at its first recorded close
    common = [d for d in days if d in nifty]
    base_n = nifty[common[0]] if common else None
    out_a, out_n, dd, peak = [], [], [], START_NAV_PER_UNIT
    for d in days:
        v = axon[d] / START_NAV_PER_UNIT * 100.0
        out_a.append(round(v, 3))
        out_n.append(round(nifty[d] / base_n * 100.0, 3) if base_n and d in nifty else None)
        peak = max(peak, v)
        dd.append(round((v / peak - 1) * 100.0, 3))
    return {"days": days, "axon": out_a, "nifty": out_n, "drawdown": dd,
            "axon_return_pct": round(out_a[-1] - 100, 2),
            "nifty_return_pct": round(out_n[-1] - 100, 2) if out_n and out_n[-1] is not None else None}


def pnl_text(ledger: Ledger, book: str, now: datetime, brakes_text: str = "") -> str:
    """Telegram /pnl."""
    s = summary(ledger, book, now, brakes_text)
    lines = [f"Axon P&L ({book} book)",
             f"Value {s['value']:,.0f} ({s['return_pct']:+.2f}% since start)",
             f"Today {s['today_pnl']:+,.0f} ({s['today_pct']:+.2f}%)",
             f"Open {s['unrealised']:+,.0f} on {s['invested']:,.0f} invested; realised {s['realised']:+,.0f}",
             f"Costs {s['costs']:,.0f}, est. tax {s['est_tax']:,.0f}; drawdown {s['drawdown_pct']:.1f}%"]
    perf = performance(ledger, book)
    if perf.get("nifty_return_pct") is not None:
        lines.append(f"Since start: Axon {perf['axon_return_pct']:+.2f}% vs Nifty 50 {perf['nifty_return_pct']:+.2f}%")
    held = [h for h in holdings(ledger, book, now) if h["part"] != "core" or not h["symbol"].endswith("BEES")]
    if held:
        best = sorted(held, key=lambda h: h["pnl_pct"] or 0, reverse=True)
        lines.append("Best: " + ", ".join(f"{h['symbol']} {h['pnl_pct']:+.1f}%" for h in best[:3]))
        lines.append("Worst: " + ", ".join(f"{h['symbol']} {h['pnl_pct']:+.1f}%" for h in best[::-1][:3]))
    return "\n".join(lines)
