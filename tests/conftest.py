"""Shared test setup. Everything is built through axon.context.build, the same wiring the
scheduler uses, so the tests cover the code that trades (finding 4)."""

from __future__ import annotations

import dataclasses
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List

import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "src", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from axon.clock import IST  # noqa: E402
from axon.config import load_settings  # noqa: E402
from axon.context import build  # noqa: E402
from axon.ledger import Ledger  # noqa: E402
from axon.market_data import DataUnavailable  # noqa: E402
from axon.market_filter import FilterState  # noqa: E402
from axon.models import Candle, Instrument, Mode, OrderResult, Part, Quote  # noqa: E402

MONDAY = datetime(2026, 11, 23, 10, 20, tzinfo=IST)   # a normal trading day
HOLIDAY = datetime(2026, 11, 24, 10, 20, tzinfo=IST)  # Guru Nanak Jayanti
SYMBOLS = ["AAA-EQ", "BBB-EQ", "CCC-EQ", "DDD-EQ"]
CORE_ETFS = [("nifty50", "NIFTYETF-EQ", "101"), ("gold", "GOLDETF-EQ", "102"), ("debt", "LIQUIDETF-EQ", "103")]
FUNDAMENTALS_HEADER = ("symbol,as_of,roe_pct,debt_to_equity,revenue_growth_3y_pct,free_cash_flow,pe,pe_10y_p90,"
                       "cap_class,sector,pe_10y_median,eps_min_5y\n")


def at(hh: int, mm: int, day: datetime = MONDAY) -> datetime:
    return day.replace(hour=hh, minute=mm, second=0, microsecond=0)


def climb(day: datetime, start: float = 1000.0, step: float = 2.0, until: datetime | None = None,
          spread: float = 5.0) -> List[Candle]:
    """Rising 5-minute candles from 9:15 that trigger the steady-climb entry."""
    out, price = [], start
    t = day.replace(hour=9, minute=15, second=0, microsecond=0)
    end = until or day.replace(hour=15, minute=30)
    while t < end:
        o, c = price, price + step
        out.append(Candle(t, o, max(o, c) + spread, min(o, c) - spread, c, 10000))
        price = c
        t += timedelta(minutes=5)
    return out


class FakeData:
    """Real-looking market data (is_real=True) that tests can steer."""

    is_real = True

    def __init__(self):
        self.candles: Dict[str, List[Candle]] = {}
        self.price_override: Dict[str, float] = {}
        self.fail = False
        self.daily: Dict[str, List[Candle]] = {}
        self.vwap_override: Dict[str, float] = {}
        self.batch_calls = 0
        self.candle_requests: List[str] = []
        self.refuse_candles: set = set()   # symbols whose candles the "broker" refuses ("*" = all)

    def set_climb(self, symbol: str, day: datetime = MONDAY, start: float = 1000.0, step: float = 2.0):
        self.candles[symbol] = climb(day, start, step)

    def intraday_candles(self, inst: Instrument, now: datetime):
        if self.fail:
            raise DataUnavailable("simulated data login failure")
        self.candle_requests.append(inst.symbol)
        if inst.symbol in self.refuse_candles or "*" in self.refuse_candles:
            raise DataUnavailable(f"candles failed for {inst.symbol}: Access denied because of exceeding access rate")
        return [c for c in self.candles.get(inst.symbol, []) if c.start <= now]

    def quote(self, inst: Instrument, now: datetime) -> Quote:
        if self.fail:
            raise DataUnavailable("simulated data login failure")
        if inst.symbol in {"NIFTY 50", "INDIA VIX"}:
            return Quote(inst.symbol, 24000.0 if inst.symbol == "NIFTY 50" else 14.0, now)
        if inst.symbol in self.price_override:
            return Quote(inst.symbol, self.price_override[inst.symbol], now,
                         vwap=self.vwap_override.get(inst.symbol))
        closed = [c for c in self.candles.get(inst.symbol, []) if c.start + timedelta(minutes=5) <= now]
        if not closed:
            raise DataUnavailable(f"no data for {inst.symbol}")
        return Quote(inst.symbol, closed[-1].close + 1.0, now)

    def quotes(self, insts, now: datetime) -> Dict[str, Quote]:
        """Like Angel One's batch quote: price plus the day's average traded price."""
        from axon.indicators import vwap_series

        if self.fail:
            raise DataUnavailable("simulated data login failure")
        self.batch_calls += 1
        out = {}
        for inst in insts:
            try:
                q = self.quote(inst, now)
            except DataUnavailable:
                continue
            closed = [c for c in self.candles.get(inst.symbol, []) if c.start + timedelta(minutes=5) <= now]
            vwap = self.vwap_override.get(inst.symbol) or (vwap_series(closed)[-1] if closed else None)
            out[inst.symbol] = dataclasses.replace(q, vwap=vwap)
        return out

    def daily_candles(self, inst: Instrument, now: datetime, days: int):
        if self.fail:
            raise DataUnavailable("simulated")
        return self.daily.get(inst.symbol, [])


class RecordingBroker:
    """Stands in for Angel One in LIVE tests; records every order it is asked to place."""

    def __init__(self):
        self.calls = []

    def place(self, intent, quote):
        self.calls.append(intent)
        return OrderResult(True, "FILLED", broker_order_id=f"LIVE-{len(self.calls)}", fill_price=quote.price,
                           filled_quantity=intent.quantity, charges=20.0)

    def logout(self):
        pass


