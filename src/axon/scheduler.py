"""The daily routine. One loop, no external scheduler library.

08:45  liquidity refresh (20-day ADTV) for every part that is switched on; with the
       opening-range strategy, its 5-minute history is topped up (one request per stock)
09:00  morning brief on Telegram
09:05  live price feed on (5-minute bars built by Axon; started at once if Axon starts later)
09:15-15:30  a trading cycle every 5 minutes
15:35  daily report, live-feed bar audit, peer review, feed off, API logout, month-end income check
15:50  stop (the Windows task starts Axon again the next weekday at 08:30)
Weekends and NSE holidays: one log line, nothing else.
Every tick (about 20 seconds, any hour): Telegram commands (/kill, /resume, /status).

The scheduler is the Supervisor agent (axon/agents.py): it keeps the clock and the calendar and
hands each job to the agent that owns it (Data, Trading, Analytics, Research, Compliance,
Learning), in the same order and at the same times as before. Every job and its result go on the
message board. Every minute it checks the agents' health and restarts one that died.
"""

from __future__ import annotations

import logging
import threading
import time as _time
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Callable, Optional

from axon.clock import IST, MARKET_CLOSE, MARKET_OPEN, now_ist
from axon.context import Axon
from axon.income import month_end_income, savings_book, savings_line
from axon.models import Mode, Part
from axon.report import monthly_review, write_daily_report
from axon.risk import RiskEngine

AUDIT_SAMPLE = 10  # stocks per group in the after-close bar audit
log = logging.getLogger(__name__)

LIQUIDITY_AT = time(8, 45)
SURVEILLANCE_AT = time(8, 40)  # NSE's ASM/GSM/ESM lists are out by about 08:10
DIGEST_AT = time(8, 30)        # Events: the filings since the last close, for the 08:45 brief
GATE_AT = time(8, 30)  # charter: release gate and paper-LIVE parity before anything trades
STOP_AT = time(15, 50)
FEED_DOWN_ALERT_MIN = 10  # minutes of feed down in market hours before the owner is told
PAUSE_ALERT_SECONDS = 180  # ticks are 20 s apart; a longer gap means the process was frozen  # the day's work is done after the 15:35 post-close step
BRIEF_AT = time(9, 0)
STREAM_AT = time(9, 5)
DATA_READY_AT = time(9, 10)  # charter: no "data ready" by now is a level 3 alarm
POST_CLOSE_AT = time(15, 35)
BACKUP_SELL_AT = time(14, 50)  # charter: intraday still open 5 min after the 14:45 exit -> Risk sells
BACKUP_SELL_END = time(15, 10)
RISK_TEST_EVERY = timedelta(minutes=15)  # charter: Risk's health check, a test proposal every 15 min
MISSED_CYCLES_ALARM = 2        # charter: two missed cycles in a row is a level 2 alarm


