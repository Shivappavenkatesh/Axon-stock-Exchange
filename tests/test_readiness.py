"""Paper-run readiness: data throttling, .env loading, preflight, data files."""

from __future__ import annotations

import csv
from datetime import timedelta
from pathlib import Path

from axon.broker.base import DataRateLimiter
from tests.conftest import at

ROOT = Path(__file__).resolve().parents[1]


class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.slept = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s
        self.slept += s


def test_data_limiter_keeps_under_per_second_and_per_minute():
    clock = FakeClock()
    lim = DataRateLimiter(per_second=1.0, per_minute=35, clock=clock, sleep=clock.sleep)
    stamps = []
    for _ in range(200):
        lim.wait()
        stamps.append(clock.t)
    assert all(b - a >= 1.0 - 1e-9 for a, b in zip(stamps, stamps[1:]))
    for i, t in enumerate(stamps):
        assert sum(1 for x in stamps[i:] if x - t < 60) <= 35


def test_angel_candle_limits_match_what_angel_one_accepts():
    from axon.broker.angel_one import AngelOneClient

    c = AngelOneClient(api_key="k", client_id="c", pin="p", totp_secret="t")
    assert c.candle_rate.per_minute <= 35 and c.candle_rate.min_interval >= 1.0


def test_rate_limit_error_is_retried_once(monkeypatch):
    from axon.broker import angel_one

    monkeypatch.setattr(angel_one.time, "sleep", lambda s: None)
    c = angel_one.AngelOneClient(api_key="k", client_id="c", pin="p", totp_secret="t")
    calls = []

    def fn():
        calls.append(1)
        return {"status": False, "errorcode": "AB1021", "message": "Too many requests"} if len(calls) == 1 \
            else {"status": True, "data": []}

    assert c._call(c.candle_rate, fn)["status"] is True and len(calls) == 2


def test_env_file_loads_without_overriding(tmp_path, monkeypatch):
    from axon.__main__ import load_env_file

    env = tmp_path / ".env"
    env.write_text("# comment\nAXON_TEST_A=one\nAXON_TEST_B=\nAXON_TEST_C=\"three\"\nAXON_TEST_D=new\n")
    monkeypatch.delenv("AXON_TEST_A", raising=False)
    monkeypatch.delenv("AXON_TEST_C", raising=False)
    monkeypatch.setenv("AXON_TEST_D", "kept")
    load_env_file(env)
    import os

    assert os.environ["AXON_TEST_A"] == "one" and os.environ["AXON_TEST_C"] == "three"
    assert "AXON_TEST_B" not in os.environ and os.environ["AXON_TEST_D"] == "kept"


def test_preflight_offline_reports_missing_credentials(system, monkeypatch, capsys):
    from axon.preflight import run

    for k in ("ANGEL_ONE_API_KEY", "ANGEL_ONE_CLIENT_ID", "ANGEL_ONE_PIN", "ANGEL_ONE_TOTP_SECRET"):
        monkeypatch.delenv(k, raising=False)
    code = run(system, at(9, 0))
    out = capsys.readouterr().out
    assert code == 1 and "FAIL  Angel One credentials" in out and "NOT READY" in out
    assert "PASS  Core ETFs" in out and "PASS  Paper book" in out


def test_shipped_data_files_are_ready_for_paper():
    from axon.strategies.core import load_core_assets

    assets = load_core_assets(ROOT / "src/axon/data/core_assets.csv")
    assert assets.missing() == []
    rows = [r for r in csv.DictReader(line for line in open(ROOT / "src/axon/data/universe.csv", encoding="utf-8")
                                      if line.strip() and not line.startswith("#"))]
    assert len(rows) == 72 and all(r["token"] and r["sector"] for r in rows)
    assert len({r["symbol"] for r in rows}) == 72
    assert not {"ZOMATO-EQ", "ICICIPRULI-EQ"} & {r["symbol"] for r in rows}


# ------------------------------------------------------------------ setup commands
class _Resp:
    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


def test_set_env_values_replaces_and_appends(tmp_path):
    from axon.setup_cmds import set_env_values

    env = tmp_path / ".env"
    env.write_text("A=1\n# B=old\nC=3\n")
    set_env_values({"B": "2", "C": "9", "D": "4"}, env)
    assert env.read_text().splitlines() == ["A=1", "B=2", "C=9", "D=4"]


def test_setup_dashboard_stores_only_a_hash(tmp_path):
    from werkzeug.security import check_password_hash

    from axon.setup_cmds import setup_dashboard

    env = tmp_path / ".env"
    env.write_text("AXON_WEB_USERNAME=\nAXON_WEB_PASSWORD_HASH=\n")
    answers = iter(["correct horse battery", "correct horse battery"])
    assert setup_dashboard(ask=lambda p: "shiva", ask_secret=lambda p: next(answers), path=env) == 0
    text = env.read_text()
    assert "correct horse" not in text and "AXON_WEB_USERNAME=shiva" in text
    stored = [line.split("=", 1)[1] for line in text.splitlines() if line.startswith("AXON_WEB_PASSWORD_HASH=")][0]
    assert check_password_hash(stored, "correct horse battery")
    mismatch = iter(["correct horse battery", "something else entirely"])
    assert setup_dashboard(ask=lambda p: "x", ask_secret=lambda p: next(mismatch), path=env) == 1


