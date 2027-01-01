"""End-of-day peer review (docs/AXON_PEER_REVIEW_SCOPE.md, rollout steps 1-2).

Joins the day's decision records (axon/decisions.py) to later prices, with no look-ahead:

Intraday   each stock's anchor is its first decision at its furthest stage of the day (the time
           and price Axon actually saw then). Its outcome is held from the anchor to the 14:45
           forced exit, measured on the day's 5-minute bars: gross %, net % after the paper book's
           round-trip costs at a 2.5%-of-capital position, and the best (MFE) and worst (MAE)
           point on the way. Every stock gets the same exit model, so groups are comparable; the
           bought trades also show their actual paper result.
Swing      each 15:15 decision price is compared with the same stock's price at later 15:15
           decisions (1, 5 and 15 decision days later), net of delivery costs at a 3% position.
Groups     filled; qualified but not bought (each with the rule that stopped it); evaluated with
           no signal; the whole evaluated universe (baseline); and, for each bought stock, its
           sector peers over the same window.

Stocks without data are listed as not evaluated, never as rejected. Missing bars or missing
later decisions are marked unavailable, not estimated. Output: Markdown and JSON in reports/.
"""

from __future__ import annotations

import json
import math
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

from axon.clock import IST
from axon.costs import CostModel
from axon.decisions import NOT_EVALUATED, QUALIFIED, best_of_day
from axon.models import Candle, Part, Product

FORCED_EXIT = time(14, 45)
SWING_HORIZONS = (1, 5, 15)
INTRADAY_POSITION_PCT = 2.5
SWING_POSITION_PCT = 3.0


def cost_pct(costs: CostModel, product: Product, price: float, capital: float, position_pct: float) -> float:
    """Round-trip costs in % of the position, at the paper book's position size."""
    if not price or price <= 0 or capital <= 0:
        return 0.0
    qty = max(1, math.floor(capital * position_pct / 100.0 / price))
    return costs.round_trip(product, price, qty) / (qty * price) * 100.0


def intraday_outcome(bars: Sequence[Candle], anchor_ts: datetime, anchor_price: float) -> Optional[dict]:
    """Hold from the anchor to the 14:45 forced exit. Only bars that start at or after the anchor
    count; the exit is the open of the 14:45 bar (the price at the forced-exit cycle), or the
    last close before it."""
    after = [b for b in bars if b.start >= anchor_ts and b.start.astimezone(IST).time() < FORCED_EXIT]
    exit_bar = next((b for b in bars if b.start.astimezone(IST).time() >= FORCED_EXIT), None)
    if not after or not anchor_price:
        return None
    exit_price = exit_bar.open if exit_bar is not None else after[-1].close
    return {"exit": exit_price,
            "gross": (exit_price / anchor_price - 1) * 100,
            "mfe": (max(b.high for b in after) / anchor_price - 1) * 100,
            "mae": (min(b.low for b in after) / anchor_price - 1) * 100}


def summary(values: Sequence[float]) -> dict:
    n = len(values)
    if not n:
        return {"n": 0}
    mean = statistics.fmean(values)
    sd = statistics.stdev(values) if n > 1 else 0.0
    return {"n": n, "mean": mean, "ci95": 1.96 * sd / math.sqrt(n) if n > 1 else None,
            "win_pct": 100.0 * sum(v > 0 for v in values) / n}


def _group(outcome: str) -> str:
    if outcome == "filled":
        return "filled"
    if outcome in QUALIFIED:
        return "qualified, not bought"
    if outcome == "strategy_rule_failed":
        return "evaluated, no signal"
    return "not evaluated"