class Scheduler:
    def __init__(self, axon: Axon, clock: Callable[[], datetime] = now_ist,
                 sleep: Callable[[float], None] = _time.sleep, telegram=None):
        from axon.telegram_cmds import TelegramCommands

        self.axon = axon
        self.telegram = telegram if telegram is not None else TelegramCommands(axon)
        self.clock = clock
        self.sleep = sleep
        self.threaded_agents = False  # `python -m axon run` sets True: each agent on its own thread
        self._done: set = set()
        self._last_cycle_slot: Optional[datetime] = None
        self._last_watch: Optional[datetime] = None
        self._missed_cycles = 0
        self._risk_tested: Optional[datetime] = None
        from axon.deadman import DeadMan

        self.deadman = DeadMan(getattr(axon.settings, "deadman_url", ""))  # the outside still-alive check
        self._register_agents()

    # ------------------------------------------------------------------ the agents' jobs
    def _register_agents(self) -> None:
        """Give each agent its scheduled jobs (Risk and Compliance get theirs in context.build)."""
        hub = getattr(self.axon, "agents", None)
        if hub is None:
            return
        a = self.axon
        mode_of = lambda p: Mode(p["mode"])  # noqa: E731
        when = lambda p: p.get("now") or self.clock()  # noqa: E731
        hub.register("data",
                     refresh_liquidity=lambda p: a.engine.refresh_liquidity(mode_of(p), when(p)),
                     orb_setups=lambda p: a.orb_planner.refresh(a.angel(), when(p)),
                     start_feed=lambda p: a.start_stream(),
                     feed_status=lambda p: self._feed_status(when(p)),
                     check=lambda p: self._data_check(when(p)),
                     bar_audit=lambda p: self.bar_audit(when(p)),
                     rebuild_universe=lambda p: self.rebuild_universe(when(p)),
                     stop_feed=lambda p: self._stop_feed(when(p)))
        hub.register("trading", cycle=lambda p: self._cycle_summary(a.engine.run_cycle(when(p))),
                     quick_exits=lambda p: "; ".join(a.engine.quick_exits(self.clock(), p.get("symbols") or []))
                     or "nothing to exit",
                     logout=lambda p: a.logout())
        hub.register("analytics",
                     morning_brief=lambda p: self._brief(when(p)),
                     regime=lambda p: self._regime(when(p)),
                     benchmark=lambda p: self.record_benchmark(when(p)),
                     daily_report=lambda p: self._daily_report(when(p)),
                     month_end=lambda p: self._month_end(when(p)))
        hub.register("research", verdicts=lambda p: self._verdicts(when(p)))
        hub.register("peer_review", daily=lambda p: self.peer_review(when(p)),
                     aggregate=lambda p: self._peer_aggregate(when(p)),
                     ai_review=lambda p: self._ai_review(when(p)))
        hub.register("supervisor", release_gate=lambda p: self._release_gate(when(p)))
        hub.register("data", outside_data=lambda p: self._outside_data(when(p)))
        hub.register("events", surveillance=lambda p: self._surveillance(when(p)),
                     poll=lambda p: self._events_poll(when(p)), digest=lambda p: self._events_digest(when(p)))
        hub.register("research", expectations=lambda p: self._expectations(when(p)))
        hub.register("analytics", reconcile=lambda p: self._reconcile(when(p)),
                     weekly_report=lambda p: self._weekly_report(when(p)))
        hub.register("learning", weekly_review=lambda p: self._weekly_review(when(p)))
        self.gate_runner = None  # tests replace the release gate's test run
        self.nse_client = None   # tests replace the NSE client (None: the real one)
        from axon.events_agent import EventWatcher
        from axon.nse_feeds import NseClient, fetch_filings

        self.events = EventWatcher(lambda d: fetch_filings((self.nse_client or NseClient)(), d), self.clock)
        self._events_polled: Optional[datetime] = None
        self._deals_polled: Optional[datetime] = None
        self._deals_seen: set = set()
        self._digest_lines: list = []
        self._feed_down_since: Optional[datetime] = None  # in market hours, for the feed-down alert

    def _ask(self, agent: str, task: str, now: datetime, timeout: float = 600.0, **payload):
        """Hand `task` to `agent` (the Supervisor waits for it, as it always waited for the job)."""
        hub = getattr(self.axon, "agents", None)
        if hub is None:
            raise RuntimeError("agents not installed")
        return hub.ask("supervisor", agent, task, {"now": now, **payload}, timeout=timeout)

    @staticmethod
    def _cycle_summary(result) -> str:
        parts = getattr(result, "parts", None) or []
        return "; ".join(f"{p.part}: {p.status}, {len(p.entries)} in, {len(p.exits)} out" for p in parts) or "no parts"

    def _feed_status(self, now: datetime) -> str:
        a = self.axon
        stream = getattr(a, "_stream", None)
        if stream is None:
            return "feed off"
        import json

        state = stream.state(now)
        a.ledger.beat("feed", now, json.dumps(state))  # for the monitor
        self._feed_alert(now, state)
        self._feed_alarms(now, stream, state)
        slot = now.replace(minute=now.minute - now.minute % a.settings.cycle_minutes, second=0, microsecond=0)
        if slot.minute % 30 == 0:
            market = a.market_data()
            log.info("%s; %s", stream.status(now), market.request_stats())
            lag = getattr(getattr(stream, "builder", None), "lag", None)
            if lag is not None:  # how late prices arrive (30 Dec 2026)
                from axon.stream import lag_line

                got = lag.report()
                log.info(lag_line(got))
                from axon.data_alarms import lag_alarm, raise_alarm

                raise_alarm(a.agents, lag_alarm(got), key=f"lag:{now.date()}")
                if got.get("prices"):
                    a.ledger.log_event(now, "price_delay", json.dumps(got))
        return stream.status(now)

    def _feed_alert(self, now: datetime, state: dict) -> None:
        """Tell the owner when the live feed has been down FEED_DOWN_ALERT_MIN minutes in market
        hours, and when it is back. Stops then wait for the 5-minute cycle, not every price
        (24 Dec 2026: the feed was down from 09:50 to the 12:12 power cut and nobody knew)."""
        a = self.axon
        if not a.calendar.in_session(now):
            self._feed_down_since = None
            return
        if not state.get("up"):
            self._feed_down_since = self._feed_down_since or now
            down = (now - self._feed_down_since).total_seconds() / 60
            if down >= FEED_DOWN_ALERT_MIN:
                a.alerter.send(f"Live price feed down since {self._feed_down_since:%H:%M} ({state.get('reconnects', 0)} "
                               f"reconnects; {state.get('error') or 'no error text'}). Stops are checked on the "
                               "5-minute cycle until it is back.", now, key=f"feed-down:{self._feed_down_since:%Y-%m-%d %H:%M}")
            return
        if self._feed_down_since is not None:
            down = (now - self._feed_down_since).total_seconds() / 60
            if down >= FEED_DOWN_ALERT_MIN:
                a.alerter.send(f"Live price feed back at {now:%H:%M} after {down:.0f} min down.", now,
                               key=f"feed-back:{self._feed_down_since:%Y-%m-%d %H:%M}")
            self._feed_down_since = None

    def _feed_alarms(self, now: datetime, stream, state: dict) -> None:
        """Data alarms on the live feed (axon/data_alarms.py): stale prices, bars not complete."""
        from axon.data_alarms import bars_alarm, raise_alarm, stale_price_alarm

        a = self.axon
        if not a.calendar.in_session(now) or now.time() < time(9, 20):
            return
        builder = getattr(stream, "builder", None)
        newest = builder.newest(now.date()) if builder is not None and hasattr(builder, "newest") else None
        wall = max(now, self.clock())  # the cycle may have run for minutes since `now`
        raise_alarm(a.agents, stale_price_alarm(newest, wall), key=f"stale-price:{now.date()}")
        raise_alarm(a.agents, bars_alarm(state, now), key=f"bars:{now.date()}")

    def _store_check(self, now: datetime) -> Optional[str]:
        """08:45: is the nightly daily store fresh? Level 2 swing alarm if not."""
        from axon.data_alarms import raise_alarm, store_alarm

        a = self.axon
        eng = a.engine
        if eng.daily_store is None:
            return None
        fresh = eng._store_fresh(now.date())
        try:
            last = eng.daily_store.last_day("NIFTY 50") if not fresh else None
        except Exception:  # noqa: BLE001
            last = None
        alarm = store_alarm(fresh, last, getattr(a.settings, "daily_store_path", None))
        raise_alarm(a.agents, alarm, key=f"store:{now.date()}")
        return alarm[2] if alarm else None

    def _surveillance(self, now: datetime) -> str:
        """08:40: NSE's surveillance lists (axon/surveillance.py) into the engine's set, used by every
        part and book; a failed download keeps the last good file, with a level 1 or 2 alarm."""
        from axon import surveillance as sv
        from axon.data_alarms import raise_alarm

        from axon.events_agent import surveillance_events

        a = self.axon
        path = a.settings.surveillance_nse_file
        before = set(a.engine.surveillance)
        ok, note = sv.refresh(a.engine.surveillance, a.settings.surveillance_file, path, now)
        raise_alarm(a.agents, sv.stale_alarm(ok, sv.downloaded_on(path), now.date(), note),
                    key=f"surveillance:{now.date()}", sender="events")
        if ok and before:  # the first download after a start has nothing to compare with
            self._publish(surveillance_events(before, set(a.engine.surveillance), self._follow(),
                                              self._held(), sv.reasons(path), now), now)
        return f"{note}; {len(a.engine.surveillance)} stocks excluded from new entries"

    # ------------------------------------------------------------------ Events agent
    def _follow(self) -> set:
        e = self.axon.engine
        lists = e.intraday_universe + e.universe + list(getattr(e, "swing_universe", None) or [])
        return {i.symbol for i in lists} | self._held()

    def _held(self) -> set:
        return {p.symbol for book in ("paper", "live") for p in self.axon.ledger.open_positions(book)}

    def _publish(self, events: list, now: datetime) -> int:
        """Each EVENT on the board for every agent; a typed event on a held stock to you at once (information)."""
        from axon.events_agent import line

        a = self.axon
        for e in events:
            a.agents.post("events", "event", line(e)[:200], e)
            if e["held"] and e["type"] != "other":  # routine filings (trading window, adverts) stay on the board
                a.alerter.send(f"Event on a stock Axon holds (information; nothing changes by itself): {line(e)}",
                               now, key=f"event:{e['id']}")
        return len(events)

    def _events_poll(self, now: datetime) -> str:
        n = self._publish(self.events.poll(now, self._follow(), self._held()), now)
        deals = self._events_deals(now)
        return (f"{n} new events{deals}" if not self.events.last_error
                else f"event feed failed: {self.events.last_error}{deals}")

    def _events_deals(self, now: datetime, force: bool = False) -> str:
        """NSE's bulk and block deals, every 15 minutes (DEALS_EVERY), as EVENTs."""
        from axon.events_agent import DEALS_EVERY, deal_events
        from axon.nse_feeds import NseClient, fetch_large_deals

        if not getattr(self.axon.settings, "nse_feeds", False):
            return ""
        if not force and self._deals_polled is not None and now - self._deals_polled < DEALS_EVERY:
            return ""
        self._deals_polled = now
        try:
            data = fetch_large_deals((self.nse_client or NseClient)())
        except Exception as exc:  # noqa: BLE001 - deals are information; a miss waits for the next poll
            log.warning("bulk/block deals not read: %s", exc)
            return "; deals feed failed"
        n = self._publish(deal_events(data, self._follow(), self._held(), self._deals_seen, now), now)
        return f"; {n} new deals"

    def _events_tick(self, now: datetime) -> None:
        """Market hours: Events polls NSE's filings every 2 minutes on its own thread (the cycle never
        waits for it), and a feed 5 minutes behind is a level 1 alarm."""
        from axon.data_alarms import raise_alarm
        from axon.events_agent import POLL_EVERY

        hub = self.axon.agents
        if self._events_polled is None or now - self._events_polled >= POLL_EVERY:
            if not (hub.threaded and hub.busy("events")):
                self._events_polled = now
                hub.tell("supervisor", "events", "poll", {"now": now}, quiet=True)
        if now.time() >= time(9, 20):
            started = datetime.combine(now.date(), MARKET_OPEN, IST)
            raise_alarm(hub, self.events.health_alarm(now, started), key=f"events-feed:{now.date()}",
                        sender="events")

    def _missed(self, now: datetime, n: int, why: str) -> None:
        """Count cycles that did not run; two in a row is a level 2 alarm (charter failure table)."""
        if n <= 0:
            return
        self._missed_cycles += n
        if self._missed_cycles >= MISSED_CYCLES_ALARM:
            self.axon.agents.alarm("supervisor", f"{self._missed_cycles} trading cycles in a row did not run ({why})",
                                   "warn", key=f"missed-cycles:{now:%Y-%m-%d %H}")

    def _risk_test(self, now: datetime) -> None:
        """Every 15 minutes a test proposal goes to Risk and Compliance: a buy far too big must
        not be approved, a zero-share order must be blocked, each answered within 2 s. Two
        failures in a row (no answer, or the wrong answer) is a level 3 alarm: "Risk or
        Compliance not answering". Skipped while Trading is busy, so the test never queues
        behind a cycle's real orders."""
        from axon.agents import CHECK_TIMEOUT

        hub = self.axon.agents
        if self._risk_tested is not None and now - self._risk_tested < RISK_TEST_EVERY:
            return
        if hub.threaded and (hub.busy("trading") or hub.busy("risk") or hub.busy("compliance")):
            return
        self._risk_tested = now
        base = {"ts": now.isoformat(), "book": "paper", "mode": "paper", "part": Part.INTRADAY.value,
                "symbol": "AXON-TEST", "side": "BUY", "price": 1_000_000.0, "order_type": "MARKET",
                "reason": "health check (test proposal, never sent)", "add": False, "sector": ""}
        tests = [("risk", {**base, "quantity": 10 ** 9}, lambda d: d in ("reduce", "block")),
                 ("compliance", {**base, "quantity": 0}, lambda d: d == "block")]
        for agent, payload, good in tests:
            why = ""
            for _ in range(2):
                try:
                    got = hub.ask("supervisor", agent, "check_order", payload, timeout=CHECK_TIMEOUT, quiet=True,
                                  alarm_on_timeout=False)
                    decision = got[0] if isinstance(got, (tuple, list)) else got
                    if good(decision):
                        why = ""
                        break
                    why = f"answered '{decision}' to a test proposal that must not pass"
                except Exception as exc:  # noqa: BLE001
                    why = f"no answer within {CHECK_TIMEOUT:g} s ({type(exc).__name__})"
            if why:
                hub.alarm("supervisor", f"{agent.title()} not answering correctly: {why}", "halt",
                          key=f"risk-test:{agent}:{now:%Y-%m-%d %H}")

    def _backup_sells(self, now: datetime) -> None:
        """14:50: intraday trades still open after Trading's 14:45 exit are sold by Risk itself,
        with a level 2 alarm (charter day plan). Waits while Trading is busy (it may be selling)."""
        a, hub = self.axon, self.axon.agents
        if hub.threaded and hub.busy("trading"):
            return
        mode = a.ledger.modes().get(Part.INTRADAY)
        left = a.ledger.open_positions(mode.book, Part.INTRADAY)
        self._done.add(f"backup-sells:{now.date()}")
        if not left:
            return
        hub.alarm("supervisor", f"{len(left)} intraday trade(s) still open at {now:%H:%M}, after the 14:45 exit "
                                f"({', '.join(sorted(p.symbol for p in left))[:300]}); Risk is selling them",
                  "warn", key=f"backup-sells:{now.date()}", part=Part.INTRADAY)
        try:
            out = hub.ask("supervisor", "risk", "backup_sells", {"now": now}, timeout=120)
            log.warning("Risk's 14:50 backup sells: %s", out)
        except Exception as exc:  # noqa: BLE001
            log.exception("Risk's backup sells failed")
            a.alerter.send(f"Risk's 14:50 backup sells failed: {exc}. Intraday trades may still be open.", now,
                           key=f"backup-sells-failed:{now.date()}")

    def _last_close(self, now: datetime) -> datetime:
        day = now.date() - timedelta(days=1)
        while not self.axon.calendar.is_trading_day(day):
            day -= timedelta(days=1)
        return datetime.combine(day, MARKET_CLOSE, IST)

    def _events_digest(self, now: datetime) -> str:
        """08:30: EVENT_DIGEST of the filings since the last close, held stocks first, for the brief."""
        from axon.events_agent import line

        evs = self.events.digest(now, self._last_close(now), self._follow(), self._held())
        self._events_deals(now, force=True)  # the evening's bulk deals, on the board before the brief
        held = [e for e in evs if e["held"]]
        self._digest_lines = ([f"- overnight filings for our stocks: {len(evs)} ({len(held)} on stocks held)"]
                              + [f"  held: {line(e)[:160]}" for e in held[:8]])
        self.axon.agents.post("events", "event.digest", self._digest_lines[0][2:],
                              {"events": evs[:200], "held": len(held)}, recipient="analytics")
        return self._digest_lines[0][2:]

    def _manual_data_check(self, now: datetime) -> Optional[str]:
        """Backlog 10: the files the owner keeps by hand (fundamentals, events) getting old: level 1."""
        from axon.data_alarms import manual_data_alarm, raise_alarm

        a = self.axon
        events = getattr(a.engine, "events", None)
        last = events.horizon()[0] if events is not None else None
        alarm = manual_data_alarm(now.date(), getattr(a.settings, "fundamentals_file", None), last)
        raise_alarm(a.agents, alarm, key=f"manual-data:{now.date()}")
        return alarm[2] if alarm else None

    def _ready_check(self, now: datetime) -> Optional[str]:
        """09:10: the Data agent must have posted "data ready" today; level 3 alarm if not."""
        from axon.data_alarms import data_ready_alarm, raise_alarm

        a = self.axon
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        seen = bool(a.ledger.messages(since=start, kinds=["data.ready"], limit=1))
        alarm = data_ready_alarm(seen, now)
        raise_alarm(a.agents, alarm, key=f"ready:{now.date()}")
        return alarm[2] if alarm else None

    def _data_check(self, now: datetime) -> str:
        from axon.agents import data_check

        hub = self.axon.agents
        r = data_check(self.axon, now)
        if r["ok"]:
            hub.post("data", "data.ready", "data ready", r, recipient="trading")
            return "data ready: " + "; ".join(r["notes"])
        hub.post("data", "data.bad", "data bad: " + "; ".join(r["problems"]), r, recipient="trading")
        hub.alarm("data", "data bad: " + "; ".join(r["problems"]), "warn", key=f"databad:{now.date()}")
        return "data bad: " + "; ".join(r["problems"])

    def _stop_feed(self, now: datetime) -> str:
        a = self.axon
        a.stop_stream()
        if getattr(a, "_stream", None) is not None:
            a.ledger.beat("feed", now, '{"up": false, "off": true}')
        return "feed stopped"

    def _brief(self, now: datetime) -> str:
        text = self.morning_brief(now)
        self.axon.alerter.send(text, now, key=f"brief:{now.date()}")
        self.payday_reminder(now)
        return text.splitlines()[0] if text else ""

    def _regime(self, now: datetime) -> str:
        """Today's market label for Trading and Risk: the swing market filter on the Nifty 50."""
        a = self.axon
        mode = a.ledger.get_mode(Part.SWING)
        if mode is Mode.OFF:
            mode = next((m for m in a.ledger.modes().values() if m is not Mode.OFF), Mode.PAPER)
        label = a.engine.nifty_status(mode, now)
        # charter: the mood label is for information; only the swing strategy's own tested filter decides
        a.agents.post("analytics", "regime", f"{label} (for information)", {"label": label, "information_only": True},
                      recipient="trading")
        return label

    def _daily_report(self, now: datetime) -> str:
        a = self.axon
        path = write_daily_report(a.ledger, now.date(), a.settings.reports_dir, a.settings.monthly_income)
        a.alerter.send(f"Daily report written: {path.name}", now, key=f"report:{now.date()}")
        return path.name

    def _verdicts(self, now: datetime) -> str:
        from axon.agents import research_verdicts

        lines = research_verdicts(self.axon, now)
        self.axon.agents.post("research", "verdict", "pass tests", {"lines": lines}, recipient="learning")
        return "; ".join(lines) or "no part trading"

    def _month_end(self, now: datetime) -> str:
        a = self.axon
        nxt = now.date() + timedelta(days=1)
        while not a.calendar.is_trading_day(nxt):
            nxt += timedelta(days=1)
        if nxt.month == now.month:
            return "not month end"
        month = now.strftime("%Y-%m")
        for book in sorted({m.book for m in a.ledger.modes().values() if m is not Mode.OFF}):
            d = month_end_income(a.ledger, book, month)
            a.alerter.send(f"Income {month} ({book}): net {d.net_profit:+.2f}, payout {d.payout:.2f} — {d.reason}",
                           now, key=f"income:{book}:{month}")
            a.alerter.send(monthly_review(a.ledger, book, month, a.settings.monthly_income), now,
                           key=f"review:{book}:{month}")
        return f"income for {month} sent"

    def _supervise(self, now: datetime) -> None:
        """The Supervisor's own heartbeat, and the agents' health check once a minute."""
        hub = getattr(self.axon, "agents", None)
        if hub is None:
            return
        sup = hub.agents["supervisor"]
        sup.state, sup.task = "working", "schedule"
        sup.since = sup.since or now
        sup.beat()
        if self._last_watch is None or (now - self._last_watch).total_seconds() >= 60:
            self._last_watch = now
            for note in hub.watch(now):
                log.warning(note)
            self._auto_clear_paper(hub, now)
        self.deadman.ping(now, healthy=self._agents_healthy(hub, now))

    def _auto_clear_paper(self, hub, now: datetime) -> None:
        """Paper only: lift today's alarm halts once Risk's all-clear holds (every agent running,
        none stuck, no alarm for ALL_CLEAR_QUIET minutes). LIVE alarm halts wait for /clear."""
        a = self.axon
        if (not a.settings.paper_alarm_auto_clear or a.settings.paper_equals_live
                or not a.ledger.alarm_halts(now.date(), "paper")):
            return
        try:
            verdict = hub.ask("supervisor", "risk", "all_clear", {}, timeout=30, quiet=True)
        except Exception as exc:  # noqa: BLE001
            log.warning("paper all-clear check failed: %s", exc)
            return
        if not verdict.get("ok"):
            return
        n = a.ledger.lift_alarm_halts(now.date(), book="paper")
        if n:
            hub.post("risk", "info", f"paper: {n} alarm halt(s) lifted after the all-clear", verdict)
            from axon.agents import ALL_CLEAR_QUIET

            a.alerter.send(f"Paper trading resumed at {now:%H:%M}: Risk's all-clear holds (all agents running, "
                           f"no alarm for {ALL_CLEAR_QUIET} min), so today's alarm stop is lifted. LIVE would "
                           "wait for /clear.",
                           now, key=f"paper-resume:{now:%Y-%m-%d %H:%M}")

    @staticmethod
    def _agents_healthy(hub, now: datetime) -> bool:
        """Every agent running and none stuck past its job limit (the Supervisor's own test):
        only then does Axon tell the outside check it is alive."""
        from axon.agents import is_stuck

        if not hub.threaded:
            return True
        for a in hub.agents.values():
            if a.name == "supervisor":
                continue
            if not a.alive() or is_stuck(a, now):
                return False
        return True

    def _once(self, key: str) -> bool:
        if key in self._done:
            return False
        self._done.add(key)
        return True

    def tick(self, now: datetime) -> None:
        a = self.axon
        a.ledger.beat("alive", now)
        a.alerter.retry_pending(now)  # alerts Telegram did not take earlier
        self._supervise(now)
        self.telegram.poll(now)  # /kill and /status work at any hour, and before this tick's cycle
        day = now.date()
        if not a.calendar.has_year(day.year) and self._once(f"nocal:{day}"):
            a.alerter.send(f"NSE holiday list for {day.year} is missing. Add it to the holidays file.", now,
                           key=f"nocal:{day}")
        elif day.month == 12 and not a.calendar.has_year(day.year + 1) and self._once(f"nocal-next:{day}"):
            # NSE publishes next year's list in December (22 Dec for 2027); remind daily until it is in
            a.alerter.send(f"NSE holiday list for {day.year + 1} is not in the holidays file yet. Add it from "
                           "NSE's circular before 1 January.", now, key=f"nocal-next:{day}")
        if not a.calendar.is_trading_day(day):
            self._ask("trading", "cycle", now)  # logs the skip once a day
            return
        t = now.time()
        active = {m for m in a.ledger.modes().values() if m is not Mode.OFF}
        if t >= GATE_AT and t < MARKET_CLOSE and active and self._once(f"gate-start:{day}"):
            try:
                log.info(self._morning_gate(now))
                self._parity_check(now)
            except Exception as exc:  # noqa: BLE001
                log.warning("start-of-day release gate failed to run: %s", exc)
        if t >= DIGEST_AT and t < MARKET_CLOSE and active and a.settings.nse_feeds and self._once(f"digest:{day}"):
            try:
                log.info(self._ask("events", "digest", now, timeout=120.0))
            except Exception as exc:  # noqa: BLE001 - the brief goes out without it
                log.warning("overnight event digest failed: %s", exc)
        if t >= SURVEILLANCE_AT and active and self._once(f"surveillance:{day}"):
            try:
                log.info(self._ask("events", "surveillance", now))
            except Exception as exc:  # noqa: BLE001
                log.warning("surveillance lists not refreshed: %s", exc)
        if t >= LIQUIDITY_AT and self._once(f"adtv:{day}"):
            for mode in active:
                try:
                    n = self._ask("data", "refresh_liquidity", now, mode=mode.value)
                    log.info("liquidity refreshed for %d stocks (%s)", n, mode.value)
                except Exception as exc:  # noqa: BLE001
                    a.alerter.send(f"Liquidity refresh failed ({mode.value}): {exc}", now, key=f"adtv:{day}:{mode}")
        if t >= LIQUIDITY_AT and active and self._once(f"manualdata:{day}"):
            try:
                self._manual_data_check(now)
            except Exception as exc:  # noqa: BLE001
                log.warning("manual data check failed: %s", exc)
        if t >= LIQUIDITY_AT and a.ledger.get_mode(Part.SWING) is not Mode.OFF and self._once(f"storecheck:{day}"):
            try:
                self._store_check(now)
            except Exception as exc:  # noqa: BLE001
                log.warning("daily store check failed: %s", exc)
        if (t >= LIQUIDITY_AT and a.orb_planner is not None and a.ledger.get_mode(Part.INTRADAY) in (Mode.PAPER, Mode.LIVE)
                and self._once(f"orb:{day}")):
            try:
                log.info(self._ask("data", "orb_setups", now))
            except Exception as exc:  # noqa: BLE001 - the strategy uses the setups already stored
                a.alerter.send(f"Opening-range setups not refreshed ({exc}); using stored history.", now,
                               key=f"orb:{day}")
        if t >= BRIEF_AT and self._once(f"brief:{day}"):
            try:
                self._ask("analytics", "morning_brief", now)
            except Exception as exc:  # noqa: BLE001
                log.warning("morning brief failed: %s", exc)
        if STREAM_AT <= t < MARKET_CLOSE and active & {Mode.PAPER, Mode.LIVE} and self._once(f"stream:{day}"):
            try:
                if self._ask("data", "start_feed", now):
                    log.info("live feed starting")
            except Exception as exc:  # noqa: BLE001 - trading carries on with price-history requests
                a.alerter.send(f"Live price feed did not start ({exc}); using price-history requests today.", now,
                               key=f"stream:{day}")
        if STREAM_AT <= t < MARKET_CLOSE and active and self._once(f"datacheck:{day}"):
            try:
                self._ask("data", "check", now, timeout=120)  # posts "data ready" or "data bad"
            except Exception as exc:  # noqa: BLE001
                log.warning("morning data check failed: %s", exc)
        if (DATA_READY_AT <= t < MARKET_CLOSE and active & {Mode.PAPER, Mode.LIVE}
                and self._once(f"readycheck:{day}")):
            try:
                self._ready_check(now)
            except Exception as exc:  # noqa: BLE001
                log.warning("data-ready check failed: %s", exc)
        if MARKET_OPEN <= t < MARKET_CLOSE and active and a.settings.nse_feeds:
            self._events_tick(now)
        if time(9, 20) <= t < MARKET_CLOSE and active & {Mode.PAPER, Mode.LIVE}:
            self._risk_test(now)
        if (BACKUP_SELL_AT <= t < BACKUP_SELL_END and a.ledger.modes().get(Part.INTRADAY) in (Mode.PAPER, Mode.LIVE)
                and f"backup-sells:{day}" not in self._done):
            self._backup_sells(now)
        if MARKET_OPEN <= t < MARKET_CLOSE:
            slot = now.replace(minute=now.minute - now.minute % a.settings.cycle_minutes, second=0, microsecond=0)
            if slot != self._last_cycle_slot:
                last, self._last_cycle_slot = self._last_cycle_slot, slot
                hub = a.agents
                step = timedelta(minutes=a.settings.cycle_minutes)
                if last is not None and last.date() == slot.date() and slot - last > step:
                    self._missed(now, int((slot - last) / step) - 1, f"the scheduler was busy until {now:%H:%M}")
                if hub.threaded and hub.busy("trading"):
                    log.warning("cycle %s skipped: the Trading agent is still on the last one", f"{slot:%H:%M}")
                    hub.post("supervisor", "info", f"cycle {slot:%H:%M} skipped: Trading still busy")
                    self._missed(now, 1, "Trading still on the last cycle")
                else:
                    self._missed_cycles = 0
                    try:
                        self._ask("trading", "cycle", now)
                    except Exception as exc:  # noqa: BLE001 - one bad cycle must not stop the day
                        log.exception("trading cycle failed")
                        a.alerter.send(f"Trading cycle error: {exc}", now, key=f"cycle:{now:%Y-%m-%d %H}")
                if getattr(a, "_stream", None) is not None:
                    try:
                        self._ask("data", "feed_status", now, timeout=60)
                    except Exception as exc:  # noqa: BLE001
                        log.warning("feed status not saved: %s", exc)
                if slot.time() >= time(9, 20) and self._once(f"regime:{day}"):
                    try:
                        self._ask("analytics", "regime", now, timeout=120)
                    except Exception as exc:  # noqa: BLE001
                        log.warning("regime label not set: %s", exc)
        if t >= POST_CLOSE_AT and self._once(f"close:{day}"):
            self.post_close(now)

    def morning_brief(self, now: datetime) -> str:
        a = self.axon
        risk = RiskEngine(a.settings, a.ledger)
        lines = [f"Axon morning brief {now:%d %b %Y}",
                 savings_line(a.ledger, a.settings.monthly_income, now.strftime("%Y-%m"))]
        modes = a.ledger.modes()
        for part, mode in modes.items():
            lines.append(f"- {part.value}: {mode.value.upper()}")
        if modes[Part.SWING] is not Mode.OFF:
            lines.append(f"- market filter: {a.engine.nifty_status(modes[Part.SWING], now)}")
        for book in sorted({m.book for m in modes.values() if m is not Mode.OFF}):
            lines.append(f"- {book} book: value {a.ledger.nav(book):,.0f}; {risk.current_brakes(book).describe()}")
            lines.append(f"  open positions: {len(a.ledger.open_positions(book))}")
            for p in a.ledger.open_positions(book, Part.SWING):
                lines.append(f"  swing {p.symbol}: {p.quantity} @ {p.entry_price:.2f}, last {p.last_price:.2f}, "
                             f"stop {p.stop or 0:.2f}, target {p.target or 0:.2f}")
        lines += self._event_lines(now)
        lines += self._digest_lines  # Events: filings since the last close (08:30)
        if a.ledger.kill_switch().get("active"):
            lines.append("- KILL SWITCH IS ON")
        return "\n".join(lines)

    def _event_lines(self, now: datetime) -> list:
        """Known events ahead (axon/events.py), and a warning when the calendar has run out."""
        a = self.axon
        events = getattr(a.engine, "events", None)
        if events is None:
            return []
        day = now.date()
        held = {p.symbol for book in {"paper", "live"} for p in a.ledger.open_positions(book)}
        lines = [f"- {x}" for x in events.upcoming(day, a.calendar, held)]
        last_market, _ = events.horizon()
        if last_market is None or (last_market - day).days < 60:
            lines.append(f"- event calendar: no market event on file after "
                         f"{last_market:%d %b %Y}" if last_market else "- event calendar is empty")
            lines[-1] += " (add RBI, Budget and election dates to data/events.csv)"
        return lines

    def closed_day_note(self, now: datetime, reason: str) -> None:
        """One Telegram line on weekdays the market is closed, so silence never leaves you
        guessing. Weekends stay quiet (Axon is not started on them)."""
        if now.weekday() >= 5:
            return
        nxt = now.date() + timedelta(days=1)
        while not self.axon.calendar.is_trading_day(nxt):
            nxt += timedelta(days=1)
        self.axon.alerter.send(f"Axon checked in {now:%a %d %b}: market closed ({reason}). "
                               f"Next trading day {nxt:%a %d %b}; Axon starts at 08:30.", now,
                               key=f"closed:{now.date()}")

    def payday_reminder(self, now: datetime) -> None:
        """New savings go in on every payday; Axon reminds you and the core invests them."""
        a = self.axon
        payday = a.settings.payday
        if payday <= 0 or now.day < payday:
            return
        month = now.strftime("%Y-%m")
        book = savings_book(a.ledger)
        if a.ledger.deposits(book, month) <= 0:
            a.alerter.send(f"Payday: move this month's savings in and record them (python -m axon deposit {book} "
                           f"AMOUNT). The core invests new money first.", now, key=f"payday:{month}")

    def record_benchmark(self, now: datetime) -> None:
        """Save the Nifty 50 close, so performance can be compared with the index."""
        a = self.axon
        modes = [m for m in a.ledger.modes().values() if m is not Mode.OFF]
        if not modes:
            return
        mode = Mode.PAPER if Mode.PAPER in modes else modes[0]
        try:
            from axon.models import Instrument

            q = a.engine.data_for_mode(mode).quote(Instrument("NIFTY 50", a.settings.nifty_token, "NSE"), now)
            a.ledger.save_benchmark(now.date(), q.price)
        except Exception as exc:  # noqa: BLE001 - the report must still go out
            log.warning("Nifty close not recorded: %s", exc)

    def post_close(self, now: datetime) -> None:
        """15:35, in this order: Analytics (benchmark, daily report), Data (bar audit), Peer review
        (the day's review while the feed is still up, then the check across days), Data (tomorrow's
        stock list), Research (pass
        tests), Compliance (audit of the day's orders), Data (feed off), Trading (broker logout),
        Analytics (month-end income). One failing job never holds up the rest."""
        a = self.axon
        steps = [("analytics", "benchmark"), ("analytics", "daily_report"), ("data", "bar_audit"),
                 ("peer_review", "daily"), ("peer_review", "aggregate")]
        from axon.ai_reviewer import enabled as ai_on

        if ai_on():
            steps.append(("peer_review", "ai_review"))
        steps += [("data", "rebuild_universe"), ("research", "verdicts"), ("data", "outside_data")]
        for agent, task in steps:
            try:
                self._ask(agent, task, now)
            except Exception as exc:  # noqa: BLE001
                log.warning("%s %s failed: %s", agent, task, exc)
                if task == "daily_report":
                    a.alerter.send(f"Daily report failed: {exc}", now, key=f"report:{now.date()}")
        try:
            audit = self._ask("compliance", "audit", now)
            if audit["findings"]:
                a.agents.alarm("compliance", f"audit {audit['day']}: {len(audit['findings'])} order(s) without "
                               f"full approval: " + "; ".join(audit["findings"][:5]), "warn",
                               key=f"audit:{audit['day']}")
            before = audit.get("before_agents", 0)
            a.agents.post("compliance", "audit", f"{audit['orders']} orders checked, "
                          f"{len(audit['findings'])} findings"
                          + (f" ({before} placed before the agents started, not checked)" if before else ""), audit)
        except Exception as exc:  # noqa: BLE001
            log.warning("compliance audit failed: %s", exc)
        for agent, task in (("compliance", "keep_records"), ("compliance", "backup"), ("analytics", "reconcile")):
            try:
                self._ask(agent, task, now)
            except Exception as exc:  # noqa: BLE001
                log.warning("%s %s failed: %s", agent, task, exc)
        try:
            self._ask("data", "stop_feed", now)
        except Exception as exc:  # noqa: BLE001
            log.warning("live feed did not stop cleanly: %s", exc)
        try:
            self._ask("trading", "logout", now)
        except Exception as exc:  # noqa: BLE001
            a.alerter.send(f"API logout failed: {exc}", now, key=f"logout:{now.date()}")
        try:
            self._ask("analytics", "month_end", now)
        except Exception as exc:  # noqa: BLE001
            log.warning("month-end income failed: %s", exc)
        from axon.reconcile import is_last_trading_day_of_week

        if is_last_trading_day_of_week(now.date(), a.calendar):
            for agent, task, timeout in (("analytics", "weekly_report", 600.0), ("research", "expectations", 3600.0),
                                         ("learning", "weekly_review", 600.0)):
                try:
                    self._ask(agent, task, now, timeout=timeout)
                except Exception as exc:  # noqa: BLE001
                    log.warning("%s %s failed: %s", agent, task, exc)
        if self.threaded_agents:  # the real run only: the release gate runs the test suite itself
            try:
                log.info("release gate after the close: %s", self._ask("supervisor", "release_gate", now, timeout=2400.0))
            except Exception as exc:  # noqa: BLE001
                log.warning("release gate failed to run: %s", exc)

    def rebuild_universe(self, now: datetime) -> None:
        """Intraday's stock list for tomorrow (axon/universe_builder.py): NSE and BSE daily files up
        to yesterday. Used from the next start; a failure keeps the current list."""
        a = self.axon
        if a.settings.intraday_universe_file is None:
            return
        try:
            from axon.universe_builder import run as build_universe

            summary = build_universe(a.settings, a.ledger, now.date(), top=a.settings.intraday_universe_top,
                                     market_top=a.settings.market_list_top)
            log.info("intraday universe rebuilt: %s", summary)
        except Exception as exc:  # noqa: BLE001
            log.warning("intraday universe rebuild failed: %s", exc)
            a.alerter.send(f"Intraday stock list not rebuilt ({exc}); tomorrow uses the current list.", now,
                           key=f"universe:{now.date()}")

    def peer_review(self, now: datetime) -> None:
        """End-of-day peer review (axon/peer_review.py): saves the live feed's bars, then compares
        what each book bought with what it passed over. Runs before the feed stops; a failure
        here never holds up the close."""
        a = self.axon
        try:
            from axon.peer_review import run_for_day

            for path in run_for_day(a, now):
                a.alerter.send(f"Peer review written: {path.name}", now, key=f"peer:{path.name}")
                if a.agents is not None:
                    a.agents.post("peer_review", "review", path.name, {"file": str(path)})
        except Exception as exc:  # noqa: BLE001
            log.warning("peer review failed: %s", exc)

    def _peer_aggregate(self, now: datetime) -> str:
        """Peer review across all days so far (axon/peer_aggregate.py). Confirmed or consistent
        patterns go to Learning as advice, each citing the daily reports it rests on; nothing
        changes a setting, a rule or an order."""
        from axon.models import Mode
        from axon.peer_aggregate import findings, run

        a = self.axon
        books = sorted({m.book for m in a.ledger.modes().values() if m is not Mode.OFF})
        lines = []
        for agg in run(a.settings.reports_dir, books):
            found = findings(agg)
            judged = sum(not r["verdict"].startswith("inconclusive") for r in agg["results"])
            line = (f"{agg['book']}: {agg['coverage']['days_with_intraday_outcomes']} days with outcomes, "
                    f"{len(agg['results'])} comparisons, {judged} judged, {len(found)} for Learning")
            lines.append(line)
            if a.agents is not None:
                a.agents.post("peer_review", "review", f"across days: {line}", {"file": agg["path"]})
                for f in found:
                    a.agents.post("peer_review", "finding", f"{f['name']}: {f['verdict']}", f, recipient="learning")
        return "; ".join(lines) or "no daily reports yet"

    # ------------------------------------------------------------------ the agents' other duties
    def _ai_review(self, now: datetime) -> str:
        """Peer review: the optional AI reviewer of the across-days report (advisory)."""
        from axon.ai_reviewer import run

        out = run(self.axon.settings.reports_dir, "paper", now)
        if out.get("file"):
            self.axon.agents.post("peer_review", "review", f"AI review: {Path(out['file']).name}", out,
                                  recipient="learning")
            return Path(out["file"]).name
        return out.get("skipped") or out.get("error", "")

    def _release_gate(self, now: datetime) -> str:
        """Supervisor: run the test suite when the code on disk has changed since its last passing
        run. LIVE orders need a passing run of the code actually running (axon/release_gate.py)."""
        from axon import release_gate as rg

        a = self.axon
        if not a.settings.release_gate:
            return "release gate switched off (AXON_RELEASE_GATE=false)"
        fp = rg.fingerprint()
        if a.ledger.gate_passed(fp):
            line = f"code {fp} unchanged since its passing run"
            a.agents.post("supervisor", "info", f"release gate: {line}")  # the board shows it ran
            return line
        res = rg.run_gate(a.ledger, now, fp, runner=self.gate_runner or rg.run_tests)
        line = f"code {fp}: tests {'passed' if res['passed'] else 'FAILED'} - {res['detail'][:200]}"
        if res["passed"]:
            a.agents.post("supervisor", "info", f"release gate: {line}")
        else:
            # charter: a failed gate is level 3 (no trading on code that fails its tests)
            a.agents.alarm("supervisor", f"release gate: {line}; fix it before the next start", 3, key=f"gate:{fp}")
        return line

    def _morning_gate(self, now: datetime) -> str:
        """Charter, 31 Dec 2026: before any trading, the code that is running must have a passing
        release gate. Runs the tests now if it has none (about 3 minutes). A failure, or code on disk
        that differs from the code loaded, is a level 3 alarm: nothing trades today until fixed."""
        from axon import release_gate as rg

        a = self.axon
        if not a.settings.release_gate:
            return "release gate switched off (AXON_RELEASE_GATE=false)"
        if a.ledger.gate_passed(rg.LOADED):
            return f"code {rg.LOADED}: passed"
        if rg.fingerprint() != rg.LOADED:
            text = (f"release gate: the running code {rg.LOADED} has no passing run and the files changed since "
                    "Axon started; restart Axon so the gate tests the code that runs")
            a.agents.alarm("supervisor", text, 3, key=f"gate-start:{now.date()}")
            return text
        res = rg.run_gate(a.ledger, now, rg.LOADED, runner=self.gate_runner or rg.run_tests)
        line = f"code {rg.LOADED}: tests {'passed' if res['passed'] else 'FAILED'} - {res['detail'][:200]}"
        if res["passed"]:
            a.agents.post("supervisor", "info", f"release gate at the start: {line}")
        else:
            a.agents.alarm("supervisor", f"release gate at the start: {line}", 3, key=f"gate-start:{now.date()}")
        return line

    def _parity_check(self, now: datetime) -> list:
        """Charter: paper equals LIVE. Any difference (axon/parity.py) is a level 2 alarm."""
        from axon.parity import differences, exceptions

        diffs = differences(self.axon.settings)
        for note in exceptions(self.axon.settings):
            self.axon.agents.post("supervisor", "info", f"paper differs from LIVE by the owner's choice: {note}")
        if diffs:
            self.axon.agents.alarm("supervisor", "paper differs from LIVE: " + "; ".join(diffs), 2,
                                   key=f"parity:{now.date()}")
        return diffs

    def _outside_data(self, now: datetime) -> dict:
        """Data: NSE's FII/DII figures and the day's filings for the stocks Axon trades, as facts
        for Research (axon/nse_feeds.py). Nothing here changes a list, a gate or an order."""
        from axon.nse_feeds import collect

        a = self.axon
        if not a.settings.nse_feeds:
            return {"skipped": "NSE feeds switched off (AXON_NSE_FEEDS=false)"}
        symbols = {i.symbol for i in a.engine.intraday_universe + a.engine.universe}
        out = collect(now.date(), symbols, Path(a.settings.db_path).parent, client_factory=self.nse_client)
        if "results_dates" in out:
            a.agents.post("data", "data.ready", f"results calendar: {out['results_dates']} upcoming results meetings, "
                          f"{out['results_new']} new (used from the next start)", out, recipient="research")
        for k in ("flows_error", "filings_error", "results_error"):
            if k in out:
                a.agents.post("data", "data.bad", f"{k.split('_')[0]}: {out[k]}", out)
        if "filings" in out:
            types = ", ".join(f"{k} {v}" for k, v in list(out["filing_types"].items())[:6])
            a.agents.post("data", "data.ready", f"{out['filings']} filings for our stocks ({types})", out,
                          recipient="research")
        if "flows" in out:
            a.agents.post("data", "data.ready", out["flows"], out, recipient="research")
        return out

    def _expectations(self, now: datetime) -> dict:
        """Research (weekly): each paper strategy's recent backtest, for Learning to compare with."""
        from axon.expectations import refresh

        a = self.axon
        parts = [p.value for p, m in a.ledger.modes().items() if m is not Mode.OFF]
        out = refresh(a.settings.reports_dir / "expectations.json", a.settings, now.date(),
                      a.engine.intraday_universe, parts)
        line = "; ".join(f"{p}: {v.get('trades', 0)} trades, avg {v.get('avg_net_pct')}% a trade"
                         if "error" not in v else f"{p}: {v['error']}"
                         for p, v in out.items() if isinstance(v, dict))
        a.agents.post("research", "verdict", f"expectations: {line}", out, recipient="learning")
        return out

    def _reconcile(self, now: datetime) -> dict:
        """Analytics: LIVE fills against Angel One's trade book (axon/reconcile.py)."""
        from axon.reconcile import reconcile

        a = self.axon
        live = any(m is Mode.LIVE for m in a.ledger.modes().values())
        out = reconcile(a.ledger, now.date(), (lambda: a.angel().trade_book()) if live else None)
        if out["problems"]:
            a.agents.alarm("analytics", f"reconciliation {out['day']}: " + "; ".join(out["problems"][:5]), "warn",
                           key=f"reconcile:{out['day']}")
        a.agents.post("analytics", "info", out.get("note") or
                      f"reconciliation: {out['ledger_fills']} LIVE fills, {len(out['problems'])} problems", out)
        return out

    def _weekly_report(self, now: datetime) -> str:
        from axon.reconcile import write_weekly

        path = write_weekly(self.axon.ledger, now.date(), self.axon.calendar, self.axon.settings.reports_dir)
        self.axon.alerter.send(f"Weekly report written: {path.name}", now, key=f"weekly:{path.name}")
        return path.name

    def _weekly_review(self, now: datetime) -> str:
        """Learning: a review after a losing week or a brake event (axon/learning_review.py)."""
        from axon.expectations import load
        from axon.learning_review import maybe_review

        a = self.axon
        path = maybe_review(a.ledger, a.settings, a.calendar, now.date(),
                            load(a.settings.reports_dir / "expectations.json"))
        if path is None:
            return "no losing part and no brake this week: no review needed"
        a.agents.post("learning", "review", path.name, {"file": str(path)})
        a.alerter.send(f"Learning review written: {path.name}", now, key=f"learning:{path.name}")
        return path.name

    def bar_audit(self, now: datetime) -> None:
        """Measure the live feed's bars against Angel One's own candles (a few stocks, after the
        close), so how far the two differ is evidence, not an assumption."""
        a = self.axon
        stream = getattr(a, "_stream", None)
        if stream is None:
            return
        try:
            from axon.stream import audit, audit_json, audit_line

            market = a.market_data()
            base = getattr(market, "base", market)
            # 10 of the large stocks and 10 from the less traded half of the intraday list (30 Dec 2026:
            # the audit had only checked 5 large stocks)
            small = a.engine.intraday_universe[len(a.engine.intraday_universe) // 2:]
            for label, insts in (("large", a.engine.universe), ("smaller", small)):
                result = audit(stream, base, insts, now, sample=AUDIT_SAMPLE)
                result["group"] = label
                a.ledger.log_event(now, "bar_audit", audit_json(result))
                log.info("%s (%s stocks); %s", audit_line(result), label,
                         market.request_stats() if hasattr(market, "request_stats") else "")
            lag = getattr(getattr(stream, "builder", None), "lag", None)
            if lag is not None:
                import json

                from axon.stream import lag_line

                day = lag.day_report()
                log.info(lag_line(day, "today"))
                if day.get("prices"):
                    a.ledger.log_event(now, "price_delay_day", json.dumps(day))
        except Exception as exc:  # noqa: BLE001 - the audit must never hold up the close
            log.warning("bar audit failed: %s", exc)

    def _start_process_beat(self, every: float = 20.0, clock: Callable[[], datetime] = now_ist) -> threading.Event:
        """The 'process' heartbeat, from its own thread: the monitor's "Axon is running". The
        scheduler's own 'alive' beat is written between ticks, and a tick waits for the trading
        cycle; on 29 Dec 2026 cycles of 3-24 minutes (Angel One refusing history) made the monitor
        say "Axon is not running" while it was. The health check still reads 'alive' and 'cycle'."""
        stop = threading.Event()

        def beat() -> None:
            while not stop.is_set():
                try:
                    self.axon.ledger.beat("process", clock())  # wall time: the process is alive now
                except Exception as exc:  # noqa: BLE001 - a missed beat only makes the monitor cautious
                    log.debug("process beat not saved: %s", exc)
                stop.wait(every)

        threading.Thread(target=beat, name="axon-process-beat", daemon=True).start()
        return stop

    def run_day(self, poll_seconds: float = 20.0, stop_at: time = STOP_AT) -> str:
        """Run one trading day, then return so the PC can sleep:
        'closed' at once on weekends and NSE holidays (after one tick, so Telegram commands
        are still read), 'done' after the post-close work at `stop_at` (15:50).
        Windows is kept awake while it runs."""
        from axon.keepawake import allow_sleep, keep_awake

        log.info("Axon scheduler started")
        keep_awake()  # Windows would otherwise sleep after a few idle minutes and stop trading
        last: Optional[datetime] = None
        hub = getattr(self.axon, "agents", None)
        if hub is not None and self.threaded_agents:
            hub.start()
            log.info("agents started: %s", ", ".join(hub.agents))
        process_beat = self._start_process_beat()
        try:
            while True:
                now = self.clock()
                if last is not None and (now - last).total_seconds() > PAUSE_ALERT_SECONDS:
                    gap = (now - last).total_seconds() / 60
                    log.warning("Axon was paused for %.0f minutes (PC asleep or in standby)", gap)
                    if self.axon.calendar.in_session(now) or self.axon.calendar.in_session(last):
                        self.axon.alerter.send(f"Axon was paused for {gap:.0f} minutes ({last:%H:%M} to {now:%H:%M}): "
                                               f"the PC was asleep or in standby. Trading resumes now.", now)
                try:
                    self.tick(now)
                except Exception as exc:  # noqa: BLE001 - keep the loop alive; health check watches it
                    log.exception("scheduler tick failed")
                    self.axon.alerter.send(f"Scheduler error: {exc}", now, key=f"tick:{now:%Y-%m-%d %H}")
                last = self.clock()  # the gap is measured from the end of the work, not its start
                if not self.axon.calendar.is_trading_day(now.date()):
                    reason = self.axon.calendar.closed_reason(now.date())
                    log.info("no trading on %s (%s); stopping until the next start", now.date(), reason)
                    self.closed_day_note(now, reason)
                    return "closed"
                if now.time() >= stop_at:
                    log.info("trading day finished; stopping until the next start")
                    return "done"
                self.sleep(poll_seconds)
        finally:
            process_beat.set()
            if hub is not None and hub.threaded:
                hub.stop()
            allow_sleep()
