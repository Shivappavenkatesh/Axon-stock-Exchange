"""Intraday's own wider stock list (17 Dec 2026): NSE + BSE daily files -> top N by traded value;
the live feed split over connections; intraday scanning that list while swing keeps its own."""

from __future__ import annotations

import csv
import dataclasses
import io
import json
import threading
import zipfile
from datetime import date

from axon.models import Instrument, Mode, Part
from axon.stream import FeedGroup, coverage
from axon.universe_builder import (BSE_URL, NSE_URL, ANGEL_URL, bse_day, build, nse_day, rank, run,
                                   write_universe)
from tests.conftest import MONDAY, at
from tests.test_stream import Clock, FakeWs, _wait

NSE_COLS = ["TradDt", "ISIN", "TckrSymb", "SctySrs", "FinInstrmNm", "TtlTrfVal"]


def nse_zip(rows) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(NSE_COLS)
    w.writerows(rows)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("BhavCopy.csv", buf.getvalue())
    return out.getvalue()


def bse_csv(rows) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["ISIN", "TckrSymb", "SctySrs", "TtlTrfVal"])
    w.writerows(rows)
    return buf.getvalue().encode()


def test_shares_etfs_and_reits_count_but_not_t2t_sme_bonds_or_money_market_etfs():
    rows = [dict(ISIN="INE001", TckrSymb="AAA", SctySrs="EQ", FinInstrmNm="AAA Ltd", TtlTrfVal="100"),
            dict(ISIN="INE002", TckrSymb="BBB", SctySrs="BE", FinInstrmNm="BBB Ltd", TtlTrfVal="900"),  # T2T
            dict(ISIN="INE005", TckrSymb="SMEX", SctySrs="SM", FinInstrmNm="Sme Ltd", TtlTrfVal="900"),
            dict(ISIN="IN0020", TckrSymb="754GS2036", SctySrs="GS", FinInstrmNm="GOI", TtlTrfVal="900"),
            dict(ISIN="INF003", TckrSymb="NIFTYETF", SctySrs="EQ", FinInstrmNm="Nifty ETF", TtlTrfVal="999"),
            dict(ISIN="INF004", TckrSymb="LIQUIDBEES", SctySrs="EQ", FinInstrmNm="ETF LIQUID", TtlTrfVal="999"),
            dict(ISIN="INE006", TckrSymb="EMBASSY", SctySrs="RR", FinInstrmNm="Embassy REIT", TtlTrfVal="50")]
    assert nse_day(rows) == {"INE001": ("AAA-EQ", "AAA Ltd", 100.0), "INF003": ("NIFTYETF-EQ", "Nifty ETF", 999.0),
                             "INE006": ("EMBASSY-RR", "Embassy REIT", 50.0)}
    assert bse_day([dict(ISIN="INE001", TtlTrfVal="5"), dict(ISIN="INF003", TtlTrfVal="7"),
                    dict(ISIN="IN0020", TtlTrfVal="9")]) == {"INE001": 5.0, "INF003": 7.0}


def test_rank_by_median_nse_plus_bse_and_leave_out_thin_or_unknown_stocks():
    days = []
    for k in range(4):
        days.append({"INE1": ("AAA", "", 100.0 + k), "INE2": ("BBB", "", 90.0),
                     "INE3": ("CCC", "", 500.0), **({"INE4": ("DDD", "", 999.0)} if k == 0 else {})})
    bse = [{"INE2": 30.0}] * 4                       # BBB is bigger once BSE is added
    tokens = {"AAA-EQ": "1", "BBB-EQ": "2", "DDD-EQ": "4"}  # CCC has no Angel One token
    top, left = rank(days, bse, tokens, top=2)
    assert [r.symbol for r in top] == ["BBB-EQ", "AAA-EQ"]
    assert top[0].value == 120.0 and top[0].nse_value == 90.0   # ADTV stored = NSE only
    assert left == {"too few days": 1, "no Angel One token": 1}  # DDD traded 1 day of 4; CCC


def test_build_downloads_once_skips_holidays_and_writes_the_list(tmp_path):
    calls = []
    files = {}
    end = date(2026, 12, 16)  # Wednesday
    for d in (date(2026, 12, 16), date(2026, 12, 15), date(2026, 12, 11), date(2026, 12, 10)):
        files[NSE_URL.format(d=d)] = nse_zip([("", "INE1", "AAA", "EQ", "AAA", "100"),
                                              ("", "INE2", "BBB", "EQ", "BBB", "50")])
        files[BSE_URL.format(d=d)] = bse_csv([("INE2", "BBB", "A", "80")])
    files[ANGEL_URL] = json.dumps([{"symbol": "AAA-EQ", "token": "11", "exch_seg": "NSE"},
                                   {"symbol": "BBB-EQ", "token": "22", "exch_seg": "NSE"},
                                   {"symbol": "AAA-EQ", "token": "99", "exch_seg": "BSE"}]).encode()

    def get(url):
        calls.append(url)
        return files.get(url)  # 14 Dec: no file (a holiday here)

    top, summary = build(tmp_path, end, days=4, top=10, holidays=set(), get=get)
    assert [(r.symbol, r.token) for r in top] == [("BBB-EQ", "22"), ("AAA-EQ", "11")]
    assert summary["days"] == 4 and summary["to"] == "2026-12-16" and summary["from"] == "2026-12-10"
    n = len(calls)
    build(tmp_path, end, days=4, top=10, holidays=set(), get=get)
    assert len(calls) == n, "files and holidays are remembered; nothing is downloaded twice"
    out = tmp_path / "u.csv"
    write_universe(out, top, summary, {"AAA-EQ": "IT"})
    from axon.universe import load_universe

    assert [(i.symbol, i.token, i.exchange, i.sector) for i in load_universe(out)] == \
        [("BBB-EQ", "22", "NSE", ""), ("AAA-EQ", "11", "NSE", "IT")]


