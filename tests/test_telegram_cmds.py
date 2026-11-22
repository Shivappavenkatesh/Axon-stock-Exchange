"""Kill switch from Telegram: /kill, /resume + RESUME, /status, only from the saved chat."""

from __future__ import annotations

import dataclasses

import pytest

from axon.scheduler import Scheduler
from axon.telegram_cmds import TelegramCommands
from tests.conftest import at

CHAT = "4242"


class FakeTelegram:
    """Stands in for getUpdates; honours the offset like Telegram does."""

    def __init__(self):
        self.updates = []
        self.fail = False

    def send(self, text, when, chat=CHAT):
        self.updates.append({"update_id": len(self.updates) + 1,
                             "message": {"chat": {"id": int(chat)}, "text": text, "date": int(when.timestamp())}})

    def get(self, url, params, timeout):
        if self.fail:
            raise ConnectionError("telegram down")
        offset = params.get("offset", 0)

        class R:
            def __init__(self, data):
                self._d = data

            def json(self):
                return self._d

        return R({"ok": True, "result": [u for u in self.updates if u["update_id"] >= offset]})


@pytest.fixture
def tg(system):
    system.settings = dataclasses.replace(system.settings, telegram_token="1:abc", telegram_chat_id=CHAT)
    fake = FakeTelegram()
    cmds = TelegramCommands(system, get=fake.get)
    return system, fake, cmds


def test_kill_turns_the_switch_on_and_blocks_entries(tg):
    ax, fake, cmds = tg
    fake.send("/kill", at(10, 0))
    assert cmds.poll(at(10, 0)) == ["kill"]
    assert ax.ledger.kill_switch()["active"] and ax.ledger.kill_switch()["actor"] == "telegram"
    assert any("KILL SWITCH ON" in m for m in ax.sent)
    ax.data.set_climb("AAA-EQ")
    ax.engine.run_cycle(at(10, 20))
    assert ax.ledger.open_positions("paper") == []
    assert cmds.poll(at(10, 1)) == [], "each message is handled once"


def test_kill_keeps_stops_running(tg):
    ax, fake, cmds = tg
    ax.data.set_climb("AAA-EQ")
    ax.engine.run_cycle(at(10, 20))
    pos = ax.ledger.open_positions("paper")[0]
    fake.send("/kill", at(10, 21))
    cmds.poll(at(10, 21))
    ax.data.price_override["AAA-EQ"] = pos.stop - 1
    ax.engine.run_cycle(at(10, 25))
    assert ax.ledger.open_positions("paper") == []


def test_resume_needs_a_resume_reply_within_5_minutes(tg):
    ax, fake, cmds = tg
    fake.send("/kill", at(10, 0))
    cmds.poll(at(10, 0))
    fake.send("RESUME", at(10, 1))
    cmds.poll(at(10, 1))
    assert ax.ledger.kill_switch()["active"], "RESUME without /resume does nothing"
    fake.send("/resume", at(10, 2))
    fake.send("RESUME", at(10, 9))
    cmds.poll(at(10, 9))
    assert ax.ledger.kill_switch()["active"], "a RESUME after 5 minutes is too late"
    fake.send("/resume", at(10, 10))
    fake.send("resume", at(10, 11))
    assert cmds.poll(at(10, 11)) == ["resume-asked", "resume"]
    assert not ax.ledger.kill_switch()["active"]


def test_kill_cancels_a_pending_resume(tg):
    ax, fake, cmds = tg
    fake.send("/kill", at(10, 0))
    fake.send("/resume", at(10, 1))
    fake.send("/kill", at(10, 2))
    fake.send("RESUME", at(10, 3))
    cmds.poll(at(10, 3))
    assert ax.ledger.kill_switch()["active"]


def test_messages_from_other_chats_are_ignored(tg):
    ax, fake, cmds = tg
    fake.send("/kill", at(10, 0), chat="999")
    assert cmds.poll(at(10, 0)) == []
    assert not ax.ledger.kill_switch().get("active")
    assert ax.ledger.events("telegram_ignored")


def test_status_reports_modes_money_and_positions(tg):
    ax, fake, cmds = tg
    ax.data.set_climb("AAA-EQ")
    ax.engine.run_cycle(at(10, 20))
    fake.send("/status", at(10, 21))
    cmds.poll(at(10, 21))
    msg = ax.sent[-1]
    assert "Kill switch: off" in msg and "paper book: value" in msg and "intraday AAA-EQ" in msg


def test_scheduler_polls_before_the_cycle_and_survives_telegram_outage(tg):
    ax, fake, cmds = tg
    ax.data.set_climb("AAA-EQ")
    sched = Scheduler(ax, telegram=cmds)
    fake.send("/kill", at(10, 19))
    sched.tick(at(10, 20))
    assert ax.ledger.open_positions("paper") == [], "/kill applied before the 10:20 cycle"
    fake.fail = True
    sched.tick(at(10, 25))  # no exception
    assert ax.ledger.last_beat("cycle") is not None


def test_offset_survives_a_restart(tg):
    ax, fake, cmds = tg
    fake.send("/kill", at(10, 0))
    cmds.poll(at(10, 0))
    ax.ledger.set_kill_switch(False, at(10, 1), "cli")
    again = TelegramCommands(ax, get=fake.get)
    assert again.poll(at(10, 2)) == [], "an old /kill is not replayed after a restart"
    assert not ax.ledger.kill_switch()["active"]


def test_disabled_without_telegram_settings(system):
    assert TelegramCommands(system).poll(at(10, 0)) == []


def test_unknown_text_gets_the_command_list(tg):
    ax, fake, cmds = tg
    fake.send("Hi", at(10, 0))
    assert cmds.poll(at(10, 0)) == ["help"]
    assert "/kill" in ax.sent[-1] and not ax.ledger.kill_switch().get("active")


def test_pnl_command(tg):
    ax, fake, cmds = tg
    ax.data.set_climb("AAA-EQ")
    ax.engine.run_cycle(at(10, 20))
    fake.send("/pnl", at(10, 21))
    assert cmds.poll(at(10, 21)) == ["pnl"]
    assert "Axon P&L (paper book)" in ax.sent[-1] and "AAA" in ax.sent[-1]
