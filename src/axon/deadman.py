"""The outside "still alive" check (a dead man's switch). Built 23 Dec 2026.

Every alarm Axon raises comes from this PC. When the PC loses power (2 and 4 Dec 2026), freezes,
or loses its internet, nothing on it can tell you. So once a minute, while Axon runs and its
agents are healthy, it calls a web address at an outside check service (for example
healthchecks.io). You set that service to expect a call every minute during market hours; when
the calls stop, the service, not this PC, messages you.

The address goes in .env as AXON_DEADMAN_URL (you add it; it is never logged). Unset = off.
The call carries nothing: no trades, prices, names or account details, just "still alive".
It runs on its own thread so a slow network never holds up the scheduler.
"""

from __future__ import annotations

import logging
import threading
import urllib.request
from datetime import datetime
from typing import Callable, Optional

log = logging.getLogger(__name__)

INTERVAL_SECONDS = 60
TIMEOUT_SECONDS = 10


def _get(url: str) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "axon-alive-check"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as r:  # noqa: S310 - the owner's own https URL
        r.read(64)


class DeadMan:
    def __init__(self, url: str, opener: Callable[[str], None] = _get, background: bool = True):
        self.url = (url or "").strip()
        self.opener = opener
        self.background = background
        self._last: Optional[datetime] = None
        self._busy = threading.Lock()
        self.sent = self.failed = 0
        self.last_error = ""

    @property
    def enabled(self) -> bool:
        return self.url.startswith("https://")

    def ping(self, now: datetime, healthy: bool = True) -> bool:
        """Send "still alive" at most once a minute, and only while `healthy`: an Axon whose
        agents are stuck should go quiet, so the outside service raises the alarm."""
        if not self.enabled or not healthy:
            return False
        if self._last is not None and (now - self._last).total_seconds() < INTERVAL_SECONDS:
            return False
        if not self._busy.acquire(blocking=False):
            return False  # the last call is still on its way
        self._last = now
        if self.background:
            threading.Thread(target=self._send, name="axon-alive-check", daemon=True).start()
        else:
            self._send()
        return True

    def _send(self) -> None:
        try:
            self.opener(self.url)
            self.sent += 1
            self.last_error = ""
        except Exception as exc:  # noqa: BLE001 - a missed call is what the outside service is for
            self.failed += 1
            self.last_error = type(exc).__name__  # never the URL: it is a secret
            if self.failed in (1, 10) or self.failed % 60 == 0:
                log.warning("still-alive call failed (%s); %d failed so far", self.last_error, self.failed)
        finally:
            self._busy.release()
