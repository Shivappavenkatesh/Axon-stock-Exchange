"""The eight Axon agents (docs/AXON_BASE_SCOPE.md, section 10).

Each agent has one job, its own worker thread, its own heartbeat and a list of tasks it alone
runs. Agents never call each other directly: every job handed out, every result, every order
proposal, every Risk and Compliance verdict and every alarm goes onto one message board (the
`messages` table in the ledger), so any decision can be traced later. The monitor's Agents page
shows who is doing what.

  supervisor  the daily schedule and market calendar; hands out every job; health checks every
              minute and restarts an agent that died; urgent alerts and Telegram commands
  data        the live feed, liquidity, the intraday stock list, bar checks; "data ready" each morning
  research    the pass-test verdict for each part after the close
  trading     the trading cycle: signals from approved strategies, order proposals, orders, exits
  risk        the money check on every order (kill switch, brakes, day halts, size, cash); halts on alarms
  compliance  the rule check on every order (static IP, Algo ID, order rate, restricted and
              surveillance lists, market hours); the daily audit of the message log
  analytics   morning brief, regime label, daily report, Nifty benchmark, month-end income
  learning    the 15:35 peer review; the nightly learner posts its result here

Design calls (22 Dec 2026):
- One process, eight threads, not eight programs: Angel One gives one login session per account,
  and both the Data agent's live feed and the Trading agent's orders need it. Only the Trading
  agent is handed the broker for orders; the Compliance audit checks every order came through it.
- Every order: Trading proposes -> Risk approves, reduces or blocks -> Compliance approves or
  blocks -> only then the broker. A sell that reduces risk (stop, target, exit) is never blocked
  by a money limit, so no position is trapped. If Risk or Compliance does not answer in time, a
  buy is blocked (safety wins) and a sell goes ahead with an alarm.
- In tests and one-off commands the hub runs each task at once on the caller's thread
  ("inline"); `python -m axon run` starts the threads. The same task code runs either way.
"""

from __future__ import annotations

import logging
import math
import os
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional

from axon.clock import IST, MARKET_CLOSE, MARKET_OPEN, now_ist
from axon.models import Mode, Part

log = logging.getLogger(__name__)

AGENTS = [
    ("supervisor", "Supervisor", "Schedule and calendar, hands out jobs, health checks and restarts, urgent alerts"),
    ("data", "Data", "Live feed, liquidity, the intraday stock list, bar checks, data ready each morning"),
    ("research", "Research", "Pass-test verdict for each part after the close"),
    ("trading", "Trading", "Trading cycles: signals, order proposals, orders and exits"),
    ("risk", "Risk", "Money check on every order: kill switch, brakes, day halts, size and cash"),
    ("compliance", "Compliance", "Rule check on every order; daily audit of the message log"),
    ("analytics", "Analytics", "Morning brief, regime label, daily report, benchmark, month-end income"),
    ("learning", "Learning", "Nightly learner results; receives Research verdicts and Peer review findings"),
    ("peer_review", "Peer review", "After the close: what Axon bought vs what it passed over, and a pattern "
                                   "check across days (advisory only)"),
]
NAMES = [a[0] for a in AGENTS]
TITLES = {a[0]: a[1] for a in AGENTS}
JOBS = {a[0]: a[2] for a in AGENTS}

IDLE_BEAT = 30.0        # seconds between heartbeats of an idle agent
DOWN_AFTER = 120.0      # an agent not heard from for this long counts as down
CHECK_TIMEOUT = 15.0    # seconds Trading waits for each of Risk and Compliance
HALTING = ("warn", "halt")  # alarm levels that make Risk halt new entries; "note" does not
ALL_CLEAR_QUIET = 10        # minutes without an alarm before Risk gives its all-clear
SATELLITES = {Part.SWING, Part.INTRADAY}


class AgentTimeout(Exception):
    pass


