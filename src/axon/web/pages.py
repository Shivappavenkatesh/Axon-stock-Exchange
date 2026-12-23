"""The monitor's main screens, built to the Figma MVP frames ("Axon v2 — End-to-end").

  web    W01 Home · W02 Trades (with the trade panel) · W03 Stock · W04 Positions · W05 Safety
         W06 Reports · W07 Settings, plus Learning (the sidebar's Learning item)
  phone  M02 Home · M03 Trades · M04 Trade · M07 Positions · M09 Safety · M11 More

Each screen draws its web layout inside a container keyed "web_*" (hidden under 640 px) and its
phone layout inside "ax-only-phone" HTML, from the same data. The theme is the Figma Dark mode.

Read-only, as before: the Figma buttons are links. "Stop new trades" and "Resume" point to the
Telegram commands (/kill, /resume, /clear); "Message trail" opens the Agents page; Settings shows
the rules as switches that reflect .env and cannot be flipped here.
"""

from __future__ import annotations

import base64
import csv
import io
import shutil
from datetime import datetime
from typing import List, Optional

import streamlit as st

from axon.clock import IST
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
             "analytics": "P&L, reports", "learning": "Register, learner", "peer_review": "Day + patterns"}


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


# ---------------------------------------------------------------------- W01 / M02 Home
@st.fragment(run_every=REFRESH)
def home_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    eng = views.engine(ledger, cal, now, settings.cycle_minutes)
    s = summary(ledger, book, now)
    t = views.today(ledger, settings, book, now)
    held = views.positions(ledger, book, now)
    day = views.last_session_day(ledger, book, now)
    rows = _with_links(views.day_trades(ledger, book, now, day=day))
    ts = views.trade_summary(rows)
    ag = views.agents_summary(ledger, now)
    sf = views.safety(ledger, settings, book, now)
    nxt = views.next_up(ledger, settings, cal, book, now)
    values = _today_values(ledger, book, now)
    is_today = day == now.astimezone(IST).date()
    title = "Today's buys & sells" if is_today else f"Buys & sells · {day:%a %d %b}"
    alive = (f"all {ag['total']} agents alive" if ag["running"] and ag["up"] == ag["total"]
             else f"{ag['up']} of {ag['total']} agents alive" if ag["running"] else "Axon not running")
    exit_ = settings.intraday.forced_exit
    dd, b = sf["drawdown"], settings.brakes
    open_pnl = sum(h["pnl"] for h in held)
    kp = [(f"{book.title()} book", ui.inr(s["value"]),
           f"{'▲' if s['today_pct'] >= 0 else '▼'} {abs(s['today_pct']):.2f}% today", ui.TEXT),
          ("Today's P&L", ui.inr(s["today_pnl"], sign=True), "realised and open", ui.tone(s["today_pnl"])),
          ("Realised today", ui.inr(t["realised"], sign=True), f"after {ui.inr(t['costs_actual'])} costs",
           ui.tone(t["realised"])),
          ("Open positions", str(len(held)), f"{ui.inr(open_pnl, sign=True)} open P&L", ui.TEXT),
          ("From peak", f"−{dd:.1f}%" if dd else "0.0%",
           f"no brake (first at −{b.halve_risk_at:g}%)" if sf["level"] == 0 else sf["brakes"],
           ui.BRAKE if dd else ui.TEXT)]
    all_link = _link("All trades →", _trades_href())

    # ---- web (W01)
    with _web("home"):
        _html(ui.page_head(_greeting(now), f"{now:%a %d %b %Y} · {eng['market']} · intraday exits by {exit_} · {alive}"))
        _html(ui.kpis(kp))
        left, right = st.columns([2.15, 1])
        with left:
            _html(ui.kcard(title, ui.trade_table(rows[:12], HOME_COLUMNS,
                                                 empty="No buys or sells yet. Axon trades from 09:30."),
                           right=f"<span>{ts['buys']} buys · {ts['sells']} sells</span>{all_link}"))
        with right:
            _html(f'<div class="ax-card"><div class="ax-p">Value {"today" if is_today else f"on {day:%d %b}"}</div>'
                  f'<div class="ax-mid" style="color:{ui.tone(s["today_pnl"])}">{ui.inr(s["today_pnl"], sign=True)}</div>'
                  f'{ui.area(values, ui.tone(s["today_pnl"]) if s["today_pnl"] else ui.PROFIT, height=110)}</div>')
            _html(ui.kcard("Next up", ui.next_up(nxt)))
            _html(ui.kcard("Agents", f'<div class="ax-dots"><span style="color:var(--text)"><i style="background:'
                                     f'{ui.PROFIT if ag["up"] == ag["total"] else ui.BRAKE}"></i>'
                                     f'{ui.esc(_agents_line(ag))}</span></div>'
                                     f'<div class="ax-p" style="font-size:13px">{ui.esc(_orders_note(ag))}</div>',
                           right=_link("Open →", "/agents")))

    # ---- phone (M02)
    sign = "▲" if s["today_pnl"] >= 0 else "▼"
    _html('<div class="ax-only-phone"><div class="ax-stack">'
          + ui.phone_head(_greeting(now), book, f"{now:%a, %d %b · %H:%M}")
          + f'<div class="ax-card"><div class="ax-p">{ui.esc(book.title())} book value</div>'
            f'<div class="ax-big">{ui.inr(s["value"])}</div>'
            f'<div style="color:{ui.tone(s["today_pnl"])};font:600 14px var(--body)">{sign} '
            f'{ui.inr(abs(s["today_pnl"]))} today ({ui.pct(s["today_pct"])})</div>'
            f'{ui.area(values, ui.PROFIT if s["today_pnl"] >= 0 else ui.LOSS, height=70, fill=False)}'
            f'<hr class="ax-hr"><div class="ax-cols3"><div><div class="v">{ui.lakh(s["current"])}</div>'
            f'<div class="l">Invested</div></div><div><div class="v">{ui.lakh(s["cash"])}</div><div class="l">Cash</div>'
            f'</div><div><div class="v">{len(held)}</div><div class="l">Open positions</div></div></div></div>'
          + f'<div class="ax-note-b">● {ui.esc(eng["market"].capitalize())} · intraday exits by {exit_}</div>'
          + ui.card_head(title, _link(f"See all {len(rows)} ›", _trades_href()))
          + ui.kcard("", ui.trade_rows_phone(rows[:6], "No buys or sells yet."))
          + "</div></div>")
    _tabs("home")


