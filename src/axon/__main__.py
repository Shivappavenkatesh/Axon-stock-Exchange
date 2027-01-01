"""Command line.

  python -m axon run                     trading scheduler for today (the only process that trades);
                                         exits 0 after 15:50 or on a closed day, 3 if already running
  python -m axon notify TEXT             send a Telegram alert
  python -m axon preflight [--offline]   readiness check: settings, data files, Angel One connection
  python -m axon setup-dashboard         set the dashboard login (written to .env)
  python -m axon setup-telegram          connect a Telegram bot (written to .env)
  python -m axon setup-angel             Angel One API key, PIN and TOTP secret, login-tested (written to .env)
  python -m axon history download|check  owned daily price history (data/history.sqlite3)
  python -m axon intraday download|check  owned 5-minute history for intraday research (data/intraday.sqlite3)
  python -m axon vwap-backtest [--start D] [--end D]  the live intraday strategy on 5-minute history
  python -m axon lab [--since D]         the lab book: every signal, no limits, by what paper did
  python -m axon peer-review [--day D]   what each book bought vs what it passed over, and why
  python -m axon peer-review --across-days   the pattern check over every daily review so far
  python -m axon market-review [--day D]   every NSE and BSE share and what went with each big move (evening)
  python -m axon release-gate            run the tests on the code now on disk (LIVE needs a pass)
  python -m axon strategy [NAME STAGE [--part P] [--note T]]   the strategy register; a stage only you set
  python -m axon outside-data [--day D]  NSE FII/DII figures and the day's filings for our stocks
  python -m axon expectations            each paper strategy's recent backtest (Research, weekly)
  python -m axon build-universe [--top N] intraday's stock list: top N of NSE + BSE by traded value
  python -m axon daily-store             every swing stock's daily candles, nightly after 16:00
  python -m axon orb-backtest [--start D] [--end D] [--stop-atr 0.1,0.25,0.5]  opening-range breakout research
  python -m axon backtest [--start D] [--end D] [--parts core,swing] [--set swing.stop_atr=2.5]
  python -m axon web                     dashboard on 127.0.0.1:8080 (login required)
  python -m axon monitor                 read-only Streamlit monitor on 127.0.0.1:8501
  python -m axon health                  exit 1 if the trading loop has stopped
  python -m axon status                  modes, money, brakes
  python -m axon cycle                   run one trading cycle now (testing)
  python -m axon deposit BOOK AMOUNT     record money in (BOOK = test, paper or live)
  python -m axon withdraw BOOK AMOUNT    record money out
  python -m axon mode PART MODE [--confirm "LIVE intraday"]
  python -m axon kill-switch on|off
  python -m axon report [YYYY-MM-DD]
  python -m axon income BOOK YYYY-MM [--record]
  python -m axon review BOOK YYYY-MM     monthly review: savings, costs, order-to-trade ratio, pass tests
  python -m axon hash-password           make AXON_WEB_PASSWORD_HASH
  python -m axon hash-pin                make AXON_APPROVAL_PIN_HASH (the /approve PIN)
  python -m axon surveillance           download NSE's ASM/GSM/ESM lists now (Axon does it at 08:40)
  python -m axon tape-backfill YYYY-MM-DD  a missed day's market tape from the feed's saved file (kept 7 days)
"""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import sys
from datetime import date

import os
from pathlib import Path

from axon.clock import now_ist


