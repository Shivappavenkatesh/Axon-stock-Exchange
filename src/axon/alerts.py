"""Telegram alerts. Every alert is also stored in the ledger; a dedupe key stops repeats.

An alert Telegram does not take (no connection, or an error answer) is marked pending in the
ledger and retried, oldest first, at most once a minute (Scheduler.tick calls retry_pending);
it goes out marked "delayed". After 24 hours it is given up. While Telegram is failing, new
alerts go straight to the queue, so a dead connection does not hold up each one by 10 s.
24 Dec 2026: four alerts were lost to Telegram SSL errors, around the 09:45 halt."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Callable, Optional

log = logging.getLogger(__name__)

RETRY_GAP_SECONDS = 60
GIVE_UP_HOURS = 24


class Alerter:
    def __init__(self, ledger, token: str = "", chat_id: str = "",
                 sender: Optional[Callable[[str], None]] = None):
        self.ledger = ledger
        self.token = token
        self.chat_id = chat_id
        self._sender = sender
        self._unstored: set = set()  # dedupe keys of alerts the ledger could not store
        self._down_until: Optional[datetime] = None  # Telegram failed: queue new alerts until then
        self._last_retry: Optional[datetime] = None

    def send(self, message: str, now: datetime, key: Optional[str] = None) -> bool:
        """Store and send. Returns False if the same key was already sent."""
        alert_id = 0
        try:
            alert_id = self.ledger.record_alert(now, message, key)
            if not alert_id:
                return False
        except Exception as exc:  # noqa: BLE001 - a ledger that cannot write (disk full, 30 Nov
            # 2026) crashed the scheduler from inside its own error handler; the alert matters more
            log.error("alert not stored in the ledger (%s); sending it anyway", exc)
            if key is not None:
                if key in self._unstored:
                    return False
                self._unstored.add(key)
        log.warning("ALERT: %s", message)
        telegram_down = self._down_until is not None and now < self._down_until
        if telegram_down or not self._deliver(message, now):
            self._queue(alert_id)
        return True

    def _deliver(self, message: str, now: datetime) -> bool:
        """True when Telegram took the message (or there is nowhere to send it)."""
        try:
            if self._sender is not None:
                self._sender(message)
            elif self.token and self.chat_id:
                import requests

                r = requests.post(f"https://api.telegram.org/bot{self.token}/sendMessage",
                                  json={"chat_id": self.chat_id, "text": message}, timeout=10)
                if r.status_code != 200:
                    raise RuntimeError(f"Telegram answered {r.status_code}: {r.text[:120]}")
            self._down_until = None
            return True
        except Exception as exc:  # noqa: BLE001 - alerts must never stop trading logic
            log.error("Telegram send failed: %s", exc)
            self._down_until = now + timedelta(seconds=RETRY_GAP_SECONDS)
            return False

    def _queue(self, alert_id: int) -> None:
        if not alert_id:
            return  # not stored (ledger failed): nothing to retry from
        try:
            self.ledger.set_alert_pending(alert_id, 1)
        except Exception as exc:  # noqa: BLE001
            log.error("alert %s not queued for retry: %s", alert_id, exc)

    def retry_pending(self, now: datetime) -> int:
        """Send queued alerts, oldest first; stops at the first failure. Returns how many went."""
        if self._last_retry is not None and (now - self._last_retry).total_seconds() < RETRY_GAP_SECONDS:
            return 0
        self._last_retry = now
        sent = 0
        try:
            for a in self.ledger.pending_alerts():
                ts = datetime.fromisoformat(a["ts"])
                if (now - ts).total_seconds() > GIVE_UP_HOURS * 3600:
                    self.ledger.set_alert_pending(a["id"], 2)
                    log.error("alert %s given up after %d h without Telegram: %s", a["id"], GIVE_UP_HOURS,
                              a["message"][:120])
                    continue
                if not self._deliver(f"(delayed, from {ts:%d %b %H:%M}) {a['message']}", now):
                    break
                self.ledger.set_alert_pending(a["id"], 0)
                sent += 1
        except Exception as exc:  # noqa: BLE001 - never stops the scheduler
            log.error("alert retry failed: %s", exc)
        return sent
