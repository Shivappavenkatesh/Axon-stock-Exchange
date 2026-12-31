"""Portfolio views behind the dashboard and Telegram /pnl."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from axon.models import Part
from axon.portfolio import by_part, holdings, performance, pnl_text, summary, trades
from tests.conftest import MONDAY, at


def _buy(ledger, symbol, part, qty, price, ts, stop=None, target=None, costs=10.0):
    return ledger.open_position(ts=ts, book="paper", part=part, symbol=symbol, token="1", exchange="NSE",
                                quantity=qty, price=price, costs=costs, stop=stop, target=target,
                                meta={"reason": "test entry", "sector": "IT", "original_quantity": qty})


def _fill(ledger, pid, symbol, part, side, qty, price, ts):
    return ledger.record_order(ts=ts, book="paper", part=part, symbol=symbol, side=side, quantity=qty,
                               order_type="MARKET", reference_price=price, status="FILLED", fill_price=price,
                               filled_quantity=qty, expected_cost=5.0, actual_cost=5.0, reason="test",
                               position_id=pid)


def test_holdings_show_broker_style_pnl(system):
    ledger = system.ledger
    _buy(ledger, "AAA-EQ", Part.SWING, 10, 100.0, at(10, 0), stop=95, target=110)
    ledger.update_marks({"AAA-EQ": 105.0}, book="paper")
    h = holdings(ledger, "paper", at(15, 0))[0]
    assert h["symbol"] == "AAA" and h["invested"] == 1000 and h["value"] == 1050
    assert h["pnl"] == 50 and h["pnl_pct"] == 5.0
    assert h["to_stop_pct"] == pytest.approx(-9.52, abs=0.01) and h["to_target_pct"] == pytest.approx(4.76, abs=0.01)


def test_summary_totals_realised_unrealised_costs_and_today(system):
    ledger = system.ledger
    ledger.snapshot_nav("paper", MONDAY.replace(hour=15) - timedelta(days=3))  # previous close: 100 per unit
    pid = _buy(ledger, "AAA-EQ", Part.SWING, 10, 100.0, at(10, 0))
    ledger.close_position(pid, ts=at(11, 0), price=120.0, costs=10.0, reason="target")
    _buy(ledger, "BBB-EQ", Part.INTRADAY, 10, 100.0, at(11, 0))
    ledger.update_marks({"BBB-EQ": 90.0}, book="paper")
    s = summary(ledger, "paper", at(12, 0))
    assert s["realised"] == pytest.approx(200 - 20)
    assert s["unrealised"] == -100
    assert s["value"] == pytest.approx(1_000_000 + 180 - 100 - 10)
    assert s["today_pnl"] == pytest.approx(s["value"] - 1_000_000, abs=1)
    assert s["deposits"] == 1_000_000 and s["positions"] == 1


def test_trades_and_parts(system):
    ledger = system.ledger
    pid = _buy(ledger, "AAA-EQ", Part.SWING, 10, 100.0, at(10, 0))
    ledger.reduce_position(pid, 5, ts=at(11, 0), price=110, costs=0, reason="target hit: half sold")
    ledger.reduce_position(pid, 5, ts=at(12, 0), price=105, costs=0, reason="trail")
    t = trades(ledger, "paper")[0]
    assert t["quantity"] == 10 and t["partial"] and t["pnl"] == pytest.approx(50 + 25 - 10)
    swing = [p for p in by_part(ledger, "paper", at(13, 0), system.settings.capital_split) if p["part"] == "swing"][0]
    assert swing["trades"] == 1 and swing["win_rate"] == 100.0


def test_performance_against_nifty(system):
    ledger = system.ledger
    for i, (npu_price, nifty) in enumerate([(100.0, 24000), (110.0, 24480), (105.0, 24240)]):
        day = MONDAY + timedelta(days=i)
        pid = _buy(ledger, "AAA-EQ", Part.CORE, 1000, 100.0, day, costs=0) if i == 0 else None
        if pid is None:
            ledger.update_marks({"AAA-EQ": npu_price}, book="paper")
        ledger.snapshot_nav("paper", day.replace(hour=15, minute=30))
        ledger.save_benchmark(day.date(), nifty)
    p = performance(ledger, "paper")
    assert p["axon"][0] == 100 and p["nifty"] == [100, 102, 101]
    assert p["axon"][1] == pytest.approx(101.0) and p["drawdown"][2] < 0
    assert p["nifty_return_pct"] == 1.0


def test_post_close_records_the_nifty_close(system):
    from axon.scheduler import Scheduler

    Scheduler(system).post_close(at(15, 35))
    assert system.ledger.benchmark_series() == {MONDAY.date().isoformat(): 24000.0}


def test_pnl_text_and_dashboard_endpoints(system):
    from werkzeug.security import generate_password_hash

    from axon.web.app import create_app

    _buy(system.ledger, "AAA-EQ", Part.SWING, 10, 100.0, at(10, 0))
    system.ledger.update_marks({"AAA-EQ": 104.0}, book="paper")
    text = pnl_text(system.ledger, "paper", at(12, 0))
    assert "Axon P&L (paper book)" in text and "AAA +4.0%" in text
    app = create_app(system, username="u", password_hash=generate_password_hash("p"), secret_key="k",
                     clock=lambda: at(12, 0))
    c = app.test_client()
    assert c.get("/api/portfolio").status_code == 401
    c.post("/login", data={"username": "u", "password": "p"})
    port = c.get("/api/portfolio").get_json()
    assert port["summary"]["book"] == "paper" and port["holdings"][0]["symbol"] == "AAA"
    assert set(port["core_mix"]) == {"equity", "gold", "debt"} and len(port["parts"]) == 3
    assert c.get("/api/trades").status_code == 200 and c.get("/api/performance").status_code == 200
    page = c.get("/").get_data(as_text=True)
    assert "Portfolio" in page and "Orders &amp; trades" in page and "/api/trade\"" not in page


def test_tax_nets_losses_within_each_financial_year(system):
    from datetime import datetime

    from axon.clock import IST
    from axon.config import TaxRates
    from axon.tax import estimated_tax, financial_year

    led = system.ledger
    rates = TaxRates(intraday_pct=30, stcg_pct=20, ltcg_pct=12.5)
    ts = lambda y, m: datetime(y, m, 10, 12, 0, tzinfo=IST)  # noqa: E731
    for when, gain, cat in [((2025, 5), 100_000, "stcg"), ((2025, 9), -60_000, "stcg"),   # FY25-26: net 40,000
                            ((2026, 2), 300_000, "ltcg"),                                 # minus the 1.25L exemption
                            ((2026, 6), -50_000, "stcg"), ((2026, 7), 80_000, "ltcg"),     # FY26-27: loss set off vs LTCG
                            ((2026, 8), 10_000, "intraday")]:
        led.record_tax(ts=ts(*when), book="paper", part=Part.SWING, symbol="X", gain=gain, category=cat,
                       est_tax=max(0, gain) * 0.2, position_id=1)
    assert financial_year(ts(2026, 2).date()) == "FY2025-26" and financial_year(ts(2026, 4).date()) == "FY2026-27"
    fy25 = 40_000 * 0.20 + (300_000 - 125_000) * 0.125
    fy26 = 0 + max(0, 80_000 - 50_000 - 125_000) * 0.125 + 10_000 * 0.30
    assert estimated_tax(led, "paper", rates) == pytest.approx(fy25 + fy26)
    per_trade_sum = sum(r["est_tax"] for r in led._q("SELECT est_tax FROM tax_events"))
    assert estimated_tax(led, "paper", rates) < per_trade_sum


def test_held_prices_are_kept_as_history_for_the_monitor(system):
    _buy(system.ledger, "AAA-EQ", Part.SWING, 10, 100.0, at(10, 0))
    system.ledger.update_marks({"AAA-EQ": 101.0, "ZZZ-EQ": 5.0}, book="paper", ts=at(10, 5))
    system.ledger.update_marks({"AAA-EQ": 102.5}, book="paper", ts=at(10, 10))
    hist = system.ledger.mark_history("paper")
    assert [(h["symbol"], h["price"]) for h in hist] == [("AAA-EQ", 101.0), ("AAA-EQ", 102.5)], \
        "only held stocks are kept"


def test_monitor_page_renders_read_only(system, monkeypatch):
    from streamlit.testing.v1 import AppTest

    pid = _buy(system.ledger, "AAA-EQ", Part.SWING, 10, 100.0, at(10, 0), stop=95, target=110)
    _fill(system.ledger, pid, "AAA-EQ", Part.SWING, "BUY", 10, 100.0, at(10, 0))
    system.ledger.update_marks({"AAA-EQ": 104.0}, book="paper", ts=at(10, 5))
    system.ledger.close()
    monkeypatch.setenv("AXON_DB_PATH", str(system.settings.db_path))
    path = Path(__file__).resolve().parents[1] / "src/axon/web/monitor.py"
    app = AppTest.from_file(str(path), default_timeout=60)
    app.run()
    assert not app.exception, app.exception
    text = " ".join(m.value for m in app.markdown)
    assert "Good " in text and ("All trades and skipped signals" in text or "Coming up" in text), \
        "Home (Figma WB01, or WB14 when the market is closed)"
    assert ">AAA<" in text, "the trade, one row for the buy and its sell (phone list or web table)"
    assert "Stop new trades" in text and 'class="ax-nav"' in text, "top bar and sidebar (links, not buttons)"
    for item in ("/money", "/strategies", "/system", "/alerts"):
        assert f'href="{item}"' in text, f"v3 sidebar and top bar link {item}"
    assert not app.button, "no buttons: the monitor cannot trade or change modes"
    assert "ax-tabbar" in text and 'href="/trades"' in text, "phone tab bar"
    for screen, marker in [("trades_screen", "one trade: the buy and its sell"),
                           ("safety_screen", "Risk&#x27;s all-clear check"),
                           ("reports_screen", "Reports and learning"), ("brief_screen", "Pre-flight"),
                           ("wrap_screen", "Evening wrap"), ("replay_screen", "Receipt"),
                           ("modes_screen", "Going live"), ("alerts_screen", "Alerts"),
                           ("income_screen", "The rule"), ("me_screen", "Safety rules (locked)"),
                           ("agents_screen", "agents, one job each"), ("positions_screen", "If every stop is hit"),
                           ("stock_screen", "trades in AAA"), ("more_screen", "Your system"),
                           ("home_screen", "Good "), ("learning_screen", "Strategies and LIVE"),
                           ("money_screen", "Tax · FY"), ("strategies_screen", "LIVE readiness"),
                           ("system_screen", "Connections and data"), ("market_screen", "Market")]:
        app = AppTest.from_function(_render_screen, args=(screen,), default_timeout=60)
        app.run()
        assert not app.exception, (screen, app.exception)
        assert any(marker in m.value for m in app.markdown), screen
        assert not app.button, screen


def _render_screen(name):
    import streamlit as st

    from axon.web import screens

    if name == "stock_screen":
        st.query_params["symbol"] = "AAA"
    getattr(screens, name)()


def test_learning_screen_shows_the_lab(system, monkeypatch):
    # after test_monitor_page_renders_read_only: Streamlit keeps page state within a process
    from streamlit.testing.v1 import AppTest

    system.data.set_climb("AAA-EQ")
    system.data.set_climb("BBB-EQ", start=1500)
    system.engine.run_cycle(at(10, 20))
    system.engine.run_cycle(at(14, 45))
    system.ledger.close()
    system.engine.lab.ledger.close()
    monkeypatch.setenv("AXON_DB_PATH", str(system.settings.db_path))
    app = AppTest.from_function(_render_screen, args=("learning_screen",), default_timeout=60)
    app.run()
    assert not app.exception, app.exception
    assert any("Lab book: every signal" in m.value for m in app.markdown)
    shown = app.dataframe[-1].value  # the lab book table
    assert "ALL SIGNALS" in set(shown["Paper book did"]) and "cost test failed" in set(shown["Paper book did"])


def test_monitor_views_feed_today_and_safety(system):
    from axon.web import views

    s = system.settings
    _buy(system.ledger, "AAA-EQ", Part.INTRADAY, 10, 100.0, at(10, 0), stop=95, target=110)
    system.ledger.update_marks({"AAA-EQ": 98.0}, book="paper", ts=at(10, 5))
    system.ledger.log_event(at(10, 5), "cycle", '{"intraday": {"status": "ok", "entries": 1, "exits": 0}}')
    system.ledger.log_event(at(10, 5), "cost_test", "BBB-EQ: round trip 700 > 20% of risk 1300")
    now = at(10, 7)
    t = views.today(system.ledger, s, "paper", now)
    assert t["open_pnl"] == -20 and t["positions"] == 1
    titles = [i["title"] for i in views.feed(system.ledger, "paper", now)]
    assert "Cycle · all parts ok" in titles and "Skipped 1: cost test" in titles
    sf = views.safety(system.ledger, s, "paper", now)
    assert sf["day_loss"] == -20 and sf["day_limit"] == pytest.approx(10_000, rel=0.01)
    assert [r[3] for r in sf["rungs"]].count(True) == 1, "one 'you are here' rung"
    eng = views.engine(system.ledger, system.calendar, now)
    assert eng["number"] == 11 and eng["market"] == "market open"


def test_monitor_views_for_the_phone_journey(system):
    from axon.web import views

    s = system.settings
    pid = _buy(system.ledger, "AAA-EQ", Part.SWING, 10, 100.0, at(10, 0), stop=95, target=110)
    system.ledger.close_position(pid, ts=at(11, 0), price=110.0, costs=10.0, reason="target hit")
    system.ledger.record_alert(at(11, 0), "SELL 10 AAA-EQ @ 110.00 (swing, paper): target hit")
    system.ledger.record_alert(at(11, 5), "Brake (paper): -8% halve risk")
    now = at(12, 0)
    b = views.brief(system.ledger, s, system.calendar, "paper", now)
    assert b["verdict"] in ("Green light.", "Amber: check the items marked !")
    states = {p["time"]: p["state"] for p in b["plan"]}
    assert states["09:15"] == "done" and states["15:15"] == "next" or states["15:15"] in ("next", "later")
    x = views.xray(system.ledger, pid)
    assert x["symbol"] == "AAA" and not x["open"] and x["exit_reason"] == "target hit"
    assert [i["id"] for i in views.trade_list(system.ledger, "paper", now)] == [pid]
    gate = {g["part"]: g for g in views.modes_gate(system.ledger, s, now)}
    assert not gate["intraday"]["ready"] and any("Pass test" in c[1] for c in gate["intraday"]["checks"])
    kinds = [a["kind"] for a in views.alerts(system.ledger)]
    assert "Trades" in kinds and "Safety" in kinds
    assert [a["kind"] for a in views.alerts(system.ledger, "Safety")] == ["Safety"]
    inc = views.income(system.ledger, s, "paper", now)
    assert inc["net"] == pytest.approx(100 - 10 - 10 - x["tax"], abs=0.01) and len(inc["grid"]) >= 30


def test_monitor_v2_buys_and_sells(system):
    from axon.web import views

    s = system.settings
    pid = _buy(system.ledger, "AAA-EQ", Part.SWING, 10, 100.0, at(10, 0), stop=95, target=110)
    _fill(system.ledger, pid, "AAA-EQ", Part.SWING, "BUY", 10, 100.0, at(10, 0))
    system.ledger.close_position(pid, ts=at(11, 0), price=110.0, costs=10.0, reason="target hit")
    _fill(system.ledger, pid, "AAA-EQ", Part.SWING, "SELL", 10, 110.0, at(11, 0))
    open_id = _buy(system.ledger, "BBB-EQ", Part.INTRADAY, 5, 200.0, at(11, 30), stop=190, target=220)
    _fill(system.ledger, open_id, "BBB-EQ", Part.INTRADAY, "BUY", 5, 200.0, at(11, 30))
    system.ledger.update_marks({"BBB-EQ": 204.0}, book="paper", ts=at(11, 35))
    now = at(12, 0)
    rows = views.day_trades(system.ledger, "paper", now)
    assert [(r["side"], r["symbol"]) for r in rows] == [("BUY", "BBB"), ("SELL", "AAA"), ("BUY", "AAA")]
    assert rows[0]["result"] == "Open · +₹20" and rows[0]["open"] and rows[0]["pnl"] == pytest.approx(20)
    assert rows[1]["result"].startswith("+₹") and rows[1]["result"].endswith(" net") and rows[2]["result"] == "Sold 11:00"
    assert rows[1]["position_id"] == rows[2]["position_id"] == pid, "buy and sell of one trade share an id"
    assert [r["symbol"] for r in views.day_trades(system.ledger, "paper", now, side="SELL")] == ["AAA"]
    assert [r["symbol"] for r in views.day_trades(system.ledger, "paper", now, part="intraday")] == ["BBB"]
    later = at(12, 0) + timedelta(days=1)
    assert views.day_trades(system.ledger, "paper", later) == []
    assert views.last_session_day(system.ledger, "paper", later) == now.date(), "Home falls back to the last session"
    sm = views.trade_summary(rows)
    assert sm["buys"] == 2 and sm["sells"] == 1 and sm["stocks"] == 2 and sm["closed"] == 1 and sm["won"] == 1
    d = views.trade_detail(system.ledger, pid, now)
    assert [x["side"] for x in d["steps"]] == ["BUY", "SELL"] and d["verdicts"] == [] and d["held_days"] == 0
    st_ = views.stock(system.ledger, "paper", "BBB", now)
    assert st_["held"] and [p["label"] for p in st_["points"]] == ["B"] and st_["last"] == 204.0
    rk = views.risk_now(system.ledger, s, "paper", now)
    assert rk["at_stops"] == pytest.approx(-70) and rk["largest"] == "BBB" and rk["positions"] == 1
    names = [r[0] for r in views.rules_today(system.ledger, s, system.calendar, "paper", now)]
    assert "Kill switch" in names and "LIVE trading" in names
    assert views.agents_summary(system.ledger, now)["total"] == 10
    assert views.next_up(system.ledger, s, system.calendar, "paper", now)
    assert views.trade_detail(system.ledger, 99999, now) is None
    assert open_id


def test_monitor_themes_dark_by_default_and_complete():
    from axon.web import ui

    assert set(ui.THEMES["dark"]) == set(ui.THEMES["light"]), "every token has a dark and a light value"
    args = ui.streamlit_theme_args()
    assert f"--theme.base={ui.THEME}" in args and f"--theme.backgroundColor={ui.INK}" in args
    assert ui.INK in ui.CSS and "#FAFAFB" not in ui.CSS and "color:#fff" not in ui.CSS, "no hard-coded light colours"
    assert "@container" in ui.CSS, "the buys-and-sells table drops columns on narrow cards"


def test_foundation_tokens_switch_to_the_mobile_scale():
    from axon.web import ui

    assert ui.SPACE_DESKTOP["xl"] == 24 and ui.SPACE_MOBILE["xl"] == 16
    assert ui.TYPE_DESKTOP["h1"] == 48 and ui.TYPE_MOBILE["h1"] == 32 and ui.TYPE_MOBILE["body"] == 16
    assert "--s-xl:24px" in ui.CSS and "--s-xl:16px" in ui.CSS and "max-width:640px" in ui.CSS
    assert "11px" not in ui.CSS and "10.5px" not in ui.CSS, "no text under body-sm"
    assert ui.RADIUS == {"0": 0, "xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24, "full": 999}
    assert "--r-lg:16px" in ui.CSS and "--radius" not in ui.CSS and "99px;" not in ui.CSS.replace("999px", "")
    assert "--gutter:var(--s-lg)" in ui.CSS, "one gap between cards everywhere"


def test_indian_number_format():
    from axon.web.ui import inr, lakh

    assert inr(1024860) == "₹10,24,860" and inr(-230) == "−₹230" and inr(612, sign=True) == "+₹612"
    assert inr(99923110.6) == "₹9,99,23,111" and lakh(614916) == "₹6.15L" and lakh(1.2e7) == "₹1.20Cr"