def load_env_file(path: Path | None = None) -> int:
    """Read KEY=VALUE lines from .env into the environment (variables already set win).
    Docker passes .env itself; this covers running directly with Python. AXON_ENV_FILE
    points elsewhere (the tests point it at nothing, so they never see real secrets)."""
    path = path or Path(os.getenv("AXON_ENV_FILE", ".env"))
    if not path.exists():
        return 0
    n = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value
            n += 1
    return n


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):  # the Windows console cannot print the rupee sign otherwise
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    load_env_file()
    p = argparse.ArgumentParser(prog="axon")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    sp = sub.add_parser("notify", help="send a Telegram alert (used by the start script)")
    sp.add_argument("text", nargs="+")
    sub.add_parser("setup-dashboard")
    sub.add_parser("setup-telegram")
    sub.add_parser("setup-angel")
    sp = sub.add_parser("history", help="owned daily price history for research")
    sp.add_argument("action", choices=["download", "check"])
    sp.add_argument("--years", type=float, default=10.0)
    sp = sub.add_parser("intraday", help="owned 5-minute history for intraday research")
    sp.add_argument("action", choices=["download", "check"])
    sp.add_argument("--since", default="2020-01-01")
    sp = sub.add_parser("vwap-backtest", help="the VWAP intraday strategy on 5-minute history, exit rules compared")
    sp.add_argument("--start", default="2020-03-01")
    sp.add_argument("--end", default="")
    sp = sub.add_parser("learner", help="paper learner: the walk-forward model replayed on each new day")
    sp.add_argument("action", choices=["daily", "step", "report"])
    sp.add_argument("--from", dest="first_day", default="", help="first day to trade (first run only)")
    sp = sub.add_parser("lab", help="the lab book: every signal taken with no limits (data/lab.sqlite3)")
    sp.add_argument("--since", default="")
    sp = sub.add_parser("peer-review", help="what each book bought vs what it passed over, and why (one day)")
    sp.add_argument("--day", default="", help="YYYY-MM-DD (default today)")
    sp.add_argument("--across-days", action="store_true",
                    help="the pattern check over every daily review so far (advisory only)")
    sp = sub.add_parser("market-review", help="every NSE and BSE share and what went with each big move (evening)")
    sp.add_argument("--day", default="", help="YYYY-MM-DD (default today)")
    sp.add_argument("--wait-until", default="", help="HH:MM: wait for the exchanges' files until then")
    sub.add_parser("release-gate", help="run the test suite on the code now on disk; LIVE orders need a pass")
    sp = sub.add_parser("strategy", help="the strategy register; NAME STAGE records your decision")
    sp.add_argument("name", nargs="?", default="")
    sp.add_argument("stage", nargs="?", default="")
    sp.add_argument("--part", default="", help="core, swing or intraday (a new strategy only)")
    sp.add_argument("--note", default="")
    sp = sub.add_parser("outside-data", help="NSE FII/DII figures and the day's filings for our stocks")
    sp.add_argument("--day", default="", help="YYYY-MM-DD (default today)")
    sub.add_parser("expectations", help="each paper strategy's recent backtest (Research's weekly job)")
    sp = sub.add_parser("build-universe", help="intraday's stock list: top N of NSE + BSE by traded value")
    sp.add_argument("--top", type=int, default=0, help="default AXON_INTRADAY_UNIVERSE_TOP (1000)")
    sp.add_argument("--days", type=int, default=20)
    sub.add_parser("daily-store", help="every swing stock's daily candles (nightly, after 16:00)")
    sp = sub.add_parser("orb-backtest", help="opening-range breakout on stocks in play, on 5-minute history")
    sp.add_argument("--start", default="")
    sp.add_argument("--end", default="")
    sp.add_argument("--stop-atr", default="")
    sp.add_argument("--top", type=int, default=0)
    sp = sub.add_parser("backtest", help="replay history through the trading engine")
    sp.add_argument("--start", default="")
    sp.add_argument("--end", default="")
    sp.add_argument("--capital", type=float, default=10_000_000.0)
    sp.add_argument("--parts", default="core,swing")
    sp.add_argument("--set", action="append", default=[], metavar="SECTION.NAME=VALUE",
                    help="change a rule for this run, e.g. swing.stop_atr=2.5")
    sp = sub.add_parser("preflight")
    sp.add_argument("--offline", action="store_true", help="skip the Angel One connection checks")
    sub.add_parser("web")
    sp = sub.add_parser("monitor", help="read-only Streamlit monitor on 127.0.0.1:8501")
    sp.add_argument("--port", type=int, default=8501)
    sub.add_parser("health")
    sub.add_parser("status")
    sub.add_parser("cycle")
    sub.add_parser("hash-password")
    sub.add_parser("hash-pin")
    sub.add_parser("surveillance")
    sp = sub.add_parser("tape-backfill")
    sp.add_argument("day")
    for name in ("deposit", "withdraw"):
        sp = sub.add_parser(name)
        sp.add_argument("book", choices=["test", "paper", "live"])
        sp.add_argument("amount", type=float)
    sp = sub.add_parser("mode")
    sp.add_argument("part", choices=["core", "swing", "intraday"])
    sp.add_argument("mode", choices=["off", "test", "paper", "live"])
    sp.add_argument("--confirm", default="")
    sp = sub.add_parser("kill-switch")
    sp.add_argument("state", choices=["on", "off"])
    sp = sub.add_parser("report")
    sp.add_argument("day", nargs="?")
    sp = sub.add_parser("income")
    sp.add_argument("book", choices=["test", "paper", "live"])
    sp.add_argument("month")
    sp.add_argument("--record", action="store_true")
    sp = sub.add_parser("review")
    sp.add_argument("book", choices=["test", "paper", "live"])
    sp.add_argument("month")
    args = p.parse_args(argv)
    from axon.logs import setup_logging

    log_file = setup_logging(args.cmd)
    logging.getLogger("axon").info("command: %s (log: %s)", args.cmd, log_file)

    if args.cmd in {"setup-dashboard", "setup-telegram", "setup-angel"}:
        from axon.setup_cmds import setup_angel, setup_dashboard, setup_telegram

        return {"setup-dashboard": setup_dashboard, "setup-telegram": setup_telegram,
                "setup-angel": setup_angel}[args.cmd]()
    if args.cmd == "hash-pin":
        from werkzeug.security import generate_password_hash

        print("AXON_APPROVAL_PIN_HASH=" + generate_password_hash(getpass.getpass("New approval PIN: ")))
        return 0
    if args.cmd == "hash-password":
        from werkzeug.security import generate_password_hash

        print(generate_password_hash(getpass.getpass("New dashboard password: ")))
        return 0
    if args.cmd == "monitor":
        return _monitor(args.port)
    if args.cmd == "web":
        from axon.web.app import main as web_main

        web_main()
        return 0

    from axon.context import build

    axon = build()
    now = now_ist()
    if args.cmd == "surveillance":
        from axon import surveillance as sv

        ok, note = sv.refresh(axon.engine.surveillance, axon.settings.surveillance_file,
                              axon.settings.surveillance_nse_file, now)
        print(f"{note}; {len(axon.engine.surveillance)} stocks excluded from new entries")
        return 0 if ok else 1
    if args.cmd == "tape-backfill":
        from axon.peer_review import save_tape_from_journal

        note, rows = save_tape_from_journal(axon, date.fromisoformat(args.day))
        print(f"{note}; {len(rows)} stocks' day in the tape")
        return 0 if rows else 1
    if args.cmd == "run":
        from axon.scheduler import Scheduler

        lock = _single_instance()
        if lock is None:
            print("Axon is already running; this copy stops (two copies would trade the same book).")
            logging.getLogger("axon").warning("second copy of the scheduler refused")
            return 3
        try:
            sched = Scheduler(axon)
            sched.threaded_agents = True  # each of the eight agents on its own thread (axon/agents.py)
            return 0 if sched.run_day() in {"done", "closed"} else 1
        finally:
            lock.close()
    if args.cmd == "notify":
        axon.alerter.send(" ".join(args.text), now)
        return 0
    if args.cmd == "history":
        return _history(axon, args)
    if args.cmd == "intraday":
        return _intraday(axon, args)
    if args.cmd == "orb-backtest":
        return _orb_backtest(axon, args)
    if args.cmd == "vwap-backtest":
        return _vwap_backtest(axon, args)
    if args.cmd == "learner":
        return _learner(axon, args, now)
    if args.cmd == "lab":
        from datetime import date as _date

        from axon.lab import render, report

        if axon.engine.lab is None:
            print("The lab book is off (AXON_LAB=false).")
            return 1
        print(render(report(axon.engine.lab.ledger, _date.fromisoformat(args.since) if args.since else None)))
        return 0
    if args.cmd == "release-gate":
        from axon import release_gate as rg

        print("running the test suite (about 5 minutes)...", flush=True)
        res = rg.run_gate(axon.ledger, now)
        print(f"code {res['fingerprint']}: {'PASSED' if res['passed'] else 'FAILED'} - {res['detail']}")
        print(rg.status(axon.ledger, res["fingerprint"]))
        return 0 if res["passed"] else 1
    if args.cmd == "strategy":
        from axon.learning_review import render_register, set_stage

        if args.name or args.stage:
            if not (args.name and args.stage):
                print("Give both NAME and STAGE, e.g.: python -m axon strategy \"swing trend\" live-eligible "
                      "--note \"passed 60 trades\"")
                return 1
            try:
                row = set_stage(axon.ledger, args.name, args.stage, now, args.note, args.part)
            except ValueError as exc:
                print(exc)
                return 1
            print(f"recorded: {row['name']} ({row['part']}) is now {row['stage']}")
        print(render_register(axon.ledger))
        return 0
    if args.cmd == "outside-data":
        from datetime import date as _date
        from pathlib import Path as _Path

        from axon.nse_feeds import collect

        day = _date.fromisoformat(args.day) if args.day else now.date()
        symbols = {i.symbol for i in axon.engine.intraday_universe + axon.engine.universe}
        out = collect(day, symbols, _Path(axon.settings.db_path).parent)
        for k, v in out.items():
            print(f"{k}: {v}")
        return 0
    if args.cmd == "expectations":
        from axon.expectations import refresh
        from axon.models import Mode as _Mode

        parts = [p.value for p, m in axon.ledger.modes().items() if m is not _Mode.OFF]
        out = refresh(axon.settings.reports_dir / "expectations.json", axon.settings, now.date(),
                      axon.engine.intraday_universe, parts)
        for k, v in out.items():
            print(f"{k}: {v}")
        return 0
    if args.cmd == "peer-review" and args.across_days:
        from axon.peer_aggregate import render as render_agg
        from axon.peer_aggregate import run as run_agg

        aggs = run_agg(axon.settings.reports_dir, ["paper", "live"])
        for agg in aggs:
            print(render_agg(agg).encode("ascii", "replace").decode())
            print(f"saved {agg['path']}")
        if not aggs:
            print("No daily peer reviews yet (reports/peer_review_<day>_<book>.json).")
        return 0
    if args.cmd == "market-review":
        from datetime import date as _date
        from datetime import datetime as _dt
        from datetime import time as _time

        from axon import market_review as mr

        day = _date.fromisoformat(args.day) if args.day else now.date()
        until = None
        if args.wait_until:
            h, m = (int(x) for x in args.wait_until.split(":"))
            until = _dt.combine(now.date(), _time(h, m))
        out = mr.run(axon.settings, axon.ledger, day, wait_until=until)
        if "skipped" in out:
            print(f"market review: {out['skipped']}")
            return 0
        print(out["summary"].encode("ascii", "replace").decode())
        axon.alerter.send(out["summary"], now, key=f"market-review:{day}")
        if getattr(axon, "agents", None) is not None:
            axon.agents.post("peer_review", "review", Path(out["path"]).name, {"file": out["path"]})
        return 0
    if args.cmd == "peer-review":
        from datetime import date as _date

        from axon.costs import CostModel
        from axon.intraday_history import IntradayStore, default_path
        from axon.peer_review import build, render, write

        day = _date.fromisoformat(args.day) if args.day else now.date()
        store = IntradayStore(default_path())
        from datetime import datetime as _dt
        from datetime import time as _time

        from axon.clock import IST as _IST
        from axon.peer_review import _save_journal_bars

        print(_save_journal_bars(axon.engine.intraday_universe + axon.engine.universe, store,
                                 _dt.combine(day, _time(15, 35), _IST), axon.settings.feed_bars_dir))
        done = 0
        for book in ("paper", "live"):
            if not axon.ledger.decisions(book, day):
                continue
            rep = build(axon.ledger, day, book, lambda s: store.days(s, day, day).get(day, []),
                        CostModel(axon.settings.costs), bars_note="rebuilt from stored decisions and bars")
            path = write(rep, axon.settings.reports_dir)
            print(render(rep).encode("ascii", "replace").decode())
            print(f"saved {path}")
            done += 1
        if not done:
            print(f"No decisions recorded on {day} (capture began 16 Dec 2026).")
        return 0
    if args.cmd == "build-universe":
        from axon.universe_builder import run as build_universe

        if axon.settings.intraday_universe_file is None:
            print("Set AXON_INTRADAY_UNIVERSE_FILE (e.g. data/intraday_universe.csv) in .env first.")
            return 1
        summary = build_universe(axon.settings, axon.ledger, now.date(),
                                 top=args.top or axon.settings.intraday_universe_top, days=args.days,
                                 market_top=axon.settings.market_list_top)
        print(f"intraday universe written to {axon.settings.intraday_universe_file}: {summary}")
        return 0
    if args.cmd == "daily-store":
        return _daily_store(axon, now)
    if args.cmd == "backtest":
        return _backtest(axon, args)
    if args.cmd == "preflight":
        from axon.preflight import run as preflight

        return preflight(axon, now, offline=args.offline)
    if args.cmd == "health":
        from axon.health import check

        ok, msg = check(axon.ledger, axon.calendar, now)
        print(msg)
        return 0 if ok else 1
    if args.cmd == "status":
        from axon.risk import RiskEngine

        risk = RiskEngine(axon.settings, axon.ledger)
        out = {"modes": {k.value: v.value for k, v in axon.ledger.modes().items()},
               "kill_switch": bool(axon.ledger.kill_switch().get("active")),
               "books": {b: {"value": round(axon.ledger.nav(b), 2), "brakes": risk.current_brakes(b).describe()}
                         for b in ("test", "paper", "live")}}
        print(json.dumps(out, indent=2))
        return 0
    if args.cmd == "cycle":
        result = axon.engine.run_cycle(now)
        print(json.dumps(result, default=lambda o: o.__dict__, indent=2))
        return 0
    if args.cmd in {"deposit", "withdraw"}:
        kind = "deposit" if args.cmd == "deposit" else "withdrawal"
        r = axon.ledger.record_cash_flow(args.book, kind, args.amount, now, note="cli")
        print(f"{kind} of {args.amount:,.2f} recorded in {args.book} at {r['nav_per_unit']:.4f} per unit")
        return 0
    if args.cmd == "mode":
        from axon.models import Mode, Part
        from axon.modes import ModeChangeRefused, change_mode

        try:
            old = change_mode(ledger=axon.ledger, alerter=axon.alerter, settings=axon.settings,
                              part=Part(args.part), new_mode=Mode(args.mode), actor=f"cli:{getpass.getuser()}",
                              now=now, confirm=args.confirm)
        except ModeChangeRefused as exc:
            print(f"Refused: {exc}", file=sys.stderr)
            return 2
        print(f"{args.part}: {old.value} -> {args.mode}")
        return 0
    if args.cmd == "kill-switch":
        axon.ledger.set_kill_switch(args.state == "on", now, f"cli:{getpass.getuser()}")
        axon.alerter.send(f"Kill switch {args.state.upper()} (cli)", now)
        print(f"kill switch {args.state}")
        return 0
    if args.cmd == "report":
        from axon.report import write_daily_report

        day = date.fromisoformat(args.day) if args.day else now.date()
        print(write_daily_report(axon.ledger, day, axon.settings.reports_dir, axon.settings.monthly_income))
        return 0
    if args.cmd == "review":
        from axon.report import monthly_review

        print(monthly_review(axon.ledger, args.book, args.month, axon.settings.monthly_income))
        return 0
    if args.cmd == "income":
        from axon.income import month_end_income

        d = month_end_income(axon.ledger, args.book, args.month)
        print(json.dumps(d.__dict__, indent=2))
        if args.record and d.payout > 0:
            axon.ledger.record_cash_flow(args.book, "payout", d.payout, now, note=f"income {args.month}")
            print(f"payout of {d.payout:,.2f} recorded")
        return 0
    return 1


