"""The one risk engine. It can veto any order (spec: architecture).

Portfolio brakes (finding 6, measured on value per unit from its peak):
  -8%   halve risk per trade in swing and intraday
  -12%  no new entries in swing and intraday
  -15%  close swing and intraday; stay locked until a person unlocks after review
Intraday also stops for the day after losing 1% of capital that day.
Brakes never touch the core.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from typing import TYPE_CHECKING, Optional, Set

from axon.clock import IST
from axon.config import Settings
from axon.ledger import Ledger
from axon.models import Part, Signal

if TYPE_CHECKING:
    from axon.clock import TradingCalendar
    from axon.events import EventCalendar

SATELLITES = {Part.SWING, Part.INTRADAY}


@dataclass(frozen=True)
class BrakeState:
    drawdown_pct: float
    level: float          # 0, 8, 12 or 15
    risk_multiplier: float
    entries_allowed: bool
    close_satellites: bool
    locked: bool

    def describe(self) -> str:
        if self.locked:
            return f"LOCKED at -{self.level:.0f}% (drawdown {self.drawdown_pct:.1f}%): satellites closed until review"
        if self.level >= 12:
            return f"-12% brake: no new swing/intraday entries (drawdown {self.drawdown_pct:.1f}%)"
        if self.level >= 8:
            return f"-8% brake: risk per trade halved (drawdown {self.drawdown_pct:.1f}%)"
        return f"no brake (drawdown {self.drawdown_pct:.1f}%)"


@dataclass(frozen=True)
class Approval:
    ok: bool
    reason: str
    risk_multiplier: float = 1.0


class RiskEngine:
    def __init__(self, settings: Settings, ledger: Ledger, surveillance: Optional[Set[str]] = None,
                 events: Optional["EventCalendar"] = None, calendar: Optional["TradingCalendar"] = None):
        self.s = settings
        self.ledger = ledger
        self.surveillance = surveillance if surveillance is not None else set()  # shared with the engine
        self.events = events        # known-event calendar (axon/events.py); None = no event rule
        self.calendar = calendar

    # ---------------------------------------------------------------- portfolio brakes
    def level_for(self, drawdown_pct: float) -> float:
        b = self.s.brakes
        if drawdown_pct >= b.close_satellites_at:
            return b.close_satellites_at
        if drawdown_pct >= b.no_new_entries_at:
            return b.no_new_entries_at
        if drawdown_pct >= b.halve_risk_at:
            return b.halve_risk_at
        return 0.0

    def money_stops_apply(self, book: str) -> bool:
        """The money limits stop trading in LIVE (and tests/backtests). In paper too while paper
        equals LIVE (charter, 31 Dec 2026); otherwise in paper they only alert."""
        return book != "paper" or self.s.paper_money_stops or self.s.paper_equals_live

    @staticmethod
    def unbraked(state: BrakeState) -> BrakeState:
        """What the paper book trades under: the drawdown is kept for the record, no brake."""
        return BrakeState(state.drawdown_pct, 0, 1.0, True, False, False)

    def evaluate_brakes(self, book: str, now: datetime) -> BrakeState:
        """Snapshot value per unit, update the brake level and persist any change."""
        snap = self.ledger.snapshot_nav(book, now)
        state = self.ledger.book_state(book)
        drawdown = snap["drawdown_pct"]
        level = self.level_for(drawdown)
        locked = bool(state["brake_locked"])
        if locked:
            level = max(level, self.s.brakes.close_satellites_at)
        stored = float(state["brake_level"])
        if level != stored:
            lock_now = level >= self.s.brakes.close_satellites_at
            self.ledger.set_brake(book, level, drawdown, now, lock=lock_now,
                                  note="brake level changed")
            locked = locked or lock_now
        return self._state(drawdown, level, locked)

    def current_brakes(self, book: str) -> BrakeState:
        """Read-only view of the stored brake state (no snapshot)."""
        state = self.ledger.book_state(book)
        level = float(state["brake_level"])
        locked = bool(state["brake_locked"])
        npu = self.ledger.nav_per_unit(book)
        peak = state["peak_nav_per_unit"] or npu
        drawdown = max(0.0, (peak - npu) / peak * 100.0) if peak else 0.0
        return self._state(drawdown, level, locked)

    def _state(self, drawdown: float, level: float, locked: bool) -> BrakeState:
        b = self.s.brakes
        return BrakeState(
            drawdown_pct=drawdown,
            level=level,
            risk_multiplier=0.5 if level >= b.halve_risk_at else 1.0,
            entries_allowed=level < b.no_new_entries_at and not locked,
            close_satellites=locked or level >= b.close_satellites_at,
            locked=locked,
        )

    # ---------------------------------------------------------------- intraday daily stop
    def intraday_day_pnl(self, book: str, day: date) -> float:
        realized = sum(p["realized_pnl"] or 0.0 for p in self.ledger.closed_positions(book, Part.INTRADAY, day))
        unrealized = sum(p.unrealized_pnl - p.entry_costs for p in self.ledger.open_positions(book, Part.INTRADAY)
                         if p.entry_ts.date() == day)
        return realized + unrealized

    PROFIT_LOCK = "daily profit target"

    def day_pnl(self, book: str, part: Part, now: datetime) -> float:
        """Today's P&L for a part: intraday as for the loss stop; swing marked from the previous
        session's last price (or the entry price, for a stock bought today), so a gain made on
        earlier days does not count as today's."""
        day = now.astimezone(IST).date()
        if part is Part.INTRADAY:
            return self.intraday_day_pnl(book, day)
        start = datetime.combine(day, time(0, 0), IST)

        def ref(symbol: str, entry_ts: datetime, entry_price: float) -> float:
            if entry_ts.astimezone(IST).date() >= day:
                return entry_price
            # a stock bought at 15:15 has no mark that day (marks are taken before entries):
            # then the entry price is the reference
            prev = self.ledger.last_mark_before(book, symbol, start, since=entry_ts)
            return prev if prev else entry_price

        pnl = 0.0
        for r in self.ledger.closed_positions(book, part, day):
            entry_ts = datetime.fromisoformat(r["entry_ts"])
            base = ref(r["symbol"], entry_ts, r["entry_price"])
            pnl += r["quantity"] * ((r["exit_price"] or base) - base) - (r["exit_costs"] or 0.0)
            if entry_ts.astimezone(IST).date() >= day:
                pnl -= r["entry_costs"] or 0.0
        for p in self.ledger.open_positions(book, part):
            base = ref(p.symbol, p.entry_ts, p.entry_price)
            pnl += p.quantity * ((p.last_price or base) - base)
            if p.entry_ts.astimezone(IST).date() >= day:
                pnl -= p.entry_costs
        return pnl

    def profit_lock_pct(self, part: Part) -> float:
        if self.s.playbook.on:
            return 0.0  # charter: the 20% ceiling (no new trades) replaces the 5% profit lock
        if part is Part.INTRADAY:
            return self.s.intraday.daily_profit_lock_pct
        if part is Part.SWING:
            return self.s.swing.daily_profit_lock_pct
        return 0.0

    def check_daily_profit_lock(self, book: str, part: Part, now: datetime, capital: float) -> Optional[str]:
        """The owner's daily target (15 Dec 2026): once a part's P&L for the day reaches
        `daily_profit_lock_pct` of its allocation, it is halted for the day. Returns the reason the
        first time it is reached, so the engine closes the part's positions; None otherwise."""
        pct = self.profit_lock_pct(part)
        day = now.astimezone(IST).date()
        if pct <= 0 or capital <= 0 or self.ledger.is_halted(book, part, day):
            return None
        reason = self.profit_lock_reason(book, part, now, capital)
        if reason:
            self.ledger.halt_part_for_day(book, part, day, now, reason)
        return reason

    def profit_lock_reason(self, book: str, part: Part, now: datetime, capital: float) -> Optional[str]:
        """Why the daily profit lock is reached now, or None. Halts nothing."""
        pct = self.profit_lock_pct(part)
        if pct <= 0 or capital <= 0:
            return None
        sleeve = capital * self.s.capital_split[part] / 100.0
        pnl = self.day_pnl(book, part, now)
        if pnl < sleeve * pct / 100.0:
            return None
        return (f"{self.PROFIT_LOCK} reached: today {pnl:+,.0f} = {pnl / sleeve * 100:+.1f}% of the "
                f"{part.value} allocation (target {pct:g}%)")

    def profit_locked(self, book: str, part: Part, day: date) -> bool:
        return (self.ledger.halt_reason(book, part, day) or "").startswith(self.PROFIT_LOCK)

    def check_intraday_daily_stop(self, book: str, now: datetime, capital: float) -> bool:
        """Halt intraday for the rest of the day after losing 1% of capital. Returns True if halted."""
        day = now.date()
        if self.ledger.is_halted(book, Part.INTRADAY, day):
            return True
        reason = self.intraday_day_loss_reason(book, now, capital)
        if reason:
            self.ledger.halt_part_for_day(book, Part.INTRADAY, day, now, reason)
            return True
        return False

    def intraday_day_loss_reason(self, book: str, now: datetime, capital: float) -> Optional[str]:
        """Why intraday's day loss has reached the limit, or None. Halts nothing."""
        limit = -capital * self.s.intraday.daily_loss_stop_pct / 100.0
        pnl = self.intraday_day_pnl(book, now.date())
        return f"day loss {pnl:.0f} reached limit {limit:.0f}" if capital > 0 and pnl <= limit else None

    # ---------------------------------------------------------------- entry approval
    def approve_entry(self, signal: Signal, book: str, now: datetime, brakes: BrakeState,
                      capital: float) -> Approval:
        part = signal.part
        sym = signal.instrument.symbol
        if self.ledger.kill_switch().get("active"):
            return Approval(False, "manual kill switch is on")
        if part in SATELLITES and not brakes.entries_allowed:
            return Approval(False, brakes.describe())
        if self.ledger.is_halted(book, part, now.date()):
            return Approval(False, f"{part.value} halted for the day")
        if sym in self.s.restricted_symbols:
            return Approval(False, f"{sym} is on the restricted list")
        if sym in self.surveillance:
            return Approval(False, f"{sym} is under exchange surveillance")
        if part in SATELLITES and self.s.event_filter and self.events is not None and self.calendar is not None:
            why = self.events.block_reason(part, sym, now.astimezone(IST).date(), self.calendar,
                                           self.s.results_lookahead_days)
            if why:
                return Approval(False, f"known event: {why}")
        holders = self.ledger.all_open_symbols().get(sym, [])
        if self.s.one_position_per_stock_across_parts:
            same_book = [h for h in holders if h.startswith(f"{book}:")]
            if same_book:
                return Approval(False, f"{sym} already held ({', '.join(same_book)})")
        elif f"{book}:{part.value}" in holders:
            return Approval(False, f"{sym} already held by {part.value}")
        if part is Part.INTRADAY and self.s.intraday.max_trades_per_day > 0:
            if self.ledger.entries_today(book, part, now.date()) >= self.s.intraday.max_trades_per_day:
                return Approval(False, f"intraday limit of {self.s.intraday.max_trades_per_day} trades a day reached")
        if part is Part.SWING:
            open_swing = self.ledger.open_positions(book, part)
            if 0 < self.s.swing.max_open <= len(open_swing):
                return Approval(False, f"swing already has {self.s.swing.max_open} open positions")
            sector = signal.instrument.sector or "unknown"
            same = [p for p in open_swing if (p.meta.get("sector") or "unknown") == sector]
            if signal.instrument.sector and 0 < self.s.swing.max_per_sector <= len(same):
                return Approval(False, f"swing already has {self.s.swing.max_per_sector} positions in {sector}")
        sleeve = capital * self.s.capital_split[part] / 100.0
        exposure = sum(p.market_value for p in self.ledger.open_positions(book, part))
        if exposure >= sleeve:
            return Approval(False, f"{part.value} already uses its {self.s.capital_split[part]:.0f}% allocation")
        multiplier = brakes.risk_multiplier if part in SATELLITES else 1.0
        if part in SATELLITES and self.s.playbook.on and book in ("paper", "live"):
            ok, why, mult = self.playbook_check(part, book, now, capital)
            if not ok:
                return Approval(False, why)
            multiplier *= mult
        return Approval(True, "approved", multiplier)

    # ---------------------------------------------------------------- the daily playbook (charter)
    DAILY_STOP = "playbook daily stop"
    PROTECT = "playbook protect"

    def satellite_day_pnl(self, book: str, now: datetime) -> float:
        return self.day_pnl(book, Part.SWING, now) + self.day_pnl(book, Part.INTRADAY, now)

    def losing_streak(self, book: str, day: date) -> int:
        """Losing days in a row before `day`, by the swing and intraday trades closed each day."""
        rows = self.ledger._q("SELECT substr(exit_ts,1,10) AS d, SUM(realized_pnl) AS pnl FROM positions "
                              "WHERE book=? AND status='closed' AND part IN ('swing','intraday') "
                              "AND substr(exit_ts,1,10) < ? GROUP BY d ORDER BY d DESC LIMIT 10",
                              (book, day.isoformat()))
        n = 0
        for r in rows:
            if (r["pnl"] or 0) >= 0:
                break
            n += 1
        return n

    def playbook_check(self, part: Part, book: str, now: datetime, capital: float) -> tuple:
        """(ok, reason, size multiplier) for a new swing or intraday trade under the daily playbook."""
        from axon.clock import parse_hhmm

        pb = self.s.playbook
        day = now.astimezone(IST).date()
        t = now.astimezone(IST).time()
        if part is Part.INTRADAY:
            if not (parse_hhmm(pb.intraday_start) <= t < parse_hhmm(pb.intraday_end)):
                return False, f"playbook: new intraday trades only {pb.intraday_start}-{pb.intraday_end}", 0.0
            if pb.max_intraday_trades > 0 and self.ledger.entries_today(book, part, day) >= pb.max_intraday_trades:
                return False, f"playbook: {pb.max_intraday_trades} intraday trades today already", 0.0
        if capital <= 0:
            return True, "", 1.0
        pnl = self.satellite_day_pnl(book, now)
        pct = pnl / capital * 100
        if pct <= -pb.daily_stop_pct:
            reason = f"{self.DAILY_STOP}: swing + intraday {pct:+.2f}% today (limit -{pb.daily_stop_pct:g}%)"
            for p in SATELLITES:
                self.ledger.halt_part_for_day(book, p, day, now, reason)
            return False, reason, 0.0
        if pct >= pb.ceiling_pct:
            return False, f"playbook ceiling: {pct:+.2f}% today (ceiling {pb.ceiling_pct:g}%)", 0.0
        mult = 1.0
        key = f"protect:{book}"
        seen = self.ledger.last_beat(key)
        reached = seen is not None and seen.astimezone(IST).date() == day
        if pct >= pb.protect_at_pct and not reached:
            self.ledger.beat(key, now, f"{pct:+.2f}%")
            reached = True
        if reached:
            if pct <= pb.protect_floor_pct:
                return False, (f"{self.PROTECT}: the day reached +{pb.protect_at_pct:g}% and fell back to "
                               f"{pct:+.2f}%; no more new trades today"), 0.0
            mult *= 0.5
        if pb.half_after_losing_days > 0 and self.losing_streak(book, day) >= pb.half_after_losing_days:
            mult *= 0.5
        return True, "", mult

    def approve_core_buy(self, symbol: str, book: str) -> Approval:
        """The core is never stopped by the brakes, but the kill switch, the restricted and
        surveillance lists and netting across parts still apply."""
        if self.ledger.kill_switch().get("active"):
            return Approval(False, "manual kill switch is on")
        if symbol in self.s.restricted_symbols:
            return Approval(False, f"{symbol} is on the restricted list")
        if symbol in self.surveillance:
            return Approval(False, f"{symbol} is under exchange surveillance")
        holders = [h for h in self.ledger.all_open_symbols().get(symbol, []) if h.startswith(f"{book}:")]
        if any(not h.endswith(":core") for h in holders):
            return Approval(False, f"{symbol} already held by {', '.join(holders)}")
        return Approval(True, "approved")

    def sleeve_room(self, book: str, part: Part, capital: float) -> float:
        """Money a part may still put in: its allocation less what it holds, and never more than
        the book's free cash (less 1% for charges), since swing and intraday may share the cash."""
        sleeve = capital * self.s.capital_split[part] / 100.0
        exposure = sum(p.market_value for p in self.ledger.open_positions(book, part))
        cash = self.ledger.book_state(book)["cash"]
        return max(0.0, min(sleeve - exposure, cash * 0.99))
