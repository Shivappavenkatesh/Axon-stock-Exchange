"""Logging for every Axon command: the console plus a log file per command in logs/,
rotated at midnight and kept for 90 days.

  logs/axon-run.log       the trading scheduler (cycles, orders, alerts, errors)
  logs/axon-web.log       the dashboard
  logs/axon-backtest.log  backtests and history downloads
  logs/axon-cli.log       every other command (deposits, mode changes, preflight, ...)

Older days are renamed with their date (axon-run.log.2026-11-23). AXON_LOG_DIR moves the folder;
AXON_LOG_LEVEL sets the level (default INFO). Secrets are masked in every line, including the
broker library's own log (it prints request headers with the session token and API key).
"""

from __future__ import annotations

import logging
import os
import re
import sys
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
KEEP_DAYS = 90
FILE_FOR = {"run": "axon-run.log", "web": "axon-web.log", "monitor": "axon-monitor.log",
            "backtest": "axon-backtest.log",
            "history": "axon-backtest.log"}

# (pattern, replacement): Telegram bot tokens in URLs, bearer and JWT session tokens, and the
# Angel One header values (API key, MAC address, IPs)
SECRETS = [
    (re.compile(r"bot\d{6,}:[A-Za-z0-9_-]{20,}"), "bot<hidden>"),
    (re.compile(r"Bearer\s+[A-Za-z0-9._-]+"), "Bearer <hidden>"),
    (re.compile(r"(hc-ping\.com/)[A-Za-z0-9/_-]+"), r"\1<hidden>"),  # the still-alive address (deadman.py)
    (re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9._-]+"), "<hidden token>"),
    (re.compile(r"('(?:X-PrivateKey|Authorization|X-MACAddress|X-ClientPublicIP|X-ClientLocalIP|"
                r"jwtToken|refreshToken|feedToken|password|totp)'\s*:\s*)'[^']*'", re.I), r"\g<1>'<hidden>'"),
]


def redact(text: str) -> str:
    for pattern, repl in SECRETS:
        text = pattern.sub(repl, text)
    return text


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


class RedactFilter(logging.Filter):
    """For loggers whose handlers Axon does not own (the SmartAPI library's logzero logger)."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = None
        return True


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
    formatter = RedactingFormatter(FORMAT)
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
    broker = logging.getLogger("logzero_default")  # SmartAPI logs through logzero to stderr
    if not any(isinstance(f, RedactFilter) for f in broker.filters):
        broker.addFilter(RedactFilter())
    return path
