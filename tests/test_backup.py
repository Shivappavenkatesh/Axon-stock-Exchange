"""Nightly database copies (axon/backup.py, backlog item 3)."""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from axon import backup


def _db(path, rows=3):
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE t (x)")
    con.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
    con.commit()
    return con  # left open, as the running app keeps it


def test_copies_every_database_while_open_and_the_copy_is_complete(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    con = _db(data / "axon.sqlite3", rows=5)
    _db(data / "lab.sqlite3").close()
    out = backup.run(data, data / "backup", date(2026, 12, 24), weekly_day=False)
    assert out == {"axon.sqlite3": "copied", "lab.sqlite3": "copied"}
    copy = data / "backup" / "axon" / "axon-2026-12-24.sqlite3"
    assert sqlite3.connect(copy).execute("SELECT COUNT(*) FROM t").fetchone()[0] == 5
    con.close()


def test_keeps_the_last_14_daily_copies(tmp_path):
    _db(tmp_path / "axon.sqlite3").close()
    start = date(2026, 12, 1)
    for i in range(16):
        backup.run(tmp_path, tmp_path / "bk", start + timedelta(days=i), weekly_day=False)
    kept = sorted(p.name for p in (tmp_path / "bk" / "axon").glob("*.sqlite3"))
    assert len(kept) == 14 and kept[0] == "axon-2026-12-03.sqlite3"


def test_large_databases_are_copied_weekly(tmp_path, monkeypatch):
    _db(tmp_path / "intraday.sqlite3").close()
    monkeypatch.setattr(backup, "LARGE_BYTES", 1)
    assert backup.run(tmp_path, tmp_path / "bk", date(2026, 12, 23), weekly_day=False) == {
        "intraday.sqlite3": "not due (weekly)"}
    assert backup.run(tmp_path, tmp_path / "bk", date(2026, 12, 25), weekly_day=True) == {
        "intraday.sqlite3": "copied"}


def test_a_failed_copy_alerts_the_owner(system, monkeypatch):
    from axon.clock import IST
    from datetime import datetime

    def broken(src, dest):
        raise OSError("disk full")

    monkeypatch.setattr(backup, "copy_one", broken)
    from axon.agents import Compliance
    res = Compliance(system.engine).backup(datetime(2026, 11, 23, 15, 40, tzinfo=IST))
    assert any(v.startswith("failed") for v in res["result"].values())
    assert any("Database backup failed" in m and "disk full" in m for m in system.sent)
