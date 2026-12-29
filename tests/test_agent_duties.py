"""The agents' remaining duties from base scope section 10: the release gate (Supervisor), outside
data (Data), backtest expectations (Research), any alarm halts and /clear (Risk), family accounts
and kept records (Compliance), reconciliation and the weekly report (Analytics), the strategy
register and the weekly review (Learning), and the optional AI reviewer (Peer review)."""

from __future__ import annotations

import csv
import dataclasses
import gzip
import json
from datetime import date, timedelta

import pytest

from axon import release_gate as rg
from axon.models import Instrument, Mode, Part, Quote
from tests.conftest import MONDAY, at

INST = Instrument("AAA-EQ", "1", "NSE")


def _buy(system, qty=10, price=100.0, part=Part.SWING, mode=Mode.PAPER, now=None):
    now = now or at(10, 30)
    return system.engine._place_buy(part, mode, INST, qty, price, Quote(INST.symbol, price, now), now,
                                    stop=price * 0.95, target=None, reason="test buy")


def _live(system, **settings):
    system.ledger.record_cash_flow("live", "deposit", 1_000_000, MONDAY.replace(hour=8))
    system.engine.s = dataclasses.replace(system.engine.s, **settings)


# ---------------------------------------------------------------------- Supervisor: release gate
def test_live_orders_need_a_passing_test_run_of_the_running_code(system):
    _live(system, release_gate=True)
    assert "release gate" in _buy(system, mode=Mode.LIVE) and system.live.calls == []
    system.ledger.record_gate(rg.LOADED, at(9, 0), False, "1 failed")
    assert "release gate" in _buy(system, mode=Mode.LIVE)
    system.ledger.record_gate(rg.LOADED, at(9, 5), True, "330 passed")
    assert _buy(system, mode=Mode.LIVE).startswith("BUY") and len(system.live.calls) == 1
    assert "skip" not in _buy(system, mode=Mode.PAPER), "paper never waits for the gate"


def test_the_supervisor_runs_the_tests_only_when_the_code_changed(system):
    from axon.scheduler import Scheduler

    system.settings = dataclasses.replace(system.settings, release_gate=True)
    sched = Scheduler(system, clock=lambda: at(15, 40))
    runs = []
    sched.gate_runner = lambda: (runs.append(1) or (True, "330 passed (280 s)"))
    first = system.agents.ask("supervisor", "supervisor", "release_gate", {"now": at(15, 40)})
    assert "passed" in first and len(runs) == 1 and system.ledger.gate_passed(rg.fingerprint())
    again = system.agents.ask("supervisor", "supervisor", "release_gate", {"now": at(15, 41)})
    assert "unchanged" in again and len(runs) == 1
    assert rg.fingerprint() == rg.LOADED, "the files on disk are the code this test process loaded"


def test_a_failing_gate_is_reported_but_does_not_halt_paper(system):
    from axon.scheduler import Scheduler

    system.settings = dataclasses.replace(system.settings, release_gate=True)
    sched = Scheduler(system, clock=lambda: at(15, 40))
    sched.gate_runner = lambda: (False, "1 failed; FAILED tests/test_x.py::test_y")
    line = system.agents.ask("supervisor", "supervisor", "release_gate", {"now": at(15, 40)})
    assert "FAILED" in line
    assert not system.ledger.is_halted("paper", Part.INTRADAY, MONDAY.date()), "a 'note' alarm does not halt"
    assert any("release gate" in m for m in system.sent)


# ---------------------------------------------------------------------- Compliance
def test_live_orders_only_from_a_family_account(system, monkeypatch):
    _live(system, family_client_ids=frozenset())
    assert "no family accounts set" in _buy(system, mode=Mode.LIVE)
    _live(system, family_client_ids=frozenset({"OTHER9"}))
    assert "not on the family list" in _buy(system, mode=Mode.LIVE)
    _live(system, family_client_ids=frozenset({"TEST1"}))
    assert _buy(system, mode=Mode.LIVE).startswith("BUY")


