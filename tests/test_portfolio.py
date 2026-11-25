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

    _buy(system.ledger, "AAA-EQ", Part.SWING, 10, 100.0, at(10, 0), stop=95, target=110)
    system.ledger.update_marks({"AAA-EQ": 104.0}, book="paper", ts=at(10, 5))
    system.ledger.close()
    monkeypatch.setenv("AXON_DB_PATH", str(system.settings.db_path))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "src/axon/web/monitor.py"), default_timeout=60)
    app.run()
    assert not app.exception, app.exception
    assert any("Axon monitor" in m.value for m in app.markdown)
    assert [m.label for m in app.metric][:2] == ["Current value", "Invested now"]
    assert not app.button, "no buttons: the monitor cannot trade or change modes"
