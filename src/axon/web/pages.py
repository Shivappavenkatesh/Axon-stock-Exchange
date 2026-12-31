"""The monitor's screens, built to the Figma v3 frames ("Axon v2 — End-to-end", v3 sections, 23 Dec 2026).

  web    WB01 Home (+ WB14 market closed, WB15 prices down) · WB02 Trades + detail · Stock
         WB03 Positions · WB04 Safety · WB05 Money · WB06 Strategies and LIVE · WB07 Reports
         WB08 System · WB09 Settings · WB11 Alerts
  phone  C01 Home · C02 Trades · C03 Trade · D01 Positions · E01/E03 Safety · H01 More

Each of Home, Trades, Positions and Safety draws its web layout inside a container keyed "web_*"
(hidden under 640 px) and its phone layout inside "ax-only-phone" HTML, from the same data; the
other screens use one layout whose columns stack on a phone.

Read-only, as before. The v3 frames add actions (Sell now, Stop new trades with a PIN, Resume,
Withdraw, Retire, Change a limit, Turn on LIVE, sign-in and devices). The monitor does none of
them: Stop and Resume point to the Telegram commands (/kill, /resume, /clear), limits are changed
in .env on the PC with the owner's approval, and LIVE stays locked.
"""

from __future__ import annotations

import base64
import csv
import io
import shutil
from datetime import datetime, timedelta
from typing import List, Optional

import streamlit as st

from axon.clock import IST, MARKET_CLOSE, MARKET_OPEN
from axon.portfolio import summary
from axon.web import ui, views
from axon.web.screens import REFRESH, _box, _ctx, _greeting, _html, _lab_tab, _qp, _tabs, _web

PERIOD_LABEL = {"Today": "Today", "Week": "This week", "Month": "This month", "All": "All"}
FILTERS = ("all", "buys", "sells", "intraday", "swing", "core", "winners", "losers")

HOME_COLUMNS = [("Time", "when", "minmax(48px,.6fr)", "L"), ("Side", "side", "64px", "L"),
                ("Stock", "symbol", "minmax(96px,1.4fr)", "L"), ("Part", "Part", "minmax(64px,.7fr)", "Lo"),
                ("Qty", "qty", "minmax(58px,.6fr)", "R"), ("Price", "price", "minmax(88px,.8fr)", "Ro"),
                ("Value", "value", "minmax(84px,.8fr)", "R"), ("Result", "result", "minmax(112px,1.1fr)", "R")]
TRADES_COLUMNS = [c for c in HOME_COLUMNS if c[1] != "value"]
STOCK_COLUMNS = [("Date", "day", "minmax(64px,.7fr)", "L"), ("Side", "side", "64px", "L"),
                 ("Part", "Part", "minmax(64px,.7fr)", "Lo"), ("Qty", "qty", "minmax(58px,.6fr)", "R"),
                 ("Price", "price", "minmax(80px,.8fr)", "R"), ("Value", "value", "minmax(84px,.8fr)", "Ro"),
                 ("Reason", "reason", "minmax(120px,1.6fr)", "Lo"), ("Result", "result", "minmax(112px,1.1fr)", "R")]
SHORT_JOB = {"supervisor": "Day plan, restarts", "data": "Prices, NSE feeds", "research": "Pass tests",
             "trading": "Paper orders", "risk": "Money check", "compliance": "Rule check",
             "analytics": "P&L, reports", "learning": "Register, learner", "peer_review": "Day + patterns",
             "events": "Filings, surveillance"}


# ---------------------------------------------------------------------- shared bits
def _trades_href(period: str = "Today", f: str = "all", pid=None) -> str:
    return f"/trades?period={period}&f={f}" + (f"&id={pid}" if pid else "")


def _with_links(rows: List[dict], period: str = "Today", f: str = "all") -> List[dict]:
    for r in rows:
        r["href"] = _trades_href(period, f, r["position_id"]) if r["position_id"] else ""
    return rows


def _link(text: str, href: str) -> str:
    return f'<a class="ax-link" href="{ui.esc(href)}" target="_self">{ui.esc(text)}</a>'


def _today_values(ledger, book, now) -> List[float]:
    """Value per unit through the last session (for the 'Value today' line)."""
    pts = views.value_series(ledger, book, now, 1)
    if len(pts) < 2:
        pts = views.value_series(ledger, book, now, 5)
        if pts:
            last_day = pts[-1]["ts"][:10]
            pts = [p for p in pts if p["ts"][:10] == last_day]
    return [p["value"] for p in pts]


def _filter(rows: List[dict], f: str) -> List[dict]:
    if f == "buys":
        return [r for r in rows if r["side"] == "BUY"]
    if f == "sells":
        return [r for r in rows if r["side"] == "SELL"]
    if f in ("intraday", "swing", "core"):
        return [r for r in rows if r["part"] == f]
    if f == "winners":
        return [r for r in rows if r["side"] == "SELL" and (r["pnl"] or 0) > 0]
    if f == "losers":
        return [r for r in rows if r["side"] == "SELL" and (r["pnl"] or 0) < 0]
    return rows


