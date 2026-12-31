"""The agents (axon/agents.py): every order checked by Risk and Compliance, every job on
the message board, separate threads, health checks, the Compliance audit and the Agents page."""

from __future__ import annotations

import threading
import time

import pytest

from axon import agents as ag
from axon.models import Instrument, Mode, Part, Quote
from tests.conftest import MONDAY, at

INST = Instrument("AAA-EQ", "1", "NSE")


def _buy(system, qty=10, price=100.0, part=Part.SWING, mode=Mode.PAPER, now=None):
    now = now or at(10, 30)
    return system.engine._place_buy(part, mode, INST, qty, price, Quote(INST.symbol, price, now), now,
                                    stop=price * 0.95, target=None, reason="test buy")


def _kinds(system, ref):
    return [m["kind"] for m in reversed(system.ledger.messages(ref=ref))]


def test_every_order_is_proposed_then_checked_by_risk_and_compliance(system):
    msg = _buy(system)
    assert msg.startswith("BUY 10 AAA-EQ")
    order = system.ledger.orders(book="paper")[-1]
    pid = order["proposal_id"]
    assert pid, "the order row points at its proposal on the board"
    assert _kinds(system, pid) == ["order.proposed", "risk.verdict", "compliance.verdict", "order.sent"]
    verdicts = {m["kind"]: m["body"]["decision"] for m in system.ledger.messages(ref=pid) if "verdict" in m["kind"]}
    assert verdicts == {"risk.verdict": "approve", "compliance.verdict": "approve"}


def test_risk_blocks_a_buy_on_its_own_check_even_when_trading_skipped_its_own(system):
    system.ledger.set_kill_switch(True, at(10, 0), "test")
    msg = _buy(system)  # _place_buy directly: Trading's own approve_entry was never asked
    assert "Risk blocked: kill switch is on" in msg
    assert system.ledger.orders(book="paper") == []


def test_a_sell_is_never_blocked_by_a_money_limit(system):
    _buy(system)
    system.ledger.set_kill_switch(True, at(10, 40), "test")
    p = system.ledger.open_positions("paper")[0]
    msg = system.engine._exit(p, "stop-loss hit", Quote(INST.symbol, 96.0, at(10, 45)), Mode.PAPER, at(10, 45))
    assert msg.startswith("SELL 10 AAA-EQ")


def test_risk_cuts_a_buy_to_the_size_cap(system):
    cap_pct = system.engine.rules_for(Part.SWING).capital_cap_pct
    nav = system.ledger.nav("paper")
    too_many = int(nav * cap_pct / 100 / 100.0) + 500
    msg = _buy(system, qty=too_many)
    order = system.ledger.orders(book="paper")[-1]
    assert order["quantity"] < too_many and order["quantity"] * 100.0 <= nav * cap_pct / 100 * 1.001
    risk = [m for m in system.ledger.messages(ref=order["proposal_id"]) if m["kind"] == "risk.verdict"][0]
    assert risk["body"]["decision"] == "reduce" and msg.startswith(f"BUY {order['quantity']} ")


def test_compliance_blocks_live_orders_without_a_static_ip_and_restricted_buys(system):
    import dataclasses

    system.ledger.record_cash_flow("live", "deposit", 1_000_000, MONDAY.replace(hour=8))
    system.engine.s = dataclasses.replace(system.engine.s, static_ip="")
    assert "Compliance blocked: LIVE order without a static IP" in _buy(system, mode=Mode.LIVE)
    assert system.live.calls == []
    system.engine.s = dataclasses.replace(system.engine.s, static_ip="203.0.113.10",
                                          restricted_symbols=frozenset({"AAA-EQ"}))
    assert "Compliance blocked: on the restricted list" in _buy(system)


def test_the_compliance_audit_finds_an_order_that_skipped_the_checks(system):
    _buy(system)
    system.ledger.record_order(ts=at(11, 0), book="paper", part=Part.SWING, symbol="BBB-EQ", side="BUY", quantity=5,
                               order_type="MARKET", reference_price=50.0, status="FILLED", fill_price=50.0,
                               filled_quantity=5)
    system.agents.clock = lambda: at(15, 35)
    audit = system.agents.ask("supervisor", "compliance", "audit", {})
    assert audit["orders"] == 2
    assert len(audit["findings"]) == 1 and "BBB-EQ" in audit["findings"][0] and "no proposal" in audit["findings"][0]


def test_the_audit_skips_orders_placed_before_the_agents_started(system):
    # the day the agents were installed: the morning's orders came from a program without agents
    system.ledger.record_order(ts=at(9, 56), book="paper", part=Part.SWING, symbol="OLD-EQ", side="BUY", quantity=5,
                               order_type="MARKET", reference_price=50.0, status="FILLED", fill_price=50.0,
                               filled_quantity=5)
    system.ledger.post_message(at(10, 0), "supervisor", "info", "agents started", {})
    _buy(system)
    system.agents.clock = lambda: at(15, 35)
    audit = system.agents.ask("supervisor", "compliance", "audit", {})
    assert audit["orders"] == 1 and audit["before_agents"] == 1 and audit["findings"] == []


