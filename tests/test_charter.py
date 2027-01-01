"""The agent charter (docs/AXON_AGENT_CHARTER.md, owner 31 Dec 2026): alarm levels, Risk alone halts
and kills, paper equals LIVE, and the Data agent's alarms."""

import dataclasses

import pytest
from datetime import timedelta

from axon import data_alarms as da
from axon import release_gate
from axon.agents import level_of, risk_check_order
from axon.config import Settings, load_settings
from axon.models import Part
from tests.conftest import MONDAY, at


def _buy(part: Part, ts):
    return {"side": "BUY", "quantity": 1, "price": 100.0, "book": "paper", "part": part.value, "ts": ts.isoformat(),
            "symbol": "AAA-EQ"}


# ------------------------------------------------------------------ alarm levels
def test_levels():
    assert (level_of("note"), level_of("warn"), level_of("halt")) == (1, 2, 3)
    assert level_of(1) == 1 and level_of(7) == 3 and level_of("anything") == 2


def test_level_1_is_information_only(system):
    system.agents.clock = lambda: at(10, 0)
    system.agents.alarm("data", "prices a little late", 1)
    for part in Part:
        assert not system.ledger.is_halted("paper", part, MONDAY.date())


def test_level_3_stops_every_part_and_blocks_a_core_buy(system):
    system.agents.clock = lambda: at(10, 0)
    system.agents.alarm("data", "no data ready", 3, part=Part.INTRADAY, book="paper")
    for part in Part:
        assert system.ledger.is_halted("paper", part, MONDAY.date()), part
    decision, _, why = risk_check_order(system.engine, _buy(Part.CORE, at(10, 5)))
    assert decision == "block" and "core halted" in why
    sell = {**_buy(Part.CORE, at(10, 5)), "side": "SELL"}
    assert risk_check_order(system.engine, sell)[0] == "approve", "exits always run"
    assert any("LEVEL 3" in m for m in system.sent)


def test_a_core_buy_is_not_blocked_by_a_level_2(system):
    system.agents.clock = lambda: at(10, 0)
    system.agents.alarm("data", "feed slow", 2, book="paper")
    assert not system.ledger.is_halted("paper", Part.CORE, MONDAY.date())
    assert risk_check_order(system.engine, _buy(Part.CORE, at(10, 5)))[0] != "block"


def test_lifting_a_level_3_needs_a_passing_release_gate(system):
    hub = system.agents
    clock = {"t": at(10, 0)}
    hub.clock = lambda: clock["t"]
    hub.alarm("data", "no data ready", 3, book="paper")
    clock["t"] = at(10, 30)  # quiet for 30 minutes
    verdict = hub.ask("supervisor", "risk", "all_clear", {})
    assert not verdict["ok"] and any("release gate" in p for p in verdict["problems"])
    assert hub.ask("supervisor", "risk", "lift", {}).startswith("0 alarm halt(s) lifted: level 3")
    assert system.ledger.is_halted("paper", Part.CORE, MONDAY.date())
    system.ledger.record_gate(release_gate.LOADED, at(10, 31), True, "all passed")
    assert hub.ask("supervisor", "risk", "all_clear", {})["ok"]
    assert hub.ask("supervisor", "risk", "lift", {}).startswith("3 alarm halt(s)")
    assert not system.ledger.is_halted("paper", Part.CORE, MONDAY.date())


def test_clear_never_lifts_a_loss_stop(system):
    hub = system.agents
    hub.clock = lambda: at(11, 0)
    system.ledger.halt_part_for_day("paper", Part.INTRADAY, MONDAY.date(), at(10, 0), "daily loss stop")
    hub.alarm("data", "feed slow", 2, book="paper")
    hub.ask("supervisor", "risk", "lift", {})
    assert system.ledger.is_halted("paper", Part.INTRADAY, MONDAY.date())
    assert not system.ledger.is_halted("paper", Part.SWING, MONDAY.date())


def test_kill_goes_to_risk(system):
    from axon.telegram_cmds import TelegramCommands

    sent = []
    tc = TelegramCommands(system)
    tc.reply = lambda text, now: sent.append(text)
    assert tc.handle("/kill", at(10, 0), at(10, 0)) == "kill"
    assert system.ledger.kill_switch().get("active")
    assert any(m["recipient"] == "risk" and m["subject"] == "kill" for m in system.ledger.messages(kinds=["task"]))


