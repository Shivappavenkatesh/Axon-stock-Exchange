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

from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from axon.clock import TradingCalendar, now_ist
from axon.config import load_settings
from axon.ledger import Ledger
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


def _qp(name: str, default: str, allowed) -> str:
    v = st.query_params.get(name, default)
    return v if v in allowed else default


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
    if v.get("proposals") or v.get("decisions"):
        rows = "".join(f'<tr><td class="ax-mono">#{p["id"]}</td><td>{ui.esc(p["what"])}</td>'
                       f'<td class="ax-note">{ui.esc(p["why"][:200])}</td></tr>' for p in v.get("proposals", []))
        rows += "".join(f'<tr><td class="ax-mono">{ui.esc(d["ts"])}</td><td>{ui.esc(d["what"])}</td>'
                        f'<td>{ui.esc(d["decision"])}</td></tr>' for d in v.get("decisions", []))
        table = ('<div style="overflow-x:auto"><table class="ax-table"><tr><th>#/Date</th><th>Proposal</th>'
                 f'<th>Why / decision</th></tr>{rows}</table></div>')
        _html(ui.card("Proposals and your decisions", table,
                      note="Open proposals first. Decide on Telegram: /approve <id> <PIN> or /reject <id>."))
    _html(ui.card("Release gate (Supervisor)", f'<div class="ax-body">{ui.esc(v["gate"])}</div>',
                  note="The tests run before trading each morning and after the close when the code changes. "
                       "A failure is a level 3 alarm: nothing trades on code that fails its tests."))


def agents_screen() -> None:
    from axon.agents import AGENTS

    _html(ui.header("Agents", f"{len(AGENTS)} agents, one job each. Who is doing what, right now.", []))
    st.segmented_control("Board", ["All"] + [t for _, t, _ in AGENTS], default="All", key="agent_filter",
                         label_visibility="collapsed")
    _agents_live()


# ---------------------------------------------------------------------- the Figma screens (pages.py)
from axon.web.pages import (alerts_screen, home_screen, market_screen, learning_screen, me_screen, mission_control,  # noqa: E402,F401,F811
                            money_screen, more_screen, positions_screen, reports_screen, safety_screen,
                            stock_screen, strategies_screen, system_screen, trades_screen)
