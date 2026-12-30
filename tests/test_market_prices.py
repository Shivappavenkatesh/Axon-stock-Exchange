"""Live prices of the market list (29 Dec 2026): the nightly list, the feed on three connections,
the snapshot the monitor reads, and the Market page's numbers."""

from __future__ import annotations

import dataclasses
import json
from datetime import date

from axon.context import market_feed_tokens
from axon.live_prices import PriceSnapshot, read_snapshot, snapshot_path, write_snapshot
from axon.stream import FeedGroup, PriceStream
from axon.universe_builder import ANGEL_URL, NSE_URL, load_market_list, market_list_path, run
from axon.web import views
from tests.conftest import MONDAY, at
from tests.test_intraday_universe import nse_zip


def test_the_nightly_build_writes_a_wider_market_list_and_keeps_intraday_at_its_size(system, tmp_path):
    files = {}
    stocks = [(f"INE{k}", f"S{k}", 10e8 - k * 1e7) for k in range(6)]
    for d in (date(2026, 11, 20), date(2026, 11, 19), date(2026, 11, 18)):
        files[NSE_URL.format(d=d)] = nse_zip([("", isin, sym, "EQ", f"{sym} LTD", v) for isin, sym, v in stocks])
    files[ANGEL_URL] = json.dumps([{"symbol": f"S{k}-EQ", "token": str(100 + k), "exch_seg": "NSE"}
                                   for k in range(6)]).encode()
    s = dataclasses.replace(system.settings, intraday_universe_file=tmp_path / "iu.csv", market_files_dir=tmp_path / "mf")
    summary = run(s, system.ledger, MONDAY.date(), top=2, days=3, get=files.get, market_top=5)
    assert summary["kept"] == 2 and summary["market_list"] == 5
    assert (tmp_path / "iu.csv").read_text().count("-EQ") == 2, "intraday's list is unchanged in size"
    market = load_market_list(market_list_path(s))
    assert [m[0] for m in market] == ["S0-EQ", "S1-EQ", "S2-EQ", "S3-EQ", "S4-EQ"], "rank order"
    assert market[0] == ("S0-EQ", "100", "S0 LTD")


def test_the_feed_fills_three_connections_of_at_most_1000():
    tokens = [str(t) for t in range(1, 2992)]
    g = FeedGroup.of(lambda: None, tokens, extra=["99926000"])
    sizes = [len(s.tokens) for s in g.streams]
    assert len(sizes) == 3 and max(sizes) <= 1000 and sum(sizes) == 2992
    small = FeedGroup.of(lambda: None, [str(t) for t in range(1, 1001)], extra=["99926000"])
    assert [len(s.tokens) for s in small.streams] == [500, 501], "1,000 stocks keep today's two connections"


def test_trading_stocks_come_first_and_the_market_list_fills_the_rest():
    names = {"1": ("AAA-EQ", "")}
    market = [("AAA-EQ", "1", "AAA LTD")] + [(f"M{k}-EQ", str(1000 + k), "") for k in range(3200)]
    tokens = market_feed_tokens(["1"], market, names, extra=1)
    assert len(tokens) == 2999 and "1" in tokens, "3 x 1,000 less the index"
    assert names["1"] == ("AAA-EQ", "AAA LTD") and names["1000"][0] == "M0-EQ"
    assert "4198" not in tokens, "the lowest-ranked stocks wait"


def test_the_snapshot_carries_price_and_yesterdays_close(tmp_path):
    s = PriceStream(lambda: None, ["7"])
    s._data({"token": "7", "exchange_timestamp": int(at(10, 0).timestamp() * 1000), "last_traded_price": 10500,
             "volume_trade_for_the_day": 10, "closed_price": 10000})
    s._data({"token": "8", "exchange_timestamp": int(at(10, 1).timestamp() * 1000), "last_traded_price": 900})
    snap = PriceSnapshot(snapshot_path(tmp_path), s.builder, {"7": ("AAA-EQ", "AAA LTD")}, clock=lambda: at(10, 2))
    assert snap.save() == 1, "a token on no list (the index) is left out"
    got = read_snapshot(snapshot_path(tmp_path))
    assert got["as_of"] == at(10, 2) and got["rows"] == [["AAA-EQ", "AAA LTD", 105.0, 100.0, "10:00:00"]]


def test_the_market_page_numbers(system, tmp_path):
    s = dataclasses.replace(system.settings, feed_bars_dir=tmp_path)
    assert views.market_prices(s, at(10, 0))["as_of"] is None, "no file yet"
    ts = at(10, 0)
    write_snapshot(snapshot_path(tmp_path), {"1": (110.0, ts, 100.0), "2": (95.0, ts, 100.0), "3": (50.0, ts, None)},
                   {"1": ("AAA-EQ", "A"), "2": ("BBB-EQ", "B"), "3": ("CCC-EQ", "C")}, ts)
    m = views.market_prices(s, at(10, 1))
    assert m["total"] == 3 and m["up"] == 1 and m["down"] == 1 and m["age_s"] == 60
    assert [r["symbol"] for r in m["rows"]] == ["AAA", "BBB", "CCC"] and m["rows"][0]["change_pct"] == 10.0
    assert [r["symbol"] for r in views.market_prices(s, at(10, 1), "Losers")["rows"]] == ["BBB", "AAA"]