def _monitor(port: int) -> int:
    """Run the read-only Streamlit monitor, on this PC only."""
    import subprocess

    app = Path(__file__).resolve().parent / "web" / "monitor.py"
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    cmd = [sys.executable, "-m", "streamlit", "run", str(app), "--server.address=127.0.0.1",
           f"--server.port={port}", "--server.headless=true", "--browser.gatherUsageStats=false",
           "--global.developmentMode=false"]
    from axon.web import ui  # AXON_MONITOR_THEME (dark or light) reaches Streamlit's own widgets too

    cmd += ui.streamlit_theme_args()
    logging.getLogger("axon").info("monitor on http://127.0.0.1:%d (%s theme)", port, ui.THEME)
    return subprocess.call(cmd, env=env)


RUN_LOCK_PORT = 47811


def _single_instance():
    """Hold a local port while the scheduler runs, so a second copy cannot start. The port
    is released automatically when the process ends, even after a crash."""
    import socket

    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        s.bind(("127.0.0.1", int(os.getenv("AXON_RUN_LOCK_PORT", RUN_LOCK_PORT))))
        s.listen(1)
    except OSError:
        s.close()
        return None
    return s


def _daily_store(axon, now) -> int:
    from axon.daily_store import extra_lists, instruments_for, refresh
    from axon.intraday_history import quiet_hours

    path = axon.settings.daily_store_path
    if path is None:
        print("The daily store is off (AXON_DAILY_STORE=off).")
        return 0
    if quiet_hours(now):
        print("Not during trading hours: run it after 16:00.")
        return 1
    e = axon.engine
    instruments = instruments_for([e.universe, list(e.core_assets.by_role().values()), e.swing_universe,
                                   *extra_lists()])
    log = logging.getLogger("axon.daily_store")
    log.info("daily store: fetching %d instruments into %s", len(instruments), path)
    with _awake():
        result = refresh(path, axon.angel(), instruments, now.date(),
                         progress=lambda i, n, sym, msg: log.info("%d/%d %s: %s", i, n, sym, msg)
                         if i % 100 == 0 or msg.startswith("failed") else None)
    axon.logout()
    print(f"daily store: {result}")
    return 0 if result["replaced"] else 1


