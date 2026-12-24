"""The outside still-alive check (axon/deadman.py)."""

from __future__ import annotations

from datetime import timedelta

from axon.deadman import DeadMan
from axon.logs import redact
from tests.conftest import at

URL = "https://hc-ping.com/0b5c1a2e-1111-2222-3333-444455556666"


def _dm(fail=False):
    calls = []

    def opener(url):
        calls.append(url)
        if fail:
            raise OSError("offline")

    return DeadMan(URL, opener=opener, background=False), calls


def test_off_without_an_https_address():
    for url in ("", "http://example.com/x"):
        calls = []
        d = DeadMan(url, opener=calls.append, background=False)
        assert not d.enabled and not d.ping(at(10, 0)) and calls == []


def test_once_a_minute_and_only_while_healthy():
    d, calls = _dm()
    t = at(10, 0)
    assert d.ping(t)
    assert not d.ping(t + timedelta(seconds=30))
    assert d.ping(t + timedelta(seconds=61))
    assert not d.ping(t + timedelta(seconds=130), healthy=False)  # stuck agents: go quiet
    assert calls == [URL, URL] and d.sent == 2


def test_a_failed_call_never_raises_and_never_logs_the_address(caplog):
    d, _ = _dm(fail=True)
    d.ping(at(10, 0))
    assert d.failed == 1 and d.last_error == "OSError"
    assert URL not in caplog.text
    assert "0b5c1a2e" not in redact(f"GET {URL} failed")


def test_the_supervisor_pings_each_minute(system):
    from axon.scheduler import Scheduler

    s = Scheduler(system, clock=lambda: at(10, 0))
    calls = []
    s.deadman = DeadMan(URL, opener=calls.append, background=False)
    s._supervise(at(10, 0))
    s._supervise(at(10, 0) + timedelta(seconds=20))
    s._supervise(at(10, 1) + timedelta(seconds=5))
    assert len(calls) == 2
