"""Outside data the Data agent collects from NSE's public website (docs/AXON_BASE_SCOPE.md,
section 10: "FII/DII; extracting plain facts from filings").

FII/DII flows   NSE's provisional cash-market figures for the latest day (published in the
                evening), kept in data/fii_dii.csv, one row per day and category.
Filings         NSE corporate announcements for a day. For the stocks Axon trades, the plain
                facts are extracted: the announcement type, amounts in rupees (crore/lakh), dates
                mentioned, and the link to the filing. Kept in data/filings/<day>.csv.

Results dates  NSE's event calendar of board meetings (about five weeks ahead). Meetings whose
                purpose is financial results go to data/results_calendar.csv, in the format of
                events.csv (backlog 8, 24 Dec 2026: events.csv had no results rows and NSE's results
                page has been empty since Mar 2025). The known-event rule reads both files.

The Data agent only collects and checks. What a filing means for trading is Research's call
(scope), so nothing here changes a list or an order. events.csv stays maintained by hand; the
results calendar is the one file written here that the event rule reads.
"""

from __future__ import annotations

import csv
import re
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

BASE = "https://www.nseindia.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/120.0 Safari/537.36")
FLOW_FIELDS = ["date", "category", "buy_cr", "sell_cr", "net_cr"]
RESULTS_CALENDAR = "results_calendar.csv"  # in the data folder, next to the ledger
FILING_FIELDS = ["time", "symbol", "type", "amounts_cr", "dates", "subject", "link"]

# announcement type from NSE's own category ("desc") and the text, first match wins
TYPES = [
    ("results", r"financial result|outcome of board meeting.*result|un-?audited|audited"),
    ("dividend", r"dividend"),
    ("bonus", r"\bbonus\b"),
    ("split", r"sub-?division|split"),
    ("buyback", r"buy\s?-?back"),
    ("fund raising", r"preferential|qip|qualified institution|rights issue|allotment|fund rais|ncd|debenture"),
    ("acquisition or merger", r"acquisition|amalgamation|merger|scheme of arrangement|demerger"),
    ("order or contract", r"order|contract|award|letter of intent|\bloi\b"),
    ("board meeting", r"board meeting"),
    ("management change", r"resignation|appointment|cessation|change in (key|director|management)"),
    ("credit rating", r"credit rating|rating"),
    ("pledge or insider", r"pledge|insider|sast|substantial acquisition"),
    ("litigation or penalty", r"litigation|penalty|order passed|show cause|dispute"),
    ("meeting or call", r"analyst|investor meet|con\.? ?call|earnings call|investor presentation"),
]
AMOUNT = re.compile(r"(?:rs\.?|inr|₹)\s*([\d,]+(?:\.\d+)?)\s*(crore|cr\b|lakh|lac|mn|million|bn|billion)?", re.I)
DATE = re.compile(r"\b(\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|"
                  r"sep|oct|nov|dec)[a-z]*,?\s+\d{4})\b", re.I)
UNIT_CR = {"crore": 1.0, "cr": 1.0, "lakh": 0.01, "lac": 0.01, "mn": 0.1, "million": 0.1, "bn": 100.0,
           "billion": 100.0}


class NseClient:
    """A plain HTTPS client for NSE's public JSON pages (no login, no personal data)."""

    def __init__(self, session=None, timeout: float = 20.0):
        if session is None:
            import requests

            session = requests.Session()
        self.s = session
        self.s.headers.update({"User-Agent": UA, "Accept": "application/json,text/plain,*/*",
                               "Accept-Language": "en-US,en;q=0.9", "Referer": BASE + "/"})
        self.timeout = timeout

    def get(self, path: str, **params):
        r = self.s.get(BASE + path, params=params or None, timeout=self.timeout)
        r.raise_for_status()
        return r.json()


# ---------------------------------------------------------------------- FII / DII
def _num(x) -> float:
    try:
        return float(str(x).replace(",", ""))
    except ValueError:
        return 0.0


def fetch_flows(client: NseClient) -> List[dict]:
    rows = []
    for r in client.get("/api/fiidiiTradeReact") or []:
        d = datetime.strptime(r["date"], "%d-%b-%Y").date()
        rows.append({"date": d.isoformat(), "category": "FII" if "FII" in r["category"].upper() else "DII",
                     "buy_cr": _num(r.get("buyValue")), "sell_cr": _num(r.get("sellValue")),
                     "net_cr": _num(r.get("netValue"))})
    return rows


def save_flows(rows: Iterable[dict], path: Path) -> int:
    """Add new (date, category) rows to the CSV. Returns how many were new."""
    have: Dict[tuple, dict] = {}
    if path.exists():
        with path.open(newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                have[(r["date"], r["category"])] = r
    new = 0
    for r in rows:
        k = (r["date"], r["category"])
        if k not in have:
            new += 1
        have[k] = r
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FLOW_FIELDS)
        w.writeheader()
        for k in sorted(have):
            w.writerow({c: have[k][c] for c in FLOW_FIELDS})
    return new


def flows_line(rows: List[dict]) -> str:
    if not rows:
        return "no FII/DII figures published"
    day = max(r["date"] for r in rows)
    parts = [f"{r['category']} net {r['net_cr']:+,.0f} cr" for r in rows if r["date"] == day]
    return f"FII/DII {day}: " + ", ".join(parts)


# ---------------------------------------------------------------------- filings
def classify(category: str, text: str) -> str:
    s = f"{category} {text}".lower()
    for name, pattern in TYPES:
        if re.search(pattern, s):
            return name
    return "other"