mission_control = home_screen  # the v1 name


# ---------------------------------------------------------------------- W02 / M03 / M04 Trades
@st.fragment(run_every=REFRESH)
def trades_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    period = _qp("period", "Today", views.PERIODS)
    f = _qp("f", "all", FILTERS)
    try:
        pid = int(st.query_params.get("id", 0)) or None
    except ValueError:
        pid = None
    day = views.last_session_day(ledger, book, now)
    base = views.day_trades(ledger, book, now, period=period, day=day)
    ts = views.trade_summary(base)
    rows = _with_links(_filter(base, f), period, f)
    chosen = pid or next((r["position_id"] for r in rows if r["position_id"]), None)
    detail = views.trade_detail(ledger, chosen, now) if chosen else None
    eyebrow = (f"Today · {day:%a %d %b}" if day == now.astimezone(IST).date() and period == "Today"
               else f"Last session · {day:%a %d %b}" if period == "Today"
               else {"Week": "Last 7 days", "Month": "Last 31 days", "All": "Since the start"}[period])
    labels = {"all": f"All {len(base)}", "buys": f"Buys {ts['buys']}", "sells": f"Sells {ts['sells']}",
              "intraday": "Intraday", "swing": "Swing", "core": "Core", "winners": "Winners", "losers": "Losers"}
    pills = ui.filter_links([(labels[k], _trades_href(period, k)) for k in FILTERS], labels[f])
    money = (f"Realised {ui.inr(ts['realised'], sign=True)} net · costs {ui.inr(ts['costs'])} · "
             f"{ts['won']} of {ts['closed']} sells in profit")

    # ---- web (W02)
    with _web("trades_table"):
        _html(ui.page_head("Trades", "Every buy and sell Axon placed, with why and the result",
                           ui.segmented([(p, _trades_href(p, f)) for p in views.PERIODS], period)
                           + _csv_link(rows, f"axon-trades-{period.lower()}-{now:%Y%m%d}.csv")))
        _html(f'<div class="ax-ch">{pills}<div class="r">{ui.esc(money)}</div></div>')
        table, side_col = st.columns([2.1, 1])
        with table:
            _html(ui.kcard("", f'<div class="ax-eye">{ui.esc(eyebrow)}</div>'
                           + ui.trade_table(rows, TRADES_COLUMNS, selected=chosen,
                                            empty="No buys or sells for this filter.")))
        with side_col:
            _html(_detail_panel(detail, settings) if detail else
                  ui.kcard("Trade detail", '<div class="ax-p">Pick a row to see why Axon bought, the exit plan '
                           'and the checks before the buy.</div>'))

    # ---- phone (M04 when a trade is open, else M03)
    if pid and detail:
        _html('<div class="ax-only-phone"><div class="ax-stack">' + _detail_phone(detail, settings, period, f)
              + "</div></div>")
    else:
        seg = ui.segmented([(PERIOD_LABEL[p], _trades_href(p, f)) for p in ("Today", "Week", "Month")],
                           PERIOD_LABEL.get(period, ""))
        scroll = pills.replace('class="ax-filters"', 'class="ax-filters ax-scrollx"')
        _html('<div class="ax-only-phone"><div class="ax-stack">' + ui.phone_head("Trades", book)
              + seg.replace('class="ax-seg"', 'class="ax-seg ax-segfull"') + scroll
              + f'<div class="ax-card"><div class="ax-cols3"><div><div class="v">{len(rows)} trades</div>'
                f'<div class="l">{ts["buys"]} buys · {ts["sells"]} sells</div></div><div><div class="v" style="color:'
                f'{ui.tone(ts["realised"])}">{ui.inr(ts["realised"], sign=True)}</div><div class="l">Realised, net</div>'
                f'</div><div><div class="v">{ui.inr(ts["costs"])}</div><div class="l">Costs</div></div></div></div>'
              + f'<div class="ax-eye">{ui.esc(eyebrow)}</div>'
              + ui.kcard("", ui.trade_rows_phone(rows, "No buys or sells for this filter.")) + "</div></div>")
    _tabs("trades")


def _verdict_ticks(d: dict) -> str:
    if not d["verdicts"]:
        return ('<div class="ax-p" style="font-size:13px">No Risk or Compliance record for this buy (the checks '
                'started on 22 Dec 2026; sells and earlier buys have none).</div>')
    words = {"approve": "approved", "reduce": "reduced", "block": "blocked", "no answer": "no answer"}
    jobs = {"Risk": "money check", "Compliance": "rule check"}
    return ui.ticks([(v["decision"] == "approve", f"{v['who']} {words.get(v['decision'], v['decision'])} · "
                      f"{jobs.get(v['who'], '')}", v["reason"] if v["decision"] != "approve" else "", v["time"])
                     for v in d["verdicts"]])