def _csv_link(rows: List[dict], name: str) -> str:
    """Export CSV as a download link (no widget: the monitor has no buttons)."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "time", "side", "symbol", "part", "quantity", "price", "value", "costs", "result", "reason"])
    for r in rows:
        w.writerow([r["date"], r["time"], r["side"], r["symbol"], r["part"], r["quantity"], f"{r['price_value']:.2f}",
                    f"{r['amount']:.2f}", f"{r['cost']:.2f}", r["result"], r["reason"]])
    data = base64.b64encode(buf.getvalue().encode("utf-8")).decode("ascii")
    return (f'<a class="ax-btn" download="{ui.esc(name)}" href="data:text/csv;base64,{data}">Export CSV</a>')


def _agents_line(ag: dict) -> str:
    if not ag["running"]:
        return "Axon not running"
    return f"{ag['up']} of {ag['total']} alive · {ag['stuck']} stuck · {ag['jobs']} jobs"


def _orders_note(ag: dict) -> str:
    if not ag["proposed"]:
        return "No orders proposed yet today. Every order is checked by Risk and Compliance before it is placed."
    if ag["passed"] >= ag["proposed"]:
        return "Every order today passed Risk and Compliance before it was placed."
    return (f"{ag['passed']} of {ag['proposed']} orders today passed Risk and Compliance; "
            "the rest were stopped before the broker.")


# ---------------------------------------------------------------------- v3 shared bits
TRIP_COLUMNS = [("Stock", "minmax(100px,1.3fr)", "L"), ("Part", "minmax(70px,.8fr)", "Lo"),
                ("Bought → sold", "minmax(120px,2fr)", "L"), ("Shares", "minmax(54px,.6fr)", "Ro"),
                ("Costs", "minmax(60px,.7fr)", "Ro"), ("Result", "minmax(80px,.9fr)", "R")]
TRADES_TRIP_COLUMNS = [("Stock", "minmax(100px,1.3fr)", "L"), ("Part", "minmax(70px,.8fr)", "Lo"),
                       ("When", "minmax(110px,1.6fr)", "L"), ("Costs", "minmax(60px,.7fr)", "Ro"),
                       ("Result", "minmax(80px,.9fr)", "R")]


def _res(v: float) -> str:
    return f'<span class="res" style="color:{ui.tone(v)}">{ui.inr(v, sign=True)}</span>'


def _trip_cells(r: dict, when: bool = True, shares: bool = True) -> List[str]:
    cells = [f'<span class="b">{ui.esc(r["symbol"])}</span>', ui.esc(r["Part"])]
    if when:
        cells.append(ui.esc(r["when"]))
    if shares:
        cells.append(f"{r['shares']:,}")
    cells += [ui.inr(r["costs"]), _res(r["result"])]
    return cells


def _trip_phone(rows: List[dict], period: str = "Today", empty: str = "No trades.") -> str:
    """Phone rows (Figma C01 / C02): stock and part, bought and sold, result and costs."""
    if not rows:
        return f'<div class="ax-p">{ui.esc(empty)}</div>'
    out = []
    for r in rows:
        right = "now" + (", " + r["when"].split("(")[-1].rstrip(")") if "sells by" in r["when"] else "") \
            if r["open"] else f"after {ui.inr(r['costs'])} costs"
        out.append(f'<a class="ax-pcard" href="{_trades_href(period, "all", r["id"])}" target="_self">'
                   f'<div class="ax-row"><span><span class="sym">{ui.esc(r["symbol"])}</span> '
                   f'{ui.tag(r["Part"], "mute")}</span>{_res(r["result"])}</div>'
                   f'<div class="ax-row"><span class="s">{ui.esc(r["when"])} · {r["shares"]:,} shares</span>'
                   f'<span class="s">{ui.esc(right)}</span></div></a>')
    return "".join(out)


def _phone(*parts: str) -> None:
    """The phone layout of a screen (shown under 640 px only)."""
    _html('<div class="ax-only-phone"><div class="ax-stack">' + "".join(parts) + "</div></div>")


def _back(label: str, href: str) -> str:
    return f'<a class="ax-back" href="{ui.esc(href)}" target="_self">‹ {ui.esc(label)}</a>'


def _part_label(part: str) -> str:
    return "Long-term" if part == "core" else part.title()


def _trades_vs(p):
    """'7 of 30' while short of the minimum; '245 (60 needed, results not passing)' past it."""
    if p["trades"] < p["required"]:
        return f"{p['trades']} of {p['required']}"
    return f"{p['trades']} ({p['required']} needed" + (")" if p.get("passed") else ", results not passing)")


def _first_day(ledger, book) -> Optional[datetime]:
    first = ledger._q("SELECT ts FROM nav_history WHERE book=? ORDER BY ts LIMIT 1", (book,))
    return datetime.fromisoformat(first[0]["ts"]) if first else None


def _mood(ledger, settings, cal, book, now) -> tuple:
    """(word, small line) from the latest swing market filter (Nifty against its 200-day average).
    The filter is written only in cycles that test new swing entries, so look back for the last one."""
    import json

    for r in ledger._q("SELECT detail FROM events WHERE kind='cycle' ORDER BY id DESC LIMIT 300"):
        try:
            text = (json.loads(r["detail"]).get("swing") or {}).get("filter") or ""
        except (ValueError, AttributeError):
            continue
        if text:
            low = text.lower()
            word = "Rising" if "above" in low else "Falling" if "below" in low else "—"
            short = "Nifty above its 200-day average" if word == "Rising" else (
                "Nifty below its 200-day average" if word == "Falling" else text[:60])
            return word, short
    return "—", "set at the first swing check"


def _safety_status(sf: dict, ag: dict) -> tuple:
    if sf["kill"].get("active"):
        return "Stopped", ui.LOSS
    if sf["halted"]:
        return "Intraday halted", ui.LOSS
    if sf["level"]:
        return "Brake on", ui.BRAKE
    return "All clear", ui.PROFIT


def _payout_label(now) -> str:
    return f"{now:%B} payout so far"


def _next_month_first(now) -> str:
    y, m = (now.year + 1, 1) if now.month == 12 else (now.year, now.month + 1)
    return f"1 {datetime(y, m, 1):%b}"


# ---------------------------------------------------------------------- WB01 / C01 Home (+ WB14 closed, WB15 no prices)
@st.fragment(run_every=REFRESH)
def home_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    eng = views.engine(ledger, cal, now, settings.cycle_minutes)
    s = summary(ledger, book, now)
    t = views.today(ledger, settings, book, now)
    sf = views.safety(ledger, settings, book, now)
    ag = views.agents_summary(ledger, now)
    inc = views.income(ledger, settings, book, now)
    held = views.positions(ledger, book, now)
    exit_ = settings.intraday.forced_exit
    today_ = now.astimezone(IST).date()
    day = views.last_session_day(ledger, book, now)
    trips = views.round_trips(ledger, book, now, "Today", day=day, forced_exit=exit_)
    fresh, fresh_kind = views.freshness(ledger, settings, cal, now)
    first = _first_day(ledger, book)
    started = f"Started {ui.inr(s['deposits'])}" + (f" on {first:%d %b}" if first else "")
    gain = s["value"] - s["deposits"]
    dd, b = sf["drawdown"], settings.brakes
    status, status_c = _safety_status(sf, ag)
    alive = (f"all {ag['total']} agents running" if ag["running"] and ag["up"] == ag["total"]
             else f"{ag['up']} of {ag['total']} agents running" if ag["running"] else "Axon not running")
    trading_day = cal.is_trading_day(today_)
    no_prices = eng["in_session"] and (not eng["running"] or fresh_kind == "warn")
    title = "Today's trades" if day == today_ else f"Trades · {day:%a %d %b}"
    table = ui.grid_table(TRIP_COLUMNS, [_trip_cells(r) for r in trips[:12]],
                          [_trades_href("Today", "all", r["id"]) for r in trips[:12]]) if trips else (
        '<div class="ax-p">No trades yet today. Axon trades from 09:30.</div>')
    trades_card = ui.kcard(title, table, right=_link("All trades and skipped signals", _trades_href()))
    mood, mood_s = _mood(ledger, settings, cal, book, now)
    nxt = views.next_up(ledger, settings, cal, book, now, n=1)
    market = ui.kcard("Market today", ui.rows3(
        [("Mood (for information)", mood_s, mood, "")]  # charter: the mood never changes a trade
        + ([("Next up", nxt[0][1], nxt[0][0], "")] if nxt else [])
        + [("After close", "Daily report and checks", "15:35", "")]))
    safety = ui.kcard("Safety", ui.rows3([
        ("Status", f"Risk checked {ag['proposed']} orders, passed {ag['passed']}", status, status_c),
        ("Intraday daily stop", "", f"{ui.inr(sf['day_loss'])} of −{ui.inr(sf['day_limit'])}", "")]))
    kp = [(f"{book.title()} book", ui.inr(s["value"]), started, ui.TEXT),
          ("Today", ui.inr(s["today_pnl"], sign=True),
           f"{ui.pct(s['today_pct'], 1)} · booked {ui.inr(t['realised'], sign=True)}", ui.tone(s["today_pnl"])),
          ("Since start", ui.inr(gain, sign=True), f"{ui.pct(s['return_pct'], 1)} after costs", ui.tone(gain)),
          (_payout_label(now), ui.inr(inc["payout"]),
           (f"Pretend payout · paid {_next_month_first(now)}" if book == "paper" else f"paid {_next_month_first(now)}"),
           ui.TEXT),
          ("From peak", f"−{dd:.1f}%" if dd else "0.0%",
           f"No brake · first at −{b.halve_risk_at:g}%" if sf["level"] == 0 else sf["brakes"], ui.TEXT)]

    coming = ""
    if not trading_day:
        week = views.value_series(ledger, book, now, 7)
        wk = (week[-1]["value"] / week[0]["value"] - 1) * 100 if len(week) > 1 else 0.0
        nd = views.next_market_day(cal, now)
        up = views.coming_up(settings, cal, now)
        rows = [(f"{nd:%a %d %b}", "", "Market open", "")] + [
            (f"{c['day']:%a %d %b}", c["note"], c["label"], {"bad": ui.LOSS, "warn": ui.BRAKE}.get(c["kind"], ""))
            for c in up if c["day"] != nd][:6]
        coming = ui.kcard("Coming up", ui.rows3(rows) + f'<div style="margin-top:8px">'
                          f'{_link("Read this week’s report", "/reports?period=weekly")}</div>')

    # ---- web
    with _web("home"):
        if not trading_day:
            # WB14: market closed (weekend or NSE holiday)
            _html(ui.page_head(_greeting(now), f"{now:%a %d %b} · Axon is idle; nothing is bought or sold"))
            _html(ui.kpis([(f"{book.title()} book · last close", ui.inr(s["value"]),
                            f"This week {ui.pct(wk, 1)}", ui.TEXT),
                           ("Since start", ui.inr(gain, sign=True), f"{ui.pct(s['return_pct'], 1)} after costs",
                            ui.tone(gain)),
                           ("Next market day", f"{nd:%a %d %b}", "09:15", ui.TEXT)]))
            _html(coming)
        else:
            sub = f"{now:%a %d %b} · {eng['market']} · intraday sells by {exit_} · {alive}"
            _html(ui.page_head(_greeting(now), f"{now:%a %d %b} · {now:%H:%M}" if no_prices else sub))
            if no_prices:
                # WB15: Axon or its prices are down during the session
                if not eng["running"]:
                    head, text = ("Axon is not running",
                                  "No new trades until it is back. Stops are not checked while it is down; they "
                                  "apply again at the next start. start_axon restarts it after a crash; a PC that is off or offline "
                                  "alerts you only if the outside still-alive check is set (AXON_DEADMAN_URL).")
                else:
                    head, text = ("Live prices are late",
                                  f"{fresh}. Axon falls back to price requests; with no fresh prices a cycle "
                                  "skips and places no orders. Open trades keep their stops.")
                _html(ui.banner3(head, text, "bad", ui.btn("Open System", "/system", "primary")))
                _html(ui.kpis([(f"{book.title()} book" + (f" · as of {eng['cycle'].astimezone(IST):%H:%M}"
                                                          if eng["cycle"] else ""), ui.inr(s["value"]),
                                "Numbers update once prices are back", ui.TEXT),
                               ("Open trades", str(len([h for h in held if h["part"] != "core"])),
                                "Stops stay in the ledger and are checked each cycle", ui.TEXT),
                               ("Supervisor", "Running" if eng["running"] else "Stopped",
                                "restarts by start_axon; you'll get an alert", ui.TEXT)]))
            else:
                _html(ui.kpis(kp))
            left, right = st.columns([2.15, 1])
            with left:
                _html(trades_card)
            with right:
                _html(market)
                _html(safety)

    # ---- phone (C01 / C07 / C08)
    cols3 = (f'<hr class="ax-hr"><div class="ax-cols3"><div><div class="v">{ui.esc(mood)}</div><div class="l">Market mood (info)'
             f'</div></div><div><div class="v">{len([h for h in held if h["part"] != "core"])} open</div>'
             f'<div class="l">Open</div></div><div><div class="v">{"None" if sf["level"] == 0 else "On"}</div>'
             f'<div class="l">Brakes</div></div></div>')
    book_card = (f'<div class="ax-card"><div class="ax-p">{ui.esc(book.title())} book</div>'
                 f'<div class="ax-big">{ui.inr(s["value"])}</div>'
                 f'<div style="color:{ui.tone(s["today_pnl"])};font:600 15px var(--body)">Today '
                 f'{ui.inr(s["today_pnl"], sign=True)} ({ui.pct(s["today_pct"], 1)})</div>'
                 f'<div class="ax-p">' + (f'Since {first:%d %b} ' if first else "Since start ")
                 + f'{ui.inr(gain, sign=True)} ({ui.pct(s["return_pct"], 1)})</div>{cols3}</div>')
    payout = (f'<div class="ax-card"><div class="ax-row"><span class="ax-h">{ui.esc(_payout_label(now))}</span>'
              f'<b>{ui.inr(inc["payout"])}</b></div><div class="ax-p" style="font-size:13px">'
              + ("Pretend payout while on paper · " if book == "paper" else "")
              + f'paid on {_next_month_first(now)}</div></div>')
    warn = ""
    if no_prices:
        warn = ui.banner3("Axon is not running" if not eng["running"] else "Live prices are late",
                          "No new trades until it's fixed. Open trades keep their stops.", "bad")
    elif not trading_day:
        warn = ui.banner3("Market closed", f"Next market day {views.next_market_day(cal, now):%a %d %b} · 09:15", "on")
    _html('<div class="ax-only-phone"><div class="ax-stack">'
          + ui.phone_head(_greeting(now), book, f"{now:%a, %d %b · %H:%M} · {fresh}")
          + warn + book_card + coming + payout
          + ui.card_head(title, _link(f"See all {len(trips)}", _trades_href()))
          + _trip_phone(trips[:6], empty="No trades yet today.") + "</div></div>")
    _tabs("home")


mission_control = home_screen  # the v1 name


# ---------------------------------------------------------------------- WB02 / C02 / C03 Trades
def _trips_csv(rows: List[dict], name: str) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["stock", "part", "bought", "sold", "shares", "buy price", "sell price", "costs", "result", "exit reason"])
    for r in rows:
        w.writerow([r["symbol"], r["Part"], r["entry_ts"][:16], (r["exit_ts"] or "")[:16], r["shares"],
                    f"{r['entry_price']:.2f}", f"{r['exit_price']:.2f}" if r["exit_price"] else "",
                    f"{r['costs']:.2f}", f"{r['result']:.2f}", r["exit_reason"]])
    data = base64.b64encode(buf.getvalue().encode("utf-8")).decode("ascii")
    return f'<a class="ax-btn" download="{ui.esc(name)}" href="data:text/csv;base64,{data}">Export CSV</a>'


@st.fragment(run_every=REFRESH)
def trades_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    period = _qp("period", "Today", views.PERIODS)
    view = _qp("view", "trades", ("trades", "skipped"))
    try:
        pid = int(st.query_params.get("id", 0)) or None
    except ValueError:
        pid = None
    exit_ = settings.intraday.forced_exit
    day = views.last_session_day(ledger, book, now)
    trips = views.round_trips(ledger, book, now, period, day=day, forced_exit=exit_)
    skipped = views.skipped_signals(ledger, now, period, day=day)
    chosen = pid or next((r["id"] for r in trips), None)
    detail = views.trade_detail(ledger, chosen, now) if chosen else None
    sel = next((i for i, r in enumerate(trips) if r["id"] == chosen), -1)
    href = lambda p=period, v=view: f"/trades?period={p}&view={v}"  # noqa: E731
    kinds = (ui.filter_links([(f"Trades {len(trips)}", href(period, "trades")),
                              (f"Skipped {len(skipped)}", href(period, "skipped"))],
                             f"Trades {len(trips)}" if view == "trades" else f"Skipped {len(skipped)}")
             .replace('class="ax-filters"', 'class="ax-filters ax-tint"'))
    pills = ui.filter_links([(p, href(p)) for p in views.PERIODS], period) + kinds
    if view == "skipped":
        cols = [("Time", "minmax(70px,.6fr)", "L"), ("Stock", "minmax(100px,1fr)", "L"), ("Why", "minmax(160px,3fr)", "L")]
        table = (ui.grid_table(cols, [[ui.esc(r["when"]), f'<span class="b">{ui.esc(r["symbol"])}</span>',
                                       f'<span class="m">{ui.esc(r["why"])}</span>'] for r in skipped])
                 if skipped else '<div class="ax-p">No signals skipped in this period.</div>')
    else:
        table = (ui.grid_table(TRADES_TRIP_COLUMNS, [_trip_cells(r, shares=False) for r in trips],
                               [f"/trades?period={period}&view=trades&id={r['id']}" for r in trips], selected=sel)
                 if trips else '<div class="ax-p">No trades in this period.</div>')

    # ---- web (WB02)
    with _web("trades_table"):
        _html(ui.page_head("Trades", "Each row is one trade: the buy and its sell together",
                           _trips_csv(trips, f"axon-trades-{period.lower()}-{now:%Y%m%d}.csv")))
        _html(f'<div class="ax-ch" style="justify-content:flex-start">{pills}</div>')
        left, right = st.columns([1.6, 1])
        with left:
            _html(ui.kcard("", table))
        with right:
            _html(_detail_panel(detail, settings) if detail else ui.kcard(
                "Trade detail", '<div class="ax-p">Pick a trade to see why Axon bought, how it will be sold and the '
                                'checks before the buy.</div>'))

    # ---- phone (C03 when a trade is picked, else C02)
    if pid and detail:
        _html('<div class="ax-only-phone"><div class="ax-stack">' + _detail_phone(detail, settings, period, "all")
              + "</div></div>")
    else:
        seg = ui.segmented([(PERIOD_LABEL[p], href(p)) for p in ("Today", "Week", "Month")], PERIOD_LABEL.get(period, ""))
        body = (_trip_phone(trips, period, "No trades in this period.") if view == "trades" else
                ui.kcard("", ui.rows3([(r["symbol"], r["why"], r["when"], "") for r in skipped]) if skipped
                         else '<div class="ax-p">No signals skipped.</div>'))
        _html('<div class="ax-only-phone"><div class="ax-stack">' + ui.phone_head("Trades", book)
              + seg.replace('class="ax-seg"', 'class="ax-seg ax-segfull"')
              + kinds + body + "</div></div>")
    _tabs("trades")


def _verdict_ticks(d: dict) -> str:
    if not d["verdicts"]:
        return ('<div class="ax-p" style="font-size:13px">No Risk or Compliance record for this buy (the checks '
                'started on 22 Dec 2026).</div>')
    words = {"approve": "approved", "reduce": "reduced", "block": "blocked", "no answer": "no answer"}
    return ui.rows3([(f"{v['who']} {words.get(v['decision'], v['decision'])}",
                      v["reason"] if v["decision"] != "approve" else "", v["time"],
                      ui.PROFIT if v["decision"] == "approve" else ui.BRAKE) for v in d["verdicts"]])


def _trade_numbers(d: dict):
    """(P&L to show, % of the money in, the line beside it)."""
    invested = (d["entry_price"] or 0) * (d["quantity"] or 0) or 1.0
    if d["open"]:
        pnl = d["gross"]
        return pnl, pnl / invested * 100, f"now {ui.inr(d['last'], 2)}"
    return d["net"], d["net"] / invested * 100, f"sold {ui.inr(d['exit_price'] or 0, 2)} · after {ui.inr(d['costs_actual'])} costs"


def _sell_plan(d: dict, settings) -> str:
    rows = []
    if not d["open"]:
        rows.append(("Sold because", "", d["exit_reason"] or "exit rule", ""))
    if d["stop"]:
        rows.append(("Stop loss", "", ui.inr(d["stop"], 2), ui.LOSS))
    if d["target"]:
        rows.append(("Target", "", ui.inr(d["target"], 2), ui.PROFIT))
    rows.append(("Exit rule", "", views.exit_rule(settings, d["part"])[:48], ""))
    if d["part"] == "intraday":
        rows.append(("Time limit", "", settings.intraday.forced_exit, ""))
    return ui.rows3(rows)


def _detail_panel(d: dict, settings) -> str:
    """The trade panel beside the Trades table (WB02)."""
    pnl, pc, line = _trade_numbers(d)
    c = ui.tone(pnl)
    part = "Long-term" if d["part"] == "core" else d["part"].title()
    state = ui.tag("Open", "on") if d["open"] else ui.tag("Closed", "mute")
    head = (f'<div class="ax-row" style="align-items:flex-start"><div><div class="ax-h" style="font-size:18px;'
            f'font-weight:700">{ui.esc(d["symbol"])}</div><div class="ax-p" style="font-size:13px">{ui.esc(part)} · '
            f'bought {d["quantity"]:,} at {ui.inr(d["entry_price"], 2)} · {ui.esc(d["entry_ts"][11:16])}</div></div>'
            f'{state}</div>')
    big = (f'<div><span class="ax-big" style="color:{c}">{ui.inr(pnl, sign=True)}</span> '
           f'<span class="ax-p" style="font-size:13px">{ui.pct(pc)} · {ui.esc(line)}</span></div>')
    body = (head + big
            + f'<div class="ax-h">Why Axon bought</div><div class="ax-p">{ui.esc(d["why"] or "signal recorded at entry")}</div>'
            + f'<div class="ax-h">{"How it will be sold" if d["open"] else "How it was sold"}</div>' + _sell_plan(d, settings)
            + '<div class="ax-h">Checks</div>' + _verdict_ticks(d)
            + '<div class="ax-btns" style="margin-top:auto;padding-top:var(--s-sm)">'
            + ui.btn("Stock page", f"/stock?symbol={d['symbol']}", "wide")
            + ui.btn("Activity log", f"/replay?id={d['id']}", "wide") + "</div>")
    return f'<div class="ax-card">{body}</div>'


def _detail_phone(d: dict, settings, period: str, f: str) -> str:
    """One trade on the phone (C03)."""
    pnl, pc, line = _trade_numbers(d)
    c = ui.tone(pnl)
    part = "Long-term" if d["part"] == "core" else d["part"].title()
    state = ui.tag("Open", "on") if d["open"] else ui.tag("Closed", "mute")
    return (f'<div class="ax-crumb"><a href="/trades?period={period}" target="_self">‹ Trades</a></div>'
            f'<div class="ax-row" style="align-items:center"><div><div class="ax-title" style="font-size:22px">'
            f'{ui.esc(d["symbol"])}</div><div class="ax-p" style="font-size:13px">{ui.esc(part)} · bought '
            f'{d["quantity"]:,} at {ui.inr(d["entry_price"], 2)}</div></div>{state}</div>'
            + ui.kcard("", f'<div><span class="ax-big" style="color:{c}">{ui.inr(pnl, sign=True)}</span> '
                           f'<span class="ax-p" style="font-size:13px">{ui.pct(pc)} · {ui.esc(line)}</span></div>')
            + ui.kcard("Why Axon bought", f'<div class="ax-p">{ui.esc(d["why"] or "signal recorded at entry")}</div>')
            + ui.kcard("How it will be sold" if d["open"] else "How it was sold", _sell_plan(d, settings))
            + ui.kcard("Checks", _verdict_ticks(d))
            + f'<div class="ax-btns">{ui.btn("Stock page", f"/stock?symbol={d["symbol"]}", "wide")}'
              f'{ui.btn("Activity log", f"/replay?id={d["id"]}", "wide")}</div>')


# ---------------------------------------------------------------------- W03 Stock
RANGES = [("1D", 1), ("1W", 7), ("1M", 31), ("6M", 183), ("1Y", 365)]


@st.fragment(run_every="60s")
def stock_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    sym = (st.query_params.get("symbol") or "").upper().replace("-EQ", "")
    if not sym:
        names = sorted({h["symbol"] for h in views.positions(ledger, book, now)}
                       | {r["symbol"] for r in views.day_trades(ledger, book, now, period="Week")})
        _html(ui.page_head("Stock", "Pick a stock to see its price with Axon's buys and sells."))
        if not names:
            st.info("No stocks traded in the last week.")
            _tabs("positions")
            return
        sym = st.selectbox("Stock", names, key="stock_pick")
    rng = _qp("range", "1M", [r for r, _ in RANGES])
    days = dict(RANGES)[rng]
    x = views.stock(ledger, book, sym, now, days=days)
    held = x["held"][0] if x["held"] else None
    today = now.astimezone(IST).date().isoformat()
    marks = x["marks"]
    today_marks = [m["price"] for m in marks if _ist_day(m["ts"]) == today]
    before = [m["price"] for m in marks if _ist_day(m["ts"]) < today]
    last = x["last"]
    sub = "No price recorded yet"
    if last:
        sub = f"{ui.inr(last, 2)}"
        if before and today_marks:
            ch = last - before[-1]
            sub += f" {'▲' if ch >= 0 else '▼'} {ui.inr(abs(ch), 2)} ({ui.pct(ch / before[-1] * 100)}) today"
        sub += " · NSE"
    rank = views.universe_rank(settings, sym)
    chips = (ui.tag(f"Holding {held['quantity']:,} · {held['part'].title()}", "on") if held
             else ui.tag("No open position", "mute")) + (f" {ui.tag(f'Intraday list · rank {rank}', 'mute')}"
                                                          if rank else "")
    # chart: broker-style candles from the price history and today's live feed, with Axon's buys
    # and sells on the candle they happened in; the recorded-price line is the fallback
    style = _qp("chart", "candles", ["candles", "line"])
    cd = _candles(settings, sym, rng, now.strftime("%Y%m%d%H%M"))
    bars = cd["bars"]
    seg = ui.segmented([(r, f"/stock?symbol={sym}&range={r}&chart={style}") for r, _ in RANGES], rng)
    kind = ui.segmented([("Candles", f"/stock?symbol={sym}&range={rng}&chart=candles"),
                         ("Line", f"/stock?symbol={sym}&range={rng}&chart=line")],
                        "Line" if style == "line" else "Candles")
    legend = (f'<div class="ax-dots"><span><i style="background:{ui.PROFIT}"></i>Axon bought</span>'
              f'<span><i style="background:{ui.LOSS}"></i>Axon sold</span></div>')
    if bars:
        starts = [b["t"].timestamp() for b in bars]
        cmarks = []
        for p in x["points"]:
            t = _secs(p["ts"])
            if not starts or t < starts[0] - 86400 or t > starts[-1] + 7 * 86400:
                continue
            i = max((k for k, s0 in enumerate(starts) if s0 <= t), default=0)
            cmarks.append((i, p["label"], _ist_hm(p["ts"]) if days <= 1 else _ist_dm(p["ts"])))
        intraday = rng in ("1D", "1W")
        xfmt = ((lambda t: f"{t:%H:%M}") if rng == "1D" else (lambda t: f"{t:%d %b}") if rng != "1Y"
                else (lambda t: f"{t:%b %y}"))
        if style == "line":
            body = ui.area([b["c"] for b in bars], ui.BRAND, height=280, markers=cmarks)
        else:
            body = ui.candles(bars, cmarks, height=300, prev_close=cd["prev_close"] if intraday else None,
                              xfmt=xfmt, interval=cd["interval"])
        src = ("Today's candles from the live feed" if rng == "1D" and cd.get("live") else
               f"{cd['interval']} candles from the price history" + (" and today's live feed" if cd.get("live") else ""))
        body += (f'<div class="ax-p" style="font-size:12px;margin-top:4px">{src}.'
                 '<span class="ax-only-web"> Point at a candle for its open, high, low and close.</span></div>')
    else:
        series = [m["price"] for m in marks]
        stamps = [m["ts"] for m in marks]
        if len(series) < 2 and x["points"]:
            pts_sorted = sorted(x["points"], key=lambda p: p["ts"])
            series, stamps = [p["price"] for p in pts_sorted], [p["ts"] for p in pts_sorted]
        markers = []
        for p in x["points"]:
            if not stamps:
                break
            i = min(range(len(stamps)), key=lambda k: abs(_secs(stamps[k]) - _secs(p["ts"])))
            markers.append((i, p["label"], _ist_hm(p["ts"]) if days <= 1 else _ist_dm(p["ts"])))
        body = (ui.area(series, ui.BRAND, height=280, markers=markers) if len(series) >= 2 else
                '<div class="ax-p">No price history for this stock: candles cover the top-1000 intraday list. '
                'Axon also records a price every cycle while it holds a stock.</div>')
    chart = ui.kcard("", f'<div class="ax-ch">{seg}{kind}{legend}</div>' + body)
    c1 = cd if rng == "1D" else _candles(settings, sym, "1D", now.strftime("%Y%m%d%H%M"))
    tb = [b for b in c1["bars"] if b["t"].astimezone(IST).date().isoformat() == today]
    first = min((r["date"] for r in x["rows"]), default="")
    costs = sum(r["cost"] for r in x["rows"])
    total = x["realised"] + x["open_pnl"]
    result = ui.kcard(f"Axon's result in {sym}",
                      f'<div class="ax-mid" style="color:{ui.tone(total)}">{ui.inr(total, sign=True)} net</div>'
                      f'<div class="ax-p" style="font-size:13px">{x["closed"]} round trip{"s" if x["closed"] != 1 else ""}'
                      + (f' since {first[8:10]}/{first[5:7]}' if first else "")
                      + f' · {x["wins"]} winner{"s" if x["wins"] != 1 else ""}, {x["closed"] - x["wins"]} '
                        f'loser{"s" if x["closed"] - x["wins"] != 1 else ""} · costs {ui.inr(costs)}'
                      + (f' · open {ui.inr(x["open_pnl"], sign=True)}' if held else "") + "</div>")
    if tb:
        hi_t, lo_t, vol = max(b["h"] for b in tb), min(b["l"] for b in tb), sum(b["v"] for b in tb)
        prev = c1["prev_close"]
        rows_t = [("Open", ui.inr(tb[0]["o"], 2)), ("Day range", f"{ui.inr(lo_t, 2)} – {ui.inr(hi_t, 2)}"),
                  ("Last", ui.inr(tb[-1]["c"], 2))]
        if prev:
            rows_t.append(("Previous close", ui.inr(prev, 2)))
        rows_t.append(("Volume", f"{vol:,.0f}"))
        today_card = ui.kcard("Today", ui.kv(rows_t))
        if prev or not last:
            last = last if held else tb[-1]["c"]  # the ledger's price is live only while Axon holds it
            sub = f"{ui.inr(last, 2)}"
            if prev:
                ch = last - prev
                sub += f" {'▲' if ch >= 0 else '▼'} {ui.inr(abs(ch), 2)} ({ui.pct(ch / prev * 100)}) today"
            sub += " · NSE"
    else:
        today_card = ui.kcard("Today", ui.kv([("Open", ui.inr(today_marks[0], 2)),
                                              ("Day range", f"{ui.inr(min(today_marks), 2)} – {ui.inr(max(today_marks), 2)}"),
                                              ("Last", ui.inr(today_marks[-1], 2)),
                                              ("Prices recorded", f"{len(today_marks)} today")])
                              if today_marks else '<div class="ax-p">No trading yet today.</div>')
    rows = _with_links(x["rows"], "All")
    for r in rows:
        r["day"] = f"{r['date'][8:10]} {datetime.fromisoformat(r['date']):%b}"
    _html(f'<div class="ax-crumb"><a href="/trades" target="_self">Trades</a> › {ui.esc(sym)}</div>'
          + ui.page_head(sym, sub) + f'<div class="ax-btns">{chips}</div>')
    left, right = st.columns([2.15, 1])
    with left:
        _html(chart)
    with right:
        _html(today_card)
        _html(result)
    n = len(rows)
    _html(ui.kcard(f"Axon's trades in {sym}", ui.trade_table(rows, STOCK_COLUMNS, empty="Axon has not traded it."),
                   right=f"<span>{n} trade{'s' if n != 1 else ''}</span>", cls="ax-only-web"))
    _html('<div class="ax-only-phone">' + ui.kcard(f"Axon's trades in {sym}", ui.trade_rows_phone(
        rows, "Axon has not traded it.")) + "</div>")
    _tabs("positions")


@st.cache_data(ttl=60, show_spinner=False)
def _candles(_settings, sym: str, rng: str, minute: str) -> dict:
    """Candles for the stock chart, re-read at most once a minute (minute is the cache key)."""
    return views.candles(_settings, sym, rng, datetime.strptime(minute, "%Y%m%d%H%M").replace(tzinfo=IST))


def _secs(ts: str) -> float:
    try:
        return datetime.fromisoformat(ts).timestamp()
    except ValueError:
        return 0.0


def _ist(ts: str) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(ts)
    except ValueError:
        return None
    return d.astimezone(IST) if d.tzinfo else d


def _ist_day(ts: str) -> str:
    d = _ist(ts)
    return d.date().isoformat() if d else ts[:10]


def _ist_hm(ts: str) -> str:
    d = _ist(ts)
    return f"{d:%H:%M}" if d else ts[11:16]


def _ist_dm(ts: str) -> str:
    d = _ist(ts)
    return f"{d:%d %b}" if d else ts[5:10]


# ---------------------------------------------------------------------- WB03 / D01 Positions
def _sells(h: dict, settings) -> str:
    if h["part"] == "intraday":
        return f"by {settings.intraday.forced_exit}"
    if h["part"] == "swing":
        return "on trailing stop" if h["half_sold"] else "at stop or target"
    return "rebalance only"


def _stop_cell(h: dict) -> str:
    if not h["stop"]:
        return '<span class="m">none</span>'
    return f'<span style="color:var(--loss)">{ui.inr(h["stop"], 2)}{" trailing" if h["half_sold"] else ""}</span>'


def _positions_table(rows: List[dict], settings) -> str:
    cols = [("Stock", "minmax(100px,1.2fr)", "L"), ("Part", "minmax(70px,.8fr)", "Lo"), ("Stop", "minmax(90px,1fr)", "R"),
            ("Bought", "minmax(80px,.9fr)", "Ro"), ("Now", "minmax(80px,.9fr)", "R"), ("Result", "minmax(70px,.7fr)", "R"),
            ("Sells", "minmax(100px,1.1fr)", "Ro")]
    cells = [[f'<span class="b">{ui.esc(h["symbol"])}</span>',
              ui.esc("Long-term" if h["part"] == "core" else h["part"].title()), _stop_cell(h),
              ui.inr(h["avg_price"], 2), ui.inr(h["ltp"], 2), _res(h["pnl"]), f'<span class="m">{ui.esc(_sells(h, settings))}</span>']
             for h in rows]
    return ui.grid_table(cols, cells, [f"/stock?symbol={h['symbol']}" for h in rows])


@st.fragment(run_every=REFRESH)
def positions_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    s = summary(ledger, book, now)
    held = views.positions(ledger, book, now)
    rk = views.risk_now(ledger, settings, book, now)
    mix = views.core_mix(settings, held)
    prob = {p["part"]: p for p in views.probation(ledger, book)}
    value = s["value"] or 1.0
    invested = sum(h["invested"] for h in held)
    open_pnl = sum(h["pnl"] for h in held)
    kp = [("Invested", ui.inr(invested), f"{invested / value * 100:.0f}% of the book", ui.TEXT),
          ("Open result", ui.inr(open_pnl, sign=True), ui.pct(open_pnl / invested * 100 if invested else 0, 1),
           ui.tone(open_pnl)),
          ("Cash", ui.inr(s["cash"]), f"{s['cash'] / value * 100:.0f}% of the book", ui.TEXT),
          ("If every stop is hit", ui.inr(rk["at_stops"], sign=True), f"{abs(rk['at_stops']) / value * 100:.1f}% of the book",
           ui.LOSS if rk["at_stops"] < 0 else ui.TEXT)]
    mix_rows = [(k.title(), "", f"{have:.0f}% · target {want:g}%",
                 ui.BRAKE if mix["total"] and abs(have - want) > mix["drift"] else "") for k, have, want in mix["rows"]]
    mix_card = ui.kcard("Long-term mix vs target", ui.rows3(
        mix_rows + [("Rebalance rule", f"when any part drifts {mix['drift']:g} points, or once a year",
                     "Due" if any(abs(h - w) > mix["drift"] for _, h, w in mix["rows"]) and mix["total"] else "Not due",
                     "")]) if mix["total"] else '<div class="ax-p">No long-term holdings in this book.</div>')
    c = settings.core
    ip = prob.get("intraday")
    plan = ui.kcard("Crash plan and step-ups", ui.rows3(
        [("Crash step 1", f"Nifty −{c.crash_first_pct:g}% from its peak: a third of the debt into equity", "Rule", ""),
         ("Crash step 2", f"Nifty −{c.crash_second_pct:g}%: another third", "Rule", "")]
        + ([("Intraday pass test", _trades_vs(ip) + " paper trades",
             "Passed" if ip["passed"] else "Not yet", ui.PROFIT if ip["passed"] else ui.BRAND)] if ip else [])))
    open_ = [h for h in held]

    with _web("positions"):
        _html(ui.page_head("Positions", "What Axon holds now, and where each would be sold"))
        _html(ui.kpis(kp))
        left, right = st.columns([2.1, 1])
        with left:
            _html(ui.kcard("Open positions", _positions_table(open_, settings) if open_ else
                           '<div class="ax-p">Nothing held right now.</div>'))
        with right:
            _html(mix_card)
            _html(plan)

    cards = "".join(
        f'<a class="ax-pcard" href="/stock?symbol={ui.esc(h["symbol"])}" target="_self">'
        f'<div class="ax-row"><span><span class="sym">{ui.esc(h["symbol"])}</span> '
        f'{ui.tag("Long-term" if h["part"] == "core" else h["part"].title(), "mute")}</span>{_res(h["pnl"])}</div>'
        f'<div class="ax-row"><span class="s">{h["quantity"]:,} @ {ui.inr(h["avg_price"], 2)} · now {ui.inr(h["ltp"], 2)}'
        f'</span><span class="s">{ui.esc(_sells(h, settings))}</span></div>'
        + (ui.rail(h["stop"], h["avg_price"], h["ltp"], h["target"]) if h["stop"] else "") + "</a>" for h in open_)
    # ---- phone: D01 open positions, or D02-D05 holdings by part, long-term mix, crash plan, rebalance
    view = _qp("view", "open", ("open", "holdings"))
    seg = ui.segmented([("Open", "/positions"), ("Holdings", "/positions?view=holdings")],
                       "Open" if view == "open" else "Holdings").replace('class="ax-seg"', 'class="ax-seg ax-segfull"')
    if view == "open":
        body = (f'<div class="ax-card"><div class="ax-cols3"><div><div class="v" style="color:{ui.tone(open_pnl)}">'
                f'{ui.inr(open_pnl, sign=True)}</div><div class="l">Open result</div></div><div><div class="v">'
                f'{ui.lakh(invested)}</div><div class="l">Invested</div></div><div><div class="v">'
                f'{ui.inr(rk["at_stops"], sign=True)}</div><div class="l">If stops hit</div></div></div></div>'
                + (cards or '<div class="ax-p">Nothing held right now.</div>'))
    else:
        pr = views.parts(ledger, settings, book, now)
        parts_card = ui.kcard("Your money in three parts", ui.rows3([
            (_part_label(r["part"]), f"{r['value'] / value * 100:.0f}% of the book · allocation {r['target_pct']:g}% · "
                                     f"{r['positions']} open · {r['mode']}", ui.inr(r["value"]), "")
            for r in pr]) + f'<div class="ax-p" style="font-size:13px">Cash {ui.inr(s["cash"])} '
                            f'({s["cash"] / value * 100:.0f}%) waits for the next trade.</div>')
        steps = ui.kcard("Pass tests", ui.rows3([
            (_part_label(q["part"]), f"{_trades_vs(q)} paper trades · net {ui.pct(q['net_pct'])} a trade",
             "Passed" if q["passed"] else "Not yet", ui.PROFIT if q["passed"] else ui.BRAND) for q in prob.values()])
            + f'<div style="margin-top:8px">{_link("What each part needs for LIVE", "/strategies?view=live")}</div>')
        core = [h for h in held if h["part"] == "core"]
        hold_rows = ui.rows3([(h["symbol"], f"{h['quantity']:,} units", ui.inr(h["value"]), "") for h in core]) if core else ""
        rebalance = ui.kcard("Next rebalance", ui.rows3([
            ("Rule", f"when any asset drifts {c.drift_points:g} points, or every {c.rebalance_days} days", "", ""),
            ("Costs", f"waits while costs are over {c.order_cost_max_pct:g}% of the order", "", ""),
            ("Now", "", "Due" if mix["total"] and any(abs(h - w) > mix["drift"] for _, h, w in mix["rows"])
             else "Not due" if mix["total"] else "Nothing held", "")]))
        body = parts_card + steps + mix_card + (ui.kcard("Long-term holdings", hold_rows) if hold_rows else "") \
            + plan + rebalance
    _phone(ui.phone_head("Positions", book), seg, body)
    _tabs("positions")


# ---------------------------------------------------------------------- WB04 / E01-E05 Safety
def _stop_card() -> str:
    return ('<div id="stop"></div>' + ui.kcard("Stop all new trades", ui.checks3([
        ("ok", "Open trades keep their stops and exits", "", ""),
        ("ok", "Long-term holdings are not sold", "", ""),
        ("bad", "No new buys in any part until you resume", "", "")])
        + '<div class="ax-p">Send <b>/kill</b> to Axon in Telegram. <b>/resume</b> lifts it; <b>/clear</b> clears an '
          'alarm halt (never a loss stop or the profit lock). This page is read-only and cannot change anything.</div>'))


@st.fragment(run_every=REFRESH)
def safety_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    sf = views.safety(ledger, settings, book, now)
    ag = views.agents_summary(ledger, now)
    fresh, fresh_kind = views.freshness(ledger, settings, cal, now)
    kill = sf["kill"]
    b = settings.brakes
    if kill.get("active"):
        banner = ui.banner3(f"New trades stopped at {str(kill.get('ts', ''))[11:16]}",
                            "The kill switch is on. Open trades keep their stops and exits; intraday still sells by "
                            f"{settings.intraday.forced_exit}.", "bad")
        resume = "Send /resume in Telegram when the checks below are clear."
    elif sf["halted"]:
        banner = ui.banner3("Intraday stopped for today",
                            "The daily loss stop or an alarm halted intraday. Swing and long-term carry on; open "
                            f"intraday trades are still sold by {settings.intraday.forced_exit}.", "bad")
        resume = "/clear in Telegram lifts an alarm halt only, never a loss stop or the profit lock."
    elif sf["level"]:
        banner = ui.banner3(f"Brake on · {sf['brakes']}", f"The book is −{sf['drawdown']:.1f}% from its peak.", "warn")
        resume = "Brakes lift by themselves as the book recovers."
    elif not ag["running"] and cal.in_session(now):
        banner = ui.banner3("Axon is not running", "No new trades until it is back. Stops are not checked while it is "
                            "down; they apply again at the next start. start_axon restarts it after a crash; a PC that is off or offline alerts "
                            "you only if the outside still-alive check is set (AXON_DEADMAN_URL).", "bad")
        resume = ""
    elif not ag["running"]:
        banner = ui.banner3("Market closed · Axon is idle", "Nothing is bought or sold until the next market day. "
                            "No brake or stop is on.", "on")
        resume = ""
    else:
        banner = ui.banner3("All clear · trading normally",
                            f"{_agents_line(ag)}. {_orders_note(ag)}", "ok")
        resume = ""
    halted = bool(kill.get("active")) or sf["halted"]
    note = ui.banner3("You don't need to do anything now",
                      "Axon keeps checking. " + resume, "on") if halted else ""
    alarms = [a for a in ledger.alerts(50) if views.alert_kind(a["message"]) == "Safety"
              and datetime.fromisoformat(a["ts"]) > now - timedelta(minutes=10)]
    allclear = ui.kcard("Risk's all-clear check", ui.checks3([
        ("ok" if ag["running"] and ag["up"] == ag["total"] else "bad", f"{ag['up']} of {ag['total']} agents running", "", ""),
        ("warn" if fresh_kind == "warn" else "ok", "Prices fresh" if fresh_kind != "warn" else fresh,
         "" if cal.in_session(now) else "market closed", ""),
        ("warn" if alarms else "ok", "No new alarm for 10 minutes", "", f"{len(alarms)} recent" if alarms else ""),
        ("ok" if sf["level"] == 0 else "warn", "No drawdown brake", "", sf["brakes"] if sf["level"] else "")]))
    limits = ui.kcard("Today's limits", ui.rows3([
        ("Intraday daily stop", f"{settings.intraday.daily_loss_stop_pct:g}% of the book",
         f"{ui.inr(sf['day_loss'])} of −{ui.inr(sf['day_limit'])}", ""),
        ("From peak", f"Brakes at −{b.halve_risk_at:g}%, −{b.no_new_entries_at:g}%, −{b.close_satellites_at:g}%",
         f"−{sf['drawdown']:.1f}%", ui.BRAKE if sf["level"] else "")]))
    lock = settings.intraday.daily_profit_lock_pct
    rules = ui.kcard("Safety rules", ui.checks3([
        ("ok", f"Intraday daily stop · {settings.intraday.daily_loss_stop_pct:g}%", "", ""),
        ("ok", f"Drawdown brakes · −{b.halve_risk_at:g} / −{b.no_new_entries_at:g} / −{b.close_satellites_at:g}%", "", ""),
        ("ok", f"Intraday sells by {settings.intraday.forced_exit}", "", ""),
        ("ok" if settings.events_file.exists() else "warn", "No entries on results days", "", ""),
        ("ok", f"Daily profit lock · {lock:g}%" if lock else "Daily profit lock off", "", ""),
        ("ok", "Risk and Compliance check every order", "", "")])
        + '<div class="ax-p" style="font-size:13px">Limits are set in .env on the PC and change only with your '
          'approval.</div>')

    with _web("safety"):
        _html(ui.page_head("Safety", "Only the Risk agent halts trading. Restarting is your call, in Telegram.",
                           ui.btn("Stop new trades", "#stop", "danger", "Send /kill to Axon in Telegram")))
        left, right = st.columns([1.55, 1])
        with left:
            _html(banner)
            if note:
                _html(note)
            _html(allclear)
            _html(_stop_card())
        with right:
            _html(limits)
            _html(rules)

    _phone(ui.phone_head("Safety", book), banner, note, allclear,
           _controls_card(ledger, settings, book, now, kill), limits, rules, _stop_card())
    _tabs("safety")


def _controls_card(ledger, settings, book, now, kill) -> str:
    """C06 Trading controls, read-only: each part's state; pausing is done in Telegram."""
    from axon.models import Part

    held = views.positions(ledger, book, now)
    day = now.astimezone(IST).date()
    rows = []
    for r in views.parts(ledger, settings, book, now):
        n = sum(1 for h in held if h["part"] == r["part"])
        if kill.get("active"):
            state, colour = "Stopped", ui.LOSS
        elif not r["target_pct"]:
            state, colour = "Off", ui.MUTED
        elif hasattr(ledger, "is_halted") and ledger.is_halted(book, Part(r["part"]), day):
            state, colour = "Stopped today", ui.BRAKE
        else:
            state, colour = "Running", ui.PROFIT
        sub = f"{r['target_pct']:g}% of capital · {n} open" if r["target_pct"] else "0% of capital in this book"
        rows.append((_part_label(r["part"]), sub, state, colour))
    return ui.kcard("Trading controls", ui.rows3(rows) + '<div class="ax-p" style="font-size:13px">Open positions '
                    'keep their stops and exits. Stop or resume new trades from Telegram (/kill, /resume).</div>')


