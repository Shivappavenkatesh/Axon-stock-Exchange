"""Backtests that run the code that trades (spec rollout step 3: backtest each part).

A backtest builds a complete Axon system through context.build (the same wiring as the
scheduler), swaps in HistoricalMarketData and a calendar of historical trading days, and
replays every day through Engine.run_cycle: the real strategies, risk engine, brakes,
sizing, cost model and paper broker. Its ledger lives in memory, so nothing touches the
paper or live books.

Each simulated day: 08:45 liquidity refresh, then cycles at 09:20 (open: core decides),
11:00 (low: stops), 13:30 (high: targets) and 15:15 (close: swing decides).

The spec's -15% brake closes swing and intraday "until the whole system is reviewed". A
backtest has nobody to review, so it simulates one: after `review_days` trading days, once
the drawdown is back under the -12% level, the lock is lifted. Every lift is in the report.
The debt ETF gets an assumed yield (`debt_yield_pct`, 6% a year), because LIQUIDBEES pays
its interest as units and its price stays flat.

Intraday is not backtested here (it needs 5-minute history). Core holds ETFs only, because
there is no point-in-time history of fundamentals.

  python -m axon backtest [--start 2018-01-01] [--end 2026-11-20] [--capital 10000000]
                          [--parts core,swing] [--set swing.stop_atr=2.5 ...]
"""

from __future__ import annotations

import dataclasses
import json
import logging
import math
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from axon.clock import IST, TradingCalendar
from axon.config import Settings, load_settings
from axon.history import NIFTY, HistoricalMarketData, HistoryStore
from axon.ledger import Ledger
from axon.models import Mode, Part

log = logging.getLogger(__name__)

CYCLES = (time(9, 20), time(11, 0), time(13, 30), time(15, 15))
BOOK = "paper"


@dataclass
class BacktestResult:
    start: str
    end: str
    capital: float
    parts: List[str]
    overrides: Dict[str, str]
    final_value: float
    cagr_pct: float
    nifty_cagr_pct: Optional[float]
    max_drawdown_pct: float
    sharpe: Optional[float]
    total_return_pct: float
    nifty_return_pct: Optional[float]
    costs: float
    est_tax: float
    halves: List[dict]
    reviews: List[dict]
    by_part: List[dict]
    exits: Dict[str, dict]
    pass_tests: Dict[str, dict]
    brakes: List[dict]
    days: int
    caveats: List[str] = field(default_factory=list)
    series: dict = field(default_factory=dict)


def apply_overrides(settings: Settings, overrides: Dict[str, str]) -> Settings:
    """'swing.stop_atr=2.5' -> settings.swing.stop_atr = 2.5 (types follow the defaults)."""
    for key, raw in overrides.items():
        section, _, name = key.partition(".")
        group = getattr(settings, section, None)
        if group is None or not dataclasses.is_dataclass(group) or not hasattr(group, name):
            raise ValueError(f"unknown setting {key}")
        current = getattr(group, name)
        value = type(current)(raw) if not isinstance(current, bool) else raw.lower() in {"1", "true", "yes"}
        settings = dataclasses.replace(settings, **{section: dataclasses.replace(group, **{name: value})})
    return settings


def _cagr(start_value: float, end_value: float, days: int) -> float:
    years = days / 365.25
    if years <= 0 or start_value <= 0 or end_value <= 0:
        return 0.0
    return ((end_value / start_value) ** (1 / years) - 1) * 100.0