def _trade_numbers(d: dict):
    """(P&L to show, % of the money in, the line under it)."""
    invested = (d["entry_price"] or 0) * (d["quantity"] or 0) or 1.0
    if d["open"]:
        pnl = d["gross"]
        return pnl, pnl / invested * 100, f"now {ui.inr(d['last'], 2)}"
    ex = d["exit_ts"] or ""
    return d["net"], d["net"] / invested * 100, (f"sold {ui.inr(d['exit_price'] or 0, 2)} · {ex[8:10]}/{ex[5:7]} "
                                                 f"{ex[11:16]} · net after {ui.inr(d['costs_actual'])} costs")


def _exit_block(d: dict, settings) -> str:
    now_px = d["last"] if d["open"] else (d["exit_price"] or d["last"])
    lines = [views.exit_rule(settings, d["part"])]
    if not d["open"]:
        lines.insert(0, f"Sold: {d['exit_reason'] or 'exit rule'}.")
    return (ui.exit_rail(d["stop"], d["entry_price"], now_px, d["target"]) if d["stop"] else "") + (
        '<ul class="ax-bul">' + "".join(f"<li>{ui.esc(x)}</li>" for x in lines) + "</ul>")


def _detail_panel(d: dict, settings) -> str:
    """The trade panel beside the Trades table (W02)."""
    pnl, pc, line = _trade_numbers(d)
    c = ui.tone(pnl)
    state = ui.tag("OPEN", "on") if d["open"] else ui.tag("CLOSED", "mute")
    head = (f'<div class="ax-row" style="align-items:flex-start"><div style="display:flex;gap:10px;align-items:flex-start">'
            f'{ui.side_badge("BUY")}<div><div class="ax-h" style="font-size:18px;font-weight:700;line-height:1.1">'
            f'{ui.esc(d["symbol"])}</div><div class="ax-p" style="font-size:13px">{ui.esc(d["part"].title())} · '
            f'{ui.esc(d["book"].title())} · {ui.esc(d["entry_ts"][11:19])}</div></div></div>{state}</div>')
    big = (f'<div><span class="ax-big" style="color:{c}">{ui.inr(pnl, sign=True)}</span> '
           f'<span style="color:{c};font:500 13px var(--body)">{ui.pct(pc)} · {ui.esc(line)}</span></div>')
    body = (head + big + '<hr class="ax-hr">'
            + f'<div class="ax-h">Why Axon bought</div><div class="ax-p">{ui.esc(d["why"] or "signal recorded at entry")}</div>'
            + '<div class="ax-h">Exit plan</div>' + _exit_block(d, settings)
            + '<div class="ax-h">Checked before buying</div>' + _verdict_ticks(d)
            + f'<div class="ax-btns" style="margin-top:auto;padding-top:var(--s-sm)">'
            + ui.btn("Open stock page", f"/stock?symbol={d['symbol']}", "wide")
            + ui.btn("Message trail", "/agents", "primary wide") + "</div>")
    return f'<div class="ax-card" style="min-height:560px">{body}</div>'


def _detail_phone(d: dict, settings, period: str, f: str) -> str:
    """One trade on the phone (M04)."""
    pnl, pc, line = _trade_numbers(d)
    c = ui.tone(pnl)
    q, px = d["quantity"], d["entry_price"]
    state = ui.tag("OPEN", "on") if d["open"] else ui.tag("CLOSED", "mute")
    return (f'<div class="ax-crumb"><a href="{_trades_href(period, f)}" target="_self">‹ Trades</a></div>'
            f'<div class="ax-row" style="align-items:center"><div style="display:flex;gap:10px;align-items:center">'
            f'{ui.side_badge("BUY")}<div><div class="ax-title" style="font-size:22px">{ui.esc(d["symbol"])}</div>'
            f'<div class="ax-p" style="font-size:13px">{ui.esc(d["part"].title())} · {ui.esc(d["book"].title())}</div>'
            f'</div></div>{state}</div>'
            + ui.kcard("", f'<div class="ax-h">Bought {q:,} shares at {ui.inr(px, 2)}</div>'
                           f'<div class="ax-p" style="font-size:13px">{ui.esc(d["entry_ts"][8:10])}/'
                           f'{ui.esc(d["entry_ts"][5:7])} · {ui.esc(d["entry_ts"][11:19])} · {ui.inr(q * px)} invested</div>'
                           f'<div><span class="ax-big" style="color:{c}">{ui.inr(pnl, sign=True)}</span> '
                           f'<span style="color:{c};font:500 13px var(--body)">{ui.pct(pc)} · {ui.esc(line)}</span></div>')
            + ui.kcard("Why Axon bought", f'<div class="ax-p">{ui.esc(d["why"] or "signal recorded at entry")}</div>')
            + ui.kcard("Exit plan", _exit_block(d, settings))
            + ui.kcard("Checked before buying", _verdict_ticks(d))
            + f'<div class="ax-btns">{ui.btn("Open stock page", f"/stock?symbol={d["symbol"]}", "wide")}'
              f'{ui.btn("Message trail", "/agents", "primary wide")}</div>')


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


# ---------------------------------------------------------------------- W04 / M07 Positions
def _sells(h: dict, settings) -> str:
    if h["part"] == "intraday":
        return settings.intraday.forced_exit
    if h["part"] == "swing" and h["stop"]:
        return f"{'Trail' if h['half_sold'] else 'Stop'} {ui.inr(h['stop'])}"
    return "Rebalance"


