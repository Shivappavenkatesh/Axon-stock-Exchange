"""Keep the PC awake while the trading loop runs (Windows), like a video player does.

Windows sleeps after a few idle minutes by default, which would stop Axon mid-session. While
`python -m axon run` is running, Axon asks Windows not to sleep (the screen may still turn
off). When the process ends, normal sleep settings apply again. No system setting changes.
"""

from __future__ import annotations

import logging
import sys

log = logging.getLogger(__name__)

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def keep_awake() -> bool:
    """Returns True if the request was accepted (Windows only; elsewhere a no-op)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        ok = ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not ask Windows to stay awake: %s", exc)
        return False
    if ok:
        log.info("Windows will stay awake while the scheduler runs")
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