def test_records_are_kept_and_earlier_order_days_are_rebuilt(system, tmp_path):
    earlier = MONDAY - timedelta(days=7)
    system.ledger.record_order(ts=earlier.replace(hour=10), book="paper", part=Part.SWING, symbol="OLD-EQ",
                               side="BUY", quantity=5, order_type="MARKET", reference_price=50.0, status="FILLED",
                               fill_price=50.0, filled_quantity=5)
    system.agents.clock = lambda: at(10, 30)
    _buy(system)
    log = tmp_path / "axon-run.log"
    log.write_text("a log line\n", encoding="utf-8")
    from axon.agents import Compliance

    out = Compliance(system.engine).keep_records(at(15, 40), log)
    with gzip.open(out["file"], "rt", encoding="utf-8") as f:
        rows = [json.loads(x) for x in f]
    kinds = {r["type"] for r in rows}
    assert {"order", "message"} <= kinds and any(r.get("kind") == "risk.verdict" for r in rows)
    assert out["log"] and out["backfilled"] == [earlier.date().isoformat()]
    assert (system.settings.records_dir / f"{earlier.year}" / f"{earlier.date().isoformat()}.jsonl.gz").exists()
    assert Compliance(system.engine).keep_records(at(15, 45))["backfilled"] == [], "nothing left to rebuild"


# ---------------------------------------------------------------------- Risk: any alarm halts, /clear
def test_any_warning_alarm_halts_new_entries_in_every_active_book(system):
    system.ledger.set_mode(Part.SWING, Mode.PAPER, at(8, 0), "test")
    system.agents.clock = lambda: at(10, 0)
    system.agents.alarm("data", "data bad: no liquidity figures", "warn")
    for part in (Part.SWING, Part.INTRADAY):
        assert system.ledger.is_halted("paper", part, MONDAY.date())
    assert any("New entries halted" in m and "/clear" in m for m in system.sent)
    assert "skip" in _buy(system) or "halt" in _buy(system).lower()


def test_a_note_does_not_halt(system):
    system.agents.clock = lambda: at(10, 0)
    system.agents.alarm("supervisor", "for information", "note")
    assert not system.ledger.is_halted("paper", Part.INTRADAY, MONDAY.date())


def test_clear_needs_risks_all_clear_then_your_confirmation(system, monkeypatch):
    from tests.test_telegram_cmds import CHAT, FakeTelegram

    from axon.telegram_cmds import TelegramCommands

    system.settings = dataclasses.replace(system.settings, telegram_token="1:abc", telegram_chat_id=CHAT)
    fake = FakeTelegram()
    cmds = TelegramCommands(system, get=fake.get)
    clock = {"now": at(10, 0)}
    system.agents.clock = lambda: clock["now"]
    system.agents.alarm("data", "data bad", "warn")
    system.ledger.halt_part_for_day("paper", Part.SWING, MONDAY.date(), at(10, 0), "daily profit target reached")
    fake.send("/clear", at(10, 2))
    clock["now"] = at(10, 2)
    assert cmds.poll(at(10, 2)) == ["clear-refused"], "an alarm 2 minutes ago: no all-clear"
    clock["now"] = at(10, 20)
    fake.send("/clear", at(10, 20))
    assert cmds.poll(at(10, 20)) == ["clear-asked"]
    fake.send("CLEAR", at(10, 22))
    assert cmds.poll(at(10, 22)) == ["clear"]
    assert not system.ledger.is_halted("paper", Part.INTRADAY, MONDAY.date())
    assert system.ledger.is_halted("paper", Part.SWING, MONDAY.date()), "the profit lock's halt stays"


# ---------------------------------------------------------------------- Data: outside data
class FakeNse:
    def __init__(self, fail_filings=False):
        self.fail_filings = fail_filings

    def get(self, path, **params):
        if path == "/api/fiidiiTradeReact":
            return [{"buyValue": "21,493.93", "category": "DII", "date": "21-Dec-2026", "netValue": "7654.64",
                     "sellValue": "13839.29"},
                    {"buyValue": "13769.35", "category": "FII/FPI", "date": "21-Dec-2026", "netValue": "-9429.67",
                     "sellValue": "23199.02"}]
        if path == "/api/event-calendar":
            return [{"symbol": "AAA", "purpose": "Financial Results/Dividend", "date": "14-Jan-2027"},
                    {"symbol": "BBB", "purpose": "Fund Raising", "date": "15-Jan-2027"},
                    {"symbol": "CCC", "purpose": "Financial Results", "date": "not a date"}]
        if self.fail_filings:
            raise ConnectionError("NSE down")
        return [{"an_dt": "22-Dec-2026 16:40:23", "symbol": "AAA", "desc": "Acquisition",
                 "attchmntText": "AAA Ltd has informed about acquisition of XYZ for Rs. 1,250 crore on 15-01-2027",
                 "attchmntFile": "https://nsearchives.nseindia.in/x.pdf"},
                {"an_dt": "22-Dec-2026 12:00:00", "symbol": "NOTOURS", "desc": "Dividend", "attchmntText": "x"}]


