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


# ------------------------------------------------------------------ 1 Jan 2027: one long message blocked the day
class StrictTelegram:
    """Takes up to 4,096 characters, like Telegram; refuses longer ones for good."""

    def __init__(self):
        self.got = []

    def __call__(self, text):
        from axon.alerts import TelegramRefused

        if len(text) > 4096:
            raise TelegramRefused("message is too long")
        self.got.append(text)


def test_a_long_message_goes_in_numbered_parts_cut_at_line_ends():
    from axon.alerts import MAX_LEN, split_message

    text = "\n".join(f"line {i} " + "x" * 90 for i in range(100))  # about 10,000 characters
    parts = split_message(text)
    assert len(parts) == 3 and all(len(p) <= MAX_LEN for p in parts)
    assert parts[0].startswith("(1/3) line 0 ") and parts[2].startswith("(3/3) ")
    assert "".join(p.split(") ", 1)[1] + "\n" for p in parts).rstrip("\n") == text
    assert split_message("short") == ["short"]
    one_line = split_message("y" * 9000)
    assert len(one_line) == 3 and all(len(p) <= MAX_LEN for p in one_line)


def test_the_morning_brief_over_4096_characters_reaches_telegram(system):
    tg = StrictTelegram()
    al = Alerter(system.ledger, sender=tg)
    brief = "Axon morning brief\n" + "\n".join(f"  swing S{i}-EQ: 100 @ 2000.00, last 2010.00" for i in range(120))
    assert len(brief) > 4096
    al.send(brief, at(9, 18), key="brief")
    assert len(tg.got) == 2 and tg.got[0].startswith("(1/2) Axon morning brief")
    assert system.ledger.pending_alerts() == []


def test_a_refused_alert_is_given_up_and_does_not_hold_the_others(system):
    class RefusesOne(StrictTelegram):
        def __call__(self, text):
            from axon.alerts import TelegramRefused

            if "bad" in text:
                raise TelegramRefused("Bad Request")
            self.got.append(text)

    tg = RefusesOne()
    al = Alerter(system.ledger, sender=tg)
    al.send("bad one", at(9, 18), key="x")
    al.send("BUY 10 AAA-EQ @ 100", at(9, 55))
    al.send("SELL 10 AAA-EQ @ 101", at(10, 5))
    assert tg.got == ["BUY 10 AAA-EQ @ 100", "SELL 10 AAA-EQ @ 101"], "not queued behind the refused one"
    assert system.ledger.pending_alerts() == []


def test_a_backlog_goes_as_one_summary_with_the_alarms_in_full(system):
    tg = FlakyTelegram()
    al = Alerter(system.ledger, sender=tg)
    al.send("Axon Data alarm: prices arriving late", at(9, 30), key="lag")
    for i in range(8):
        al.send(f"BUY {i} AAA-EQ @ 100 (intraday, paper)", at(9, 55))
    al.send("SELL 1 AAA-EQ @ 99", at(10, 3))
    tg.up = True
    assert al.retry_pending(at(15, 50)) == 10
    assert len(tg.got) == 1
    msg = tg.got[0]
    assert msg.startswith("(delayed) 10 alerts from 23 Nov 09:30") and "8 buys, 1 sells, 1 alarms" in msg
    assert "09:30 Axon Data alarm: prices arriving late" in msg
    assert system.ledger.pending_alerts() == []