# ------------------------------------------------------------------ paper equals LIVE
def test_paper_equals_live_is_the_default():
    assert {f.name: f.default for f in dataclasses.fields(Settings)}["paper_equals_live"] is True
    assert load_settings().paper_equals_live is True


def test_paper_runs_lives_money_stops_cost_test_tiers_and_no_auto_clear(system):
    eng = system.engine
    eng.s = dataclasses.replace(eng.s, paper_money_stops=False, top_pick_size=1.5, intraday_min_tier="B",
                                intraday=dataclasses.replace(eng.s.intraday, cost_test=False))
    eng.risk.s = eng.s
    assert eng.risk.money_stops_apply("paper")
    from axon.models import Mode

    assert eng.top_pick_multiplier(Mode.PAPER, Part.INTRADAY, at(10, 20)) == 1.0
    system.ledger.save_adtv("AAA-EQ", MONDAY.date(), 8e7)  # tier B
    assert "AAA-EQ" in {i.symbol for i in eng.candidates(Part.INTRADAY)}, "owner's tier B exception (1 Jan 2027)"
    eng.s = dataclasses.replace(eng.s, paper_tier_b=False)
    assert "AAA-EQ" not in {i.symbol for i in eng.candidates(Part.INTRADAY)}


def test_tier_b_exception_is_a_note_not_a_level_2_alarm(system):
    from axon.parity import differences, exceptions

    assert differences(system.settings) == []
    assert any("tier B" in x for x in exceptions(system.settings))
    assert exceptions(dataclasses.replace(system.settings, paper_tier_b=False)) == []
    posts = []
    system.agents.post = lambda sender, kind, subject="", *a, **k: posts.append(subject)
    sched = _sched(system, at(8, 30))
    assert sched._parity_check(at(8, 30)) == []
    assert any("owner's choice" in p and "tier B" in p for p in posts)
    for part in (Part.INTRADAY, Part.SWING, Part.CORE):
        assert not system.ledger.is_halted("paper", part, MONDAY.date())


def test_parity_lists_no_difference_by_default_and_names_each_one_when_switched_off(system):
    from axon.parity import differences

    assert differences(system.settings) == []
    s = dataclasses.replace(system.settings, paper_equals_live=False, paper_money_stops=False, top_pick_size=1.5,
                            intraday_min_tier="B", paper_alarm_auto_clear=True,
                            intraday=dataclasses.replace(system.settings.intraday, cost_test=False))
    got = " ".join(differences(s))
    for word in ("money limits", "cost test", "tier B", "auto-clear", "top picks"):
        assert word in got, word


# ------------------------------------------------------------------ the Data agent's alarms
def test_store_alarm_names_the_stranded_download(tmp_path):
    store = tmp_path / "daily_all.sqlite3"
    assert da.store_alarm(True, None, store) is None
    (tmp_path / "daily_all.new.sqlite3").write_text("x")
    level, part, text = da.store_alarm(False, MONDAY.date() - timedelta(days=3), store)
    assert level == 2 and part is Part.SWING and "daily_all.new.sqlite3" in text


def test_data_ready_alarm_is_level_3_after_0910():
    assert da.data_ready_alarm(False, at(9, 9)) is None
    assert da.data_ready_alarm(True, at(9, 30)) is None
    assert da.data_ready_alarm(False, at(9, 10))[0] == 3


def test_stale_prices_lag_bars_and_audit():
    assert da.stale_price_alarm(at(10, 0), at(10, 0).replace(second=59)) is None
    assert da.stale_price_alarm(at(10, 0), at(10, 1).replace(second=30))[0] == 2
    assert da.stale_price_alarm(None, at(10, 0)) is None
    assert da.bars_alarm({"complete_from": ""}, at(9, 59)) is None
    assert da.bars_alarm({"complete_from": ""}, at(10, 0))[0] == 1
    assert da.bars_alarm({"complete_from": "09:15"}, at(11, 0)) is None
    assert da.lag_alarm({"prices": 100, "p99_s": 0.7, "over_5s_pct": 0.0}) is None
    assert da.lag_alarm({"prices": 100, "p99_s": 6.0, "over_5s_pct": 0.0})[0] == 1
    assert da.lag_alarm({"prices": 100, "p99_s": 1.0, "over_5s_pct": 2.0})[0] == 1
    assert da.audit_alarm({"bars": 50, "close_diff_pct": 0.05}) is None
    assert da.audit_alarm({"bars": 50, "close_diff_pct": 0.2})[0] == 1