class _Job:
    def __init__(self, task: str, payload: dict, sender: str, quiet: bool):
        self.task, self.payload, self.sender, self.quiet = task, payload, sender, quiet
        self.done = threading.Event()
        self.result: Any = None
        self.error: Optional[BaseException] = None


class Agent:
    def __init__(self, hub: "AgentHub", name: str):
        self.hub, self.name = hub, name
        self.title, self.job = TITLES.get(name, name.title()), JOBS.get(name, "")
        self.handlers: Dict[str, Callable[[dict], Any]] = {}
        self.queue: "queue.Queue[Optional[_Job]]" = queue.Queue()
        self.thread: Optional[threading.Thread] = None
        self.state, self.task, self.since = "idle", "", None
        self.done = self.errors = self.restarts = 0
        self.last_error, self.last_done = "", ""
        self._lock = threading.Lock()
        self._last_beat = 0.0

    # ------------------------------------------------------------------ the worker
    def start(self) -> None:
        if self.thread is not None and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self._run, name=f"axon-agent-{self.name}", daemon=True)
        self.thread.start()

    def alive(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def _run(self) -> None:
        self.beat(force=True)
        while not self.hub.stopping.is_set():
            try:
                job = self.queue.get(timeout=IDLE_BEAT)
            except queue.Empty:
                self.beat(force=True)
                continue
            if job is None:  # stop()
                break
            self.execute(job)

    def execute(self, job: _Job) -> None:
        handler = self.handlers.get(job.task)
        with self._lock:
            self.state, self.task, self.since = "working", job.task, self.hub.clock()
        self.beat(force=True)
        try:
            if handler is None:
                raise KeyError(f"{self.name} has no task {job.task!r}")
            job.result = handler(job.payload)
            with self._lock:
                self.done += 1
                self.last_done = job.task
        except Exception as exc:  # noqa: BLE001 - reported to the asker and on the board
            job.error = exc
            with self._lock:
                self.errors += 1
                self.last_error = f"{job.task}: {exc}"[:300]
            log.exception("agent %s: task %s failed", self.name, job.task)
        finally:
            with self._lock:
                self.state, self.task, self.since = "idle", "", self.hub.clock()
            if not job.quiet:
                self.hub.post(self.name, "error" if job.error else "done", job.task,
                              {"result": _short(job.result)} if job.error is None else {"error": str(job.error)[:300]},
                              recipient=job.sender)
            self.beat(force=True)
            job.done.set()

    # ------------------------------------------------------------------ what the monitor reads
    def snapshot(self) -> dict:
        with self._lock:
            return {"name": self.name, "title": self.title, "job": self.job, "state": self.state,
                    "task": self.task, "since": self.since.isoformat() if self.since else "",
                    "done": self.done, "errors": self.errors, "restarts": self.restarts,
                    "last_error": self.last_error, "last_done": self.last_done,
                    "threaded": self.hub.threaded, "tasks": sorted(self.handlers)}

    def beat(self, force: bool = False) -> None:
        mono = time.monotonic()
        if not force and mono - self._last_beat < IDLE_BEAT:
            return
        self._last_beat = mono
        import json

        try:
            self.hub.ledger.beat(f"agent:{self.name}", self.hub.clock(), json.dumps(self.snapshot()))
        except Exception as exc:  # noqa: BLE001 - a heartbeat must never stop the work
            log.warning("agent %s heartbeat not saved: %s", self.name, exc)


class AgentHub:
    """The agents and their message board."""

    def __init__(self, ledger, alerter=None, clock: Callable[[], datetime] = now_ist, threaded: bool = False):
        self.ledger, self.alerter, self.clock = ledger, alerter, clock
        self.threaded = threaded
        self.stopping = threading.Event()
        self.agents: Dict[str, Agent] = {n: Agent(self, n) for n in NAMES}
        self._alarmed: set = set()

    def register(self, name: str, **handlers: Callable[[dict], Any]) -> None:
        self.agents[name].handlers.update(handlers)

    def post(self, sender: str, kind: str, subject: str = "", body: Optional[dict] = None, recipient: str = "",
             ref: Optional[int] = None) -> Optional[int]:
        try:
            return self.ledger.post_message(self.clock(), sender, kind, subject, body, recipient, ref)
        except Exception as exc:  # noqa: BLE001 - the board must never stop trading
            log.warning("message board: %s/%s not saved: %s", sender, subject, exc)
            return None

    # ------------------------------------------------------------------ handing out work
    def ask(self, sender: str, name: str, task: str, payload: Optional[dict] = None, *,
            timeout: float = 600.0, quiet: bool = False) -> Any:
        """Run `task` on agent `name` and return its result (re-raising its error). Threaded: on
        that agent's thread, waiting up to `timeout` seconds; inline, or when asked from the
        agent's own thread: at once."""
        agent = self.agents[name]
        job = _Job(task, payload or {}, sender, quiet)
        if not quiet:
            self.post(sender, "task", task, {k: _short(v) for k, v in (payload or {}).items()}, recipient=name)
        if not self.threaded or not agent.alive() or threading.current_thread() is agent.thread:
            if self.threaded and not agent.alive():
                log.warning("agent %s is not running; %s runs on %s's thread", name, task, sender)
            agent.execute(job)
        else:
            agent.queue.put(job)
            if not job.done.wait(timeout):
                self.alarm("supervisor", f"{agent.title} did not finish {task} within {timeout:.0f} s", "warn",
                           key=f"timeout:{name}:{task}")
                raise AgentTimeout(f"{name} did not finish {task} within {timeout:.0f} s")
        if job.error is not None:
            raise job.error
        return job.result

    def tell(self, sender: str, name: str, task: str, payload: Optional[dict] = None, *, quiet: bool = False) -> None:
        """Queue `task` for agent `name` without waiting for it (the price watch, on the feed's
        thread, must not wait for an order). Inline, or when that agent is not running: at once,
        with any error logged, not raised."""
        agent = self.agents[name]
        job = _Job(task, payload or {}, sender, quiet)
        if not quiet:
            self.post(sender, "task", task, {k: _short(v) for k, v in (payload or {}).items()}, recipient=name)
        if self.threaded and agent.alive() and threading.current_thread() is not agent.thread:
            agent.queue.put(job)
        else:
            agent.execute(job)  # execute() logs and records an error; it does not raise

    def busy(self, name: str) -> bool:
        a = self.agents[name]
        return a.state == "working" or not a.queue.empty()

    def alarm(self, sender: str, text: str, level: str = "warn", key: Optional[str] = None,
              part: Optional[Part] = None, book: Optional[str] = None) -> None:
        """Any agent may raise an alarm: it goes on the board and to you, and Risk halts new swing
        and intraday entries for the rest of the day, first, questions later (base scope, section
        10). Exits and stops keep running. Only level 'note' is information that does not halt.
        You lift an alarm halt with /clear on Telegram, after Risk's all-clear."""
        k = key or text
        if k in self._alarmed:
            return
        self._alarmed.add(k)
        ref = self.post(sender, "alarm", text, {"level": level, "part": part.value if part else "", "book": book or ""})
        halts = level in HALTING and "halt" in self.agents["risk"].handlers
        if self.alerter is not None:
            self.alerter.send(f"Axon {TITLES.get(sender, sender)} alarm: {text}"
                              + (". New entries halted for today; /clear asks Risk to lift it." if halts else ""),
                              self.clock(), key=f"alarm:{k}")
        if halts:
            try:
                self.ask(sender, "risk", "halt", {"text": text, "part": part.value if part else "",
                                                  "book": book or "", "ref": ref}, timeout=CHECK_TIMEOUT)
            except Exception as exc:  # noqa: BLE001
                log.warning("risk could not act on the alarm: %s", exc)

    # ------------------------------------------------------------------ lifecycle and health
    def start(self) -> None:
        self.threaded = True
        self.stopping.clear()
        for name, a in self.agents.items():
            if name != "supervisor":  # the supervisor is the scheduler's own thread
                a.start()
        self.post("supervisor", "info", "agents started", {"agents": NAMES})

    def stop(self) -> None:
        self.stopping.set()
        for a in self.agents.values():
            if a.alive():
                a.queue.put(None)  # wakes an idle worker at once
        for a in self.agents.values():
            if a.thread is not None:
                a.thread.join(timeout=5)
        self.threaded = False
        for a in self.agents.values():
            a.beat(force=True)

    def watch(self, now: datetime) -> List[str]:
        """The Supervisor's health check (every minute): restart a worker that died; raise an
        alarm for one that has been busy far longer than its job allows."""
        notes = []
        if not self.threaded:
            return notes
        for name, a in self.agents.items():
            if name == "supervisor":
                continue
            if not a.alive():
                a.restarts += 1
                a.start()
                notes.append(f"{a.title} agent had stopped; restarted (restart {a.restarts} today)")
                self.alarm("supervisor", notes[-1], "warn", key=f"restart:{name}:{a.restarts}")
            elif a.state == "working" and a.since and (now - a.since).total_seconds() > 900:
                self.alarm("supervisor", f"{a.title} agent busy with {a.task} for "
                                         f"{(now - a.since).total_seconds() / 60:.0f} min", "warn",
                           key=f"stuck:{name}:{a.task}:{a.since:%H%M}")
        return notes

    def status(self) -> List[dict]:
        return [a.snapshot() for a in self.agents.values()]


def _short(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, float)):
        return v
    text = str(v)
    return text if len(text) <= 300 else text[:297] + "..."