def test_a_halt_alarm_makes_risk_stop_new_entries_for_the_day(system):
    system.agents.clock = lambda: at(10, 0)
    system.agents.alarm("data", "prices look wrong", "warn", part=Part.INTRADAY, book="paper")  # level 2: that part only
    assert system.ledger.is_halted("paper", Part.INTRADAY, MONDAY.date())
    assert not system.ledger.is_halted("paper", Part.SWING, MONDAY.date())
    assert any(m["kind"] == "alarm" for m in system.ledger.messages())
    assert any("prices look wrong" in s for s in system.sent), "the alarm reaches you too"


def test_threaded_agents_run_jobs_on_their_own_threads_and_are_restarted(system):
    hub = system.agents
    seen = {}
    hub.register("research", whoami=lambda p: threading.current_thread().name)
    hub.register("data", crash=lambda p: (_ for _ in ()).throw(RuntimeError("boom")))
    hub.start()
    try:
        assert hub.ask("supervisor", "research", "whoami") == "axon-agent-research"
        with pytest.raises(RuntimeError, match="boom"):
            hub.ask("supervisor", "data", "crash")
        assert hub.agents["data"].alive(), "a failed job does not kill the agent"
        assert hub.agents["data"].errors == 1
        # a worker that died is restarted by the Supervisor's health check
        hub.agents["learning"].thread = threading.Thread(target=lambda: None)
        hub.agents["learning"].thread.start()
        hub.agents["learning"].thread.join()
        notes = hub.watch(at(10, 0))
        assert any("Learning agent had stopped" in n for n in notes)
        assert hub.agents["learning"].alive() and hub.agents["learning"].restarts == 1
        seen["order"] = _buy(system)
    finally:
        hub.stop()
    assert seen["order"].startswith("BUY 10 AAA-EQ"), "orders are checked across threads too"


def test_a_buy_is_blocked_when_risk_does_not_answer(system, monkeypatch):
    monkeypatch.setattr(ag, "CHECK_TIMEOUT", 0.2)
    hub = system.agents
    real = hub.agents["risk"].handlers["check_order"]
    hub.register("risk", check_order=lambda p: (time.sleep(1.0), real(p))[1])
    hub.start()
    try:
        msg = _buy(system)
    finally:
        hub.stop()
    assert "Risk did not answer" in msg
    assert system.ledger.orders(book="paper") == []


def test_the_supervisor_hands_the_close_to_each_agent_in_order(system):
    from axon.scheduler import Scheduler

    sched = Scheduler(system, clock=lambda: at(15, 35))
    sched.post_close(at(15, 35))
    tasks = [(m["recipient"], m["subject"]) for m in reversed(system.ledger.messages(kinds=["task"]))]
    assert tasks == [("analytics", "benchmark"), ("analytics", "daily_report"), ("data", "bar_audit"),
                     ("peer_review", "daily"), ("peer_review", "aggregate"), ("data", "rebuild_universe"),
                     ("research", "verdicts"), ("data", "outside_data"),
                     ("compliance", "audit"), ("compliance", "keep_records"), ("compliance", "backup"),
                     ("analytics", "reconcile"),
                     ("data", "stop_feed"), ("trading", "logout"), ("analytics", "month_end")]


def test_a_trading_cycle_goes_through_the_trading_agent(system):
    from axon.scheduler import Scheduler

    system.data.set_climb("AAA-EQ")
    sched = Scheduler(system, clock=lambda: at(10, 30))
    sched.tick(at(10, 30))
    done = [m for m in system.ledger.messages(kinds=["done"]) if m["sender"] == "trading"]
    assert done and done[0]["subject"] == "cycle"


def test_the_agents_page_shows_who_is_doing_what(system):
    from axon.web import views

    _buy(system)
    system.ledger.beat("alive", at(10, 31))
    for a in system.agents.agents.values():
        a.beat(force=True)
    v = views.agents(system.ledger, at(10, 31))
    names = [c["name"] for c in v["cards"]]
    assert names == ag.NAMES
    risk = next(c for c in v["cards"] if c["name"] == "risk")
    assert ("orders approved", "1") in risk["counts"]
    assert v["trail"][0]["risk"] == "approve" and v["trail"][0]["compliance"] == "approve"
    assert v["trail"][0]["outcome"] == "FILLED"
    assert v["board"], "the message board has today's messages"


def test_a_whole_day_with_each_agent_on_its_own_thread(system):
    """`python -m axon run`: the agents' threads start, the day runs, the close is done by the
    agents, and the threads stop with the scheduler."""
    from datetime import timedelta

    from axon.scheduler import Scheduler

    system.data.set_climb("AAA-EQ")
    clock = {"t": at(10, 25)}
    system.agents.clock = lambda: clock["t"]
    sched = Scheduler(system, clock=lambda: clock["t"], sleep=lambda s: clock.__setitem__(
        "t", clock["t"] + timedelta(minutes=5)))
    sched.threaded_agents = True
    assert sched.run_day(poll_seconds=300) == "done"
    assert not system.agents.threaded and not any(a.alive() for a in system.agents.agents.values())
    done = {(m["sender"], m["subject"]) for m in system.ledger.messages(kinds=["done"], limit=5000)}
    assert ("trading", "cycle") in done and ("compliance", "audit") in done and ("analytics", "daily_report") in done
    orders = system.ledger.orders(book="paper")
    assert orders and all(o["proposal_id"] for o in orders), "every order went through Risk and Compliance"
    audit = [m for m in system.ledger.messages(kinds=["audit"])][0]
    assert audit["body"]["findings"] == []