def review_intraday(rows: Sequence[dict], bars_for: Callable[[str], List[Candle]], costs: CostModel,
                    capital: float, actual: Dict[str, float]) -> dict:
    best = best_of_day(rows)
    groups: Dict[str, List[dict]] = defaultdict(list)
    for sym, r in sorted(best.items()):
        g = _group(r["outcome"])
        item = {"symbol": sym, "sector": r.get("sector") or "", "outcome": r["outcome"], "reason": r["reason"],
                "time": r["ts"][11:16], "price": r["price"], "rank": r["rank"], "score": r.get("score"),
                "factors": factors_of(r)}
        if g != "not evaluated" and r["price"]:
            o = intraday_outcome(bars_for(sym), datetime.fromisoformat(r["ts"]), r["price"])
            if o is not None:
                c = cost_pct(costs, Product.INTRADAY, r["price"], capital, INTRADAY_POSITION_PCT)
                item.update(gross=o["gross"], net=o["gross"] - c, mfe=o["mfe"], mae=o["mae"])
            else:
                item["unavailable"] = "no 5-minute bars after the decision"
        if sym in actual:
            item["actual_pct"] = actual[sym]
        groups[g].append(item)
    # the baseline: every evaluated stock, from the first entry-window decision of the day
    first_ts = min((r["ts"] for r in rows), default=None)
    universe = []
    if first_ts:
        for r in rows:
            if r["ts"] == first_ts and r["outcome"] not in NOT_EVALUATED and r["price"]:
                o = intraday_outcome(bars_for(r["symbol"]), datetime.fromisoformat(first_ts), r["price"])
                if o is not None:
                    c = cost_pct(costs, Product.INTRADAY, r["price"], capital, INTRADAY_POSITION_PCT)
                    universe.append(o["gross"] - c)
    # sector peers of each bought stock, over the bought stock's own window
    peers = []
    for item in groups.get("filled", []):
        ts = next(r["ts"] for r in rows if r["symbol"] == item["symbol"] and r["outcome"] == "filled")
        same = [r for r in rows if r["ts"] == ts and r["symbol"] != item["symbol"] and r["sector"]
                and r["sector"] == item["sector"] and r["outcome"] not in NOT_EVALUATED and r["price"]]
        vals = []
        for r in same:
            o = intraday_outcome(bars_for(r["symbol"]), datetime.fromisoformat(ts), r["price"])
            if o is not None:
                vals.append(o["gross"] - cost_pct(costs, Product.INTRADAY, r["price"], capital, INTRADAY_POSITION_PCT))
        peers.append({"symbol": item["symbol"], "sector": item["sector"], "net": item.get("net"),
                      "peers": len(vals), "peer_net": statistics.fmean(vals) if vals else None})
    cycles = len({r["ts"] for r in rows})
    counts = Counter(r["outcome"] for r in best.values())
    signals = groups.get("filled", []) + groups.get("qualified, not bought", [])
    splits = {k: summary(v) for k, v in signal_splits(signals).items()}
    return {"cycles": cycles, "counts": dict(counts), "groups": groups, "splits": splits,
            "summary": {g: summary([i["net"] for i in items if "net" in i]) for g, items in groups.items()}
            | {"evaluated universe (from first cycle)": summary(universe)},
            "sector_peers": peers}


TOP_N = 5
FACTORS = ("score", "change", "pace", "sector")  # the strategy's score, then axon/engine.py signal_factors
FACTOR_NAMES = {"score": "the strategy's score", "change": "its move so far today",
                "pace": "today's trading against its normal pace", "sector": "its sector's move today"}


def factors_of(row: dict) -> Dict[str, float]:
    try:
        return dict((json.loads(row.get("detail") or "{}") or {}).get("factors") or {})
    except (TypeError, ValueError):
        return {}


