"""Swing considers every stock on the market list (owner, 29 Dec 2026): the swing list file, NSE
sectors, the nightly daily store, and the engine reading it with no price-history requests."""

from __future__ import annotations

import dataclasses
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path

from axon import sectors
from axon.clock import IST
from axon.config import _swing_list
from axon.daily_store import instruments_for, refresh
from axon.history import NIFTY, HistoryStore
from axon.models import Candle, Instrument, Mode, Part
from axon.universe import load_universe
from axon.universe_builder import ANGEL_URL, NSE_URL, run
from tests.conftest import MONDAY, SYMBOLS, at
from tests.test_intraday_universe import nse_zip

NSE_SECTORS = b"Company Name,Industry,Symbol,Series,ISIN Code\nZed Ltd,Capital Goods,ZZZ,EQ,INE1\n"


def _daily(day: date, n: int, price: float = 100.0):
    out, d = [], day - timedelta(days=1)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(Candle(datetime.combine(d, time(9, 15), IST), price, price + 1, price - 1, price, 1e6))
        d -= timedelta(days=1)
    return out[::-1]


def _store(tmp_path, symbols, last: date, n: int = 300) -> HistoryStore:
    st = HistoryStore(tmp_path / "daily_all.sqlite3")
    for sym in list(symbols) + [NIFTY.symbol]:
        st.save(sym, _daily(last + timedelta(days=1), n))
    return st


# ------------------------------------------------------------------ settings and the list file
def test_the_swing_list_sits_next_to_the_intraday_list_unless_set_or_off():
    assert _swing_list("", "data/intraday_universe.csv") == Path("data/swing_universe.csv")
    assert _swing_list("off", "data/intraday_universe.csv") is None
    assert _swing_list("x/s.csv", "") == Path("x/s.csv")
    assert _swing_list("", "") is None


def test_the_build_writes_the_swing_list_with_the_base_first_and_nse_sectors(system, tmp_path):
    files = {}
    for d in (date(2026, 11, 20), date(2026, 11, 19), date(2026, 11, 18)):
        files[NSE_URL.format(d=d)] = nse_zip([("", "INE1", "ZZZ", "EQ", "ZZZ", "6e8"),
                                              ("", "INE2", "YYY", "EQ", "YYY", "2e8")])
    files[ANGEL_URL] = json.dumps([{"symbol": "ZZZ-EQ", "token": "7", "exch_seg": "NSE"},
                                   {"symbol": "YYY-EQ", "token": "8", "exch_seg": "NSE"}]).encode()
    files[sectors.URL.format(sectors.LISTS[0])] = NSE_SECTORS
    s = dataclasses.replace(system.settings, intraday_universe_file=tmp_path / "iu.csv",
                            swing_universe_file=tmp_path / "swing.csv", market_files_dir=tmp_path / "mf")
    summary = run(s, system.ledger, MONDAY.date(), top=1, days=3, get=files.get, market_top=5)
    rows = load_universe(tmp_path / "swing.csv")
    assert [i.symbol for i in rows] == SYMBOLS + ["ZZZ-EQ", "YYY-EQ"], "the base list first, then the market list"
    assert {i.symbol: i.sector for i in rows}["ZZZ-EQ"] == "Capital Goods"
    assert load_universe(tmp_path / "iu.csv")[0].sector == "Capital Goods", "the intraday list gets sectors too"
    assert summary["swing_list"] == 6
    assert system.ledger.latest_adtv("YYY-EQ") == 2e8, "liquidity stored for the whole market list"


def test_sector_files_are_fetched_once_a_month_and_a_bad_reply_keeps_the_old(tmp_path):
    calls = []
    assert sectors.refresh(tmp_path, lambda url: calls.append(url) or NSE_SECTORS) == 2
    assert sectors.load(tmp_path) == {"ZZZ-EQ": "Capital Goods"}
    assert sectors.refresh(tmp_path, lambda url: b"<html>denied</html>") == 0, "fresh files are not fetched again"
    assert sectors.refresh(tmp_path, lambda url: b"<html>denied</html>", now=datetime.now() + timedelta(days=40)) == 0
    assert sectors.load(tmp_path) == {"ZZZ-EQ": "Capital Goods"}, "a refused download keeps the file"


# ------------------------------------------------------------------ the nightly store
class Client:
    def __init__(self, fail=()):
        self.fail = set(fail)

    def get_candles(self, inst, interval, start, end):
        if inst.symbol in self.fail:
            raise RuntimeError("refused")
        return _daily(end.date() + timedelta(days=1), 5)