def test_setup_telegram_finds_the_chat_and_sends_a_test(tmp_path):
    from axon.setup_cmds import setup_telegram

    env = tmp_path / ".env"
    env.write_text("TELEGRAM_BOT_TOKEN=\nTELEGRAM_CHAT_ID=\n")
    token = "123456:" + "A" * 35
    sent = []
    get = lambda url, timeout: _Resp({"ok": True, "result": [{"message": {"chat": {"id": 42, "type": "private"}}}]})
    post = lambda url, json, timeout: sent.append(json) or _Resp({"ok": True})
    assert setup_telegram(ask=lambda p: "", ask_secret=lambda p: token, path=env, get=get, post=post) == 0
    assert f"TELEGRAM_BOT_TOKEN={token}" in env.read_text() and "TELEGRAM_CHAT_ID=42" in env.read_text()
    assert sent[0]["chat_id"] == "42"
    empty = lambda url, timeout: _Resp({"ok": True, "result": []})
    assert setup_telegram(ask=lambda p: "", ask_secret=lambda p: token, path=env, get=empty, post=post) == 1
    assert setup_telegram(ask=lambda p: "", ask_secret=lambda p: "nonsense", path=env, get=get, post=post) == 1


def test_setup_angel_saves_only_after_a_working_login(tmp_path, monkeypatch):
    from axon.setup_cmds import setup_angel

    env = tmp_path / ".env"
    env.write_text("ANGEL_ONE_CLIENT_ID=X1\nANGEL_ONE_API_KEY=\nANGEL_ONE_PIN=\nANGEL_ONE_TOTP_SECRET=\n")
    monkeypatch.setenv("ANGEL_ONE_CLIENT_ID", "X1")
    good = ["apikey123", "1234", "jbsw y3dp ehpk 3pxp jbsw y3dp ehpk 3pxp"]

    def fail(values):
        raise RuntimeError(f"Invalid totp for key {values['ANGEL_ONE_API_KEY']}")

    answers = iter(good)
    assert setup_angel(ask_secret=lambda p: next(answers), path=env, login=fail) == 1
    assert "apikey123" not in env.read_text()
    answers = iter(["apikey123", "1234", "123456"])
    assert setup_angel(ask_secret=lambda p: next(answers), path=env, login=lambda v: None) == 1  # 6-digit code
    answers = iter(good)
    assert setup_angel(ask_secret=lambda p: next(answers), path=env, login=lambda v: None) == 0
    text = env.read_text()
    assert "ANGEL_ONE_API_KEY=apikey123" in text and "ANGEL_ONE_TOTP_SECRET=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP" in text


def test_setup_angel_keeps_values_already_saved(tmp_path, monkeypatch):
    from axon.setup_cmds import setup_angel

    env = tmp_path / ".env"
    env.write_text("ANGEL_ONE_CLIENT_ID=X1\nANGEL_ONE_API_KEY=saved-key\n")
    monkeypatch.setenv("ANGEL_ONE_CLIENT_ID", "X1")
    monkeypatch.setenv("ANGEL_ONE_API_KEY", "saved-key")
    answers = iter(["", "1234", "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"])
    seen = {}
    assert setup_angel(ask_secret=lambda p: next(answers), path=env, login=lambda v: seen.update(v)) == 0
    assert seen["ANGEL_ONE_API_KEY"] == "saved-key" and "ANGEL_ONE_PIN=1234" in env.read_text()


def test_every_command_writes_a_log_file(tmp_path, monkeypatch, capsys):
    import logging

    from axon.logs import setup_logging

    monkeypatch.setenv("AXON_LOG_DIR", str(tmp_path / "lg"))
    path = setup_logging("run")
    logging.getLogger("axon.engine").info("cycle 10:20 swing/paper: ok")
    for h in logging.getLogger().handlers:
        h.flush()
    assert path.name == "axon-run.log" and "cycle 10:20 swing/paper: ok" in path.read_text(encoding="utf-8")
    assert setup_logging("mode").name == "axon-cli.log"
    assert len([h for h in logging.getLogger().handlers if getattr(h, "_axon", False)]) == 2, "no duplicate handlers"
    for h in [h for h in logging.getLogger().handlers if getattr(h, "_axon", False)]:
        logging.getLogger().removeHandler(h)
        h.close()


def test_cycles_are_logged(system, caplog):
    import logging

    system.data.set_climb("AAA-EQ")
    with caplog.at_level(logging.INFO, logger="axon.engine"):
        system.engine.run_cycle(at(10, 20))
    text = caplog.text
    assert "cycle 10:20 intraday/paper: ok; entries 1" in text and "BUY" in text