# ---------------------------------------------------------------------- WB05 / F01 Money
@st.fragment(run_every="120s")
def money_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    m = views.money(ledger, settings, book, now)
    inc = m["income"]
    first = _first_day(ledger, book)
    gain = m["value"] - m["deposits"]
    mp = m["month_by_part"]
    kp = [(f"{book.title()} book", ui.inr(m["value"]), f"You put in {ui.inr(m['deposits'])}", ui.TEXT),
          ("Profit after costs", ui.inr(gain, sign=True), f"Since {first:%d %b}" if first else "since the start", ui.tone(gain)),
          (f"{now:%B} payout", ui.inr(inc["payout"]), f"Worked out on {_next_month_first(now)}", ui.TEXT),
          ("Tax set aside", ui.inr(m["tax_total"]), f"{m['fy']} so far · estimate", ui.TEXT)]
    payout = ui.kcard(f"{now:%B} payout", ui.rows3(
        [("Swing result (realised)", "", ui.inr(mp.get("swing", 0.0), sign=True), ui.tone(mp.get("swing", 0.0))),
         ("Intraday result (realised)", "", ui.inr(mp.get("intraday", 0.0), sign=True), ui.tone(mp.get("intraday", 0.0))),
         ("Long-term result (realised)", "", ui.inr(mp.get("core", 0.0), sign=True), ui.tone(mp.get("core", 0.0))),
         ("Net this month", "", ui.inr(inc["net"], sign=True), ui.tone(inc["net"]))])
        + '<hr class="ax-hr">' + ui.rows3([("Your payout", inc["reason"], ui.inr(inc["payout"]), ui.PROFIT if inc["payout"] else "")])
        + ('<div class="ax-p" style="font-size:13px">Paper book: the payout is worked out, but no money moves.</div>'
           if book == "paper" else ""))
    tcols = [("Kind", "minmax(150px,2fr)", "L"), ("Result", "minmax(70px,.8fr)", "R"), ("Set aside", "minmax(70px,.8fr)", "R")]
    tax = ui.kcard(f"Tax · {m['fy']} so far", ui.grid_table(tcols, [
        [f'<span class="b">{ui.esc(r["kind"])}</span>', _res(r["result"]), ui.inr(r["tax"])] for r in m["tax_rows"]])
        + '<div class="ax-p" style="font-size:13px">An estimate counted as a cost in the pass tests. Confirm with a CA.</div>')
    if m["checks"]:
        ccols = [("Day", "minmax(90px,1fr)", "L"), ("Fills", "minmax(60px,.8fr)", "L"), ("Note", "minmax(160px,2.4fr)", "Lo"),
                 ("Status", "minmax(80px,.8fr)", "R")]
        cells = [[f'<span class="b">{ui.esc(c["day"])}</span>', str(c["fills"]),
                  f'<span class="m">{ui.esc((c["note"] or "; ".join(c["problems"]))[:110])}</span>',
                  ui.tag("Problems", "bad") if c["problems"] else ui.tag("Matched" if c["fills"] else "Paper", "ok" if c["fills"] else "mute")]
                 for c in m["checks"]]
        checks = ui.grid_table(ccols, cells)
    else:
        checks = '<div class="ax-p">No checks yet. Analytics matches LIVE fills with Angel One\'s trade book after each close.</div>'
    statements = ui.kcard("Statements and checks", checks)

    with _web("money"):
        _html(ui.page_head("Money", "Payouts, tax and the daily record checks"))
        _html(ui.kpis(kp))
        left, right = st.columns([1, 1])
        with left:
            _html(payout)
        with right:
            _html(tax)
        _html(statements)
    _money_phone(m, gain, first, now, book)
    _tabs("more")