ISOLATION = ("AXON_ENV_FILE", "AXON_LOG_DIR", "AXON_INTRADAY_DB", "AXON_HISTORY_DB")  # set just above, per test
SECRET_PREFIXES = ("ANGEL_ONE_", "TELEGRAM_", "AXON_WEB_", "AXON_STATIC_IP", "AXON_BACKUP_STATIC_IP")


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    """Tests never see the real .env or real credentials, and leave the environment as they found it."""
    import os

    saved = dict(os.environ)
    monkeypatch.setenv("AXON_ENV_FILE", str(tmp_path / "no-such.env"))
    monkeypatch.setenv("AXON_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("AXON_INTRADAY_DB", str(tmp_path / "intraday.sqlite3"))  # never the real 5-minute history
    monkeypatch.setenv("AXON_HISTORY_DB", str(tmp_path / "history.sqlite3"))  # nor the real daily history
    for key in list(os.environ):  # every app setting, not only secrets: a shell that loaded .env
        if key.startswith(SECRET_PREFIXES + ("AXON_",)) and key not in ISOLATION:  # must not change a test
            monkeypatch.delenv(key)
    yield
    os.environ.clear()
    os.environ.update(saved)


@pytest.fixture
def tmp_settings(tmp_path, monkeypatch):
    monkeypatch.delenv("AXON_RESTRICTED_SYMBOLS", raising=False)
    monkeypatch.setenv("ANGEL_ONE_CLIENT_ID", "TEST1")  # a family account (Compliance's LIVE check)
    universe = tmp_path / "universe.csv"
    universe.write_text("symbol,token,exchange,sector\n" + "".join(f"{s},{i + 1},NSE,\n" for i, s in enumerate(SYMBOLS)))
    surveillance = tmp_path / "surveillance.txt"
    surveillance.write_text("")
    assets = tmp_path / "core_assets.csv"
    assets.write_text("role,symbol,token,exchange\n" + "".join(f"{r},{s},{t},NSE\n" for r, s, t in CORE_ETFS))
    fundamentals = tmp_path / "fundamentals.csv"
    fundamentals.write_text(FUNDAMENTALS_HEADER)
    events = tmp_path / "events.csv"
    events.write_text("date,kind,symbol,name\n")  # no known events unless a test adds them
    s = load_settings()
    # the fake prices are built for the ATR stop; the 1% cap (owner, 30 Dec 2026) is tested in test_stop_max_pct.py
    s = dataclasses.replace(s, intraday=dataclasses.replace(s.intraday, stop_max_pct=0.0))
    s = dataclasses.replace(s, top_pick_size=1.0)  # top-pick size-up tested in test_top_pick_size.py
    s = dataclasses.replace(s, intraday=dataclasses.replace(s.intraday, use_target=True))  # no-target tested in test_paper_no_target.py
    s = dataclasses.replace(s, playbook=dataclasses.replace(s.playbook, on=False))  # the charter playbook: test_playbook.py
    return dataclasses.replace(s, db_path=tmp_path / "axon.sqlite3", reports_dir=tmp_path / "reports",
                               events_file=events,
                               universe_file=universe, surveillance_file=surveillance, static_ip="203.0.113.10",
                               core_assets_file=assets, fundamentals_file=fundamentals, monthly_income=0.0,
                               payday=0, telegram_token="", telegram_chat_id="",
                               family_client_ids=frozenset({"TEST1"}), records_dir=tmp_path / "records",
                               release_gate=False,  # the gate itself is tested in test_agent_duties.py
                               nse_feeds=False,  # no calls to NSE from tests
                               paper_money_stops=True)  # the LIVE money limits, tested on the paper book;
                                                        # the paper default is in test_paper_money_stops.py


@pytest.fixture
def system(tmp_settings):
    """A full Axon system on paper with ₹10,00,000, fake real-time data and an open market filter."""
    data = FakeData()
    live = RecordingBroker()
    sent: list = []
    ax = build(tmp_settings, alert_sender=sent.append, real_data=data, live_broker=live)
    ax.engine._filter_override = lambda part, now: FilterState(True, "test: filter open")
    ax.engine._sleep = lambda seconds: None  # the scan's refusal pauses are instant in tests
    ax.engine._free_gb = lambda path: 100.0  # the test PC's own disk must not add alerts
    ax.ledger.record_cash_flow("paper", "deposit", 1_000_000, MONDAY.replace(hour=8))
    for sym in SYMBOLS:
        ax.ledger.save_adtv(sym, MONDAY.date(), 1e10)  # tier A
    ax.data = data
    ax.live = live
    ax.sent = sent
    return ax


def reopen(ledger: Ledger) -> Ledger:
    """Simulate a restart: a new ledger object on the same file."""
    path = ledger.path
    ledger.close()
    return Ledger(path)


__all__ = ["MONDAY", "HOLIDAY", "SYMBOLS", "CORE_ETFS", "FUNDAMENTALS_HEADER", "at", "climb", "FakeData", "RecordingBroker", "reopen", "Mode", "Part"]