# ---------------------------------------------------------------------- orders: Risk and Compliance
@dataclass
class OrderVerdict:
    ok: bool
    quantity: int
    reason: str
    proposal_id: Optional[int] = None


class OrderGate:
    """How the Trading agent gets an order checked: it posts the proposal, asks Risk, then
    Compliance, and posts the outcome. Used by Engine._place_buy and Engine._exit."""

    def __init__(self, hub: AgentHub):
        self.hub = hub

    def check(self, proposal: dict) -> OrderVerdict:
        hub = self.hub
        side = proposal["side"]
        pid = hub.post("trading", "order.proposed", f"{side} {proposal['quantity']} {proposal['symbol']}",
                       proposal, recipient="risk")
        proposal = {**proposal, "proposal_id": pid}
        qty = int(proposal["quantity"])
        for checker in ("risk", "compliance"):
            try:
                v = hub.ask("trading", checker, "check_order", {**proposal, "quantity": qty},
                            timeout=CHECK_TIMEOUT, quiet=True)
            except Exception as exc:  # noqa: BLE001 - no answer: safety wins for buys
                reason = f"{TITLES[checker]} did not answer ({exc})"
                hub.post(checker, f"{checker}.verdict", "no answer", {"decision": "no answer", "reason": reason},
                         recipient="trading", ref=pid)
                if side == "BUY":
                    hub.alarm("trading", f"{reason}; buy of {proposal['symbol']} blocked", "warn",
                              key=f"noanswer:{checker}:{proposal['symbol']}")
                    return OrderVerdict(False, 0, reason, pid)
                hub.alarm("trading", f"{reason}; sell of {proposal['symbol']} sent anyway (it reduces risk)", "warn",
                          key=f"noanswer:{checker}:{proposal['symbol']}")
                continue
            decision, new_qty, why = v
            hub.post(checker, f"{checker}.verdict", f"{decision}: {why}"[:300],
                     {"decision": decision, "quantity": new_qty, "reason": why}, recipient="trading", ref=pid)
            if decision == "block":
                return OrderVerdict(False, 0, f"{TITLES[checker]} blocked: {why}", pid)
            qty = new_qty
        return OrderVerdict(True, qty, "approved", pid)

    def sent(self, proposal_id: Optional[int], status: str, detail: dict) -> None:
        self.hub.post("trading", "order.sent", status, detail, recipient="analytics", ref=proposal_id)