def test_run_stores_each_stocks_nse_adtv(system, tmp_path):
    files = {}
    for d in (date(2026, 11, 20), date(2026, 11, 19), date(2026, 11, 18)):
        files[NSE_URL.format(d=d)] = nse_zip([("", "INE1", "ZZZ", "EQ", "ZZZ", "6e8")])
    files[ANGEL_URL] = json.dumps([{"symbol": "ZZZ-EQ", "token": "7", "exch_seg": "NSE"}]).encode()
    s = dataclasses.replace(system.settings, intraday_universe_file=tmp_path / "iu.csv",
                            market_files_dir=tmp_path / "mf")
    summary = run(s, system.ledger, MONDAY.date(), top=5, days=3, get=files.get)
    assert summary["kept"] == 1 and (tmp_path / "iu.csv").exists()
    assert system.ledger.latest_adtv("ZZZ-EQ") == 6e8


def test_feed_group_splits_connections_and_shares_bars():
    clock = Clock(at(9, 5))
    sockets = []

    def connect():
        sockets.append(FakeWs())
        return sockets[-1]

    g = FeedGroup.of(connect, [str(t) for t in range(1, 6)], per_connection=2, clock=clock, reconnect_first=0.01)
    assert [s.tokens for s in g.streams] == [["1", "2"], ["3", "4"], ["5"]]
    g.start()
    try:
        _wait(lambda: all(s._connected_at is not None for s in g.streams))
        assert sorted(len(ws.subscribed[0][1][0]["tokens"]) for ws in sockets) == [1, 2, 2]
        assert coverage(g, at(9, 10), "4") == at(9, 15) and g.covered_from(at(9, 10)) == at(9, 15)
        clock.t = at(9, 20)
        for k, tok in ((0, "1"), (2, "5")):
            g.streams[k]._data({"token": tok, "exchange_timestamp": int(at(9, 20).timestamp() * 1000),
                                "last_traded_price": 5000, "volume_trade_for_the_day": 1})
        g.streams[1]._data({"token": "4", "exchange_timestamp": int(at(9, 20).timestamp() * 1000),
                            "last_traded_price": 10000, "volume_trade_for_the_day": 5})
        assert g.bars("4", at(9, 21))[0].close == 100.0, "bars land in the shared builder"
        g.streams[2]._connected_at = None                    # one connection down
        assert g.covered_from(at(9, 21)) is None
        assert coverage(g, at(9, 21), "4") == at(9, 15), "other connections' stocks stay on the feed"
        st = g.state(at(9, 21))
        assert st["connections_up"] == 2 and st["stocks_sending"] == 3 and st["stocks"] == 5
    finally:
        g.stop()


def test_intraday_scans_its_own_list_and_paper_may_take_tier_b(system):
    eng = system.engine
    wide = [Instrument("AAA-EQ", "1", "NSE"), Instrument("WIDE1-EQ", "901", "NSE"), Instrument("WIDE2-EQ", "902", "NSE")]
    eng.intraday_universe = wide
    eng.s = dataclasses.replace(eng.s, paper_tier_b=False)  # without the owner's tier B exception
    system.ledger.save_adtv("WIDE1-EQ", MONDAY.date(), 60e7)   # tier A
    system.ledger.save_adtv("WIDE2-EQ", MONDAY.date(), 8e7)    # tier B
    assert [i.symbol for i in eng.candidates(Part.INTRADAY)] == ["AAA-EQ", "WIDE1-EQ"]
    assert "WIDE1-EQ" not in {i.symbol for i in eng.candidates(Part.SWING)}, "swing keeps its own list"
    eng.s = dataclasses.replace(eng.s, intraday_min_tier="B", paper_equals_live=False)
    assert [i.symbol for i in eng.candidates(Part.INTRADAY)] == ["AAA-EQ", "WIDE1-EQ", "WIDE2-EQ"]
    eng.ledger.modes = lambda: {Part.INTRADAY: Mode.LIVE, Part.SWING: Mode.PAPER, Part.CORE: Mode.PAPER}
    assert "WIDE2-EQ" not in {i.symbol for i in eng.candidates(Part.INTRADAY)}, "LIVE needs tier A"
    eng.s = dataclasses.replace(eng.s, paper_tier_b=True, intraday_min_tier="A", paper_equals_live=True)
    assert "WIDE2-EQ" not in {i.symbol for i in eng.candidates(Part.INTRADAY)}, "LIVE needs tier A, exception or not"
    eng.ledger.modes = lambda: {Part.INTRADAY: Mode.PAPER, Part.SWING: Mode.PAPER, Part.CORE: Mode.PAPER}
    assert "WIDE2-EQ" in {i.symbol for i in eng.candidates(Part.INTRADAY)}, "paper takes tier B by the exception"
