"""Analytics' "why" sections of the daily report (agent charter, owner 31 Dec 2026).

  why        where today's satellite result came from: by entry cycle and hour, the busiest
             cycle's share, exit reasons, top picks against the rest; a flag when one cycle
             carries more than half of the day's loss
  rules      before and after each rule change: average net per trade in the 20 trading days
             before and after. Under 20 days after, it is "inconclusive"; then a FINDING
  goal       the 0.5% a day goal as a scorecard only: never a reason to trade more

Advisory: nothing here changes an order, a setting or a list.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Dict, List, Optional

GOAL_PCT = 0.5          # the owner's goal, a scorecard (charter)
MIN_DAYS = 20           # days after a rule change before a finding
BUSY_SHARE = 0.5        # one cycle with more than this share of the day's loss is flagged

# Rule changes the before/after record follows: (date in force, part, what)
RULE_CHANGES = [
    ("2026-12-31", "intraday", "stop at most 1% of the trade"),
    ("2026-12-31", "intraday", "VWAP exit, no 2 ATR target"),
    ("2026-12-31", "swing", "hold winners (5% trail after +10%)"),
    ("2027-01-01", "all", "paper equals LIVE (charter)"),
]


def _net_pct(p: dict) -> float:
    cost = (p.get("entry_price") or 0) * (p.get("quantity") or 0)
    return (p.get("realized_pnl") or 0.0) / cost * 100 if cost else 0.0


def _slot(ts: str) -> str:
    hh, mm = int(ts[11:13]), int(ts[14:16])
    return f"{hh:02d}:{mm - mm % 5:02d}"


def _top_pick_keys(ledger, day: date, book: str) -> set:
    return {(o["symbol"], o["ts"][:16]) for o in ledger.orders(book=book, day=day)
            if o["side"] == "BUY" and "top pick" in (o.get("reason") or "")}


def why_section(ledger, day: date, book: str = "paper") -> List[str]:
    rows = [p for p in ledger.closed_positions(book=book, day=day) if p["part"] in ("intraday", "swing")]
    out = ["## Why: where today's result came from (Analytics)"]
    if not rows:
        return out + ["No swing or intraday trade closed today."]
    total = sum(p["realized_pnl"] or 0 for p in rows)
    wins = sum(1 for p in rows if (p["realized_pnl"] or 0) > 0)
    out.append(f"{len(rows)} closed, {wins} won, net {total:+,.0f}.")
    by_cycle: Dict[str, list] = defaultdict(list)
    by_hour: Dict[str, list] = defaultdict(list)
    by_exit: Dict[str, list] = defaultdict(list)
    for p in rows:
        by_cycle[_slot(p["entry_ts"])].append(p)
        by_hour[p["entry_ts"][11:13] + ":00"].append(p)
        by_exit[(p.get("exit_reason") or "unknown").split(":")[0].split("(")[0].strip()[:40]].append(p)

    def line(label, ps):
        pnl = sum(p["realized_pnl"] or 0 for p in ps)
        w = sum(1 for p in ps if (p["realized_pnl"] or 0) > 0)
        avg = sum(_net_pct(p) for p in ps) / len(ps)
        return f"| {label} | {len(ps)} | {w} | {pnl:+,.0f} | {avg:+.2f}% |"

    head = ["| | Trades | Won | Net | Avg a trade |", "|---|---|---|---|---|"]
    out += ["", "By entry hour:"] + head + [line(h, ps) for h, ps in sorted(by_hour.items())]
    busiest, ps = max(by_cycle.items(), key=lambda kv: len(kv[1]))
    busy_pnl = sum(p["realized_pnl"] or 0 for p in ps)
    out += ["", f"Busiest cycle {busiest}: {len(ps)} of {len(rows)} trades ({len(ps) / len(rows):.0%}), "
                f"net {busy_pnl:+,.0f}."]
    if total < 0 and busy_pnl < 0 and busy_pnl / total > BUSY_SHARE:
        out.append(f"FLAG: the {busiest} cycle carries {busy_pnl / total:.0%} of the day's loss.")
    out += ["", "By exit:"] + head + [line(k, v) for k, v in sorted(by_exit.items(), key=lambda kv: -len(kv[1]))]
    tops = _top_pick_keys(ledger, day, book)
    if tops:
        top = [p for p in rows if (p["symbol"], p["entry_ts"][:16]) in tops]
        rest = [p for p in rows if (p["symbol"], p["entry_ts"][:16]) not in tops]
        out += ["", "Top picks against the rest:"] + head
        out += [line("top picks", top)] if top else []
        out += [line("the rest", rest)] if rest else []
    return out


def _trading_days(ledger, book: str) -> List[str]:
    return [r["d"] for r in ledger._q("SELECT DISTINCT substr(exit_ts,1,10) AS d FROM positions WHERE book=? AND "
                                      "status='closed' ORDER BY d", (book,))]


def rules_section(ledger, day: date, book: str = "paper") -> List[str]:
    out = ["## Before and after each rule change (Analytics)"]
    days = [d for d in _trading_days(ledger, book) if d <= day.isoformat()]
    closed = [p for p in ledger.closed_positions(book=book) if (p["exit_ts"] or "")[:10] <= day.isoformat()]
    for since, part, what in RULE_CHANGES:
        if since > day.isoformat():
            continue
        before_days = [d for d in days if d < since][-MIN_DAYS:]
        after_days = [d for d in days if d >= since][:MIN_DAYS]
        mine = [p for p in closed if part == "all" or p["part"] == part]
        before = [p for p in mine if p["exit_ts"][:10] in before_days]
        after = [p for p in mine if p["exit_ts"][:10] in after_days]

        def avg(ps):
            return f"{sum(_net_pct(p) for p in ps) / len(ps):+.2f}% over {len(ps)} trades" if ps else "no trades"

        state = (f"FINDING after {len(after_days)} days" if len(after_days) >= MIN_DAYS
                 else f"inconclusive ({len(after_days)} of {MIN_DAYS} days)")
        out.append(f"- {since} {part}: {what}. Before {avg(before)}; after {avg(after)}. {state}.")
    return out


def _nav_on(ledger, book: str, day: date, before: bool) -> Optional[dict]:
    op = "<" if before else "<="
    rows = ledger._q(f"SELECT ts, nav FROM nav_history WHERE book=? AND substr(ts,1,10) {op} ? ORDER BY ts DESC LIMIT 1",
                     (book, day.isoformat()))
    return dict(rows[0]) if rows else None


def daily_returns(ledger, book: str, day: date) -> List[tuple]:
    """(day, % return) for each day up to `day`, from the value per unit at each day's last record:
    deposits and withdrawals buy or redeem units, so they do not count as gains."""
    rows = ledger._q("SELECT substr(ts,1,10) AS d, nav_per_unit AS npu, drawdown_pct AS dd FROM nav_history "
                     "WHERE book=? AND substr(ts,1,10)<=? ORDER BY ts", (book, day.isoformat()))
    last: Dict[str, float] = {}
    for r in rows:
        last[r["d"]] = r["npu"]
    days = sorted(last)
    return [(d, (last[d] / last[p] - 1) * 100) for p, d in zip(days, days[1:]) if last[p]]


def goal_section(ledger, day: date, book: str = "paper") -> List[str]:
    """Charter scorecard: rolling 20-day average (goal 0.5% a day), days at 0.5% or more (6 in 10),
    net edge per intraday trade (+0.25%), trades a day (1-3), costs as a share of gross profit (under
    30%), worst drop from peak (under 10% at 1x)."""
    out = [f"## Goal scorecard ({GOAL_PCT}% a day; a scorecard, never a reason to trade more)"]
    rets = daily_returns(ledger, book, day)
    if not rets or rets[-1][0] != day.isoformat():
        return out + ["No book value recorded for today and the day before."]
    last20 = [r for _, r in rets[-MIN_DAYS:]]
    avg = sum(last20) / len(last20)
    hit = sum(1 for r in last20 if r >= GOAL_PCT)
    out.append(f"| Measure | Now | Goal |")
    out.append("|---|---|---|")
    out.append(f"| Today | {rets[-1][1]:+.2f}% | {GOAL_PCT}% |")
    out.append(f"| Rolling average, last {len(last20)} days | {avg:+.2f}% | {GOAL_PCT}% or more |")
    out.append(f"| Days at {GOAL_PCT}% or more | {hit} of {len(last20)} | 6 in 10 |")
    since = rets[-MIN_DAYS][0] if len(rets) >= MIN_DAYS else rets[0][0]
    trades = [p for p in ledger.closed_positions(book=book, part=None)
              if p["part"] == "intraday" and (p["exit_ts"] or "")[:10] >= since]
    if trades:
        net = sum(_net_pct(p) for p in trades) / len(trades)
        tdays = len({p["exit_ts"][:10] for p in trades})
        out.append(f"| Net a trade, intraday ({len(trades)} trades) | {net:+.2f}% | +0.25% or more |")
        out.append(f"| Intraday trades a day | {len(trades) / max(tdays, 1):.1f} | 1-3 |")
        gross = sum((p["realized_pnl"] or 0) + (p["entry_costs"] or 0) + (p["exit_costs"] or 0) for p in trades)
        costs = sum((p["entry_costs"] or 0) + (p["exit_costs"] or 0) for p in trades)
        share = f"{costs / gross:.0%}" if gross > 0 else f"all of it (gross {gross:+,.0f}, costs {costs:,.0f})"
        out.append(f"| Costs as a share of gross profit | {share} | under 30% |")
    dd = ledger._q("SELECT MAX(drawdown_pct) AS m FROM nav_history WHERE book=? AND substr(ts,1,10)<=?",
                   (book, day.isoformat()))
    if dd and dd[0]["m"] is not None:
        out.append(f"| Worst drop from peak | {dd[0]['m']:.1f}% | under 10% |")
    if len(rets) < MIN_DAYS:
        out.append(f"({len(rets)} of {MIN_DAYS} days so far: too early to judge.)")
    return out


def sections(ledger, day: date, book: str = "paper") -> List[str]:
    out: List[str] = []
    for fn in (why_section, rules_section, goal_section):
        try:
            out += [""] + fn(ledger, day, book)
        except Exception as exc:  # noqa: BLE001 - the report must still go out
            out += ["", f"({fn.__name__} failed: {exc})"]
    return out