def test_no_data_ready_at_0910_stops_every_part(system):
    from axon.scheduler import Scheduler

    sched = Scheduler(system, clock=lambda: at(9, 10))
    system.agents.clock = lambda: at(9, 10)
    assert "data ready" in sched._ready_check(at(9, 10))
    for part in Part:
        assert system.ledger.is_halted("paper", part, MONDAY.date())


def test_data_ready_on_the_board_means_no_alarm(system):
    from axon.scheduler import Scheduler

    sched = Scheduler(system, clock=lambda: at(9, 10))
    system.agents.clock = lambda: at(9, 6)
    system.agents.post("data", "data.ready", "data ready", {})
    assert sched._ready_check(at(9, 10)) is None


# ------------------------------------------------------------------ release gate at the start, parity
def _sched(system, t):
    from axon.scheduler import Scheduler

    system.agents.clock = lambda: t
    return Scheduler(system, clock=lambda: t)


def test_a_failing_gate_at_the_start_is_level_3(system, monkeypatch):
    monkeypatch.setattr(release_gate, "fingerprint", lambda *a: release_gate.LOADED)
    system.settings = system.engine.s = dataclasses.replace(system.settings, release_gate=True)
    sched = _sched(system, at(8, 30))
    sched.gate_runner = lambda: (False, "1 failed")
    assert "FAILED" in sched._morning_gate(at(8, 30))
    for part in Part:
        assert system.ledger.is_halted("paper", part, MONDAY.date())


def test_a_passing_gate_at_the_start_is_recorded_and_runs_once(system, monkeypatch):
    monkeypatch.setattr(release_gate, "fingerprint", lambda *a: release_gate.LOADED)
    system.settings = system.engine.s = dataclasses.replace(system.settings, release_gate=True)
    sched = _sched(system, at(8, 30))
    runs = []
    sched.gate_runner = lambda: (runs.append(1) or True, "all passed")
    assert "passed" in sched._morning_gate(at(8, 30))
    assert sched._morning_gate(at(8, 31)).endswith("passed") and len(runs) == 1
    assert not system.ledger.is_halted("paper", Part.CORE, MONDAY.date())


def test_code_changed_since_the_start_is_level_3(system, monkeypatch):
    monkeypatch.setattr(release_gate, "fingerprint", lambda *a: "something-else")
    system.settings = system.engine.s = dataclasses.replace(system.settings, release_gate=True)
    sched = _sched(system, at(8, 30))
    assert "restart Axon" in sched._morning_gate(at(8, 30))
    assert system.ledger.is_halted("paper", Part.CORE, MONDAY.date())


def test_parity_difference_is_a_level_2_alarm(system):
    system.settings = dataclasses.replace(system.settings, paper_equals_live=False, top_pick_size=1.5)
    sched = _sched(system, at(8, 30))
    assert sched._parity_check(at(8, 30))
    assert system.ledger.is_halted("paper", Part.SWING, MONDAY.date())
    assert not system.ledger.is_halted("paper", Part.CORE, MONDAY.date())


# ------------------------------------------------------------------ proposals and decisions
def test_past_decisions_and_open_proposals_are_seeded_once(system):
    from axon.proposals import decided, open_proposals, seed

    assert len(open_proposals(system.ledger)) == 1   # seeded when the agents were installed
    assert len(decided(system.ledger)) == 7
    assert seed(system.ledger, at(9, 0)) == 0


def _tc(system, pin_hash=""):
    from axon.telegram_cmds import TelegramCommands

    system.settings = dataclasses.replace(system.settings, approval_pin_hash=pin_hash)
    tc = TelegramCommands(system)
    sent = []
    tc.reply = lambda text, now: sent.append(text)
    return tc, sent


