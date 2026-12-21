"""The live feed's bars saved to disk during the day, and read back after a restart."""

from __future__ import annotations

from datetime import timedelta

from axon.feed_journal import BarJournal, JournalSaver
from axon.models import Candle, Instrument
from axon.stream import StreamingMarketData
from tests.conftest import at

INST = Instrument("AAA-EQ", "101", "NSE")


def _bars(start, n, price=100.0):
    return [Candle(start + timedelta(minutes=5 * k), price + k, price + k + 1, price + k - 1, price + k + 0.5, 10)
            for k in range(n)]


class Group:
    """A FeedGroup double: one connection per stock, coverage from `cov`, bars as given."""

    def __init__(self, cov, bars, journal=None, tokens=("101",)):
        self.cov, self._bars, self.journal, self.tokens = cov, bars, journal, list(tokens)

    def for_token(self, token):
        return self

    def covered_from(self, now, token=None, check=True):
        return self.cov

    def bars(self, token, now):
        return [c for c in self._bars if c.start <= now]


class Base:
    def __init__(self, candles):
        self.candles, self.requests, self.patient = candles, 0, True

    def intraday_candles(self, inst, now):
        self.requests += 1
        return [c for c in self.candles if c.start <= now]


def test_only_finished_covered_bars_are_saved_and_a_new_journal_reads_them_back(tmp_path):
    j = BarJournal(tmp_path)
    feed = Group(at(9, 15), _bars(at(9, 15), 20))
    assert j.record(feed, at(10, 2)) == 1
    assert j.record(feed, at(10, 3)) == 0, "nothing new finished"
    j.record(feed, at(10, 10) + timedelta(seconds=6))
    again = BarJournal(tmp_path)  # the restart
    got = again.bars("101", at(9, 15).date())
    assert [c.start for c in got] == [at(9, 15) + timedelta(minutes=5 * k) for k in range(11)], \
        "09:15 to 10:05: the 10:10 bar was still open"
    assert got[0] == feed._bars[0]
    assert again.before("101", at(9, 15), at(10, 10)) == (got, 0)


def test_a_late_feed_saves_only_from_its_coverage(tmp_path):
    j = BarJournal(tmp_path)
    j.record(Group(at(10, 5), _bars(at(9, 15), 30)), at(10, 31))
    bars, missing = j.before("101", at(9, 15), at(10, 30))
    assert bars[0].start == at(10, 5) and missing == 10, "09:15-10:05 was never covered"


def test_a_line_cut_short_by_a_power_cut_is_skipped(tmp_path):
    j = BarJournal(tmp_path)
    j.record(Group(at(9, 15), _bars(at(9, 15), 10)), at(10, 1))
    with open(j.path(at(9, 15).date()), "a", encoding="utf-8") as f:
        f.write('{"k":"101","w":["10:00","10:0')
    assert len(BarJournal(tmp_path).bars("101", at(9, 15).date())) == 9


def test_after_a_restart_the_saved_morning_replaces_history_requests(tmp_path):
    BarJournal(tmp_path).record(Group(at(9, 15), _bars(at(9, 15), 20)), at(10, 56))  # saved to 10:55
    base = Base(_bars(at(9, 15), 40))
    restarted = Group(at(11, 5), _bars(at(11, 5), 5, price=200.0), journal=BarJournal(tmp_path))
    md = StreamingMarketData(base, lambda: restarted)
    got = md.intraday_candles(INST, at(11, 16))
    assert base.requests == 0 and md.served["saved"] == 1
    starts = [c.start for c in got]
    assert starts[0] == at(9, 15) and at(10, 50) in starts and at(11, 5) in starts
    assert at(10, 55) not in starts and at(11, 0) not in starts, "the 2 bars while the PC was down"
    assert all(b < a for b, a in zip(starts, starts[1:]))


def test_a_long_gap_asks_history_once_and_keeps_it_on_disk(tmp_path):
    BarJournal(tmp_path).record(Group(at(9, 15), _bars(at(9, 15), 20)), at(10, 31))  # to 10:30
    base = Base(_bars(at(9, 15), 40))
    restarted = Group(at(11, 5), _bars(at(11, 5), 5, price=200.0), journal=BarJournal(tmp_path))
    md = StreamingMarketData(base, lambda: restarted)
    got = md.intraday_candles(INST, at(11, 16))
    assert base.requests == 1, "7 bars missing: more than the data check accepts"
    assert got[0].start == at(9, 15) and at(10, 55) in [c.start for c in got]
    # a second restart: the morning is now on disk
    base2 = Base([])
    md2 = StreamingMarketData(base2, lambda: Group(at(11, 10), [], journal=BarJournal(tmp_path)))
    md2.intraday_candles(INST, at(11, 11))
    assert base2.requests == 0 and md2.served["saved"] == 1


def test_the_saver_writes_on_stop_and_old_files_are_deleted(tmp_path):
    old = tmp_path / "2026-11-01.jsonl"
    old.write_text("", encoding="utf-8")
    feed = Group(at(9, 15), _bars(at(9, 15), 10))
    j = BarJournal(tmp_path, clock=lambda: at(10, 1))
    saver = JournalSaver(j, feed, every=3600)
    saver.start()
    saver.stop()
    assert len(BarJournal(tmp_path).bars("101", at(9, 15).date())) == 9
    assert not old.exists()


def test_the_close_saves_disk_bars_from_before_a_restart(tmp_path):
    from axon.intraday_history import IntradayStore
    from axon.peer_review import save_feed_bars

    BarJournal(tmp_path).record(Group(at(9, 15), _bars(at(9, 15), 20)), at(10, 56))
    after = Group(at(11, 5), _bars(at(11, 5), 10, price=200.0), journal=BarJournal(tmp_path))
    store = IntradayStore(":memory:")
    save_feed_bars(after, [INST], store, at(15, 35))
    day = store.days("AAA-EQ", at(9, 15).date(), at(9, 15).date())[at(9, 15).date()]
    assert len(day) == 20 + 10 and day[0].start.time() == at(9, 15).time()


def test_a_briefly_locked_ledger_is_tried_again(tmp_path):
    import sqlite3

    from axon.ledger import Ledger

    led = Ledger(tmp_path / "axon.sqlite3")
    led.BEGIN_RETRY_PAUSE = 0.0
    other = sqlite3.connect(str(tmp_path / "axon.sqlite3"), isolation_level=None)
    other.execute("BEGIN IMMEDIATE")  # another program holds the write lock
    led._conn.execute("PRAGMA busy_timeout=50")
    calls = {"n": 0}
    real = led._conn

    class Conn:
        def __getattr__(self, name):
            return getattr(real, name)

        def execute(self, sql, *a):
            if sql == "BEGIN IMMEDIATE":
                calls["n"] += 1
                if calls["n"] == 3:
                    other.execute("COMMIT")  # the scan finishes
            return real.execute(sql, *a)

    led._conn = Conn()
    with led.tx() as conn:
        conn.execute("SELECT 1")
    assert calls["n"] == 3, "locked, locked, then through"