def signal_splits(items: Sequence[dict]) -> Dict[str, List[float]]:
    """Among the signals of one day (each with net, rank, score, factors): the top 5 by rank
    against the others, and for each factor the higher half against the lower half."""
    out: Dict[str, List[float]] = {}
    ranked = [i for i in items if i.get("net") is not None and i.get("rank")]
    if ranked:
        out[f"top {TOP_N}"] = [i["net"] for i in ranked if i["rank"] <= TOP_N]
        out["other signals"] = [i["net"] for i in ranked if i["rank"] > TOP_N]
    for f in FACTORS:
        vals = [(i["score"] if f == "score" else (i.get("factors") or {}).get(f), i["net"]) for i in items
                if i.get("net") is not None]
        vals = [(v, n) for v, n in vals if v is not None]
        if len(vals) < 4:
            continue
        mid = statistics.median(v for v, _ in vals)
        hi, lo = [n for v, n in vals if v > mid], [n for v, n in vals if v <= mid]
        if hi and lo:
            out[f"{f}: higher half"], out[f"{f}: lower half"] = hi, lo
    return {k: v for k, v in out.items() if v}


def review_swing(history: Sequence[dict], day: date, costs: CostModel, capital: float) -> dict:
    """Today's swing decision, and the matured outcomes of earlier decisions."""
    by_day: Dict[str, List[dict]] = defaultdict(list)
    for r in history:
        by_day[r["day"]].append(r)
    days = sorted(by_day)
    today = [r for r in by_day.get(day.isoformat(), [])]
    best = best_of_day(today)
    decision = {"counts": dict(Counter(r["outcome"] for r in best.values())),
                "filled": [r for r in best.values() if r["outcome"] == "filled"],
                "qualified_not_bought": [r for r in best.values() if r["outcome"] in QUALIFIED and r["outcome"] != "filled"],
                "failed_rules": dict(Counter(r["reason"].split(":")[0] for r in best.values()
                                             if r["outcome"] == "strategy_rule_failed"))}
    matured = {}
    if day.isoformat() in by_day:
        i = days.index(day.isoformat())
        now_price = {r["symbol"]: r["price"] for r in by_day[days[i]] if r["price"]}
        for h in SWING_HORIZONS:
            if i - h < 0:
                matured[h] = {"unavailable": f"fewer than {h} earlier swing decision days recorded"}
                continue
            start = best_of_day(by_day[days[i - h]])
            groups: Dict[str, List[float]] = defaultdict(list)
            signals: List[dict] = []
            for sym, r in start.items():
                if r["outcome"] in NOT_EVALUATED or not r["price"] or sym not in now_price:
                    continue
                c = cost_pct(costs, Product.DELIVERY, r["price"], capital, SWING_POSITION_PCT)
                net = (now_price[sym] / r["price"] - 1) * 100 - c
                groups[_group(r["outcome"])].append(net)
                groups["evaluated universe"].append(net)
                if r["outcome"] in QUALIFIED:
                    signals.append({"net": net, "rank": r.get("rank"), "score": r.get("score"), "factors": factors_of(r)})
            for name, xs in signal_splits(signals).items():
                groups[name] = xs
            matured[h] = {"from": days[i - h], "summary": {g: summary(v) for g, v in groups.items()}}
    return {"decision": decision, "matured": matured}


def _f(x, d=2, pct=True) -> str:
    if x is None:
        return "-"
    return f"{x:+.{d}f}{'%' if pct else ''}"