def test_approve_needs_the_pin(system):
    from werkzeug.security import generate_password_hash

    from axon.proposals import open_proposals

    pid = open_proposals(system.ledger)[0]["id"]
    tc, sent = _tc(system)
    assert tc.handle(f"/approve {pid} 1234", at(10, 0), at(10, 0)) == "approve-nopin"
    tc, sent = _tc(system, generate_password_hash("1234"))
    assert tc.handle(f"/approve {pid} 9999", at(10, 0), at(10, 0)) == "approve-badpin"
    assert tc.handle(f"/approve {pid} 1234", at(10, 0), at(10, 0)) == "approve"
    assert "Nothing changes by itself" in sent[-1]
    assert pid not in {m["id"] for m in open_proposals(system.ledger)}
    assert tc.handle(f"/approve {pid} 1234", at(10, 1), at(10, 1)) == "approve"
    assert "already decided" in sent[-1]


def test_reject_and_list(system):
    from axon.proposals import open_proposals

    tc, sent = _tc(system)
    assert tc.handle("/proposals", at(10, 0), at(10, 0)) == "proposals" and "#" in sent[-1]
    pid = open_proposals(system.ledger)[-1]["id"]
    assert tc.handle(f"/reject {pid}", at(10, 0), at(10, 0)) == "reject"
    assert len(open_proposals(system.ledger)) == 0


# ------------------------------------------------------------------ phase 2: answer times, expiry, logout
def test_answer_time_is_2_s_and_one_miss_is_level_1():
    from axon import agents

    assert agents.CHECK_TIMEOUT == 2.0 and agents.APPROVAL_TTL == 5.0


def test_an_old_approval_is_checked_again(system, monkeypatch):
    from axon import agents

    gate = system.engine.gate
    calls = []
    real = system.agents.ask

    def ask(sender, name, task, payload=None, **kw):
        if task == "check_order":
            calls.append(name)
        return real(sender, name, task, payload, **kw)

    monkeypatch.setattr(system.agents, "ask", ask)
    t = {"v": 100.0}
    monkeypatch.setattr(agents.time, "monotonic", lambda: t["v"])
    real_compliance = system.agents.agents["compliance"].handlers["check_order"]

    def slow_compliance(p):
        t["v"] += 6.0  # compliance took 6 s: Risk's approval has expired
        return real_compliance(p)

    system.agents.agents["compliance"].handlers["check_order"] = slow_compliance
    p = {"side": "BUY", "quantity": 1, "price": 100.0, "book": "paper", "part": "swing", "symbol": "AAA-EQ",
         "ts": at(10, 0).isoformat(), "mode": "paper"}
    gate.check(p)
    assert calls == ["risk", "compliance", "risk"]


def test_nightly_audit_checks_the_logout(system):
    from axon.agents import Compliance

    c = Compliance(system.engine)
    led = system.ledger
    led.post_message(at(10, 0) - timedelta(days=3), "supervisor", "task", "cycle", {}, "trading")
    assert c.logout_check(MONDAY.date()) is not None
    led.post_message(at(15, 50) - timedelta(days=3), "trading", "done", "logout", {}, "supervisor")
    assert c.logout_check(MONDAY.date()) is None


# ------------------------------------------------------------------ goal scorecard and manual-data reminders
def test_goal_scorecard_uses_value_per_unit_so_deposits_are_not_gains(system):
    from axon.analytics_why import daily_returns, goal_section

    led = system.ledger
    for d, npu in (("2026-11-20", 100.0), ("2026-11-23", 101.0)):
        led._q  # the table is written directly here
        with led.tx() as conn:
            conn.execute("INSERT INTO nav_history(ts, book, nav, units, nav_per_unit, drawdown_pct) VALUES (?,?,?,?,?,?)",
                         (f"{d}T15:30:00+05:30", "paper", npu * 1000 * (10 if d.endswith("23") else 1), 1000, npu, 0.0))
    rets = daily_returns(led, "paper", MONDAY.date())
    assert rets == [("2026-11-23", pytest.approx(1.0))]
    text = "\n".join(goal_section(led, MONDAY.date()))
    assert "+1.00%" in text and "too early" in text


def test_manual_data_reminders(tmp_path):
    import os
    import time as _t

    f = tmp_path / "fundamentals.csv"
    f.write_text("x")
    today = MONDAY.date()
    assert da.manual_data_alarm(today, f, today + timedelta(days=90)) is None
    old = _t.time() - 200 * 86400
    os.utime(f, (old, old))
    level, _, text = da.manual_data_alarm(today, f, today + timedelta(days=10))
    assert level == 1 and "fundamentals.csv" in text and "event calendar ends" in text