def amounts_cr(text: str) -> List[float]:
    out = []
    for num, unit in AMOUNT.findall(text or ""):
        try:
            v = float(num.replace(",", ""))
        except ValueError:
            continue
        out.append(round(v * UNIT_CR.get((unit or "").lower(), 1e-7), 4))  # bare rupees -> crore
    return out


def facts(row: dict) -> dict:
    text = row.get("attchmntText") or ""
    return {"time": row.get("an_dt") or row.get("sort_date") or "", "symbol": (row.get("symbol") or "").upper(),
            "type": classify(row.get("desc") or "", text),
            "amounts_cr": ";".join(f"{a:g}" for a in amounts_cr(text)),
            "dates": ";".join(sorted(set(DATE.findall(text)))),
            "subject": " ".join(f"{row.get('desc') or ''}: {text}".split())[:300],
            "link": row.get("attchmntFile") or ""}


def fetch_filings(client: NseClient, day: date) -> List[dict]:
    d = day.strftime("%d-%m-%Y")
    return client.get("/api/corporate-announcements", index="equities", from_date=d, to_date=d) or []


def fetch_large_deals(client: NseClient) -> dict:
    """NSE's bulk and block deals of the latest trading day (BULK_DEALS_DATA, BLOCK_DEALS_DATA, as_on_date)."""
    return client.get("/api/snapshot-capital-market-largedeal") or {}


def save_filings(rows: List[dict], symbols: Iterable[str], folder: Path, day: date) -> Path:
    """The day's filings for the stocks Axon trades, as facts. `symbols` are NSE trading symbols
    with or without the -EQ suffix."""
    keep = {s.upper().removesuffix("-EQ") for s in symbols}
    out = [facts(r) for r in rows if (r.get("symbol") or "").upper() in keep]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{day:%Y-%m-%d}.csv"
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FILING_FIELDS)
        w.writeheader()
        w.writerows(sorted(out, key=lambda r: r["time"]))
    return path


def collect(day: date, symbols: Iterable[str], data_dir: Path,
            client_factory: Optional[Callable[[], NseClient]] = None) -> dict:
    """The Data agent's job: both feeds, each failing on its own. Returns a summary."""
    client = (client_factory or NseClient)()
    out: dict = {"day": day.isoformat()}
    try:
        rows = fetch_flows(client)
        out["flows_new"] = save_flows(rows, data_dir / "fii_dii.csv")
        out["flows"] = flows_line(rows)
    except Exception as exc:  # noqa: BLE001 - one feed failing never stops the other
        out["flows_error"] = str(exc)[:200]
    try:
        rows = fetch_filings(client, day)
        symbols = list(symbols)
        path = save_filings(rows, symbols, data_dir / "filings", day)
        with path.open(encoding="utf-8") as f:
            kept = list(csv.DictReader(f))
        out.update(filings_all=len(rows), filings=len(kept), filings_file=str(path),
                   filing_types=_counts(r["type"] for r in kept))
    except Exception as exc:  # noqa: BLE001
        out["filings_error"] = str(exc)[:200]
    try:
        rows = fetch_results_calendar(client)
        out["results_dates"] = len(rows)
        out["results_new"] = save_results_calendar(rows, data_dir / RESULTS_CALENDAR)
    except Exception as exc:  # noqa: BLE001
        out["results_error"] = str(exc)[:200]
    return out


RESULTS_PURPOSE = re.compile(r"financial result", re.I)
EVENT_FIELDS = ["date", "kind", "symbol", "name"]


def fetch_results_calendar(client: NseClient) -> List[dict]:
    """Upcoming board meetings for financial results: [{date, kind, symbol, name}]."""
    out = []
    for r in client.get("/api/event-calendar") or []:
        if not RESULTS_PURPOSE.search(r.get("purpose") or ""):
            continue
        try:
            day = datetime.strptime((r.get("date") or "").strip(), "%d-%b-%Y").date()
        except ValueError:
            continue
        symbol = (r.get("symbol") or "").strip().upper()
        if symbol:
            out.append({"date": day.isoformat(), "kind": "results", "symbol": f"{symbol}-EQ",
                        "name": "results (board meeting, NSE event calendar)"})
    return out


def save_results_calendar(rows: Iterable[dict], path: Path) -> int:
    """Merge into the file (one row per stock and day, sorted). Returns how many rows are new.
    A meeting NSE moves leaves its old date in the file: one extra cautious day, never a missed one."""
    path = Path(path)
    have: Dict[tuple, dict] = {}
    if path.exists():
        with path.open(encoding="utf-8") as f:
            lines = (ln for ln in f if ln.strip() and not ln.startswith("#"))
            for r in csv.DictReader(lines):
                have[(r["date"], r["symbol"])] = r
    new = 0
    for r in rows:
        if (r["date"], r["symbol"]) not in have:
            have[(r["date"], r["symbol"])] = r
            new += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        f.write("# Results dates from NSE's event calendar, written each evening by the Data agent\n"
                "# (axon/nse_feeds.py). Do not edit by hand; add your own events to events.csv.\n")
        w = csv.DictWriter(f, fieldnames=EVENT_FIELDS)
        w.writeheader()
        for key in sorted(have):
            w.writerow({k: have[key].get(k, "") for k in EVENT_FIELDS})
    return new


def _counts(xs: Iterable[str]) -> Dict[str, int]:
    c: Dict[str, int] = {}
    for x in xs:
        c[x] = c.get(x, 0) + 1
    return dict(sorted(c.items(), key=lambda kv: -kv[1]))


def latest_flows(path: Path) -> Optional[str]:
    if not path.exists():
        return None
    with path.open(newline="", encoding="utf-8") as f:
        rows = [dict(r, net_cr=_num(r["net_cr"])) for r in csv.DictReader(f)]
    return flows_line(rows) if rows else None
