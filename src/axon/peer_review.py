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
                "time": r["ts"][11:16], "price": r["price"], "rank": r["rank"]}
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
    return {"cycles": cycles, "counts": dict(counts), "groups": groups,
            "summary": {g: summary([i["net"] for i in items if "net" in i]) for g, items in groups.items()}
            | {"evaluated universe (from first cycle)": summary(universe)},
            "sector_peers": peers}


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
            for sym, r in start.items():
                if r["outcome"] in NOT_EVALUATED or not r["price"] or sym not in now_price:
                    continue
                c = cost_pct(costs, Product.DELIVERY, r["price"], capital, SWING_POSITION_PCT)
                net = (now_price[sym] / r["price"] - 1) * 100 - c
                groups[_group(r["outcome"])].append(net)
                groups["evaluated universe"].append(net)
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

    out = []
    books = sorted({m.book for m in axon.ledger.modes().values() if m is not Mode.OFF})
    for book in books:
        if not axon.ledger.decisions(book, day):
            continue
        report = build(axon.ledger, day, book, bars_for, CostModel(axon.settings.costs), bars_note=note)
        out.append(write(report, axon.settings.reports_dir))
    return out