def run_backtest(store: HistoryStore, *, start: date, end: date, capital: float = 10_000_000.0,
                 parts: Sequence[Part] = (Part.CORE, Part.SWING), overrides: Optional[Dict[str, str]] = None,
                 settings: Optional[Settings] = None, progress=None, review_days: int = 20,
                 debt_yield_pct: float = 6.0) -> BacktestResult:
    from axon.context import build

    overrides = overrides or {}
    s = settings or load_settings()
    s = apply_overrides(s, overrides)
    # core decides at the open in a backtest (a later cycle would see the day's low or high)
    s = dataclasses.replace(s, core=dataclasses.replace(s.core, decision_time="09:20"),
                            telegram_token="", telegram_chat_id="",
                            swing_universe_file=None, daily_store_path=None,  # replays use universe_file
                            playbook=dataclasses.replace(s.playbook, on=False))  # a backtest measures the strategy itself
    s = apply_overrides(s, {k: v for k, v in overrides.items() if k.startswith("playbook.")})

    from axon.strategies.core import load_core_assets
    from axon.universe import load_universe

    ledger = Ledger(":memory:")
    symbols = ([i.symbol for i in load_universe(s.universe_file)]
               + [i.symbol for i in load_core_assets(s.core_assets_file).by_role().values()] + [NIFTY.symbol])
    debt = load_core_assets(s.core_assets_file).debt
    source = HistoricalMarketData(store, symbols, {debt.symbol: debt_yield_pct} if debt and debt_yield_pct else None)
    all_days = source.trading_days()
    if not all_days:
        raise ValueError("no Nifty 50 history stored: run `python -m axon history download` first")
    days = [d for d in all_days if start <= d <= end]
    if len(days) < 2:
        raise ValueError(f"no stored trading days between {start} and {end}")

    # trading calendar from history: any weekday without a Nifty bar was a holiday
    have = set(all_days)
    holidays, d = {}, all_days[0]
    while d <= all_days[-1]:
        if d.weekday() < 5 and d not in have:
            holidays[d] = "no trading (from history)"
        d += timedelta(days=1)
    calendar = TradingCalendar(holidays)

    ax = build(s, ledger, alert_sender=lambda m: None, real_data=source)
    ax.calendar = calendar
    ax.engine.calendar = calendar
    # A backtest measures the strategy, not the operations: simulated orders skip the
    # Risk/Compliance agents and the message board (Trading's own checks still apply).
    ax.engine.gate = None
    ax.agents = None
    if Part.SWING in ax.engine.strategies:
        ax.engine.strategies[Part.SWING].calendar = calendar
    t0 = datetime.combine(days[0], time(8, 0), IST)
    for part in Part:
        ledger.set_mode(part, Mode.PAPER if part in parts else Mode.OFF, t0, "backtest")
    ledger.record_cash_flow(BOOK, "deposit", capital, t0, note="backtest capital")

    quiet = [logging.getLogger(n) for n in ("axon.engine", "axon.alerts")]
    old_levels = [q.level for q in quiet]
    for q in quiet:
        q.setLevel(logging.ERROR)  # alerts and cycle lines stay in the in-memory ledger
    reviews: List[dict] = []
    locked_since: Optional[int] = None
    try:
        for n, day in enumerate(days):
            ax.engine.refresh_liquidity(Mode.PAPER, datetime.combine(day, time(8, 45), IST))
            for t in CYCLES:
                ax.engine.run_cycle(datetime.combine(day, t, IST))
            close = source._bar(NIFTY.symbol, day)
            if close:
                ledger.save_benchmark(day, close.close)
            snap = ledger.snapshot_nav(BOOK, datetime.combine(day, time(15, 30), IST))
            if ledger.book_state(BOOK)["brake_locked"]:
                locked_since = n if locked_since is None else locked_since
                if n - locked_since >= review_days and snap["drawdown_pct"] < s.brakes.no_new_entries_at:
                    ledger.unlock_brakes(BOOK, datetime.combine(day, time(15, 31), IST), "backtest review")
                    reviews.append({"locked": days[locked_since].isoformat(), "restarted": day.isoformat(),
                                    "drawdown_pct": round(snap["drawdown_pct"], 2)})
                    locked_since = None
            else:
                locked_since = None
            if progress and (n % 50 == 0 or n == len(days) - 1):
                progress(n + 1, len(days), day, ledger.nav(BOOK))
    finally:
        for q, lvl in zip(quiet, old_levels):
            q.setLevel(lvl)
    result = _summarise(ax, ledger, days, capital, parts, overrides)
    result.reviews = reviews
    result.caveats[2] = (f"The debt ETF (LIQUIDBEES) is given an assumed {debt_yield_pct:g}% a year; its real price "
                         f"is flat because it pays interest as units.")
    return result