def risk_check_order(engine, p: dict):
    """The Risk agent's money check, independent of the checks Trading made while sizing.
    Returns (decision, quantity, reason): decision is approve, reduce or block."""
    qty, price = int(p["quantity"]), float(p["price"])
    if p["side"] == "SELL":
        return "approve", qty, "a sell reduces risk"
    ledger, book, part = engine.ledger, p["book"], Part(p["part"])
    day = datetime.fromisoformat(p["ts"]).astimezone(IST).date()
    if ledger.kill_switch().get("active"):
        return "block", 0, "kill switch is on"
    if part in SATELLITES:
        brakes = engine.risk.current_brakes(book)
        if not engine.risk.money_stops_apply(book):
            brakes = engine.risk.unbraked(brakes)  # paper: the brakes are LIVE values (owner, 24 Dec 2026)
        if not brakes.entries_allowed:
            return "block", 0, brakes.describe()
        if ledger.is_halted(book, part, day):
            return "block", 0, f"{part.value} halted for the day ({ledger.halt_reason(book, part, day)})"
        if not p.get("add"):
            cap = ledger.nav(book) * engine.rules_for(part).capital_cap_pct / 100.0
            if price > 0 and qty * price > cap * 1.001:
                new = math.floor(cap / price)
                if new < 1:
                    return "block", 0, f"one share is more than the {engine.rules_for(part).capital_cap_pct:g}% cap"
                return "reduce", new, f"cut to the {engine.rules_for(part).capital_cap_pct:g}% size cap"
    cash = ledger.book_state(book)["cash"]
    if price > 0 and qty * price > cash:
        new = math.floor(cash / price)
        if new < 1:
            return "block", 0, f"not enough cash ({cash:,.0f})"
        return "reduce", new, f"cut to the cash available ({cash:,.0f})"
    return "approve", qty, "within limits"


