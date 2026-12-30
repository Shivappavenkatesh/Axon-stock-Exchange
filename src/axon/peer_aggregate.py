"""Peer review across days (docs/AXON_PEER_REVIEW_SCOPE.md, step 3: aggregate and pattern check).

Reads the daily peer-review reports (reports/peer_review_<day>_<book>.json, axon/peer_review.py)
and asks, across all days so far, whether any difference between what Axon bought and what it
passed over repeats. It computes only from those reports: no new prices, no look-ahead.

The unit is the trading day, not the stock. On one day the stocks move together (one market),
so 600 symbol-days from one session are one piece of evidence, not 600. Each comparison is a
series of daily differences in average net % (after costs) between two groups from the same
decision windows, e.g. "bought minus the evaluated universe".

Each comparison gets:
- n days, mean, share of days it was positive;
- a 95% range widened for the number of comparisons made (Bonferroni), because the best of many
  comparisons looks good by chance;
- a walk-forward check: the earlier 60% of days are exploration and the later 40% the check.
  A pattern is "confirmed" only if the check days agree in sign with the exploration days and
  their widened range excludes zero. Below MIN_DAYS days everything is "inconclusive".

Advisory only (scope: agent roles and trust boundaries). Nothing here changes a setting, a rule
or an order; a confirmed pattern is a hypothesis for Research to backtest, freeze and paper-test.
"""

from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from axon.clock import IST

MIN_DAYS = 20          # days before any pattern is judged
EXPLORE_SHARE = 0.6    # earlier share of days used to explore; the rest checks
from axon.peer_review import FACTOR_NAMES  # noqa: E402
RANK_BUCKETS = ((1, 10, "rank 1-10"), (11, 50, "rank 11-50"), (51, 10**9, "rank 51+"))
UNIVERSE = "evaluated universe (from first cycle)"


def _mean(xs: Sequence[float]) -> Optional[float]:
    return statistics.fmean(xs) if xs else None


def _nets(items: Sequence[dict]) -> List[float]:
    return [i["net"] for i in items if i.get("net") is not None]


def day_values(report: dict) -> Dict[str, float]:
    """One report -> the day's average net % for each group that had outcomes."""
    out: Dict[str, float] = {}
    intr = report.get("intraday") or {}
    groups = intr.get("groups") or {}
    for key, g in (("bought", "filled"), ("qualified, not bought", "qualified, not bought"),
                   ("no signal", "evaluated, no signal")):
        m = _mean(_nets(groups.get(g, [])))
        if m is not None:
            out[key] = m
    uni = (intr.get("summary") or {}).get(UNIVERSE) or {}
    if uni.get("n"):
        out["universe"] = uni["mean"]
    if "bought" in out or "qualified, not bought" in out:
        signals = _nets(groups.get("filled", [])) + _nets(groups.get("qualified, not bought", []))
        out["all signals"] = statistics.fmean(signals)
    # why qualified stocks were passed over
    by_reason: Dict[str, List[float]] = defaultdict(list)
    for i in groups.get("qualified, not bought", []):
        if i.get("net") is not None:
            by_reason[i["outcome"]].append(i["net"])
    for reason, xs in by_reason.items():
        out[f"passed over: {reason}"] = statistics.fmean(xs)
    # signal rank (1 = the strongest signal of its cycle)
    by_rank: Dict[str, List[float]] = defaultdict(list)
    for i in groups.get("filled", []) + groups.get("qualified, not bought", []):
        if i.get("net") is None or not i.get("rank"):
            continue
        for lo, hi, label in RANK_BUCKETS:
            if lo <= i["rank"] <= hi:
                by_rank[label].append(i["net"])
    for label, xs in by_rank.items():
        out[label] = statistics.fmean(xs)
    # does the ranking pick better? top 5 against the other signals, and each factor's halves (30 Dec 2026)
    for key, s in (intr.get("splits") or {}).items():
        if s.get("n"):
            out[f"split: {key}"] = s["mean"]
    # the bought stocks' real paper result against the model's exit at 14:45
    gaps = [i["actual_pct"] - i["net"] for i in groups.get("filled", [])
            if i.get("actual_pct") is not None and i.get("net") is not None]
    if gaps:
        out["paper result minus model"] = statistics.fmean(gaps)
    # swing: decisions that matured today, per horizon
    for h, m in ((report.get("swing") or {}).get("matured") or {}).items():
        s = m.get("summary") or {}
        for key, g in (("bought", "filled"), ("qualified, not bought", "qualified, not bought"),
                       ("universe", "evaluated universe")):
            if (s.get(g) or {}).get("n"):
                out[f"swing {h}d: {key}"] = s[g]["mean"]
        for g, v in s.items():
            if (g.startswith("top ") or g == "other signals" or g.endswith(" half")) and v.get("n"):
                out[f"swing {h}d: split: {g}"] = v["mean"]
    return out