def _summarise(ax, ledger: Ledger, days: List[date], capital: float, parts, overrides) -> BacktestResult:
    from axon.evaluation import pass_test
    from axon.portfolio import by_part, performance, summary

    end_dt = datetime.combine(days[-1], time(15, 30), IST)
    perf = performance(ledger, BOOK)
    summ = summary(ledger, BOOK, end_dt)
    span = (days[-1] - days[0]).days
    values = perf["axon"]
    rets = [b / a - 1 for a, b in zip(values, values[1:]) if a]
    sharpe = None
    if len(rets) > 20 and statistics.pstdev(rets) > 0:
        sharpe = round(statistics.mean(rets) / statistics.pstdev(rets) * math.sqrt(252), 2)
    nifty = perf["nifty"]
    n_first = next((v for v in nifty if v), None)
    n_last = next((v for v in reversed(nifty) if v), None)
    nifty_ret = (n_last / n_first - 1) * 100 if n_first and n_last else None

    halves = []
    mid = len(perf["days"]) // 2
    for label, lo, hi in (("first half", 0, mid), ("second half", mid, len(perf["days"]) - 1)):
        if hi > lo:
            a0, a1 = values[lo], values[hi]
            n0, n1 = nifty[lo], nifty[hi]
            dd, peak = 0.0, 0.0
            for v in values[lo:hi + 1]:
                peak = max(peak, v)
                dd = min(dd, v / peak - 1)
            halves.append({"period": f"{perf['days'][lo]} to {perf['days'][hi]}", "label": label,
                           "axon_pct": round((a1 / a0 - 1) * 100, 2),
                           "nifty_pct": round((n1 / n0 - 1) * 100, 2) if n0 and n1 else None,
                           "max_drawdown_pct": round(-dd * 100, 2)})

    exits: Dict[str, dict] = defaultdict(lambda: {"trades": 0, "pnl": 0.0})
    for c in ledger.closed_positions(BOOK):
        reason = (c["exit_reason"] or "").split(" (")[0].split(":")[0]
        key = f"{c['part']}: {reason}"
        exits[key]["trades"] += 1
        exits[key]["pnl"] += c["realized_pnl"] or 0.0
    exits = {k: {"trades": v["trades"], "pnl": round(v["pnl"], 2),
                 "avg": round(v["pnl"] / v["trades"], 2)} for k, v in sorted(exits.items())}
    tests = {}
    for part in (Part.SWING,):
        if part in parts:
            t = pass_test(ledger, part, BOOK)
            tests[part.value] = {"trades": t.trades, "required": t.required, "avg_net": round(t.avg_net, 2),
                                 "net_pct": round(t.net_pct, 4), "profit_factor": round(t.profit_factor, 3),
                                 "passed": t.passed, "reason": t.reason}
    caveats = [
        "Survivorship bias: only today's 72-stock universe is tested; stocks delisted or dropped since are missing, "
        "which flatters swing results.",
        "Core holds ETFs only: there is no point-in-time history of fundamentals for the stock screen.",
        "The debt ETF (LIQUIDBEES) pays its return as units, so the debt share earns nothing here "
        "(roughly 6-7% a year is missing on it).",
        "Dividends are not added back to stock or ETF prices.",
        "Stops are filled at the day's low and targets at the day's high (daily bars only).",
        "Intraday is not tested: it needs 5-minute history.",
    ]
    return BacktestResult(
        start=days[0].isoformat(), end=days[-1].isoformat(), capital=capital, parts=[p.value for p in parts],
        overrides=dict(overrides), final_value=round(summ["value"], 2),
        cagr_pct=round(_cagr(100.0, values[-1], span), 2),
        nifty_cagr_pct=round(_cagr(n_first, n_last, span), 2) if n_first and n_last else None,
        max_drawdown_pct=round(-min(perf["drawdown"]), 2) if perf["drawdown"] else 0.0,
        sharpe=sharpe, total_return_pct=round(values[-1] - 100, 2),
        nifty_return_pct=round(nifty_ret, 2) if nifty_ret is not None else None,
        costs=summ["costs"], est_tax=summ["est_tax"], halves=halves, reviews=[],
        by_part=[p for p in by_part(ledger, BOOK, end_dt, ax.settings.capital_split) if p["part"] in
                 [x.value for x in parts]],
        exits=exits, pass_tests=tests,
        brakes=[{"day": b["ts"][:10], "level": b["level"], "drawdown_pct": round(b["drawdown_pct"], 2)}
                for b in ledger.brake_events(BOOK)],
        days=len(days), caveats=caveats,
        series={"days": perf["days"], "axon": perf["axon"], "nifty": perf["nifty"], "drawdown": perf["drawdown"]},
    )