def _history(axon, args) -> int:
    from datetime import timedelta

    from axon.history import NIFTY, HistoryStore, check_quality, default_path, download

    store = HistoryStore(default_path())
    instruments = list(axon.engine.universe) + list(axon.engine.core_assets.by_role().values()) + [NIFTY]
    if args.action == "download":
        end = now_ist().date()
        start = end - timedelta(days=int(args.years * 365.25))
        log = logging.getLogger("axon.history")
        log.info("downloading %d instruments from %s", len(instruments), start)
        with _awake():
            result = download(store, axon.angel(), instruments, start, end,
                              progress=lambda i, n, sym, msg: log.info("%d/%d %s: %s", i, n, sym, msg))
        failed = {k: v for k, v in result.items() if v.startswith("failed")}
        print(f"history: {len(result) - len(failed)} of {len(result)} instruments stored in {store.path}")
        for k, v in failed.items():
            print(f"  {k}: {v}")
        axon.logout()
        return 1 if failed else 0
    days = [c.start.date() for c in store.candles(NIFTY.symbol)]
    rows = store.summary()
    print(f"{len(rows)} instruments; Nifty days {days[0] if days else '-'} to {days[-1] if days else '-'}")
    issues = check_quality(store, days)
    for i in issues[:60]:
        print(f"  {i.kind:<8} {i.symbol:<16} {i.day}  {i.detail}")
    print(f"{len(issues)} issue(s)")
    return 0