def render(report: dict) -> str:
    L = [f"# Peer review {report['day']} ({report['book']})", "",
         "What Axon bought, what it passed over and why, and how they did from the same decision time "
         "after costs. Not evaluated means no data or no scan, not a failed setup. "
         "Exploratory only: one day proves nothing; patterns need the aggregate review.", ""]
    locks = report.get("profit_lock") or {}
    L.append("**Daily profit lock:** " + (", ".join(f"{k}: {v}" for k, v in locks.items()) if locks
                                           else "not reached by any part."))
    L.append("")
    intr = report.get("intraday")
    if intr:
        L += ["## Intraday", "", f"{intr['cycles']} decision cycles. Furthest outcome of the day per stock: "
              + ", ".join(f"{k} {v}" for k, v in sorted(intr["counts"].items(), key=lambda kv: -kv[1])) + ".", ""]
        if report.get("bars_note"):
            L += [f"_{report['bars_note']}_", ""]
        if not any(s.get("n") for s in intr["summary"].values()):
            L += ["No outcomes yet: the day's 5-minute bars are saved at 15:35 (or none were available).", ""]
        L += ["Held from each stock's decision time to 14:45, net of costs at a 2.5% position:", "",
              "| group | stocks | avg net | ±95% | win % |", "|---|---|---|---|---|"]
        for g, s in intr["summary"].items():
            if s.get("n"):
                L.append(f"| {g} | {s['n']} | {_f(s['mean'])} | {_f(s['ci95'], pct=True) if s['ci95'] is not None else '-'} "
                         f"| {s['win_pct']:.0f} |")
        for g in ("filled", "qualified, not bought"):
            items = intr["groups"].get(g, [])
            if not items:
                continue
            L += ["", f"### {g.capitalize()}", "",
                  "| stock | sector | time | price | outcome | reason | net to 14:45 | best | worst | actual |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
            for i in sorted(items, key=lambda x: -(x.get("net") if x.get("net") is not None else -99)):
                net = "n/a: no bars yet" if i.get("unavailable") else _f(i.get("net"))
                L.append(f"| {i['symbol']} | {i['sector']} | {i['time']} | {i['price'] or 0:.2f} | {i['outcome']} | "
                         f"{(i['reason'] or '')[:70]} | {net} | {_f(i.get('mfe'))} | {_f(i.get('mae'))} | "
                         f"{_f(i.get('actual_pct'))} |")
        splits = intr.get("splits") or {}
        if splits:
            L += ["", "### Do the top candidates pick better? (signals only; one day proves nothing)", "",
                  "| group | signals | avg net | win % |", "|---|---|---|---|"]
            for g, s in splits.items():
                if s.get("n"):
                    L.append(f"| {g} | {s['n']} | {_f(s['mean'])} | {s['win_pct']:.0f} |")
        if intr["sector_peers"]:
            L += ["", "### Bought stocks against their sector peers (same window, net)", "",
                  "| stock | sector | net | peers | peers' avg net |", "|---|---|---|---|---|"]
            for p in intr["sector_peers"]:
                L.append(f"| {p['symbol']} | {p['sector']} | {_f(p['net'])} | {p['peers']} | {_f(p['peer_net'])} |")
        fails = Counter(i["reason"].split(":")[0] for i in intr["groups"].get("evaluated, no signal", []))
        if fails:
            L += ["", "Rules that stopped evaluated stocks (furthest outcome of the day): "
                  + ", ".join(f"{k} {v}" for k, v in fails.most_common()) + "."]
        ne = Counter(i["outcome"] for i in intr["groups"].get("not evaluated", []))
        if ne:
            L += ["", "Not evaluated: " + ", ".join(f"{k} {v}" for k, v in ne.most_common()) + "."]
        L.append("")
    sw = report.get("swing")
    if sw:
        d = sw["decision"]
        L += ["## Swing", "", "Today's 15:15 decision: " + (", ".join(f"{k} {v}" for k, v in d["counts"].items())
                                                          or "no decision recorded today") + "."]
        for r in d["filled"]:
            L.append(f"- bought {r['symbol']} at {r['price']:.2f}")
        for r in d["qualified_not_bought"]:
            L.append(f"- qualified, not bought: {r['symbol']} at {r['price'] or 0:.2f} ({r['outcome']}: {r['reason']})")
        if d["failed_rules"]:
            L.append("- rules that stopped the others: " + ", ".join(f"{k} {v}" for k, v in
                                                                     sorted(d["failed_rules"].items(), key=lambda kv: -kv[1])))
        L += ["", "Earlier decisions, now matured (net of delivery costs at a 3% position):", "",
              "| decisions ago | from | group | stocks | avg net | ±95% |", "|---|---|---|---|---|---|"]
        for h, m in sw["matured"].items():
            if "unavailable" in m:
                L.append(f"| {h} | - | {m['unavailable']} | | | |")
                continue
            for g, s in m["summary"].items():
                if s.get("n"):
                    L.append(f"| {h} | {m['from']} | {g} | {s['n']} | {_f(s['mean'])} | "
                             f"{_f(s['ci95']) if s['ci95'] is not None else '-'} |")
        L.append("")
    L += render_movers(report)
    return "\n".join(L)


def build(ledger, day: date, book: str, bars_for: Callable[[str], List[Candle]], costs: CostModel,
          bars_note: str = "") -> dict:
    capital = ledger.nav(book)
    report = {"day": day.isoformat(), "book": book, "generated": datetime.now(IST).isoformat(),
              "bars_note": bars_note}
    report["profit_lock"] = {p.value: ledger.halt_reason(book, p, day) for p in (Part.INTRADAY, Part.SWING)
                             if (ledger.halt_reason(book, p, day) or "").startswith("daily profit target")}
    intr_rows = ledger.decisions(book, day, Part.INTRADAY)
    if intr_rows:
        actual = {}
        for p in ledger.closed_positions(book, Part.INTRADAY, day):
            if p["entry_price"] and p["quantity"]:
                actual[p["symbol"]] = (p["realized_pnl"] or 0.0) / (p["entry_price"] * p["quantity"]) * 100
        report["intraday"] = review_intraday(intr_rows, bars_for, costs, capital, actual)
    swing_rows = ledger.decisions(book, part=Part.SWING)
    if swing_rows:
        report["swing"] = review_swing(swing_rows, day, costs, capital)
    return report


# ---------------------------------------------------------------- top movers we did not buy (30 Dec 2026)
TOP_MOVERS = 20
AFTER_1PM = 13 * 60  # minutes since midnight
# the first cycle that can buy: the intraday rule needs 7 closed 5-minute candles from 09:15
# (owner, 1 Jan 2027: show how much of each top mover's rise was still there to be bought)
FIRST_BUY = 9 * 60 + 55


def mover_reason(sym: str, *, bought: set, lab_movers: set, on_list: set, surveillance: set, normal: Optional[float],
                 tier_b_min: float, decision: Optional[dict], upper: bool) -> str:
    """The first reason a top mover was not bought by the paper book, in a fixed order."""
    if sym in bought:
        return "bought"
    if sym in surveillance:
        return "on the surveillance list"
    if sym not in on_list:
        if normal is not None and normal < tier_b_min:
            why = f"normally trades too little (₹{normal / 1e7:.2f} cr a day)"
        else:
            why = "not on the intraday list"
        return why + ("; the lab took it as a mover" if sym in lab_movers else "")
    if upper:
        return "at its upper price limit"
    if decision is None:
        return "on the list, never checked today"
    group = _group(decision["outcome"])
    return f"{group}: {(decision.get('reason') or decision['outcome'])[:80]}"


def top_movers(tape_day: Dict[str, dict], *, n: int = TOP_MOVERS, **why) -> List[dict]:
    """The day's biggest gainers among shares, each with the reason the paper book did not buy it.
    `why`: bought, lab_movers, on_list, surveillance, tier_b_min, decisions (symbol -> best row),
    limits (symbol -> upper limit or None), price_at_1pm and price_at_first_buy (symbol -> price or None)."""
    rows = []
    for sym, d in tape_day.items():
        if not sym.endswith("-EQ") or not d.get("prev_close") or not d.get("close"):
            continue
        rows.append((d["close"] / d["prev_close"] - 1, sym, d))
    out = []
    limits, at_1pm, decisions = why.get("limits", {}), why.get("price_at_1pm", lambda s: None), why.get("decisions", {})
    at_first = why.get("price_at_first_buy", lambda s: None)
    for change, sym, d in sorted(rows, reverse=True)[:n]:
        upper = limits.get(sym)
        at_upper = bool(upper) and d["close"] >= upper * 0.995
        p13 = at_1pm(sym)
        late = p13 is not None and change > 0 and (p13 / d["prev_close"] - 1) < change / 3
        value = (d.get("day_volume") or 0) * (d.get("vwap") or d["close"])
        reason = mover_reason(sym, bought=why.get("bought", set()), lab_movers=why.get("lab_movers", set()),
                              on_list=why.get("on_list", set()), surveillance=why.get("surveillance", set()),
                              normal=d.get("normal_value"), tier_b_min=why.get("tier_b_min", 5e7),
                              decision=decisions.get(sym), upper=at_upper)
        notes = [x for x, on in (("closed at its upper price limit", at_upper and reason != "at its upper price limit"),
                                 ("most of the rise came after 13:00", late)) if on]
        p_first = at_first(sym)
        left = (d["close"] / p_first - 1) * 100 if p_first else None
        out.append({"symbol": sym, "change": change * 100, "left_after_first_buy": left,
                    "close": d["close"], "value": value,
                    "normal": d.get("normal_value"), "reason": reason, "notes": notes})
    return out


def movers_tally(folder: Path, book: str, today: List[dict]) -> Dict[str, int]:
    """How often each reason comes up across the daily reports (the first part of the reason)."""
    days: Dict[str, List[dict]] = {}
    for f in sorted(Path(folder).glob(f"peer_review_*_{book}.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("top_movers"):
            days[data["day"]] = data["top_movers"]
    tally: Counter = Counter()
    for rows in list(days.values()) + [today]:
        for r in rows:
            tally[r["reason"].split(":")[0].split(" (")[0].split(";")[0]] += 1
    return {"days": len(days) + 1, "reasons": dict(tally.most_common())}


def render_movers(report: dict) -> List[str]:
    rows = report.get("top_movers")
    if not rows:
        return []
    L = ["## Top movers of the day", "",
         "The day's 20 biggest gainers among the shares on the live feed, and why the paper book did not buy "
         "each one. Reasons in a fixed order: bought, surveillance list, outside the intraday list (normally "
         "too little trading, or not on it), at the upper price limit, then the furthest rule reached today.",
         "'Left after 09:55' is the close against the price at 09:55, the first cycle that can buy: the part "
         "of the day's rise a buyer could still have had. The change is from yesterday's close.", "",
         "| stock | change | left after 09:55 | traded today | normally a day | reason | notes |",
         "|---|---|---|---|---|---|---|"]
    for r in rows:
        normal = f"₹{r['normal'] / 1e7:.2f} cr" if r.get("normal") else "-"
        left = r.get("left_after_first_buy")
        left = f"{left:+.2f}%" if left is not None else "-"
        L.append(f"| {r['symbol']} | {r['change']:+.2f}% | {left} | ₹{r['value'] / 1e7:.2f} cr | {normal} | {r['reason']} | "
                 f"{'; '.join(r['notes'])} |")
    t = report.get("top_movers_tally")
    if t:
        L += ["", f"Across {t['days']} day(s), the reasons top movers were not bought: "
              + ", ".join(f"{k} {v}" for k, v in t["reasons"].items()) + "."]
    return L + [""]


def write(report: dict, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    md = folder / f"peer_review_{report['day']}_{report['book']}.md"
    md.write_text(render(report), encoding="utf-8")
    (folder / f"peer_review_{report['day']}_{report['book']}.json").write_text(
        json.dumps(report, indent=1, default=str), encoding="utf-8")
    return md


def save_feed_bars(stream, universe, store, now: datetime, journal_dir: Optional[Path] = None) -> str:
    """Keep the live feed's 5-minute bars for the day in the intraday history file (only the
    part of the day the feed fully covered). Returns a note on the coverage."""
    if stream is None:
        return _save_journal_bars(universe, store, now, journal_dir)
    from axon.stream import coverage

    group = hasattr(stream, "for_token")  # FeedGroup: each stock's own connection's coverage
    journal = getattr(stream, "journal", None)
    covered = stream.covered_from(now) if hasattr(stream, "covered_from") else None
    saved = stocks = 0
    seen = set()
    for inst in universe:
        if inst.symbol in seen:
            continue
        seen.add(inst.symbol)
        cov = coverage(stream, now, inst.token) if group else covered
        if group and cov is None and journal is None:
            continue  # its connection was down at the end of the day: its bars may be incomplete
        bars = [b for b in stream.bars(inst.token, now) if cov is None or b.start >= cov] \
            if not (group and cov is None) else []
        if journal is not None:  # bars saved to disk before a restart or reconnect
            by_start = {b.start: b for b in journal.bars(inst.token, now.astimezone(IST).date())}
            by_start.update({b.start: b for b in bars})
            bars = sorted(by_start.values(), key=lambda c: c.start)
        bars = [b for b in bars if b.start.astimezone(IST).time() < time(15, 30)]
        if bars:
            saved += store.save(inst.symbol, bars)
            stocks += 1
    since = f" from {covered:%H:%M}" if covered else ""
    return f"{saved} live-feed bars of {stocks} stocks saved{since}"


def _save_journal_bars(universe, store, now: datetime, journal_dir: Optional[Path]) -> str:
    """No live feed now (e.g. Axon restarted after a crash, after the market): keep the bars the
    feed saved to disk earlier in the day (axon/feed_journal.py), if any."""
    off = "live feed off now: intraday outcomes use only bars already in the history file"
    day = now.astimezone(IST).date()
    if journal_dir is None or not (Path(journal_dir) / f"{day:%Y-%m-%d}.jsonl").exists():
        return off
    from axon.feed_journal import BarJournal

    journal = BarJournal(journal_dir, clock=lambda: now)
    saved = stocks = 0
    seen = set()
    for inst in universe:
        if inst.symbol in seen:
            continue
        seen.add(inst.symbol)
        bars = [b for b in journal.bars(inst.token, day) if b.start.astimezone(IST).time() < time(15, 30)]
        if bars:
            saved += store.save(inst.symbol, bars)
            stocks += 1
    return (f"live feed off now; {saved} bars of {stocks} stocks restored from the feed's saved file "
            f"(covers only the part of the day the feed was up)")


def run_for_day(axon, now: datetime) -> List[Path]:
    """Scheduler hook (15:35): save the day's bars, then one peer review per active book."""
    from axon.intraday_history import IntradayStore, default_path
    from axon.models import Mode

    day = now.astimezone(IST).date()
    store = IntradayStore(default_path())
    note = ""
    try:
        note = save_feed_bars(getattr(axon, "_stream", None),
                              axon.engine.intraday_universe + axon.engine.universe, store, now,
                              journal_dir=getattr(axon.settings, "feed_bars_dir", None))
    except Exception as exc:  # noqa: BLE001 - the review still runs on what is stored
        note = f"live-feed bars not saved: {exc}"

    def bars_for(sym: str) -> List[Candle]:
        return store.days(sym, day, day).get(day, [])

    tape_day: Dict[str, dict] = {}
    try:
        tape_note, tape_day = _save_tape(axon, now)
        note = f"{note}; {tape_note}" if note else tape_note
    except Exception as exc:  # noqa: BLE001 - the review still runs without the tape
        note = f"{note}; market tape not saved: {exc}"

    out = []
    books = sorted({m.book for m in axon.ledger.modes().values() if m is not Mode.OFF})
    for book in books:
        if not axon.ledger.decisions(book, day):
            continue
        report = build(axon.ledger, day, book, bars_for, CostModel(axon.settings.costs), bars_note=note)
        if tape_day:
            try:
                report["top_movers"] = _top_movers_for(axon, book, day, tape_day)
                report["top_movers_tally"] = movers_tally(axon.settings.reports_dir, book, report["top_movers"])
            except Exception as exc:  # noqa: BLE001
                report["top_movers_note"] = f"top movers not reviewed: {exc}"
        out.append(write(report, axon.settings.reports_dir))
    return out


def _save_tape(axon, now: datetime):
    """Every feed stock's bars and day into data/market_tape.sqlite3; returns (note, the day's rows)."""
    from axon.movers import MarketTape, default_tape_path, save_tape

    names = getattr(axon, "feed_names", None) or {}
    stream = getattr(axon, "_stream", None)
    if stream is None or not names:
        # Axon restarted after the market: the feed's saved file still has the day
        return save_tape_from_journal(axon, now.astimezone(IST).date())
    tape = MarketTape(default_tape_path(axon.settings.db_path))
    normals = axon.ledger.latest_adtvs([s for s, _ in names.values() if s])
    note = save_tape(stream, names, normals, tape, now)
    return note, tape.day(now.astimezone(IST).date())


def save_tape_from_journal(axon, day: date):
    """The day's tape from data/feed_bars/<day>.jsonl (the feed saves it every minute, for 7 days):
    stock names from the market list and the candidate lists, previous closes from the NSE daily
    files. Returns (note, the day's rows)."""
    from axon.feed_journal import BarJournal
    from axon.movers import MarketTape, default_tape_path, prev_closes, tape_from_journal

    folder = getattr(axon.settings, "feed_bars_dir", None)
    if folder is None or not (Path(folder) / f"{day:%Y-%m-%d}.jsonl").exists():
        return f"market tape: live feed off and no saved feed file for {day}", {}
    names = {tok: sym for sym, tok, _ in axon.market_list() if tok}
    for inst in axon.engine.universe + axon.engine.intraday_universe:
        if inst.exchange == "NSE" and inst.token:
            names.setdefault(str(inst.token), inst.symbol)
    tape = MarketTape(default_tape_path(axon.settings.db_path))
    normals = axon.ledger.latest_adtvs(sorted(set(names.values())))
    prevs = prev_closes(axon.settings.market_files_dir, day)
    journal = BarJournal(folder, clock=lambda: datetime.combine(day, time(15, 30), IST))
    note = tape_from_journal(journal, names, prevs, normals, tape, day)
    return note, tape.day(day)


def _top_movers_for(axon, book: str, day: date, tape_day: Dict[str, dict]) -> List[dict]:
    from axon.models import Instrument
    from axon.movers import MarketTape, default_tape_path

    tape = MarketTape(default_tape_path(axon.settings.db_path))
    engine = axon.engine
    bought = set()
    for part in (Part.INTRADAY, Part.SWING):
        bought |= set(axon.ledger.symbols_entered_today(book, part, day))
    on_list = {i.symbol for i in engine.intraday_universe}
    lab_movers = set()
    if engine.lab is not None:
        lab_movers = set(engine.lab.ledger.symbols_entered_today("lab", Part.INTRADAY, day)) - on_list
    decisions = best_of_day(axon.ledger.decisions(book, day, Part.INTRADAY))
    gainers = sorted((d["close"] / d["prev_close"] - 1, s) for s, d in tape_day.items()
                     if s.endswith("-EQ") and d.get("prev_close") and d.get("close"))[-TOP_MOVERS:]
    tokens = {sym: tok for tok, (sym, _) in (axon.feed_names or {}).items()}
    insts = [Instrument(s, tokens[s], "NSE") for _, s in gainers if s in tokens]
    limits: Dict[str, Optional[float]] = {}
    try:  # the upper price limits (the feed does not send them)
        md = axon.market_data()
        got = getattr(md, "base", md).quotes(insts, datetime.now(IST))
        limits = {s: q.upper_circuit for s, q in got.items()}
    except Exception:  # noqa: BLE001 - reviewed without the limits
        pass
    return top_movers(tape_day, bought=bought, lab_movers=lab_movers, on_list=on_list,
                      surveillance=set(engine.surveillance), tier_b_min=axon.settings.tiers.tier_b_min,
                      decisions=decisions, limits=limits,
                      price_at_1pm=lambda s: tape.price_at(s, day, AFTER_1PM),
                      price_at_first_buy=lambda s: tape.price_at(s, day, FIRST_BUY))