@st.fragment(run_every=REFRESH)
def positions_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    s = summary(ledger, book, now)
    held = views.positions(ledger, book, now)
    parts = views.parts(ledger, settings, book, now)
    rk = views.risk_now(ledger, settings, book, now)
    view = _qp("view", "open", ("open", "holdings", "closed"))
    open_ = [h for h in held if h["part"] != "core"]
    core = [h for h in held if h["part"] == "core"]
    day = now.astimezone(IST).date().isoformat()
    closed = [dict(c) for c in ledger.closed_positions(book) if (c["exit_ts"] or "")[:10] == day]
    value = s["value"] or 1.0
    invested = sum(h["invested"] for h in held)
    open_pnl = sum(h["pnl"] for h in held)
    big = max(held, key=lambda h: h["value"]) if held else None
    seg = ui.segmented([(f"Open {len(open_)}", "/positions?view=open"), (f"Holdings {len(core)}", "/positions?view=holdings"),
                        (f"Closed today {len(closed)}", "/positions?view=closed")],
                       {"open": f"Open {len(open_)}", "holdings": f"Holdings {len(core)}",
                        "closed": f"Closed today {len(closed)}"}[view])
    kp = [("Invested", ui.inr(invested), f"{invested / value * 100:.0f}% of the book", ui.TEXT),
          ("Open P&L", ui.inr(open_pnl, sign=True), ui.pct(open_pnl / invested * 100 if invested else 0), ui.tone(open_pnl)),
          ("Cash", ui.inr(s["cash"]), f"{s['cash'] / value * 100:.0f}% of the book", ui.TEXT),
          ("Largest position", big["symbol"] if big else "–",
           f"{big['value'] / value * 100:.1f}% of the book" if big else "no positions", ui.TEXT)]
    shown = {"open": open_, "holdings": core, "closed": []}[view]
    lock = settings.intraday.daily_profit_lock_pct
    risk = ui.kcard("Risk now", ui.kv([
        ("If every stop is hit", ui.inr(rk["at_stops"], sign=True)),
        ("Daily loss stop", f"−{ui.inr(rk['day_limit'])} ({settings.intraday.daily_loss_stop_pct:g}%)"),
        ("Daily profit lock", f"{lock:g}% of each part" if lock else "off"),
        ("Held with no stop", ui.inr(rk["no_stop_value"]) if rk["no_stop_value"] else "none"),
    ], colours=[ui.LOSS if rk["at_stops"] < 0 else "", "", "", ""])
        + '<div class="ax-p" style="font-size:13px">Paper money only. Each part stays paper until you confirm LIVE.</div>')

    # ---- web (W04)
    with _web("positions"):
        _html(ui.page_head("Positions", "What Axon holds right now, and where each one would be sold", seg))
        _html(ui.kpis(kp))
        left, right = st.columns([2.4, 1])
        with left:
            if view == "closed":
                cols = [("Stock", "minmax(96px,1.3fr)", "L"), ("Part", "minmax(64px,.7fr)", "Lo"),
                        ("Qty", "minmax(44px,.5fr)", "R"), ("Bought", "minmax(80px,.8fr)", "R"),
                        ("Sold", "minmax(80px,.8fr)", "R"), ("P&L", "minmax(84px,.8fr)", "R"),
                        ("Reason", "minmax(120px,1.4fr)", "Lo")]
                cells = [[f'<span class="b">{ui.esc(c["symbol"].replace("-EQ", ""))}</span>',
                          f'<span class="m">{ui.esc(c["part"].title())}</span>', f"{c['quantity']:,}",
                          ui.inr(c["entry_price"], 2), ui.inr(c["exit_price"] or 0, 2),
                          f'<b style="color:{ui.tone(c["realized_pnl"] or 0)}">{ui.inr(c["realized_pnl"] or 0, sign=True)}</b>',
                          f'<span class="m">{ui.esc(c["exit_reason"] or "")}</span>'] for c in closed]
                table = ui.grid_table(cols, cells, [f"/trades?period=Today&id={c['id']}" for c in closed])
                title = "Closed today"
            else:
                table = _positions_table(shown, settings)
                title = "Open positions" if view == "open" else "Holdings"
            _html(ui.kcard(title, table if (shown or closed) else '<div class="ax-p">Nothing here right now.</div>',
                           right="<span>Sorted by part</span>"))
        with right:
            total = sum(max(0.0, p["value"]) for p in parts) + max(0.0, s["cash"]) or 1.0
            _html(ui.kcard("Money by part",
                           ui.split_bar([(max(0.0, p["value"]), ui.PART_COLOUR[p["part"]]) for p in parts]
                                        + [(max(0.0, s["cash"]), ui.RAISED)])
                           + ui.part_rows([(p["part"].title(), f"{ui.lakh(p['value'])} · {p['positions']} open"
                                            + (" · ETFs, long-term" if p["part"] == "core" else
                                               f" · sold by {settings.intraday.forced_exit}" if p["part"] == "intraday"
                                               else ""),
                                            f"{max(0.0, p['value']) / total * 100:.0f}%", ui.PART_COLOUR[p["part"]])
                                           for p in parts]
                                          + [("Cash", ui.lakh(s["cash"]), f"{max(0.0, s['cash']) / total * 100:.0f}%",
                                              ui.FAINT)])))
            _html(risk)

    # ---- phone (M07)
    pview = "holdings" if view == "holdings" else "open"
    pshown = core if pview == "holdings" else open_
    by_part = " · ".join(str(sum(1 for h in held if h["part"] == p)) for p in ("core", "swing", "intraday"))
    seg_p = ui.segmented([(f"Open ({len(open_)})", "/positions?view=open"), (f"Holdings ({len(core)})",
                                                                              "/positions?view=holdings")],
                         f"Open ({len(open_)})" if pview == "open" else f"Holdings ({len(core)})")
    cards = "".join(
        f'<a class="ax-pcard" href="/stock?symbol={ui.esc(h["symbol"])}" target="_self">'
        f'<div class="ax-row"><span><span class="sym">{ui.esc(h["symbol"])}</span> {ui.tag(h["part"].title(), "mute")}'
        f'</span><b style="color:{ui.tone(h["pnl"])}">{ui.inr(h["pnl"], sign=True)}</b></div>'
        f'<div class="ax-row"><span class="s">{h["quantity"]:,} @ {ui.inr(h["avg_price"], 2)}</span>'
        f'<span class="s">now {ui.inr(h["ltp"], 2)}</span></div>'
        + (ui.rail(h["stop"], h["avg_price"], h["ltp"], h["target"]) if h["stop"] else
           '<span class="s">Long-term, no stop</span>') + "</a>" for h in pshown)
    _html('<div class="ax-only-phone"><div class="ax-stack">' + ui.phone_head("Positions", book)
          + seg_p.replace('class="ax-seg"', 'class="ax-seg ax-segfull"')
          + f'<div class="ax-card"><div class="ax-cols3"><div><div class="v" style="color:{ui.tone(open_pnl)}">'
            f'{ui.inr(open_pnl, sign=True)}</div><div class="l">Open P&amp;L</div></div><div><div class="v">'
            f'{ui.lakh(invested)}</div><div class="l">Invested</div></div><div><div class="v">{by_part}</div>'
            f'<div class="l">core · swing · intraday</div></div></div></div>'
          + (cards or '<div class="ax-p">Nothing here right now.</div>')
          + '<div class="ax-p" style="font-size:12px">Red dot = stop loss · line = where Axon bought · ring = price now</div>'
          + risk + "</div></div>")
    _tabs("positions")