# (name, part, minuend, subtrahend, what it tells)
COMPARISONS: List[Tuple[str, str, str, str, str]] = [
    ("bought vs universe", "intraday", "bought", "universe",
     "does Axon's intraday pick beat simply holding every evaluated stock from the first cycle?"),
    ("bought vs passed over", "intraday", "bought", "qualified, not bought",
     "among stocks that qualified, did the ones bought do better than the ones passed over?"),
    ("signal vs universe", "intraday", "all signals", "universe",
     "does the entry signal itself pick better stocks, whatever was bought?"),
    ("no signal vs universe", "intraday", "no signal", "universe",
     "do the stocks the rules turned down do worse (the rules screening out losers)?"),
    ("paper fills vs model", "intraday", "paper result minus model", "",
     "how far the real paper result differs from the model's 14:45 exit (stops, profit lock, fills)"),
]


def _dynamic_comparisons(days: Sequence[Dict[str, float]]) -> List[Tuple[str, str, str, str, str]]:
    keys = sorted({k for d in days for k in d})
    out = []
    for k in keys:
        if k.startswith("passed over: "):
            out.append((f"{k} vs universe", "intraday", k, "universe",
                        f"stocks that qualified but were passed over as '{k[13:]}': better or worse than the universe?"))
    for _, _, label in RANK_BUCKETS:
        if label in keys:
            out.append((f"{label} vs universe", "intraday", label, "universe",
                        f"signals ranked {label[5:]} in their cycle, against the universe"))
    pairs = [("top 5", "other signals", "top 5 vs other signals",
              "the 5 strongest signals of the cycle against the other signals")]
    for f, what in FACTOR_NAMES.items():
        pairs.append((f"{f}: higher half", f"{f}: lower half", f"{f}: higher vs lower half",
                      f"signals with the higher half of {what} against the lower half"))
    for a, b, name, what in pairs:
        if f"split: {a}" in keys and f"split: {b}" in keys:
            out.append((name, "intraday", f"split: {a}", f"split: {b}", what))
    for h in sorted({k.split("d:")[0][6:] for k in keys if k.startswith("swing ")}, key=int):
        for a, b, name, what in pairs:
            if f"swing {h}d: split: {a}" in keys and f"swing {h}d: split: {b}" in keys:
                out.append((f"swing {h}d {name}", "swing", f"swing {h}d: split: {a}",
                            f"swing {h}d: split: {b}", f"swing, {h} decision day(s) later: {what}"))
        out.append((f"swing {h}d bought vs universe", "swing", f"swing {h}d: bought", f"swing {h}d: universe",
                    f"swing buys against every evaluated swing stock, {h} decision day(s) later"))
        out.append((f"swing {h}d passed over vs universe", "swing", f"swing {h}d: qualified, not bought",
                    f"swing {h}d: universe", f"swing stocks that qualified but were not bought, {h} decision day(s) later"))
    return out