class Compliance:
    """The Compliance agent's rule check, and its daily audit."""

    def __init__(self, engine):
        self.engine = engine
        self._sent: Deque[float] = deque()

    def check_order(self, p: dict):
        s, qty, price = self.engine.s, int(p["quantity"]), float(p["price"])
        mode = Mode(p["mode"])
        if qty < 1 or price <= 0:
            return "block", 0, "quantity or price is not positive"
        if mode is Mode.LIVE:
            if not s.static_ip:
                return "block", 0, "LIVE order without a static IP (SEBI)"
            if not s.family_client_ids:
                return "block", 0, "no family accounts set (AXON_FAMILY_CLIENT_IDS): LIVE orders not allowed"
            client = os.getenv("ANGEL_ONE_CLIENT_ID", "").strip().upper()
            if client not in s.family_client_ids:
                return "block", 0, "the broker account is not on the family list"
            if s.release_gate:
                from axon.release_gate import LOADED

                if not self.engine.ledger.gate_passed(LOADED):
                    return "block", 0, f"release gate: the running code ({LOADED}) has no passing test run"
            t = datetime.fromisoformat(p["ts"]).astimezone(IST).time()
            if not (MARKET_OPEN <= t < MARKET_CLOSE):
                return "block", 0, "outside market hours"
        if p["side"] == "BUY":
            if p["symbol"] in s.restricted_symbols:
                return "block", 0, "on the restricted list"
            if p["symbol"] in self.engine.surveillance:
                return "block", 0, "under exchange surveillance"
        if mode is Mode.LIVE:  # SEBI order-rate limit: wait for a free slot, never exceed it
            limit = max(1, int(s.max_orders_per_second))
            now = time.monotonic()
            while self._sent and now - self._sent[0] > 1.0:
                self._sent.popleft()
            if len(self._sent) >= limit:
                time.sleep(max(0.0, 1.0 - (now - self._sent[0])))
            self._sent.append(time.monotonic())
            if not s.algo_id:  # below SEBI's order-rate threshold the broker tags the order itself
                return "approve", qty, "rules met (no Algo ID set: Angel One's own tag is used)"
        return "approve", qty, "rules met"

    def audit(self, now: datetime) -> dict:
        """After the close: every order today must have its proposal on the board with both a Risk
        and a Compliance approval. Anything else is reported as a finding."""
        ledger = self.engine.ledger
        day = now.astimezone(IST).date()
        since = datetime.combine(day, datetime.min.time(), IST)
        verdicts: Dict[int, Dict[str, str]] = {}
        for m in ledger.messages(since=since, kinds=["risk.verdict", "compliance.verdict"], limit=100000):
            if m["ref"] is not None:
                verdicts.setdefault(int(m["ref"]), {})[m["kind"].split(".")[0]] = m["body"].get("decision", "")
        # Orders placed before the agents first started today (by a program that had no agents,
        # e.g. the day the agents were installed) cannot have a proposal; they are counted, not flagged.
        starts = [m["ts"] for m in ledger.messages(since=since, agent="supervisor", kinds=["info"], limit=1000)
                  if m["subject"] == "agents started"]
        first_start = _as_dt(min(starts)) if starts else None
        findings, checked, before = [], 0, 0
        for o in ledger.orders(day=day):
            if o.get("status") != "FILLED":
                continue
            if first_start is not None and _as_dt(o["ts"]) < first_start:
                before += 1
                continue
            checked += 1
            pid = o.get("proposal_id")
            v = verdicts.get(int(pid)) if pid else None
            what = f"{o['side']} {o['quantity']} {o['symbol']} at {str(o['ts'])[11:16]}"
            if v is None:
                findings.append(f"{what}: no proposal on the board")
            elif v.get("risk") not in ("approve", "reduce") and o["side"] == "BUY":
                findings.append(f"{what}: Risk did not approve ({v.get('risk') or 'no verdict'})")
            elif v.get("compliance") != "approve" and o["side"] == "BUY":
                findings.append(f"{what}: Compliance did not approve ({v.get('compliance') or 'no verdict'})")
        return {"day": day.isoformat(), "orders": checked, "findings": findings, "before_agents": before}

    def _archive(self, day: date, log_file: Optional[Path] = None) -> tuple:
        import gzip
        import json as _json
        import shutil

        ledger, s = self.engine.ledger, self.engine.s
        folder = Path(s.records_dir) / f"{day.year}"
        folder.mkdir(parents=True, exist_ok=True)
        since = datetime.combine(day, datetime.min.time(), IST)
        upto = since + timedelta(days=1)
        rows = ([{"type": "order", **o} for o in ledger.orders(day=day)]
                + [{"type": "closed_position", **p} for p in ledger.closed_positions(day=day)]
                + [{"type": "brake_event", **b} for b in ledger.brake_events(day=day)]
                + [{"type": "message", **m} for m in reversed(ledger.messages(since=since, limit=1_000_000))
                   if _as_dt(m["ts"]) < upto])
        path = folder / f"{day.isoformat()}.jsonl.gz"
        with gzip.open(path, "wt", encoding="utf-8") as f:
            for r in rows:
                f.write(_json.dumps(r, default=str) + "\n")
        if log_file is not None and Path(log_file).exists():
            with open(log_file, "rb") as src, gzip.open(folder / f"{day.isoformat()}.run.log.gz", "wb") as dst:
                shutil.copyfileobj(src, dst)
        return path, len(rows)

    def backup(self, now: datetime) -> dict:
        """After the close: copies of every database (axon/backup.py). A failed copy alerts the owner."""
        from axon import backup
        from axon.history import default_path as history_path
        from axon.intraday_history import default_path as intraday_path
        from axon.reconcile import is_last_trading_day_of_week

        s, day = self.engine.s, now.astimezone(IST).date()
        folder = Path(s.db_path).parent
        dest = Path(s.backup_dir) if s.backup_dir else folder / "backup"
        weekly = is_last_trading_day_of_week(day, self.engine.calendar)
        result = backup.run(folder, dest, day, weekly, extra=[history_path(), intraday_path()])
        failed = {k: v for k, v in result.items() if v.startswith("failed")}
        if failed:
            self.engine.alerter.send("Database backup failed: " + "; ".join(f"{k} {v}" for k, v in failed.items())
                                     + f". Folder: {dest}", now, key=f"backup:{day}")
        return {"folder": str(dest), "result": result}

    def keep_records(self, now: datetime, log_file: Optional[Path] = None) -> dict:
        """After the close: the day's orders, closed trades, brake events and the whole message board
        (every proposal and verdict) to records/<year>/<day>.jsonl.gz, plus the day's run log.
        SEBI asks for algo order records to be kept for at least five years; nothing in Axon deletes
        these files. Earlier trading days in that span that have orders but no file are rebuilt from
        the ledger (without their log, which is kept for 90 days only)."""
        ledger, s = self.engine.ledger, self.engine.s
        day = now.astimezone(IST).date()
        path, n = self._archive(day, log_file)
        kept = {p.name[:10] for p in Path(s.records_dir).glob("*/*.jsonl.gz")}
        start = day.replace(year=day.year - s.records_keep_years).isoformat()
        missing = sorted({o["ts"][:10] for o in ledger.orders() if start <= o["ts"][:10] < day.isoformat()} - kept)
        for d in missing[:400]:
            self._archive(date.fromisoformat(d))
        return {"day": day.isoformat(), "file": str(path), "rows": n,
                "log": log_file is not None and Path(log_file).exists(), "backfilled": missing[:400]}


