"""What each monitor screen shows, built from the ledger. Plain data (no Streamlit), so the
screens stay thin and the numbers are tested on their own."""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta
from pathlib import Path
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
def last_alive(ledger: Ledger) -> Optional[datetime]:
    """The latest sign the trading process is running: its own 20-second 'process' beat (a thread
    of its own) or the scheduler's 'alive' beat between ticks, whichever is newer."""
    beats = [b for b in (ledger.last_beat("process"), ledger.last_beat("alive")) if b is not None]
    return max(beats) if beats else None


def engine(ledger: Ledger, calendar: TradingCalendar, now: datetime, cycle_minutes: int = 5) -> dict:
    alive = last_alive(ledger)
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
        # the tile: "2 of 3" with a limit, "7 taken" without one (0 = no limit)
        "trades_text": (f"{max(0, settings.intraday.max_trades_per_day - used)} of "
                        f"{settings.intraday.max_trades_per_day}" if settings.intraday.max_trades_per_day
                        else f"{used} taken"),
        "trades_label": "Intraday trades left" if settings.intraday.max_trades_per_day else "Intraday trades",
        "trades_note": "daily limit" if settings.intraday.max_trades_per_day else "no daily limit",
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
        if WAIVED in (e["detail"] or ""):
            continue  # the paper book took it anyway: it shows as a BUY, not a skip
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
                    "passed": t.passed, "reason": t.reason,
                    "net_pct": t.net_pct, "pf": t.profit_factor})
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
        feed_tile(ledger, settings, calendar, now),
        bar_check_tile(ledger),
        ("ASM/GSM list", asm_text, asm_col),
        (f"Holidays {nxt}", "loaded" if calendar.has_year(nxt) else "missing",
         ui.PROFIT if calendar.has_year(nxt) else ui.BRAKE),
    ]


FEED_STALE_MINUTES = 10  # the scheduler saves the feed state every 5-minute cycle


def feed_tile(ledger: Ledger, settings: Settings, calendar: TradingCalendar, now: datetime) -> tuple:
    """The live price feed, as the scheduler last saw it."""
    label = "Live price feed"
    if not settings.live_stream:
        return label, "off · history requests", ui.MUTED
    beat = ledger.beat_detail("feed")
    in_session = calendar.in_session(now)
    if beat is None or beat["ts"].astimezone(IST).date() != now.astimezone(IST).date():
        return label, ("not started today" if in_session else "starts 09:05"), ui.BRAKE if in_session else ui.MUTED
    try:
        st = json.loads(beat["detail"] or "{}")
    except ValueError:
        st = {}
    if st.get("off"):
        return label, "off after the close", ui.MUTED
    if in_session and now - beat["ts"] > timedelta(minutes=FEED_STALE_MINUTES):
        return label, f"no update since {beat['ts'].astimezone(IST):%H:%M}", ui.BRAKE
    if not st.get("up"):
        return label, "down · using history requests", ui.BRAKE
    extra = f" · {st['reconnects']} reconnects" if st.get("reconnects") else ""
    return label, f"up since {st.get('since', '?')} · bars from {st.get('complete_from', '?')}{extra}", ui.PROFIT


def bar_check_tile(ledger: Ledger) -> tuple:
    """The latest after-close comparison of feed bars with Angel One's candles."""
    label = "Feed bar check"
    rows = ledger.events("bar_audit")
    if not rows:
        return label, "first check today 15:35", ui.MUTED
    last = rows[-1]
    try:
        r = json.loads(last["detail"])
    except ValueError:
        return label, "unreadable", ui.BRAKE
    day = datetime.fromisoformat(last["ts"]).astimezone(IST)
    if not r.get("bars"):
        return label, f"{day:%d %b}: nothing compared", ui.BRAKE
    worst = max(r.get("close_diff_pct", 0), r.get("high_miss_pct", 0), r.get("low_miss_pct", 0))
    colour = ui.PROFIT if worst < 0.1 else ui.BRAKE
    opening = r.get("open_volume_ratio")
    return label, (f"{day:%d %b}: {r['bars']} bars · close ±{r['close_diff_pct']:.2f}% · "
                   f"high/low −{max(r['high_miss_pct'], r['low_miss_pct']):.2f}%"
                   + (f" · 09:15 volume ×{opening:.2f}" if opening is not None else "")), colour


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


# ---------------------------------------------------------------------- 02 morning brief
def _last_cycle(ledger: Ledger) -> Optional[dict]:
    rows = ledger._q("SELECT ts, detail FROM events WHERE kind='cycle' ORDER BY id DESC LIMIT 1")
    if not rows:
        return None
    try:
        return {"ts": rows[0]["ts"], "parts": json.loads(rows[0]["detail"])}
    except ValueError:
        return None


def intraday_rules(settings: Settings) -> dict:
    """The intraday strategy in force (AXON_INTRADAY_STRATEGY): its name, times and rule line."""
    if settings.intraday_strategy == "orb":
        o = settings.orb
        return {"name": "Opening-range breakout", "short": "opening-range breakout",
                "entry_start": "09:20", "entry_end": o.entry_end, "forced_exit": o.forced_exit,
                "rule": (f"top {o.top} stocks in play (opening volume ≥ {o.min_rvol:g}× their 14-day average); "
                         f"buy above the 09:15 candle's high; stop {o.stop_atr:g}× ATR; held to {o.forced_exit}")}
    i = settings.intraday
    return {"name": "VWAP momentum", "short": "VWAP rules", "entry_start": i.entry_start,
            "entry_end": i.entry_end, "forced_exit": i.forced_exit,
            "rule": f"above VWAP; stop {i.stop_atr:g}× ATR, target {i.target_atr:g}× ATR; closed by {i.forced_exit}"}


def day_plan(ledger: Ledger, settings: Settings, calendar: TradingCalendar, book: str, now: datetime) -> List[dict]:
    """Today's schedule and where the day is: done, now, next, later."""
    day = now.astimezone(IST).date()
    trading = calendar.is_trading_day(day)

    def decided(part: Part) -> bool:
        last = ledger.last_beat(f"decision:{part.value}:{book}")
        return bool(last and last.astimezone(IST).date() == day)

    i = intraday_rules(settings)
    steps = [
        ("08:30", "Axon starts and checks Angel One and the data", None),
        ("09:15", "Market opens; a cycle every 5 minutes", None),
        (i["entry_start"], f"Intraday entries open ({i['short']})", None),
        ("10:00", "Core decision: invest, hold or rebalance", Part.CORE),
        (i["entry_end"], "Intraday entries close", None),
        (i["forced_exit"], "Every intraday position is closed", None),
        ("15:15", "Swing decision on the near-close price", Part.SWING),
        ("15:30", "Market closes", None),
        ("15:35", "Daily report, Nifty close, broker logout", None),
    ]
    t = now.astimezone(IST).strftime("%H:%M")
    steps.sort(key=lambda x: x[0])  # the strategies' times differ (ORB closes at 15:15, with swing)
    out, next_marked = [], False
    for at, text, part in steps:
        if not trading:
            state = "closed"
        elif part is not None and decided(part):
            state = "done"
        elif at <= t and part is None:
            state = "done"
        elif at <= t:
            state = "pending"  # a decision whose time has come but is not recorded yet
        elif not next_marked:
            state, next_marked = "next", True
        else:
            state = "later"
        out.append({"time": at, "text": text, "state": state})
    return out