def test_outside_data_keeps_flows_and_the_facts_of_our_stocks_filings(tmp_path):
    from axon.nse_feeds import collect

    out = collect(date(2026, 12, 22), ["AAA-EQ", "BBB-EQ"], tmp_path, client_factory=FakeNse)
    assert out["flows"] == "FII/DII 2026-12-21: DII net +7,655 cr, FII net -9,430 cr" and out["flows_new"] == 2
    assert out["filings_all"] == 2 and out["filings"] == 1
    with open(out["filings_file"], newline="", encoding="utf-8") as f:
        row = next(csv.DictReader(f))
    assert row["symbol"] == "AAA" and row["type"] == "acquisition or merger" and row["amounts_cr"] == "1250"
    assert row["dates"] == "15-01-2027"
    assert collect(date(2026, 12, 22), ["AAA-EQ"], tmp_path, client_factory=FakeNse)["flows_new"] == 0


def test_the_data_agent_hands_outside_data_to_research(system):
    from axon.scheduler import Scheduler

    system.settings = dataclasses.replace(system.settings, nse_feeds=True)
    sched = Scheduler(system, clock=lambda: at(15, 40))
    sched.nse_client = lambda: FakeNse(fail_filings=True)
    system.agents.clock = lambda: at(15, 40)
    system.agents.ask("supervisor", "data", "outside_data", {"now": at(15, 40)})
    msgs = system.ledger.messages(agent="data", limit=20)
    assert any(m["kind"] == "data.ready" and m["recipient"] == "research" and "FII" in m["subject"] for m in msgs)
    assert any(m["kind"] == "data.bad" and "NSE down" in m["subject"] for m in msgs)


def test_one_outside_feed_failing_does_not_stop_the_other(tmp_path):
    from axon.nse_feeds import collect

    out = collect(date(2026, 12, 22), ["AAA-EQ"], tmp_path, client_factory=lambda: FakeNse(fail_filings=True))
    assert "flows" in out and "NSE down" in out["filings_error"]


# ---------------------------------------------------------------------- Research: expectations
def test_expectations_replay_the_live_vwap_rule_on_stored_bars():
    from axon.config import load_settings
    from axon.expectations import intraday
    from axon.models import Candle

    class Store:
        def days(self, sym, start, end):
            out, d = {}, date(2026, 10, 1)
            while d <= end:
                if d.weekday() < 5:
                    t0 = MONDAY.replace(year=d.year, month=d.month, day=d.day, hour=9, minute=15)
                    bars, p = [], 100.0
                    for i in range(75):  # a steady climb above VWAP
                        bars.append(Candle(t0 + timedelta(minutes=5 * i), p, p + 0.4, p - 0.1, p + 0.3, 50_000))
                        p += 0.3
                    out[d] = bars
                d += timedelta(days=1)
            return out

    res = intraday(Store(), load_settings(), [INST], date(2026, 12, 22), days=30)
    assert res["trades"] > 0 and res["avg_net_pct"] is not None and res["universe"] == 1
    assert res["rule"].startswith("VWAP momentum")


# ---------------------------------------------------------------------- Analytics
def test_reconciliation_matches_live_fills_with_the_broker_trade_book(system):
    _live(system)
    _buy(system, mode=Mode.LIVE)
    from axon.reconcile import reconcile

    o = system.ledger.orders(book="live")[-1]
    good = [{"order_id": o["broker_order_id"], "symbol": "AAA-EQ", "side": "BUY", "quantity": o["filled_quantity"],
             "price": o["fill_price"]}]
    assert reconcile(system.ledger, MONDAY.date(), lambda: good)["problems"] == []
    bad = [dict(good[0], quantity=o["filled_quantity"] - 1), {"order_id": "X9", "symbol": "ZZZ-EQ", "side": "SELL",
                                                              "quantity": 3, "price": 10.0}]
    problems = reconcile(system.ledger, MONDAY.date(), lambda: bad)["problems"]
    assert any("broker filled" in p for p in problems) and any("not in the ledger" in p for p in problems)
    assert reconcile(system.ledger, MONDAY.date(), None)["problems"] == ["no broker session: LIVE fills not reconciled"]


