"""Per-part mode changes (finding 11). The only way to change a mode: logged, announced,
and stored in the ledger so a restart keeps it. There is no startup flag."""

from __future__ import annotations

from datetime import datetime

from axon.alerts import Alerter
from axon.config import Settings
from axon.evaluation import pass_test
from axon.ledger import Ledger
from axon.models import IMPLEMENTED_PARTS, Mode, Part


class ModeChangeRefused(Exception):
    pass


# Intraday goes LIVE only on scans that reach its whole list (29 Dec 2026: a scan stopped by its
# time budget left 576 of 1,000 stocks unchecked). Judged on the paper book's last few trading days.
SCAN_GATE_DAYS = 5          # trading days of paper scans looked at
SCAN_GATE_COMPLETE = 0.90   # share of those scans that must be complete (each reaching 95% of its stocks)


def scan_coverage(ledger: Ledger, book: str = Mode.PAPER.book, days: int = SCAN_GATE_DAYS) -> dict:
    """How complete the intraday scans were on the last `days` trading days that had scans."""
    from axon.engine import SCAN_COVERAGE_CHECK

    rows, seen = [], []
    for r in ledger.recent_checks(SCAN_COVERAGE_CHECK, book):
        day = str(r["ts"])[:10]
        if day not in seen:
            if len(seen) == days:
                break
            seen.append(day)
        rows.append(r)
    complete = sum(1 for r in rows if r["ok"])
    share = complete / len(rows) if rows else 0.0
    ok = len(seen) >= days and share >= SCAN_GATE_COMPLETE
    return {"days": len(seen), "scans": len(rows), "complete": complete, "share": share, "passed": ok,
            "reason": (f"{complete} of {len(rows)} scans complete on the last {len(seen)} trading days"
                       + ("" if ok else f" (needs {SCAN_GATE_DAYS} days and {SCAN_GATE_COMPLETE:.0%})"))}


def live_confirmation_text(part: Part) -> str:
    return f"LIVE {part.value}"


def change_mode(*, ledger: Ledger, alerter: Alerter, settings: Settings, part: Part, new_mode: Mode,
                actor: str, now: datetime, confirm: str = "") -> Mode:
    old = ledger.get_mode(part)
    if new_mode == old:
        return old
    if new_mode is not Mode.OFF and part not in IMPLEMENTED_PARTS:
        raise ModeChangeRefused(f"{part.value} is not built yet; it can only be OFF")
    open_in_old_book = ledger.open_positions(old.book, part) if old is not Mode.OFF else []
    if open_in_old_book:
        raise ModeChangeRefused(
            f"{part.value} has {len(open_in_old_book)} open position(s) in {old.value} mode; close them first")
    if new_mode is Mode.LIVE:
        if old is Mode.TEST:
            raise ModeChangeRefused("TEST mode uses random prices and can never go straight to LIVE; use PAPER first")
        if confirm.strip() != live_confirmation_text(part):
            raise ModeChangeRefused(f"type '{live_confirmation_text(part)}' to confirm")
        if not settings.static_ip:
            raise ModeChangeRefused("set AXON_STATIC_IP (the IP registered with Angel One) before going live")
        if part is Part.INTRADAY:
            # intraday is on probation: live only after the LIVE gate passes on paper
            # (60 trades, net >= +0.30% a trade after costs and tax, PF > 1.3)
            result = pass_test(ledger, part, Mode.PAPER.book, live_gate=True)
            if not result.passed:
                raise ModeChangeRefused(f"{part.value} has not passed its paper test: {result.reason}")
            cover = scan_coverage(ledger)
            if not cover["passed"]:
                raise ModeChangeRefused(f"intraday scans do not yet reach the whole list: {cover['reason']}")
        else:
            # core and swing: live after a paper run of 2-3 months (spec rollout); swing also
            # needs its full paper pass test (60 trades, 15 Dec 2026: a stronger pass)
            first = ledger.first_activity(Mode.PAPER.book, part)
            days = (now - first).days if first else 0
            if days < settings.paper_run_days:
                raise ModeChangeRefused(f"{part.value} needs a paper run of {settings.paper_run_days} days before LIVE "
                                        f"({days} so far)")
            if part is Part.SWING:
                result = pass_test(ledger, part, Mode.PAPER.book, live_gate=True)
                if not result.passed:
                    raise ModeChangeRefused(f"swing has not passed its paper test: {result.reason}")
    ledger.set_mode(part, new_mode, now, actor)
    alerter.send(f"Mode change: {part.value} {old.value.upper()} -> {new_mode.value.upper()} (by {actor})", now)
    return old