def _stats(xs: Sequence[float], z: float) -> dict:
    n = len(xs)
    if not n:
        return {"n": 0}
    mean = statistics.fmean(xs)
    half = z * statistics.stdev(xs) / math.sqrt(n) if n > 1 else None
    return {"n": n, "mean": mean, "half": half,
            "low": mean - half if half is not None else None, "high": mean + half if half is not None else None,
            "pos_days": 100.0 * sum(x > 0 for x in xs) / n}


def judge(series: Sequence[Tuple[str, float]], z: float, min_days: int = MIN_DAYS) -> dict:
    """A comparison's daily series (oldest first) -> stats, the walk-forward split and a verdict."""
    xs = [v for _, v in series]
    whole = _stats(xs, z)
    out = {"whole": whole, "days": [d for d, _ in series]}
    if len(xs) < min_days:
        out["verdict"] = f"inconclusive: {len(xs)} of {min_days} days"
        return out
    cut = max(1, int(len(xs) * EXPLORE_SHARE))
    explore, check = _stats(xs[:cut], z), _stats(xs[cut:], z)
    out.update(explore=explore, check=check, check_from=series[cut][0])
    same_sign = explore["mean"] * check["mean"] > 0
    excludes_zero = check.get("low") is not None and (check["low"] > 0 or check["high"] < 0)
    if same_sign and excludes_zero:
        out["verdict"] = "confirmed on later days" + (" (better)" if check["mean"] > 0 else " (worse)")
    elif same_sign:
        out["verdict"] = "same direction on later days, not significant"
    else:
        out["verdict"] = "not confirmed: later days disagree"
    return out


def load_reports(folder: Path, book: str) -> List[dict]:
    reports = []
    for p in sorted(folder.glob(f"peer_review_????-??-??_{book}.json")):
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        r["_file"] = p.name
        reports.append(r)
    return sorted(reports, key=lambda r: r["day"])


def build(reports: Sequence[dict], book: str, min_days: int = MIN_DAYS) -> dict:
    per_day = [(r["day"], r.get("_file", ""), day_values(r)) for r in reports]
    values = [v for _, _, v in per_day]
    comps = COMPARISONS + _dynamic_comparisons(values)
    k = max(1, len(comps))
    z = statistics.NormalDist().inv_cdf(1 - 0.025 / k)   # 95% two-sided, Bonferroni over k comparisons
    results = []
    for name, part, a, b, what in comps:
        series = [(day, v[a] - (v[b] if b else 0.0)) for day, _, v in per_day if a in v and (not b or b in v)]
        if not series:
            continue
        j = judge(series, z, min_days)
        results.append({"name": name, "part": part, "what": what, **j})
    intraday_days = [d for d, _, v in per_day if "universe" in v]
    coverage = {
        "reports": len(reports),
        "first": reports[0]["day"] if reports else None,
        "last": reports[-1]["day"] if reports else None,
        "days_with_intraday_outcomes": len(intraday_days),
        "days_without_outcomes": [r["day"] for r, (_, _, v) in zip(reports, per_day)
                                  if r.get("intraday") and "universe" not in v],
        "not_evaluated": sum(n for r in reports for o, n in ((r.get("intraday") or {}).get("counts") or {}).items()
                             if o in ("not_scanned", "scan_budget", "broker_rate_limit", "missing_or_stale_data",
                                      "outside_universe", "liquidity_or_surveillance")),
    }
    return {"book": book, "generated": datetime.now(IST).isoformat(), "min_days": min_days,
            "comparisons_made": k, "z": z, "coverage": coverage, "results": results,
            "sources": [f for _, f, _ in per_day]}


def findings(agg: dict) -> List[dict]:
    """The results worth handing to Learning: confirmed ones and same-direction ones, each with
    the report files it rests on."""
    out = []
    for r in agg["results"]:
        if r["verdict"].startswith(("confirmed", "same direction")):
            out.append({"name": r["name"], "part": r["part"], "verdict": r["verdict"],
                        "mean": r["whole"]["mean"], "days": r["whole"]["n"],
                        "cites": [f"peer_review_{d}_{agg['book']}.json" for d in r["days"]]})
    return out


