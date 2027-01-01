"""The evening market review: every NSE and BSE share and what went with each big move (1 Jan 2027)."""
from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import date, datetime

from axon import market_review as mr

DAY, PREV = date(2027, 1, 1), date(2026, 12, 31)


def nse_row(sym, isin, prev, close, value, open_=None, high=None, low=None, series="EQ"):
    return {"ISIN": isin, "SctySrs": series, "TckrSymb": sym, "FinInstrmNm": sym + " LTD", "PrvsClsgPric": prev,
            "OpnPric": open_ or prev, "HghPric": high or max(prev, close), "LwPric": low or min(prev, close),
            "ClsPric": close, "TtlTrfVal": value}


def bse_row(sym, isin, prev, close, value, series="B"):
    return {**nse_row(sym, isin, prev, close, value), "SctySrs": series}


def test_each_company_counts_once_with_both_exchanges_traded_value():
    nse = [nse_row("AAA", "INE000A", 100, 110, 5e7), nse_row("GOLDBOND", "IN002", 100, 101, 1e7, series="GB"),
           nse_row("ETF", "INF000", 10, 10, 1e8)]
    bse = [bse_row("AAA", "INE000A", 100, 110, 2e7), bse_row("BONLY", "INE000B", 50, 55, 1e6)]
    got = mr.shares_of_day(nse, bse)
    assert set(got) == {"INE000A", "INE000B"}, "shares only: no bonds, no ETFs"
    a, b = got["INE000A"], got["INE000B"]
    assert a.symbol == "AAA-EQ" and a.exchange == "both" and a.value == 7e7 and round(a.change, 6) == 10.0
    assert b.symbol == "BSE:BONLY" and b.exchange == "BSE"


def test_filing_kinds_keep_news_and_drop_routine_filings():
    assert mr.filing_kind("Awarding of order(s)/contract(s)", "x") == "order"
    assert mr.filing_kind("Bagging/Receiving of orders/contracts", "x") == "order"
    assert mr.filing_kind("Press Release", "ABC has been awarded a contract worth Rs 400 crore") == "order"
    assert mr.filing_kind("Financial Result Updates", "") == "results"
    assert mr.filing_kind("Credit Rating", "") == "rating"
    assert mr.filing_kind("Updates", "Sai Silks has informed the Exchange regarding 'Q3 Business Update'") == "other news"
    assert mr.filing_kind("Trading Window", "trading window closure") == ""
    assert mr.filing_kind("Copy of Newspaper Publication", "update") == ""


def test_news_counts_from_the_last_close_to_this_close():
    filings = [{"symbol": "AAA", "type": "Bagging/Receiving of orders/contracts", "subject": "", "released": "2026-12-31 19:07:00"},
               {"symbol": "AAA", "type": "Credit Rating", "subject": "", "released": "2026-12-31 14:00:00"},  # before
               {"symbol": "BBB", "type": "Updates", "subject": "Q3 business update", "released": "2027-01-01 13:05:00"},
               {"symbol": "CCC", "type": "Credit Rating", "subject": "", "released": "2027-01-01 16:10:00"}]  # after
    got = mr.news_by_symbol(filings, DAY, PREV)
    assert set(got) == {"AAA", "BBB"} and [f["kind"] for f in got["AAA"]] == ["order"]


def _ctx(**kw):
    base = dict(filings={}, deals={}, results=set(), surveillance=set(), sectors={}, market_pct=0.1)
    base.update(kw)
    return mr.Context(**base)


def test_drivers_in_a_fixed_order_and_the_rise_left_after_0955():
    news = mr.Share("I1", "NEWS-EQ", "N", "both", 100, 101, 120, 100, 120, 5e8, normal=1e7)
    heavy = mr.Share("I2", "HEAVY-EQ", "H", "both", 100, 100, 112, 99, 111, 5e8, normal=1e7)
    calm = mr.Share("I3", "CALM-EQ", "C", "NSE", 100, 100, 108, 99, 106, 2e7, normal=2e7)
    gap = mr.Share("I4", "GAP-EQ", "G", "NSE", 100, 110, 111, 109, 110, 2e7, normal=2e7)
    bse = mr.Share("I5", "BSE:ONLY", "B", "BSE", 50, 50, 55, 50, 55, 1.2e7)
    ctx = _ctx(filings={"NEWS": [{"kind": "order", "released": "2026-12-31 19:07:00", "day": "2027-01-01"}]},
               price_at=lambda sym, minute: {"NEWS-EQ": 105.0, "GAP-EQ": 110.0}.get(sym))
    for s in (news, heavy, calm, gap, bse):
        mr.tag(s, ctx, {})
    assert news.driver == "news" and news.tags[0] == "news: order (before the open)"
    assert round(news.left_pct, 4) == round((120 / 105 - 1) * 100, 4)
    assert heavy.driver == "heavy trading only" and "heavy trading (50x normal)" in heavy.tags
    assert calm.driver == "no visible cause" and "move came during the day" in calm.tags
    assert gap.left_pct == 0.0 and any(t.startswith("move came at the open") for t in gap.tags)
    assert bse.left_pct is None and "closed at a likely price limit" in bse.tags
    assert "no trading history" in " ".join(bse.tags)


