"""Analytics: the official books checked against the broker, and the weekly report
(docs/AXON_BASE_SCOPE.md section 10).

Reconciliation  After the close, every LIVE fill in the ledger is matched with Angel One's trade
                book for the day by broker order id: same symbol, side and quantity, and an average
                price within PRICE_TOLERANCE_PCT. Broker trades the ledger does not know about are
                reported too (an order placed outside Axon, or one Axon lost track of). The trade
                book carries the same fills as the contract note; the note's charges arrive later by
                email and are not read here.
                The paper book has no broker and no contract notes, so there is nothing to match.
Weekly report   On the last trading day of the week: each book and part's closed trades, P&L,
                win rate, costs, brakes and halts, and the Nifty over the same week.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Optional

PRICE_TOLERANCE_PCT = 0.05


def reconcile(ledger, day: date, trade_book: Optional[Callable[[], List[dict]]]) -> dict:
    """LIVE fills of `day` against the broker's trade book. `trade_book` is None when no broker
    session is available (then the reconciliation is reported as not done, never as clean)."""
    fills = [o for o in ledger.orders(book="live", day=day) if o["status"] == "FILLED"]
    out = {"day": day.isoformat(), "ledger_fills": len(fills), "problems": []}
    if not fills and trade_book is None:
        out["note"] = "no LIVE orders today; paper has no broker fills or contract notes to match"
        return out
    if trade_book is None:
        out["problems"].append("no broker session: LIVE fills not reconciled")
        return out
    trades = trade_book()
    by_order: Dict[str, List[dict]] = defaultdict(list)
    for t in trades:
        by_order[t["order_id"]].append(t)
    out["broker_trades"] = len(trades)
    seen = set()
    for o in fills:
        oid = str(o.get("broker_order_id") or "")
        what = f"{o['side']} {o['filled_quantity'] or o['quantity']} {o['symbol']} (order {oid or 'no id'})"
        rows = by_order.get(oid)
        if not oid or not rows:
            out["problems"].append(f"{what}: not in Angel One's trade book")
            continue
        seen.add(oid)
        qty = sum(r["quantity"] for r in rows)
        avg = sum(r["quantity"] * r["price"] for r in rows) / qty if qty else 0.0
        want_qty = int(o["filled_quantity"] or o["quantity"])
        if rows[0]["side"] and rows[0]["side"] != o["side"]:
            out["problems"].append(f"{what}: broker shows {rows[0]['side']}")
        if qty != want_qty:
            out["problems"].append(f"{what}: broker filled {qty}")
        if o["fill_price"] and avg and abs(avg / o["fill_price"] - 1) * 100 > PRICE_TOLERANCE_PCT:
            out["problems"].append(f"{what}: ledger price {o['fill_price']:.2f}, broker {avg:.2f}")
    for oid, rows in by_order.items():
        if oid not in seen:
            r = rows[0]
            out["problems"].append(f"broker trade {r['side']} {sum(x['quantity'] for x in rows)} {r['symbol']} "
                                   f"(order {oid}) is not in the ledger")
    return out


# ---------------------------------------------------------------------- the weekly report
def week_days(ledger_day: date, calendar) -> List[date]:
    """The trading days of `ledger_day`'s week up to and including it."""
    monday = ledger_day - timedelta(days=ledger_day.weekday())
    return [monday + timedelta(days=i) for i in range((ledger_day - monday).days + 1)
            if calendar.is_trading_day(monday + timedelta(days=i))]


def is_last_trading_day_of_week(day: date, calendar) -> bool:
    nxt = day + timedelta(days=1)
    while nxt.weekday() < 5:
        if calendar.is_trading_day(nxt):
            return False
        nxt += timedelta(days=1)
    return True


def weekly(ledger, days: List[date]) -> dict:
    rows: Dict[str, dict] = {}
    for d in days:
        for p in ledger.closed_positions(day=d):
            k = f"{p['book']}:{p['part']}"
            r = rows.setdefault(k, {"trades": 0, "wins": 0, "pnl": 0.0, "value": 0.0})
            r["trades"] += 1
            r["wins"] += (p["realized_pnl"] or 0) > 0
            r["pnl"] += p["realized_pnl"] or 0.0
            r["value"] += (p["entry_price"] or 0) * (p["quantity"] or 0)
    costs: Dict[str, float] = defaultdict(float)
    for d in days:
        for o in ledger.orders(day=d):
            if o["status"] == "FILLED":
                costs[o["book"]] += o["actual_cost"] or o["expected_cost"] or 0.0
    brakes = [b for d in days for b in ledger.brake_events(day=d)]
    series = ledger.benchmark_series()
    before = [v for k, v in series.items() if days and k < days[0].isoformat()]
    nifty = ([before[-1]] if before else []) + [series[d.isoformat()] for d in days if d.isoformat() in series]
    return {"from": days[0].isoformat() if days else "", "to": days[-1].isoformat() if days else "",
            "days": len(days), "parts": rows, "costs": dict(costs), "brakes": len(brakes),
            "nifty_pct": (nifty[-1] / nifty[0] - 1) * 100 if len(nifty) > 1 else None}


def render_weekly(w: dict, iso_week: str) -> str:
    L = [f"# Weekly report {iso_week}", "", f"{w['from']} to {w['to']}, {w['days']} trading days.", "",
         "| book: part | closed trades | win % | P&L | avg % a trade |", "|---|---|---|---|---|"]
    for k, r in sorted(w["parts"].items()):
        win = 100.0 * r["wins"] / r["trades"] if r["trades"] else 0.0
        avg = r["pnl"] / r["value"] * 100 if r["value"] else 0.0
        L.append(f"| {k} | {r['trades']} | {win:.0f} | {r['pnl']:+,.0f} | {avg:+.2f}% |")
    if not w["parts"]:
        L.append("| no closed trades | | | | |")
    L += ["", "Costs paid: " + (", ".join(f"{b} {c:,.0f}" for b, c in w["costs"].items()) or "none") + ".",
          f"Brake events: {w['brakes']}.",
          "Nifty 50 over the week: " + (f"{w['nifty_pct']:+.2f}%." if w["nifty_pct"] is not None else "not recorded."),
          ""]
    return "\n".join(L)


def write_weekly(ledger, day: date, calendar, folder: Path) -> Path:
    days = week_days(day, calendar)
    y, wk, _ = day.isocalendar()
    iso_week = f"{y}-W{wk:02d}"
    path = folder / f"weekly_{iso_week}.md"
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(render_weekly(weekly(ledger, days), iso_week), encoding="utf-8")
    return path
