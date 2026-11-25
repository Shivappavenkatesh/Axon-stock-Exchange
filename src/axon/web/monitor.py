"""Axon monitor (Streamlit): what is invested and how the holdings are doing.

Read-only by design: it reads the ledger that the trading loop writes (prices are refreshed
by Axon every cycle), places no orders, changes no modes and opens no broker connection,
so it cannot use up Angel One's request limits. The kill switch stays in Telegram (/kill)
and the main dashboard. It listens on 127.0.0.1 only; your phone reaches it through
Tailscale (`tailscale serve`), which only your own signed-in devices can use.

  python -m axon monitor        # http://127.0.0.1:8501
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

SRC = Path(__file__).resolve().parents[2]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from axon.clock import IST, MARKET_CLOSE, MARKET_OPEN, now_ist  # noqa: E402
from axon.config import load_settings  # noqa: E402
from axon.ledger import Ledger  # noqa: E402
from axon.models import Mode  # noqa: E402
from axon.portfolio import by_part, core_mix, holdings, orders, performance, summary, trades  # noqa: E402
from axon.risk import RiskEngine  # noqa: E402

st.set_page_config(page_title="Axon monitor", page_icon="📈", layout="wide")

UP, DOWN = "#0a7d3c", "#c0262d"


@st.cache_resource
def _ledger() -> Ledger:
    return Ledger(load_settings().db_path)


def _inr(v: float, decimals: int = 0) -> str:
    sign = "−" if v < 0 else ""
    return f"{sign}₹{abs(v):,.{decimals}f}"


def _active_book(ledger: Ledger) -> str:
    active = [m.book for m in ledger.modes().values() if m is not Mode.OFF]
    return "live" if "live" in active else "paper"


def _status(ledger: Ledger, now: datetime) -> tuple[str, str]:
    alive = ledger.last_beat("alive")
    cycle = ledger.last_beat("cycle")
    in_market = now.weekday() < 5 and MARKET_OPEN <= now.time() < MARKET_CLOSE
    if alive and (now - alive) < timedelta(minutes=2):
        return "🟢 Running", f"last cycle {cycle.astimezone(IST):%H:%M}" if cycle else "starting"
    if in_market:
        return "🔴 Not running", f"last seen {alive.astimezone(IST):%d %b %H:%M}" if alive else "never started"
    return "⚪ Stopped (outside trading hours)", f"last seen {alive.astimezone(IST):%d %b %H:%M}" if alive else ""


def _colour(v):
    if isinstance(v, (int, float)) and v:
        return f"color: {UP if v > 0 else DOWN}"
    return ""


@st.fragment(run_every="30s")
def page() -> None:
    ledger = _ledger()
    settings = load_settings()
    now = now_ist()
    book = st.session_state.get("book") or _active_book(ledger)
    risk = RiskEngine(settings, ledger)
    s = summary(ledger, book, now, risk.current_brakes(book).describe(), settings.tax)
    perf = performance(ledger, book)
    held = holdings(ledger, book, now)

    # ---------------------------------------------------------------- header
    state, detail = _status(ledger, now)
    left, right = st.columns([3, 2])
    left.markdown(f"## Axon monitor · {book} book")
    right.markdown(f"**{state}** · {detail}  \nUpdated {now:%H:%M:%S} · refreshes every 30 s")
    if s["kill_switch"]:
        st.error("Kill switch is ON: no new entries. Stops and exits still run. Send /resume in Telegram to clear.")
    elif s["drawdown_pct"] >= 8:
        st.warning(f"Brakes: {s['brakes']}")

    overall = s["unrealised"] + s["realised"]
    nifty = perf.get("nifty_return_pct")
    m = st.columns(6)
    m[0].metric("Current value", _inr(s["value"]), f"{s['return_pct']:+.2f}% since start")
    m[1].metric("Invested now", _inr(s["invested"]), f"{len(held)} holdings")
    m[2].metric("Today's P&L", _inr(s["today_pnl"]), f"{s['today_pct']:+.2f}%")
    m[3].metric("Overall P&L", _inr(overall), f"open {_inr(s['unrealised'])} · realised {_inr(s['realised'])}",
                delta_color="normal" if overall >= 0 else "inverse")
    m[4].metric("Nifty 50 since start", f"{nifty:+.2f}%" if nifty is not None else "—",
                f"Axon {perf.get('axon_return_pct', 0):+.2f}%" if perf.get("days") else None)
    m[5].metric("Cash", _inr(s["cash"]), f"drawdown {s['drawdown_pct']:.2f}%", delta_color="off")

    tabs = st.tabs(["Holdings", "Price moves", "Allocation", "Performance", "Orders & trades", "Alerts"])

    # ---------------------------------------------------------------- holdings
    with tabs[0]:
        if not held:
            st.info("No holdings yet. The core buys at 10:00 on a trading day; swing decides at 15:15.")
        else:
            parts = ["all"] + sorted({h["part"] for h in held})
            pick = st.radio("Part", parts, horizontal=True, key="part_filter")
            rows = [h for h in held if pick == "all" or h["part"] == pick]
            # compact first: five columns fit a phone screen without sideways scrolling
            short = pd.DataFrame([{"Stock": h["symbol"], "LTP": h["ltp"], "Current": h["value"], "P&L": h["pnl"],
                                   "P&L %": h["pnl_pct"]} for h in rows])
            st.dataframe(short.style.map(_colour, subset=["P&L", "P&L %"]).format({
                "LTP": "{:,.2f}", "Current": "₹{:,.0f}", "P&L": "₹{:+,.0f}", "P&L %": "{:+.2f}%"}, na_rep="—"),
                hide_index=True, width="stretch")
            df = pd.DataFrame([{
                "Stock": h["symbol"], "Part": h["part"], "Qty": h["quantity"], "Avg": h["avg_price"],
                "LTP": h["ltp"], "Invested": h["invested"], "Current": h["value"], "P&L": h["pnl"],
                "P&L %": h["pnl_pct"], "Stop": h["stop"], "To stop %": h["to_stop_pct"], "Target": h["target"],
                "To target %": h["to_target_pct"], "Days": h["days_held"], "Why": h["reason"],
            } for h in rows])
            styled = df.style.map(_colour, subset=["P&L", "P&L %"]).format({
                "Avg": "{:,.2f}", "LTP": "{:,.2f}", "Invested": "₹{:,.0f}", "Current": "₹{:,.0f}",
                "P&L": "₹{:+,.0f}", "P&L %": "{:+.2f}%", "Stop": "{:,.2f}", "Target": "{:,.2f}",
                "To stop %": "{:+.1f}%", "To target %": "{:+.1f}%"}, na_rep="—")
            with st.expander("All details: part, quantity, average, stop, target, days, why"):
                st.dataframe(styled, hide_index=True, width="stretch")
            t = pd.DataFrame(rows)
            st.caption(f"Invested {_inr(t['invested'].sum())} · current {_inr(t['value'].sum())} · "
                       f"P&L {_inr(t['pnl'].sum())}. P&L is current value minus invested; charges are in "
                       f"the totals above ({_inr(s['costs'])} so far).")

    # ---------------------------------------------------------------- price moves
    with tabs[1]:
        marks = pd.DataFrame(ledger.mark_history(book, since=now - timedelta(days=7)))
        if marks.empty or not held:
            st.info("Price history builds up from the next trading cycle (every 5 minutes while Axon runs).")
        else:
            marks["ts"] = pd.to_datetime(marks["ts"], utc=True).dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
            entry = {h["symbol"] + "-EQ": h["avg_price"] for h in held}
            marks = marks[marks["symbol"].isin(entry)]
            marks["Change since buy %"] = marks.apply(lambda r: (r["price"] / entry[r["symbol"]] - 1) * 100, axis=1)
            marks["Stock"] = marks["symbol"].str.replace("-EQ", "", regex=False)
            st.markdown("**Each holding against its buy price** (0% = bought at)")
            chart = alt.Chart(marks).mark_line().encode(
                x=alt.X("ts:T", title=None), y=alt.Y("Change since buy %:Q"),
                color=alt.Color("Stock:N"), tooltip=["Stock", "ts:T", "price", alt.Tooltip("Change since buy %:Q", format="+.2f")])
            rule = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(strokeDash=[4, 4], color="grey").encode(y="y:Q")
            st.altair_chart(chart + rule, width="stretch")

            one = st.selectbox("One holding in detail", [h["symbol"] for h in held])
            h = next(x for x in held if x["symbol"] == one)
            sub = marks[marks["Stock"] == one]
            lines = [("Bought", h["avg_price"], "grey")]
            if h["stop"]:
                lines.append(("Stop", h["stop"], DOWN))
            if h["target"]:
                lines.append(("Target", h["target"], UP))
            base = alt.Chart(sub).mark_line(color="#1f4e79").encode(
                x=alt.X("ts:T", title=None), y=alt.Y("price:Q", title="Price (₹)", scale=alt.Scale(zero=False)),
                tooltip=["ts:T", "price"])
            levels = alt.Chart(pd.DataFrame(lines, columns=["Level", "price", "colour"])).mark_rule(
                strokeDash=[6, 3]).encode(y="price:Q", color=alt.Color("colour:N", scale=None),
                                          tooltip=["Level", "price"])
            st.altair_chart(base + levels, width="stretch")
            st.caption(f"{one}: {h['quantity']} @ {h['avg_price']:,.2f}, last {h['ltp']:,.2f} "
                       f"({h['pnl_pct']:+.2f}%), held {h['days_held']} day(s). Why: {h['reason']}")

    # ---------------------------------------------------------------- allocation
    with tabs[2]:
        c1, c2 = st.columns(2)
        parts_df = pd.DataFrame(by_part(ledger, book, now, settings.capital_split))
        alloc = parts_df.melt(id_vars="part", value_vars=["target_pct", "actual_pct"], var_name="kind", value_name="%")
        alloc["kind"] = alloc["kind"].map({"target_pct": "Target", "actual_pct": "Now"})
        c1.markdown("**Parts of the book: now against target**")
        c1.altair_chart(alt.Chart(alloc).mark_bar().encode(
            x=alt.X("part:N", title=None), xOffset="kind:N", y=alt.Y("%:Q"), color=alt.Color("kind:N", title=None),
            tooltip=["part", "kind", alt.Tooltip("%:Q", format=".1f")]), width="stretch")
        roles = {}
        try:
            from axon.strategies.core import load_core_assets

            roles = {i.symbol: r for r, i in load_core_assets(settings.core_assets_file).by_role().items()}
        except Exception:  # noqa: BLE001
            pass
        mix = core_mix(ledger, book, roles, settings.core)
        mix_df = pd.DataFrame([{"asset": k, "Now": v["actual_pct"], "Target": v["target_pct"], "value": v["value"]}
                               for k, v in mix.items()]).melt(id_vars=["asset", "value"], var_name="kind",
                                                             value_name="%")
        c2.markdown("**Core mix: equity, gold, debt**")
        c2.altair_chart(alt.Chart(mix_df).mark_bar().encode(
            x=alt.X("asset:N", title=None, sort=["equity", "gold", "debt"]), xOffset="kind:N", y="%:Q",
            color=alt.Color("kind:N", title=None), tooltip=["asset", "kind", alt.Tooltip("%:Q", format=".1f")]),
            width="stretch")
        if held:
            sec = pd.DataFrame(held)
            sec["sector"] = sec.apply(lambda r: "ETF (core)" if r["part"] == "core" and not r["sector"] else
                                      (r["sector"] or "other"), axis=1)
            sec = sec.groupby("sector", as_index=False)["value"].sum().sort_values("value", ascending=False)
            st.markdown("**Money by sector**")
            st.altair_chart(alt.Chart(sec).mark_bar().encode(
                y=alt.Y("sector:N", sort="-x", title=None), x=alt.X("value:Q", title="₹"),
                tooltip=["sector", alt.Tooltip("value:Q", format=",.0f")]), width="stretch")
        st.dataframe(parts_df.rename(columns={"part": "Part", "target_pct": "Target %", "actual_pct": "Now %",
                                              "invested": "Invested", "value": "Value", "unrealised": "Open P&L",
                                              "realised": "Realised", "costs": "Charges", "trades": "Trades",
                                              "win_rate": "Win %", "positions": "Holdings"}),
                     hide_index=True, width="stretch")

    # ---------------------------------------------------------------- performance
    with tabs[3]:
        if len(perf["days"]) < 2:
            st.info("The performance chart starts after two trading days (one point per day, from the daily close).")
        else:
            pf = pd.DataFrame({"day": pd.to_datetime(perf["days"]), "Axon": perf["axon"], "Nifty 50": perf["nifty"]})
            st.markdown("**Axon against the Nifty 50 (both start at 100)**")
            st.line_chart(pf.set_index("day"))
            dd = pd.DataFrame({"day": pd.to_datetime(perf["days"]), "Drawdown %": perf["drawdown"]})
            st.markdown("**Drawdown from peak** (brakes at −8%, −12%, −15%)")
            st.area_chart(dd.set_index("day"), color=DOWN)

    # ---------------------------------------------------------------- orders and trades
    with tabs[4]:
        tr = trades(ledger, book)
        st.markdown(f"**Closed trades ({len(tr)})**")
        if tr:
            st.dataframe(pd.DataFrame(tr)[["exit", "part", "symbol", "quantity", "entry_price", "exit_price", "pnl",
                                           "pnl_pct", "days", "reason"]], hide_index=True, width="stretch")
        od = orders(ledger, book)
        st.markdown(f"**Order book ({len(od)})**")
        if od:
            st.dataframe(pd.DataFrame(od)[["ts", "part", "side", "symbol", "quantity", "price", "costs", "status",
                                           "reason"]], hide_index=True, width="stretch")

    # ---------------------------------------------------------------- alerts
    with tabs[5]:
        for a in ledger.alerts(40):
            st.markdown(f"`{a['ts'][5:16].replace('T', ' ')}` {a['message']}")


with st.sidebar:
    st.markdown("### Axon monitor")
    st.caption("Read-only. Orders come only from Axon's rules; the kill switch is /kill in Telegram.")
    st.selectbox("Book", ["paper", "live", "test"], key="book",
                 index=["paper", "live", "test"].index(_active_book(_ledger())))
    st.caption(f"Ledger: {os.path.abspath(load_settings().db_path)}")

page()