def test_sector_and_market_tags_need_the_same_direction():
    shares = [mr.Share(f"I{i}", f"S{i}-EQ", "x", "NSE", 100, 100, 104, 99, 103, 2e7, normal=2e7) for i in range(6)]
    sectors = {s.symbol: "Capital Goods" for s in shares}
    move = mr.sector_moves(shares, sectors)
    assert {k: round(v, 6) for k, v in move.items()} == {"Capital Goods": 3.0}
    down = mr.Share("ID", "DOWN-EQ", "d", "NSE", 100, 100, 100, 90, 92, 2e7, normal=2e7)
    mr.tag(shares[0], _ctx(sectors=sectors, market_pct=1.5), move)
    mr.tag(down, _ctx(sectors={"DOWN-EQ": "Capital Goods"}, market_pct=1.5), move)
    assert shares[0].driver == "sector" and "market +1.5%" in shares[0].tags
    assert down.driver == "no visible cause", "a falling stock in a rising sector is not a sector move"


def test_the_review_ranks_only_shares_traded_at_least_a_crore_and_renders():
    shares = {}
    for i in range(60):
        shares[f"I{i}"] = mr.Share(f"I{i}", f"S{i}-EQ", f"S{i}", "NSE", 100, 100, 100 + i, 99, 100 + i * 0.3, 2e7,
                                   normal=2e7)
    shares["THIN"] = mr.Share("THIN", "BSE:THIN", "T", "BSE", 10, 10, 12, 10, 12, 1e5, normal=1e5)
    rep = mr.review(DAY, shares, _ctx(), {"S59-EQ": {"part": "intraday", "trades": 2, "pnl": 1234.0}})
    assert rep["shares"] == 61 and rep["ranked"] == 60 and rep["thin_at_limit"] == 1
    assert rep["gainers"][0]["symbol"] == "S59-EQ" and all(r["symbol"] != "BSE:THIN" for r in rep["gainers"])
    assert len(rep["gainers"]) == 50 and len(rep["losers"]) == 50
    assert rep["ours"][0]["symbol"] == "S59-EQ" and rep["ours"][0]["change"] == 17.7
    text = mr.render(rep)
    assert "# Market review 2027-01-01" in text and "## Top 50 gainers by driver" in text
    assert "## Axon's paper trades today against their drivers" in text and "| S59-EQ | intraday | 2 | Rs +1,234 |" in text


def test_across_days_is_judged_only_after_20_days(tmp_path):
    row = {"symbol": "A-EQ", "change": 8.0, "left_after_0955": 2.0, "driver": "news"}
    for i in range(3):
        (tmp_path / f"market_review_2027-01-0{i + 4}.json").write_text(json.dumps({"day": f"2027-01-0{i + 4}",
                                                                              "movers": [row]}))
    agg = mr.aggregate(tmp_path)
    assert not agg["judged"] and agg["rows"][0] == {"side": "up", "driver": "news", "moves": 3, "avg_change": 8.0,
                                                    "with_timing": 3, "avg_left": 2.0, "left_positive": 3}
    assert "Not judged yet: needs 20 days (3 so far)" in mr.render_aggregate(agg)


def test_deals_of_the_day_only():
    data = {"BULK_DEALS_DATA": [{"symbol": "AAA", "date": "01-Jan-2027", "buySell": "BUY", "clientName": "FUND",
                                 "qty": "1000000", "watp": "100"},
                                {"symbol": "BBB", "date": "31-Dec-2026", "buySell": "SELL", "clientName": "X",
                                 "qty": "1", "watp": "1"}]}
    got = mr.deals_by_symbol(data, DAY)
    assert got == {"AAA": [{"kind": "bulk", "client": "FUND", "side": "buy", "cr": 10.0}]}


def _zip_csv(rows):
    text = io.StringIO()
    w = csv.DictWriter(text, list(rows[0]))
    w.writeheader()
    w.writerows(rows)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x.csv", text.getvalue())
    return buf.getvalue()


def test_the_evening_run_waits_for_the_file_and_writes_the_reports(system, tmp_path):
    import dataclasses

    folder = tmp_path / "market_files"
    for i, d in enumerate([date(2026, 12, 24), date(2026, 12, 28), date(2026, 12, 29), date(2026, 12, 30), PREV]):
        p = mr.nse_file(folder, d)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(_zip_csv([nse_row("AAA", "INE000A", 100, 100, 1e7), nse_row("BBB", "INE000B", 50, 50, 2e7)]))
    today = _zip_csv([nse_row("AAA", "INE000A", 100, 112, 9e7), nse_row("BBB", "INE000B", 50, 49, 2e7)])
    calls = {"n": 0}

    def get(url):
        if "NSE" not in url:
            return None
        calls["n"] += 1
        return today if calls["n"] > 1 else None  # not out on the first try

    s = dataclasses.replace(system.settings, market_files_dir=folder, reports_dir=tmp_path / "reports",
                            db_path=tmp_path / "axon.sqlite3", nse_feeds=False)
    t = [datetime(2027, 1, 1, 19, 0)]
    out = mr.run(s, system.ledger, DAY, get=get, wait_until=datetime(2027, 1, 1, 22, 0),
                 sleep=lambda sec: t.__setitem__(0, t[0]), clock=lambda: t[0])
    assert calls["n"] == 2 and out["path"].endswith("market_review_2027-01-01.md")
    rep = json.loads((tmp_path / "reports" / "market_review_2027-01-01.json").read_text())
    assert rep["gainers"][0]["symbol"] == "AAA-EQ" and rep["gainers"][0]["driver"] == "heavy trading only"
    assert (tmp_path / "reports" / "market_review_aggregate.md").exists()
    assert "AAA-EQ +12.0% (heavy trading only)" in out["summary"]
    late = mr.run(s, system.ledger, date(2027, 1, 4), get=lambda url: None, wait_until=datetime(2027, 1, 4, 18, 0),
                  clock=lambda: datetime(2027, 1, 4, 19, 0))
    assert "not out yet" in late["skipped"]
