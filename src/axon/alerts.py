"""Telegram alerts. Every alert is also stored in the ledger; a dedupe key stops repeats.

An alert Telegram does not take (no connection, or an error answer) is marked pending in the
ledger and retried, oldest first, at most once a minute (Scheduler.tick calls retry_pending);
it goes out marked "delayed". After 24 hours it is given up. While Telegram is failing, new
alerts go straight to the queue, so a dead connection does not hold up each one by 10 s.
24 Dec 2026: four alerts were lost to Telegram SSL errors, around the 09:45 halt.

1 Jan 2027: the morning brief (4,354 characters) was over Telegram's 4,096 limit. Telegram
answered 400, the alerter took that for "Telegram down", and every later alert of the day
(109) queued behind it. Now: a long message goes in parts of at most MAX_LEN characters; a
refusal (HTTP 400: this message will never go) gives that one alert up without holding the
others; and when more than BURST_MAX alerts are waiting, one summary goes instead of a burst."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Callable, Optional

log = logging.getLogger(__name__)

RETRY_GAP_SECONDS = 60
GIVE_UP_HOURS = 24
MAX_LEN = 4000   # Telegram takes at most 4,096 characters; room for the "(1/2) " and "delayed" marks
BURST_MAX = 5    # more alerts than this waiting: one summary instead of each one


class TelegramRefused(Exception):
    """Telegram will never take this message (HTTP 400). Not a connection problem."""


def split_message(text: str, limit: int = MAX_LEN) -> list:
    """Parts of at most `limit` characters, cut at line ends where possible, numbered "(1/2) "."""
    if len(text) <= limit:
        return [text]
    room = limit - 10  # the "(12/34) " mark
    parts, cur = [], ""
    for line in text.split("\n"):
        while len(line) > room:  # one line longer than a part: cut it
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(line[:room])
            line = line[room:]
        if cur and len(cur) + 1 + len(line) > room:
            parts.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        parts.append(cur)
    return [f"({i}/{len(parts)}) {p}" for i, p in enumerate(parts, 1)]


def summary_of(alerts: list) -> str:
    """One message for a backlog: counts, then the alarms in full (they matter most)."""
    buys = sum(1 for a in alerts if a["message"].startswith("BUY "))
    sells = sum(1 for a in alerts if a["message"].startswith("SELL "))
    alarms = [a for a in alerts if "alarm" in a["message"][:60].lower() or "HALT" in a["message"][:60]]
    first = datetime.fromisoformat(alerts[0]["ts"])
    lines = [f"(delayed) {len(alerts)} alerts from {first:%d %b %H:%M} did not reach Telegram: {buys} buys, "
             f"{sells} sells, {len(alarms)} alarms, {len(alerts) - buys - sells - len(alarms)} other. "
             "Every one is in the daily report and on the monitor."]
    for a in alarms[:10]:
        ts = datetime.fromisoformat(a["ts"])
        lines.append(f"- {ts:%H:%M} {a['message'][:300]}")
    if len(alarms) > 10:
        lines.append(f"- and {len(alarms) - 10} more alarms")
    return "\n".join(lines)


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
        if telegram_down:
            self._queue(alert_id)
            return True
        got = self._deliver(message, now)
        if got is None:
            self._give_up(alert_id)
        elif not got:
            self._queue(alert_id)
        return True

    def _deliver(self, message: str, now: datetime) -> Optional[bool]:
        """True when Telegram took the message (or there is nowhere to send it); False when it
        failed and may go later; None when Telegram refused it for good (it is not down)."""
        try:
            for part in split_message(message):
                self._post(part)
            self._down_until = None
            return True
        except TelegramRefused as exc:
            log.error("Telegram refused an alert (given up, the others go on): %s", exc)
            return None
        except Exception as exc:  # noqa: BLE001 - alerts must never stop trading logic
            log.error("Telegram send failed: %s", exc)
            self._down_until = now + timedelta(seconds=RETRY_GAP_SECONDS)
            return False

    def _post(self, text: str) -> None:
        if self._sender is not None:
            self._sender(text)
        elif self.token and self.chat_id:
            import requests

            r = requests.post(f"https://api.telegram.org/bot{self.token}/sendMessage",
                              json={"chat_id": self.chat_id, "text": text}, timeout=10)
            if r.status_code == 400:
                raise TelegramRefused(f"Telegram answered 400: {r.text[:120]}")
            if r.status_code != 200:
                raise RuntimeError(f"Telegram answered {r.status_code}: {r.text[:120]}")

    def _give_up(self, alert_id: int) -> None:
        if alert_id:
            try:
                self.ledger.set_alert_pending(alert_id, 2)
            except Exception as exc:  # noqa: BLE001
                log.error("alert %s not marked given up: %s", alert_id, exc)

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
            waiting = self.ledger.pending_alerts(limit=10000)
            fresh = [a for a in waiting
                     if (now - datetime.fromisoformat(a["ts"])).total_seconds() <= GIVE_UP_HOURS * 3600]
            if len(fresh) > BURST_MAX:  # a backlog: one summary, not a burst of old messages
                got = self._deliver(summary_of(fresh), now)
                if got is False:
                    return 0
                for a in waiting:
                    self.ledger.set_alert_pending(a["id"], 0 if a in fresh and got else 2)
                return len(fresh) if got else 0
            for a in waiting:
                ts = datetime.fromisoformat(a["ts"])
                if (now - ts).total_seconds() > GIVE_UP_HOURS * 3600:
                    self.ledger.set_alert_pending(a["id"], 2)
                    log.error("alert %s given up after %d h without Telegram: %s", a["id"], GIVE_UP_HOURS,
                              a["message"][:120])
                    continue
                got = self._deliver(f"(delayed, from {ts:%d %b %H:%M}) {a['message']}", now)
                if got is None:
                    self.ledger.set_alert_pending(a["id"], 2)
                    continue
                if not got:
                    break
                self.ledger.set_alert_pending(a["id"], 0)
                sent += 1
        except Exception as exc:  # noqa: BLE001 - never stops the scheduler
            log.error("alert retry failed: %s", exc)
        return sent