class _awake:
    """Keep Windows awake for a long download: an unattended overnight download stopped on
    27 Nov 2026 when the PC went to sleep at 02:16 and resumed only at 08:07."""

    def __enter__(self):
        from axon.keepawake import keep_awake

        keep_awake()
        return self

    def __exit__(self, *exc):
        from axon.keepawake import allow_sleep

        allow_sleep()
        return False


def _intraday(axon, args) -> int:
    from datetime import date

    from axon.intraday_history import IntradayStore, default_path, download

    store = IntradayStore(default_path())
    if args.action == "download":
        instruments = [i for i in axon.engine.universe if i.token]
        log = logging.getLogger("axon.intraday_history")
        start, end = date.fromisoformat(args.since), now_ist().date()
        log.info("downloading 5-minute history for %d stocks from %s", len(instruments), start)
        with _awake():
            result = download(store, axon.angel(), instruments, start, end,
                              progress=lambda i, n, sym, msg: log.info("%d/%d %s: %s", i, n, sym, msg))
        bad = {k: v for k, v in result.items() if not (v.startswith("ok") or v == "up to date")}
        print(f"intraday history: {len(result) - len(bad)} of {len(instruments)} stocks complete in {store.path}")
        for k, v in bad.items():
            print(f"  {k}: {v}")
        axon.logout()
        return 1 if bad or len(result) < len(instruments) else 0
    rows = store.summary()
    for r in rows:
        print(f"  {r['symbol']:<14} {r['first_day']} to {r['last_day']} (requested to {r['done_to']})")
    print(f"{len(rows)} stocks in {store.path}")
    return 0


