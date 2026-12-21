"""Keep the PC awake while the trading loop runs (Windows), like a video player does.

Windows sleeps after a few idle minutes by default, which would stop Axon mid-session. On
PCs with Modern Standby (most laptops), turning the screen off is itself what puts the PC
into standby, and standby freezes Axon; asking only for "system required" is not enough
(found on 25 Nov 2026: Axon froze from 10:41 to 11:06). So while `python -m axon run` is
running (08:30-15:50 on trading days) Axon asks Windows to keep both the system and the
screen on. When the process ends, normal sleep settings apply again. No setting changes.
"""

from __future__ import annotations

import logging
import sys

log = logging.getLogger(__name__)

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


def keep_awake() -> bool:
    """Returns True if the request was accepted (Windows only; elsewhere a no-op)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        ok = ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not ask Windows to stay awake: %s", exc)
        return False
    if ok:
        log.info("Windows will stay awake, screen on, while the scheduler runs")
    else:
        log.warning("Windows refused the stay-awake request; check the power settings")
    return bool(ok)


def allow_sleep() -> None:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
        except Exception:  # noqa: BLE001
            pass