def test_the_store_is_replaced_only_when_the_nifty_and_95_percent_came_through(tmp_path):
    insts = instruments_for([[Instrument(f"S{i}-EQ", str(i), "NSE") for i in range(40)]])
    assert insts[-1].symbol == NIFTY.symbol
    path = tmp_path / "daily_all.sqlite3"
    out = refresh(path, Client(), insts, MONDAY.date())
    assert out["replaced"] and HistoryStore(path).last_day("S1-EQ") is not None
    out = refresh(path, Client(fail={"S1-EQ", "S2-EQ", "S3-EQ"}), insts, MONDAY.date())
    assert not out["replaced"] and out["failed"] == 3
    assert not refresh(path, Client(fail={NIFTY.symbol}), insts, MONDAY.date())["replaced"]


# ------------------------------------------------------------------ the engine
def _wide(system, tmp_path, store_last: date):
    eng = system.engine
    extra = [Instrument("WIDE1-EQ", "901", "NSE", "Capital Goods"), Instrument("WIDE2-EQ", "902", "NSE", "")]
    eng.swing_universe = list(eng.universe) + extra
    eng.daily_store = _store(tmp_path, ["WIDE1-EQ", "AAA-EQ"], store_last)
    eng._store_day = None
    system.ledger.save_adtv("WIDE1-EQ", MONDAY.date(), 60e7)
    system.ledger.save_adtv("WIDE2-EQ", MONDAY.date(), 8e7)
    return eng, extra


def test_swing_scans_the_wide_list_and_its_liquidity_tiers_still_apply(system, tmp_path):
    eng, _ = _wide(system, tmp_path, MONDAY.date() - timedelta(days=3))
    system.ledger.save_adtv("WIDE2-EQ", MONDAY.date(), 1e6)  # below tier C
    names = [i.symbol for i in eng.candidates(Part.SWING)]
    assert "WIDE1-EQ" in names and "WIDE2-EQ" not in names
    assert "WIDE1-EQ" not in [i.symbol for i in eng.candidates(Part.CORE)], "the core keeps its own list"


def test_a_fresh_store_serves_daily_candles_with_no_request(system, tmp_path):
    eng, extra = _wide(system, tmp_path, MONDAY.date() - timedelta(days=3))  # Friday before the Monday
    now = at(8, 45)
    got = eng._daily(system.data, extra[0], now, 260)
    assert len(got) == 260 and got[-1].start.date() == date(2026, 11, 20)
    assert eng._daily(system.data, extra[1], now, 260) == [], "not in the store: no broker request"
    system.data.daily["AAA-EQ"] = _daily(MONDAY.date(), 300, 50.0)
    assert eng._daily(system.data, Instrument("AAA-EQ", "1", "NSE"), now, 260)[-1].close == 100.0, \
        "the base list reads the store too"


def test_a_stale_store_leaves_the_wide_stocks_out_and_the_base_is_fetched_as_before(system, tmp_path):
    eng, extra = _wide(system, tmp_path, MONDAY.date() - timedelta(days=10))
    system.data.daily["AAA-EQ"] = _daily(MONDAY.date(), 300, 50.0)
    system.data.daily["WIDE1-EQ"] = _daily(MONDAY.date(), 300, 50.0)
    now = at(8, 45)
    assert eng._daily(system.data, extra[0], now, 260) == []
    assert eng._daily(system.data, Instrument("AAA-EQ", "1", "NSE"), now, 260)[-1].close == 50.0


def test_a_held_wide_stock_is_fetched_when_the_store_lacks_it(system, tmp_path):
    eng, extra = _wide(system, tmp_path, MONDAY.date() - timedelta(days=3))
    system.data.daily["WIDE2-EQ"] = _daily(MONDAY.date(), 300, 70.0)
    system.ledger.all_open_symbols = lambda: {"WIDE2-EQ": ["paper:swing"]}
    assert eng._daily(system.data, extra[1], at(8, 45), 260)[-1].close == 70.0