def test_keep_awake_is_safe_everywhere():
    import sys

    from axon.keepawake import allow_sleep, keep_awake

    result = keep_awake()
    assert result is (sys.platform == "win32") or result is False
    allow_sleep()


# ------------------------------------------------------------------ unattended running
def test_run_day_stops_after_the_close_and_on_closed_days(system):
    from axon.scheduler import Scheduler
    from tests.conftest import HOLIDAY

    clock = {"t": at(15, 40)}
    sched = Scheduler(system, clock=lambda: clock["t"], sleep=lambda s: clock.__setitem__(
        "t", clock["t"] + timedelta(seconds=s)))
    assert sched.run_day(poll_seconds=60) == "done"
    assert clock["t"] >= at(15, 50) and clock["t"] < at(15, 52)
    assert (system.settings.reports_dir / f"{at(15, 40).date()}.md").exists(), "post-close ran before stopping"
    clock["t"] = HOLIDAY.replace(hour=8, minute=30)
    assert Scheduler(system, clock=lambda: clock["t"], sleep=lambda s: None).run_day() == "closed"


def test_a_second_scheduler_copy_is_refused(monkeypatch):
    import socket

    from axon.__main__ import _single_instance

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    monkeypatch.setenv("AXON_RUN_LOCK_PORT", str(port))
    first = _single_instance()
    assert first is not None and _single_instance() is None, "second copy refused while the first runs"
    first.close()
    again = _single_instance()
    assert again is not None, "free again once the first copy ends"
    again.close()


def test_notify_command_sends_an_alert(system, monkeypatch):
    from axon import __main__ as cli

    sent = []
    monkeypatch.setattr("axon.context.build", lambda *a, **k: system)
    system.alerter._sender = sent.append
    assert cli.main(["notify", "Axon", "did", "not", "start"]) == 0
    assert sent[-1] == "Axon did not start"


def test_closed_weekday_sends_one_telegram_line(system):
    from axon.scheduler import Scheduler
    from tests.conftest import HOLIDAY

    t = HOLIDAY.replace(hour=8, minute=31)
    Scheduler(system, clock=lambda: t, sleep=lambda s: None).run_day()
    notes = [m for m in system.sent if m.startswith("Axon checked in")]
    assert len(notes) == 1 and "market closed" in notes[0] and "Next trading day Wed 25 Nov" in notes[0]
    Scheduler(system, clock=lambda: t, sleep=lambda s: None).run_day()
    assert len([m for m in system.sent if m.startswith("Axon checked in")]) == 1, "once a day only"


def test_a_pause_in_market_hours_is_reported(system):
    from axon.scheduler import Scheduler

    # each tick reads the clock at its start and end
    times = iter([at(10, 40), at(10, 40), at(10, 40) + timedelta(seconds=20), at(10, 40) + timedelta(seconds=20),
                  at(11, 6), at(11, 6), at(15, 50), at(15, 50)])
    sched = Scheduler(system, clock=lambda: next(times), sleep=lambda s: None)
    assert sched.run_day() == "done"
    assert any("Axon was paused for 26 minutes" in m for m in system.sent)


def test_a_long_cycle_is_not_reported_as_a_pause(system):
    """The 15:15 swing decision can take minutes; that is work, not the PC sleeping."""
    from axon.scheduler import Scheduler

    from datetime import time

    times = iter([at(15, 15), at(15, 19), at(15, 19) + timedelta(seconds=20), at(15, 19) + timedelta(seconds=20)])
    sched = Scheduler(system, clock=lambda: next(times), sleep=lambda s: None)
    sched.tick = lambda now: None  # stands in for a cycle that took 4 minutes
    assert sched.run_day(stop_at=time(15, 19)) == "done"
    assert not any("paused" in m for m in system.sent)


def test_clock_check_fails_a_wrong_pc_clock_and_skips_the_login():
    from axon.preflight import clock_check, online_checks

    assert clock_check(lambda: 4.0)[0] == "PASS"
    bad = clock_check(lambda: -27_000.0)  # 7.5 hours slow, as on 4 Dec 2026
    assert bad[0] == "FAIL" and "behind" in bad[2]

    def offline():
        raise OSError("no network")

    assert clock_check(offline)[0] == "WARN"

    class NoLogin:
        def angel(self):
            raise AssertionError("must not try to log in with a wrong clock")

    assert online_checks(NoLogin(), None, skew_fn=lambda: 600.0) == [clock_check(lambda: 600.0)]


def test_start_script_starts_the_monitor_before_the_preflight():
    """Backlog 19 (25 Dec 2026): no internet at the start, preflight failed, and the script
    quit before it started the monitor, which needs neither the broker nor the internet."""
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "scripts" / "start_axon.ps1").read_text(encoding="utf-8")
    assert text.index('python -m axon monitor') < text.index("Invoke-Preflight\n")
    assert text.count("python -m axon monitor") == 1, "one place starts the monitor"
