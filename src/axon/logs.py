"""Logging for every Axon command: the console plus a log file per command in logs/,
rotated at midnight and kept for 90 days.

  logs/axon-run.log       the trading scheduler (cycles, orders, alerts, errors)
  logs/axon-web.log       the dashboard
  logs/axon-backtest.log  backtests and history downloads
  logs/axon-cli.log       every other command (deposits, mode changes, preflight, ...)

Older days are renamed with their date (axon-run.log.2026-11-23). AXON_LOG_DIR moves the folder;
AXON_LOG_LEVEL sets the level (default INFO). Secrets are never logged.
"""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
KEEP_DAYS = 90
FILE_FOR = {"run": "axon-run.log", "web": "axon-web.log", "monitor": "axon-monitor.log",
            "backtest": "axon-backtest.log",
            "history": "axon-backtest.log"}


def setup_logging(command: str) -> Path:
    """Configure the root logger once per process; returns the log file path."""
    log_dir = Path(os.getenv("AXON_LOG_DIR", "logs"))
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / FILE_FOR.get(command, "axon-cli.log")
    level = getattr(logging, os.getenv("AXON_LOG_LEVEL", "INFO").upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        if getattr(h, "_axon", False):
            root.removeHandler(h)
            h.close()
    formatter = logging.Formatter(FORMAT)
    file_handler = TimedRotatingFileHandler(path, when="midnight", backupCount=KEEP_DAYS, encoding="utf-8",
                                            delay=True)
    file_handler.setFormatter(formatter)
    file_handler._axon = True  # type: ignore[attr-defined]
    console = logging.StreamHandler(sys.stdout)  # stderr is kept for crashes
    console.setFormatter(formatter)
    console._axon = True  # type: ignore[attr-defined]
    root.addHandler(file_handler)
    root.addHandler(console)
    for noisy in ("urllib3", "werkzeug"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return path