def _money_phone(m: dict, gain: float, first, now, book: str) -> None:
    """F01 Money, F02 payout, F05 tax, F06 statements and checks."""
    inc, mp = m["income"], m["month_by_part"]
    view = _qp("view", "", ("", "payout", "tax", "checks"))
    if view == "payout":
        rows = [(f"{_part_label(k)} result (realised)", "", ui.inr(mp.get(k, 0.0), sign=True), ui.tone(mp.get(k, 0.0)))
                for k in ("swing", "intraday", "core")] + [("Net this month", "", ui.inr(inc["net"], sign=True),
                                                             ui.tone(inc["net"]))]
        _phone(_back("Money", "/money"), ui.phone_head(f"{now:%B} payout", book), ui.kcard("", ui.rows3(rows)),
               ui.kcard("", ui.rows3([("Your payout", inc["reason"], ui.inr(inc["payout"]),
                                       ui.PROFIT if inc["payout"] else "")])
                        + f'<div class="ax-p" style="font-size:13px">Worked out on {_next_month_first(now)}. '
                        + ("Paper book: no money moves." if book == "paper" else "Paid to your bank by you, from "
                           "Angel One.") + "</div>"))
        return
    if view == "tax":
        rows = []
        for r in m["tax_rows"]:
            name, _, rule = r["kind"].partition(" · ")
            rows.append((name, f"{rule} · {ui.inr(r['tax'])} set aside", ui.inr(r["result"], sign=True), ui.tone(r["result"])))
        _phone(_back("Money", "/money"), ui.phone_head(f"Tax · {m['fy']} so far", book),
               '<div class="ax-p">Estimates to help you plan. Check with your CA before filing.</div>',
               ui.kcard("", ui.rows3(rows)), ui.kcard("", ui.rows3([("Total set aside", "", ui.inr(m["tax_total"]), "")])))
        return
    if view == "checks":
        rows = [(c["day"], (c["note"] or "; ".join(c["problems"]))[:110],
                 ui.tag("Problems", "bad") if c["problems"] else ui.tag("Matched" if c["fills"] else "Paper",
                                                                        "ok" if c["fills"] else "mute"))
                for c in m["checks"]]
        _phone(_back("Money", "/money"), ui.phone_head("Statements and checks", book),
               ui.banner3("Every day Axon checks its books", "In LIVE, each fill is matched with Angel One's trade book. "
                          "On paper, Axon checks its own records.", "on"),
               ui.kcard("", ui.rows3([(d, n, t, "") for d, n, t in rows]) if rows
                        else '<div class="ax-p">No checks yet.</div>'))
        return
    last = m["checks"][0] if m["checks"] else None
    check_txt = ("Problems found" if last and last["problems"] else "Books match" if last else "No checks yet")
    hero = (f'<div class="ax-heroc"><div class="l">{ui.esc(book.title())} book</div><div class="v">{ui.inr(m["value"])}'
            f'</div><div class="s">You put in {ui.inr(m["deposits"])} · profit after costs {ui.inr(gain, sign=True)}'
            + (f" since {first:%d %b}" if first else "") + "</div></div>")
    _phone(ui.phone_head("Money", book), hero, ui.kcard("", ui.menu_list([
        ("wallet", ui.PROFIT, f"{now:%B} payout", f"Worked out on {_next_month_first(now)}", ui.inr(inc["payout"]),
         "/money?view=payout"),
        ("money", ui.BRAND, "Tax", f"{m['fy']} so far · estimate", f"{ui.inr(m['tax_total'])} set aside", "/money?view=tax"),
        ("reports", ui.MUTED, "Statements and checks", check_txt, "", "/money?view=checks")])),
        '<div class="ax-p" style="font-size:13px">Adding or withdrawing money is done with Angel One, not here.</div>')


