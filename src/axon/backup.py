"""Nightly copies of Axon's SQLite databases (backlog item 3, 24 Dec 2026).

The ledger (data/axon.sqlite3) holds the whole paper record: every order, trade, pass test
and tax figure. It is not in git, and this PC lost power on 2 Dec, 4 Dec and 24 Dec 2026; a
power cut mid-write can corrupt a SQLite file.

After the close, Compliance copies every database in the data folder with SQLite's own
backup method (a consistent copy even while the file is open), checks the copy, and keeps:
  - small databases (ledger, lab, learner, daily history): one copy a day, the last 14;
  - large ones (the 5-minute history, ~660 MB): one copy a week, the last 2.
The folder is data/backup/<name>/ by default. AXON_BACKUP_DIR moves it to another drive or a
synced folder, which also covers a failed disk.
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import date
from pathlib import Path
from typing import Dict, Iterable, List

log = logging.getLogger(__name__)

KEEP_DAILY = 14
KEEP_WEEKLY = 2
LARGE_BYTES = 200 * 1024 * 1024


def databases(folder: Path, extra: Iterable[Path] = ()) -> List[Path]:
    """Every SQLite database Axon keeps: *.sqlite3 in the data folder plus any kept elsewhere."""
    found = {p.resolve() for p in Path(folder).glob("*.sqlite3")}
    found |= {Path(p).resolve() for p in extra if Path(p).exists()}
    return sorted(found)


def copy_one(src: Path, dest: Path) -> None:
    """A consistent copy through SQLite's backup method, checked before it replaces anything."""
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.unlink(missing_ok=True)
    source = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True, timeout=60)
    try:
        target = sqlite3.connect(tmp)
        try:
            source.backup(target, pages=4096)
            ok = target.execute("PRAGMA quick_check").fetchone()[0]
        finally:
            target.close()
    finally:
        source.close()
    if ok != "ok":
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"copy of {src.name} failed its check: {ok}")
    tmp.replace(dest)


def _prune(folder: Path, stem: str, keep: int) -> None:
    for old in sorted(folder.glob(f"{stem}-*.sqlite3"))[:-keep]:
        old.unlink(missing_ok=True)


def run(folder: Path, dest: Path, day: date, weekly_day: bool, extra: Iterable[Path] = ()) -> Dict[str, str]:
    """Back up every database. Returns {database name: 'copied' | 'not due' | error text}."""
    out: Dict[str, str] = {}
    for src in databases(folder, extra):
        stem = src.stem
        large = src.stat().st_size >= LARGE_BYTES
        if large and not weekly_day:
            out[src.name] = "not due (weekly)"
            continue
        target_dir = Path(dest) / stem
        target_dir.mkdir(parents=True, exist_ok=True)
        try:
            copy_one(src, target_dir / f"{stem}-{day.isoformat()}.sqlite3")
            _prune(target_dir, stem, KEEP_WEEKLY if large else KEEP_DAILY)
            out[src.name] = "copied"
        except Exception as exc:  # noqa: BLE001 - one failed copy must not stop the others
            log.warning("backup of %s failed: %s", src.name, exc)
            out[src.name] = f"failed: {exc}"
    return out