def brief(ledger: Ledger, settings: Settings, calendar: TradingCalendar, book: str, now: datetime) -> dict:
    eng = engine(ledger, calendar, now, settings.cycle_minutes)
    sf = safety(ledger, settings, book, now)
    day = now.astimezone(IST).date()
    trading = calendar.is_trading_day(day)
    last = _last_cycle(ledger)
    filters = {k: v.get("filter") for k, v in (last or {}).get("parts", {}).items() if v.get("filter")}
    kill = bool(sf["kill"].get("active"))
    clock_now = now.astimezone(IST).time()
    early, done = clock_now < time(8, 30), clock_now >= time(15, 50)  # Axon runs 08:30 to 15:50
    checks = [
        (trading, "Market day", "open today" if trading else (calendar.closed_reason(day) or "closed")),
        (eng["running"] or not trading or early or done, "Axon running",
         "running" if eng["running"] else "starts 08:30" if early else "finished for the day" if done
         else "not running"),
        (not kill, "Kill switch", "off" if not kill else "ON: no new entries"),
        (sf["level"] == 0, "Brakes", "none" if sf["level"] == 0 else sf["brakes"]),
        (not sf["halted"], "Intraday daily stop", "not hit" if not sf["halted"] else "hit today"),
        (calendar.has_year(day.year + 1) or day.month < 12, f"NSE holidays {day.year + 1}",
         "loaded" if calendar.has_year(day.year + 1) else "add in December"),
    ]
    ok = all(c[0] for c in checks)
    verdict = ("Market closed today." if not trading else "Green light." if ok
               else "Amber: check the items marked !")
    return {"verdict": verdict, "green": ok and trading, "checks": checks, "filters": filters,
            "plan": day_plan(ledger, settings, calendar, book, now), "modes": parts(ledger, settings, book, now)}


# ---------------------------------------------------------------------- 09 evening wrap
def wrap(ledger: Ledger, settings: Settings, book: str, now: datetime) -> dict:
    from axon.report import build_daily_report, render_markdown

    day = now.astimezone(IST).date()
    s = summary(ledger, book, now)
    t = today(ledger, settings, book, now)
    nifty = ledger.benchmark_series()
    days = sorted(nifty)
    nifty_day = None
    if len(days) >= 2 and days[-1] == day.isoformat():
        nifty_day = (nifty[days[-1]] / nifty[days[-2]] - 1) * 100
    held = holdings(ledger, book, now)
    movers = sorted(held, key=lambda h: h["pnl_pct"] or 0)
    report = build_daily_report(ledger, day, settings.monthly_income)
    fills = [o for o in ledger.orders(book, day=day) if o["status"] == "FILLED"]
    return {
        "day": day, "day_pnl": s["today_pnl"], "day_pct": s["today_pct"], "value": s["value"],
        "realised": t["realised"], "closed": t["closed"], "open_pnl": t["open_pnl"],
        "costs_actual": t["costs_actual"], "costs_expected": t["costs_expected"], "fills": fills,
        "nifty_day_pct": nifty_day, "best": movers[-1] if movers else None, "worst": movers[0] if movers else None,
        "markdown": render_markdown(report), "probation": probation(ledger, book),
    }


# ---------------------------------------------------------------------- 05 trade X-ray / W2 replay
def trade_list(ledger: Ledger, book: str, now: datetime, limit: int = 40) -> List[dict]:
    """Open positions first, then closed ones, newest first."""
    out = []
    for h in holdings(ledger, book, now):
        out.append({"id": h["id"], "label": f"{h['symbol']} · {h['part']} · open", "symbol": h["symbol"],
                    "pnl": h["pnl"], "open": True})
    for c in reversed(ledger.closed_positions(book)):
        if len(out) >= limit:
            break
        out.append({"id": c["id"], "label": f"{c['symbol'].replace('-EQ', '')} · {c['part']} · closed "
                                            f"{(c['exit_ts'] or '')[8:10]}/{(c['exit_ts'] or '')[5:7]}",
                    "symbol": c["symbol"].replace("-EQ", ""), "pnl": c["realized_pnl"] or 0.0, "open": False})
    return out


def xray(ledger: Ledger, position_id: int) -> Optional[dict]:
    rows = ledger._q("SELECT * FROM positions WHERE id=?", (position_id,))
    if not rows:
        return None
    p = dict(rows[0])
    meta = json.loads(p.get("meta") or "{}")
    orders_ = [dict(o) for o in ledger._q("SELECT * FROM orders WHERE position_id=? ORDER BY ts", (position_id,))]
    is_open = p["status"] == "open"
    qty = meta.get("original_quantity") or p["quantity"]
    last = p.get("last_price") or p["entry_price"]
    filled = [o for o in orders_ if o["status"] == "FILLED"]
    costs_exp = sum(o["expected_cost"] or 0.0 for o in filled)
    costs_act = sum(o["actual_cost"] or 0.0 for o in filled)
    if is_open:
        gross = (last - p["entry_price"]) * p["quantity"] + float(p.get("realized_partial") or 0)
        net = gross - costs_act
    else:
        net = p["realized_pnl"] or 0.0
        gross = net + costs_act
    tax = ledger.tax_for_position(position_id)
    since = datetime.fromisoformat(p["entry_ts"]) - timedelta(hours=1)
    marks = [m for m in ledger.mark_history(p["book"], since=since) if m["symbol"] == p["symbol"]]
    receipt_rows = [(f"{o['side'].title()} {o['filled_quantity'] or o['quantity']:,} @ "
                     f"{(o['fill_price'] or o['reference_price'] or 0):,.2f}",
                     f"{o['expected_cost'] or 0:,.2f}", f"{o['actual_cost'] or 0:,.2f}") for o in filled]
    return {
        "id": position_id, "symbol": p["symbol"].replace("-EQ", ""), "part": p["part"], "book": p["book"],
        "open": is_open, "quantity": qty, "entry_price": p["entry_price"], "entry_ts": p["entry_ts"],
        "exit_price": p["exit_price"], "exit_ts": p["exit_ts"], "exit_reason": p["exit_reason"] or "",
        "stop": p["stop"], "target": p["target"], "last": last, "why": meta.get("reason", ""),
        "sector": meta.get("sector", ""), "gross": round(gross, 2), "costs_expected": round(costs_exp, 2),
        "costs_actual": round(costs_act, 2), "tax": round(tax, 2), "net": round(net, 2),
        "kept": round(net - tax, 2), "receipt": receipt_rows, "marks": marks,
    }


# ---------------------------------------------------------------------- 07 modes and the go-live gate
def modes_gate(ledger: Ledger, settings: Settings, now: datetime) -> List[dict]:
    out = []
    modes = ledger.modes()
    brakes = RiskEngine(settings, ledger).current_brakes("paper")
    kill = bool(ledger.kill_switch().get("active"))
    for part in Part:
        first = ledger.first_activity("paper", part)
        days = (now.date() - first.astimezone(IST).date()).days if first else 0
        checks = [(days >= settings.paper_run_days, f"{settings.paper_run_days} days on paper",
                   f"{days} of {settings.paper_run_days}")]
        if part is not Part.CORE:
            t = pass_test(ledger, part, "paper")
            checks.append((t.passed, "Pass test: profit after costs and tax", f"{t.trades} of {t.required} trades"))
        checks += [(bool(settings.static_ip), "Static IP registered with Angel One",
                    "set" if settings.static_ip else "not set"),
                   (bool(settings.algo_id), "Algo ID on every order", "set" if settings.algo_id else "not set"),
                   (not kill, "Kill switch off", "off" if not kill else "ON"),
                   (brakes.level == 0, "No brake on the paper book", "clear" if brakes.level == 0 else "brake on")]
        out.append({"part": part.value, "mode": modes[part].value.upper(), "target_pct": settings.capital_split[part],
                    "checks": checks, "ready": all(c[0] for c in checks), "days": days})
    return out