# ---------------------------------------------------------------------- WB06 / G01 Strategies and LIVE
def _approvals(ledger) -> List[dict]:
    """Learning's open proposals (reviews that name a change); you decide them on the command line."""
    if not hasattr(ledger, "messages"):
        return []
    return [m for m in ledger.messages(agent="learning", limit=200) if m["kind"] == "review"][:3]


def strategies_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    cols = views.strategy_board(ledger, book)
    prob = {p["part"]: p for p in views.probation(ledger, book)}

    def sub(r):
        p = prob.get(r["part"])
        bits = [r["part"].title()]
        if r["stage"] == "paper" and p:
            bits.append(_trades_vs(p) + " trades")
        elif r["since"]:
            bits.append(f"since {r['since'][:10]}")
        return " · ".join(bits)

    board = ui.board([{"title": c["title"], "items": [{"name": r["name"], "sub": sub(r)} for r in c["items"]],
                       "empty": {"live": "Nothing is LIVE. Every part is on paper.",
                                 "review": "Nothing has passed paper yet."}.get(c["stage"], "None.")} for c in cols])
    gate = views.modes_gate(ledger, settings, now)
    gcols = [("Part", "minmax(90px,1fr)", "L"), ("Rules passed", "minmax(90px,.8fr)", "R"),
             ("Missing", "minmax(160px,2fr)", "R")]
    cells = []
    for g in gate:
        ok = sum(1 for c in g["checks"] if c[0])
        miss = next((f"{c[1]} ({c[2]})" for c in g["checks"] if not c[0]), "nothing")
        colour = ui.PROFIT if ok == len(g["checks"]) else ui.LOSS if ok <= len(g["checks"]) // 3 else ui.BRAKE
        cells.append([f'<span class="b">{"Long-term" if g["part"] == "core" else g["part"].title()}</span>',
                      f'<b style="color:{colour}">{ok} of {len(g["checks"])}</b>', f'<span class="m">{ui.esc(miss)}</span>'])
    live = ui.kcard("LIVE readiness", ui.grid_table(gcols, cells)
                    + f'<div style="margin-top:8px">{_link("The full LIVE checklist", "/modes")}</div>')
    ap = _approvals(ledger)
    approvals = ui.kcard(f"Your approvals · {len(ap)} waiting" if ap else "Your approvals", ui.rows3(
        [(m["subject"][:70], f"{m['ts'][8:10]}/{m['ts'][5:7]} · Learning", "Review", ui.BRAND) for m in ap])
        + '<div class="ax-p" style="font-size:13px">A strategy changes stage only on your decision: '
          '<b>python -m axon strategy NAME STAGE</b>.</div>' if ap else
        '<div class="ax-p">Nothing waiting. Learning posts a review after a losing week or a brake; a stage changes '
        'only on your decision.</div>')

    with _web("strategies"):
        _html(ui.page_head("Strategies and LIVE", "Every idea moves left to right. A stage changes only on your "
                                                  "decision; LIVE also needs your written confirmation."))
        _html(board)
        left, right = st.columns([1.4, 1])
        with left:
            _html(live)
        with right:
            _html(approvals)
        with _box("lab"):
            _lab_tab(settings)
    _strategies_phone(ledger, settings, book, cols, prob, gate, ap)
    _tabs("more")


