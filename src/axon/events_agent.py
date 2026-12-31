"""The Events agent (agent charter, owner's version of 31 Dec 2026): checked facts from exchange filings.

Events supplies facts; it never decides what they mean. Which event types count as trading signals is
Research's decision, and none is tested yet, so nothing here changes a list, a size or an order. The owner
sees events on stocks Axon holds at once, for information.

Sources (owner decision 6, first option): exchange filings only (NSE's corporate announcements and its
surveillance lists). No news source and no AI model until the owner approves one.

  EventWatcher.poll    every 2 minutes in market hours: new NSE announcements for the stocks Axon follows,
                       each turned into an EVENT (below) and posted on the board
  EventWatcher.digest  08:30: the filings since the last close, the stocks held first (EVENT_DIGEST), for
                       the 08:45 brief
  surveillance_events  after the 08:40 list download: stocks that joined NSE's surveillance lists today
  deal_events          NSE's bulk and block deals (every 15 minutes in market hours, and at the 08:30
                       digest for the evening's bulk deals); the buyer or seller and the size are the
                       exchange's own data, so they count as checked

An EVENT carries: stock, type (a fixed list; "other" is never a signal), figures (from the announcement
text; marked unverified because the attached filing is not read yet), direction (not read without checked
figures), source and link, the exchange's own time, confidence (high for an exchange filing) and the
delay from release to EVENT (over 60 s: marked late).
"""

from __future__ import annotations

import re
import statistics
from datetime import datetime, timedelta
from typing import Callable, Dict, Iterable, List, Optional, Set

from axon.clock import IST

TYPES = [  # NSE's category ("desc") and text; first match wins. Block deals and index changes need
    # other feeds (not read yet); the types are kept so the list matches the charter.
    ("surveillance", r"surveillance"),
    ("results", r"financial result|un-?audited|audited result"),
    ("order win", r"bagging|receiving of order|order win|letter of award|letter of intent|bags order"),
    ("rating change", r"credit rating"),
    ("management change", r"change in director|key managerial|\bkmp\b|resignation|appointment|cessation"),
    ("block deal", r"block deal"),
    ("index change", r"inclusion in .*index|exclusion from .*index"),
]
EVENT_TYPES = [t for t, _ in TYPES] + ["other"]
LATE_SECONDS = 60
POLL_EVERY = timedelta(minutes=2)
FEED_BEHIND = timedelta(minutes=5)   # charter: the feed over 5 minutes behind in market hours
DEALS_EVERY = timedelta(minutes=15)  # NSE posts block deals in two windows a day, bulk deals after the close
DEALS_LINK = "https://www.nseindia.com/report-detail/display-bulk-and-block-deals"


def event_type(category: str, text: str) -> str:
    s = f"{category} {text}".lower()
    if "orders passed" in s or "action(s) taken" in s:  # a regulator's or court's action, not an order win
        return "other"
    for name, pattern in TYPES:
        if re.search(pattern, s):
            return name
    return "other"