# ---------------------------------------------------------------------- 08 alerts inbox
ALERT_KINDS = {"Trades": ("buy ", "sell ", "target hit", "stop-loss", "trail"),
               "Safety": ("brake", "kill", "halt", "loss limit", "daily stop", "paused", "stopped for the day"),
               "System": ()}


def alert_kind(message: str) -> str:
    m = message.lower()
    for kind, words in ALERT_KINDS.items():
        if any(m.startswith(w) or f" {w}" in m for w in words):
            return kind
    return "System"


def alerts(ledger: Ledger, kind: str = "All", limit: int = 100) -> List[dict]:
    colour = {"Trades": ui.PROFIT, "Safety": ui.LOSS, "System": ui.CORE}
    out = []
    for a in ledger.alerts(limit):
        k = alert_kind(a["message"])
        if kind != "All" and k != kind:
            continue
        ts = a["ts"]
        msg = a["message"]
        out.append({"ts": ts, "time": f"{ts[8:10]}/{ts[5:7]} {ts[11:16]}", "title": msg[:90],
                    "sub": (msg[90:] + " · " if len(msg) > 90 else "") + k, "colour": colour[k], "kind": k})
    return out


# ---------------------------------------------------------------------- 10 month-end income
def income(ledger: Ledger, settings: Settings, book: str, now: datetime) -> dict:
    import calendar as _cal

    from axon.income import month_end_income, savings_line
    from axon.ledger import START_NAV_PER_UNIT

    month = now.strftime("%Y-%m")
    dec = month_end_income(ledger, book, month)
    rows = ledger._q("SELECT substr(ts,1,10) AS d, nav_per_unit AS v, MAX(ts) FROM nav_history WHERE book=? "
                     "GROUP BY substr(ts,1,10) ORDER BY d", (book,))
    prev, by_day = START_NAV_PER_UNIT, {}
    for r in rows:
        v = float(r["v"])
        if r["d"].startswith(month):
            by_day[int(r["d"][8:10])] = (v / prev - 1) * 100
        prev = v
    lead = datetime(now.year, now.month, 1).weekday()  # Monday first
    n = _cal.monthrange(now.year, now.month)[1]
    grid = [("", None)] * lead + [(str(i), by_day.get(i)) for i in range(1, n + 1)]
    payouts = ledger._q("SELECT ts, amount, note FROM cash_flows WHERE book=? AND kind='payout' ORDER BY ts DESC",
                        (book,))
    return {"month": month, "month_name": now.strftime("%B %Y"), "net": round(dec.net_profit, 2),
            "payout": dec.payout, "reinvest": dec.reinvest, "reason": dec.reason,
            "savings": savings_line(ledger, settings.monthly_income, month), "grid": grid,
            "trading_days": len(by_day), "up_days": sum(1 for v in by_day.values() if v > 0),
            "payouts": [dict(p) for p in payouts]}


# ---------------------------------------------------------------------- 12 the agents
AGENT_COLOUR = {"supervisor": ui.SWING, "data": ui.CORE, "research": ui.SWING, "trading": ui.PROFIT,
                "risk": ui.BRAKE, "compliance": ui.BRAKE, "analytics": ui.CORE, "learning": ui.SWING,
                "peer_review": ui.PROFIT, "events": ui.CORE}
DECISION_COLOUR = {"approve": ui.PROFIT, "reduce": ui.BRAKE, "block": ui.LOSS, "no answer": ui.LOSS}


def agents(ledger: Ledger, now: datetime, agent: str = "All", limit: int = 120) -> dict:
    """The Agents page: each agent's state, today's work, the order approval trail and the board."""
    from axon.agents import AGENTS, DOWN_AFTER

    day0 = now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    today = ledger.messages(since=day0, limit=20000)
    alive = last_alive(ledger)
    running = alive is not None and (now - alive).total_seconds() < 600
    sent: Dict[str, Dict[str, int]] = {}
    for m in today:
        c = sent.setdefault(m["sender"], {})
        c[m["kind"]] = c.get(m["kind"], 0) + 1
        if m["kind"].endswith(".verdict"):
            d = m["body"].get("decision", "")
            c[f"v:{d}"] = c.get(f"v:{d}", 0) + 1
    cards = []
    for name, title, job in AGENTS:
        beat = ledger.beat_detail(f"agent:{name}")
        snap: dict = {}
        if beat:
            try:
                snap = json.loads(beat["detail"] or "{}")
            except ValueError:
                snap = {}
        age = (now - beat["ts"]).total_seconds() if beat else None
        if beat is None:
            state, colour, line = "not started", ui.MUTED, "starts with Axon's next run"
        elif not running:
            state, colour, line = "off", ui.MUTED, f"Axon not running (last heard {beat['ts']:%d %b %H:%M})"
        elif name != "supervisor" and snap.get("threaded") and age is not None and age > DOWN_AFTER:
            state, colour, line = "down", ui.LOSS, f"not heard from for {age / 60:.0f} min"
        elif snap.get("state") == "working":
            since = (snap.get("since") or "")[11:16]
            state, colour, line = "working", ui.PROFIT, f"{snap.get('task', '')} since {since}"
        else:
            state, colour = "idle", ui.CORE
            line = f"last job: {snap.get('last_done') or 'none yet'}"
        c = sent.get(name, {})
        counts = [("jobs done today", str(c.get("done", 0)))]
        if c.get("error"):
            counts.append(("jobs failed today", str(c["error"])))
        if name in ("risk", "compliance"):
            counts.append(("orders approved", str(c.get("v:approve", 0))))
            if name == "risk":
                counts.append(("orders reduced", str(c.get("v:reduce", 0))))
            counts.append(("orders blocked", str(c.get("v:block", 0) + c.get("v:no answer", 0))))
        if name == "trading":
            counts.append(("orders proposed", str(c.get("order.proposed", 0))))
        if name == "peer_review":
            counts.append(("reviews written", str(c.get("review", 0))))
            counts.append(("findings for Learning", str(c.get("finding", 0))))
        if c.get("alarm"):
            counts.append(("alarms raised", str(c["alarm"])))
        if snap.get("restarts"):
            counts.append(("restarts", str(snap["restarts"])))
        cards.append({"name": name, "title": title, "job": job, "state": state, "colour": colour, "line": line,
                      "last": f"{beat['ts'].astimezone(IST):%H:%M}" if beat else "–",
                      "latest": snap.get("last_done") or snap.get("task") or "",
                      "heard": f"{age:.0f} s ago" if age is not None and age < 120 else
                               (f"{age / 60:.0f} min ago" if age is not None else "never"),
                      "counts": counts, "last_error": snap.get("last_error", ""), "accent": AGENT_COLOUR[name]})
    # the order approval trail: proposal -> Risk -> Compliance -> broker
    by_ref: Dict[int, dict] = {}
    for m in reversed(today):
        if m["kind"] == "order.proposed":
            by_ref[m["id"]] = {"time": m["ts"][11:16], "order": m["subject"], "part": m["body"].get("part", ""),
                               "risk": "", "compliance": "", "outcome": "", "why": ""}
        elif m["ref"] in by_ref:
            row = by_ref[m["ref"]]
            if m["kind"] in ("risk.verdict", "compliance.verdict"):
                who = m["kind"].split(".")[0]
                row[who] = m["body"].get("decision", "")
                if row[who] in ("block", "reduce", "no answer"):
                    row["why"] = m["body"].get("reason", "")
            elif m["kind"] == "order.sent":
                row["outcome"] = m["subject"]
    trail = list(reversed(list(by_ref.values())))[:40]
    for r in trail:
        if not r["outcome"]:
            r["outcome"] = "not sent" if "block" in (r["risk"], r["compliance"]) or "no answer" in (
                r["risk"], r["compliance"]) else "pending"
    board = []
    for m in ledger.messages(agent=None if agent == "All" else
                                {t.lower(): n for n, t, _ in AGENTS}.get(agent.lower(), agent.lower()), limit=limit):
        to = f" → {m['recipient']}" if m["recipient"] else ""
        body = m["body"]
        detail = body.get("reason") or body.get("result") or body.get("error") or body.get("label") or ""
        board.append({"time": f"{m['ts'][8:10]}/{m['ts'][5:7]} {m['ts'][11:19]}",
                      "title": f"{m['sender']}{to} · {m['kind']} · {m['subject']}"[:140],
                      "sub": str(detail)[:200],
                      "colour": ui.LOSS if m["kind"] in ("alarm", "error", "data.bad") else
                                AGENT_COLOUR.get(m["sender"], ui.MUTED)})
    gate = ledger.gate_runs(limit=1) if hasattr(ledger, "gate_runs") else []
    gate_line = ("no release-gate run yet: LIVE orders are blocked until the tests pass" if not gate else
                 f"code {gate[0]['fingerprint']}: tests {'passed' if gate[0]['passed'] else 'FAILED'} "
                 f"{gate[0]['ts'][:16].replace('T', ' ')} ({gate[0]['detail'][:90]})")
    register = ledger.strategies() if hasattr(ledger, "strategies") else []
    try:  # the charter's proposals and the owner's decisions (axon/proposals.py), read-only here
        from axon.proposals import decided, open_proposals

        proposals = [{"id": m["id"], "what": m["subject"], "why": m["body"].get("why", ""), "ts": m["ts"][:10]}
                     for m in open_proposals(ledger)]
        decisions = [{"what": d["proposal"], "decision": d["body"].get("decision", ""), "ts": d["ts"][:10]}
                     for d in decided(ledger, limit=20)]
    except Exception:  # noqa: BLE001 - the page must still show
        proposals, decisions = [], []
    return {"cards": cards, "trail": trail, "board": board, "running": running,
            "messages_today": len(today), "gate": gate_line, "register": register,
            "proposals": proposals, "decisions": decisions}