STAGE_TAG = {"candidate": ("Idea", "mute"), "paper": ("Paper", "on"), "review": ("Review", "ok"), "live": ("LIVE", "ok"),
             "retired": ("Retired", "mute")}


def _strategies_phone(ledger, settings, book, cols, prob, gate, ap) -> None:
    """G01 list, G02 one strategy, G03 the pass rules, G04 LIVE readiness, G05 your approvals."""
    from urllib.parse import quote

    stage_of = {r["name"]: c["stage"] for c in cols for r in c["items"]}
    reg = [r for c in cols for r in c["items"]]
    view = _qp("view", "", ("", "strategy", "rules", "live", "approvals"))

    def own_record(r) -> bool:  # the part's trades are this strategy's own (the learner keeps a separate record)
        return "learner" not in r["name"].lower()

    def tag(r) -> str:
        stg = stage_of.get(r["name"], r["stage"])
        p = prob.get(r["part"])
        if stg == "paper" and p and own_record(r) and p["trades"] >= p["required"] and not p["passed"]:
            return ui.tag("Failing", "bad")
        label, kind = STAGE_TAG.get(stg, (stg.title(), "mute"))
        return ui.tag(label, kind)

    def line(r) -> str:
        p = prob.get(r["part"])
        bits = [_part_label(r["part"])]
        if stage_of.get(r["name"]) in ("paper", "review") and p and own_record(r):
            bits.append(f"{_trades_vs(p)} trades")
            if p["trades"]:
                bits.append(f"{ui.pct(p['net_pct'])} a trade")
        elif stage_of.get(r["name"]) == "retired" and r["note"]:
            bits.append(r["note"][:90])
        elif r["since"]:
            bits.append(f"since {r['since'][:10]}")
        return " · ".join(bits)

    def card(r) -> str:
        return (f'<a class="ax-pcard" href="/strategies?view=strategy&name={quote(r["name"])}" target="_self">'
                f'<div class="ax-row"><span class="sym">{ui.esc(r["name"])}</span>{tag(r)}</div>'
                f'<div class="s">{ui.esc(line(r))}</div></a>')

    if view == "strategy":
        name = st.query_params.get("name", "")
        r = next((x for x in reg if x["name"] == name), None)
        if r:
            stg = stage_of.get(r["name"], r["stage"])
            steps = "".join(f'<span class="{"on" if k == stg else ""}">{t}</span>'
                            for k, t in (("candidate", "Idea"), ("paper", "Paper"), ("review", "Review"), ("live", "LIVE")))
            p = prob.get(r["part"])
            parts_ = [_back("Strategies", "/strategies"), ui.phone_head(r["name"], book),
                      f'<div class="ax-row">{tag(r)}<span class="ax-p">{ui.esc(_part_label(r["part"]))}</span></div>',
                      f'<div class="ax-p">{ui.esc(r["note"] or "")}</div>']
            if stg != "retired":
                parts_.append(f'<div class="ax-steps">{steps}</div>')
            if stg in ("paper", "review") and p and own_record(r):
                e = (_expected(settings).get(r["part"]) or {}).get("avg_net_pct")
                pf = "—" if p["pf"] in (0, float("inf")) else f"{p['pf']:.2f}"
                rules_href = f"/strategies?view=rules&part={r['part']}"
                parts_.append(ui.kcard("Paper vs backtest", ui.rows3([
                    ("Paper trades", f"{p['required']} needed before Review", str(p["trades"]), ""),
                    ("Net per trade", f"backtest expected {ui.pct(e)}" if e is not None else "no backtest figure yet",
                     ui.pct(p["net_pct"]), ui.tone(p["net_pct"])),
                    ("Profit factor", "₹ won ÷ ₹ lost, after costs", pf, "")])
                    + f'<div class="ax-p" style="font-size:13px">{ui.esc(p["reason"])}</div>'
                    + f'<div style="margin-top:8px">{_link("Check against the pass rules", rules_href)}</div>'))
            elif not own_record(r):
                parts_.append(ui.banner3("A record only", "Its paper results are kept apart and never trade: "
                                         "python -m axon learner", "on"))
            _phone(*parts_)
            return
    if view == "rules":
        from axon.evaluation import pass_test
        from axon.models import Part

        part = _qp("part", "swing", ("swing", "intraday"))
        t = pass_test(ledger, Part(part), book, live_gate=True)
        few = t.trades < t.required
        pf = "—" if t.profit_factor in (0, float("inf")) else f"{t.profit_factor:.2f}"
        k = (lambda ok: "ok" if ok else "warn" if few else "bad")
        items = [("ok" if not few else "warn", f"At least {t.required} trades", "counted on paper", str(t.trades)),
                 (k(t.net_pct >= 0.30), "Earns 0.30% or more a trade", "after every cost and estimated tax",
                  ui.pct(t.net_pct)),
                 (k(t.profit_factor > 1.3), "Profit factor above 1.3", "₹ won ÷ ₹ lost", pf),
                 (k(t.avg_net_without_best_days > 0), "Still earns without its best days",
                  "profit must not hang on a few lucky days", ui.inr(t.avg_net_without_best_days, sign=True))]
        _phone(_back("Strategies", "/strategies"), ui.phone_head(f"{_part_label(part)} · LIVE pass rules", book),
               '<div class="ax-p">Every part must pass these on paper before it can be offered for LIVE. Research '
               'also checks double costs, new data and month concentration in the backtests.</div>',
               ui.kcard("", ui.checks3(items)), ui.banner3("Passed" if t.passed else "Not yet", t.reason,
                                                          "ok" if t.passed else "on"))
        return
    if view == "live":
        rows = []
        for g in gate:
            ok = sum(1 for c in g["checks"] if c[0])
            miss = next((f"{c[1]} ({c[2]})" for c in g["checks"] if not c[0]), "all rules pass")
            colour = ui.PROFIT if ok == len(g["checks"]) else ui.LOSS if ok <= len(g["checks"]) // 3 else ui.BRAKE
            rows.append((_part_label(g["part"]), miss, f"{ok} of {len(g['checks'])} rules", colour))
        _phone(_back("Strategies", "/strategies"), ui.phone_head("LIVE readiness", book),
               ui.banner3("LIVE locked", "A part goes LIVE only when all its rules pass and you confirm it in writing. "
                          "It never switches on by itself.", "on"),
               ui.kcard("", ui.rows3(rows) + f'<div style="margin-top:8px">{_link("LIVE setup checklist", "/modes")}</div>'))
        return
    if view == "approvals":
        body = (ui.rows3([(x["subject"][:90], f"{x['ts'][8:10]}/{x['ts'][5:7]} · Learning", "Review", ui.BRAND) for x in ap])
                if ap else '<div class="ax-p">Nothing waiting.</div>')
        _phone(_back("Strategies", "/strategies"), ui.phone_head("Your approvals", book),
               '<div class="ax-p">Only you move a strategy to a new stage, retire it or turn on LIVE.</div>',
               ui.kcard("", body + '<div class="ax-p" style="font-size:13px">Decide on the PC: '
                                   '<b>python -m axon strategy NAME STAGE</b>.</div>'))
        return

    tab = _qp("tab", "active", ("active", "retired"))
    active = [r for r in reg if stage_of.get(r["name"]) != "retired"]
    retired = [r for r in reg if stage_of.get(r["name"]) == "retired"]
    labels = (f"Active {len(active)}", f"Retired {len(retired)}")
    seg = ui.segmented([(labels[0], "/strategies"), (labels[1], "/strategies?tab=retired")],
                       labels[0] if tab == "active" else labels[1]).replace('class="ax-seg"', 'class="ax-seg ax-segfull"')
    if tab == "active":
        groups = [("ON PAPER OR LIVE", [r for r in active if stage_of.get(r["name"]) in ("paper", "review", "live")]),
                  ("IDEAS", [r for r in active if stage_of.get(r["name"]) == "candidate"])]
        body = "".join(f'<div class="ax-lbl">{g}</div>' + "".join(card(r) for r in rs) for g, rs in groups if rs)
    else:
        body = "".join(card(r) for r in retired) or '<div class="ax-p">Nothing retired.</div>'
    ready = sum(1 for g in gate if g["ready"])
    _phone(ui.phone_head("Strategies", book),
           '<div class="ax-p">Every idea goes through the same steps. Only you can approve LIVE or retire one.</div>',
           seg, body or '<div class="ax-p">No strategies yet.</div>', ui.kcard("", ui.menu_list([
               ("strategies", ui.BRAND, "LIVE readiness", f"{ready} of {len(gate)} parts ready · LIVE locked", "",
                "/strategies?view=live"),
               ("learning", "#A855F7", "Your approvals", f"{len(ap)} waiting" if ap else "Nothing waiting", "",
                "/strategies?view=approvals")])))