def _positions_table(rows: List[dict], settings) -> str:
    cols = [("Stock", "minmax(96px,1.2fr)", "L"), ("Part", "minmax(60px,.6fr)", "Lo"), ("Qty", "minmax(58px,.6fr)", "R"),
            ("Avg", "minmax(76px,.8fr)", "Ro"), ("Now", "minmax(76px,.8fr)", "R"),
            ("Stop → now", "minmax(80px,1.1fr)", "Lo"), ("P&L", "minmax(84px,.8fr)", "R"),
            ("Sells", "minmax(96px,.9fr)", "R")]
    cells = []
    for h in rows:
        cells.append([f'<span class="b">{ui.esc(h["symbol"])}</span>', f'<span class="m">{ui.esc(h["part"].title())}</span>',
                      f"{h['quantity']:,}", ui.inr(h["avg_price"], 2), ui.inr(h["ltp"], 2),
                      ui.rail(h["stop"], h["avg_price"], h["ltp"], h["target"]) if h["stop"]
                      else '<span class="m">Long-term, no stop</span>',
                      f'<b style="color:{ui.tone(h["pnl"])}">{ui.inr(h["pnl"], sign=True)}</b>',
                      f'<span class="m">{ui.esc(_sells(h, settings))}</span>'])
    return ui.grid_table(cols, cells, [f"/stock?symbol={h['symbol']}" for h in rows])


# ---------------------------------------------------------------------- W05 / M09 Safety
def _say(c: dict) -> str:
    """An agent's latest job in words: 'feed_status' -> 'Feed status'."""
    if c["state"] in ("off", "not started", "down"):
        return c["line"]
    job = (c.get("latest") or "").replace("_", " ").replace(".", " ").strip()
    return job[:1].upper() + job[1:] if job else "No job yet today"



def _stop_card(phone: bool = False) -> str:
    slider = ('<div class="ax-slide" aria-label="Stop: send /kill in Telegram"><b>›</b>Send /kill in Telegram · '
              'stops all new trades</div>' if phone else "")
    return (f'<div id="stop"></div>' + ui.kcard("Stop all new trades", slider
            + '<div class="ax-p">Send <b>/kill</b> to Axon in Telegram to stop every new trade at once. Open positions '
              'keep their stops and exits. <b>/resume</b> lifts it; <b>/clear</b> clears an alarm halt (never a loss '
              'stop or the profit lock). This monitor is read-only and cannot change anything.</div>'))