# ---------------------------------------------------------------------- v2: buys and sells first
PERIODS = {"Today": 0, "Week": 7, "Month": 31, "All": None}


def _clean(symbol: str) -> str:
    return (symbol or "").replace("-EQ", "")


def last_session_day(ledger: Ledger, book: str, now: datetime):
    """Today if Axon traded today, else the last day it did (before the open the Home screen
    shows yesterday's buys and sells instead of an empty table)."""
    today_ = now.astimezone(IST).date()
    rows = ledger._q("SELECT substr(ts,1,10) AS d FROM orders WHERE book=? AND status='FILLED' "
                     "AND substr(ts,1,10)<=? ORDER BY ts DESC LIMIT 1", (book, today_.isoformat()))
    if not rows:
        return today_
    return datetime.fromisoformat(rows[0]["d"]).date()


def day_trades(ledger: Ledger, book: str, now: datetime, period: str = "Today", side: str = "All",
               part: str = "All", symbol: Optional[str] = None, day=None, limit: int = 400) -> List[dict]:
    """Filled orders as rows for the buys-and-sells table, newest first.

    Result: a SELL that closed its position shows the position's net P&L after costs; an
    earlier partial SELL shows that sale's gross. A BUY shows the open P&L while held, else
    when it was sold."""
    day = day or now.astimezone(IST).date()
    sql, args = "SELECT * FROM orders WHERE book=? AND status='FILLED'", [book]
    days = PERIODS.get(period, 0)
    if days == 0:
        sql += " AND substr(ts,1,10)=?"
        args.append(day.isoformat())
    elif days:
        sql += " AND substr(ts,1,10)>=?"
        args.append((day - timedelta(days=days)).isoformat())
    if side in ("BUY", "SELL"):
        sql += " AND side=?"
        args.append(side)
    if part in ("core", "swing", "intraday"):
        sql += " AND part=?"
        args.append(part)
    if symbol:
        sql += " AND symbol=?"
        args.append(full_symbol(symbol))
    orders_ = [dict(o) for o in ledger._q(sql + " ORDER BY ts DESC, id DESC LIMIT ?", tuple(args + [limit]))]
    pids = sorted({o["position_id"] for o in orders_ if o["position_id"]})
    pos: Dict[int, dict] = {}
    last_sell: Dict[int, int] = {}
    if pids:
        marks = ",".join("?" * len(pids))
        pos = {p["id"]: dict(p) for p in ledger._q(f"SELECT * FROM positions WHERE id IN ({marks})", tuple(pids))}
        for r in ledger._q(f"SELECT position_id, MAX(id) AS last FROM orders WHERE side='SELL' AND status='FILLED' "
                           f"AND position_id IN ({marks}) GROUP BY position_id", tuple(pids)):
            last_sell[r["position_id"]] = r["last"]
    out = []
    for o in orders_:
        qty = o["filled_quantity"] or o["quantity"]
        price = o["fill_price"] or o["reference_price"] or 0.0
        p = pos.get(o["position_id"]) or {}
        is_open = p.get("status") == "open"
        if o["side"] == "SELL":
            if p and not is_open and last_sell.get(p["id"]) == o["id"]:
                net = float(p.get("realized_pnl") or 0.0)
                result, colour, pnl_ = f"{ui.inr(net, sign=True)} net", ui.tone(net), net
            elif p:
                gross = (price - p["entry_price"]) * qty
                result, colour, pnl_ = f"Partial · {ui.inr(gross, sign=True)}", ui.tone(gross), gross
            else:
                result, colour, pnl_ = "Sold", ui.MUTED, None
        else:
            if is_open:
                ltp = p.get("last_price") or p["entry_price"]
                pnl = (ltp - p["entry_price"]) * p["quantity"]
                result, colour, pnl_ = f"Open · {ui.inr(pnl, sign=True)}", ui.tone(pnl), pnl
            elif p:
                ex = p.get("exit_ts") or ""
                same = ex[:10] == o["ts"][:10]
                result = f"Sold {ex[11:16]}" if same else f"Sold {ex[8:10]}/{ex[5:7]}"
                colour, pnl_ = ui.MUTED, None
            else:
                result, colour, pnl_ = "", ui.MUTED, None
        if o["part"] == "core" and o["side"] == "BUY" and "rebalanc" in (o["reason"] or "").lower():
            result, colour = "Rebalance", ui.MUTED
        ts = o["ts"]
        out.append({
            "order_id": o["id"], "position_id": o["position_id"], "ts": ts, "time": ts[11:16],
            "date": ts[:10], "when": ts[11:16] if ts[:10] == day.isoformat() else f"{ts[8:10]}/{ts[5:7]} {ts[11:16]}",
            "side": o["side"], "symbol": _clean(o["symbol"]), "part": o["part"], "qty": f"{qty:,}",
            "quantity": qty, "price": ui.inr(price, 2), "price_value": price, "value": ui.inr(qty * price),
            "amount": qty * price, "reason": (o["reason"] or "").split(";")[0][:60], "result": result,
            "result_colour": colour, "open": is_open, "pnl": pnl_, "cost": float(o["actual_cost"] or 0.0),
            "Part": (o["part"] or "").title(),
        })
    return out