learning_screen = strategies_screen  # the v2 name


# ---------------------------------------------------------------------- WB07 / H02 Reports and learning
REPORT_PERIODS = {"daily": ("Daily", 0), "weekly": ("Weekly", 7), "monthly": ("Monthly", 31)}


def _learned(ledger, reg: List[dict]) -> str:
    items = []
    if hasattr(ledger, "messages"):
        items = [m["subject"] for m in ledger.messages(agent="peer_review", limit=200) if m["kind"] == "finding"][:4]
    if not items:
        items = [f"{r['name']}: {r['note']}" for r in reg if r["stage"] in ("rejected", "retired") and r["note"]][:4]
    if not items:
        return '<div class="ax-p">Nothing yet.</div>'
    return '<ul class="ax-bul">' + "".join(f"<li>{ui.esc(x[:160])}</li>" for x in items) + "</ul>"


def _expected(settings) -> dict:
    from axon.expectations import load

    try:
        return load(settings.reports_dir / "expectations.json") or {}
    except (OSError, ValueError):
        return {}


@st.fragment(run_every="120s")
def reports_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    period = _qp("period", "weekly", REPORT_PERIODS)
    label, days = REPORT_PERIODS[period]
    reg = ledger.strategies() if hasattr(ledger, "strategies") else []
    day = views.last_session_day(ledger, book, now)
    start = day - timedelta(days=days)
    closed = [c for c in ledger.closed_positions(book) if start.isoformat() <= (c["exit_ts"] or "")[:10] <= day.isoformat()]
    rows = views.day_trades(ledger, book, now, period={"daily": "Today", "weekly": "Week", "monthly": "Month"}[period],
                            day=day, limit=5000)
    realised = sum(c["realized_pnl"] or 0.0 for c in closed)
    costs = sum(r["cost"] for r in rows)
    gross = realised + costs
    won = sum(1 for c in closed if (c["realized_pnl"] or 0) > 0)
    series = views.value_series(ledger, book, now, max(days, 1) + 1)
    pct = (series[-1]["value"] / series[0]["value"] - 1) * 100 if len(series) > 1 else 0.0
    peak, worst = 0.0, 0.0
    for p in series:
        peak = max(peak, p["value"])
        worst = min(worst, (p["value"] / peak - 1) * 100 if peak else 0.0)
    head = {"daily": f"{day:%a %d %b}", "weekly": f"Week to {day:%d %b}", "monthly": f"Month to {day:%d %b}"}[period]
    kp = [({"daily": "Today", "weekly": "This week", "monthly": "This month"}[period], ui.inr(realised, sign=True),
           f"{ui.pct(pct, 1)} book value", ui.tone(realised)),
          ("Trades", str(len(closed)), f"{won} made money", ui.TEXT),
          ("Costs", f"{costs / gross * 100:.0f}%" if gross > 0 else ui.inr(costs),
           "of gross profit" if gross > 0 else "no gross profit to compare", ui.BRAKE if gross > 0 and costs / gross > .25 else ui.TEXT),
          ("Worst drop", f"{worst:.1f}%".replace("-", "−"), "within limits" if worst > -settings.brakes.halve_risk_at
           else "a brake level", ui.TEXT)]
    exp = _expected(settings)
    all_closed = ledger.closed_positions(book)
    cols = [("Part", "minmax(90px,1fr)", "L"), ("Paper", "minmax(70px,.8fr)", "R"), ("Expected", "minmax(70px,.8fr)", "R"),
            ("Verdict", "minmax(120px,1.2fr)", "R")]
    cells, phone_rows = [], []
    prob = {p["part"]: p for p in views.probation(ledger, book)}
    for part in ("swing", "intraday"):
        mine = [c for c in all_closed if c["part"] == part]
        pcts = [(c["realized_pnl"] or 0) / ((c["entry_price"] or 1) * (c["quantity"] or 1)) * 100 for c in mine]
        paper = sum(pcts) / len(pcts) if pcts else None
        e = (exp.get(part) or {}).get("avg_net_pct")
        p = prob.get(part)
        if p and p["trades"] < p["required"]:
            verdict = ui.tag("Too few trades", "mute")
        elif paper is None or e is None:
            verdict = ui.tag("No comparison yet", "mute")
        elif paper >= e - 0.1:
            verdict = ui.tag("As expected" if paper > 0 else "Losing, as expected", "ok" if paper > 0 else "bad")
        else:
            verdict = ui.tag("Worse than expected", "bad")
        cells.append([f'<span class="b">{part.title()}</span>',
                      f'<span style="color:{ui.tone(paper or 0)}">{ui.pct(paper)}</span>' if paper is not None else "—",
                      ui.pct(e) if e is not None else "—", verdict])
        phone_rows.append((part.title(), f"Paper {ui.pct(paper) if paper is not None else '—'} · expected "
                                         f"{ui.pct(e) if e is not None else '—'}", verdict, ""))
    vs = ui.kcard("Each part vs what its backtest expected", ui.grid_table(cols, cells)
                  + '<div class="ax-p" style="font-size:13px">Average net result per trade, in % of the money in. '
                    'Research refreshes the expectation every week.</div>')
    seg = ui.filter_links([(v[0], f"/reports?period={k}") for k, v in REPORT_PERIODS.items()], label)
    learned = ui.kcard("What Axon learned", _learned(ledger, reg))
    with _web("reports"):
        _html(ui.page_head("Reports and learning", head, ui.btn("Evening wrap", "/wrap") + ui.btn("Morning brief", "/brief")))
        _html(seg)
        _html(ui.kpis(kp))
        left, right = st.columns([1.5, 1])
        with left:
            _html(vs)
        with right:
            _html(learned)

    # ---- phone: H02 weekly / H03 monthly (and daily)
    pseg = ui.segmented([(v[0], f"/reports?period={k}") for k, v in REPORT_PERIODS.items()], label).replace(
        'class="ax-seg"', 'class="ax-seg ax-segfull"')
    cost_line = (f"costs took {costs / gross * 100:.0f}% of gross profit" if gross > 0 else f"costs {ui.inr(costs)}")
    hero = (f'<div class="ax-card"><div class="ax-p">{ui.esc(head)}</div>'
            f'<div class="ax-big" style="color:{ui.tone(realised)}">{ui.inr(realised, sign=True)}</div>'
            f'<div class="ax-p">{ui.pct(pct, 1)} book value · worst drop {abs(worst):.1f}% from a high</div>'
            + f'<div class="ax-p">{len(closed)} trades · {won} made money · {cost_line}</div></div>')
    _phone(ui.phone_head("Reports", book), pseg, hero,
           ui.kcard("Each part vs what the backtest expected", ui.rows3(phone_rows)), learned,
           ui.kcard("", ui.menu_list([("reports", ui.BRAND, "Evening wrap", "How did today go?", "", "/wrap"),
                                      ("reports", ui.SWING, "Morning brief", "Is it a green-light day?", "", "/brief")])))
    _tabs("more")