@st.fragment(run_every=REFRESH)
def safety_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    sf = views.safety(ledger, settings, book, now)
    ag = views.agents_summary(ledger, now)
    rules = views.rules_today(ledger, settings, cal, book, now)
    kill = sf["kill"]
    halted = bool(kill.get("active")) or sf["halted"]
    if kill.get("active"):
        why = f"All new trades stopped at {str(kill.get('ts', ''))[11:16]} (kill switch)"
        more = "Open positions are kept and still sold by their exits. Send /resume in Telegram to lift it."
        resume = "Resume trading"
    elif sf["halted"]:
        why = "Intraday stopped for today"
        more = (f"The daily loss stop or an alarm halted intraday. Open positions are kept and still sold by "
                f"{settings.intraday.forced_exit}. Swing and core are not affected. /clear lifts an alarm halt only, "
                "never a loss stop or the profit lock.")
        resume = "Resume intraday"
    banner = ""
    if halted:
        banner = (f'<div class="ax-banner warn"><div style="display:flex;gap:var(--s-sm);align-items:flex-start">'
                  f'{ui.tag("HALTED", "warn")}<div><div class="ax-h">{ui.esc(why)}</div><div class="ax-p" '
                  f'style="font-size:13px">{ui.esc(more)}</div></div></div><div class="ax-btns">'
                  + ui.btn("See message trail", "/agents") + ui.btn(resume, "#stop", "primary") + "</div></div>")
    ok_card = (f'<div class="ax-okcard{" warn" if halted else ""}"><div class="t">● '
               f'{"Trading is halted" if halted else "All clear · trading normally"}</div><div class="ax-p" '
               f'style="font-size:13px">{ui.esc(_agents_line(ag))}. {ui.esc(_orders_note(ag))}</div></div>')
    v = views.agents(ledger, now)
    state = {"working": ("Alive", "ok"), "idle": ("Alive", "ok"), "down": ("Down", "bad"), "off": ("Off", "mute"),
             "not started": ("Not started", "mute")}
    cols = [("Agent", "minmax(110px,1fr)", "L"), ("Job", "minmax(110px,1fr)", "Lo"), ("Last", "minmax(48px,.45fr)", "L"),
            ("Latest message", "minmax(120px,1.6fr)", "Lo"), ("State", "minmax(64px,.5fr)", "R")]
    cells = [[f'<span class="b"><span class="dot" style="background:{ui.AGENT_DOT.get(c["name"], ui.MUTED)}">'
              f'</span>{ui.esc(c["title"])}</span>', f'<span class="m">{ui.esc(SHORT_JOB.get(c["name"], c["job"]))}</span>',
              f'<span class="m">{ui.esc(c["last"])}</span>', ui.esc(_say(c)[:60]),
              ui.tag(*state.get(c["state"], ("–", "mute")))] for c in v["cards"]]
    agents = ui.kcard("Agents", ui.grid_table(cols, cells, ["/agents"] * len(cells)),
                      right=f"<span>{ag['up']} of {ag['total']} alive · {ag['jobs']} jobs today</span>")

    # ---- web (W05)
    with _web("safety"):
        _html(ui.page_head("Safety", "Rules that stop trading, and the nine agents that run Axon",
                           ui.btn("Stop new trades", "#stop", "danger-solid", "Send /kill to Axon in Telegram")))
        _html(banner or ok_card)
        a, b = st.columns([1, 2.1])
        with a:
            _html(ui.kcard("Rules today", ui.rule_rows(rules)))
        with b:
            _html(agents)
        _html(_stop_card())

    # ---- phone (M09)
    used = sf["day_used_pct"]
    lock = settings.intraday.daily_profit_lock_pct
    limits = (f'<div class="ax-row"><span class="ax-h" style="font-size:14px">Daily loss stop '
              f'({settings.intraday.daily_loss_stop_pct:g}%)</span><span class="ax-p" style="font-size:13px">'
              f'{ui.inr(sf["day_loss"])} of −{ui.inr(sf["day_limit"])}</span></div>'
              + ui.bar(used, ui.LOSS if used >= 100 else ui.BRAKE if used else ui.PROFIT)
              + (f'<div class="ax-row"><span class="ax-h" style="font-size:14px">Profit lock ({lock:g}%)</span>'
                 f'<span class="ax-p" style="font-size:13px">{lock:g}% of each part</span></div>' if lock else ""))
    b = settings.brakes
    brakes = ui.rule_rows([(f"−{b.halve_risk_at:g}%", "Halve the risk per trade", "BRAKE", "warn"),
                           (f"−{b.no_new_entries_at:g}%", "No new swing or intraday entries", "BRAKE", "warn"),
                           (f"−{b.close_satellites_at:g}%", "Close swing and intraday; lock", "LOCK", "bad")])
    _html('<div class="ax-only-phone"><div class="ax-stack">' + ui.phone_head("Safety", book)
          + (banner or ok_card) + _stop_card(phone=True)
          + ui.kcard("Today's limits", limits)
          + ui.kcard("Drawdown brakes", brakes, right=f'<span style="color:var(--brake)">now −{sf["drawdown"]:.1f}% '
                                                     f'from peak</span>')
          + ui.kcard("Rules today", ui.rule_rows(rules)) + "</div></div>")
    _tabs("safety")


# ---------------------------------------------------------------------- W06 Reports
def _register_table(reg: List[dict], limit: int = 0, notes: bool = False) -> str:
    kind = {"live": "ok", "paper": "on", "candidate": "mute", "rejected": "bad", "retired": "mute"}
    rows = reg[:limit] if limit else reg
    cols = [("Strategy", "minmax(120px,1.3fr)", "L"), ("Part", "minmax(60px,.6fr)", "Lo"),
            ("Since", "minmax(70px,.6fr)", "L"), ("Status", "minmax(84px,.6fr)", "R")]
    if notes:
        cols.insert(3, ("Note", "minmax(160px,2.4fr)", "Lo"))
    cells = []
    for r in rows:
        c = [f'<span class="b">{ui.esc(r["name"])}</span>', f'<span class="m">{ui.esc(r["part"])}</span>',
             f'<span class="m">{ui.esc((r["since"] or "")[:10])}</span>', ui.tag(r["stage"].upper(),
                                                                                   kind.get(r["stage"], "mute"))]
        if notes:
            c.insert(3, f'<span class="m" title="{ui.esc(r["note"])}">{ui.esc(r["note"][:120])}</span>')
        cells.append(c)
    return ui.grid_table(cols, cells) if cells else '<div class="ax-p">No strategies registered yet.</div>'


def _learned(ledger, reg: List[dict]) -> str:
    items = []
    if hasattr(ledger, "messages"):
        items = [m["subject"] for m in ledger.messages(agent="peer_review", limit=200) if m["kind"] == "finding"][:4]
    if not items:
        items = [f"{r['name']}: {r['note']}" for r in reg if r["stage"] in ("rejected", "retired") and r["note"]][:4]
    if not items:
        return '<div class="ax-p">Nothing yet.</div>'
    return '<ul class="ax-bul">' + "".join(f"<li>{ui.esc(x[:160])}</li>" for x in items) + "</ul>"


