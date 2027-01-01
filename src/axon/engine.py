"""The trading cycle. Order of work, every cycle, for every part that is switched on:

1. Skip weekends and NSE holidays (one log line a day).
2. Load real prices for the part's mode. Missing or stale prices in PAPER/LIVE: skip the
   cycle and alert. Never substitute random prices.
3. Mark positions to market and update the portfolio brakes.
4. Check exits for every open position (stop, target, trail, time stop, forced exit,
   -15% brake) before any new buy.
5. Intraday daily loss stop.
6. New entries: window, market filter, risk-engine approval, sizing, cost test, order.

Swing makes its daily decisions (entries, trail, time stop) once a day at its decision
time; its stops and targets are checked on every cycle. The core makes one decision a
day (see strategies/core.py) and is never touched by the brakes.
Every fill is recorded as a position, with its costs and estimated tax.
"""

from __future__ import annotations

import json
import logging
import math
import time
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time as dtime, timedelta
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from axon.alerts import Alerter
from axon.clock import IST, TradingCalendar, parse_hhmm
from axon.config import Settings
from axon.costs import CostModel
from axon.evaluation import pass_test
from axon.lab import held_instruments
from axon.ledger import Ledger
from axon.market_data import DataGuard, DataUnavailable, MarketData, closed_candles
from axon.market_filter import FilterState, drawdown_from_peak, fetch_intraday_filter, nifty_trend
from axon.models import (IMPLEMENTED_PARTS, Candle, Instrument, Mode, OrderIntent, Part, Position, Product, Quote,
                         Side, Signal)
from axon.risk import SATELLITES, RiskEngine
from axon.sizing import size_position
from axon.strategies.base import MarketView
from axon.strategies.core import (CoreAssets, StockCandidate, class_drift, failed_twice, load_core_assets,
                                  load_fundamentals, passes_screen, plan_core)
from axon.universe import adtv_from_daily, eligible, tier_for

log = logging.getLogger(__name__)

NIFTY_STORE_SYMBOL = "NIFTY 50"  # the Nifty's name in the nightly daily store (axon/history.py NIFTY)
REFRESH_GIVE_UP_AFTER = 5  # consecutive history refusals before the pre-open refresh stops
# A start after 09:00 (PC off overnight, a crash) must not hold up the feed and the first cycles:
# on 29 Dec 2026 the catch-up refresh ran 20+ minutes on Angel One refusals. A 20-day average
# barely moves in a few days, so a late start uses the stored figures when they are this fresh.
LATE_START_AFTER = dtime(9, 0)
LIQUIDITY_STALE_DAYS = 7
# Angel One refuses candle requests well under its documented limits ("Access denied because of
# exceeding access rate"). Off-hours (25 Nov 2026) about 1 in 4 at random; in market hours
# (26 Nov 2026) in runs, sometimes after only 2 requests. So a refused candidate is tried once
# more at the back of the queue, every few refusals in a row the scan pauses to let the broker's
# window clear, and the scan stops on a time budget, leaving the rest of the 5-minute cycle free.
# Held positions never wait on candles: their exits run on the quote (see IntradayVwapStrategy).
SCAN_PAUSE_AFTER = 3       # refusals in a row before the scan pauses
SCAN_PAUSE_SECONDS = 15.0  # length of that pause
SCAN_GIVE_UP_AFTER = 9     # refusals in a row (after two pauses) before a cycle stops scanning
SCAN_TRIES = 2             # attempts per candidate per cycle
SCAN_BUDGET_SECONDS = 150  # time a cycle may spend fetching candidate candles
SCAN_COVERAGE_CHECK = "scan_coverage"  # the data-check row each intraday scan leaves (29 Dec 2026)
SCAN_FULL_SHARE = 0.95     # a scan that reaches this share of its candidates counts as complete
# A buy squeezed by the sleeve's remaining room to under this share of its planned size is skipped:
# a token position (26 Nov 2026: 1 HEROMOTOCO share) adds costs and a slot, not exposure.
MIN_SHARE_OF_PLAN = 0.5


def _refusal(exc: Exception) -> str:
    """A short, readable reason for a failed data request."""
    text = str(exc)
    low = text.lower()
    if "exceeding access rate" in low or "too many requests" in low or "ab1021" in low:
        return "refused by Angel One (exceeding access rate)"
    if "timed out" in low or "max retries" in low:
        return "no answer from Angel One (timeout)"
    return text[:160]
# Intraday entries need the price above VWAP. One batch of quotes gives every stock's price and
# the day's average traded price (the exchange's VWAP), so 5-minute candles - the requests Angel
# One refuses - are fetched only for stocks at or near their VWAP. The margin keeps stocks whose
# candle VWAP could still be under the price (it leaves out the forming candle).
SCREEN_MARGIN = 0.005


def _near_or_above_vwap(quote: Quote) -> bool:
    return not quote.vwap or quote.price > quote.vwap * (1 - SCREEN_MARGIN)


def _above_vwap(quote: Quote) -> float:
    return quote.price / quote.vwap - 1 if quote.vwap else 0.0



def top_pick_evidence(path, part: Part) -> str:
    """'' while the top-pick size-up may stay on; otherwise the reason it is off. Reads the peer
    review's across-days aggregate: off when a top-5 comparison for this part is confirmed worse,
    or has 20+ days with the top 5 on average no better than the other signals."""
    try:
        agg = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""   # no aggregate yet: the test runs
    want = "intraday" if part is Part.INTRADAY else "swing"
    for r in agg.get("results", []):
        if r.get("part") != want or not str(r.get("name", "")).endswith("top 5 vs other signals"):
            continue
        whole = r.get("whole") or {}
        verdict = str(r.get("verdict", ""))
        if verdict.endswith("(worse)"):
            return f"{r['name']}: {verdict}"
        if whole.get("n", 0) >= agg.get("min_days", 20) and (whole.get("mean") or 0.0) <= 0.0:
            return f"{r['name']}: top 5 no better over {whole['n']} days ({whole.get('mean', 0.0):+.2f})"
    return ""


@dataclass
class PartResult:
    part: str
    mode: str
    status: str = "ok"
    exits: List[str] = field(default_factory=list)
    entries: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)
    brakes: str = ""
    market_filter: str = ""
    lab: List[str] = field(default_factory=list)  # what the lab book did (axon/lab.py)


@dataclass
class CycleResult:
    ts: str
    status: str
    parts: List[PartResult] = field(default_factory=list)
    reason: str = ""


@dataclass(frozen=True)
class PartRules:
    risk_pct: float
    capital_cap_pct: float
    adtv_cap_pct: float


