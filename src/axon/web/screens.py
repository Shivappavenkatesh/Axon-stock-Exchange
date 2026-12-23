"""The monitor's screens. monitor.py is the shell (page config, styles, sidebar, navigation).

Each screen is a function, built from the design-system pieces in ui.py and the data in
views.py. Web and phone share one code path: web-only parts sit in containers keyed "web_*",
phone-only parts carry the class "ax-only-phone", and the phone gets the 5-tab bar.

v2 (Figma "Axon v2 — End-to-end", MVP): buys and sells first. Phone tabs Home · Trades ·
Positions · Safety · More; Home shows today's buys and sells, Trades every order with a detail
panel (?id=), Stock a price chart with B/S markers (?symbol=).
Unlock (01) is Tailscale: only your own signed-in devices can open the monitor at all.

Read-only: no buttons, no orders, no mode changes. Links and selectors only change what is shown.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from axon.clock import IST, TradingCalendar, now_ist
from axon.config import load_settings
from axon.ledger import Ledger
from axon.portfolio import by_part, core_mix, orders, performance, summary, trades
from axon.web import ui, views

STATIC = Path(__file__).resolve().parent / "static"
REFRESH = "30s"


# ---------------------------------------------------------------------- shared
@st.cache_resource
def _ledger() -> Ledger:
    return Ledger(load_settings().db_path)


@st.cache_resource
def _calendar() -> TradingCalendar:
    return TradingCalendar.from_file(load_settings().holidays_file)


def _book() -> str:
    return st.session_state.get("book") or views.active_book(_ledger())


def _html(markup: str) -> None:
    st.markdown(markup, unsafe_allow_html=True)


def _box(name: str):
    """A design-system card that can hold Streamlit elements (charts, tables, selectors)."""
    return st.container(key=f"card_{name}")


def _web(name: str):
    """A block shown on the web layout only (hidden under 640 px)."""
    return st.container(key=f"web_{name}")


def _tabs(active: str) -> None:
    _html(ui.tabbar(active))


def _chart(c: alt.Chart) -> alt.Chart:
    c = c.properties(padding={"left": 12, "right": 4, "top": 8, "bottom": 4})  # axis labels stay inside the card
    return (c.configure(background="transparent", font="Inter")
            .configure_view(stroke=None)
            .configure_axis(labelColor=ui.MUTED, titleColor=ui.MUTED, gridColor=ui.LINE, domainColor=ui.LINE,
                            tickColor=ui.LINE, labelFontSize=12, titleFontSize=12)
            .configure_legend(labelColor=ui.MUTED, titleColor=ui.MUTED, orient="bottom", labelFontSize=12))


def _local_time(col: pd.Series) -> pd.Series:
    """IST wall-clock times as text: the chart library cannot read Arrow timestamps."""
    return pd.to_datetime(col, utc=True).dt.tz_convert("Asia/Kolkata").dt.strftime("%Y-%m-%dT%H:%M:%S")


def _kill_pill(kill: dict) -> str:
    if kill.get("active"):
        return '<div class="ax-pill alarm">● Kill switch ON · /resume in Telegram</div>'
    return '<div class="ax-pill">Kill switch off · /kill in Telegram</div>'


def _sub_line(eng: dict, now) -> str:
    bits = [f"{now:%a %d %b %Y · %H:%M} IST", eng["market"]]
    if eng["number"]:
        bits.append(f"cycle {eng['number']} of {views.CYCLES_PER_DAY}")
    return " · ".join(bits)


def _greeting(now) -> str:
    h = now.hour
    return "Good morning" if h < 12 else "Good afternoon" if h < 17 else "Good evening"


def _ctx():
    return _ledger(), load_settings(), _calendar(), now_ist(), _book()


def _hub_link(title: str, note: str, href: str, colour: str = ui.PROFIT) -> str:
    return (f'<a href="{href}" target="_self" style="text-decoration:none;color:inherit;display:block;height:100%">'
            f'<div class="ax-card" style="height:100%;justify-content:center"><div class="ax-row"><div>'
            f'<div class="ax-h">{ui.esc(title)}</div><div class="ax-note">{ui.esc(note)}</div></div>'
            f'<span style="color:{colour};font:700 var(--t-h5) var(--mono)" aria-hidden="true">›</span></div></div></a>')


def _value_chart(ledger, settings, book, now, key: str, default: str = "1W", height: int = 240) -> None:
    span = st.segmented_control("Range", ["1D", "1W", "1M", "3M"], default=default, key=key,
                                label_visibility="collapsed") or default
    days = {"1D": 1, "1W": 7, "1M": 31, "3M": 92}[span]
    series = pd.DataFrame(views.value_series(ledger, book, now, days))
    if series.empty:
        st.caption("The line starts with the first trading cycle.")
        return
    series["ts"] = _local_time(series["ts"])
    peak = float(ledger.book_state(book)["peak_nav_per_unit"] or series["value"].max())
    b = settings.brakes
    bands = pd.DataFrame([{"y": peak, "label": f"peak {peak:.2f}", "c": ui.TEXT},
                          {"y": peak * (1 - b.halve_risk_at / 100), "label": f"−{b.halve_risk_at:g}% halve risk",
                           "c": ui.BRAKE},
                          {"y": peak * (1 - b.no_new_entries_at / 100), "label": f"−{b.no_new_entries_at:g}% no buys",
                           "c": ui.BRAKE},
                          {"y": peak * (1 - b.close_satellites_at / 100), "label": f"−{b.close_satellites_at:g}% lock",
                           "c": ui.LOSS}])
    bands["ts"] = series["ts"].max()
    lo = min(series["value"].min(), bands["y"].min()) * 0.998
    hi = max(series["value"].max(), peak) * 1.002
    y = alt.Y("value:Q", title=None, scale=alt.Scale(domain=[lo, hi]))
    # a line, not a filled area: area marks render blank in Streamlit 1.55
    line = alt.Chart(series).mark_line(color=ui.PROFIT, strokeWidth=2).encode(
        x=alt.X("ts:T", title=None), y=y,
        tooltip=[alt.Tooltip("ts:T", title="time"), alt.Tooltip("value:Q", format=".3f", title="value/unit")])
    # rules span the chart with their own data (no time column), labels sit at the latest time
    rules = alt.Chart(bands[["y", "c"]]).mark_rule(strokeDash=[4, 4]).encode(y="y:Q",
                                                                              color=alt.Color("c:N", scale=None))
    labels = alt.Chart(bands).mark_text(align="right", dx=-2, dy=-8, fontSize=12, font="Inter").encode(
        y="y:Q", x="ts:T", text="label:N", color=alt.Color("c:N", scale=None))
    st.altair_chart(_chart(alt.layer(line, rules, labels).properties(height=height)), width="stretch")


# ---------------------------------------------------------------------- v2 shared: the buys-and-sells table
TRADE_COLUMNS = [("Time", "when", "64px", "L"), ("Side", "side", "64px", "L"), ("Stock", "symbol", "minmax(90px,1.2fr)", "L"),
                 ("Part", "part", "76px", "L"), ("Qty", "qty", "80px", "R"), ("Price", "price", "90px", "R"),
                 ("Value", "value", "104px", "R"), ("Result", "result", "minmax(120px,1fr)", "R")]


def _trades_href(period: str = "Today", side: str = "All", part: str = "All", pid=None) -> str:
    q = f"/trades?period={period}&side={side}&part={part}"
    return q + (f"&id={pid}" if pid else "")


def _with_links(rows, period="Today", side="All", part="All"):
    for r in rows:
        r["href"] = _trades_href(period, side, part, r["position_id"]) if r["position_id"] else ""
    return rows


def _session_label(day, now) -> str:
    return "Today" if day == now.astimezone(IST).date() else f"Last session · {day:%a %d %b}"


def _qp(name: str, default: str, allowed) -> str:
    v = st.query_params.get(name, default)
    return v if v in allowed else default


# ---------------------------------------------------------------------- Home (web and phone)
@st.fragment(run_every=REFRESH)
def home_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    eng = views.engine(ledger, cal, now, settings.cycle_minutes)
    s = summary(ledger, book, now)
    parts = views.parts(ledger, settings, book, now)
    day = views.last_session_day(ledger, book, now)
    rows = _with_links(views.day_trades(ledger, book, now, day=day))
    ts = views.trade_summary(rows)
    held = views.positions(ledger, book, now)
    t = views.today(ledger, settings, book, now)
    ret = s["return_pct"]
    label = _session_label(day, now)
    kp = [("Book value", ui.inr(s["value"]), f"{'▲' if ret >= 0 else '▼'} {abs(ret):.2f}% since start",
           ui.tone(ret) if ret else ui.TEXT),
          ("Today", ui.inr(s["today_pnl"], sign=True), ui.pct(s["today_pct"]), ui.tone(s["today_pnl"])),
          ("Open P&L", ui.inr(t["open_pnl"], sign=True), f"{len(held)} positions", ui.tone(t["open_pnl"])),
          (f"Buys · sells ({'today' if label == 'Today' else f'{day:%d %b}'})", f"{ts['buys']} · {ts['sells']}",
           f"{ts['stocks']} stocks · {ui.lakh(ts['bought'])} bought", ui.TEXT)]
    nxt = views.next_up(ledger, settings, cal, book, now)
    ag = views.agents_summary(ledger, now)

    # ---- phone
    _html('<div class="ax-only-phone"><div class="ax-stack">'
          f'<div class="ax-row"><div><div class="ax-sub">{now:%a %d %b · %H:%M}</div>'
          f'<div class="ax-title">{_greeting(now)}</div></div>{ui.chip(book.upper())}</div>'
          + ui.kpis(kp[:2])
          + ui.card(f"Buys & sells · {label}", ui.trade_rows_phone(rows[:8], "No buys or sells yet."),
                    right=f'<a class="ax-link" href="{_trades_href()}" target="_self">All ›</a>')
          + ui.card("Next up", ui.next_up(nxt))
          + "</div></div>")

    # ---- web
    with _web("home"):
        pills = [ui.mode_pill(p["part"], p["mode"]) for p in parts] + [_kill_pill(ledger.kill_switch())]
        _html(ui.header(f"{_greeting(now)}", "Mission control · " + _sub_line(eng, now), pills))
        _html(ui.kpis(kp))
        left, right = st.columns([2.2, 1])
        with left, _box("buys_sells"):
            more = len(rows) - 12
            _html(ui.title_block(f"Buys & sells · {label}",
                                 f"{ts['buys']} buys, {ts['sells']} sells. Tap a row for why Axon bought and sold.",
                                 right=f'<a class="ax-link" href="{_trades_href()}" target="_self">'
                                       f'{"All " + str(len(rows)) if more > 0 else "Trades"} ›</a>')
                  + ui.trade_table(rows[:12], TRADE_COLUMNS, empty="No buys or sells yet. Axon trades from 09:30."))
        with right:
            with _box("home_value"):
                _html(ui.title_block("Value per unit", "Only trading moves this line."))
                _value_chart(ledger, settings, book, now, "range_home", default="1D", height=180)
            _html(ui.card("Next up", ui.next_up(nxt)))
            _html(_hub_link("Agents", f"{ag['up']} of {ag['total']} heard from just now" if ag["running"]
                            else "Axon not running", "/agents", ui.PROFIT if ag["up"] == ag["total"] else ui.BRAKE))
        with _box("home_positions"):
            _html(ui.title_block(f"Open positions · {len(held)}", "Tap a stock for its chart with Axon's buys and sells.",
                                 right=f'<a class="ax-link" href="/positions" target="_self">Positions ›</a>')
                  + (ui.positions_table(held, link="/stock?symbol={symbol}") if held
                     else '<div class="ax-note">No open positions.</div>'))
        _html(ui.strip(views.status_strip(ledger, settings, cal, now)))
    _tabs("home")


mission_control = home_screen  # the v1 name


# ---------------------------------------------------------------------- Trades: every buy and sell, with the detail
@st.fragment(run_every=REFRESH)
def trades_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    period = _qp("period", "Today", views.PERIODS)
    side = _qp("side", "All", ("All", "BUY", "SELL"))
    part = _qp("part", "All", ("All", "core", "swing", "intraday"))
    try:
        pid = int(st.query_params.get("id", 0)) or None
    except ValueError:
        pid = None
    day = views.last_session_day(ledger, book, now)
    rows = _with_links(views.day_trades(ledger, book, now, period=period, side=side, part=part, day=day),
                       period, side, part)
    ts = views.trade_summary(rows)
    when = _session_label(day, now) if period == "Today" else {"Week": "Last 7 days", "Month": "Last 31 days",
                                                                "All": "Since the start"}[period]
    _html(ui.header("Trades", f"Every buy and sell · {when} · {book} book", [ui.chip(book.upper())]))
    _html('<div class="ax-row" style="flex-wrap:wrap;gap:var(--s-sm);justify-content:flex-start">'
          + ui.segmented([(p, _trades_href(p, side, part)) for p in views.PERIODS], period)
          + ui.filter_links([("All", _trades_href(period, "All", part)), ("BUY", _trades_href(period, "BUY", part)),
                             ("SELL", _trades_href(period, "SELL", part))], side)
          + ui.filter_links([(p, _trades_href(period, side, p)) for p in ("All", "core", "swing", "intraday")], part)
          + "</div>")
    _html(ui.kpis([("Buys", str(ts["buys"]), ui.inr(ts["bought"]), ui.PROFIT),
                   ("Sells", str(ts["sells"]), ui.inr(ts["sold"]), ui.LOSS),
                   ("Trades closed", str(ts["closed"]), f"{ts['stocks']} stocks", ui.TEXT)]))
    detail = views.trade_detail(ledger, pid, now) if pid else None
    if detail is not None:
        _html('<div class="ax-only-phone">' + _detail_html(detail) + "</div>")
    with _web("trades_table"):
        table, side_col = st.columns([2.2, 1])
        with table, _box("trades_all"):
            _html(ui.title_block(f"{len(rows)} orders", "Newest first. Buy and sell of one trade light up together.")
                  + ui.trade_table(rows, TRADE_COLUMNS, selected=pid, empty="No buys or sells for this filter."))
        with side_col:
            if detail is not None:
                _html(_detail_html(detail))
            else:
                _html(ui.card("Trade detail", '<div class="ax-note">Tap a row to see why Axon bought, what Risk and '
                              'Compliance said, why it sold, and what it cost.</div>'))
    _html('<div class="ax-only-phone">' + ui.card(f"{len(rows)} orders", ui.trade_rows_phone(
        rows, "No buys or sells for this filter.")) + "</div>")
    _tabs("trades")


def _detail_html(d: dict) -> str:
    status = "open" if d["open"] else f"closed {(d['exit_ts'] or '')[8:10]}/{(d['exit_ts'] or '')[5:7]} " \
                                      f"{(d['exit_ts'] or '')[11:16]}"
    head = (f'<div class="ax-row"><div><div class="ax-title" style="font-size:var(--t-h5)">{ui.esc(d["symbol"])}</div>'
            f'<div class="ax-sub">{d["quantity"]:,} shares · {ui.esc(d["part"])} · {ui.esc(status)}</div></div>'
            f'<div style="text-align:right"><div class="ax-num" style="color:{ui.tone(d["net"])}">'
            f'{ui.inr(d["net"], sign=True)}</div><div class="ax-note">net after costs</div></div></div>')
    steps = "".join(f'<div class="ax-check" style="grid-template-columns:52px 1fr auto"><span>{ui.side_badge(x["side"])}</span><span>{ui.esc(x["text"])} · '
                    f'<span class="ax-note">{ui.esc(x["reason"])}</span></span><span class="r">{ui.esc(x["time"])}'
                    f'</span></div>' for x in d["steps"])
    if d["verdicts"]:
        checks = ui.rules_list([(v["who"], v["reason"] or f"checked at {v['time']}", v["decision"], v["colour"])
                                for v in d["verdicts"]])
    else:
        checks = ('<div class="ax-note">No Risk/Compliance record for this buy (the checks were added on 22 Dec; '
                  'sells and earlier buys have none).</div>')
    why = ui.esc(d["why"] or "signal recorded at entry")
    plan = []
    if d["stop"]:
        plan.append(("Stop-loss", f"{d['stop']:,.2f}"))
    if d["target"]:
        plan.append(("Target", f"{d['target']:,.2f}"))
    if not d["open"]:
        plan.append((f"Sold: {d['exit_reason']}", f"{(d['exit_price'] or 0):,.2f}"))
    plan += [("Costs", ui.inr(d["costs_actual"], 2)), ("Est. tax", ui.inr(d["tax"], 2)),
             ("Kept after est. tax", ui.inr(d["kept"], 2, sign=True))]
    links = (f'<div class="ax-row"><a class="ax-link" href="/stock?symbol={ui.esc(d["symbol"])}" target="_self">'
             f'Chart ›</a><a class="ax-link" href="/replay?id={d["id"]}" target="_self">Full replay ›</a></div>')
    return ui.card("", head + '<div class="ax-eyebrow">Orders</div>' + steps
                   + f'<div class="ax-eyebrow">Why it bought</div><div class="ax-body">{why}</div>'
                   + '<div class="ax-eyebrow">Checks before the buy</div>' + checks
                   + '<div class="ax-eyebrow">Exit plan and money</div>' + ui.kv_list(plan) + links)


# ---------------------------------------------------------------------- 02 Morning brief
@st.fragment(run_every="60s")
def brief_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    b = views.brief(ledger, settings, cal, book, now)
    ir = views.intraday_rules(settings)
    colour = ui.PROFIT if b["green"] else ui.BRAKE
    _html(ui.header("Morning brief", f"{now:%A %d %B} · {book} book", [ui.chip(book.upper())]))
    filt = "".join(f'<div class="ax-note">{ui.esc(k.title())}: {ui.esc(v)}</div>' for k, v in b["filters"].items())
    _html(f'<div class="ax-hero"><div class="ax-eyebrow">Today</div><div class="ax-title" style="color:{colour};'
          f'margin:var(--s-xs) 0">{ui.esc(b["verdict"])}</div>'
          f'<div class="ax-body">Axon decides on its own: the core at 10:00, intraday {ir["entry_start"]}–'
          f'{ir["entry_end"]} ({ui.esc(ir["short"])}), swing at 15:15. '
          f'Nothing here needs you; /kill in Telegram stops new trades.</div>{filt}</div>')
    a, c = st.columns([1, 1.2])
    with a:
        _html(ui.card("Pre-flight", ui.checklist(b["checks"])))
        _html(ui.card("Modes", ui.legend([(f"{p['part'].title()} {p['target_pct']:g}%", ui.PART_COLOUR[p["part"]],
                                           ui.inr(p["value"]), p["mode"]) for p in b["modes"]])))
    with c:
        colours = {"done": ui.FAINT, "next": ui.PROFIT, "pending": ui.BRAKE, "later": ui.CORE, "closed": ui.FAINT}
        words = {"done": "done", "next": "next", "pending": "due now", "later": "", "closed": "market closed"}
        _html(ui.card("Today's plan", ui.feed([{"time": p["time"], "title": p["text"], "sub": words[p["state"]],
                                                "colour": colours[p["state"]]} for p in b["plan"]])))
    _tabs("more")


# ---------------------------------------------------------------------- 05 Trade X-ray / W2 Trade replay
def replay_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    _html(ui.header("Trade replay", "Why Axon bought, why it sold, and what it cost.", [ui.chip(book.upper())]))
    items = views.trade_list(ledger, book, now)
    if not items:
        st.info("No trades yet. Each trade gets an X-ray here: the signal, the exit plan and a cost receipt.")
        _tabs("trades")
        return
    ids = [i["id"] for i in items]
    try:
        wanted = int(st.query_params.get("id", ids[0]))
    except ValueError:
        wanted = ids[0]
    labels = {i["id"]: f"{i['label']} · {ui.inr(i['pnl'], sign=True)}" for i in items}
    pick = st.selectbox("Trade", ids, index=ids.index(wanted) if wanted in ids else 0,
                        format_func=lambda i: labels[i], key="replay_pick")
    x = views.xray(ledger, pick)
    if x is None:
        st.warning("That trade is not in the ledger.")
        return
    status = "open" if x["open"] else f"closed {x['exit_ts'][5:16].replace('T', ' ')}"
    centre, side = st.columns([2.1, 1.2])
    with centre:
        with _box("replay_chart"):
            head = (f'<div class="ax-row"><div><div class="ax-title" style="font-size:var(--t-h5)">{ui.esc(x["symbol"])}'
                    f' · {x["quantity"]:,} shares · {ui.esc(x["part"])}</div><div class="ax-sub">in '
                    f'{x["entry_price"]:,.2f} at {x["entry_ts"][11:16]} · {ui.esc(status)}</div></div>'
                    f'<div class="ax-num" style="color:{ui.tone(x["net"])}">{ui.inr(x["net"], sign=True)} net</div></div>')
            _html(head)
            marks = pd.DataFrame(x["marks"])
            if marks.empty:
                st.caption("Prices for this trade are recorded every cycle from today on.")
            else:
                marks["ts"] = _local_time(marks["ts"])
                levels = [("entry", x["entry_price"], ui.TEXT)]
                if x["stop"]:
                    levels.append(("stop", x["stop"], ui.LOSS))
                if x["target"]:
                    levels.append(("target", x["target"], ui.PROFIT))
                if x["exit_price"]:
                    levels.append(("exit", x["exit_price"], ui.CORE))
                lv = pd.DataFrame(levels, columns=["label", "y", "c"])
                lv["ts"] = marks["ts"].max()
                lo = min(marks["price"].min(), lv["y"].min()) * 0.995
                hi = max(marks["price"].max(), lv["y"].max()) * 1.005
                line = alt.Chart(marks).mark_line(color=ui.SWING, strokeWidth=2).encode(
                    x=alt.X("ts:T", title=None), y=alt.Y("price:Q", title=None, scale=alt.Scale(domain=[lo, hi])),
                    tooltip=[alt.Tooltip("ts:T", title="time"), alt.Tooltip("price:Q", format=",.2f")])
                rules = alt.Chart(lv).mark_rule(strokeDash=[5, 4]).encode(y="y:Q", color=alt.Color("c:N", scale=None))
                text = alt.Chart(lv).mark_text(align="right", dy=-8, fontSize=12, font="Inter").encode(
                    y="y:Q", x="ts:T", text="label:N", color=alt.Color("c:N", scale=None))
                st.altair_chart(_chart(alt.layer(line, rules, text).properties(height=300)), width="stretch")
    with side:
        why = [(True, x["why"] or "signal recorded at entry", "")]
        if x["sector"]:
            why.append((True, f"Sector: {x['sector']}", ""))
        plan = []
        if x["stop"]:
            plan.append((True, "Stop-loss", f"{x['stop']:,.2f}"))
        if x["target"]:
            plan.append((True, "Target", f"{x['target']:,.2f}"))
        if not x["open"]:
            plan.append((True, f"Sold: {x['exit_reason']}", f"{(x['exit_price'] or 0):,.2f}"))
        _html(ui.card("Why it bought", ui.checklist(why) + ('<div class="ax-eyebrow">'
                                                             'Exit plan</div>' + ui.checklist(plan) if plan else "")))
        totals = [("Total costs", f"{ui.inr(x['costs_actual'], 2)}"),
                  ("Gross P&L" if not x["open"] else "Open P&L", ui.inr(x["gross"], 2, sign=True)),
                  ("Net after costs", ui.inr(x["net"], 2, sign=True)),
                  ("Est. tax", ui.inr(x["tax"], 2)), ("Kept after est. tax", ui.inr(x["kept"], 2, sign=True))]
        _html(ui.receipt([("Order", "expected", "actual")] + x["receipt"], totals, "Receipt · expected vs actual"))
        _html('<div class="ax-note">Tax is an estimate for the pass tests; confirm the treatment with your CA.</div>')
    _tabs("trades")


# ---------------------------------------------------------------------- 06 Safety
@st.fragment(run_every=REFRESH)
def safety_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    sf = views.safety(ledger, settings, book, now)
    _html(ui.header("Safety", "Everything that can stop Axon, in one place.", [ui.chip(book.upper())]))
    kill = sf["kill"]
    if kill.get("active"):
        _html(ui.banner(f'● Kill switch is ON since '
              f'{ui.esc(str(kill.get("ts", ""))[:16].replace("T", " "))}: no new entries. Stops and exits still run. '
              f'Send /resume in Telegram to clear.', alarm=True))
    else:
        _html(ui.banner('<span>Kill switch is <b style="color:var(--profit)">OFF</b>: Axon may enter trades</span>'
                        '<span class="ax-mono" style="color:var(--loss)">send /kill in Telegram to stop all new trades'
                        '</span>'))
    a, b = st.columns([1.4, 1])
    with a:
        _html(ui.card("Brake ladder", ui.ladder(sf["rungs"]),
                      right=f'<span class="ax-sub">peak {(sf["peak"] or 100):.2f}</span>'))
    with b:
        used = sf["day_used_pct"]
        colour = ui.LOSS if used >= 100 else ui.BRAKE if used > 0 else ui.PROFIT
        _html(ui.card("Intraday daily stop", ui.bar(used, colour)
                      + f'<div class="ax-note">Stops new intraday buys for the day at '
                        f'a {settings.intraday.daily_loss_stop_pct:g}% loss. Resets tomorrow.'
                      + (" <b style='color:var(--loss)'>Stopped for today.</b>" if sf["halted"] else "") + "</div>",
                      right=f'<span class="ax-sub">{ui.inr(sf["day_loss"])} / −{ui.inr(sf["day_limit"])}</span>'))
        _html(_risk_card(views.risk_now(ledger, settings, book, now)))
    _html(ui.card("Rules today", ui.rules_list(views.rules_today(ledger, settings, cal, book, now)),
                  note="Stop new trades: send /kill in Telegram. Resume: /resume. This page cannot change anything."))
    _html(ui.strip(views.status_strip(ledger, settings, cal, now)))
    _tabs("safety")


# ---------------------------------------------------------------------- 07 Modes and the go-live gate
def modes_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    _html(ui.header("Modes", "Each part runs on its own. Going live needs every check below; trading stays on paper until you confirm.", [ui.chip(book.upper())]))
    cols = st.columns(3)
    for col, m in zip(cols, views.modes_gate(ledger, settings, now)):
        with col:
            ready = ("Ready for LIVE" if m["ready"] else "Not ready for LIVE")
            _html(ui.card(f"{m['part'].title()} · {m['target_pct']:g}%",
                          ui.bar(min(100.0, m["days"] / settings.paper_run_days * 100), ui.PART_COLOUR[m["part"]])
                          + f'<div class="ax-note">{m["days"]} of '
                            f'{settings.paper_run_days} days on paper · {ready}</div>' + ui.checklist(m["checks"]),
                          right=ui.chip(m["mode"], ui.MODE_COLOUR.get(m["mode"], ui.MUTED))))
    _html(ui.card("Changing a mode", '<div class="ax-body">Modes change only on the PC, never from this page: '
                  '<span class="ax-mono">python -m axon mode &lt;part&gt; &lt;mode&gt;</span>. Going LIVE asks you '
                  'to type a confirmation, and stays blocked while the static IP is not set.</div>'))
    _tabs("more")


# ---------------------------------------------------------------------- 08 Alerts inbox
def alerts_screen() -> None:
    ledger = _ledger()
    _html(ui.header("Alerts", "Everything Axon told you, newest first. Telegram gets the same messages.", []))
    kind = st.segmented_control("Show", ["All", "Trades", "Safety", "System"], default="All", key="alert_kind",
                                label_visibility="collapsed") or "All"
    _html(ui.card("", ui.feed(views.alerts(ledger, kind, limit=120), wide_time=True)))
    _tabs("more")


# ---------------------------------------------------------------------- 09 Evening wrap
@st.fragment(run_every="120s")
def wrap_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    w = views.wrap(ledger, settings, book, now)
    _html(ui.header("Evening wrap", f"{w['day']:%A %d %B} · {book} book", [ui.chip(book.upper())]))
    made = w["day_pnl"]
    vs = (f" · Nifty 50 {ui.pct(w['nifty_day_pct'])}" if w["nifty_day_pct"] is not None else "")
    _html(f'<div class="ax-hero"><div class="ax-eyebrow">{"You made" if made >= 0 else "Today"}</div>'
          f'<div class="ax-display" style="color:{ui.tone(made)};margin:var(--s-xs) 0">{ui.inr(made, sign=True)}</div>'
          f'<div class="ax-body">{ui.pct(w["day_pct"])} on the book{ui.esc(vs)} · value {ui.inr(w["value"])}</div></div>')
    _html(ui.tiles([("Realised", ui.inr(w["realised"], sign=True), f"{w['closed']} closed", ui.tone(w["realised"])),
                    ("Open P&L", ui.inr(w["open_pnl"], sign=True), "on holdings", ui.tone(w["open_pnl"])),
                    ("Costs", ui.inr(w["costs_actual"]), f"expected {ui.inr(w['costs_expected'])}", ui.BRAKE),
                    ("Orders", str(len(w["fills"])), "filled today", ui.TEXT)], min_width=150))
    a, b = st.columns([1.2, 1])
    with a:
        fills = [{"time": o["ts"][11:16], "title": f"{o['side']} {o['filled_quantity'] or o['quantity']:,} "
                                                   f"{o['symbol'].replace('-EQ', '')} @ {(o['fill_price'] or 0):,.2f}",
                  "sub": f"{o['part']} · {o['reason'] or ''}", "colour": ui.PROFIT if o["side"] == "BUY" else ui.CORE}
                 for o in w["fills"]]
        _html(ui.card("What Axon did", ui.feed(fills)))
    with b:
        rows = []
        if w["best"]:
            rows.append(("Best holding", f"{w['best']['symbol']} {ui.pct(w['best']['pnl_pct'])}"))
        if w["worst"]:
            rows.append(("Weakest holding", f"{w['worst']['symbol']} {ui.pct(w['worst']['pnl_pct'])}"))
        for p in w["probation"]:
            rows.append((f"{p['part'].title()} probation", f"{p['trades']} / {p['required']} trades"))
        _html(ui.card("Scorecard", ui.kv_list(rows)))
    with st.expander("Full daily report"):
        st.markdown(w["markdown"])
    _tabs("more")


# ---------------------------------------------------------------------- 10 Month-end income
def income_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    inc = views.income(ledger, settings, book, now)
    _html(ui.header(f"{inc['month_name']} income", "Half of swing and intraday's net profit, paid at month end.",
                    [ui.chip(book.upper())]))
    due = inc["payout"] > 0
    _html(f'<div class="ax-hero"><div class="ax-eyebrow">Net profit so far (swing + intraday, after costs and tax)'
          f'</div><div class="ax-display" style="color:{ui.tone(inc["net"])};margin:var(--s-xs) 0">'
          f'{ui.inr(inc["net"], sign=True)}</div><div class="ax-body">'
          + (f'Payout if the month ended today: <b>{ui.inr(inc["payout"])}</b>; {ui.inr(inc["reinvest"])} stays invested.'
             if due else ui.esc(inc["reason"].capitalize() + ".")) + "</div></div>")
    a, b = st.columns([1, 1])
    with a:
        _html(ui.card("Daily moves this month", '<div class="ax-heat">'
                      + "".join(f'<div style="color:{ui.MUTED};aspect-ratio:auto">{d}</div>' for d in "MTWTFSS")
                      + "</div>" + ui.heatmap(inc["grid"]),
                      note=f"{inc['up_days']} of {inc['trading_days']} trading days up"))
    with b:
        rules = [("Pays out", "50% of net profit"), ("Only when", "the book is within 5% of its peak"),
                 ("Losing months", "not made up from the core"), ("Recorded", "when you confirm it on the PC")]
        _html(ui.card("The rule", ui.kv_list(rules)))
        _html(ui.card("Savings", f'<div class="ax-body">{ui.esc(inc["savings"])}</div>'))
        if inc["payouts"]:
            _html(ui.card("Payouts", ui.kv_list([(p["ts"][:10], ui.inr(p["amount"])) for p in inc["payouts"]])))
    _tabs("more")


# ---------------------------------------------------------------------- Reports hub
@st.fragment(run_every="120s")
def reports_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    _html(ui.header("Reports", "Briefs, wraps, alerts, performance and allocation.", [ui.chip(book.upper())]))
    _html(ui.grid([_hub_link(t, n, h) for t, n, h in [("Morning brief", "Is it a green-light day?", "/brief"),
                                                       ("Evening wrap", "How today went", "/wrap"),
                                                       ("Alerts", "Everything Axon told you", "/alerts"),
                                                       ("Income", "Month-end payout", "/income")]], four=True))
    tab_perf, tab_alloc, tab_orders, tab_lab = st.tabs(["Performance", "Allocation", "Orders", "Lab"])
    with tab_lab:
        _lab_tab(settings)
    with tab_perf:
        perf = performance(ledger, book)
        if len(perf["days"]) < 2:
            st.info("The performance chart starts after two trading days (one point per daily close).")
        else:
            pf = pd.DataFrame({"day": perf["days"], "Axon": perf["axon"], "Nifty 50": perf["nifty"]})
            pf = pf.melt("day", var_name="series", value_name="value").dropna()
            with _box("perf"):
                _html(ui.title_block("Axon against the Nifty 50", "Both start at 100."))
                st.altair_chart(_chart(alt.Chart(pf).mark_line(strokeWidth=2).encode(
                    x=alt.X("day:T", title=None), y=alt.Y("value:Q", title=None, scale=alt.Scale(zero=False)),
                    color=alt.Color("series:N", title=None, scale=alt.Scale(range=[ui.PROFIT, ui.CORE])))
                    .properties(height=260)), width="stretch")
    with tab_alloc:
        c1, c2 = st.columns(2)
        parts_df = pd.DataFrame(by_part(ledger, book, now, settings.capital_split))
        alloc = parts_df.melt(id_vars="part", value_vars=["target_pct", "actual_pct"], var_name="kind",
                              value_name="pct")
        alloc["kind"] = alloc["kind"].map({"target_pct": "Target", "actual_pct": "Now"})
        bars = dict(color=alt.Color("kind:N", title=None, scale=alt.Scale(range=[ui.PROFIT, ui.FAINT],
                                                                          domain=["Now", "Target"])))
        with c1, _box("alloc"):
            _html(ui.title_block("Parts of the book: now against target"))
            st.altair_chart(_chart(alt.Chart(alloc).mark_bar(cornerRadius=4).encode(
                x=alt.X("part:N", title=None), xOffset="kind:N", y=alt.Y("pct:Q", title="%"), **bars)
                .properties(height=220)), width="stretch")
        roles = {}
        try:
            from axon.strategies.core import load_core_assets

            roles = {i.symbol: r for r, i in load_core_assets(settings.core_assets_file).by_role().items()}
        except Exception:  # noqa: BLE001
            pass
        mix = core_mix(ledger, book, roles, settings.core)
        mix_df = pd.DataFrame([{"asset": k, "Now": v["actual_pct"], "Target": v["target_pct"]}
                               for k, v in mix.items()]).melt(id_vars=["asset"], var_name="kind", value_name="pct")
        with c2, _box("mix"):
            _html(ui.title_block("Core mix: equity, gold, debt"))
            st.altair_chart(_chart(alt.Chart(mix_df).mark_bar(cornerRadius=4).encode(
                x=alt.X("asset:N", title=None, sort=["equity", "gold", "debt"]), xOffset="kind:N",
                y=alt.Y("pct:Q", title="%"), **bars).properties(height=220)), width="stretch")
    with tab_orders:
        od = orders(ledger, book)
        if od:
            df = pd.DataFrame(od)[["ts", "part", "side", "symbol", "quantity", "price", "costs", "status", "reason"]]
            df["ts"] = df["ts"].str[:16].str.replace("T", " ")
            st.dataframe(df, hide_index=True, width="stretch")
        else:
            st.info("No orders yet.")
    _tabs("more")


# ---------------------------------------------------------------------- Me / Settings
def _lab_tab(settings) -> None:
    """The lab book (axon/lab.py): every signal taken with no limits, grouped by what the
    paper book did with it, so each rule shows what the trades it stopped would have made."""
    from pathlib import Path

    from axon.lab import default_path, report

    if not settings.lab:
        st.info("The lab book is off (AXON_LAB=false).")
        return
    path = settings.lab_db_path or default_path(Path(settings.db_path))
    if not Path(path).exists():
        st.info("The lab book starts with the next trading cycle.")
        return
    rep = report(Ledger(path))
    _html(ui.title_block("Lab book: every signal, no limits",
                         f"{rep['closed']} closed, {rep['open']} open. Same prices, fills and costs as paper; "
                         "a rule earns its place when the trades it stopped lose money."))
    if not rep["rows"]:
        st.info("No closed lab trades yet.")
        return
    df = pd.DataFrame(rep["rows"]).rename(columns={"part": "Part", "paper": "Paper book did", "trades": "Trades",
                                                   "win_pct": "Win %", "avg_r": "Avg R", "net": "Net ₹"})
    df["Paper book did"] = df["Paper book did"].replace({"all": "ALL SIGNALS"})
    st.dataframe(df, hide_index=True, width="stretch")


def me_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    _html(ui.header("Settings", "Your book, your rules and how this monitor is reached.", [ui.chip(book.upper())]))
    a, b = st.columns([1, 1])
    with a:
        _html(ui.card("", ui.kv_list([("Modes and the go-live gate", "open"), ("Income", "open"),
                                      ("Alerts", "open")], links=["/modes", "/income", "/alerts"])))
        split = " / ".join(f"{v:g}" for v in settings.capital_split.values())
        b_ = settings.brakes
        _html(ui.card("Rules in force", ui.kv_list([
            ("Capital split core / swing / intraday", f"{split}%"),
            ("Brakes", f"−{b_.halve_risk_at:g} / −{b_.no_new_entries_at:g} / −{b_.close_satellites_at:g}%"),
            ("Intraday strategy", views.intraday_rules(settings)["name"]),
            ("Intraday rule", views.intraday_rules(settings)["rule"]),
            ("Intraday", f"{settings.intraday.max_trades_per_day or 'no limit on'} trades a day, stop at "
                         f"{settings.intraday.daily_loss_stop_pct:g}% loss"),
            ("Paper run before LIVE", f"{settings.paper_run_days} days"),
            ("Monthly income for the savings rate", ui.inr(settings.monthly_income) if settings.monthly_income
             else "not set"),
        ])))
    with b:
        st.selectbox("Book shown", ["paper", "live", "test"], key="book_me",
                     index=["paper", "live", "test"].index(book),
                     on_change=lambda: st.session_state.update(book=st.session_state["book_me"]))
        _html(ui.card("This monitor", '<div class="ax-body">Read-only: it shows what Axon does and cannot place '
                      'orders or change anything. Your phone reaches it through Tailscale, which only your own '
                      'signed-in devices can use. Rules change in <span class="ax-mono">.env</span> on the PC.</div>'))
    _tabs("more")


# ---------------------------------------------------------------------- 12 The agents
def _agent_card(c: dict) -> str:
    rows = "".join(f'<div class="ax-check"><span class="i" style="color:{c["accent"]}">·</span>'
                   f'<span>{ui.esc(k)}</span><span class="r">{ui.esc(v)}</span></div>' for k, v in c["counts"])
    err = (f'<div class="ax-note" style="color:var(--loss)">last error: {ui.esc(c["last_error"][:160])}</div>'
           if c["last_error"] else "")
    body = (f'<div class="ax-note">{ui.esc(c["job"])}</div>'
            f'<div class="ax-body" style="margin:6px 0"><b>{ui.esc(c["line"])}</b></div>{rows}'
            f'<div class="ax-note">last heard {ui.esc(c["heard"])}</div>{err}')
    return ui.card(c["title"], body, right=ui.chip(c["state"], c["colour"]),
                   style=f'border-top:3px solid {c["accent"]}')


@st.fragment(run_every="15s")
def _agents_live() -> None:
    ledger, settings, cal, now, book = _ctx()
    who = st.session_state.get("agent_filter", "All")
    if not hasattr(ledger, "messages"):
        # Streamlit reloads the page code on a code update but keeps the database object it opened
        # at start; the old one cannot read the message board until the monitor restarts.
        _html(ui.banner("This monitor started before the agents were installed. The Agents page works "
                        "after the monitor restarts (it does at the next 08:30 start)."))
        return
    v = views.agents(ledger, now, who)
    if not v["running"]:
        _html(ui.banner("Axon is not running right now: the cards show each agent's last state. "
                        "Agents start with Axon at 08:30 on trading days."))
    _html(ui.grid([_agent_card(c) for c in v["cards"]], four=True))
    if v["trail"]:
        head = ('<tr><th>Time</th><th>Order</th><th>Part</th><th>Risk</th><th>Compliance</th><th>Outcome</th>'
                '<th>Why</th></tr>')

        def pill(d: str) -> str:
            return ui.chip(d or "–", views.DECISION_COLOUR.get(d, ui.MUTED)) if d else "–"

        rows = "".join(f'<tr><td class="ax-mono">{ui.esc(r["time"])}</td><td>{ui.esc(r["order"])}</td>'
                       f'<td>{ui.esc(r["part"])}</td><td>{pill(r["risk"])}</td><td>{pill(r["compliance"])}</td>'
                       f'<td>{ui.esc(r["outcome"])}</td><td class="ax-note">{ui.esc(r["why"][:120])}</td></tr>'
                       for r in v["trail"])
        table = f'<div style="overflow-x:auto"><table class="ax-table">{head}{rows}</table></div>'
    else:
        table = '<div class="ax-note">No orders proposed today.</div>'
    _html(ui.card("Every order today: Trading proposes, Risk and Compliance check", table,
                  note="Newest first. An order reaches the broker only after both approve."))
    _html(ui.card(f"Message board · {v['messages_today']} messages today", ui.feed(v["board"], wide_time=True),
                  note="Every job, result, order proposal, verdict and alarm, newest first."))
    if v["register"]:
        rows = "".join(f'<tr><td>{ui.esc(r["name"])}</td><td>{ui.esc(r["part"])}</td><td>{ui.esc(r["stage"])}</td>'
                       f'<td class="ax-mono">{ui.esc(r["since"][:10])}</td><td class="ax-note">{ui.esc(r["note"][:140])}</td></tr>'
                       for r in v["register"])
        table = ('<div style="overflow-x:auto"><table class="ax-table"><tr><th>Strategy</th><th>Part</th><th>Stage</th>'
                 f'<th>Since</th><th>Note</th></tr>{rows}</table></div>')
        _html(ui.card("Strategy register (Learning)", table,
                      note="A stage changes only on your decision: python -m axon strategy NAME STAGE --note ..."))
    _html(ui.card("Release gate (Supervisor)", f'<div class="ax-body">{ui.esc(v["gate"])}</div>',
                  note="The tests run after the close whenever the code changes. LIVE orders need a passing "
                       "run of the running code; paper is not affected."))


def agents_screen() -> None:
    from axon.agents import AGENTS

    _html(ui.header("Agents", f"{len(AGENTS)} agents, one job each. Who is doing what, right now.", []))
    st.segmented_control("Board", ["All"] + [t for _, t, _ in AGENTS], default="All", key="agent_filter",
                         label_visibility="collapsed")
    _agents_live()


# ---------------------------------------------------------------------- Stock: price with Axon's buys and sells
@st.fragment(run_every="60s")
def stock_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    sym = (st.query_params.get("symbol") or "").upper().replace("-EQ", "")
    if not sym:
        names = sorted({h["symbol"] for h in views.positions(ledger, book, now)}
                       | {r["symbol"] for r in views.day_trades(ledger, book, now, period="Week")})
        _html(ui.header("Stock", "Pick a stock to see its price with Axon's buys and sells.", [ui.chip(book.upper())]))
        if not names:
            st.info("No stocks traded in the last week.")
            _tabs("positions")
            return
        sym = st.selectbox("Stock", names, key="stock_pick")
    span = _qp("days", "31", ("7", "31", "92"))
    x = views.stock(ledger, book, sym, now, days=int(span))
    held = x["held"][0] if x["held"] else None
    sub = (f"held · {held['quantity']:,} @ {held['avg_price']:,.2f} · {held['part']}" if held
           else f"not held · {x['closed']} closed trade(s)")
    _html(ui.header(sym, sub, [ui.chip(book.upper())]))
    _html(ui.kpis([
        ("Last price", f"{x['last']:,.2f}" if x["last"] else "–",
         ui.pct(x["change_pct"]) + f" over {span} days" if x["change_pct"] is not None else "no prices recorded",
         ui.tone(x["change_pct"] or 0) if x["change_pct"] else ui.TEXT),
        ("Open P&L", ui.inr(x["open_pnl"], sign=True) if held else "–", "on the holding" if held else "not held",
         ui.tone(x["open_pnl"]) if held else ui.TEXT),
        ("Closed trades", str(x["closed"]), f"{x['wins']} won · {ui.inr(x['realised'], sign=True)} net",
         ui.tone(x["realised"]) if x["closed"] else ui.TEXT)]))
    with _box("stock_chart"):
        _html(ui.title_block("Price with Axon's buys (B) and sells (S)",
                             "Prices are recorded every cycle while Axon holds the stock.",
                             right=ui.segmented([(f"{d}D" if d != "92" else "3M",
                                                  f"/stock?symbol={sym}&days={d}") for d in ("7", "31", "92")],
                                                {"7": "7D", "31": "31D", "92": "3M"}[span])))
        marks = pd.DataFrame(x["marks"])
        pts = pd.DataFrame(x["points"])
        if marks.empty and pts.empty:
            st.caption("No prices recorded for this stock in this range.")
        else:
            layers = []
            if not marks.empty:
                marks["ts"] = _local_time(marks["ts"])
                layers.append(alt.Chart(marks).mark_line(color=ui.BRAND, strokeWidth=2).encode(
                    x=alt.X("ts:T", title=None), y=alt.Y("price:Q", title=None, scale=alt.Scale(zero=False)),
                    tooltip=[alt.Tooltip("ts:T", title="time"), alt.Tooltip("price:Q", format=",.2f")]))
            if not pts.empty:
                pts["ts"] = _local_time(pts["ts"])
                pts["c"] = pts["side"].map({"BUY": ui.PROFIT, "SELL": ui.LOSS})
                enc = dict(x=alt.X("ts:T", title=None), y=alt.Y("price:Q", title=None, scale=alt.Scale(zero=False)),
                           color=alt.Color("c:N", scale=None))
                layers.append(alt.Chart(pts).mark_point(filled=True, size=120, opacity=1).encode(
                    **enc, tooltip=[alt.Tooltip("ts:T", title="time"), alt.Tooltip("text:N", title="order")]))
                layers.append(alt.Chart(pts).mark_text(dy=-14, fontSize=12, fontWeight="bold").encode(
                    **enc, text="label:N"))
            st.altair_chart(_chart(alt.layer(*layers).properties(height=300)), width="stretch")
    rows = _with_links(x["rows"], "All")
    _html(ui.card(f"Every buy and sell of {sym}", ui.trade_table(rows, TRADE_COLUMNS, empty="Axon has not traded it.")
                  if rows else '<div class="ax-note">Axon has not traded it.</div>', cls="ax-only-web"))
    _html('<div class="ax-only-phone">' + ui.card(f"Buys and sells of {sym}", ui.trade_rows_phone(
        rows, "Axon has not traded it.")) + "</div>")
    _tabs("positions")


# ---------------------------------------------------------------------- Positions
@st.fragment(run_every=REFRESH)
def positions_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    s = summary(ledger, book, now)
    held = views.positions(ledger, book, now)
    parts = views.parts(ledger, settings, book, now)
    rk = views.risk_now(ledger, settings, book, now)
    invested = sum(h["invested"] for h in held)
    open_pnl = sum(h["pnl"] for h in held)
    _html(ui.header("Positions", f"{len(held)} open · {book} book", [ui.chip(book.upper())]))
    _html(ui.kpis([("Invested", ui.inr(invested), f"{len(held)} stocks and ETFs", ui.TEXT),
                   ("Value now", ui.inr(invested + open_pnl), "at the last cycle's prices", ui.TEXT),
                   ("Open P&L", ui.inr(open_pnl, sign=True), ui.pct(open_pnl / invested * 100 if invested else 0),
                    ui.tone(open_pnl)),
                   ("Cash", ui.inr(s["cash"]), "not invested", ui.TEXT)]))
    with _web("positions"):
        left, right = st.columns([2.2, 1])
        with left, _box("positions_all"):
            _html(ui.title_block("Open positions", "Rail: stop (red) · entry │ · price now (ring) · target (green). "
                                                   "Tap a stock for its chart.")
                  + (ui.positions_table(held, link="/stock?symbol={symbol}") if held
                     else '<div class="ax-note">No open positions.</div>'))
        with right:
            _html(ui.card("Money by part", ui.split_bar([(max(0.0, p["value"]), ui.PART_COLOUR[p["part"]])
                                                          for p in parts] + [(max(0.0, s["cash"]), ui.RAISED)])
                          + ui.legend([(f"{p['part'].title()} {p['target_pct']:g}%", ui.PART_COLOUR[p["part"]],
                                        ui.inr(p["value"]), p["mode"]) for p in parts]
                                      + [("Cash", ui.FAINT, ui.inr(s["cash"]), "")])))
            _html(_risk_card(rk))
    _html('<div class="ax-only-phone"><div class="ax-stack">'
          + "".join(ui.position_card(r, link=f"/stock?symbol={r['symbol']}") for r in held)
          + (_risk_card(rk) if held else '<div class="ax-note">No open positions.</div>') + "</div></div>")
    for p in views.probation(ledger, book):
        if not p["passed"]:
            _html(ui.band(f"{p['part'].title()} pass test", p["trades"] / p["required"] * 100 if p["required"] else 0,
                          f"{p['trades']} / {p['required']} paper trades · avg {ui.inr(p['avg_net'], sign=True)}",
                          ui.PART_COLOUR[p["part"]]))
    _tabs("positions")


def _risk_card(rk: dict) -> str:
    return ui.card("Risk now", ui.kv_list([
        ("If every stop is hit", f"{ui.inr(rk['at_stops'], sign=True)} ({rk['at_stops_pct']:.2f}%)"),
        ("Held with no stop", ui.inr(rk["no_stop_value"]) if rk["no_stop_value"] else "none"),
        ("Largest position", f"{rk['largest']} · {rk['largest_pct']:.1f}% of the book" if rk["largest"] else "none"),
        ("Intraday loss today", f"{ui.inr(rk['day_loss'])} of −{ui.inr(rk['day_limit'])}"),
    ]))


# ---------------------------------------------------------------------- More (phone hub)
def more_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    ag = views.agents_summary(ledger, now)
    _html(ui.header("More", "Reports, agents, the go-live gate and settings.", [ui.chip(book.upper())]))
    _html(ui.grid([_hub_link(t, n, h) for t, n, h in [
        ("Agents", f"{ag['up']} of {ag['total']} heard from" if ag["running"] else "Axon not running", "/agents"),
        ("Morning brief", "Is it a green-light day?", "/brief"),
        ("Evening wrap", "How today went", "/wrap"),
        ("Alerts", "Everything Axon told you", "/alerts"),
        ("Reports", "Performance, allocation, orders, lab", "/reports"),
        ("Income", "Month-end payout", "/income"),
        ("Modes", "LIVE readiness (paper only for now)", "/modes"),
        ("Settings", "Rules in force", "/me")]]))
    _tabs("more")
