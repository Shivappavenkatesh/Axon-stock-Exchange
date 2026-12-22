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
                "peer_review": ui.PROFIT}
DECISION_COLOUR = {"approve": ui.PROFIT, "reduce": ui.BRAKE, "block": ui.LOSS, "no answer": ui.LOSS}


def agents(ledger: Ledger, now: datetime, agent: str = "All", limit: int = 120) -> dict:
    """The Agents page: each agent's state, today's work, the order approval trail and the board."""
    from axon.agents import AGENTS, DOWN_AFTER

    day0 = now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    today = ledger.messages(since=day0, limit=20000)
    alive = ledger.last_beat("alive")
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
    return {"cards": cards, "trail": trail, "board": board, "running": running,
            "messages_today": len(today), "gate": gate_line, "register": register}