def trade_summary(rows: List[dict]) -> dict:
    buys = [r for r in rows if r["side"] == "BUY"]
    sells = [r for r in rows if r["side"] == "SELL"]
    closed = [r for r in sells if r["result"].endswith(" net")]
    return {"buys": len(buys), "sells": len(sells), "bought": sum(r["amount"] for r in buys),
            "sold": sum(r["amount"] for r in sells), "closed": len(closed),
            "stocks": len({r["symbol"] for r in rows}),
            "realised": round(sum(r["pnl"] for r in closed), 2), "costs": round(sum(r["cost"] for r in rows), 2),
            "won": sum(1 for r in closed if r["pnl"] > 0)}


def trade_detail(ledger: Ledger, position_id: int, now: datetime) -> Optional[dict]:
    """One trade: the X-ray plus its orders and the Risk and Compliance verdicts on the buy."""
    x = xray(ledger, position_id)
    if x is None:
        return None
    rows = [dict(o) for o in ledger._q("SELECT * FROM orders WHERE position_id=? ORDER BY ts, id", (position_id,))]
    filled = [o for o in rows if o["status"] == "FILLED"]
    steps = []
    for o in filled:
        q = o["filled_quantity"] or o["quantity"]
        px = o["fill_price"] or o["reference_price"] or 0.0
        steps.append({"side": o["side"], "time": f"{o['ts'][8:10]}/{o['ts'][5:7]} {o['ts'][11:16]}",
                      "text": f"{q:,} @ {px:,.2f}", "reason": o["reason"] or "", "value": ui.inr(q * px)})
    verdicts = []
    proposal = next((o["proposal_id"] for o in filled if o["side"] == "BUY" and o.get("proposal_id")), None)
    if proposal and hasattr(ledger, "messages"):
        for m in reversed(ledger.messages(ref=proposal, limit=50)):
            if m["kind"] in ("risk.verdict", "compliance.verdict"):
                d = m["body"].get("decision", "")
                verdicts.append({"who": m["kind"].split(".")[0].title(), "decision": d,
                                 "reason": m["body"].get("reason", ""), "time": m["ts"][11:19],
                                 "colour": DECISION_COLOUR.get(d, ui.MUTED)})
    held_days = None
    try:
        end = datetime.fromisoformat(x["exit_ts"]) if x["exit_ts"] else now
        held_days = (end.date() - datetime.fromisoformat(x["entry_ts"]).date()).days
    except (TypeError, ValueError):
        pass
    return dict(x, steps=steps, verdicts=verdicts, proposal_id=proposal, held_days=held_days)


def stock(ledger: Ledger, book: str, symbol: str, now: datetime, days: int = 31) -> dict:
    """One stock: its recorded prices with Axon's buys and sells on them, what is held and
    what earlier trades in it made."""
    full = full_symbol(symbol)
    sym = full.removesuffix("-EQ")
    since = now - timedelta(days=days)
    marks = [m for m in ledger._q("SELECT ts, price FROM marks WHERE book=? AND symbol=? AND ts>=? ORDER BY ts",
                                  (book, full, since.isoformat()))]
    marks = [{"ts": m["ts"], "price": float(m["price"])} for m in marks]
    rows = day_trades(ledger, book, now, period="All", symbol=full)
    points = [{"ts": r["ts"], "price": r["price_value"], "side": r["side"],
               "label": "B" if r["side"] == "BUY" else "S", "text": f"{r['side']} {r['qty']} @ {r['price']}"}
              for r in rows if r["ts"] >= since.isoformat()]
    held = [h for h in holdings(ledger, book, now) if h["symbol"] == sym]
    closed = [c for c in ledger.closed_positions(book) if c["symbol"] == full]
    realised = sum(c["realized_pnl"] or 0.0 for c in closed)
    wins = sum(1 for c in closed if (c["realized_pnl"] or 0) > 0)
    last = (held[0]["ltp"] if held else marks[-1]["price"] if marks else
            (rows[0]["price_value"] if rows else None))
    first = marks[0]["price"] if marks else None
    return {"symbol": sym, "marks": marks, "points": points, "rows": rows, "held": held,
            "closed": len(closed), "wins": wins, "realised": round(realised, 2), "last": last,
            "change_pct": ((last / first - 1) * 100) if last and first else None,
            "open_pnl": round(sum(h["pnl"] for h in held), 2)}


def risk_now(ledger: Ledger, settings: Settings, book: str, now: datetime) -> dict:
    """What could go wrong from here: the loss if every stop is hit, the day's loss stop, and
    the largest position."""
    held = holdings(ledger, book, now)
    value = summary(ledger, book, now)["value"] or 1.0
    at_stops = sum(min(0.0, (h["stop"] - h["ltp"]) * h["quantity"]) for h in held if h["stop"])
    no_stop = sum(h["value"] for h in held if not h["stop"])
    big = max(held, key=lambda h: h["value"]) if held else None
    sf = safety(ledger, settings, book, now)
    return {"at_stops": round(at_stops, 2), "at_stops_pct": at_stops / value * 100, "no_stop_value": round(no_stop, 2),
            "largest": big["symbol"] if big else None, "largest_pct": (big["value"] / value * 100) if big else 0.0,
            "day_loss": sf["day_loss"], "day_limit": sf["day_limit"], "day_used_pct": sf["day_used_pct"],
            "positions": len(held)}


def rules_today(ledger: Ledger, settings: Settings, calendar: TradingCalendar, book: str, now: datetime) -> List[tuple]:
    """(rule, detail, tag word, tag kind) for the Safety screen's 'Rules today' list (Figma W05).
    Tag kinds: ok (green), on (brand), warn (amber), bad (red), mute."""
    sf = safety(ledger, settings, book, now)
    day = now.astimezone(IST).date()
    kill = bool(sf["kill"].get("active"))
    b = settings.brakes
    out = [("Kill switch", "/kill and /resume in Telegram", "ON" if kill else "OFF", "bad" if kill else "ok"),
           ("Daily loss stop", f"−{settings.intraday.daily_loss_stop_pct:g}% of the book a day · "
                               f"{ui.inr(sf['day_loss'])} of −{ui.inr(sf['day_limit'])}",
            "HIT" if sf["halted"] else "OK", "bad" if sf["halted"] else "ok")]
    lock = settings.intraday.daily_profit_lock_pct
    if lock:
        out.append(("Daily profit lock", f"{lock:g}% of each part's money", "OK", "ok"))
    out.append(("Drawdown brake", f"−{sf['drawdown']:.1f}% now · first at −{b.halve_risk_at:g}%",
                "OK" if sf["level"] == 0 else "ON", "ok" if sf["level"] == 0 else "warn"))
    has_events = settings.events_file.exists()
    out.append(("Results-day gate", "no new entries on known results and events" if has_events
                else "events file missing", "ON" if has_events else "WARN", "on" if has_events else "warn"))
    gate = ledger.gate_runs(limit=1) if hasattr(ledger, "gate_runs") else []
    if gate:
        g = gate[0]
        out.append(("Release gate", f"tests {'passed' if g['passed'] else 'failed'} {g['ts'][5:16].replace('T', ' ')}",
                    "OK" if g["passed"] else "WARN", "ok" if g["passed"] else "warn"))
    else:
        out.append(("Release gate", "no run yet · blocks LIVE only", "WAIT", "mute"))
    _, feed_text, feed_colour = feed_tile(ledger, settings, calendar, now)
    out.append(("Price feed", feed_text, "OK" if feed_colour == ui.PROFIT else "WARN" if feed_colour == ui.BRAKE
                else "OFF", "ok" if feed_colour == ui.PROFIT else "warn" if feed_colour == ui.BRAKE else "mute"))
    out.append(("Every order checked", "Risk and Compliance approve each order first", "ON", "on"))
    out.append(("Market day", calendar.closed_reason(day) or "NSE open today",
                "OPEN" if calendar.is_trading_day(day) else "CLOSED", "ok" if calendar.is_trading_day(day) else "mute"))
    out.append(("LIVE trading", "paper only until you confirm", "LOCKED", "on"))
    return out


