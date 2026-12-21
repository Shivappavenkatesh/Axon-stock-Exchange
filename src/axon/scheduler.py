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
"""

from __future__ import annotations

import logging
import time as _time
from datetime import datetime, time, timedelta
from typing import Callable, Optional

from axon.clock import MARKET_CLOSE, MARKET_OPEN, now_ist
from axon.context import Axon
from axon.income import month_end_income, savings_book, savings_line
from axon.models import Mode, Part
from axon.report import monthly_review, write_daily_report
from axon.risk import RiskEngine

log = logging.getLogger(__name__)

LIQUIDITY_AT = time(8, 45)
STOP_AT = time(15, 50)
PAUSE_ALERT_SECONDS = 180  # ticks are 20 s apart; a longer gap means the process was frozen  # the day's work is done after the 15:35 post-close step
BRIEF_AT = time(9, 0)
STREAM_AT = time(9, 5)
POST_CLOSE_AT = time(15, 35)


class Scheduler:
    def __init__(self, axon: Axon, clock: Callable[[], datetime] = now_ist,
                 sleep: Callable[[float], None] = _time.sleep, telegram=None):
        from axon.telegram_cmds import TelegramCommands

        self.axon = axon
        self.telegram = telegram if telegram is not None else TelegramCommands(axon)
        self.clock = clock
        self.sleep = sleep
        self._done: set = set()
        self._last_cycle_slot: Optional[datetime] = None

    def _once(self, key: str) -> bool:
        if key in self._done:
            return False
        self._done.add(key)
        return True

    def tick(self, now: datetime) -> None:
        a = self.axon
        a.ledger.beat("alive", now)
        self.telegram.poll(now)  # /kill and /status work at any hour, and before this tick's cycle
        day = now.date()
        if not a.calendar.has_year(day.year) and self._once(f"nocal:{day}"):
            a.alerter.send(f"NSE holiday list for {day.year} is missing. Add it to the holidays file.", now,
                           key=f"nocal:{day}")
        if not a.calendar.is_trading_day(day):
            a.engine.run_cycle(now)  # logs the skip once a day
            return
        t = now.time()
        active = {m for m in a.ledger.modes().values() if m is not Mode.OFF}
        if t >= LIQUIDITY_AT and self._once(f"adtv:{day}"):
            for mode in active:
                try:
                    n = a.engine.refresh_liquidity(mode, now)
                    log.info("liquidity refreshed for %d stocks (%s)", n, mode.value)
                except Exception as exc:  # noqa: BLE001
                    a.alerter.send(f"Liquidity refresh failed ({mode.value}): {exc}", now, key=f"adtv:{day}:{mode}")
        if (t >= LIQUIDITY_AT and a.orb_planner is not None and a.ledger.get_mode(Part.INTRADAY) in (Mode.PAPER, Mode.LIVE)
                and self._once(f"orb:{day}")):
            try:
                log.info(a.orb_planner.refresh(a.angel(), now))
            except Exception as exc:  # noqa: BLE001 - the strategy uses the setups already stored
                a.alerter.send(f"Opening-range setups not refreshed ({exc}); using stored history.", now,
                               key=f"orb:{day}")
        if t >= BRIEF_AT and self._once(f"brief:{day}"):
            a.alerter.send(self.morning_brief(now), now, key=f"brief:{day}")
            self.payday_reminder(now)
        if STREAM_AT <= t < MARKET_CLOSE and active & {Mode.PAPER, Mode.LIVE} and self._once(f"stream:{day}"):
            try:
                if a.start_stream():
                    log.info("live feed starting")
            except Exception as exc:  # noqa: BLE001 - trading carries on with price-history requests
                a.alerter.send(f"Live price feed did not start ({exc}); using price-history requests today.", now,
                               key=f"stream:{day}")
        if MARKET_OPEN <= t < MARKET_CLOSE:
            slot = now.replace(minute=now.minute - now.minute % a.settings.cycle_minutes, second=0, microsecond=0)
            if slot != self._last_cycle_slot:
                self._last_cycle_slot = slot
                a.engine.run_cycle(now)
                stream = getattr(a, "_stream", None)
                if stream is not None:
                    import json

                    a.ledger.beat("feed", now, json.dumps(stream.state(now)))  # for the monitor
                if stream is not None and slot.minute % 30 == 0:
                    market = a.market_data()
                    log.info("%s; %s", stream.status(now), market.request_stats())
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
        a = self.axon
        self.record_benchmark(now)
        path = write_daily_report(a.ledger, now.date(), a.settings.reports_dir, a.settings.monthly_income)
        a.alerter.send(f"Daily report written: {path.name}", now, key=f"report:{now.date()}")
        self.bar_audit(now)
        self.peer_review(now)
        self.rebuild_universe(now)
        try:
            a.stop_stream()
            if getattr(a, "_stream", None) is not None:
                a.ledger.beat("feed", now, '{"up": false, "off": true}')
        except Exception as exc:  # noqa: BLE001
            log.warning("live feed did not stop cleanly: %s", exc)
        try:
            a.logout()
        except Exception as exc:  # noqa: BLE001
            a.alerter.send(f"API logout failed: {exc}", now, key=f"logout:{now.date()}")
        nxt = now.date() + timedelta(days=1)
        while not a.calendar.is_trading_day(nxt):
            nxt += timedelta(days=1)
        if nxt.month != now.month:
            month = now.strftime("%Y-%m")
            for book in sorted({m.book for m in a.ledger.modes().values() if m is not Mode.OFF}):
                d = month_end_income(a.ledger, book, month)
                a.alerter.send(f"Income {month} ({book}): net {d.net_profit:+.2f}, payout {d.payout:.2f} — {d.reason}",
                               now, key=f"income:{book}:{month}")
                a.alerter.send(monthly_review(a.ledger, book, month, a.settings.monthly_income), now,
                               key=f"review:{book}:{month}")

    def rebuild_universe(self, now: datetime) -> None:
        """Intraday's stock list for tomorrow (axon/universe_builder.py): NSE and BSE daily files up
        to yesterday. Used from the next start; a failure keeps the current list."""
        a = self.axon
        if a.settings.intraday_universe_file is None:
            return
        try:
            from axon.universe_builder import run as build_universe

            summary = build_universe(a.settings, a.ledger, now.date(), top=a.settings.intraday_universe_top)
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
        except Exception as exc:  # noqa: BLE001
            log.warning("peer review failed: %s", exc)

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
            result = audit(stream, getattr(market, "base", market), a.engine.universe, now)
            a.ledger.log_event(now, "bar_audit", audit_json(result))
            log.info("%s; %s", audit_line(result), market.request_stats() if hasattr(market, "request_stats") else "")
        except Exception as exc:  # noqa: BLE001 - the audit must never hold up the close
            log.warning("bar audit failed: %s", exc)

    def run_day(self, poll_seconds: float = 20.0, stop_at: time = STOP_AT) -> str:
        """Run one trading day, then return so the PC can sleep:
        'closed' at once on weekends and NSE holidays (after one tick, so Telegram commands
        are still read), 'done' after the post-close work at `stop_at` (15:50).
        Windows is kept awake while it runs."""
        from axon.keepawake import allow_sleep, keep_awake

        log.info("Axon scheduler started")
        keep_awake()  # Windows would otherwise sleep after a few idle minutes and stop trading
        last: Optional[datetime] = None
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
            allow_sleep()
