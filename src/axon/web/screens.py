"""The monitor's screens (see monitor.py for the shell: page config, styles, sidebar,
navigation). Each screen is a function, so new screens slot into the navigation and can be
tested on their own. Read-only: no buttons, no orders, no mode changes."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from axon.clock import IST, TradingCalendar, now_ist  # noqa: F401
from axon.config import load_settings
from axon.ledger import Ledger
from axon.portfolio import by_part, core_mix, orders, performance, summary, trades
from axon.web import ui, views

STATIC = Path(__file__).resolve().parent / "static"
REFRESH = "30s"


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
    """A design-system card that can hold Streamlit elements (charts, tables)."""
    return st.container(key=f"card_{name}")


def _chart(c: alt.Chart) -> alt.Chart:
    return (c.configure(background="transparent", font="DM Sans")
            .configure_view(stroke=None)
            .configure_axis(labelColor=ui.MUTED, titleColor=ui.MUTED, gridColor=ui.LINE, domainColor=ui.LINE,
                            tickColor=ui.LINE, labelFontSize=11)
            .configure_legend(labelColor=ui.MUTED, titleColor=ui.MUTED, orient="bottom"))


def _local_time(col: pd.Series) -> pd.Series:
    """IST wall-clock times as text: the chart library cannot read Arrow timestamps."""
    return pd.to_datetime(col, utc=True).dt.tz_convert("Asia/Kolkata").dt.strftime("%Y-%m-%dT%H:%M:%S")


def _kill_pill(kill: dict) -> str:
    if kill.get("active"):
        return '<div class="ax-pill alarm">● Kill switch ON · /resume in Telegram</div>'
    return '<div class="ax-pill ok">Kill switch off · /kill in Telegram</div>'


def _sub_line(eng: dict, now) -> str:
    bits = [f"{now:%a %d %b %Y · %H:%M} IST", eng["market"]]
    if eng["number"]:
        bits.append(f"cycle {eng['number']} of {views.CYCLES_PER_DAY}")
    return " · ".join(bits)


# ---------------------------------------------------------------------- screens
@st.fragment(run_every=REFRESH)
def mission_control() -> None:
    ledger, settings, cal, now, book = _ledger(), load_settings(), _calendar(), now_ist(), _book()
    eng = views.engine(ledger, cal, now, settings.cycle_minutes)
    s = summary(ledger, book, now)
    parts = views.parts(ledger, settings, book, now)
    pills = [ui.mode_pill(p["part"], p["mode"]) for p in parts] + [_kill_pill(ledger.kill_switch())]
    _html(ui.header("Mission control", _sub_line(eng, now), pills))

    left, mid, right = st.columns([1.15, 2.3, 1], gap="medium")
    with left, _box("book"):
        ret = s["return_pct"]
        _html(f'<div class="ax-row"><div class="ax-h" style="margin:0">{book.title()} book</div>'
              f'{ui.chip(book.upper(), ui.MODE_COLOUR.get(book.upper(), ui.PROFIT))}</div>')
        _html(ui.orb([(p["value"] if p["value"] > 0 else 0, ui.PART_COLOUR[p["part"]]) for p in parts]
                     + [(max(0.0, s["cash"]), ui.RAISED)],
                     ui.inr(s["value"]), f"{'▲' if ret >= 0 else '▼'} {abs(ret):.2f}% since start",
                     ui.tone(ret) if ret else ui.MUTED, f"value/unit {s['value_per_unit']:.2f}"))
        _html(ui.legend([(f"{p['part'].title()} {p['target_pct']:g}%", ui.PART_COLOUR[p["part"]],
                          ui.inr(p["value"]), p["mode"]) for p in parts]
                        + [("Cash", ui.FAINT, ui.inr(s["cash"]), "")]))
    with mid, _box("value"):
        _html('<div class="ax-h" style="margin:0">Value per unit, with brake bands</div>'
              '<div class="ax-note">Deposits and payouts don\'t move this line — only trading does.</div>')
        span = st.segmented_control("Range", ["1D", "1W", "1M", "3M"], default="1W", key="range",
                                    label_visibility="collapsed") or "1W"
        days = {"1D": 1, "1W": 7, "1M": 31, "3M": 92}[span]
        series = pd.DataFrame(views.value_series(ledger, book, now, days))
        safety = views.safety(ledger, settings, book, now)
        if series.empty:
            st.caption("The line starts with the first trading cycle.")
        else:
            series["ts"] = _local_time(series["ts"])
            peak = float(safety["peak"] or series["value"].max())
            b = settings.brakes
            bands = pd.DataFrame([{"y": peak, "label": f"peak {peak:.2f}", "c": ui.TEXT},
                                  {"y": peak * (1 - b.halve_risk_at / 100), "label": f"−{b.halve_risk_at:g}% · halve risk",
                                   "c": ui.BRAKE},
                                  {"y": peak * (1 - b.no_new_entries_at / 100), "label": f"−{b.no_new_entries_at:g}% · no buys",
                                   "c": ui.BRAKE},
                                  {"y": peak * (1 - b.close_satellites_at / 100), "label": f"−{b.close_satellites_at:g}% · lock",
                                   "c": ui.LOSS}])
            lo = min(series["value"].min(), bands["y"].min()) * 0.998
            hi = max(series["value"].max(), peak) * 1.002
            y = alt.Y("value:Q", title=None, scale=alt.Scale(domain=[lo, hi]))
            # a line, not a filled area: area marks render blank in this Streamlit version
            # (checked 25 Nov 2026 with Streamlit 1.55 / Altair 6)
            area = alt.Chart(series).mark_line(color=ui.PROFIT, strokeWidth=2).encode(
                x=alt.X("ts:T", title=None), y=y,
                tooltip=[alt.Tooltip("ts:T", title="time"), alt.Tooltip("value:Q", format=".3f")])
            rules = alt.Chart(bands).mark_rule(strokeDash=[4, 4]).encode(
                y="y:Q", color=alt.Color("c:N", scale=None))
            bands["ts"] = series["ts"].max()  # labels sit at the right edge, on their band
            labels = alt.Chart(bands).mark_text(align="right", dx=-2, dy=-7, fontSize=10.5, font="JetBrains Mono"
                                                ).encode(y="y:Q", x="ts:T", text="label:N",
                                                         color=alt.Color("c:N", scale=None))
            st.altair_chart(_chart(alt.layer(area, rules, labels).properties(height=230)), width="stretch")
    with right, _box("today"):
        t = views.today(ledger, settings, book, now)
        _html('<div class="ax-h" style="margin:0 0 12px">Today</div>' + ui.tiles([
            ("Realised", ui.inr(t["realised"], sign=True), f"{t['closed']} closed trade(s)", ui.tone(t["realised"])),
            ("Open P&L", ui.inr(t["open_pnl"], sign=True), f"{t['positions']} positions", ui.tone(t["open_pnl"])),
            ("Intraday trades left", f"{t['trades_left']} of {t['trades_limit']}", "daily limit", ui.TEXT),
            ("Costs", f"{ui.inr(t['costs_actual'])} / {ui.inr(t['costs_expected'])}",
             f"actual / expected · {t['orders']} orders", ui.BRAKE),
        ]))

    pos_col, feed_col = st.columns([2.3, 1], gap="medium")
    with pos_col, _box("positions"):
        rows = views.positions(ledger, book, now)
        _html('<div class="ax-row"><div class="ax-h" style="margin:0">Open positions · on rails</div>'
              '<span class="ax-mono" style="color:var(--muted);font-size:11px">stop ← entry │ → target</span></div>')
        _html(ui.positions_table(rows) if rows else '<div class="ax-note">No open positions.</div>')
        for p in views.probation(ledger, book):
            if not p["passed"]:
                pct = p["trades"] / p["required"] * 100 if p["required"] else 0
                _html(ui.band(f"{p['part'].title()} probation", pct,
                              f"{p['trades']} / {p['required']} paper trades · avg {ui.inr(p['avg_net'], sign=True)}",
                              ui.PART_COLOUR[p["part"]]))
    with feed_col, _box("feed"):
        nxt = eng["next_in"]
        nxt_text = f"next {nxt // 60:02d}:{nxt % 60:02d}" if nxt is not None else (
            "running" if eng["running"] else "stopped")
        _html(f'<div class="ax-row"><div class="ax-h" style="margin:0">Live cycle feed</div>'
              f'<span class="ax-mono" style="color:{ui.PROFIT if eng["running"] else ui.FAINT};font-weight:700;'
              f'font-size:12px">{nxt_text}</span></div>' + (ui.ecg() if eng["running"] else "")
              + ui.feed(views.feed(ledger, book, now, limit=8)))
    _html(ui.strip(views.status_strip(ledger, settings, cal, now)))


@st.fragment(run_every=REFRESH)
def trades_screen() -> None:
    ledger, settings, cal, now, book = _ledger(), load_settings(), _calendar(), now_ist(), _book()
    eng = views.engine(ledger, cal, now, settings.cycle_minutes)
    _html(ui.header("Trades", _sub_line(eng, now), [ui.chip(book.upper())]))
    t = views.today(ledger, settings, book, now)
    rows = views.positions(ledger, book, now)
    _html(ui.tiles([("Open", str(len(rows)), "positions", ui.TEXT),
                    ("Intraday trades left", f"{t['trades_left']} of {t['trades_limit']}", "today", ui.TEXT),
                    ("Realised today", ui.inr(t["realised"], sign=True), f"{t['closed']} closed", ui.tone(t["realised"]))],
                   columns=3))
    st.write("")
    view = st.segmented_control("View", ["Live", "Today", "History"], default="Live", key="trades_view",
                                label_visibility="collapsed") or "Live"
    if view == "Live":
        if not rows:
            st.info("No open positions.")
        cols = st.columns(2, gap="medium")
        for i, r in enumerate(rows):
            with cols[i % 2]:
                _html(ui.position_card(r))
        marks = pd.DataFrame(ledger.mark_history(book, since=now - timedelta(days=7)))
        if not marks.empty and rows:
            with _box("moves"):
                _html('<div class="ax-h" style="margin:0">Each holding against its buy price</div>'
                      '<div class="ax-note">0% = bought at. Prices recorded every cycle.</div>')
                marks["ts"] = _local_time(marks["ts"])
                entry = {r["symbol"] + "-EQ": r["avg_price"] for r in rows}
                marks = marks[marks["symbol"].isin(entry)].copy()
                marks["change"] = marks.apply(lambda m: (m["price"] / entry[m["symbol"]] - 1) * 100, axis=1)
                marks["Stock"] = marks["symbol"].str.replace("-EQ", "", regex=False)
                line = alt.Chart(marks).mark_line(strokeWidth=2).encode(
                    x=alt.X("ts:T", title=None), y=alt.Y("change:Q", title="% since buy"),
                    color=alt.Color("Stock:N", title=None),
                    tooltip=["Stock", alt.Tooltip("ts:T", title="time"), "price",
                             alt.Tooltip("change:Q", format="+.2f", title="% since buy")])
                zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(strokeDash=[4, 4], color=ui.FAINT).encode(y="y:Q")
                st.altair_chart(_chart(alt.layer(line, zero).properties(height=260)), width="stretch")
    elif view == "Today":
        with _box("timeline"):
            _html('<div class="ax-h" style="margin:0 0 8px">Cycle timeline · today</div>'
                  + ui.feed(views.feed(ledger, book, now, limit=40)))
    else:
        tr = trades(ledger, book)
        if not tr:
            st.info("No closed trades yet.")
        else:
            df = pd.DataFrame(tr)[["exit", "part", "symbol", "quantity", "entry_price", "exit_price", "pnl",
                                   "pnl_pct", "est_tax", "days", "reason"]]
            df["exit"] = df["exit"].str[:16].str.replace("T", " ")
            st.dataframe(df, hide_index=True, width="stretch", column_config={
                "pnl": st.column_config.NumberColumn("P&L", format="₹%.0f"),
                "pnl_pct": st.column_config.NumberColumn("P&L %", format="%.2f%%"),
                "est_tax": st.column_config.NumberColumn("Est. tax", format="₹%.0f")})


@st.fragment(run_every=REFRESH)
def safety_screen() -> None:
    ledger, settings, cal, now, book = _ledger(), load_settings(), _calendar(), now_ist(), _book()
    sf = views.safety(ledger, settings, book, now)
    _html(ui.header("Safety", "Everything that can stop Axon, in one place.", [ui.chip(book.upper())]))
    kill = sf["kill"]
    if kill.get("active"):
        _html(f'<div class="ax-pill alarm" style="padding:16px 18px;font-size:15px;margin-bottom:16px">'
              f'● Kill switch is ON since {ui.esc(str(kill.get("ts", ""))[:16].replace("T", " "))}: no new entries. '
              f'Stops and exits still run. Send /resume in Telegram to clear.</div>')
    else:
        _html('<div class="ax-pill" style="padding:16px 18px;font-size:14px;margin-bottom:16px;justify-content:'
              'space-between"><span>Kill switch is <b style="color:var(--profit)">OFF</b> · Axon is allowed to '
              'enter trades</span><span class="ax-mono" style="color:var(--loss)">send /kill in Telegram to stop '
              'all new trades</span></div>')
    a, b = st.columns([1.4, 1], gap="medium")
    with a, _box("ladder"):
        _html(f'<div class="ax-row" style="margin-bottom:8px"><div class="ax-h" style="margin:0">'
              f'Brake ladder</div><span class="ax-mono" style="color:var(--muted);font-size:11px">peak '
              f'{(sf["peak"] or 100):.2f}</span></div>' + ui.ladder(sf["rungs"]))
    with b, _box("daystop"):
        used = sf["day_used_pct"]
        colour = ui.LOSS if used >= 100 else ui.BRAKE if used > 0 else ui.PROFIT
        _html(f'<div class="ax-row"><div class="ax-h" style="margin:0">Intraday daily stop</div>'
              f'<span class="ax-mono" style="color:var(--muted);font-size:12px">{ui.inr(sf["day_loss"])} / '
              f'−{ui.inr(sf["day_limit"])}</span></div>'
              f'<div class="ax-bar" style="margin:14px 0 10px"><div style="width:{max(2, min(100, used)):.0f}%;'
              f'background:{colour}"></div></div><div class="ax-note">Stops new intraday buys for the day at a '
              f'{settings.intraday.daily_loss_stop_pct:g}% loss. Resets tomorrow.'
              + (" <b style='color:var(--loss)'>Stopped for today.</b>" if sf["halted"] else "") + "</div>")
    _html(ui.strip(views.status_strip(ledger, settings, cal, now)))


@st.fragment(run_every="120s")
def reports_screen() -> None:
    ledger, settings, now, book = _ledger(), load_settings(), now_ist(), _book()
    _html(ui.header("Reports", "Performance, allocation, orders and alerts.", [ui.chip(book.upper())]))
    tab_perf, tab_alloc, tab_orders, tab_alerts = st.tabs(["Performance", "Allocation", "Orders", "Alerts"])
    with tab_perf:
        perf = performance(ledger, book)
        if len(perf["days"]) < 2:
            st.info("The performance chart starts after two trading days (one point per daily close).")
        else:
            pf = pd.DataFrame({"day": perf["days"], "Axon": perf["axon"], "Nifty 50": perf["nifty"]})
            pf = pf.melt("day", var_name="series", value_name="value").dropna()
            with _box("perf"):
                _html('<div class="ax-h" style="margin:0">Axon against the Nifty 50</div>'
                      '<div class="ax-note">Both start at 100.</div>')
                st.altair_chart(_chart(alt.Chart(pf).mark_line(strokeWidth=2).encode(
                    x=alt.X("day:T", title=None), y=alt.Y("value:Q", title=None, scale=alt.Scale(zero=False)),
                    color=alt.Color("series:N", title=None,
                                    scale=alt.Scale(range=[ui.PROFIT, ui.CORE]))).properties(height=260)),
                    width="stretch")
    with tab_alloc:
        c1, c2 = st.columns(2, gap="medium")
        parts_df = pd.DataFrame(by_part(ledger, book, now, settings.capital_split))
        alloc = parts_df.melt(id_vars="part", value_vars=["target_pct", "actual_pct"], var_name="kind",
                              value_name="pct")
        alloc["kind"] = alloc["kind"].map({"target_pct": "Target", "actual_pct": "Now"})
        bars = dict(color=alt.Color("kind:N", title=None, scale=alt.Scale(range=[ui.PROFIT, ui.FAINT],
                                                                          domain=["Now", "Target"])))
        with c1, _box("alloc"):
            _html('<div class="ax-h" style="margin:0">Parts of the book: now against target</div>')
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
            _html('<div class="ax-h" style="margin:0">Core mix: equity, gold, debt</div>')
            st.altair_chart(_chart(alt.Chart(mix_df).mark_bar(cornerRadius=4).encode(
                x=alt.X("asset:N", title=None, sort=["equity", "gold", "debt"]), xOffset="kind:N",
                y=alt.Y("pct:Q", title="%"), **bars).properties(height=220)), width="stretch")
        st.dataframe(parts_df.rename(columns={"part": "Part", "target_pct": "Target %", "actual_pct": "Now %",
                                              "invested": "Invested", "value": "Value", "unrealised": "Open P&L",
                                              "realised": "Realised", "costs": "Charges", "trades": "Trades",
                                              "win_rate": "Win %", "positions": "Holdings"}),
                     hide_index=True, width="stretch")
    with tab_orders:
        od = orders(ledger, book)
        if od:
            df = pd.DataFrame(od)[["ts", "part", "side", "symbol", "quantity", "price", "costs", "status", "reason"]]
            df["ts"] = df["ts"].str[:16].str.replace("T", " ")
            st.dataframe(df, hide_index=True, width="stretch")
        else:
            st.info("No orders yet.")
    with tab_alerts:
        items = [{"time": a["ts"][5:16].replace("T", " "), "title": a["message"][:80], "sub": a["message"][80:],
                  "colour": ui.LOSS if any(w in a["message"].lower() for w in ("error", "paused", "kill", "brake"))
                  else ui.PROFIT if a["message"].startswith(("BUY", "SELL")) else ui.FAINT}
                 for a in ledger.alerts(60)]
        with _box("alerts"):
            _html(ui.feed(items).replace("grid-template-columns:44px", "grid-template-columns:90px"))