# ---------------------------------------------------------------------- WB08 / H04 H05 H06 System
@st.fragment(run_every=REFRESH)
def system_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    v = views.agents(ledger, now)
    ag = views.agents_summary(ledger, now)
    state = {"working": ("Running", "ok"), "idle": ("Running", "ok"), "down": ("Down", "bad"), "off": ("Off", "mute"),
             "not started": ("Not started", "mute")}
    cols = [("Agent", "minmax(100px,1fr)", "L"), ("Job", "minmax(140px,1.6fr)", "Lo"), ("Last", "minmax(50px,.5fr)", "R"),
            ("Status", "minmax(90px,.8fr)", "R")]
    cells = [[f'<span class="b">{ui.esc(c["title"])}</span>', f'<span class="m">{ui.esc(SHORT_JOB.get(c["name"], c["job"]))}</span>',
              ui.esc(c["last"]), ui.tag(*state.get(c["state"], ("–", "mute")))] for c in v["cards"]]
    agents = ui.kcard(f"Agents · {ag['up']} running" if ag["running"] else "Agents · Axon not running",
                      ui.grid_table(cols, cells, ["/agents"] * len(cells)))
    today_ = now.astimezone(IST).date()
    first = (("Today", "", "09:15–15:30", "") if cal.is_trading_day(today_)
             else ("Today", cal.closed_reason(today_) or "weekend", "Closed", ui.MUTED))
    up = views.coming_up(settings, cal, now, days=14)
    calendar = ui.kcard("Market calendar", ui.rows3([first] + [
        (f"{c['day']:%a %d %b}", c["note"], c["label"], {"bad": ui.LOSS, "warn": ui.BRAKE}.get(c["kind"], ""))
        for c in up if c["day"] != today_][:6]))
    conn = views.connections(ledger, settings, cal, now)
    colours = {"ok": ui.PROFIT, "warn": ui.BRAKE, "bad": ui.LOSS, "mute": ui.MUTED}
    connections = ui.kcard("Connections and data", ui.rows3([(n, s, w, colours[k]) for n, s, w, k in conn])
                           + f'<div style="margin-top:8px">{_link("Open the activity log", "/agents")}</div>')
    with _web("system"):
        _html(ui.page_head("System", "Agents, market calendar, connections and the activity log"))
        left, right = st.columns([1.5, 1])
        with left:
            _html(agents)
        with right:
            _html(calendar)
            _html(connections)
    colour = {"ok": ui.PROFIT, "bad": ui.LOSS, "mute": ui.MUTED}
    agent_rows = [(c["title"], SHORT_JOB.get(c["name"], c["job"]), state.get(c["state"], ("–", "mute"))[0],
                   colour[state.get(c["state"], ("–", "mute"))[1]]) for c in v["cards"]]
    _phone(ui.phone_head("System", book),
           ui.kcard(f"Agents · {ag['up']} of {ag['total']} running" if ag["running"] else "Agents · Axon not running",
                    ui.rows3(agent_rows)), calendar, connections)
    _tabs("more")


# ---------------------------------------------------------------------- WB09 / H09 Settings
def me_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    s = summary(ledger, book, now)
    split = settings.capital_split
    b = settings.brakes
    lock = settings.intraday.daily_profit_lock_pct
    try:
        free = shutil.disk_usage(str(settings.db_path.resolve().anchor or ".")).free / 1e9
        disk = f"{free:.0f} GB free"
    except OSError:
        disk = "unknown"
    plan = ui.kcard("Plan", ui.rows3([
        ("Capital", "", f"{ui.inr(s['deposits'])} {book}", ""),
        ("Split", "long-term / swing / intraday", " / ".join(f"{v:g}" for v in split.values()), ""),
        ("Monthly payout", "worked out on the 1st", "rule in Money", ""),
        ("Intraday list", "", f"Top {settings.intraday_universe_top:,} NSE + BSE", "")]))
    rules = ui.kcard("Safety rules (locked)", ui.rows3([
        ("Intraday daily stop", "", f"{settings.intraday.daily_loss_stop_pct:g}% of capital", ""),
        ("Drawdown brakes", "", f"−{b.halve_risk_at:g} / −{b.no_new_entries_at:g} / −{b.close_satellites_at:g}%", ""),
        ("Intraday exit", "", settings.intraday.forced_exit, ""),
        ("Daily profit lock", "", f"{lock:g}%" if lock else "Off", ""),
        ("Results-day gate", "", "On" if settings.events_file.exists() else "Off", "")])
        + '<div class="ax-p" style="font-size:13px">To change a limit: edit .env on the PC and restart Axon. '
          'Limits change only with your approval.</div>')
    alerts = ui.kcard("Alerts", ui.kv([
        ("Telegram alerts", ui.toggle(bool(settings.telegram_token))),
        ("Every buy and sell", ui.toggle(True)),
        ("Halts and warnings · always, even at night", ui.toggle(True)),
        ("Morning brief and evening wrap", ui.toggle(True))], sep=True, raw=True)
        + '<div class="ax-p" style="font-size:13px">Switches show what is set on the PC; they cannot be changed here.</div>')
    nxt = now.year + 1
    access = ui.kcard("Access and data", ui.rows3([
        ("Dashboard access", "Tailscale: only your own signed-in devices", "Local", ""),
        ("Changes from here", "this page is read-only; Telegram has /kill, /resume, /clear", "None", ""),
        (f"NSE holidays {nxt}", "", "Loaded" if cal.has_year(nxt) else "Missing", ui.PROFIT if cal.has_year(nxt) else ui.BRAKE),
        ("Disk space", "", disk, "")]))
    with _web("settings"):
        _html(ui.page_head("Settings", "What Axon runs with. Changes to money or safety are made on the PC, "
                                       "with your approval."))
        a, c = st.columns(2)
        with a:
            _html(plan)
            _html(alerts)
        with c:
            _html(rules)
            _html(access)
    _phone(ui.phone_head("Settings", book), plan, rules, alerts, access)
    with _box("book"):
        st.selectbox("Book shown", ["paper", "live", "test"], key="book_me", index=["paper", "live", "test"].index(book),
                     on_change=lambda: st.session_state.update(book=st.session_state["book_me"]))
    _tabs("more")


# ---------------------------------------------------------------------- WB11 / H10 Alerts
ALERT_ACTION = {"Trades": ("Open trades", "/trades"), "Safety": ("Open Safety", "/safety"), "System": ("Open System", "/system")}


def alerts_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    kind = _qp("kind", "All", ("All", "Trades", "Safety", "System"))
    items = views.alerts(ledger, kind, limit=120)
    today = now.astimezone(IST).date().isoformat()
    n_today = views.alerts_unread(ledger, now)
    tagkind = {"Trades": "mute", "Safety": "bad", "System": "on"}
    rows = []
    for a in items:
        new = a["ts"][:10] == today and a["kind"] == "Safety"
        label, href = ALERT_ACTION[a["kind"]]
        when = ("Today " if a["ts"][:10] == today else f"{a['ts'][8:10]}/{a['ts'][5:7]} ") + a["ts"][11:16]
        rows.append(f'<div class="ax-al{" new" if new else ""}"><i></i>{ui.tag(a["kind"], tagkind[a["kind"]])}'
                    f'<div class="t">{ui.esc(a["title"])}</div><span class="w">{ui.esc(when)}</span>'
                    f'<a href="{href}" target="_self">{label}</a></div>')
    seg = ui.filter_links([(k, f"/alerts?kind={k}") for k in ("All", "Trades", "Safety", "System")], kind)
    sub = f"{n_today} safety alert{'s' if n_today != 1 else ''} today · halts always reach you in Telegram, day or night"
    with _web("alerts"):
        _html(ui.page_head("Alerts", sub))
        _html(seg)
        _html(ui.kcard("", "".join(rows) or '<div class="ax-p">No alerts.</div>'))
    prow = []
    for a in items[:60]:
        when = ("Today " if a["ts"][:10] == today else f"{a['ts'][8:10]}/{a['ts'][5:7]} ") + a["ts"][11:16]
        prow.append(f'<a class="ax-alp" href="{ALERT_ACTION[a["kind"]][1]}" target="_self"><div class="ax-row">'
                    f'<span class="w">{ui.esc(when)}</span>{ui.tag(a["kind"], tagkind[a["kind"]])}</div>'
                    f'<div class="t">{ui.esc(a["title"])}</div></a>')
    _phone(ui.phone_head("Alerts", book), f'<div class="ax-p">{ui.esc(sub)}</div>',
           seg.replace('class="ax-filters"', 'class="ax-filters ax-scrollx"'),
           ui.kcard("", "".join(prow) or '<div class="ax-p">No alerts.</div>'))
    _tabs("more")


# ---------------------------------------------------------------------- Market (live prices)
@st.fragment(run_every="15s")
def market_screen() -> None:
    """Live prices of the market list (up to 2,900 NSE + BSE stocks by traded value) from Axon's
    own live feed. Watching only: Axon trades its own lists; this page changes nothing."""
    import pandas as pd

    ledger, settings, cal, now, book = _ctx()
    sort = _qp("sort", "All", ("All", "Gainers", "Losers"))
    m = views.market_prices(settings, now, sort)
    if m["as_of"] is None:
        sub = ("No live prices yet. They start with Axon's live feed at 09:05 on a trading day; the full "
               "list needs tonight's stock-list build (up to 2,900 of NSE and BSE).")
    else:
        live = m["age_s"] is not None and m["age_s"] < 120 and MARKET_OPEN <= now.astimezone(IST).time() < MARKET_CLOSE
        when = f"{m['as_of']:%d %b %H:%M:%S}"
        sub = (f"{m['total']:,} stocks from Axon's live feed · {m['up']:,} up, {m['down']:,} down · "
               + (f"live, as of {when}" if live else f"last prices {when}"))
    seg = ui.filter_links([(k, f"/market?sort={k}") for k in ("All", "Gainers", "Losers")], sort)
    _html(ui.page_head("Market", sub))
    _html(seg)
    if not m["rows"]:
        return
    df = pd.DataFrame(m["rows"]).rename(columns={"symbol": "Stock", "name": "Name", "price": "Price ₹",
                                                 "change_pct": "Change %", "at": "Last trade"})
    st.dataframe(df, hide_index=True, width="stretch", height=640,
                 column_config={"Price ₹": st.column_config.NumberColumn(format="%.2f"),
                                "Change %": st.column_config.NumberColumn(format="%+.2f")})
    _html('<div class="ax-note">Prices of up to 2,900 NSE and BSE stocks, the most traded by value (a stock on both '
          'exchanges shows its NSE price). Thinner BSE-only stocks are not streamed: Angel One\'s feed takes '
          '3,000 stocks. Search with the magnifier at the table\'s top right.</div>')
    _tabs("more")


# ---------------------------------------------------------------------- H01 More (phone hub)
def more_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    s = summary(ledger, book, now)
    ag = views.agents_summary(ledger, now)
    reg = ledger.strategies() if hasattr(ledger, "strategies") else []
    paper = sum(1 for r in reg if r["stage"] == "paper")
    _html(ui.phone_head("More", book))
    _html(f'<div class="ax-heroc"><div class="l">{ui.esc(book.title())} book</div><div class="v">{ui.inr(s["value"])}'
          f'</div><div class="s">Every part on {ui.esc(book.upper())}. LIVE stays locked until you confirm it.</div></div>')
    _html('<div class="ax-h">Your system</div>' + ui.kcard("", ui.menu_list([
        ("wallet", ui.PROFIT, "Money", "Payout, tax and record checks", "", "/money"),
        ("learning", "#A855F7", "Strategies", f"{paper} in paper · LIVE readiness", "", "/strategies"),
        ("reports", ui.BRAND, "Reports", "Daily, weekly and monthly", "", "/reports"),
        ("agents", "#8B5CF6", "System", "Agents, calendar, connections",
         f'<span style="color:var(--profit)">{ag["up"]}/{ag["total"]} running</span>' if ag["running"] else "off", "/system"),
        ("alerts", ui.LOSS, "Alerts", "Every buy, sell and alarm", "", "/alerts"),
        ("market", ui.BRAND, "Market", "Live prices of 2,900 NSE and BSE stocks", "", "/market")])))
    _html('<div class="ax-h">Settings</div>' + ui.kcard("", ui.menu_list([
        ("settings", ui.MUTED, "Settings", "Plan, safety rules, alerts", "", "/me"),
        ("send", ui.PROFIT, "Telegram", "Connected · /kill and /clear work" if settings.telegram_token else "Not set", "", "/me"),
        ("reports", ui.SWING, "Morning brief and evening wrap", "Is it a green-light day? How did it go?", "", "/brief")])))
    _tabs("more")