def _f(x, d=2) -> str:
    return "-" if x is None else f"{x:+.{d}f}%"


def render(agg: dict) -> str:
    c = agg["coverage"]
    L = [f"# Peer review across days ({agg['book']})", "",
         f"{c['reports']} daily reports, {c['first']} to {c['last']}; {c['days_with_intraday_outcomes']} days "
         f"with intraday outcomes. Unit: one trading day (stocks on the same day are not independent). "
         f"Each figure is the daily difference in average net % after costs between two groups from the same "
         f"decision windows.", "",
         f"{agg['comparisons_made']} comparisons, so each range is widened to {agg['z']:.2f} standard errors "
         f"(95% after allowing for the number of comparisons). A pattern counts only if the later "
         f"{100 - int(100 * EXPLORE_SHARE)}% of days confirm what the earlier {int(100 * EXPLORE_SHARE)}% showed; "
         f"nothing is judged before {agg['min_days']} days.", "",
         "Advisory only: no setting, rule or order changes from this report. A confirmed pattern is a "
         "hypothesis for Research to backtest, freeze and run in paper under the existing pass tests.", ""]
    if c["days_without_outcomes"]:
        L += [f"Days with decisions but no outcomes (no bars saved): {', '.join(c['days_without_outcomes'])}.", ""]
    if c["not_evaluated"]:
        L += [f"Stock-days not evaluated (no data, outside the list or not scanned): {c['not_evaluated']}. "
              "They are left out, never counted as rejected.", ""]
    for part in ("intraday", "swing"):
        rows = [r for r in agg["results"] if r["part"] == part]
        if not rows:
            continue
        L += [f"## {part.capitalize()}", "", "| comparison | days | avg difference | range | days positive | "
              "later days | verdict |", "|---|---|---|---|---|---|---|"]
        for r in rows:
            w = r["whole"]
            rng = f"{_f(w.get('low'))} to {_f(w.get('high'))}" if w.get("low") is not None else "-"
            later = (f"{_f(r['check']['mean'])} over {r['check']['n']} (from {r['check_from']})"
                     if r.get("check") else "-")
            L.append(f"| {r['name']} | {w['n']} | {_f(w['mean'])} | {rng} | {w['pos_days']:.0f}% | {later} | "
                     f"{r['verdict']} |")
        L += [""] + [f"- **{r['name']}**: {r['what']}" for r in rows] + [""]
    f = findings(agg)
    L += ["## For Learning", ""]
    if f:
        L += [f"- {x['name']} ({x['part']}): {x['verdict']}, average {_f(x['mean'])} over {x['days']} days. "
              f"Sources: {x['cites'][0]} to {x['cites'][-1]}." for x in f]
    else:
        L.append("Nothing to hand over yet: no comparison is confirmed or consistent on later days.")
    L += ["", "Swing horizons overlap (a 5-day window starts every day), so their days are not independent; "
          "treat swing verdicts with extra caution.", ""]
    return "\n".join(L)


def write(agg: dict, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    md = folder / f"peer_review_aggregate_{agg['book']}.md"
    md.write_text(render(agg), encoding="utf-8")
    (folder / f"peer_review_aggregate_{agg['book']}.json").write_text(json.dumps(agg, indent=1, default=str),
                                                                       encoding="utf-8")
    return md


def run(folder: Path, books: Sequence[str]) -> List[dict]:
    """Every book with daily reports -> its aggregate written to `folder`. Returns the aggregates."""
    out = []
    for book in books:
        reports = load_reports(folder, book)
        if not reports:
            continue
        agg = build(reports, book)
        agg["path"] = str(write(agg, folder))
        out.append(agg)
    return out
