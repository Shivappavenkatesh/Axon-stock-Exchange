"""Decision capture for the peer review (docs/AXON_PEER_REVIEW_SCOPE.md).

Every decision cycle of swing (once a day) and intraday (each 5-minute cycle in the entry
window), each stock in the universe gets one terminal outcome with a reason code:

  outside_universe            not in the universe file (only for symbols named elsewhere)
  liquidity_or_surveillance   in the universe, but its liquidity tier, the surveillance list or the
                              restricted list makes it ineligible for this part
  missing_or_stale_data       no fresh quote or candles (not a strategy rejection)
  broker_rate_limit           the broker refused its price history
  scan_budget                 the scan's time budget ran out before it was reached
  not_scanned                 eligible, but no scan result is known for it
  strategy_rule_failed        scanned; the strategy's setup did not hold (the failed rule is kept)
  entry_window_closed         the strategy signalled, but entries are closed now
  market_filter               signalled; the market filter (Nifty trend, India VIX) is off
  risk_limit                  signalled; brakes, kill switch, halt, pass test, size or a limit
  event_filter                signalled; a known event (results, policy) blocks new entries
  cost_test                   signalled; round-trip costs too high against the planned risk
  exposure_or_duplicate       signalled; already held, or already traded today
  qualified_ranked_lower      signalled; the part's money was already used by higher-ranked signals
  order_failed                the order was placed but not filled
  filled                      bought

The capture is passive: it is built after the cycle's decisions are made, from what the engine
already computed, and a failure here is logged and never changes or blocks a trade.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from axon.clock import IST

QUALIFIED = ("entry_window_closed", "market_filter", "risk_limit", "event_filter", "cost_test",
             "exposure_or_duplicate", "qualified_ranked_lower", "order_failed", "filled")
NOT_EVALUATED = ("outside_universe", "liquidity_or_surveillance", "missing_or_stale_data", "broker_rate_limit",
                 "scan_budget", "not_scanned")
# how far a stock got, for its "best" outcome of the day (higher = further)
STAGE = {k: i for i, k in enumerate(("outside_universe", "liquidity_or_surveillance", "not_scanned", "scan_budget",
                                     "broker_rate_limit", "missing_or_stale_data", "strategy_rule_failed",
                                     "entry_window_closed", "market_filter", "risk_limit", "event_filter",
                                     "cost_test", "exposure_or_duplicate", "qualified_ranked_lower",
                                     "order_failed", "filled"))}


def classify(outcome: str) -> Tuple[str, str]:
    """The engine's outcome text for a signal -> (reason code, reason)."""
    text = outcome.strip()
    if text.startswith("BUY"):
        return "filled", text
    reason = text.split(": ", 1)[1] if text.startswith("skip ") and ": " in text else text
    low = reason.lower()
    if low.startswith("market filter"):
        return "market_filter", reason
    if low.startswith("entry window closed"):
        return "entry_window_closed", reason
    if low.startswith("cost test failed"):
        return "cost_test", reason
    if low.startswith("order "):
        return "order_failed", reason
    if low.startswith("known event"):
        return "event_filter", reason
    if "money all in use" in low or "money nearly all in use" in low or "already uses its" in low:
        return "qualified_ranked_lower", reason
    if "already held" in low or "already traded today" in low:
        return "exposure_or_duplicate", reason
    return "risk_limit", reason


def build_rows(*, now: datetime, book: str, part: str, strategy: str, universe: Sequence, eligible: Iterable[str],
               scan: Dict[str, Dict], evaluated: Iterable[str], signals: Sequence[Tuple[object, str]],
               explain=None, sectors: Optional[Dict[str, str]] = None,
               factors: Optional[Dict[str, Dict[str, float]]] = None) -> List[dict]:
    """One row per universe symbol.

    eligible   symbols that were candidates this cycle
    scan       {"status": {symbol: "code|reason" or "ok"}, "prices": {symbol: (price, ts)}} from the loader
    evaluated  symbols the strategy evaluated (had the data it needs)
    signals    (signal, engine outcome text) in the strategy's rank order
    explain    callable(symbol) -> first failed rule, for evaluated symbols without a signal
    """
    day = now.astimezone(IST).date().isoformat()
    status = scan.get("status", {}) if scan else {}
    prices = scan.get("prices", {}) if scan else {}
    eligible = set(eligible)
    evaluated = set(evaluated)
    by_signal = {}
    for rank, (sig, text) in enumerate(signals, start=1):
        by_signal[sig.instrument.symbol] = (sig, text, rank)
    rows = []
    for inst in universe:
        sym = inst.symbol
        detail: Dict[str, object] = {}
        score = rank = None
        price, price_ts = prices.get(sym, (None, None))
        if sym in by_signal:
            sig, text, rank = by_signal[sym]
            outcome, reason = classify(text)
            score = sig.score
            price = sig.price
            detail = {"signal": sig.reason, "stop": sig.stop, "target": sig.target}
            if factors and sym in factors:  # what else was true of the stock then (30 Dec 2026)
                detail["factors"] = factors[sym]
        elif sym not in eligible:
            outcome, reason = "liquidity_or_surveillance", "not eligible for this part (tier, surveillance or restricted list)"
        elif sym in evaluated:
            outcome = "strategy_rule_failed"
            try:
                reason = (explain(sym) if explain else "") or "no signal"
            except Exception as exc:  # noqa: BLE001 - an explanation must never stop the capture
                reason = f"no signal (explanation failed: {exc})"
        else:
            code = status.get(sym)
            if code and code != "ok":
                outcome, _, reason = code.partition("|")
            elif code == "ok":
                outcome, reason = "missing_or_stale_data", "price loaded but the strategy's data was incomplete"
            else:
                outcome, reason = "not_scanned", "no scan result for this stock this cycle"
        rows.append(dict(ts=now.isoformat(), day=day, book=book, part=part, strategy=strategy, symbol=sym,
                         sector=(sectors or {}).get(sym) or getattr(inst, "sector", "") or "",
                         outcome=outcome, reason=reason, detail=json.dumps(detail) if detail else None,
                         score=score, rank=rank, price=price,
                         price_ts=price_ts.isoformat() if hasattr(price_ts, "isoformat") else price_ts))
    return rows


def best_of_day(rows: Sequence[dict]) -> Dict[str, dict]:
    """Each symbol's furthest outcome of the day; the first decision at that stage is kept
    (its time and price anchor the peer outcome)."""
    best: Dict[str, dict] = {}
    for r in rows:
        cur = best.get(r["symbol"])
        if cur is None or STAGE.get(r["outcome"], -1) > STAGE.get(cur["outcome"], -1):
            best[r["symbol"]] = r
    return best