def test_the_morning_refresh_reads_the_store_and_never_gives_up_on_missing_wide_stocks(system, tmp_path):
    eng, extra = _wide(system, tmp_path, MONDAY.date() - timedelta(days=3))
    many = [Instrument(f"W{i}-EQ", str(1000 + i), "NSE") for i in range(20)]  # none in the store
    eng.swing_universe = eng.swing_universe + many
    eng.refresh_liquidity(Mode.PAPER, at(8, 45))
    assert system.ledger.latest_adtv_day("WIDE1-EQ") == MONDAY.date()
    assert not any("Liquidity refresh stopped" in m for m in system.sent)
    assert not set(system.data.candle_requests) & {i.symbol for i in many}


def test_etfs_and_reits_join_swing_but_the_cores_etfs_and_reits_stay_out_of_intraday(system, tmp_path):
    files = {}
    for d in (date(2026, 11, 20), date(2026, 11, 19), date(2026, 11, 18)):
        rows = [("", "INE1", "ZZZ", "EQ", "ZZZ", "6e8"), ("", "INF1", "SILVERBEES", "EQ", "SILVER ETF", "9e8"),
                ("", "INF2", "NIFTYETF", "EQ", "NIFTY ETF", "8e8"), ("", "INE9", "EMBASSY", "RR", "EMBASSY", "3e8")]
        files[NSE_URL.format(d=d)] = nse_zip(rows)
    files[ANGEL_URL] = json.dumps([{"symbol": s, "token": t, "exch_seg": "NSE"} for s, t in
                                   (("ZZZ-EQ", "7"), ("SILVERBEES-EQ", "8"), ("NIFTYETF-EQ", "101"),
                                    ("EMBASSY-RR", "9"))]).encode()
    s = dataclasses.replace(system.settings, intraday_universe_file=tmp_path / "iu.csv",
                            swing_universe_file=tmp_path / "swing.csv", market_files_dir=tmp_path / "mf")
    summary = run(s, system.ledger, MONDAY.date(), top=10, days=3, get=files.get, market_top=10)
    swing = {i.symbol: i.sector for i in load_universe(tmp_path / "swing.csv")}
    intraday = [i.symbol for i in load_universe(tmp_path / "iu.csv")]
    assert swing["SILVERBEES-EQ"] == "ETF: silver" and swing["EMBASSY-RR"] == "REIT/InvIT"
    assert "NIFTYETF-EQ" not in swing and "NIFTYETF-EQ" not in intraday, "the core's own ETF stays the core's"
    assert intraday == ["SILVERBEES-EQ", "ZZZ-EQ"], "REITs and InvITs are swing only"
    assert summary["kinds"] == {"stock": 1, "etf": 2, "reit": 1}


def test_the_monitor_keeps_reit_and_invit_endings():
    from axon.web.views import full_symbol

    assert full_symbol("reliance") == "RELIANCE-EQ"
    assert full_symbol("EMBASSY-RR") == "EMBASSY-RR" and full_symbol("PGINVIT-IV") == "PGINVIT-IV"


def test_a_paper_trade_taken_despite_the_cost_test_is_not_shown_as_skipped(system):
    from axon.web import views

    system.ledger.log_event(at(9, 50), "cost_test", "AAA-EQ: round trip 1367.44 > 20% of risk 5936.05 "
                                                    "(paper: cost test off, trade taken)")
    system.ledger.log_event(at(9, 55), "cost_test", "BBB-EQ: round trip 900.00 > 20% of risk 3000.00")
    got = views.skipped_signals(system.ledger, at(10, 0))
    assert [r["symbol"] for r in got] == ["BBB"]


def test_a_locked_old_store_gets_the_new_prices_copied_in(tmp_path, monkeypatch):
    """30 Dec 2026: Windows refused the rename because the old file was open; the new prices sat unused."""
    import axon.daily_store as ds

    path = tmp_path / "daily_all.sqlite3"
    old = _store(tmp_path, ["AAA-EQ", NIFTY.symbol], MONDAY.date() - timedelta(days=1))
    old_path = old.path
    old.close()
    if old_path != path:
        old_path.replace(path)
    reader = HistoryStore(path)          # another program holding the old file open
    insts = instruments_for([[Instrument("AAA-EQ", "1", "NSE"), Instrument("BBB-EQ", "2", "NSE")]])

    def refuse(a, b):
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr(ds.os, "replace", refuse)
    monkeypatch.setattr(ds.time, "sleep", lambda s: None)
    out = refresh(path, Client(), insts, MONDAY.date())
    assert out["replaced"] and "copied" in out["note"]
    assert reader.last_day("BBB-EQ") is not None          # the open reader sees the new prices
    assert not (tmp_path / "daily_all.new.sqlite3").exists()
    reader.close()