def exit_rule(settings: Settings, part: str) -> str:
    """How a position of this part is sold, in one line (the detail panel's Exit plan)."""
    if part == "intraday":
        r = intraday_rules(settings)
        if r["name"] == "VWAP momentum":
            return f"Sells on the first 5-minute close below VWAP, or at {settings.intraday.forced_exit}."
        return f"Sells at its stop or target, or at {settings.intraday.forced_exit}."
    if part == "swing":
        return "Sells half at the target and trails the rest; the stop moves up, never down."
    return "Long-term: sold only when the core rebalances."


def universe_rank(settings: Settings, symbol: str) -> Optional[int]:
    """The stock's place in the intraday list (1 = most traded), or None."""
    from axon.config import DATA_DIR

    path = settings.intraday_universe_file or (DATA_DIR / "intraday_universe.csv")
    try:
        rows = [ln.split(",")[0] for ln in path.read_text(encoding="utf-8").splitlines()
                if ln and not ln.startswith("#")][1:]
    except OSError:
        return None
    full = full_symbol(symbol)
    return rows.index(full) + 1 if full in rows else None


def universe_symbols(settings: Settings) -> List[str]:
    from axon.config import DATA_DIR

    path = settings.intraday_universe_file or (DATA_DIR / "intraday_universe.csv")
    try:
        return [_clean(ln.split(",")[0]) for ln in path.read_text(encoding="utf-8").splitlines()
                if ln and not ln.startswith("#")][1:]
    except OSError:
        return []


def next_up(ledger: Ledger, settings: Settings, calendar: TradingCalendar, book: str, now: datetime,
            n: int = 3) -> List[tuple]:
    plan = day_plan(ledger, settings, calendar, book, now)
    return [(p["time"], p["text"]) for p in plan if p["state"] in ("next", "later", "pending")][:n]


def agents_summary(ledger: Ledger, now: datetime) -> dict:
    """How many of the agents were heard from in the last two minutes (cheap: beats only)."""
    from axon.agents import AGENTS

    alive = last_alive(ledger)
    running = alive is not None and (now - alive).total_seconds() < 600
    up = 0
    for name, _, _ in AGENTS:
        beat = ledger.last_beat(f"agent:{name}")
        if running and beat is not None and (now - beat).total_seconds() < 180:
            up += 1
    day0 = now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    jobs = proposed = passed = 0
    if hasattr(ledger, "messages"):
        verdicts: Dict[int, set] = {}
        for m in ledger.messages(since=day0, limit=20000):
            if m["kind"] == "done":
                jobs += 1
            elif m["kind"] == "order.proposed":
                proposed += 1
            elif m["kind"] in ("risk.verdict", "compliance.verdict") and m["body"].get("decision") == "approve":
                verdicts.setdefault(m["ref"], set()).add(m["kind"])
        passed = sum(1 for v in verdicts.values() if len(v) == 2)
    return {"total": len(AGENTS), "up": up, "running": running, "jobs": jobs, "proposed": proposed,
            "passed": passed, "stuck": (len(AGENTS) - up) if running else 0}


# ---------------------------------------------------------------------------------- candles
CANDLE_RANGES = {  # range -> (interval label, minutes per candle or "D"/"W", trading days back)
    "1D": ("5 min", 5, 1), "1W": ("30 min", 30, 5), "1M": ("Daily", "D", 22),
    "6M": ("Daily", "D", 126), "1Y": ("Weekly", "W", 252),
}


def full_symbol(symbol: str) -> str:
    """'RELIANCE' -> 'RELIANCE-EQ'; REITs (-RR) and InvITs (-IV) keep their own ending."""
    s = (symbol or "").upper()
    return s if s.endswith(("-EQ", "-RR", "-IV")) else s + "-EQ"


def _universe_file(settings: Settings) -> Path:
    """The intraday list: the configured file, else data/intraday_universe.csv (where the
    nightly build writes it), else the packaged copy."""
    from axon.config import DATA_DIR

    for p in (settings.intraday_universe_file, Path("data/intraday_universe.csv"),
              DATA_DIR / "intraday_universe.csv"):
        if p and Path(p).exists():
            return Path(p)
    return DATA_DIR / "intraday_universe.csv"


def _journal_bars(settings: Settings, symbol: str, day) -> List[dict]:
    """Today's live-feed 5-minute bars for one stock, read straight from the saved file
    (read-only: the trading loop's journal also prunes old files, the monitor never does)."""
    path = _universe_file(settings)
    full = full_symbol(symbol)
    token = None
    try:
        for ln in path.read_text(encoding="utf-8").splitlines():
            parts = ln.split(",")
            if parts and parts[0] == full and len(parts) > 1:
                token = parts[1]
                break
    except OSError:
        return []
    f = Path(settings.feed_bars_dir) / f"{day:%Y-%m-%d}.jsonl"
    if not token or not f.exists():
        return []
    bars: Dict[str, dict] = {}
    try:
        lines = f.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for ln in lines:
        if f'"{token}"' not in ln:  # cheap pre-filter; the parsed key decides
            continue
        try:
            row = json.loads(ln)
            if str(row["k"]) != token:
                continue
            for b in row["b"]:
                h, m = b[0].split(":")
                ts = datetime.combine(day, time(int(h), int(m)), IST)
                bars[b[0]] = {"t": ts, "o": float(b[1]), "h": float(b[2]), "l": float(b[3]),
                              "c": float(b[4]), "v": float(b[5])}
        except (ValueError, KeyError, IndexError, TypeError):
            continue  # a line cut short by a power loss
    return [bars[k] for k in sorted(bars)]


def _group(bars: List[dict], key) -> List[dict]:
    out: List[dict] = []
    last = object()
    for b in bars:
        k = key(b["t"])
        if out and k == last:
            o = out[-1]
            o["h"], o["l"], o["c"], o["v"] = max(o["h"], b["h"]), min(o["l"], b["l"]), b["c"], o["v"] + b["v"]
        else:
            out.append(dict(b))
            last = k
    return out


