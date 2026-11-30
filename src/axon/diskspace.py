"""Free space on the drive that holds the ledger.

On 30 Nov 2026 drive C: had 0.26 GB free; at 10:20 a ledger write failed with "database
or disk is full" and the scheduler crashed (restarted 40 seconds later). Axon's own files
are small (the ledger grows a few MB a day), so the space goes to Windows and other
programs, but Axon is the one that stops working. Preflight warns and the scheduler sends
a Telegram alert once an hour while space is low.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional

LOW_GB = 2.0       # warn: Windows updates and temporary files can take this in a day
CRITICAL_GB = 0.5  # a ledger write may fail any minute


def free_gb(path: Path) -> Optional[float]:
    """Free space in GB on the drive holding `path` (its nearest existing folder), or None."""
    p = Path(path).resolve()
    while not p.exists() and p.parent != p:
        p = p.parent
    try:
        return shutil.disk_usage(p).free / 1024 ** 3
    except OSError:
        return None


def message(path: Path, free: float) -> str:
    drive = Path(path).resolve().anchor or str(path)
    level = "critically low" if free < CRITICAL_GB else "low"
    return (f"Disk space {level}: {free:.2f} GB free on {drive}. Axon's ledger writes fail when the drive "
            f"is full (30 Nov 2026: the scheduler crashed). Free at least {LOW_GB:.0f} GB.")