class Engine:
    def __init__(self, *, settings: Settings, ledger: Ledger, calendar: TradingCalendar,
                 strategies: Dict[Part, object], data_for_mode: Callable[[Mode], MarketData],
                 broker_for_mode: Callable[[Mode], object], alerter: Alerter, universe: Sequence[Instrument],
                 surveillance: Optional[Set[str]] = None, filter_override: Optional[Callable] = None,
                 core_assets: Optional[CoreAssets] = None, lab=None, events=None,
                 intraday_universe: Optional[Sequence[Instrument]] = None,
                 swing_universe: Optional[Sequence[Instrument]] = None, daily_store=None):
        self.s = settings
        self.lab = lab  # the no-limits lab book beside PAPER and LIVE (axon/lab.py), or None
        self.ledger = ledger
        self.calendar = calendar
        self.strategies = strategies
        self.data_for_mode = data_for_mode
        self.broker_for_mode = broker_for_mode
        self.alerter = alerter
        self.universe = list(universe)
        # intraday's own wider list (settings.intraday_universe_file); swing and core keep `universe`
        self.intraday_universe = list(intraday_universe) if intraday_universe else self.universe
        # swing's own list (settings.swing_universe_file: the market list, owner 29 Dec 2026)
        self.swing_universe = list(swing_universe) if swing_universe else self.universe
        # the nightly daily candles of every swing stock (axon/daily_store.py), or None
        self.daily_store = daily_store
        self._store_day: Optional[Tuple[date, bool]] = None
        self.surveillance = surveillance if surveillance is not None else set()  # refreshed in place (08:40)
        self.events = events  # known-event calendar (axon/events.py), or None
        self.risk = RiskEngine(settings, ledger, self.surveillance, events, calendar)
        self.guard = DataGuard(settings.stale_after_seconds)
        self._filter_override = filter_override
        self.core_assets = core_assets if core_assets is not None else load_core_assets(settings.core_assets_file)
        self._sectors = {i.symbol: i.sector for i in self.intraday_universe}
        self._sectors.update({i.symbol: i.sector for i in self.swing_universe if i.sector})
        self._sectors.update({i.symbol: i.sector for i in self.universe})
        self._daily_cache: Dict[Tuple[str, str, date, int], List[Candle]] = {}
        self._scan_offset = 0  # where the next candidate scan starts (rotates through the universe)
        # stocks outside the lists that are moving today (axon/movers.py), for the lab book only:
        # a callable (now, exclude) -> [Mover], set by axon/context.py when the live feed runs
        self.movers: Optional[Callable] = None
        self._top_pick_cache: Dict[Part, Tuple[date, float]] = {}
        # what each feed stock is doing today: a callable (now) -> {symbol: {"change", "value", "pace"}},
        # recorded with each signal so the peer review can test which of them pick better (30 Dec 2026)
        self.today: Optional[Callable] = None
        self._last_coverage = (0, 0)  # the last intraday scan: (stocks reached, stocks it had)
        self._last_scan: Dict[str, Dict] = {"status": {}, "prices": {}}  # the last candidate load (decisions.py)
        self._monotonic = time.monotonic  # replaceable in tests
        self._sleep = time.sleep
        from axon.diskspace import free_gb

        self._free_gb = free_gb  # replaceable in tests
        # the Risk and Compliance agents' check on every order (axon/agents.py OrderGate); set by
        # context.build. None (an engine built by hand) places orders without the agents.
        self.gate = None
        # the price watch (axon/price_watch.py) when the live feed runs: told the levels after each cycle
        self.price_watch = None

    # ------------------------------------------------------------------ entry point
    def run_cycle(self, now: datetime) -> CycleResult:
        self.ledger.beat("cycle_start", now)
        reason = self.calendar.closed_reason(now.date())
        if reason:
            self._log_once_per_day(now, "skip_day", f"No trading on {now.date()}: {reason}")
            return CycleResult(now.isoformat(), "skipped", reason=reason)
        if not self.calendar.in_session(now):
            return CycleResult(now.isoformat(), "outside session")
        result = CycleResult(now.isoformat(), "ok")
        self._check_disk(now)
        self._mark_all_holdings(now)
        for part, mode in self.ledger.modes().items():
            if mode is Mode.OFF or part not in IMPLEMENTED_PARTS or part not in self.strategies:
                continue
            try:
                if part is Part.CORE:
                    result.parts.append(self._run_core(mode, now))
                else:
                    result.parts.append(self._run_part(part, mode, now))
            except Exception as exc:  # noqa: BLE001 - one part failing must not stop the others
                log.exception("part %s failed", part.value)
                self.alerter.send(f"{part.value} ({mode.value}) cycle error: {exc}", now,
                                  key=f"error:{part.value}:{now:%Y-%m-%d %H}")
                result.parts.append(PartResult(part.value, mode.value, status=f"error: {exc}"))
        self.ledger.beat("cycle", now, ", ".join(f"{p.part}:{p.status}" for p in result.parts))
        # one line per cycle for the monitor's live cycle feed
        self.ledger.log_event(now, "cycle", json.dumps({p.part: {"status": p.status, "entries": len(p.entries),
                                                                 "exits": len(p.exits), "filter": p.market_filter,
                                                                 "skipped": p.skipped[:5]}
                                                        for p in result.parts}))
        for p in result.parts:
            log.info("cycle %s %s/%s: %s; entries %d, exits %d%s", now.strftime("%H:%M"), p.part, p.mode, p.status,
                     len(p.entries), len(p.exits), f"; {p.market_filter}" if p.market_filter else "")
            for line in p.entries + p.exits:
                log.info("  %s", line)
            if p.lab:
                log.info("  lab: %d entries and exits (python -m axon lab)",
                         sum(1 for x in p.lab if x.startswith(("lab: BUY", "lab: SELL"))))
                for line in p.lab:
                    log.debug("  %s", line)
        self.refresh_watch()
        return result

    # ------------------------------------------------------------------ the price watch
    WATCHED_PARTS = (Part.INTRADAY, Part.SWING)  # the core has no stops

    def watch_levels(self) -> List[Tuple[str, "Level"]]:
        """(token, stop) of every open swing and intraday position, in every book that trades
        and in the lab: what the price watch compares each live price with.

        Stops only, not targets (research/stop_timing.py, 23 Dec 2026, 138,243 trades 2020-26):
        waiting for the 5-minute check costs a stop 0.1-0.3% on average and up to 8% in a jump,
        but a target gains about as much by waiting (the price runs on past it), so the targets
        stay with the cycle."""
        from axon.price_watch import Level

        out = []
        books = sorted({m.book for p, m in self.ledger.modes().items() if m is not Mode.OFF and p in self.WATCHED_PARTS})
        sources = [(self.ledger, b) for b in books] + ([(self.lab.ledger, "lab")] if self.lab is not None else [])
        for ledger, book in sources:
            for part in self.WATCHED_PARTS:
                for p in ledger.open_positions(book, part):
                    out.append((p.token, Level(p.symbol, p.stop, None)))
        return out

    def refresh_watch(self) -> None:
        if self.price_watch is not None:
            try:
                self.price_watch.set_levels(self.watch_levels())
            except Exception as exc:  # noqa: BLE001 - the 5-minute cycle still checks every stop
                log.warning("price watch levels not set: %s", exc)

    def quick_exits(self, now: datetime, symbols: Sequence[str]) -> List[str]:
        """The price watch saw a stop or target crossed: run the strategy's own exit rules for
        those stocks now, on their latest live price, instead of at the next 5-minute cycle. Only
        price rules can fire here (no candles in the view); every order goes through Risk and
        Compliance as in the cycle. The lab is checked the same way, so it stays comparable."""
        out: List[str] = []
        watch = self.price_watch
        if watch is None or not self.calendar.in_session(now) or self.calendar.closed_reason(now.date()):
            return out
        quotes = {}
        for sym in symbols:
            px = watch.latest(sym, now)
            if px is not None:
                quotes[sym] = Quote(sym, px, now)
        if not quotes:
            return out
        view = MarketView(now=now, quotes=quotes, intraday={})
        for part, mode in self.ledger.modes().items():
            strategy = self.strategies.get(part)
            if part not in self.WATCHED_PARTS or mode is Mode.OFF or strategy is None:
                continue
            positions = [p for p in self.ledger.open_positions(mode.book, part) if p.symbol in quotes]
            for r in strategy.exits(positions, view):
                p = next((x for x in positions if x.id == r.position_id), None)
                if p is not None:
                    out.append(self._exit(p, f"{r.reason} [price watch]", quotes[p.symbol], mode, now,
                                          quantity=r.quantity, meta=r.meta))
            if self.lab is not None and mode in (Mode.PAPER, Mode.LIVE):
                try:
                    out.extend(self.lab.exits(strategy, part, view, now))
                except Exception as exc:  # noqa: BLE001 - the lab must never stop the paper book
                    log.warning("lab quick exits failed for %s: %s", part.value, exc)
        for line in out:
            log.info("price watch: %s", line)
        if out:
            self.ledger.log_event(now, "price_watch", json.dumps({"symbols": sorted(quotes), "exits": out})[:2000])
        self.refresh_watch()
        return out

    def backup_intraday_sells(self, now: datetime) -> List[str]:
        """Risk's fallback after the 14:45 forced exit (charter day plan): any intraday trade still
        open in the paper or LIVE book is sold now, on its latest live price (else its last mark).
        The sells go through Compliance like any exit; the lab is left to its own cycle."""
        out: List[str] = []
        for part, mode in self.ledger.modes().items():
            if part is not Part.INTRADAY or mode not in (Mode.PAPER, Mode.LIVE):
                continue
            for p in self.ledger.open_positions(mode.book, part):
                px = self.price_watch.latest(p.symbol, now) if self.price_watch is not None else None
                px = px or p.last_price or p.entry_price
                out.append(self._exit(p, "forced exit (Risk's 14:50 backup sell)", Quote(p.symbol, px, now),
                                      mode, now))
        if out:
            self.ledger.log_event(now, "backup_sells", json.dumps(out)[:2000])
        return out

    def _mark_all_holdings(self, now: datetime) -> None:
        """Fresh prices for every open position, every cycle. Each part also prices what it
        needs, but the core decides only once a day, so without this its holdings (60% of
        the book) would keep their 10:00 prices, and the book value and the brakes with them."""
        books = {}
        for mode in self.ledger.modes().values():
            if mode is not Mode.OFF:
                books.setdefault(mode.book, mode)
        for book, mode in books.items():
            held = self.ledger.open_positions(book)
            if not held:
                continue
            try:
                quotes, _ = self._load(self.data_for_mode(mode), [self._instrument_for(p) for p in held], now,
                                       required=False, book=book, intraday=False)
            except Exception as exc:  # noqa: BLE001 - parts price their own holdings anyway
                log.warning("could not refresh holding prices for %s: %s", book, exc)
                continue
            if quotes:
                self._corporate_actions(self.ledger, book, quotes, now)
                self.ledger.update_marks({s: q.price for s, q in quotes.items()}, book=book, ts=now)

    def _check_disk(self, now: datetime) -> None:
        from axon.diskspace import LOW_GB, message

        path = self.s.db_path
        if str(path) == ":memory:":
            return
        free = self._free_gb(path)
        if free is not None and free < LOW_GB:
            log.warning(message(path, free))
            self.alerter.send(message(path, free), now, key=f"disk:{now:%Y-%m-%d %H}")

    def _corporate_actions(self, ledger: Ledger, book: str, quotes: Dict[str, Quote], now: datetime) -> None:
        """Adjust held positions for a bonus issue or split before their stops are checked
        (axon/corporate_actions.py). Must run before the new prices are stored as marks."""
        from axon.corporate_actions import big_move, detect

        for p in ledger.open_positions(book):
            q = quotes.get(p.symbol)
            if q is None or not p.last_price:
                continue
            adj = detect(p.last_price, q.price)
            if adj is not None:
                done = ledger.adjust_for_corporate_action(p.id, adj.qty_num, adj.qty_den, now, adj.label)
                (q0, q1), (e0, e1), (s0, s1) = done["quantity"], done["entry"], done["stop"]
                text = (f"{p.symbol} ({book} {p.part.value}): price {p.last_price:,.2f} -> {q.price:,.2f} matches a "
                        f"{adj.label}. Position adjusted, not sold: {q0} -> {q1} shares, entry {e0:,.2f} -> {e1:,.2f}"
                        + (f", stop {s0:,.2f} -> {s1:,.2f}" if s0 is not None else "")
                        + ". Check NSE's corporate announcement for the ratio.")
                log.warning(text)
                if book != "lab":
                    self.alerter.send(text, now, key=f"corpaction:{book}:{p.id}:{now.date()}")
            elif big_move(p.last_price, q.price) and book != "lab":
                self.alerter.send(f"{p.symbol} ({book} {p.part.value}) moved from {p.last_price:,.2f} to "
                                  f"{q.price:,.2f} and it matches no bonus or split ratio: the stop rules "
                                  f"apply. Check for news.", now, key=f"bigmove:{book}:{p.id}:{now.date()}")

    @staticmethod
    def _adjusted_daily(daily: Dict[str, List[Candle]], positions: Sequence[Position]) -> Dict[str, List[Candle]]:
        """Daily history of a position adjusted for a bonus or split, on the new price scale."""
        from axon.corporate_actions import adjust_candles

        out = dict(daily)
        for p in positions:
            actions = p.meta.get("corporate_actions") if p.meta else None
            if actions and p.symbol in out:
                out[p.symbol] = adjust_candles(out[p.symbol], actions)
        return out

    def _log_once_per_day(self, now: datetime, kind: str, message: str) -> None:
        if not any(e["ts"][:10] == now.date().isoformat() for e in self.ledger.events(kind)):
            self.ledger.log_event(now, kind, message)
            log.info(message)

    # ------------------------------------------------------------------ daily decisions
    def _decision_key(self, part: Part, book: str) -> str:
        return f"decision:{part.value}:{book}"

    def decided_today(self, part: Part, book: str, now: datetime) -> bool:
        last = self.ledger.last_beat(self._decision_key(part, book))
        return last is not None and last.astimezone(IST).date() == now.astimezone(IST).date()

    def _mark_decided(self, part: Part, book: str, now: datetime) -> None:
        self.ledger.beat(self._decision_key(part, book), now)

    # ------------------------------------------------------------------ swing and intraday
    def _run_part(self, part: Part, mode: Mode, now: datetime) -> PartResult:
        res = PartResult(part.value, mode.value)
        book = mode.book
        strategy = self.strategies[part]
        capital = self.ledger.nav(book)
        if capital <= 0:
            self.alerter.send(f"{mode.value} book has no money. Record a deposit before {part.value} can trade.",
                              now, key=f"nomoney:{book}:{now.date()}")
            res.status = "no capital"
            return res

        uses_daily = part is Part.SWING
        decision = uses_daily and strategy.entry_window_open(now) and not self.decided_today(part, book, now)
        source = self.data_for_mode(mode)
        positions = self.ledger.open_positions(book, part)
        lab = self.lab if mode in (Mode.PAPER, Mode.LIVE) else None
        halted = not uses_daily and self.ledger.is_halted(book, part, now.date())
        if uses_daily:
            entry_possible = window = decision
        else:
            window = strategy.entry_window_open(now)
            entry_possible = window and not halted
        candidates = self.candidates(part) if entry_possible or (lab is not None and window) else []
        once_per_day = getattr(strategy, "once_per_day", False)
        entered = (self.ledger.symbols_entered_today(book, part, now.astimezone(IST).date())
                   if candidates and once_per_day else set())

        # 2. real prices, checked. The Nifty 50 quote doubles as the exchange-status check:
        #    no fresh index price means no trading this cycle.
        try:
            self._probe_exchange(source, now)
            held = [self._instrument_for(p) for p in positions]
            quotes, candles = self._load(source, held, now, required=True, book=book, intraday=not uses_daily)
            screen = strategy.candle_screen(now) if hasattr(strategy, "candle_screen") else None
            c_quotes, c_candles = self._load(source, candidates, now, required=False, book=book,
                                             intraday=not uses_daily, screen=screen)
            scan_info = self._last_scan if candidates else {}
        except DataUnavailable as exc:
            res.status = "skipped: no fresh data"
            self.ledger.record_data_check(now, book, "*", "fetch", False, str(exc))
            self.alerter.send(f"{part.value} ({mode.value}) skipped a cycle: prices unavailable or stale ({exc}). "
                              f"No orders placed.", now, key=f"data:{book}:{part.value}:{now:%Y-%m-%d %H}")
            return res
        quotes.update(c_quotes)
        candles.update(c_candles)
        lab_held = []
        if lab is not None:
            lab_held = held_instruments(lab, part, [i.symbol for i in held] + list(c_quotes))
            if lab_held:
                try:  # the lab never stops the paper book: its own prices are best effort
                    l_quotes, l_candles = self._load(source, lab_held, now, required=False, book=book,
                                                     intraday=not uses_daily, screen=lambda s, q: True)
                    quotes.update(l_quotes)
                    candles.update(l_candles)
                except Exception as exc:  # noqa: BLE001
                    log.warning("lab prices unavailable: %s", exc)
        daily: Dict[str, List[Candle]] = {}
        if decision:
            daily = self._load_daily(source, held + [i for i in candidates if i.symbol in c_quotes]
                                     + [i for i in lab_held if i.symbol in quotes], now, book,
                                     strategy.history_needed())
            daily = self._adjusted_daily(daily, positions)
        view = MarketView(now=now, quotes=quotes, intraday=candles, daily=daily, decision=decision,
                          candidates=[i.symbol for i in candidates])

        # 3. marks and brakes (a bonus or split is adjusted first, or it reads as a crash)
        self._corporate_actions(self.ledger, book, quotes, now)
        self.ledger.update_marks({s: q.price for s, q in quotes.items()}, book=book, ts=now)
        brakes = self.risk.evaluate_brakes(book, now)
        res.brakes = brakes.describe()
        stops = self.risk.money_stops_apply(book)
        if brakes.level > 0:
            self.alerter.send(f"Brake ({book}): {brakes.describe()}" + ("" if stops else
                              ". LIVE would apply it; paper keeps trading as normal."), now,
                              key=f"brake:{book}:{brakes.level}:{now.date()}")
        if not stops:
            if brakes.level > 0:
                res.brakes += " (LIVE only; not applied in paper)"
            brakes = self.risk.unbraked(brakes)

        # 4. exits first
        positions = self.ledger.open_positions(book, part)
        requests = {r.position_id: r for r in strategy.exits(positions, view)}
        if part is Part.INTRADAY:
            # an intraday position from an earlier day means Axon was down at the forced exit
            # (2 Dec 2026: the PC lost power at 11:41). It closes on the first cycle; in LIVE the
            # broker has already squared it off, so the alert asks for a check against Angel One.
            from axon.models import ExitRequest

            today = now.astimezone(IST).date()
            for p in positions:
                opened = p.entry_ts.astimezone(IST).date()
                if opened < today:
                    requests[p.id] = ExitRequest(p.id, f"intraday position left open from {opened:%d %b} "
                                                       "(Axon was down at the forced exit)")
                    self.alerter.send(f"{p.symbol} ({book} intraday) was still open from {opened:%d %b}: Axon was "
                                      f"not running at the forced exit. Closing it now"
                                      + ("; check Angel One's order book, the broker squares off MIS "
                                         "positions itself" if book == "live" else "") + ".",
                                      now, key=f"carried:{book}:{p.id}")
        if part in SATELLITES and not stops:
            would = self.risk.profit_lock_reason(book, part, now, self.ledger.nav(book))
            if would:
                self.alerter.send(f"{part.value.capitalize()} ({book}): {would}. LIVE would sell and stop for "
                                  "the day; paper keeps trading.", now,
                                  key=f"profit-lock-would:{book}:{part.value}:{now.date()}")
        if part in SATELLITES and stops:
            lock = self.risk.check_daily_profit_lock(book, part, now, self.ledger.nav(book))
            if lock:
                from axon.models import ExitRequest

                for p in positions:
                    if p.id not in requests or requests[p.id].quantity is not None:
                        requests[p.id] = ExitRequest(p.id, f"{lock}: exit for the day")
                self.alerter.send(f"{part.value.capitalize()} ({book}): {lock}. Selling its "
                                  f"{len(positions)} position(s) and stopping for the rest of the day.",
                                  now, key=f"profit-lock:{book}:{part.value}:{now.date()}")
        if brakes.close_satellites and part in SATELLITES:
            from axon.models import ExitRequest

            for p in positions:
                if p.id not in requests or requests[p.id].quantity is not None:
                    requests[p.id] = ExitRequest(p.id, "-15% portfolio brake: closing satellites")
        for p in positions:
            if p.id in requests:
                r = requests[p.id]
                res.exits.append(self._exit(p, r.reason, quotes.get(p.symbol), mode, now, quantity=r.quantity,
                                            meta=r.meta))
        if lab is not None:
            try:
                lab.ensure_funded(now)
                self._corporate_actions(lab.ledger, "lab", quotes, now)
                lab.mark(quotes, now)
                res.lab.extend(lab.exits(strategy, part, view, now))
            except Exception as exc:  # noqa: BLE001 - the lab must never stop the paper book
                log.warning("lab exits failed for %s: %s", part.value, exc)

        # 5. daily profit target, then the intraday daily loss stop
        capital = self.ledger.nav(book)
        gate = ""  # the first rule that stops the paper book entering this cycle
        if part in SATELLITES and self.risk.profit_locked(book, part, now.astimezone(IST).date()):
            res.skipped.append(f"{part.value}: daily profit target reached, done for the day")
            gate = f"{part.value}: daily profit target reached"
        elif part is Part.INTRADAY and not stops:
            would = self.risk.intraday_day_loss_reason(book, now, capital)
            if would:
                self.alerter.send(f"Intraday ({book}) passed its {self.s.intraday.daily_loss_stop_pct}% day loss "
                                  f"limit ({would}). LIVE would stop here; paper keeps trading.", now,
                                  key=f"halt-would:{book}:{now.date()}")
        elif part is Part.INTRADAY and self.risk.check_intraday_daily_stop(book, now, capital):
            self.alerter.send(f"Intraday ({book}) stopped for the day: loss limit of "
                              f"{self.s.intraday.daily_loss_stop_pct}% reached", now,
                              key=f"halt:{book}:{now.date()}")
            res.skipped.append("intraday halted for the day")
            gate = "intraday halted for the day"

        if decision:
            self._mark_decided(part, book, now)

        # pass and deletion tests: a part that failed stops entering and steps down when flat
        if not gate:
            verdict = self._evidence_verdict(part, mode, now)
            if verdict:
                res.skipped.append(verdict)
                gate = verdict

        # 6. entries. Without the lab, the first rule that stops the paper book ends the cycle;
        #    with it, the signals are still taken by the lab, labelled with that rule.
        if not gate and not entry_possible:
            gate = ("intraday: daily profit target reached" if halted and self.risk.profit_locked(
                book, part, now.astimezone(IST).date()) else "intraday halted for the day" if halted
                else "entry window closed")
        if not candidates:
            return res
        if not gate and not brakes.entries_allowed:
            res.skipped.append(brakes.describe())
            gate = brakes.describe()
        if not gate and self.ledger.kill_switch().get("active"):
            res.skipped.append("kill switch on")
            gate = "kill switch on"
        if not gate:
            mfilter = self._market_filter(part, source, now)
            res.market_filter = mfilter.reason
            if not mfilter.allowed:
                res.skipped.append(f"market filter: {mfilter.reason}")
                gate = f"market filter: {mfilter.reason}"
        if gate and lab is None:
            return res
        if uses_daily:
            ok_candidates = [i for i in candidates if i.symbol in daily]
        else:
            ok_candidates = [i for i in candidates if i.symbol in c_candles]
        kill = bool(self.ledger.kill_switch().get("active")) if lab is not None else False
        captured: List[Tuple[Signal, str]] = []
        boost = self.top_pick_multiplier(mode, part, now)
        for rank, signal in enumerate(strategy.entries(ok_candidates, view)):
            sym = signal.instrument.symbol
            if self._no_target(part, mode):
                signal.target = None   # the lab follows the paper book's exits
            if gate:
                outcome = f"skip {sym}: {gate}"
            elif sym in entered:
                outcome = f"skip {sym}: already traded today"  # one breakout per stock per day
            else:
                outcome = self._enter(signal, mode, now, brakes, quotes,
                                      size_mult=boost if rank < self.s.top_pick_n else 1.0)
                (res.entries if outcome.startswith("BUY") else res.skipped).append(outcome)
            captured.append((signal, outcome))
            if lab is not None:
                try:
                    res.lab.append(lab.enter(signal, outcome, strategy=strategy, rules=self.rules_for(part),
                                             sizing_capital=self.ledger.nav(book),
                                             adtv=self.ledger.latest_adtv(sym), quote=quotes.get(sym), now=now,
                                             kill_switch=kill, once_per_day=once_per_day))
                except Exception as exc:  # noqa: BLE001 - the lab must never stop the paper book
                    log.warning("lab entry failed for %s: %s", sym, exc)
        if (part is Part.INTRADAY and window and self.movers is not None
                and (lab is not None or self.s.intraday.movers)):
            try:
                self._movers_cycle(strategy, source, candidates, view, now, book, mode, lab, kill, once_per_day,
                                   gate, entered, brakes, quotes, res)
            except Exception as exc:  # noqa: BLE001 - the movers must never stop the cycle
                log.warning("moving-today check failed: %s", exc)
        self._capture_decisions(now, book, part, strategy, candidates, scan_info, ok_candidates, captured, view)
        return res

    def _movers_cycle(self, strategy, source: MarketData, candidates: Sequence[Instrument], view: MarketView,
                      now: datetime, book: str, mode: Mode, lab, kill: bool, once_per_day: bool, gate,
                      entered, brakes, quotes: Dict[str, Quote], res) -> None:
        """Stocks outside the intraday list that are moving today (axon/movers.py: at least Rs 5 crore
        traded so far and 5x their normal pace, not at the upper limit), checked by the same strategy.
        Owner, 31 Dec 2026: paper intraday takes them too (`intraday.movers`; every book, paper equals
        LIVE), through the same entry, Risk, Compliance and playbook checks as listed stocks. The lab
        takes every one (owner, 30 Dec 2026)."""
        from axon.movers import MAX_MOVERS, at_upper_limit

        listed = {i.symbol for i in candidates} | {i.symbol for i in self.intraday_universe} | set(view.quotes)
        blocked = set(self.surveillance) | set(self.s.restricted_symbols)
        found = self.movers(now, listed | blocked)[:MAX_MOVERS]
        if not found:
            return
        by_sym = {m.instrument.symbol: m for m in found}
        insts = [m.instrument for m in found]
        try:  # the feed has no price limits: Angel One's price request has them
            base = getattr(source, "base", source)
            limits = base.quotes(insts, now)
        except DataUnavailable as exc:
            log.info("moving today: price limits unavailable (%s); none checked", exc)
            return
        ok = [i for i in insts if i.symbol in limits and limits[i.symbol].upper_circuit
              and not at_upper_limit(max(by_sym[i.symbol].price, limits[i.symbol].price), limits[i.symbol].upper_circuit)]
        if not ok:
            return
        m_quotes, m_candles = self._load(source, ok, now, required=False, book=book, intraday=True, count=False)
        mview = MarketView(now=now, quotes={**view.quotes, **m_quotes}, intraday={**view.intraday, **m_candles},
                           daily={}, decision=False, candidates=[i.symbol for i in ok])
        if lab is not None:
            res.lab.append(f"lab: {len(found)} stocks outside the list moving today, {len(ok)} not at their upper limit")
        for signal in strategy.entries([i for i in ok if i.symbol in m_candles], mview):
            if self._no_target(Part.INTRADAY, mode):
                signal.target = None
            sym = signal.instrument.symbol
            m = by_sym[sym]
            tag = f"moving today ({m.pace:.0f}x normal)"
            adtv = max(self.ledger.latest_adtv(sym) or 0.0, m.value)
            if not self.s.intraday.movers:
                outcome = f"skip {sym}: outside the list, {tag}"
            elif gate:
                outcome = f"skip {sym}: {gate}"
            elif sym in entered:
                outcome = f"skip {sym}: already traded today"
            else:
                outcome = self._enter(signal, mode, now, brakes, {**quotes, **m_quotes}, adtv=adtv,
                                      note=f" (outside the list, {tag})")
                (res.entries if outcome.startswith("BUY") else res.skipped).append(outcome)
            if lab is not None:
                try:
                    res.lab.append(lab.enter(signal, outcome, strategy=strategy, rules=self.rules_for(Part.INTRADAY),
                                             sizing_capital=self.ledger.nav(book), adtv=adtv,
                                             quote=m_quotes.get(sym), now=now, kill_switch=kill,
                                             once_per_day=once_per_day))
                except Exception as exc:  # noqa: BLE001 - the lab must never stop the paper book
                    log.warning("lab entry failed for %s: %s", sym, exc)

    def signal_factors(self, now: datetime, symbols: Sequence[str]) -> Dict[str, Dict[str, float]]:
        """For each signal: its move today, today's trading against its normal pace, and its
        sector's average move today (other stocks of the sector on the feed). Recorded only; the
        peer review tests whether each one picks better before any of them is used."""
        if not symbols or self.today is None:
            return {}
        try:
            today = self.today(now)
        except Exception as exc:  # noqa: BLE001 - recorded only, never needed
            log.debug("today's factors unavailable: %s", exc)
            return {}
        by_sector: Dict[str, List[Tuple[str, float]]] = {}
        for sym, t in today.items():
            sec = self._sectors.get(sym)
            if sec and t.get("change") is not None:
                by_sector.setdefault(sec, []).append((sym, t["change"]))
        out: Dict[str, Dict[str, float]] = {}
        for sym in symbols:
            t = today.get(sym)
            if not t:
                continue
            f = {k: round(t[k], 4) for k in ("change", "pace") if t.get(k) is not None and t[k] != float("inf")}
            peers = [c for s, c in by_sector.get(self._sectors.get(sym, ""), []) if s != sym]
            if len(peers) >= 3:
                f["sector"] = round(sum(peers) / len(peers), 4)
            out[sym] = f
        return out

    def _capture_decisions(self, now: datetime, book: str, part: Part, strategy, candidates: Sequence[Instrument],
                           scan_info: Dict, evaluated: Sequence[Instrument], captured, view: MarketView) -> None:
        """Peer-review decision capture (axon/decisions.py): one outcome per universe stock,
        written after this cycle's decisions. Passive: a failure is logged, never raised."""
        try:
            from axon.decisions import build_rows

            by_symbol = {i.symbol: i for i in candidates}
            explain = getattr(strategy, "explain", None)
            name = "swing_trend" if part is Part.SWING else f"intraday_{self.s.intraday_strategy}"
            rows = build_rows(now=now, book=book, part=part.value, strategy=name, universe=self.universe_for(part),
                              eligible=by_symbol, scan=scan_info, evaluated=[i.symbol for i in evaluated],
                              signals=captured, sectors=self._sectors,
                              factors=self.signal_factors(now, [s.instrument.symbol for s, _ in captured]),
                              explain=(lambda sym: explain(by_symbol[sym], view)) if explain else None)
            self.ledger.record_decisions(rows)
        except Exception as exc:  # noqa: BLE001 - capture must never affect trading
            log.warning("decision capture failed for %s: %s", part.value, exc)

    def _evidence_verdict(self, part: Part, mode: Mode, now: datetime) -> str:
        """Spec pass tests. Swing live: after 30 trades with no positive average after costs,
        back to paper. Intraday paper: after 60 trades without an edge it stays in PAPER as
        research (owner's direction, 15 Dec 2026: paper-only but tested as deeply as possible);
        the LIVE gate in modes.py keeps it out of real money. Returns why entries are blocked, or ''."""
        if part is Part.SWING and mode is Mode.LIVE:
            result, step_down = pass_test(self.ledger, part, mode.book, self.s.tax), Mode.PAPER
        elif part is Part.INTRADAY and mode is Mode.PAPER:
            result = pass_test(self.ledger, part, mode.book, self.s.tax)
            if not result.passed and result.trades >= result.required:
                self.alerter.send(f"intraday failed its {result.required}-trade paper test ({result.reason}). "
                                  "It stays in PAPER for research; LIVE stays blocked.", now,
                                  key="evidence:intraday:paper-research")
            return ""
        else:
            return ""
        if result.passed or result.trades < result.required:
            return ""
        open_now = self.ledger.open_positions(mode.book, part)
        what = "back to PAPER for redesign" if step_down is Mode.PAPER else "deleted; its money moves to the core"
        if not open_now:
            self.ledger.set_mode(part, step_down, now, "axon:pass-test", note=result.reason)
            self.alerter.send(f"{part.value} failed its {result.required}-trade test ({result.reason}): {what}. "
                              f"Mode {mode.value.upper()} -> {step_down.value.upper()}", now,
                              key=f"evidence:{part.value}:{mode.value}")
            return f"failed its pass test: {what}"
        self.alerter.send(f"{part.value} failed its {result.required}-trade test ({result.reason}). No new entries; "
                          f"it steps down when its {len(open_now)} open position(s) close.", now,
                          key=f"evidence-wait:{part.value}:{mode.value}")
        return "failed its pass test: no new entries"

    # ------------------------------------------------------------------ core
    def _run_core(self, mode: Mode, now: datetime) -> PartResult:
        part = Part.CORE
        res = PartResult(part.value, mode.value)
        book = mode.book
        rules = self.s.core
        if self.s.capital_split[Part.CORE] <= 0:
            return self._core_off(mode, now, res)
        if now.astimezone(IST).time() < parse_hhmm(rules.decision_time) or self.decided_today(part, book, now):
            res.status = "waiting for the daily decision"
            return res
        capital = self.ledger.nav(book)
        if capital <= 0:
            self.alerter.send(f"{mode.value} book has no money. Record a deposit before the core can invest.",
                              now, key=f"nomoney:{book}:{now.date()}")
            res.status = "no capital"
            return res
        if self.ledger.kill_switch().get("active"):
            res.status = "kill switch on"
            self._mark_decided(part, book, now)
            return res
        source = self.data_for_mode(mode)
        real = getattr(source, "is_real", True)
        missing = self.core_assets.missing() if real else [
            r for r in ("nifty50", "gold", "debt") if getattr(self.core_assets, r) is None]
        if missing:
            res.status = f"core ETFs not configured: {', '.join(missing)}"
            self.alerter.send(f"Core ({mode.value}) cannot invest: set the symbol and Angel One token for "
                              f"{', '.join(missing)} in {self.s.core_assets_file.name}.", now,
                              key=f"coreassets:{book}:{now.date()}")
            return res

        # inputs: holdings, fundamentals, candidates
        positions = {p.symbol: p for p in self.ledger.open_positions(book, part)}
        funds = load_fundamentals(self.s.fundamentals_file)
        latest = max((f.as_of for f in funds.values()), default=None)
        stale = latest is None or (now.date() - latest).days > rules.fundamentals_max_age_days
        if stale:
            self.alerter.send(f"Core: fundamentals in {self.s.fundamentals_file.name} are missing or older than "
                              f"{rules.fundamentals_max_age_days} days. The core holds ETFs and keeps its stocks "
                              f"without adding until they are updated.", now, key=f"funds:{now.date()}")
        assets = self.core_assets.by_role()
        asset_symbols = {i.symbol for i in assets.values()}
        others = {s for s, holders in self.ledger.all_open_symbols().items()
                  if any(h.startswith(f"{book}:") and not h.endswith(":core") for h in holders)}
        stock_universe = []
        for inst in self.universe:
            if inst.symbol in asset_symbols or inst.symbol in others:
                continue
            if inst.symbol in positions or (not stale and inst.symbol in funds):
                stock_universe.append(inst)
        try:
            self._probe_exchange(source, now)
            held_insts = [self._instrument_for(p) for p in positions.values()]
            quotes, _ = self._load(source, held_insts + list(assets.values()), now, required=True, book=book,
                                   intraday=False)
            c_quotes, _ = self._load(source, [i for i in stock_universe if i.symbol not in positions], now,
                                     required=False, book=book, intraday=False)
        except DataUnavailable as exc:
            res.status = "skipped: no fresh data"
            self.ledger.record_data_check(now, book, "*", "fetch", False, str(exc))
            self.alerter.send(f"core ({mode.value}) skipped its daily decision: prices unavailable or stale ({exc}). "
                              f"No orders placed; it retries next cycle.", now, key=f"data:{book}:core:{now.date()}")
            return res
        quotes.update(c_quotes)
        self._corporate_actions(self.ledger, book, quotes, now)
        self.ledger.update_marks({s: q.price for s, q in quotes.items()}, book=book, ts=now)
        self.risk.evaluate_brakes(book, now)  # snapshot only: brakes never act on the core

        # quarterly screen: record, then sell only after two failed quarters in a row
        hold_only: Dict[str, StockCandidate] = {}
        to_sell: Set[str] = set()
        candidates: List[StockCandidate] = []
        for sym, p in positions.items():
            if sym in asset_symbols:
                continue
            f = funds.get(sym)
            if f is None:
                if sym in quotes:
                    hold_only[sym] = self._stock_candidate(self._instrument_for(p), quotes[sym].price, f, sym)
                continue
            passed = passes_screen(f, rules)
            if not any(h["quarter"] == f.quarter for h in self.ledger.screen_history(sym)):
                self.ledger.record_screen(sym, f.quarter, passed, now)
            if failed_twice(self.ledger.screen_history(sym)):
                to_sell.add(sym)
            elif stale or not passed or sym in self.s.restricted_symbols or sym in self.surveillance:
                hold_only[sym] = self._stock_candidate(self._instrument_for(p), quotes[sym].price, f, sym)
        if not stale:
            for inst in stock_universe:
                f = funds.get(inst.symbol)
                if inst.symbol in to_sell or inst.symbol in hold_only or f is None or not passes_screen(f, rules):
                    continue
                if inst.symbol not in quotes or not self.risk.approve_core_buy(inst.symbol, book).ok:
                    continue
                tier = tier_for(self.ledger.latest_adtv(inst.symbol), self.s.tiers, inst.symbol in self.surveillance)
                if not eligible(Part.CORE, tier):
                    continue
                candidates.append(self._stock_candidate(inst, quotes[inst.symbol].price, f, inst.symbol, tier))
            candidates.sort(key=lambda c: (-(c.fundamentals.roe_pct or 0.0), c.instrument.symbol))

        # crash buying from Nifty's fall below its peak
        stage, stage_rose = self._crash_stage(source, book, now, res)
        state = self.ledger.core_state(book)

        # the core's share of the book (70%), plus parts not running in this book (held in the debt ETF)
        modes = self.ledger.modes()
        parked_pct = sum(self.s.capital_split[p] for p in SATELLITES if modes[p].book != book)
        sleeve = capital * self.s.capital_split[Part.CORE] / 100.0
        parked = capital * parked_pct / 100.0
        held_values = {s: p.market_value for s, p in positions.items()}
        plan = plan_core(sleeve=sleeve, parked=parked, rules=rules, assets=self.core_assets,
                         candidates=candidates, held_values=held_values, hold_only=hold_only, to_sell=to_sell,
                         crash_stage=stage, costs=self._cost_model(book))
        for note in plan.notes:
            self._log_once_per_day(now, f"core_note:{note[:40]}", note)
        for sym in list(positions):
            if sym not in plan.targets:
                plan.targets[sym] = 0.0  # no longer wanted (e.g. an ETF removed from the config)

        last = state["last_rebalance"]
        invested = sum(held_values.values())
        drift = class_drift(plan, held_values) if invested >= 0.9 * (sleeve + parked) else 0.0
        reasons = []
        if last is None and invested >= 0.9 * (sleeve + parked):
            reasons.append("first full rebalance")
        elif last is not None and (now.date() - date.fromisoformat(last)).days >= rules.rebalance_days:
            reasons.append("yearly rebalance")
        if drift > rules.drift_points:
            reasons.append(f"asset mix drifted {drift:.1f} points")
        if stage_rose:
            reasons.append(f"crash buying stage {stage}")
        rebalance = bool(reasons)

        # sells first: failed screen, then (when rebalancing) whatever is over target
        for sym in sorted(to_sell):
            p = positions[sym]
            res.exits.append(self._exit(p, "core: failed the screen two quarters in a row", quotes.get(sym), mode,
                                        now))
        if rebalance:
            band = sleeve * 0.01
            for sym, p in positions.items():
                if sym in to_sell:
                    continue
                excess = held_values[sym] - plan.targets.get(sym, 0.0)
                price = quotes[sym].price if sym in quotes else 0.0
                if excess <= band or price <= 0:
                    continue
                qty = min(p.quantity, math.floor(excess / price))
                if qty >= 1:
                    res.exits.append(self._exit(p, f"core rebalance ({'; '.join(reasons)})", quotes[sym], mode, now,
                                                quantity=qty))
            self.ledger.set_core_state(book, now, last_rebalance=now.date().isoformat())

        # buys with the money that is waiting
        capital = self.ledger.nav(book)
        cash = self.ledger.book_state(book)["cash"]
        reserved = 0.0
        for p in SATELLITES:
            if modes[p].book == book:
                alloc = capital * self.s.capital_split[p] / 100.0
                reserved += max(0.0, alloc - sum(x.market_value for x in self.ledger.open_positions(book, p)))
        positions = {p.symbol: p for p in self.ledger.open_positions(book, part)}
        held_values = {s: p.market_value for s, p in positions.items()}
        budget = max(0.0, min(cash - reserved, sleeve + parked - sum(held_values.values())))
        gaps = sorted(((plan.targets[s] - held_values.get(s, 0.0), s) for s in plan.targets
                       if s not in plan.no_add and s not in to_sell), reverse=True)
        costs = self._cost_model(book)
        for gap, sym in gaps:
            if budget <= 0 or gap <= 0 or sym not in quotes:
                continue
            inst = plan.instruments.get(sym) or self._instrument_for(positions[sym])
            price = quotes[sym].price
            value = min(gap, budget)
            tier = tier_for(self.ledger.latest_adtv(sym), self.s.tiers, sym in self.surveillance)
            if plan.roles.get(sym) == "stock" and tier == "C":
                value = min(value, plan.targets[sym] / rules.tier_c_tranches)
            # leave room for slippage and charges so the order never spends more than the budget
            qty = math.floor(value / (price * (1 + costs.slippage_pct / 100.0) * 1.002)) if price > 0 else 0
            if qty < 1:
                continue
            one_side = costs.one_side(Side.BUY, Product.DELIVERY, price, qty, inst.exchange).total
            if one_side > rules.order_cost_max_pct / 100.0 * qty * price:
                res.skipped.append(f"wait {sym}: order of {qty * price:,.0f} too small for its costs")
                continue
            if plan.roles.get(sym) == "stock" and not self.risk.approve_core_buy(sym, book).ok:
                continue
            small = funds.get(sym) is not None and funds[sym].cap_class == "small"
            cash_before = self.ledger.book_state(book)["cash"]
            outcome = self._place_buy(part, mode, inst, qty, price, quotes[sym], now, stop=None, target=None,
                                      reason=f"core: {plan.roles.get(sym, 'stock')} toward target",
                                      limit_pct=rules.small_cap_limit_pct if small else None,
                                      add_to=positions.get(sym))
            (res.entries if outcome.startswith("BUY") else res.skipped).append(outcome)
            budget -= cash_before - self.ledger.book_state(book)["cash"]
        self._mark_decided(part, book, now)
        return res

    def _core_off(self, mode: Mode, now: datetime, res: PartResult) -> PartResult:
        """Core allocation 0% (AXON_CAPITAL_SPLIT): sell what the core holds at the first cycle, so
        the money is free for swing and intraday, and buy nothing."""
        book = mode.book
        positions = self.ledger.open_positions(book, Part.CORE)
        if not positions:
            res.status = "core off (allocation 0%)"
            return res
        if self.ledger.kill_switch().get("active"):
            res.status = "kill switch on"
            return res
        try:
            quotes, _ = self._load(self.data_for_mode(mode), [self._instrument_for(p) for p in positions], now,
                                   required=True, book=book, intraday=False)
        except DataUnavailable as exc:
            res.status = "core off: no fresh prices to sell, retrying next cycle"
            self.ledger.record_data_check(now, book, "*", "fetch", False, str(exc))
            return res
        for p in positions:
            res.exits.append(self._exit(p, "core switched off: allocation 0% (AXON_CAPITAL_SPLIT)",
                                        quotes.get(p.symbol), mode, now))
        res.status = "core off: sold its holdings"
        return res

    def _stock_candidate(self, inst: Instrument, price: float, f, sym: str, tier: str = "") -> StockCandidate:
        from axon.strategies.core import Fundamentals

        if f is None:
            f = Fundamentals(sym, date.min, None, None, None, None, None, None, "large", inst.sector)
        return StockCandidate(inst, price, self.ledger.latest_adtv(sym), tier, f)

    def _crash_stage(self, source, book: str, now: datetime, res: PartResult) -> Tuple[int, bool]:
        """Nifty 20% below its peak: stage 1 (a third of the debt into equity); 30%: stage 2.
        The stage resets when Nifty makes a new peak."""
        state = self.ledger.core_state(book)
        stage = int(state["crash_stage"])
        if not getattr(source, "is_real", True):
            res.market_filter = "TEST mode: crash buying off (random prices)"
            return stage, False
        nifty = Instrument("NIFTY 50", self.s.nifty_token, "NSE")
        daily = self._daily(source, nifty, now, self.s.core.nifty_history_days)
        if not daily:
            res.market_filter = "Nifty history unavailable: crash buying not checked"
            return stage, False
        price = daily[-1].close
        try:
            price = source.quote(nifty, now).price
        except DataUnavailable:
            pass
        peak = max(float(state["nifty_peak"] or 0.0), max(c.high for c in daily))
        dd = (peak - price) / peak * 100.0 if peak > 0 else 0.0
        target = 2 if dd >= self.s.core.crash_second_pct else 1 if dd >= self.s.core.crash_first_pct else 0
        changes = {"nifty_peak": peak}
        rose = False
        if target > stage:
            rose = True
            changes["crash_stage"] = target
            res.market_filter = f"crash buying: Nifty {dd:.1f}% below its peak, stage {target}"
            self.alerter.send(f"Core crash buying ({book}): Nifty {dd:.1f}% below its peak. Stage {target}: "
                              f"{target} third(s) of the core's debt move into equity.", now,
                              key=f"crash:{book}:{target}:{peak:.0f}")
            stage = target
        elif stage > 0 and price >= peak:
            changes["crash_stage"] = 0
            res.market_filter = "Nifty at a new peak: crash stage reset"
            stage = 0
        else:
            res.market_filter = f"Nifty {dd:.1f}% below its peak (crash stage {stage})"
        self.ledger.set_core_state(book, now, **changes)
        return stage, rose

    # ------------------------------------------------------------------ helpers
    def universe_for(self, part: Part) -> List[Instrument]:
        if part is Part.INTRADAY:
            return self.intraday_universe
        return self.swing_universe if part is Part.SWING else self.universe

    def candidates(self, part: Part) -> List[Instrument]:
        # paper intraday may also trade tier B: the owner's exception to paper equals LIVE
        # (settings.paper_tier_b, 1 Jan 2027), or intraday_min_tier "B" with paper_equals_live off.
        # LIVE always needs tier A
        tier_b = (part is Part.INTRADAY and self.ledger.modes().get(Part.INTRADAY) is Mode.PAPER
                  and (self.s.paper_tier_b or (self.s.intraday_min_tier == "B" and not self.s.paper_equals_live)))
        adtv = self.ledger.latest_adtvs([i.symbol for i in self.universe_for(part)])
        out = []
        for inst in self.universe_for(part):
            tier = tier_for(adtv.get(inst.symbol), self.s.tiers, inst.symbol in self.surveillance)
            ok = eligible(part, tier) or (tier_b and tier == "B")
            if ok and inst.symbol not in self.s.restricted_symbols:
                out.append(inst)
        return out

    def _instrument_for(self, p: Position) -> Instrument:
        return Instrument(p.symbol, p.token, p.exchange, self._sectors.get(p.symbol, p.meta.get("sector", "")))

    def _load(self, source: MarketData, instruments: Sequence[Instrument], now: datetime, *, required: bool,
              book: str, intraday: bool = True, screen: Optional[Callable[[str, Quote], bool]] = None,
              count: bool = True):
        """Quotes (and closed 5-minute candles when `intraday`). For held positions any
        problem skips the cycle; for candidates the stock is just left out (and logged).
        `screen` is the strategy's own choice of which candidates need candles; without one,
        only stocks at or near their VWAP get them (the VWAP strategy's screen)."""
        quotes: Dict[str, Quote] = {}
        candles: Dict[str, list] = {}
        real = getattr(source, "is_real", True)
        failed_in_a_row = 0
        if hasattr(source, "patient"):
            source.patient = required  # held positions retry; candidates are skipped when refused
        scan = intraday and not required  # the 5-minute history scan is what Angel One refuses
        # count=False (the lab's moving-today stocks): no scan rotation, no coverage line
        rotate = scan and count
        batch = None if required else self._batch_quotes(source, instruments, now, book)
        total = len(instruments)  # the scan's coverage: how many of these it reached a verdict on
        loading = 0
        # what happened to each candidate, for the peer review's decision capture (passive)
        status: Dict[str, str] = {}
        if not required:
            self._last_scan = {"status": status, "prices": {}}
        if batch is not None:
            if not required:
                self._last_scan["prices"] = {s: (q.price, q.ts) for s, q in batch.items()}
            listed = [i for i in instruments if i.symbol in batch]
            for i in instruments:
                if i.symbol not in batch:
                    status[i.symbol] = "missing_or_stale_data|no quote in the batch request"
            if len(listed) < len(instruments):
                missing = sorted(i.symbol for i in instruments if i.symbol not in batch)
                self.ledger.record_data_check(now, book, "*", "fetch", False,
                                              f"no quote for {len(missing)}: {', '.join(missing[:10])}")
            instruments = listed
            if scan and screen is not None:
                instruments = [i for i in instruments if screen(i.symbol, batch[i.symbol])]
                for i in listed:
                    if i not in instruments:
                        status[i.symbol] = "strategy_rule_failed|screened out before candles (strategy screen)"
                log.info("intraday screen: candles for %d of %d stocks", len(instruments), len(listed))
            elif scan:
                instruments = [i for i in instruments if _near_or_above_vwap(batch[i.symbol])]
                for i in listed:
                    if i not in instruments:
                        q = batch[i.symbol]
                        status[i.symbol] = (f"strategy_rule_failed|VWAP: price {q.price:.2f} below the day's VWAP "
                                            f"{q.vwap or 0:.2f} on the quote (no candles requested)")
                # strongest first: if the budget runs out, the stocks left are the least likely to signal
                instruments.sort(key=lambda i: -_above_vwap(batch[i.symbol]))
                log.info("intraday screen: %d of %d stocks at or above their VWAP; candles for those only",
                         len(instruments), len(listed))
        elif rotate and instruments:
            # no batch quotes: start each scan where the last one stopped, so a broker refusing
            # requests early in the list cannot hide the same stocks every cycle
            k = self._scan_offset % len(instruments)
            instruments = list(instruments[k:]) + list(instruments[:k])
        queue = deque(instruments)
        tries: Dict[str, int] = {}
        started = self._monotonic()
        scanned = 0
        while queue:
            inst = queue.popleft()
            if scan and (failed_in_a_row >= SCAN_GIVE_UP_AFTER
                         or self._monotonic() - started > SCAN_BUDGET_SECONDS):
                why = (f"{failed_in_a_row} refusals in a row" if failed_in_a_row >= SCAN_GIVE_UP_AFTER
                       else f"the {SCAN_BUDGET_SECONDS}-second budget")
                left = len(queue) + 1
                code = "broker_rate_limit" if failed_in_a_row >= SCAN_GIVE_UP_AFTER else "scan_budget"
                for rest in [inst, *queue]:
                    status.setdefault(rest.symbol, f"{code}|scan stopped after {why}")
                stats = self._request_stats(source)
                self.ledger.record_data_check(now, book, "*", "scan", False,
                                              f"scan stopped after {why}; {left} left" + (f"; {stats}" if stats else ""))
                log.warning("candidate scan stopped after %s; %d stocks wait for the next cycle (%s)", why, left,
                            stats or "no request count")
                break
            tries[inst.symbol] = tries.get(inst.symbol, 0) + 1
            if tries[inst.symbol] == 1:
                scanned += 1
            if required and intraday:
                # a held position: the quote is required, its candles are not - stop, target and the
                # forced exit run on the price, and the VWAP trail falls back to the quote's VWAP
                quote = source.quote(inst, now)
                if real and quote.ts and (now - quote.ts).total_seconds() > self.s.stale_after_seconds:
                    self.ledger.record_data_check(now, book, inst.symbol, "quote", False, "stale quote")
                    raise DataUnavailable(f"{inst.symbol}: stale quote")
                quotes[inst.symbol] = quote
                got = self._held_candles(source, inst, now, book, real)
                if got is not None:
                    candles[inst.symbol] = got
                continue
            problem = None
            closed: list = []
            try:
                if intraday:
                    closed = closed_candles(source.intraday_candles(inst, now), now)
                    problem = self.guard.check_candles(closed, now) if real else None
                quote = batch[inst.symbol] if batch is not None else source.quote(inst, now)
                if real and quote.ts and (now - quote.ts).total_seconds() > self.s.stale_after_seconds:
                    problem = problem or "stale quote"
            except DataUnavailable as exc:
                if required:
                    raise
                if getattr(exc, "pending", False):
                    # morning bars still loading in the background (a late start): not a refusal,
                    # so no pause and no retry; the stock is checked on a later cycle
                    loading += 1
                    status[inst.symbol] = "missing_or_stale_data|morning bars still loading"
                    continue
                failed_in_a_row += 1
                if scan and failed_in_a_row % SCAN_PAUSE_AFTER == 0 and failed_in_a_row < SCAN_GIVE_UP_AFTER:
                    log.info("candidate scan: %d refusals in a row (%s); pausing %.0f s",
                             failed_in_a_row, self._request_stats(source), SCAN_PAUSE_SECONDS)
                    self._sleep(SCAN_PAUSE_SECONDS)
                if scan and tries[inst.symbol] < SCAN_TRIES:
                    queue.append(inst)  # refusals are random: try once more at the end
                    continue
                self.ledger.record_data_check(now, book, inst.symbol, "fetch", False,
                                              f"{_refusal(exc)}; {self._request_stats(source)}".rstrip("; "))
                status[inst.symbol] = f"broker_rate_limit|{_refusal(exc)}"
                continue
            failed_in_a_row = 0
            if problem:
                self.ledger.record_data_check(now, book, inst.symbol, "candles" if intraday else "quote", False,
                                              problem)
                if required:
                    raise DataUnavailable(f"{inst.symbol}: {problem}")
                status[inst.symbol] = f"missing_or_stale_data|{problem}"
                continue
            quotes[inst.symbol] = quote
            if not required:
                status[inst.symbol] = "ok"
                self._last_scan["prices"].setdefault(inst.symbol, (quote.price, quote.ts))
            if intraday:
                candles[inst.symbol] = closed
        if rotate and scanned:
            self._scan_offset += scanned
        if rotate and total:
            self._record_coverage(now, book, total, status, loading, source)
        if hasattr(source, "patient"):
            source.patient = True
        return quotes, candles

    def _record_coverage(self, now: datetime, book: str, total: int, status: Dict[str, str], loading: int,
                         source: MarketData) -> None:
        """One line per intraday scan: how many candidates it reached a verdict on. A stock not
        reached (time budget, refusals, no price, morning bars still loading) is a missed chance,
        not a wrong trade; the LIVE gate needs scans that reach (nearly) every stock."""
        missed = {"budget": 0, "refused": 0, "no price": 0}
        for text in status.values():
            if text.startswith("scan_budget"):
                missed["budget"] += 1
            elif text.startswith("broker_rate_limit"):
                missed["refused"] += 1
            elif text.startswith("missing_or_stale_data|no quote"):
                missed["no price"] += 1
        not_reached = sum(missed.values()) + loading
        parts = [f"{v} {k}" for k, v in missed.items() if v] + ([f"{loading} morning bars loading"] if loading else [])
        detail = f"checked {total - not_reached} of {total}" + (f" (not reached: {', '.join(parts)})" if parts else "")
        self.ledger.record_data_check(now, book, "*", SCAN_COVERAGE_CHECK, not_reached <= total * (1 - SCAN_FULL_SHARE),
                                      detail)
        self._last_coverage = (total - not_reached, total)

    @staticmethod
    def _request_stats(source: MarketData) -> str:
        stats = getattr(source, "request_stats", None)
        return stats() if callable(stats) else ""

    def _held_candles(self, source: MarketData, inst: Instrument, now: datetime, book: str,
                      real: bool) -> Optional[list]:
        """A held position's closed candles, or None when the broker refuses them (no retries:
        the exit check must not wait half a minute for history it can do without)."""
        patient = getattr(source, "patient", None)
        if patient is not None:
            source.patient = False
        try:
            closed = closed_candles(source.intraday_candles(inst, now), now)
            problem = self.guard.check_candles(closed, now) if real else None
        except DataUnavailable as exc:
            problem = _refusal(exc)
        finally:
            if patient is not None:
                source.patient = patient
        if problem is None:
            return closed
        stats = self._request_stats(source)
        self.ledger.record_data_check(now, book, inst.symbol, "fetch", False,
                                      f"held: {problem}; exits checked on the quote" + (f"; {stats}" if stats else ""))
        log.warning("%s: candles unavailable (%s); exits checked on the quote", inst.symbol, problem)
        return None

    def _batch_quotes(self, source: MarketData, instruments: Sequence[Instrument], now: datetime,
                      book: str) -> Optional[Dict[str, Quote]]:
        """All candidates' quotes in one go, or None (then they are asked one at a time)."""
        many = getattr(source, "quotes", None)
        if many is None or not instruments:
            return None
        try:
            return many(instruments, now)
        except DataUnavailable as exc:
            self.ledger.record_data_check(now, book, "*", "fetch", False, f"batch quotes: {exc}")
            log.warning("batch quotes failed (%s); asking one stock at a time", exc)
            return None

    def _daily(self, source: MarketData, inst: Instrument, now: datetime, days: int) -> List[Candle]:
        """Closed daily candles before today, cached for the day. [] if unavailable."""
        today = now.astimezone(IST).date()
        key = (type(source).__name__, inst.symbol, today, days)  # one cache per kind of source, not per object
        if key not in self._daily_cache:
            if len(self._daily_cache) > 5000:
                self._daily_cache.clear()
            stored = self._stored_daily(source, inst, today, days)
            if stored is not None:
                self._daily_cache[key] = stored
                return stored
            if self._store_only(source, inst):
                return []  # a wide-list stock the nightly store lacks: never a broker request
            try:
                raw = source.daily_candles(inst, now, days + 5)
            except DataUnavailable:
                return []
            self._daily_cache[key] = [c for c in raw if c.start.astimezone(IST).date() < today][-days:]
        return self._daily_cache[key]

    def _previous_trading_day(self, today: date) -> date:
        d = today - timedelta(days=1)
        for _ in range(15):
            if self.calendar.is_trading_day(d):
                return d
            d -= timedelta(days=1)
        return d

    def _store_fresh(self, today: date) -> bool:
        """The nightly store has the Nifty's previous trading day (it ran last night)."""
        if self.daily_store is None:
            return False
        if self._store_day is None or self._store_day[0] != today:
            try:
                last = self.daily_store.last_day(NIFTY_STORE_SYMBOL)
            except Exception as exc:  # noqa: BLE001
                log.warning("daily store unreadable: %s", exc)
                last = None
            fresh = last is not None and last >= self._previous_trading_day(today)
            if not fresh:
                log.warning("daily store not fresh (Nifty to %s); swing scans only its base list today", last)
            self._store_day = (today, fresh)
        return self._store_day[1]

    def _stored_daily(self, source: MarketData, inst: Instrument, today: date, days: int) -> Optional[List[Candle]]:
        """The stock's daily candles before today from the nightly store, or None (not there, stale)."""
        if not getattr(source, "is_real", True) or not self._store_fresh(today):
            return None
        bars = [c for c in self.daily_store.candles(inst.symbol, start=today - timedelta(days=int(days * 1.6) + 10))
                if c.start.astimezone(IST).date() < today]
        if not bars or bars[-1].start.astimezone(IST).date() < self._previous_trading_day(today):
            return None
        return bars[-days:]

    def _store_only(self, source: MarketData, inst: Instrument) -> bool:
        """A swing-list stock outside the base list, core assets and the Nifty: its daily history
        comes only from the nightly store (2,000+ requests would not fit before the open)."""
        if not getattr(source, "is_real", True) or self.swing_universe is self.universe:
            return False
        if inst.symbol in self._base_daily_symbols():
            return False
        return inst.symbol not in self.ledger.all_open_symbols()

    def _base_daily_symbols(self) -> Set[str]:
        return ({i.symbol for i in self.universe} | {i.symbol for i in self.core_assets.by_role().values()}
                | {"NIFTY 50", NIFTY_STORE_SYMBOL})

    def _load_daily(self, source: MarketData, instruments: Sequence[Instrument], now: datetime, book: str,
                    days: int) -> Dict[str, List[Candle]]:
        out: Dict[str, List[Candle]] = {}
        real = getattr(source, "is_real", True)
        failed_in_a_row = 0
        if hasattr(source, "patient"):
            source.patient = False  # history the 08:45 refresh did not cache: skip refused stocks
        try:
            for inst in instruments:
                if failed_in_a_row >= REFRESH_GIVE_UP_AFTER:
                    log.warning("daily history load stopped after %d refusals in a row", failed_in_a_row)
                    break
                daily = self._daily(source, inst, now, days)
                if not daily and self._store_only(source, inst):
                    continue  # not in the nightly store: no request was made, nothing refused
                failed_in_a_row = 0 if daily else failed_in_a_row + 1
                problem = self.guard.check_daily(daily, now, days) if real else (None if daily else "no daily candles")
                if problem:
                    self.ledger.record_data_check(now, book, inst.symbol, "daily", False, problem)
                    continue
                out[inst.symbol] = daily
        finally:
            if hasattr(source, "patient"):
                source.patient = True
        return out

    def _probe_exchange(self, source: MarketData, now: datetime) -> None:
        if not getattr(source, "is_real", True):
            return
        q = source.quote(Instrument("NIFTY 50", self.s.nifty_token, "NSE"), now)
        if q.ts and (now - q.ts).total_seconds() > self.s.stale_after_seconds:
            raise DataUnavailable(f"Nifty 50 price is stale (last at {q.ts:%H:%M})")

    def _market_filter(self, part: Part, source: MarketData, now: datetime) -> FilterState:
        if self._filter_override is not None:
            return self._filter_override(part, now)
        if part is Part.INTRADAY:
            return fetch_intraday_filter(source, self.s.vix_token, self.s.intraday.max_vix, now)
        if part is Part.SWING:
            return self.swing_filter(source, now)
        return FilterState(False, f"no market filter defined for {part.value}")

    def swing_filter(self, source: MarketData, now: datetime) -> FilterState:
        """New swing buys only when the Nifty 50 is above its 200-day average."""
        if not getattr(source, "is_real", True):
            return FilterState(True, "TEST mode: Nifty filter bypassed (random prices)")
        nifty = Instrument("NIFTY 50", self.s.nifty_token, "NSE")
        daily = self._daily(source, nifty, now, self.s.swing.daily_history_days)
        return nifty_trend(daily, self.s.swing.sma_slow)

    def nifty_status(self, mode: Mode, now: datetime) -> str:
        """For the morning brief: the swing filter and the Nifty's distance from its peak."""
        try:
            source = self.data_for_mode(mode)
            trend = self.swing_filter(source, now)
            if not getattr(source, "is_real", True):
                return trend.reason
            daily = self._daily(source, Instrument("NIFTY 50", self.s.nifty_token, "NSE"), now,
                                self.s.core.nifty_history_days)
            dd = drawdown_from_peak(daily)
            fall = f"; {dd:.1f}% below its peak" if dd is not None else ""
            return f"{trend.reason}{fall}"
        except Exception as exc:  # noqa: BLE001 - the brief must still go out
            return f"market filter unavailable: {exc}"

    def _cost_model(self, book: str) -> CostModel:
        measured = self.ledger.measured_slippage_pct(book, self.s.costs.measured_after_orders)
        return CostModel(self.s.costs, measured)

    def rules_for(self, part: Part) -> PartRules:
        if part is Part.SWING:
            r = self.s.swing
            return PartRules(r.risk_pct, r.capital_cap_pct, r.adtv_cap_pct)
        r = self.s.intraday
        return PartRules(r.risk_pct, r.capital_cap_pct, r.adtv_cap_pct)

    def research_edge(self, part: Part) -> Optional[float]:
        """Research's tested net edge for the part, % a trade (reports/expectations.json, weekly), or None."""
        import json

        path = self.s.reports_dir / "expectations.json"
        try:
            got = json.loads(path.read_text(encoding="utf-8")).get(part.value) or {}
            v = got.get("avg_net_pct")
            return float(v) if v is not None and int(got.get("trades") or 0) > 0 else None
        except (OSError, ValueError, TypeError):
            return None

    def a_grade(self, part: Part, value: float, rt_cost: float) -> Optional[str]:
        """Charter: only A-grade trades - expected net (Research's tested edge x the trade's value) at least
        a_grade_multiple x the round-trip cost. A quarter-Kelly size is zero for an edge at or below 0, so an
        unproven or losing strategy takes no trade. Returns why not, or None."""
        edge = self.research_edge(part)
        k = self.s.playbook.a_grade_multiple
        if edge is None:
            return f"not A-grade: no tested edge for {part.value} from Research"
        expected = edge / 100.0 * value
        if edge <= 0 or expected < k * rt_cost:
            return (f"not A-grade: tested edge {edge:+.2f}% a trade, expected {expected:+,.0f} vs {k:g}x cost "
                    f"{k * rt_cost:,.0f}")
        return None

    def _no_target(self, part: Part, mode: Mode) -> bool:
        """Owner, 31 Dec 2026: intraday has no target; it sells on a 5-minute close below VWAP, the
        stop or the 14:45 exit. Every book (paper equals LIVE); `intraday.use_target` brings it back."""
        return part is Part.INTRADAY and not self.s.intraday.use_target

    def top_pick_multiplier(self, mode: Mode, part: Part, now: datetime) -> float:
        """Size for the cycle's top picks: paper only, and off once the peer review's across-days
        check has 20+ days showing the top 5 not beating the other signals (or confirmed worse)."""
        mult = self.s.top_pick_size
        if self.s.paper_equals_live:  # charter: a paper-only size-up is a difference from LIVE
            return 1.0
        if mode is not Mode.PAPER or part not in (Part.INTRADAY, Part.SWING) or mult <= 1.0:
            return 1.0
        day = now.date()
        cached = self._top_pick_cache.get(part)
        if cached and cached[0] == day:
            return cached[1]
        why = top_pick_evidence(self.s.reports_dir / "peer_review_aggregate_paper.json", part)
        value = 1.0 if why else mult
        if why:
            log.info("top picks at normal size: %s", why)
        self._top_pick_cache[part] = (day, value)
        return value

    def _enter(self, signal: Signal, mode: Mode, now: datetime, brakes, quotes: Dict[str, Quote],
               size_mult: float = 1.0, adtv: Optional[float] = None, note: str = "") -> str:
        book = mode.book
        sym = signal.instrument.symbol
        capital = self.ledger.nav(book)
        approval = self.risk.approve_entry(signal, book, now, brakes, capital)
        if not approval.ok:
            return f"skip {sym}: {approval.reason}"
        rules = self.rules_for(signal.part)
        if mode is not Mode.PAPER:
            size_mult = 1.0   # top-pick size-up is a paper test only
        pb = self.s.playbook
        risk_pct = min(rules.risk_pct, pb.max_risk_pct) if pb.on and signal.part is not Part.CORE else rules.risk_pct
        size = size_position(capital=capital, price=signal.price, stop=signal.stop, risk_pct=risk_pct,
                             capital_cap_pct=rules.capital_cap_pct * size_mult,
                             adtv=adtv if adtv is not None else self.ledger.latest_adtv(sym),
                             adtv_cap_pct=rules.adtv_cap_pct * size_mult,
                             risk_multiplier=approval.risk_multiplier * size_mult)
        qty = size.quantity
        room = self.risk.sleeve_room(book, signal.part, capital)
        qty = min(qty, math.floor(room / signal.price)) if signal.price > 0 else 0
        if qty < 1:
            if size.quantity >= 1:
                return f"skip {sym}: {signal.part.value} money all in use (room for 0 of {size.quantity} shares)"
            return f"skip {sym}: size rounds to zero ({size.limited_by})"
        if qty < size.quantity * MIN_SHARE_OF_PLAN:
            return (f"skip {sym}: {signal.part.value} money nearly all in use "
                    f"(room for {qty} of {size.quantity} shares)")
        planned_risk = qty * (signal.price - signal.stop)
        costs = self._cost_model(book)
        product = OrderIntent(signal.part, mode, signal.instrument, Side.BUY, qty, signal.price).product
        passes, rt_cost = costs.passes_cost_test(product, signal.price, qty, planned_risk, signal.instrument.exchange)
        waived = (not passes and signal.part is Part.INTRADAY and mode is Mode.PAPER
                  and not self.s.intraday.cost_test and not self.s.paper_equals_live)
        if not passes:
            self.ledger.log_event(now, "cost_test", f"{sym}: round trip {rt_cost:.2f} > "
                                  f"{self.s.costs.max_cost_to_risk:.0%} of risk {planned_risk:.2f}"
                                  + (" (paper: cost test off, trade taken)" if waived else ""))
            if not waived:
                return f"skip {sym}: cost test failed ({rt_cost:.0f} vs risk {planned_risk:.0f})"
        if pb.on and signal.part is not Part.CORE:
            why = self.a_grade(signal.part, qty * signal.price, rt_cost)
            if why:
                self.ledger.log_event(now, "a_grade", f"{sym}: {why}")
                return f"skip {sym}: {why}"
        strategy = self.strategies.get(signal.part)
        if self._no_target(signal.part, mode):
            signal.target = None   # owner 31 Dec 2026: paper intraday holds winners (VWAP exit, stop, 14:45)
        elif signal.target is None and hasattr(strategy, "target_for"):
            signal.target = strategy.target_for(signal, rt_cost / planned_risk)
        quote = quotes.get(sym) or Quote(sym, signal.price, now)
        reason = signal.reason + (f" (top pick, {size_mult:g}x size)" if size_mult > 1.0 else "") + note
        return self._place_buy(signal.part, mode, signal.instrument, qty, signal.price, quote, now,
                               stop=signal.stop, target=signal.target, reason=reason)

    def _place_buy(self, part: Part, mode: Mode, inst: Instrument, qty: int, ref_price: float, quote: Quote,
                   now: datetime, *, stop: Optional[float], target: Optional[float], reason: str,
                   limit_pct: Optional[float] = None, add_to: Optional[Position] = None) -> str:
        """Place a buy, record the order and the position (new, or added to). Returns a message."""
        book = mode.book
        sym = inst.symbol
        order_type, limit = "MARKET", None
        if limit_pct is not None:
            order_type, limit = "LIMIT", round(ref_price * (1 + limit_pct / 100.0), 2)
        intent = OrderIntent(part, mode, inst, Side.BUY, qty, ref_price, order_type=order_type, limit_price=limit,
                             stop=stop, target=target, reason=reason)
        costs = self._cost_model(book)
        pid = None
        if self.gate is not None:  # Trading proposes; Risk and Compliance check before the broker sees it
            v = self.gate.check(self._proposal(intent, now, add=add_to is not None))
            pid = v.proposal_id
            if not v.ok:
                return f"skip {sym}: {v.reason}"
            if v.quantity < qty:
                qty = v.quantity
                intent = replace(intent, quantity=qty)
        expected = costs.one_side(Side.BUY, intent.product, ref_price, qty, inst.exchange).total
        result = self.broker_for_mode(mode).place(intent, quote)
        order_kw = dict(ts=now, book=book, part=part, symbol=sym, side="BUY", quantity=qty,
                        order_type=intent.order_type, reference_price=ref_price, status=result.status,
                        broker_order_id=result.broker_order_id, fill_price=result.fill_price,
                        filled_quantity=result.filled_quantity, expected_cost=expected, reason=reason,
                        message=result.message, proposal_id=pid)
        if self.gate is not None:
            self.gate.sent(pid, result.status, {"symbol": sym, "side": "BUY", "quantity": qty,
                                                "fill_price": result.fill_price, "message": result.message})
        if result.status != "FILLED":
            self.ledger.record_order(**order_kw)
            self.alerter.send(f"BUY {qty} {sym} ({mode.value}) not filled: {result.status} {result.message}", now)
            return f"skip {sym}: order {result.status} {result.message}"
        fill_qty = result.filled_quantity or qty
        actual = result.charges + (result.fill_price - ref_price) * fill_qty
        if add_to is not None:
            self.ledger.add_to_position(add_to.id, fill_qty, ts=now, price=result.fill_price, costs=result.charges)
            pid = add_to.id
        else:
            pid = self.ledger.open_position(ts=now, book=book, part=part, symbol=sym, token=inst.token,
                                            exchange=inst.exchange, quantity=fill_qty, price=result.fill_price,
                                            costs=result.charges, stop=stop, target=target,
                                            meta={"reason": reason, "sector": inst.sector,
                                                  "original_quantity": fill_qty})
        self.ledger.record_order(**{**order_kw, "actual_cost": actual, "position_id": pid,
                                    "filled_quantity": fill_qty})
        msg = f"BUY {fill_qty} {sym} @ {result.fill_price:.2f} ({part.value}, {mode.value})"
        if stop is not None:
            msg += f"; stop {stop:.2f}"
        if target is not None:
            msg += f", target {target:.2f}"
        self.alerter.send(msg, now)
        return msg

    def _exit(self, p: Position, reason: str, quote: Optional[Quote], mode: Mode, now: datetime,
              quantity: Optional[int] = None, meta: Optional[dict] = None) -> str:
        if quote is None:
            return f"cannot exit {p.symbol}: no price"
        qty = p.quantity if quantity is None else max(1, min(quantity, p.quantity))
        inst = self._instrument_for(p)
        intent = OrderIntent(p.part, mode, inst, Side.SELL, qty, quote.price, reason=reason, position_id=p.id)
        costs = self._cost_model(mode.book)
        pid = None
        if self.gate is not None:  # a sell is never blocked by a money limit; Compliance checks the rules
            v = self.gate.check(self._proposal(intent, now))
            pid = v.proposal_id
            if not v.ok:
                self.alerter.send(f"SELL {qty} {p.symbol} ({mode.value}) held back: {v.reason}. Position still open.",
                                  now)
                return f"exit blocked {p.symbol}: {v.reason}"
        expected = costs.one_side(Side.SELL, intent.product, quote.price, qty, p.exchange).total
        result = self.broker_for_mode(mode).place(intent, quote)
        order_kw = dict(ts=now, book=mode.book, part=p.part, symbol=p.symbol, side="SELL", quantity=qty,
                        order_type=intent.order_type, reference_price=quote.price, status=result.status,
                        broker_order_id=result.broker_order_id, fill_price=result.fill_price,
                        filled_quantity=result.filled_quantity, expected_cost=expected, reason=reason,
                        position_id=p.id, message=result.message, proposal_id=pid)
        if self.gate is not None:
            self.gate.sent(pid, result.status, {"symbol": p.symbol, "side": "SELL", "quantity": qty,
                                                "fill_price": result.fill_price, "message": result.message})
        if result.status != "FILLED":
            self.ledger.record_order(**order_kw)
            self.alerter.send(f"SELL {qty} {p.symbol} ({mode.value}) not filled: {result.status} "
                              f"{result.message}. Position still open.", now)
            return f"exit failed {p.symbol}: {result.status}"
        actual = result.charges + (quote.price - result.fill_price) * qty
        partial = qty < p.quantity
        pnl = self.ledger.reduce_position(p.id, qty, ts=now, price=result.fill_price, costs=result.charges,
                                          reason=reason)
        if partial and meta:
            self.ledger.update_position_meta(p.id, **meta)
        self.ledger.record_order(**{**order_kw, "actual_cost": actual})
        self._record_tax(p, pnl, now, mode.book)
        msg = f"SELL {qty} {p.symbol} @ {result.fill_price:.2f} ({reason}); P&L {pnl:+.2f}"
        self.alerter.send(msg, now)
        return msg

    @staticmethod
    def _proposal(intent: OrderIntent, now: datetime, add: bool = False) -> dict:
        """What the Trading agent posts for Risk and Compliance to check."""
        return {"ts": now.isoformat(), "book": intent.mode.book, "mode": intent.mode.value,
                "part": intent.part.value, "symbol": intent.instrument.symbol, "side": intent.side.value,
                "quantity": intent.quantity, "price": intent.reference_price, "stop": intent.stop,
                "order_type": intent.order_type, "reason": intent.reason, "add": add,
                "sector": intent.instrument.sector or ""}

    def _record_tax(self, p: Position, pnl: float, now: datetime, book: str) -> None:
        if p.part is Part.INTRADAY:
            category, rate = "intraday", self.s.tax.intraday_pct
        elif (now - p.entry_ts).days > 365:
            category, rate = "ltcg", self.s.tax.ltcg_pct
        else:
            category, rate = "stcg", self.s.tax.stcg_pct
        est = max(0.0, pnl) * rate / 100.0
        self.ledger.record_tax(ts=now, book=book, part=p.part, symbol=p.symbol, gain=pnl, category=category,
                               est_tax=est, position_id=p.id)

    # ------------------------------------------------------------------ pre-market
    def refresh_liquidity(self, mode: Mode, now: datetime) -> int:
        """Compute each stock's and core ETF's 20-day ADTV from daily candles (before the open).
        When swing runs in this mode, the full daily history it needs is loaded here too, so
        the 15:15 decision reads it from the day's cache."""
        source = self.data_for_mode(mode)
        swing_on = self.ledger.get_mode(Part.SWING) is mode and Part.SWING in self.strategies
        latest = {i.symbol: self.ledger.latest_adtv_day(i.symbol) for i in self.universe}
        done_today = sum(1 for d in latest.values() if d == now.date())
        if self.universe and done_today >= 0.8 * len(self.universe):
            # a restart: today's liquidity is already stored; swing loads its history at 15:15
            log.info("liquidity already refreshed today for %d stocks; skipping", done_today)
            return done_today
        if now.astimezone(IST).time() >= LATE_START_AFTER and self.universe:
            oldest_ok = now.date() - timedelta(days=LIQUIDITY_STALE_DAYS)
            fresh = sum(1 for d in latest.values() if d is not None and d >= oldest_ok)
            if fresh >= 0.8 * len(self.universe):
                # swing loads its daily history at 15:15 instead; tomorrow's 08:45 refresh runs as usual
                log.info("late start: using the stored liquidity figures (%d stocks within %d days)",
                         fresh, LIQUIDITY_STALE_DAYS)
                return 0
        days = self.s.swing.daily_history_days if swing_on else 25
        done = 0
        seen = set()
        failed_in_a_row = 0
        extras = []
        if self.swing_universe is not self.universe and (self._store_fresh(now.astimezone(IST).date())
                                                         or not getattr(source, "is_real", True)):
            extras = self.swing_universe  # from the nightly store: no requests
        for inst in self.universe + list(self.core_assets.by_role().values()) + list(extras):
            if inst.symbol in seen or (getattr(source, "is_real", True) and not inst.token):
                continue
            seen.add(inst.symbol)
            daily = self._daily(source, inst, now, days)
            if not daily and self._store_only(source, inst):
                continue  # not in the nightly store; its traded value comes from the stock list build
            if not daily:
                self.ledger.record_data_check(now, mode.book, inst.symbol, "adtv", False, "daily candles unavailable")
                failed_in_a_row += 1
                if failed_in_a_row >= REFRESH_GIVE_UP_AFTER:
                    # the broker is refusing history; keep the last good liquidity figures rather
                    # than hold up the trading day (each refusal costs up to 35 s of retries)
                    log.warning("liquidity refresh stopped after %d failures in a row; using the last "
                                "stored figures", failed_in_a_row)
                    self.alerter.send(f"Liquidity refresh stopped: Angel One refused {failed_in_a_row} price-history "
                                      f"requests in a row. Trading continues on the last stored figures.", now,
                                      key=f"refresh-stop:{now.date()}")
                    break
                continue
            failed_in_a_row = 0
            value = adtv_from_daily(daily)
            if value is not None:
                self.ledger.save_adtv(inst.symbol, now.date(), value)
                done += 1
        return done