def _learner(axon, args, now) -> int:
    from axon.intraday_history import IntradayStore, default_path, download, quiet_hours
    from axon.learner import LearnerBook, render, report, step
    from axon.learner import default_path as learner_path

    book = LearnerBook(learner_path(axon.settings.db_path))
    if args.action == "report":
        print(render(report(book)))
        return 0
    store = IntradayStore(default_path())
    if args.action == "daily":
        if quiet_hours(now):
            print("Trading hours: the learner runs after 16:00.")
            return 1
        instruments = [i for i in axon.engine.universe if i.token]
        try:
            with _awake():
                result = download(store, axon.angel(), instruments, date.fromisoformat("2020-01-01"), now.date())
        finally:
            axon.logout()
        bad = {k: v for k, v in result.items() if not (v.startswith("ok") or v == "up to date")}
        if bad:
            logging.getLogger("axon.learner").warning("bars missing for %d stocks: %s", len(bad), bad)
    sectors = {i.symbol: i.sector for i in axon.engine.universe if i.sector}
    from axon.history import default_path as history_path

    lines = step(book, axon.settings, intraday_db=store.path, history_db=history_path(),
                 sectors=sectors, now=now, first_day=args.first_day or None)
    for line in lines:
        print(line)
    text = render(report(book))
    print(text)
    if args.action == "daily" and lines:
        axon.alerter.send(text, now, key=f"learner:{now.date()}")
    if lines and getattr(axon, "agents", None) is not None:  # the Learning agent's board entry
        axon.agents.post("learning", "info", "nightly learner", {"steps": lines[-5:], "report": text[:1500]})
    return 0


