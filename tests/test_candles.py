"""Broker-style candles on the Stock page: the data loader and the SVG chart."""
import json
from dataclasses import replace
from datetime import date, datetime, time, timedelta

from axon.clock import IST
from axon.config import load_settings
from axon.intraday_history import IntradayStore
from axon.models import Candle
from axon.web import ui, views


def _store(path, days):
    st = IntradayStore(path)
    for d in days:
        bars = []
        for k in range(75):
            t = datetime.combine(d, time(9, 15), IST) + timedelta(minutes=5 * k)
            p = 100 + k * 0.1
            bars.append(Candle(t, p, p + 0.5, p - 0.5, p + 0.05, 1000))
        st.save("AAA-EQ", bars)
    st.close()


def _settings(tmp_path):
    uni = tmp_path / "uni.csv"
    uni.write_text("symbol,token,exchange,sector\nAAA-EQ,42,NSE,Energy\n", encoding="utf-8")
    feed = tmp_path / "feed"
    feed.mkdir()
    return replace(load_settings(), intraday_universe_file=uni, feed_bars_dir=feed)


def test_candles_from_history_and_live_feed(tmp_path, monkeypatch):
    db = tmp_path / "intraday.sqlite3"
    monkeypatch.setenv("AXON_INTRADAY_DB", str(db))
    days = [date(2026, 12, d) for d in (14, 15, 16, 17, 18, 21, 22)]
    _store(db, days)
    s = _settings(tmp_path)
    today = date(2026, 12, 23)
    (s.feed_bars_dir / "2026-12-23.jsonl").write_text(
        json.dumps({"k": "42", "w": ["09:15", "09:25"], "b": [["09:15", 110, 111, 109, 110.5, 500],
                                                             ["09:20", 110.5, 112, 110, 111.5, 700]]}) + "\n"
        + '{"k":"42","w":["09:25"', encoding="utf-8")  # a torn last line is skipped
    now = datetime.combine(today, time(9, 31), IST)
    d1 = views.candles(s, "AAA", "1D", now)
    assert [b["c"] for b in d1["bars"]] == [110.5, 111.5] and d1["live"]
    assert d1["prev_close"] == 100 + 74 * 0.1 + 0.05
    w = views.candles(s, "AAA", "1W", now)
    assert w["interval"] == "30 min" and len(w["bars"]) == 4 * 13 + 1  # 4 past days of 13 + today's one
    m = views.candles(s, "AAA", "1M", now)
    assert len(m["bars"]) == 8 and m["bars"][0]["o"] == 100 and m["bars"][0]["v"] == 75 * 1000
    assert m["bars"][-1]["h"] == 112 and m["bars"][-1]["l"] == 109
    assert views.candles(s, "ZZZ", "1M", now)["bars"] == []


def test_candle_chart_svg():
    t0 = datetime(2026, 12, 23, 9, 15, tzinfo=IST)
    bars = [{"t": t0 + timedelta(minutes=5 * i), "o": 100 + i, "h": 102 + i, "l": 99 + i,
             "c": 101 + i if i % 2 == 0 else 99.5 + i, "v": 1000 + i} for i in range(10)]
    h = ui.candles(bars, [(2, "B", "09:25"), (7, "S", "09:50"), (7, "S", "09:52")], prev_close=100, interval="5 min",
                   xfmt=lambda t: f"{t:%H:%M}")
    assert h.count("<rect") == 20  # a body and a volume bar per candle
    assert ui.PROFIT in h and ui.LOSS in h
    assert 'class="mk"' in h and ">B</span>" in h and ">S2</span>" in h and "09:50, 09:52" in h
    assert "Previous close" in h and 'class="lp"' in h and "09:15" in h
    assert "11px" not in h and "color:#fff" not in h
    assert "No price history" in ui.candles([])
