"""Learning agent: the strategy register and the review after a losing week or a brake event
(docs/AXON_BASE_SCOPE.md section 10).

Strategy register  every strategy Axon has run or tested, with its stage. Stages change only on
                   your decision (`python -m axon strategy NAME STAGE --note ...`); Learning
                   records them and never changes a stage itself. It is seeded once from what the
                   project has already decided.
Weekly review      on the last trading day of a week in which any part lost money or a brake fired:
                   the week's results, each paper part against its pass test and against Research's
                   backtest expectation, the peer-review findings, and proposals for your decision.
                   Advisory: nothing changes a setting, a rule or an order.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

STAGES = ("idea", "backtest", "rejected", "paper", "live-eligible", "live", "retired")

# What was decided before the register existed (see docs/research and the project notes).
SEED = [
    ("core ETF allocation", "core", "", "long-term ETF holdings; in paper since Nov 2026"),
    ("swing trend", "swing", "", "trend entries with ATR stop, half sold at 2-3R; in paper since Nov 2026"),
    ("intraday VWAP momentum", "intraday", "", "live intraday rule; backtest 2020-26 gross ~0, net -0.4R; "
                                               "kept in paper on the top 1000 stocks to 21 Jan 2027 by your decision"),
    ("opening-range breakout", "intraday", "rejected", "27 Nov 2026: loses after costs on NSE 2020-26"),
    ("reversal bounce (3-5 day losers)", "swing", "rejected", "30 Nov 2026: all 16 variants fail; edge ~0.03%, costs 0.39%"),
    ("sector leader", "intraday", "rejected", "30 Nov 2026: gross ~0, fails even at Rs 1 lakh"),
    ("last hour", "intraday", "rejected", "30 Nov 2026: gross ~0; 15:15/15:20 bars missing since Aug 2026"),
    ("morning move 09:15/09:30 to 10:30", "intraday", "rejected", "17 Dec 2026: 7 engines lose every year"),
    ("intraday shorts (VWAP mirror)", "intraday", "rejected", "16 Dec 2026: all market types fail, net -0.1%"),
    ("results-day drift", "swing", "rejected", "15 Dec 2026: fails the six pass rules"),
    ("walk-forward ML learner", "swing", "paper", "3 Dec 2026: fails the 6-year test (IC ~0 since Dec 2024); "
                                                  "paper record only, never trades the book"),
]


def seed(ledger, now: datetime) -> int:
    """Fill an empty register once. Parts in PAPER or LIVE take their stage from the modes."""
    if ledger.strategies():
        return 0
    modes = {p.value: m.value for p, m in ledger.modes().items()}
    for name, part, stage, note in SEED:
        st = stage or {"paper": "paper", "live": "live"}.get(modes.get(part, "off"), "backtest")
        ledger.set_strategy(name, part, st, now, note, by="seed (decisions before the register)")
    return len(SEED)


def set_stage(ledger, name: str, stage: str, now: datetime, note: str = "", part: str = "") -> dict:
    """Your decision, recorded. A new name needs its part."""
    if stage not in STAGES:
        raise ValueError(f"stage must be one of: {', '.join(STAGES)}")
    have = {s["name"]: s for s in ledger.strategies()}
    if name not in have and not part:
        raise ValueError(f"{name!r} is not in the register; give its part (core, swing or intraday)")
    ledger.set_strategy(name, part or have[name]["part"], stage, now, note, by="owner")
    return {s["name"]: s for s in ledger.strategies()}[name]


def render_register(ledger) -> str:
    rows = ledger.strategies()
    L = ["| strategy | part | stage | since | note |", "|---|---|---|---|---|"]
    L += [f"| {r['name']} | {r['part']} | {r['stage']} | {r['since'][:10]} | {r['note']} |" for r in rows]
    return "\n".join(L)


# ---------------------------------------------------------------------- the weekly review
def needs_review(week: dict) -> List[str]:
    why = [f"{k} lost {r['pnl']:,.0f} this week" for k, r in sorted(week["parts"].items()) if r["pnl"] < 0]
    if week["brakes"]:
        why.append(f"{week['brakes']} brake event(s) this week")
    return why


def compare(paper: Dict[str, dict], expected: dict) -> List[dict]:
    """Each paper part's pass-test figures against Research's backtest expectation."""
    out = []
    for part, t in paper.items():
        e = expected.get(part) or {}
        row = {"part": part, "paper_trades": t["trades"], "paper_net_pct": t["net_pct"],
               "paper_pf": t["profit_factor"], "passed": t["passed"], "reason": t["reason"],
               "expected_net_pct": e.get("avg_net_pct"), "expected_pf": e.get("profit_factor"),
               "expected_period": e.get("period", "")}
        if e.get("avg_net_pct") is None:
            row["reading"] = "no backtest expectation yet (Research refreshes it each week)"
        elif t["trades"] < 20:
            row["reading"] = f"too few paper trades ({t['trades']}) to compare"
        elif t["net_pct"] < e["avg_net_pct"] - 0.25:
            row["reading"] = "doing worse than its backtest: check costs, fills and the market type"
        elif t["net_pct"] > e["avg_net_pct"] + 0.25:
            row["reading"] = "doing better than its backtest: probably luck until the sample grows"
        else:
            row["reading"] = "in line with its backtest"
        out.append(row)
    return out


def proposals(rows: List[dict], findings: List[dict]) -> List[str]:
    out = []
    for r in rows:
        if r["expected_net_pct"] is not None and r["expected_net_pct"] < 0:
            out.append(f"{r['part']}: its own backtest loses after costs ({r['expected_net_pct']:+.2f}% a trade). "
                       "Paper results like these are expected, not a breakdown; do not tune it on this week.")
        elif r["reading"].startswith("doing worse"):
            out.append(f"{r['part']}: ask Research to re-run the backtest on the latest data and compare fills "
                       "with the cost model before any change.")
    for f in findings:
        out.append(f"peer review: '{f['name']}' is {f['verdict']} over {f['days']} days; Research can test it "
                   "as a frozen rule in a separate backtest.")
    if not out:
        out.append("No change proposed: one week is not evidence. Keep the pass tests as the gate.")
    return out


def review(ledger, week: dict, paper: Dict[str, dict], expected: dict, findings: List[dict], iso_week: str) -> str:
    why = needs_review(week)
    rows = compare(paper, expected)
    L = [f"# Learning review {iso_week}", "", "Why: " + "; ".join(why) + ".", "",
         "Advisory: nothing here changes a setting, a rule or an order. Stages change only on your decision.", "",
         "## The week", "", "| book: part | closed trades | P&L |", "|---|---|---|"]
    L += [f"| {k} | {r['trades']} | {r['pnl']:+,.0f} |" for k, r in sorted(week["parts"].items())]
    L += ["", f"Brake events: {week['brakes']}. Nifty 50: "
          + (f"{week['nifty_pct']:+.2f}%." if week.get("nifty_pct") is not None else "not recorded."), "",
          "## Paper against the backtest", "",
          "| part | paper trades | paper avg net | paper PF | backtest avg net | backtest PF | reading |",
          "|---|---|---|---|---|---|---|"]
    for r in rows:
        ex = "-" if r["expected_net_pct"] is None else f"{r['expected_net_pct']:+.2f}%"
        epf = "-" if r["expected_pf"] is None else f"{r['expected_pf']:.2f}"
        L.append(f"| {r['part']} | {r['paper_trades']} | {r['paper_net_pct']:+.2f}% | {r['paper_pf']:.2f} | {ex} | "
                 f"{epf} | {r['reading']} |")
    L += ["", "## Proposals for your decision", ""] + [f"- {p}" for p in proposals(rows, findings)]
    L += ["", "## Strategy register", "", render_register(ledger), ""]
    return "\n".join(L)


def write_review(text: str, folder: Path, iso_week: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"learning_review_{iso_week}.md"
    path.write_text(text, encoding="utf-8")
    return path


def paper_figures(ledger, tax) -> Dict[str, dict]:
    from axon.evaluation import pass_test
    from axon.models import Mode, Part

    out = {}
    for part, mode in ledger.modes().items():
        if mode in (Mode.PAPER, Mode.LIVE) and part is not Part.CORE:
            t = pass_test(ledger, part, mode.book, tax)
            out[part.value] = {"trades": t.trades, "net_pct": t.net_pct, "profit_factor": t.profit_factor,
                               "passed": t.passed, "reason": t.reason}
    return out


def latest_findings(reports_dir: Path, book: str = "paper") -> List[dict]:
    from axon.peer_aggregate import findings
    import json

    p = reports_dir / f"peer_review_aggregate_{book}.json"
    try:
        return findings(json.loads(p.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError):
        return []


def maybe_review(ledger, settings, calendar, day, expected: Optional[dict] = None) -> Optional[Path]:
    """The Learning agent's job on the last trading day of a week."""
    from axon.reconcile import week_days, weekly

    week = weekly(ledger, week_days(day, calendar))
    if not needs_review(week):
        return None
    y, wk, _ = day.isocalendar()
    iso_week = f"{y}-W{wk:02d}"
    text = review(ledger, week, paper_figures(ledger, settings.tax), expected or {},
                  latest_findings(settings.reports_dir), iso_week)
    return write_review(text, settings.reports_dir, iso_week)