def _peer_review(ledger) -> str:
    rows = []
    if hasattr(ledger, "messages"):
        rows = [m for m in ledger.messages(agent="peer_review", limit=200) if m["kind"] in ("review", "finding")][:6]
    if not rows:
        return ui.rule_rows([("No review yet", "The first review runs after the close", "WAIT", "mute")])
    return ui.rule_rows([(m["subject"][:60], f"{m['ts'][8:10]}/{m['ts'][5:7]} {m['ts'][11:16]}",
                          "NOTE" if m["kind"] == "finding" else "OK", "warn" if m["kind"] == "finding" else "ok")
                         for m in rows])


@st.fragment(run_every="120s")
def reports_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    tab = _qp("tab", "today", ("today", "week", "register"))
    s = summary(ledger, book, now)
    reg = ledger.strategies() if hasattr(ledger, "strategies") else []
    day = views.last_session_day(ledger, book, now)
    today_rows = views.day_trades(ledger, book, now, day=day)
    week_rows = views.day_trades(ledger, book, now, period="Week", day=day, limit=5000)
    td, wk = views.trade_summary(today_rows), views.trade_summary(week_rows)
    week = views.value_series(ledger, book, now, 7)
    week_pct = (week[-1]["value"] / week[0]["value"] - 1) * 100 if len(week) > 1 else 0.0
    first = ledger._q("SELECT ts FROM nav_history WHERE book=? ORDER BY ts LIMIT 1", (book,))
    start = datetime.fromisoformat(first[0]["ts"]).strftime("%d %b") if first else "the start"
    gross = td["realised"] + td["costs"]
    seg = ui.segmented([("Today", "/reports?tab=today"), ("Weekly review", "/reports?tab=week"),
                        ("Strategy register", "/reports?tab=register")],
                       {"today": "Today", "week": "Weekly review", "register": "Strategy register"}[tab])
    _html(ui.page_head("Reports", "What Axon did, what it cost, and how each part is doing",
                       seg + ui.btn("Evening wrap", "/wrap")))
    _html(ui.kpis([
        ("Realised today", ui.inr(td["realised"], sign=True), f"{td['sells']} sells · {td['won']} in profit",
         ui.tone(td["realised"])),
        ("Costs today", ui.inr(td["costs"]), f"{td['costs'] / gross * 100:.0f}% of gross profit" if gross > 0
         else "no gross profit to compare", ui.TEXT),
        ("Week so far", ui.pct(week_pct), f"{len(week_rows)} trades", ui.tone(week_pct)),
        (f"Since start ({start})", ui.pct(s["return_pct"]), book, ui.tone(s["return_pct"]))]))
    if tab == "register":
        _html(ui.kcard("Strategy register", _register_table(reg, notes=True),
                       right=f"<span>{len(reg)} strategies</span>"))
        _tabs("more")
        return
    if tab == "week":
        rows = _with_links(week_rows, "Week")
        _html(ui.kcard("This week's buys and sells", ui.trade_table(rows[:60], HOME_COLUMNS, empty="No trades this week."),
                       right=f"<span>{wk['buys']} buys · {wk['sells']} sells · realised "
                             f"{ui.inr(wk['realised'], sign=True)}</span>{_link('All →', _trades_href('Week'))}"))
        _tabs("more")
        return
    left, right = st.columns([2.15, 1])
    with left:
        prob = {p["part"]: p for p in views.probation(ledger, book)}
        closed = ledger.closed_positions(book)
        cols = [("Part", "minmax(70px,.8fr)", "L"), ("Trades", "minmax(56px,.6fr)", "R"),
                ("Pass test", "minmax(70px,.7fr)", "Ro"), ("Avg net", "minmax(80px,.8fr)", "R"),
                ("Win rate", "minmax(64px,.6fr)", "R"), ("Verdict", "minmax(70px,.6fr)", "R")]
        cells = []
        for part in ("swing", "intraday"):
            p = prob.get(part)
            mine = [c for c in closed if c["part"] == part]
            wins = sum(1 for c in mine if (c["realized_pnl"] or 0) > 0)
            if p is None:
                continue
            verdict = (("PASS", "ok") if p["passed"] else ("WAIT", "mute") if p["trades"] < p["required"]
                       else ("FAIL", "bad"))
            cells.append([f'<span class="b">{part.title()}</span>', str(p["trades"]), f"{p['trades']} / {p['required']}",
                          f'<span style="color:{ui.tone(p["avg_net"])}">{ui.inr(p["avg_net"], sign=True)}</span>',
                          f"{wins / len(mine) * 100:.0f}%" if mine else "–", ui.tag(*verdict)])
        _html(ui.kcard("Paper result by part", ui.grid_table(cols, cells) if cells else
                       '<div class="ax-p">No closed paper trades yet.</div>',
                       right="<span>Pass test: enough trades, net after costs above zero</span>"))
        _html(ui.kcard("Strategy register", _register_table(reg, limit=6),
                       right=_link(f"All {len(reg)} →", "/reports?tab=register")))
    with right:
        _html(ui.kcard("Peer review · last night", _peer_review(ledger)))
        _html(ui.kcard("What Axon learned", _learned(ledger, reg)))
    _tabs("more")


# ---------------------------------------------------------------------- Learning (sidebar item)
def learning_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    reg = ledger.strategies() if hasattr(ledger, "strategies") else []
    _html(ui.page_head("Learning", "What Axon tested, what it keeps, and what every signal would have made"))
    left, right = st.columns([2.15, 1])
    with left:
        _html(ui.kcard("Strategy register", _register_table(reg, notes=True), right=f"<span>{len(reg)} strategies</span>"))
    with right:
        _html(ui.kcard("What Axon learned", _learned(ledger, reg)))
        _html(ui.kcard("Peer review", _peer_review(ledger)))
    with _box("lab"):
        _lab_tab(settings)
    _tabs("more")