def _orb_backtest(axon, args) -> int:
    from datetime import date

    from axon.intraday_history import IntradayStore, default_path
    from axon.orb_backtest import run_grid, save_report

    store = IntradayStore(default_path())
    stops = [float(x) for x in args.stop_atr.split(",") if x] or None
    report = run_grid(store, axon.settings, [i for i in axon.engine.universe if i.token],
                      start=date.fromisoformat(args.start) if args.start else None,
                      end=date.fromisoformat(args.end) if args.end else None,
                      stops=stops, top=args.top or None)
    path = save_report(report, axon.settings.reports_dir)
    print(report)
    print(f"report saved: {path}")
    return 0


def _vwap_backtest(axon, args) -> int:
    from datetime import date

    from axon.intraday_history import IntradayStore, default_path
    from axon.vwap_backtest import render, run, save_report

    store = IntradayStore(default_path())
    universe = [i for i in axon.engine.universe if i.token]
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end) if args.end else now_ist().date()
    results = run(store, axon.settings, universe, start, end,
                  progress=lambda k, n, s: print(f"{k}/{n} {s}", flush=True))
    report = render(results, start, end, len(universe))
    path = save_report(report, axon.settings.reports_dir)
    print(report)
    print(f"report saved: {path}")
    return 0


def _backtest(axon, args) -> int:
    from datetime import date as _date

    from axon.backtest import run_backtest, save_report
    from axon.history import HistoryStore, default_path
    from axon.models import Part

    store = HistoryStore(default_path())
    end = _date.fromisoformat(args.end) if args.end else now_ist().date()
    start = _date.fromisoformat(args.start) if args.start else end.replace(year=end.year - 8)
    overrides = dict(item.split("=", 1) for item in args.set)
    parts = [Part(p.strip()) for p in args.parts.split(",") if p.strip()]
    log = logging.getLogger("axon.backtest")
    log.info("backtest %s to %s, parts %s, capital %.0f, overrides %s", start, end, args.parts, args.capital,
             overrides or "none")
    result = run_backtest(store, start=start, end=end, capital=args.capital, parts=parts, overrides=overrides,
                          progress=lambda i, n, day, value: log.info("%d/%d %s value %.0f", i, n, day, value))
    path = save_report(result, axon.settings.reports_dir / "backtests")
    print(path.read_text(encoding="utf-8"))
    print(f"Report: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