def render_report(r: BacktestResult) -> str:
    beat = (r.nifty_cagr_pct is not None and r.cagr_pct > r.nifty_cagr_pct)
    lines = [f"# Axon backtest {r.start} to {r.end}", "",
             f"**{'Beat' if beat else 'Did not beat'} the Nifty 50:** {r.cagr_pct:+.2f}% a year against "
             f"{r.nifty_cagr_pct:+.2f}% a year, with a worst drawdown of {r.max_drawdown_pct:.1f}% "
             f"(limit 15%)." if r.nifty_cagr_pct is not None else f"CAGR {r.cagr_pct:+.2f}%.", "",
             f"Parts: {', '.join(r.parts)}. Capital ₹{r.capital:,.0f}. {r.days} trading days."
             + (f" Settings changed: {', '.join(f'{k}={v}' for k, v in r.overrides.items())}." if r.overrides else ""),
             "", "| Measure | Axon | Nifty 50 |", "|---|---|---|",
             f"| Total return | {r.total_return_pct:+.2f}% | "
             f"{(f'{r.nifty_return_pct:+.2f}%' if r.nifty_return_pct is not None else '—')} |",
             f"| Return a year (CAGR) | {r.cagr_pct:+.2f}% | "
             f"{(f'{r.nifty_cagr_pct:+.2f}%' if r.nifty_cagr_pct is not None else '—')} |",
             f"| Worst drawdown | {r.max_drawdown_pct:.2f}% | |",
             f"| Sharpe ratio | {r.sharpe if r.sharpe is not None else '—'} | |",
             f"| Final value | ₹{r.final_value:,.0f} | |",
             f"| Charges and est. tax | ₹{r.costs:,.0f} + ₹{r.est_tax:,.0f} | |", "",
             "## Out-of-sample check (first half against second half)", "",
             "| Period | Axon | Nifty 50 | Worst drawdown |", "|---|---|---|---|"]
    for h in r.halves:
        nifty = f"{h['nifty_pct']:+.2f}%" if h["nifty_pct"] is not None else "—"
        lines.append(f"| {h['period']} | {h['axon_pct']:+.2f}% | {nifty} | {h['max_drawdown_pct']:.2f}% |")
    lines += ["", "## By part", "", "| Part | Trades | Win rate | Realised P&L | Open P&L | Charges |",
              "|---|---|---|---|---|---|"]
    for p in r.by_part:
        win = f"{p['win_rate']:.0f}%" if p["win_rate"] is not None else "—"
        lines.append(f"| {p['part']} | {p['trades']} | {win} | ₹{p['realised']:,.0f} | ₹{p['unrealised']:,.0f} | "
                     f"₹{p['costs']:,.0f} |")
    if r.pass_tests:
        lines += ["", "## Pass tests", ""]
        for part, t in r.pass_tests.items():
            lines.append(f"- {part}: {t['trades']} trades, average {t['avg_net']:+,.0f} after costs and tax: "
                         f"{'PASSED' if t['passed'] else 'not passed'} ({t['reason']})")
    if r.exits:
        lines += ["", "## Exits by reason", "", "| Exit | Trades | Total P&L | Average |", "|---|---|---|---|"]
        for k, v in r.exits.items():
            lines.append(f"| {k} | {v['trades']} | ₹{v['pnl']:,.0f} | ₹{v['avg']:,.0f} |")
    locks = [b for b in r.brakes if b["level"] >= 15]
    lines += ["", f"## Brakes: {len(r.brakes)} level changes, {len(locks)} at -15%", ""]
    lines += [f"- {b['day']}: -15% lock at drawdown {b['drawdown_pct']:.1f}%: swing and intraday closed" for b in locks]
    lines += [f"- {v['restarted']}: restarted after a simulated review (locked {v['locked']}, drawdown "
              f"{v['drawdown_pct']:.1f}%)" for v in r.reviews]
    if not locks:
        lines.append("No -15% lock.")
    lines += ["", "## Read with care", ""] + [f"- {c}" for c in r.caveats]
    return "\n".join(lines) + "\n"


def save_report(r: BacktestResult, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    import os
    import uuid

    # unique even when several backtests finish in the same second (parallel research runs)
    stamp = f"{datetime.now(IST):%Y%m%d-%H%M%S}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    path = folder / f"backtest-{stamp}.md"
    path.write_text(render_report(r), encoding="utf-8")
    (folder / f"backtest-{stamp}.json").write_text(json.dumps(dataclasses.asdict(r), indent=1), encoding="utf-8")
    return path


__all__ = ["run_backtest", "render_report", "save_report", "apply_overrides", "BacktestResult"]
