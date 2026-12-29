"""Alerts Telegram did not take are retried (backlog item 5)."""
from __future__ import annotations

from datetime import timedelta

from axon.alerts import GIVE_UP_HOURS, Alerter
from tests.conftest import at


class FlakyTelegram:
    def __init__(self):
        self.up, self.got = False, []

    def __call__(self, text):
        if not self.up:
            raise ConnectionError("SSL error")
        self.got.append(text)


def test_failed_alerts_are_sent_later_in_order_and_marked_delayed(system):
    tg = FlakyTelegram()
    al = Alerter(system.ledger, sender=tg)
    assert al.send("first", at(9, 45), key="a")
    assert al.send("second", at(9, 45, ), key="b"), "queued at once while Telegram is down"
    assert len(system.ledger.pending_alerts()) == 2
    assert al.retry_pending(at(9, 47)) == 0, "still down"
    tg.up = True
    assert al.retry_pending(at(9, 48)) == 2
    assert tg.got == ["(delayed, from 23 Nov 09:45) first", "(delayed, from 23 Nov 09:45) second"]
    assert system.ledger.pending_alerts() == []
    assert not al.send("first", at(9, 50), key="a"), "still one alert per key"


def test_a_telegram_error_answer_is_a_failure(system, monkeypatch):
    import requests

    class Answer:
        status_code, text = 429, "Too Many Requests"

    monkeypatch.setattr(requests, "post", lambda *a, **k: Answer())
    al = Alerter(system.ledger, token="t", chat_id="c")
    al.send("hello", at(10, 0))
    assert [a["message"] for a in system.ledger.pending_alerts()] == ["hello"]


def test_alerts_are_given_up_after_a_day(system):
    al = Alerter(system.ledger, sender=FlakyTelegram())
    al.send("old", at(9, 45))
    al.retry_pending(at(9, 45) + timedelta(hours=GIVE_UP_HOURS, minutes=1))
    assert system.ledger.pending_alerts() == []