def test_paper_only_days_have_nothing_to_reconcile(system):
    from axon.reconcile import reconcile

    _buy(system)
    assert "paper has no broker fills" in reconcile(system.ledger, MONDAY.date(), None)["note"]


def test_the_weekly_report_runs_on_the_last_trading_day_of_the_week(system):
    from axon.reconcile import is_last_trading_day_of_week, write_weekly

    friday = MONDAY.date() + timedelta(days=4)
    assert is_last_trading_day_of_week(friday, system.calendar)
    assert not is_last_trading_day_of_week(MONDAY.date(), system.calendar)
    path = write_weekly(system.ledger, friday, system.calendar, system.settings.reports_dir)
    assert path.name.startswith("weekly_") and "trading days" in path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------- Learning
def test_the_register_is_seeded_once_and_only_you_change_a_stage(system):
    from axon.learning_review import set_stage

    names = {s["name"]: s for s in system.ledger.strategies()}
    assert names["opening-range breakout"]["stage"] == "rejected"
    assert names["intraday VWAP momentum"]["stage"] == "paper", "the paper part takes its stage from the modes"
    row = set_stage(system.ledger, "swing trend", "live-eligible", at(16, 0), "passed 60 trades")
    assert row["stage"] == "live-eligible"
    assert system.ledger.strategy_history("swing trend")[-1]["by"] == "owner"
    with pytest.raises(ValueError):
        set_stage(system.ledger, "swing trend", "moon", at(16, 0))
    with pytest.raises(ValueError):
        set_stage(system.ledger, "a new idea", "idea", at(16, 0))
    from axon.learning_review import seed

    assert seed(system.ledger, at(16, 0)) == 0, "seeded once"


def test_a_losing_week_gets_a_review_against_the_backtest(system):
    from axon.learning_review import compare, maybe_review

    friday = MONDAY.date() + timedelta(days=4)
    assert maybe_review(system.ledger, system.settings, system.calendar, friday) is None, "no trades, no loss"
    system.data.set_climb("AAA-EQ")
    system.engine.run_cycle(at(10, 20))
    pos = system.ledger.open_positions("paper")[0]
    system.data.price_override["AAA-EQ"] = pos.stop - 5
    system.engine.run_cycle(at(10, 25))
    path = maybe_review(system.ledger, system.settings, system.calendar, MONDAY.date(),
                        {"intraday": {"avg_net_pct": -0.15, "profit_factor": 0.44, "period": "x"}})
    text = path.read_text(encoding="utf-8")
    assert "lost" in text and "Proposals for your decision" in text and "its own backtest loses" in text
    rows = compare({"intraday": {"trades": 40, "net_pct": -1.0, "profit_factor": 0.3, "passed": False, "reason": ""}},
                   {"intraday": {"avg_net_pct": -0.15, "profit_factor": 0.44}})
    assert rows[0]["reading"].startswith("doing worse")


# ---------------------------------------------------------------------- Peer review: AI reviewer
class FakeClient:
    def __init__(self, stop="end_turn"):
        self.stop, self.calls = stop, []
        self.beta = self
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)

        class B:
            type = "text"
            text = "## Peer analyst\nNothing confirmed [bought vs universe].\n## Skeptical reviewer\nToo few days."

        class U:
            input_tokens, output_tokens = 1200, 90

        class R:
            content = [B()]
            stop_reason = self.stop
            model = "claude-opus-5-5"
            usage = U()
            _request_id = "req_1"

        return R()


def test_the_ai_reviewer_reads_only_the_report_and_records_its_inputs(tmp_path, monkeypatch):
    pytest.importorskip("anthropic")
    from axon import ai_reviewer

    monkeypatch.delenv("AXON_AI_REVIEWER", raising=False)
    assert not ai_reviewer.enabled(), "off unless switched on"
    assert ai_reviewer.run(tmp_path, "paper", at(15, 40), FakeClient()) == {"skipped": "no across-days report yet"}
    (tmp_path / "peer_review_aggregate_paper.md").write_text("# Peer review across days\n| bought vs universe |",
                                                            encoding="utf-8")
    client = FakeClient()
    out = ai_reviewer.run(tmp_path, "paper", at(15, 40), client)
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5" and call["fallbacks"] == "default"
    assert call["messages"][0]["content"].startswith("# Peer review across days")
    assert "Do not recommend buying or selling" in call["system"]
    text = open(out["file"], encoding="utf-8").read()
    assert "Advisory only" in text and out["input_sha256"] in text and "req_1" in text
    assert "declined" in ai_reviewer.run(tmp_path, "paper", at(15, 40), FakeClient("refusal"))["error"]