def _exchange_time(row: dict) -> Optional[datetime]:
    for key in ("exchdisstime", "an_dt"):
        try:
            return datetime.strptime(str(row.get(key) or ""), "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST)
        except ValueError:
            continue
    return None


def make_event(row: dict, now: datetime, held: Set[str]) -> dict:
    from axon.nse_feeds import amounts_cr

    text = row.get("attchmntText") or ""
    sym = f"{(row.get('symbol') or '').upper()}-EQ"
    at = _exchange_time(row)
    delay = (now - at).total_seconds() if at else None
    return {
        "stock": sym,
        "type": event_type(row.get("desc") or "", text),
        "figures": [f"Rs {a:g} cr" for a in amounts_cr(text)],
        "figures_checked": False,          # from the announcement text; the attached filing is not read yet
        "direction": "not read",           # needs checked figures against the last period
        "source": "NSE filing",
        "link": row.get("attchmntFile") or "",
        "exchange_time": at.isoformat() if at else "",
        "confidence": "high",              # an exchange filing; news-only events would be "low"
        "delay_s": round(delay, 1) if delay is not None else None,
        "late": delay is not None and delay > LATE_SECONDS,
        "held": sym in held,
        "subject": " ".join(f"{row.get('desc') or ''}: {text}".split())[:300],
        "id": str(row.get("seq_id") or f"{sym}|{row.get('an_dt')}|{row.get('desc')}"),
    }


def line(e: dict) -> str:
    when = e["exchange_time"][11:16] if e["exchange_time"] else "?"
    figs = f" ({', '.join(e['figures'][:3])}, unverified)" if e["figures"] else ""
    return f"{e['stock']} {e['type']} at {when}{figs}: {e['subject'][:120]} {e['link']}".strip()


class EventWatcher:
    """New NSE announcements as EVENTs. `fetch(day)` returns NSE's rows for a day."""

    def __init__(self, fetch: Callable, clock: Callable[[], datetime]):
        self.fetch, self.clock = fetch, clock
        self.seen: Set[str] = set()
        self.day = None
        self.last_ok: Optional[datetime] = None
        self.last_error = ""
        self.delays: List[float] = []
        self.count = 0

    def _new_day(self, day) -> None:
        if self.day != day:
            self.day, self.seen, self.delays, self.count = day, set(), [], 0

    def poll(self, now: datetime, follow: Iterable[str], held: Set[str]) -> List[dict]:
        """EVENTs for announcements not seen before, for the stocks in `follow` (XYZ-EQ)."""
        self._new_day(now.date())
        try:
            rows = self.fetch(now.date()) or []
        except Exception as exc:  # noqa: BLE001 - the feed is late; health_alarm says so
            self.last_error = str(exc)[:200]
            return []
        self.last_ok, self.last_error = now, ""
        keep = {s.upper() for s in follow}
        out = []
        for r in sorted(rows, key=lambda x: str(x.get("sort_date") or "")):
            e = make_event(r, now, held)
            if e["id"] in self.seen:
                continue
            self.seen.add(e["id"])
            if e["stock"] in keep:
                out.append(e)
                if e["delay_s"] is not None and e["delay_s"] >= 0:
                    self.delays.append(e["delay_s"])
        self.count += len(out)
        return out

    def digest(self, now: datetime, since: datetime, follow: Iterable[str], held: Set[str]) -> List[dict]:
        """Filings released between `since` (the last close) and now, held stocks first. Marks them seen."""
        keep = {s.upper() for s in follow}
        rows: List[dict] = []
        day = since.date()
        while day <= now.date():
            try:
                rows += self.fetch(day) or []
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)[:200]
            day += timedelta(days=1)
        self._new_day(now.date())
        out = []
        for r in rows:
            e = make_event(r, now, held)
            at = _exchange_time(r)
            if e["stock"] not in keep or at is None or at < since or e["id"] in self.seen:
                continue
            self.seen.add(e["id"])
            out.append(e)
        return sorted(out, key=lambda e: (not e["held"], e["exchange_time"]))

    def health_alarm(self, now: datetime, started: datetime):
        """Level 1 when the feed has not answered for 5 minutes in market hours. Level 1, not the charter's
        level 2, while no strategy uses events: an Events failure must not stop price-based trading."""
        last = self.last_ok or started
        if now - last <= FEED_BEHIND:
            return None
        mins = (now - last).total_seconds() / 60
        why = f": {self.last_error}" if self.last_error else ""
        return (1, None, f"event feed (NSE filings) {mins:.0f} minutes behind{why}; no strategy uses events yet, "
                         f"so trading is unaffected")

    def stats(self) -> Dict[str, object]:
        med = statistics.median(self.delays) if self.delays else None
        return {"events": self.count, "median_delay_s": round(med, 1) if med is not None else None,
                "late": sum(1 for d in self.delays if d > LATE_SECONDS)}


def surveillance_events(before: Set[str], after: Set[str], follow: Iterable[str], held: Set[str],
                        reasons: Dict[str, str], now: datetime) -> List[dict]:
    """Stocks that joined the surveillance lists since the last download, among those Axon follows."""
    keep = {s.upper() for s in follow}
    out = []
    for sym in sorted((after - before) & keep):
        out.append({"stock": sym, "type": "surveillance", "figures": [], "figures_checked": True,
                    "direction": "worse", "source": "NSE surveillance list", "link": "https://www.nseindia.com/reports/asm",
                    "exchange_time": now.isoformat(), "confidence": "high", "delay_s": None, "late": False,
                    "held": sym in held, "subject": f"joined NSE surveillance: {reasons.get(sym, '')}",
                    "id": f"surv|{sym}|{now.date()}"})
    return out


def _num(v) -> float:
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return 0.0


def deal_events(data: dict, follow: Iterable[str], held: Set[str], seen: Set[str], now: datetime) -> List[dict]:
    """Bulk and block deals on the stocks Axon follows, not seen before (adds their ids to `seen`).
    Type "block deal" for both (the charter's list); the subject says which."""
    keep = {s.upper() for s in follow}
    out = []
    for kind, key in (("block", "BLOCK_DEALS_DATA"), ("bulk", "BULK_DEALS_DATA")):
        for r in (data or {}).get(key) or []:
            sym = f"{(r.get('symbol') or '').upper()}-EQ"
            qty, px = _num(r.get("qty")), _num(r.get("watp"))
            side = (r.get("buySell") or "").upper()
            client = " ".join(str(r.get("clientName") or "").split())
            eid = f"deal|{kind}|{r.get('date')}|{sym}|{client}|{side}|{qty:g}|{px:g}"
            if sym not in keep or eid in seen:
                continue
            seen.add(eid)
            try:
                day = datetime.strptime(str(r.get("date") or ""), "%d-%b-%Y").replace(tzinfo=IST)
            except ValueError:
                day = None
            out.append({"stock": sym, "type": "block deal",
                        "figures": [f"{qty:,.0f} shares at Rs {px:g}", f"Rs {qty * px / 1e7:.2f} cr"],
                        "figures_checked": True, "direction": side.lower() or "not read",
                        "source": f"NSE {kind} deals", "link": DEALS_LINK,
                        "exchange_time": day.isoformat() if day else "", "confidence": "high",
                        "delay_s": None, "late": False, "held": sym in held,
                        "subject": f"{kind} deal: {client} {side.lower()} {qty:,.0f} shares at Rs {px:g} "
                                   f"(Rs {qty * px / 1e7:.2f} cr)",
                        "id": eid})
    return sorted(out, key=lambda e: (not e["held"], e["stock"]))