def candles(settings: Settings, symbol: str, rng: str, now: datetime) -> dict:
    """OHLC candles for the stock chart, as broker apps show them.
    Source: the 5-minute price history (data/intraday.sqlite3, 2020 on, the top-1000 list) plus
    today's live-feed bars (data/feed_bars). 1D = 5-minute candles, 1W = 30-minute, 1M/6M =
    daily, 1Y = weekly. Returns {"bars": [{t,o,h,l,c,v}], "interval": label, "prev_close": float|None}."""
    import sqlite3

    from axon import intraday_history

    label, step, back = CANDLE_RANGES.get(rng, CANDLE_RANGES["1M"])
    full = full_symbol(symbol)
    today = now.astimezone(IST).date()
    rows: List[dict] = []
    path = intraday_history.default_path()
    if path.exists():
        try:
            con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=5)
            try:
                days = [r[0] for r in con.execute(
                    "SELECT DISTINCT day FROM bars WHERE symbol=? AND day<? ORDER BY day DESC LIMIT ?",
                    (full, today.isoformat(), back + 1))]
                if days:
                    for d, mi, o, h, lo, c, v in con.execute(
                            "SELECT day, minute, open, high, low, close, volume FROM bars WHERE symbol=? "
                            "AND day>=? AND day<? ORDER BY day, minute", (full, days[-1], today.isoformat())):
                        dd = datetime.fromisoformat(d).date()
                        rows.append({"t": datetime.combine(dd, time(mi // 60, mi % 60), IST),
                                     "o": o, "h": h, "l": lo, "c": c, "v": v})
            finally:
                con.close()
        except sqlite3.Error:
            rows = []
    live = _journal_bars(settings, symbol, today)
    rows += live
    if not rows:
        return {"bars": [], "interval": label, "prev_close": None}
    by_day: Dict[object, List[dict]] = {}
    for b in rows:
        by_day.setdefault(b["t"].date(), []).append(b)
    order = sorted(by_day)
    shown = order[-back:]
    prev_close = by_day[order[-back - 1]][-1]["c"] if len(order) > back else None
    bars = [b for d in shown for b in by_day[d]]
    if step == "D":
        bars = _group(bars, lambda t: t.date())
    elif step == "W":
        bars = _group(bars, lambda t: t.isocalendar()[:2])
    elif step != 5:
        bars = _group(bars, lambda t: (t.date(), (t.hour * 60 + t.minute - 555) // step))
    return {"bars": bars, "interval": label, "prev_close": prev_close, "live": bool(live)}


# ---------------------------------------------------------------------- v3 (Figma "Axon v3", 23 Dec 2026)
def round_trips(ledger: Ledger, book: str, now: datetime, period: str = "Today", day=None,
                forced_exit: str = "") -> List[dict]:
    """Each row is one trade: the buy and its sell together (Figma C02 / WB02). A position is in
    the period when it was bought or sold in it, or is still open and was bought in it."""
    day = day or now.astimezone(IST).date()
    days = PERIODS.get(period, 0)
    since = day.isoformat() if days == 0 else ((day - timedelta(days=days)).isoformat() if days else "0000")
    until = day.isoformat()
    rows = ledger._q("SELECT * FROM positions WHERE book=? AND ((substr(entry_ts,1,10)>=? AND substr(entry_ts,1,10)<=?) "
                     "OR (substr(COALESCE(exit_ts,''),1,10)>=? AND substr(COALESCE(exit_ts,''),1,10)<=?)) "
                     "ORDER BY entry_ts DESC, id DESC", (book, since, until, since, until))
    out = []
    for p in rows:
        p = dict(p)
        costs = ledger._q("SELECT COALESCE(SUM(actual_cost),0) AS c FROM orders WHERE position_id=? AND status='FILLED'",
                          (p["id"],))[0]["c"] or 0.0
        entry, ex = p["entry_ts"] or "", p.get("exit_ts") or ""
        is_open = p["status"] == "open"

        def hm(ts: str) -> str:
            return ts[11:16] if ts[:10] == day.isoformat() else f"{int(ts[8:10])} {datetime.fromisoformat(ts[:10]):%b}"

        if is_open:
            ltp = p.get("last_price") or p["entry_price"]
            result = (ltp - p["entry_price"]) * p["quantity"]
            tail = ("open (sells by " + forced_exit + ")") if p["part"] == "intraday" and forced_exit else "open"
            when = f"{hm(entry)} → {tail}"
        else:
            result = float(p.get("realized_pnl") or 0.0)
            when = f"{hm(entry)} → {hm(ex)}"
        try:
            meta = json.loads(p.get("meta") or "{}")
        except ValueError:
            meta = {}
        qty = meta.get("original_quantity") or p["quantity"]
        out.append({"id": p["id"], "symbol": _clean(p["symbol"]), "part": p["part"],
                    "Part": "Long-term" if p["part"] == "core" else p["part"].title(), "when": when,
                    "shares": qty, "costs": round(costs, 2), "result": round(result, 2), "open": is_open,
                    "entry_ts": entry, "exit_ts": ex, "entry_price": p["entry_price"],
                    "exit_price": p.get("exit_price"), "exit_reason": p.get("exit_reason") or ""})
    return out


WAIVED = "cost test off, trade taken"  # engine.py logs this when paper takes a trade that fails the test


def skipped_signals(ledger: Ledger, now: datetime, period: str = "Today", day=None, limit: int = 200) -> List[dict]:
    """Signals Axon did not trade because the round trip would cost too much (the cost test).
    The lab book still takes them, so Strategies can show what they would have made."""
    day = day or now.astimezone(IST).date()
    days = PERIODS.get(period, 0)
    since = day.isoformat() if days == 0 else ((day - timedelta(days=days)).isoformat() if days else "0000")
    out = []
    for e in reversed(ledger.events("cost_test")):
        d = e["ts"][:10]
        if d > day.isoformat():
            continue
        if d < since or len(out) >= limit:
            break
        if WAIVED in (e["detail"] or ""):
            continue  # paper intraday's cost test is off: the trade was taken, not skipped
        sym, _, why = (e["detail"] or "").partition(":")
        out.append({"ts": e["ts"], "when": e["ts"][11:16] if d == day.isoformat() else f"{d[8:10]}/{d[5:7]} {e['ts'][11:16]}",
                    "symbol": sym.replace("-EQ", "").strip(), "why": "Costs too high: " + why.strip()[:110]})
    return out


def freshness(ledger: Ledger, settings: Settings, calendar: TradingCalendar, now: datetime) -> tuple:
    """(text, tag kind) for the top bar's price-freshness pill. The monitor sees the feed through
    the heartbeat Axon saves every cycle, so the age is shown in minutes, not seconds."""
    if not calendar.in_session(now):
        return "Closed", "mute"
    if not settings.live_stream:
        return "Prices every 5 min", "mute"
    beat = ledger.beat_detail("feed")
    if beat is None or beat["ts"].astimezone(IST).date() != now.astimezone(IST).date():
        return "No prices yet", "warn"
    try:
        st = json.loads(beat["detail"] or "{}")
    except ValueError:
        st = {}
    age = int((now - beat["ts"]).total_seconds() // 60)
    if not st.get("up"):
        return "Live prices down", "warn"
    if age > FEED_STALE_MINUTES:
        return f"Prices {age} min old", "warn"
    return "Prices live", "mute"


def alerts_unread(ledger: Ledger, now: datetime) -> int:
    """The top bar's count: today's safety alerts (halts, brakes, kill switch) and approvals.
    The monitor is read-only and keeps no 'read' state, so 'unread' means 'today'."""
    day = now.astimezone(IST).date().isoformat()
    return sum(1 for a in ledger.alerts(200) if a["ts"][:10] == day and alert_kind(a["message"]) == "Safety")


def coming_up(settings: Settings, calendar: TradingCalendar, now: datetime, days: int = 10) -> List[dict]:
    """The next market days, holidays and known events (Figma WB08 Market calendar, WB14 Coming up)."""
    from axon.events import EventCalendar

    try:
        ev = EventCalendar.from_file(settings.events_file)
    except (OSError, ValueError):
        ev = EventCalendar()
    start = now.astimezone(IST).date()
    out = []
    for i in range(0, days + 1):
        d = start + timedelta(days=i)
        todays = [e for e in ev.events if e.day == d]
        results = [e for e in todays if e.kind == "results"]
        market = [e for e in todays if e.kind != "results"]
        if not calendar.is_trading_day(d):
            if d.weekday() < 5:
                out.append({"day": d, "label": "Holiday", "kind": "bad",
                            "note": f"{calendar.closed_reason(d) or 'holiday'}: NSE closed"})
            continue
        if market:
            out.append({"day": d, "label": "Big day", "kind": "warn",
                        "note": "; ".join(e.name for e in market)[:80]})
        if results:
            names = ", ".join(e.symbol for e in results[:4]) + (f" +{len(results) - 4}" if len(results) > 4 else "")
            out.append({"day": d, "label": f"{len(results)} results" if len(results) > 1 else "Results",
                        "kind": "warn", "note": f"{names} · no new entries in those stocks"})
    return out


def next_market_day(calendar: TradingCalendar, now: datetime):
    d = now.astimezone(IST).date()
    if now.time() < MARKET_OPEN and calendar.is_trading_day(d):
        return d
    d += timedelta(days=1)
    while not calendar.is_trading_day(d):
        d += timedelta(days=1)
    return d


def connections(ledger: Ledger, settings: Settings, calendar: TradingCalendar, now: datetime) -> List[tuple]:
    """(name, note, status word, tag kind) for System › Connections and data."""
    eng = engine(ledger, calendar, now, settings.cycle_minutes)
    _, feed_text, feed_col = feed_tile(ledger, settings, calendar, now)
    feed_kind = {ui.PROFIT: "ok", ui.BRAKE: "warn", ui.LOSS: "bad"}.get(feed_col, "mute")
    cycle = eng["cycle"]
    angel = ("Healthy", "ok") if eng["running"] and cycle and now - cycle < timedelta(minutes=15) else (
        ("Idle", "mute") if not eng["in_session"] else ("No cycle", "warn"))
    return [("Axon on this PC", "running" if eng["running"] else "not running",
             "Running" if eng["running"] else "Stopped", "ok" if eng["running"] else ("bad" if eng["in_session"] else "mute")),
            ("Angel One", f"last cycle {cycle.astimezone(IST):%H:%M}" if cycle else "no cycle yet", *angel),
            ("Live prices", feed_text, {"ok": "Healthy", "warn": "Warning", "bad": "Down"}.get(feed_kind, "Off"),
             feed_kind),
            ("Telegram", "your chat only · /kill, /resume, /clear" if settings.telegram_token else "not set up",
             "Healthy" if settings.telegram_token else "Off", "ok" if settings.telegram_token else "mute")]


def money(ledger: Ledger, settings: Settings, book: str, now: datetime) -> dict:
    """Figma WB05 / F01 Money: the month's payout rule, tax set aside, and the record checks."""
    from axon.portfolio import summary as _summary
    from axon.tax import LTCG_EXEMPTION, financial_year, gains_by_year, tax_for_year

    s = _summary(ledger, book, now)
    inc = income(ledger, settings, book, now)
    fy = financial_year(now.astimezone(IST).date())
    rows = []
    for part, label in ((Part.INTRADAY, "Intraday · slab rate"), (Part.SWING, "Swing · 20% short-term"),
                        (Part.CORE, "Long-term · 12.5% over ₹1.25L")):
        g = gains_by_year(ledger, book, part).get(fy)
        result = sum(g.values()) if g else 0.0
        tax = tax_for_year(g, settings.tax, 0.0 if part is not Part.CORE else LTCG_EXEMPTION) if g else 0.0
        rows.append({"kind": label, "result": round(result, 2), "tax": round(max(0.0, tax), 2)})
    realised = sum(c["realized_pnl"] or 0.0 for c in ledger.closed_positions(book))
    month = now.strftime("%Y-%m")
    by_part = {}
    for c in ledger.closed_positions(book):
        if (c["exit_ts"] or "")[:7] == month:
            by_part[c["part"]] = by_part.get(c["part"], 0.0) + (c["realized_pnl"] or 0.0)
    checks = []
    if hasattr(ledger, "messages"):
        for m in ledger.messages(agent="analytics", limit=300):
            if m["subject"].startswith(("reconciliation", "no LIVE orders")) and len(checks) < 6:
                b = m["body"] if isinstance(m["body"], dict) else {}
                checks.append({"day": b.get("day") or m["ts"][:10], "fills": b.get("ledger_fills", 0),
                               "problems": b.get("problems") or [], "note": b.get("note", "")})
    return {"value": s["value"], "deposits": s["deposits"], "realised": round(realised, 2), "income": inc,
            "fy": fy, "tax_rows": rows, "tax_total": round(sum(r["tax"] for r in rows), 2),
            "month_by_part": by_part, "checks": checks}


STAGE_COLUMNS = [("candidate", "Idea"), ("paper", "Paper"), ("review", "Review"), ("live", "LIVE"),
                 ("retired", "Retired or rejected")]


def strategy_board(ledger: Ledger, book: str = "paper") -> List[dict]:
    """Figma WB06: every strategy in a column by stage. 'Review' holds paper strategies whose part
    has passed the paper pass test (waiting for your decision on LIVE)."""
    reg = ledger.strategies() if hasattr(ledger, "strategies") else []
    passed = {p["part"] for p in probation(ledger, book) if p["passed"]}
    cols = {k: [] for k, _ in STAGE_COLUMNS}
    for r in reg:
        stage = r["stage"]
        if stage == "paper" and r["part"] in passed:
            stage = "review"
        if stage == "rejected":
            stage = "retired"
        cols.setdefault(stage, []).append(r)
    return [{"stage": k, "title": t, "items": cols.get(k, [])} for k, t in STAGE_COLUMNS]


def core_mix(settings: Settings, held: List[dict]) -> dict:
    """The long-term part's asset mix against its targets (Figma WB03 'Long-term mix vs target')."""
    from axon.strategies.core import load_core_assets

    try:
        roles = {i.symbol.replace("-EQ", ""): r for r, i in load_core_assets(settings.core_assets_file).by_role().items()}
    except (OSError, ValueError):
        roles = {}
    kind = {"gold": "gold", "debt": "debt"}
    values = {"equity": 0.0, "gold": 0.0, "debt": 0.0}
    for h in held:
        if h["part"] == "core":
            values[kind.get(roles.get(h["symbol"], ""), "equity")] += h["value"]
    total = sum(values.values())
    c = settings.core
    target = {"equity": c.equity_pct, "gold": c.gold_pct, "debt": c.debt_pct}
    return {"total": total, "rows": [(k, values[k] / total * 100 if total else 0.0, target[k]) for k in values],
            "drift": c.drift_points}


def market_prices(settings: Settings, now: datetime, sort: str = "All") -> dict:
    """The Market page: the live feed's latest snapshot (axon/live_prices.py).
    sort: All (A-Z) · Gainers · Losers (by change from yesterday's close)."""
    from axon.live_prices import read_snapshot, snapshot_path

    snap = read_snapshot(snapshot_path(settings.feed_bars_dir))
    rows = []
    for sym, name, price, close, at in snap["rows"]:
        chg = round((price / close - 1) * 100, 2) if close else None
        rows.append({"symbol": _clean(sym), "name": name, "price": price, "change_pct": chg, "at": at})
    up = sum(1 for r in rows if (r["change_pct"] or 0) > 0)
    down = sum(1 for r in rows if (r["change_pct"] or 0) < 0)
    if sort in ("Gainers", "Losers"):
        rows = [r for r in rows if r["change_pct"] is not None]
        rows.sort(key=lambda r: r["change_pct"], reverse=sort == "Gainers")
    as_of = snap["as_of"]
    age = (now - as_of).total_seconds() if as_of else None
    return {"as_of": as_of, "age_s": age, "rows": rows, "total": len(snap["rows"]), "up": up, "down": down}