def test_release_gate_tests_never_see_the_apps_settings(monkeypatch, tmp_path):
    """23-24 Dec 2026: the app's .env settings reached the gate's tests and 46-47 of them failed."""
    import subprocess

    from axon import release_gate

    monkeypatch.setenv("AXON_CAPITAL_SPLIT", "0/100/100")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "secret")
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw["env"])
        return subprocess.CompletedProcess(cmd, 0, stdout="1 passed\n", stderr="")

    monkeypatch.setattr(release_gate.subprocess, "run", fake_run)
    assert release_gate.run_tests(tmp_path)[0]
    assert "AXON_CAPITAL_SPLIT" not in seen and "TELEGRAM_BOT_TOKEN" not in seen
    assert seen["AXON_ENV_FILE"].endswith("no-such.env") and "PATH" in {k.upper() for k in seen}


def test_owner_is_told_when_the_live_feed_stays_down_and_when_it_is_back(system):
    from datetime import timedelta

    from axon.scheduler import FEED_DOWN_ALERT_MIN, Scheduler
    sched = Scheduler(system, clock=lambda: at(10, 0))
    down = {"up": False, "reconnects": 7, "error": "refused"}
    sched._feed_alert(at(10, 0), down)
    sched._feed_alert(at(10, 5), down)
    assert not any("feed down" in m for m in system.sent), "a short drop is not worth a message"
    sched._feed_alert(at(10, 0) + timedelta(minutes=FEED_DOWN_ALERT_MIN), down)
    sched._feed_alert(at(10, 15), down)
    assert sum("Live price feed down since 10:00" in m for m in system.sent) == 1
    sched._feed_alert(at(10, 20), {"up": True})
    assert any("Live price feed back at 10:20 after 20 min down" in m for m in system.sent)


def test_results_dates_come_from_nses_event_calendar_and_gate_entries(tmp_path):
    """Backlog 8: events.csv had no results rows; NSE's results page is empty since Mar 2025."""
    from axon.clock import TradingCalendar
    from axon.config import DATA_DIR
    from axon.events import EventCalendar
    from axon.nse_feeds import RESULTS_CALENDAR, collect

    out = collect(date(2026, 12, 24), ["AAA-EQ"], tmp_path, client_factory=FakeNse)
    assert out["results_dates"] == 1 and out["results_new"] == 1
    assert collect(date(2026, 12, 28), ["AAA-EQ"], tmp_path, client_factory=FakeNse)["results_new"] == 0
    hand = tmp_path / "events.csv"
    hand.write_text("date,kind,symbol,name\n2027-02-01,market,,Union Budget\n")
    events = EventCalendar.from_files(hand, tmp_path / RESULTS_CALENDAR)
    cal = TradingCalendar.from_file(DATA_DIR / "nse_holidays.csv")
    assert events.block_reason(Part.INTRADAY, "AAA-EQ", date(2027, 1, 14), cal, 2)
    assert events.block_reason(Part.INTRADAY, "BBB-EQ", date(2027, 1, 15), cal, 2) is None, "fund raising is not results"
    assert len(events.events) == 2


def test_the_monitor_sees_axon_running_during_a_long_cycle(system):
    """29 Dec 2026: cycles of 3-24 min left the scheduler's 'alive' beat stale, and the monitor
    said "Axon is not running" while it was. A thread of its own now beats 'process'."""
    import threading
    from datetime import timedelta

    from axon.scheduler import Scheduler
    from axon.web import views

    now = at(13, 0)
    system.ledger.beat("alive", now - timedelta(minutes=5))  # the scheduler is inside a long cycle
    assert not views.engine(system.ledger, system.calendar, now)["running"]
    sched = Scheduler(system, clock=lambda: now)
    stop = sched._start_process_beat(every=0.01, clock=lambda: now)
    try:
        for _ in range(200):
            if system.ledger.last_beat("process") is not None:
                break
            threading.Event().wait(0.01)
    finally:
        stop.set()
    assert views.engine(system.ledger, system.calendar, now)["running"]
    assert views.last_alive(system.ledger) == now
