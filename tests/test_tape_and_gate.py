"""31 Dec 2026: the market tape from the feed's saved file, and the post-close release check."""

from __future__ import annotations

import csv
import io
import logging
import zipfile
from datetime import timedelta

from axon.feed_journal import BarJournal
from axon.models import Candle
from axon.movers import MarketTape, prev_closes, tape_from_journal
from tests.conftest import at


def _bars(n=10):
    t = at(9, 15)
    return [Candle(t + timedelta(minutes=5 * i), 100 + i, 101 + i, 99 + i, 100.5 + i, 1000.0) for i in range(n)]


def test_tape_from_the_feeds_saved_file(tmp_path):
    day = at(9, 15).date()
    journal = BarJournal(tmp_path / "feed_bars", clock=lambda: at(15, 30))
    bars = _bars()
    journal.add("101", bars, bars[0].start, bars[-1].start + timedelta(minutes=5))
    tape = MarketTape(tmp_path / "market_tape.sqlite3")
    reread = BarJournal(tmp_path / "feed_bars", clock=lambda: at(15, 30))  # a fresh process reads the file
    note = tape_from_journal(reread, {"101": "HOT-EQ", "202": "QUIET-EQ"}, {"HOT-EQ": 95.0}, {"HOT-EQ": 1e6},
                             tape, day)
    assert "10 bars of 1 stocks" in note
    row = tape.day(day)["HOT-EQ"]
    assert row["prev_close"] == 95.0 and row["close"] == bars[-1].close
    assert row["day_volume"] == 10_000.0 and 100 < row["vwap"] < 110


def _bhav(path, rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["TckrSymb", "SctySrs", "PrvsClsgPric", "ClsPric"])
    w.writeheader()
    w.writerows(rows)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("bhav.csv", buf.getvalue())


def test_previous_closes_from_the_nse_files(tmp_path):
    nse = tmp_path / "nse"
    nse.mkdir()
    _bhav(nse / "nse_20261230.csv.zip", [{"TckrSymb": "NELCAST", "SctySrs": "EQ", "PrvsClsgPric": "189.31",
                                          "ClsPric": "180.43"},
                                         {"TckrSymb": "XBOND", "SctySrs": "N1", "PrvsClsgPric": "1", "ClsPric": "1"}])
    d30 = at(9, 15).date().replace(year=2026, month=12, day=30)
    assert prev_closes(tmp_path, d30) == {"NELCAST-EQ": 189.31}          # the day's own file
    assert prev_closes(tmp_path, d30 + timedelta(days=1)) == {"NELCAST-EQ": 180.43}  # the day before
    assert prev_closes(tmp_path, d30 - timedelta(days=1)) == {}


def test_asking_the_supervisor_from_the_scheduler_is_not_a_warning(system, caplog):
    hub = system.agents
    hub.register("supervisor", release_gate=lambda p: "code x unchanged since its passing run")
    hub.threaded = True  # as in the real run: workers started, the supervisor is the scheduler's thread
    with caplog.at_level(logging.WARNING, logger="axon.agents"):
        assert hub.ask("scheduler", "supervisor", "release_gate", {}) == "code x unchanged since its passing run"
    assert "is not running" not in caplog.text