# ---------------------------------------------------------------------- W07 Settings
def me_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    s = summary(ledger, book, now)
    split = settings.capital_split
    lock = settings.intraday.daily_profit_lock_pct
    nxt = now.year + 1
    try:
        free = shutil.disk_usage(str(settings.db_path.resolve().anchor or ".")).free / 1e9
        disk = (f"{free:.0f} GB free", "ok" if free > 20 else "warn")
    except OSError:
        disk = ("unknown", "mute")
    feed = views.feed_tile(ledger, settings, cal, now)
    _html(ui.page_head("Settings", "Paper book, safety rules, alerts and data"))
    a, b = st.columns(2)
    with a:
        _html(ui.kcard("Paper book", ui.kv([
            ("Starting capital", ui.esc(ui.inr(s["deposits"]))),
            ("Split", ui.esc(" / ".join(f"{v:g}" for v in split.values()) + " · core, swing, intraday")),
            ("Intraday list", ui.esc(f"Top {settings.intraday_universe_top:,} NSE + BSE stocks")),
            ("Mode", ui.tag("PAPER · LIVE locked", "on")),
        ], sep=True, raw=True)))
        with _box("book"):
            st.selectbox("Book shown", ["paper", "live", "test"], key="book_me",
                         index=["paper", "live", "test"].index(book),
                         on_change=lambda: st.session_state.update(book=st.session_state["book_me"]))
        _html(ui.kcard("Alerts", ui.kv([
            ("Telegram alerts", ui.toggle(bool(settings.telegram_token))),
            ("Every buy and sell", ui.toggle(True)),
            ("Morning brief and evening wrap", ui.toggle(True)),
            ("Quiet hours", ui.esc("none: alarms always reach you")),
        ], sep=True, raw=True) + '<div class="ax-p" style="font-size:13px">Switches show what is set in .env on the PC; '
                                 'they cannot be changed here.</div>'))
    with b:
        _html(ui.kcard("Safety rules", ui.kv([
            (f"Daily loss stop ({settings.intraday.daily_loss_stop_pct:g}%)",
             ui.toggle(settings.intraday.daily_loss_stop_pct > 0)),
            (f"Daily profit lock ({lock:g}%)", ui.toggle(bool(lock))),
            (f"Drawdown brakes (−{settings.brakes.halve_risk_at:g}%, −{settings.brakes.no_new_entries_at:g}%, "
             f"−{settings.brakes.close_satellites_at:g}%)", ui.toggle(True)),
            ("Results-day gate", ui.toggle(settings.events_file.exists())),
            ("Risk and Compliance check every order", ui.toggle(True)),
            ("Release gate before LIVE", ui.toggle(True)),
        ], sep=True, raw=True)))
        _html(ui.kcard("Data and PC", ui.kv([
            (f"NSE holidays {nxt}", ui.tag("Loaded", "ok") if cal.has_year(nxt) else ui.tag("Missing — add the list", "warn")),
            ("Live price feed", ui.esc(feed[1])),
            ("Disk space", ui.tag(*disk)),
            ("Dashboard access", ui.esc("Tailscale · your own devices only")),
        ], sep=True, raw=True)))
        _html(ui.kcard("More", ui.menu_list([
            ("safety", ui.BRAND, "Modes and the LIVE gate", "Every part is on paper", "", "/modes"),
            ("reports", ui.SWING, "Morning brief", "Is it a green-light day?", "", "/brief"),
            ("wallet", ui.PROFIT, "Income", "Month-end payout rule", "", "/income"),
            ("alerts", ui.LOSS, "Alerts", "Everything Axon told you", "", "/alerts")])))
    _tabs("more")


# ---------------------------------------------------------------------- M11 More (phone hub)
def more_screen() -> None:
    ledger, settings, cal, now, book = _ctx()
    s = summary(ledger, book, now)
    ag = views.agents_summary(ledger, now)
    reg = ledger.strategies() if hasattr(ledger, "strategies") else []
    paper = sum(1 for r in reg if r["stage"] == "paper")
    rejected = sum(1 for r in reg if r["stage"] in ("rejected", "retired"))
    modes = ", ".join(f"{p['part']}" for p in views.parts(ledger, settings, book, now))
    _html(ui.phone_head("More", book))
    _html(f'<div class="ax-heroc"><div class="l">{ui.esc(book.title())} book</div><div class="v">{ui.inr(s["value"])}'
          f'</div><div class="s">All three parts on {ui.esc(book.upper())}. LIVE stays parked until you confirm.</div></div>')
    _html('<div class="ax-h">Your system</div>' + ui.kcard("", ui.menu_list([
        ("agents", "#8B5CF6", "Agents", "Who is doing what right now",
         f'<span style="color:var(--profit)">{ag["up"]}/{ag["total"]} alive</span>' if ag["running"] else "off", "/agents"),
        ("alerts", ui.LOSS, "Alerts", "Every buy, sell and alarm", "", "/alerts"),
        ("reports", ui.BRAND, "Reports", "Today's report and weekly review", "", "/reports"),
        ("learning", "#A855F7", "Strategies", f"{paper} in paper · {rejected} rejected", "", "/learning")])))
    _html('<div class="ax-h">Settings</div>' + ui.kcard("", ui.menu_list([
        ("settings", ui.MUTED, "Modes and LIVE gate", f"{modes}: {book.upper()}", "", "/modes"),
        ("send", ui.PROFIT, "Telegram alerts", "Connected · /kill and /clear work" if settings.telegram_token
         else "Not set", "", "/me"),
        ("wallet", ui.BRAKE, "Capital and payouts", f"{ui.lakh(s['deposits'])} {book} · monthly income", "", "/income"),
        ("reports", ui.SWING, "Morning brief and evening wrap", "Is it a green-light day? How did it go?", "", "/brief")])))
    _tabs("more")