def _as_dt(ts) -> datetime:
    """A ledger timestamp (ISO text or datetime) as an IST-aware datetime."""
    d = ts if isinstance(ts, datetime) else datetime.fromisoformat(str(ts))
    return d.replace(tzinfo=IST) if d.tzinfo is None else d


# ---------------------------------------------------------------------- research and data reports
def research_verdicts(axon, now: datetime) -> List[str]:
    """The pass-test verdict for every part trading in PAPER or LIVE (axon/evaluation.py)."""
    from axon.evaluation import pass_test

    lines = []
    for part, mode in axon.ledger.modes().items():
        if mode in (Mode.PAPER, Mode.LIVE) and part is not Part.CORE:
            r = pass_test(axon.ledger, part, mode.book, axon.settings.tax)
            state = "passed" if r.passed else ("failed" if r.trades >= r.required else "too early")
            lines.append(f"{part.value} ({mode.value}): {state}, {r.trades} of {r.required} trades; {r.reason}")
    return lines


def data_check(axon, now: datetime) -> dict:
    """The Data agent's morning check: is today's data fit to trade on?"""
    problems, notes = [], []
    if not axon.calendar.has_year(now.year):
        problems.append(f"no NSE holiday list for {now.year}")
    eng = axon.engine
    notes.append(f"core/swing list {len(eng.universe)} stocks, intraday list {len(eng.intraday_universe)}")
    stream = getattr(axon, "_stream", None)
    if stream is not None:
        notes.append(stream.status(now))
    try:
        fresh = axon.ledger.latest_adtvs([i.symbol for i in eng.universe[:20]])
        if not fresh:
            problems.append("no liquidity (ADTV) figures on file")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"liquidity figures unreadable: {exc}")
    return {"ok": not problems, "problems": problems, "notes": notes}
