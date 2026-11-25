"""What each monitor screen shows, built from the ledger. Plain data (no Streamlit), so the
screens stay thin and the numbers are tested on their own."""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta
from typing import Dict, List, Optional

from axon.clock import IST, MARKET_CLOSE, MARKET_OPEN, TradingCalendar
from axon.config import Settings
from axon.evaluation import pass_test
from axon.ledger import Ledger
from axon.models import Mode, Part
from axon.portfolio import by_part, holdings, summary
from axon.risk import RiskEngine
from axon.web import ui

CYCLES_PER_DAY = 75  # 09:15 to 15:30 in 5-minute cycles


def active_book(ledger: Ledger) -> str:
    books = [m.book for m in ledger.modes().values() if m is not Mode.OFF]
    return "live" if "live" in books else "paper"


def _today_start(now: datetime) -> datetime:
    return datetime.combine(now.astimezone(IST).date(), time(0, 0), IST)


# ---------------------------------------------------------------------- engine status
def engine(ledger: Ledger, calendar: TradingCalendar, now: datetime, cycle_minutes: int = 5) -> dict:
    alive = ledger.last_beat("alive")
    cycle = ledger.last_beat("cycle")
    running = bool(alive and now - alive < timedelta(minutes=2))
    in_session = calendar.in_session(now)
    if not calendar.is_trading_day(now.date()):
        market = f"market closed ({calendar.closed_reason(now.date())})"
    elif now.time() < MARKET_OPEN:
        market = "before the open"
    elif now.time() >= MARKET_CLOSE:
        market = "market closed"
    else:
        market = "market open"
    open_dt = datetime.combine(now.date(), MARKET_OPEN, IST)
    number = None
    if in_session:
        number = min(CYCLES_PER_DAY, int((now - open_dt).total_seconds() // (cycle_minutes * 60)) + 1)
    next_in = None
    if running and in_session and cycle:
        nxt = cycle + timedelta(minutes=cycle_minutes)
        next_in = max(0, int((nxt - now).total_seconds()))
    return {"running": running, "alive": alive, "cycle": cycle, "market": market, "in_session": in_session,
            "number": number, "next_in": next_in}


# ---------------------------------------------------------------------- mission control
def parts(ledger: Ledger, settings: Settings, book: str, now: datetime) -> List[dict]:
    modes = ledger.modes()
    rows = by_part(ledger, book, now, settings.capital_split)
    return [{"part": r["part"], "target_pct": r["target_pct"], "value": r["value"], "positions": r["positions"],
             "mode": modes[Part(r["part"])].value.upper()} for r in rows]


def today(ledger: Ledger, settings: Settings, book: str, now: datetime) -> dict:
    day = now.astimezone(IST).date()
    closed = [c for c in ledger.closed_positions(book) if (c["exit_ts"] or "")[:10] == day.isoformat()]
    realised = sum(c["realized_pnl"] or 0.0 for c in closed)
    held = holdings(ledger, book, now)
    filled = [o for o in ledger.orders(book, day=day) if o["status"] == "FILLED"]
    used = ledger.entries_today(book, Part.INTRADAY, day)
    return {
        "realised": round(realised, 2), "closed": len(closed),
        "open_pnl": round(sum(h["pnl"] for h in held), 2), "positions": len(held),
        "trades_left": max(0, settings.intraday.max_trades_per_day - used),
        "trades_limit": settings.intraday.max_trades_per_day,
        "costs_actual": round(sum(o["actual_cost"] or 0.0 for o in filled), 2),
        "costs_expected": round(sum(o["expected_cost"] or 0.0 for o in filled), 2),
        "orders": len(filled),
    }


def value_series(ledger: Ledger, book: str, now: datetime, days: int) -> List[dict]:
    """Value per unit through time (a point per cycle), for the brake-band chart."""
    since = now - timedelta(days=days)
    rows = ledger._q("SELECT ts, nav_per_unit FROM nav_history WHERE book=? AND ts>=? ORDER BY ts",
                     (book, since.isoformat()))
    return [{"ts": r["ts"], "value": float(r["nav_per_unit"])} for r in rows]


def _sub(h: dict) -> str:
    """A short line under the stock name: the part and, briefly, why it was bought."""
    why = (h.get("reason") or "").split(";")[0].split(",")[0].strip()
    if h["part"] == "core":
        role = why.replace("core:", "").replace("toward target", "").strip()
        return f"core · {role or 'long-term'} · {h['days_held']}d"
    why = why if len(why) <= 34 else why[:33].rstrip() + "…"
    return f"{h['part']} · {why}" if why else h["part"]


def positions(ledger: Ledger, book: str, now: datetime) -> List[dict]:
    rows = []
    for h in holdings(ledger, book, now):
        rows.append(dict(h, sub=_sub(h)))
    order = {"intraday": 0, "swing": 1, "core": 2}
    return sorted(rows, key=lambda r: (order.get(r["part"], 3), -r["value"]))


def feed(ledger: Ledger, book: str, now: datetime, limit: int = 12) -> List[dict]:
    """Today's cycle feed: cycles, orders, skipped entries and alerts, newest first."""
    start = _today_start(now)
    items: List[dict] = []
    for e in ledger.events("cycle", since=start):
        try:
            parts_ = json.loads(e["detail"])
        except ValueError:
            continue
        entries = sum(p.get("entries", 0) for p in parts_.values())
        exits = sum(p.get("exits", 0) for p in parts_.values())
        problems = [k for k, p in parts_.items() if not str(p.get("status", "")).startswith(("ok", "waiting"))]
        items.append({"ts": e["ts"], "title": "Cycle · " + ("all parts ok" if not problems else
                                                            "issue: " + ", ".join(problems)),
                      "sub": f"{entries} entries · {exits} exits", "colour": ui.FAINT if not problems else ui.BRAKE})
    for o in ledger.orders(book, day=now.astimezone(IST).date()):
        if o["status"] != "FILLED":
            items.append({"ts": o["ts"], "title": f"{o['side']} {o['symbol'].replace('-EQ', '')} not filled",
                          "sub": o["message"] or o["status"], "colour": ui.BRAKE})
            continue
        price = o["fill_price"] or o["reference_price"] or 0
        items.append({"ts": o["ts"], "title": f"{o['side']} {o['filled_quantity'] or o['quantity']} "
                                              f"{o['symbol'].replace('-EQ', '')} @ {price:,.2f}",
                      "sub": f"{o['part']} · {o['reason'] or ''} · cost {ui.inr(o['actual_cost'] or 0)}".strip(" ·"),
                      "colour": ui.PROFIT if o["side"] == "BUY" else ui.CORE})
    skips: Dict[str, List[str]] = {}
    for e in ledger.events("cost_test", since=start):
        skips.setdefault(e["ts"][:16], []).append(e["detail"].split(":")[0].replace("-EQ", ""))
    for ts, names in skips.items():
        items.append({"ts": ts, "title": f"Skipped {len(names)}: cost test",
                      "sub": ", ".join(names[:4]) + (" …" if len(names) > 4 else ""), "colour": ui.BRAKE})
    for a in ledger.alerts(60):
        if a["ts"] >= start.isoformat() and ("paused" in a["message"] or "error" in a["message"].lower()
                                             or "skipped" in a["message"]):
            items.append({"ts": a["ts"], "title": "Alert", "sub": a["message"], "colour": ui.LOSS})
    items.sort(key=lambda i: i["ts"], reverse=True)
    for i in items:
        i["time"] = i["ts"][11:16]
    return items[:limit]


def probation(ledger: Ledger, book: str) -> List[dict]:
    out = []
    for part in (Part.SWING, Part.INTRADAY):
        t = pass_test(ledger, part, book)
        out.append({"part": part.value, "trades": t.trades, "required": t.required, "avg_net": t.avg_net,
                    "passed": t.passed, "reason": t.reason})
    return out


def status_strip(ledger: Ledger, settings: Settings, calendar: TradingCalendar, now: datetime) -> List[tuple]:
    """(label, value, colour) for the strip under Mission control and the Safety tiles."""
    failed = ledger.data_checks(now.astimezone(IST).date())
    refused = sum(1 for d in failed if d["check_name"] in ("fetch", "scan"))
    other = len(failed) - refused
    try:
        asm = datetime.fromtimestamp(settings.surveillance_file.stat().st_mtime, IST)
        asm_text, asm_col = f"updated {asm:%d %b}", ui.PROFIT if now - asm < timedelta(days=7) else ui.BRAKE
    except OSError:
        asm_text, asm_col = "missing", ui.LOSS
    nxt = now.year + 1
    return [
        ("Live trading", "blocked · paper only" if not settings.static_ip else f"static IP {settings.static_ip}",
         ui.PROFIT),
        ("Algo ID", "set · tagged on orders" if settings.algo_id else "not set (paper)",
         ui.PROFIT if settings.algo_id else ui.MUTED),
        ("Order rate", "≤ 2/s hard limit", ui.PROFIT),
        ("Data today", "clean" if not failed else f"{other} issues · {refused} refused",
         ui.PROFIT if other == 0 else ui.BRAKE),
        ("ASM/GSM list", asm_text, asm_col),
        (f"Holidays {nxt}", "loaded" if calendar.has_year(nxt) else "missing",
         ui.PROFIT if calendar.has_year(nxt) else ui.BRAKE),
    ]


# ---------------------------------------------------------------------- safety
def safety(ledger: Ledger, settings: Settings, book: str, now: datetime) -> dict:
    risk = RiskEngine(settings, ledger)
    brakes = risk.current_brakes(book)
    s = summary(ledger, book, now)
    b = settings.brakes
    dd = s["drawdown_pct"]
    rungs = [
        (f"−{b.close_satellites_at:g}%", "Close swing + intraday, lock until review", ui.LOSS, False),
        (f"−{b.no_new_entries_at:g}%", "No new swing or intraday entries", ui.BRAKE, False),
        (f"−{b.halve_risk_at:g}%", "Halve risk per trade", ui.BRAKE, False),
        (f"−{dd:.1f}%", "You are here · " + ("all clear" if brakes.level == 0 else brakes.describe()),
         ui.PROFIT if brakes.level == 0 else ui.BRAKE, True),
        ("0%", "Peak", ui.FAINT, False),
    ]
    day = now.astimezone(IST).date()
    intraday_closed = sum(c["realized_pnl"] or 0.0 for c in ledger.closed_positions(book, Part.INTRADAY)
                          if (c["exit_ts"] or "")[:10] == day.isoformat())
    intraday_open = sum(h["pnl"] for h in holdings(ledger, book, now) if h["part"] == "intraday")
    limit = ledger.nav(book) * settings.intraday.daily_loss_stop_pct / 100
    loss = min(0.0, intraday_closed + intraday_open)
    return {
        "rungs": rungs, "drawdown": dd, "peak": ledger.book_state(book)["peak_nav_per_unit"],
        "kill": ledger.kill_switch(), "brakes": brakes.describe(), "level": brakes.level,
        "day_loss": round(loss, 2), "day_limit": round(limit, 2),
        "day_used_pct": round(-loss / limit * 100, 1) if limit else 0.0,
        "halted": ledger.is_halted(book, Part.INTRADAY, day),
    }
