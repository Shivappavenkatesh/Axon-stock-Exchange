"""Market review: every NSE and BSE share each evening, and what went with each big move
(owner, 1 Jan 2027: "read every stock that's out there in NSE and BSE and understand what drove
the success or failure"). Part of the Peer review agent's job; read-only, it trades nothing.

Runs after the exchanges publish the day's files (about 18:00-19:00), as the last evening job
of scripts/start_axon.ps1: `python -m axon market-review [--day D]`. It reads:
  - NSE's and BSE's daily files (data/market_files/, the same ones the stock lists use); each
    company once, by ISIN, NSE's price first and the traded value of both exchanges;
  - the 20 trading days before for each share's normal traded value (median);
  - every NSE filing from the previous close (15:30) to this close, kept in data/filings_all/;
  - NSE's bulk and block deals, the results calendar, the surveillance lists;
  - NSE's industry labels (about 1,000 companies) for the sector move;
  - the Nifty 50 close (the ledger's benchmark) for the market move;
  - the market tape (data/market_tape.sqlite3, the ~2,734 streamed shares) for when the move came:
    at the open, or during the day, and how much was left after 09:55, the first cycle that can buy.

Each share gets driver tags, and the top and bottom 50 (among shares that traded at least
MIN_VALUE that day) get one primary driver, in a fixed order: news, deal, results, sector,
market, heavy trading only, no visible cause. A tag says what went with a move; it does not
prove the cause. The across-days summary (market_review_aggregate.md) says which drivers were
followed by more rise after 09:55; it is judged only after MIN_DAYS days, and any rule change
still goes PROPOSAL -> Research evidence -> owner DECISION.

Not covered: BSE filings (no source yet; BSE-only shares get price and trading tags only), and
minute timing outside the streamed shares.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import logging
import re
import statistics
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence

log = logging.getLogger(__name__)

MIN_VALUE = 1e7            # Rs 1 crore traded today to be ranked in the top/bottom tables
TOP_N = 50
BIG_MOVE_PCT = 5.0         # a mover, for the across-days summary
HEAVY_X = 3.0              # traded value at least 3x normal
SECTOR_MIN_PEERS = 5
SECTOR_MOVE_PCT = 1.5
MARKET_MOVE_PCT = 1.0
NORMAL_DAYS = 20
MIN_DAYS = 20              # the across-days summary is judged after this many days
FIRST_BUY = 9 * 60 + 55    # the first intraday cycle that can buy (7 candles from 09:15)
CLOSE = time(15, 30)
DRIVER_ORDER = ("news", "deal", "results", "sector", "market", "heavy trading only", "no visible cause")

# ------------------------------------------------------------------ filings: what kind of news
GENERIC = {"updates", "general updates", "press release", "general update"}
ORDER_TEXT = re.compile(
    r"(bag(s|ged|ging)?|secur(e|es|ed|ing)|recei(ve|ves|ved|pt of|ving)|won|wins?|award(ed)?|bags?)\b"
    r".{0,80}\b(orders?|contracts?|letter of (award|intent)|loa|loi|work orders?|purchase orders?)\b"
    r"|\b(orders?|contracts?) (worth|valued|value|of (rs|inr|usd|₹)|aggregating)"
    r"|letter of (award|intent)", re.I)
NEWS_TYPES = GENERIC | {"investor presentation", "monthly business updates", "business update"}
ROUTINE = ("trading window", "newspaper", "loss of share", "certificate under sebi", "shareholders meeting",
           "record date", "book closure", "esop", "esos", "closure of trading window", "postal ballot",
           "annual secretarial", "transcript", "recording of analysts", "schedule of analysts",
           "analysts/institutional investor meet", "duplicate share")


def filing_kind(ftype: str, subject: str) -> str:
    """order, results, rating, acquisition, other news, or '' (routine). Fixed 1 Jan 2027 for the
    market-hours filings test (research/filings_kinds.py uses this)."""
    t = ftype.strip().lower()
    if "bagging" in t or t.startswith("awarding of order"):
        return "order"
    if t in GENERIC and ORDER_TEXT.search(subject):
        return "order"
    if t in ("financial result updates", "integrated filing- financial", "integrated filing - financial"):
        return "results"
    if t == "outcome of board meeting" and "financial result" in subject.lower():
        return "results"
    if t == "credit rating":
        return "rating"
    if t.startswith("acquisition") or "amalgamation" in t or t.startswith("scheme of arrangement"):
        return "acquisition"
    if any(w in t for w in ROUTINE):
        return ""
    if t in NEWS_TYPES or "update" in subject.lower()[:200]:
        return "other news"
    return ""


def released(row: dict) -> Optional[datetime]:
    for key in ("exchdisstime", "an_dt"):
        txt = str(row.get(key) or "").strip()
        try:
            return datetime.strptime(txt, "%d-%b-%Y %H:%M:%S")
        except ValueError:
            continue
    return None


def trim_filing(row: dict) -> dict:
    t = released(row)
    return {"symbol": row.get("symbol") or "", "type": row.get("desc") or "",
            "released": t.strftime("%Y-%m-%d %H:%M:%S") if t else "",
            "subject": " ".join(str(row.get("attchmntText") or "").split())[:400]}


# ------------------------------------------------------------------ the exchanges' daily files
def _num(x) -> float:
    try:
        return float(x or 0)
    except ValueError:
        return 0.0


@dataclass
class Share:
    isin: str
    symbol: str            # "HIRECT-EQ" for NSE shares, "BSE:UEL" for shares only on BSE
    name: str
    exchange: str          # NSE, BSE or both
    prev: float
    open: float
    high: float
    low: float
    close: float
    value: float           # traded value today, both exchanges
    normal: Optional[float] = None
    tags: List[str] = field(default_factory=list)
    driver: str = ""
    gap_pct: Optional[float] = None
    left_pct: Optional[float] = None

    @property
    def change(self) -> float:
        return (self.close / self.prev - 1) * 100 if self.prev else 0.0

    @property
    def nse_symbol(self) -> str:
        return self.symbol[:-3] if self.symbol.endswith("-EQ") else ""


NSE_SERIES = {"EQ", "BE", "BZ", "SM", "ST"}


def shares_of_day(nse_rows: Iterable[dict], bse_rows: Iterable[dict]) -> Dict[str, Share]:
    """ISIN -> Share: company shares only (ISIN INE); NSE's row first, BSE's value added."""
    out: Dict[str, Share] = {}
    for r in nse_rows:
        isin = (r.get("ISIN") or "").strip()
        if not isin.startswith("INE") or (r.get("SctySrs") or "").strip() not in NSE_SERIES:
            continue
        sym = (r.get("TckrSymb") or "").strip()
        out[isin] = Share(isin, f"{sym}-EQ", (r.get("FinInstrmNm") or "").strip(), "NSE", _num(r.get("PrvsClsgPric")),
                          _num(r.get("OpnPric")), _num(r.get("HghPric")), _num(r.get("LwPric")),
                          _num(r.get("ClsPric")), _num(r.get("TtlTrfVal")))
    for r in bse_rows:
        isin = (r.get("ISIN") or "").strip()
        if not isin.startswith("INE"):
            continue
        v = _num(r.get("TtlTrfVal"))
        if isin in out:
            out[isin].value += v
            out[isin].exchange = "both"
        elif _num(r.get("ClsPric")) > 0:
            out[isin] = Share(isin, f"BSE:{(r.get('TckrSymb') or '').strip()}", (r.get("FinInstrmNm") or "").strip(),
                              "BSE", _num(r.get("PrvsClsgPric")), _num(r.get("OpnPric")), _num(r.get("HghPric")),
                              _num(r.get("LwPric")), _num(r.get("ClsPric")), v)
    return out


def values_of_day(nse_rows: Iterable[dict], bse_rows: Iterable[dict]) -> Dict[str, float]:
    out: Dict[str, float] = defaultdict(float)
    for rows in (nse_rows, bse_rows):
        for r in rows:
            isin = (r.get("ISIN") or "").strip()
            if isin.startswith("INE"):
                out[isin] += _num(r.get("TtlTrfVal"))
    return out


def read_nse(path: Path) -> List[dict]:
    with zipfile.ZipFile(path) as z:
        with z.open(z.namelist()[0]) as f:
            return list(csv.DictReader(io.TextIOWrapper(f, encoding="utf-8")))


def read_bse(path: Optional[Path]) -> List[dict]:
    if path is None or not path.exists():
        return []
    return list(csv.DictReader(io.StringIO(path.read_bytes().decode("utf-8", errors="replace"))))


def nse_file(folder: Path, d: date) -> Path:
    return Path(folder) / "nse" / f"nse_{d:%Y%m%d}.csv.zip"


def bse_file(folder: Path, d: date) -> Path:
    return Path(folder) / "bse" / f"bse_{d:%Y%m%d}.csv"


def normal_values(folder: Path, days: Sequence[date]) -> Dict[str, float]:
    """ISIN -> median traded value over the given days that have files (at least 5)."""
    series: Dict[str, List[float]] = defaultdict(list)
    used = 0
    for d in days:
        p = nse_file(folder, d)
        if not p.exists():
            continue
        used += 1
        for isin, v in values_of_day(read_nse(p), read_bse(bse_file(folder, d))).items():
            series[isin].append(v)
    if used < 5:
        return {}
    return {isin: statistics.median(vs + [0.0] * (used - len(vs))) for isin, vs in series.items()}


# ------------------------------------------------------------------ the drivers
def likely_limit(s: Share) -> bool:
    """Closed at the day's high (or low) about 5, 10 or 20% from yesterday: a price band."""
    ch = s.change
    near = any(abs(abs(ch) - b) <= 0.1 for b in (2, 5, 10, 20))
    return near and ((ch > 0 and s.close >= s.high * 0.999) or (ch < 0 and s.close <= s.low * 1.001))


@dataclass
class Context:
    filings: Dict[str, List[dict]]            # NSE symbol -> news filings in the window
    deals: Dict[str, List[dict]]              # NSE symbol -> today's bulk/block deals
    results: set                              # "SYM-EQ" with results today or last evening
    surveillance: set                         # "SYM-EQ"
    sectors: Dict[str, str]                   # "SYM-EQ" -> NSE industry
    market_pct: Optional[float]               # Nifty 50 change
    price_at: Callable[[str, int], Optional[float]] = lambda sym, minute: None


def sector_moves(shares: Iterable[Share], sectors: Dict[str, str]) -> Dict[str, float]:
    by: Dict[str, List[float]] = defaultdict(list)
    for s in shares:
        sec = sectors.get(s.symbol)
        if sec and s.value >= MIN_VALUE:
            by[sec].append(s.change)
    return {sec: statistics.median(v) for sec, v in by.items() if len(v) >= SECTOR_MIN_PEERS}


def tag(s: Share, ctx: Context, sector_move: Dict[str, float]) -> None:
    """Fill s.tags, s.driver, s.gap_pct and s.left_pct."""
    tags, first = [], []
    up = s.change >= 0
    news = ctx.filings.get(s.nse_symbol, [])
    if news:
        kinds = Counter(f["kind"] for f in news)
        t0 = min(f["released"] for f in news)
        when = "before the open" if t0[11:16] < "09:15" or t0[:10] != news[0]["day"] else f"at {t0[11:16]}"
        tags.append("news: " + ", ".join(f"{k}" + (f" x{n}" if n > 1 else "") for k, n in kinds.items()) + f" ({when})")
        first.append("news")
    for d in ctx.deals.get(s.nse_symbol, []):
        tags.append(f"{d['kind']} deal: {d['client'][:40]} {d['side']} Rs {d['cr']:.1f} cr")
        first.append("deal")
    if s.symbol in ctx.results:
        tags.append("results day")
        first.append("results")
    sec = ctx.sectors.get(s.symbol)
    if sec and sec in sector_move and abs(sector_move[sec]) >= SECTOR_MOVE_PCT and (sector_move[sec] > 0) == up:
        tags.append(f"sector {sec} {sector_move[sec]:+.1f}%")
        first.append("sector")
    if ctx.market_pct is not None and abs(ctx.market_pct) >= MARKET_MOVE_PCT and (ctx.market_pct > 0) == up:
        tags.append(f"market {ctx.market_pct:+.1f}%")
        first.append("market")
    heavy = bool(s.normal) and s.value >= HEAVY_X * s.normal
    if s.normal:
        if heavy:
            tags.append(f"heavy trading ({s.value / s.normal:.0f}x normal)")
    elif s.value >= MIN_VALUE:
        tags.append("no trading history (new or just moved to this list)")
    if s.symbol in ctx.surveillance:
        tags.append("on a surveillance list")
    if likely_limit(s):
        tags.append("closed at a likely price limit")
    if s.symbol.endswith("-EQ"):
        p955 = ctx.price_at(s.symbol, FIRST_BUY)
        if p955:
            s.left_pct = (s.close / p955 - 1) * 100
    o = s.open  # the exchange's official open
    if s.symbol.endswith("-EQ") or s.exchange == "BSE":
        if o and s.prev:
            s.gap_pct = (o / s.prev - 1) * 100
            if abs(s.change) >= 1 and abs(s.gap_pct) >= 0.6 * abs(s.change) and (s.gap_pct > 0) == up:
                tags.append(f"move came at the open (gap {s.gap_pct:+.1f}%)")
            elif abs(s.change) >= 1:
                tags.append("move came during the day")
    s.tags = tags
    if first:
        s.driver = min(first, key=DRIVER_ORDER.index)
    else:
        s.driver = "heavy trading only" if heavy else "no visible cause"


# ------------------------------------------------------------------ the review
def review(day: date, shares: Dict[str, Share], ctx: Context, traded: Optional[Dict[str, dict]] = None) -> dict:
    """The day's report (a dict, saved as JSON). `traded`: Axon's paper trades today,
    "SYM-EQ" -> {"part": ..., "pnl": ..., "pct": ...}."""
    all_shares = [s for s in shares.values() if s.prev > 0 and s.close > 0]
    sector_move = sector_moves(all_shares, ctx.sectors)
    for s in all_shares:
        tag(s, ctx, sector_move)
    ranked = sorted((s for s in all_shares if s.value >= MIN_VALUE), key=lambda s: s.change)
    thin_limits = sum(1 for s in all_shares if s.value < MIN_VALUE and likely_limit(s))
    movers = [s for s in ranked if abs(s.change) >= BIG_MOVE_PCT]

    def row(s: Share) -> dict:
        return {"symbol": s.symbol, "name": s.name[:40], "exchange": s.exchange, "change": round(s.change, 2),
                "left_after_0955": None if s.left_pct is None else round(s.left_pct, 2),
                "gap": None if s.gap_pct is None else round(s.gap_pct, 2), "value_cr": round(s.value / 1e7, 2),
                "normal_cr": None if not s.normal else round(s.normal / 1e7, 2), "driver": s.driver, "tags": s.tags}

    def by_driver(rows: List[Share]) -> List[dict]:
        out = []
        for d in DRIVER_ORDER:
            g = [s for s in rows if s.driver == d]
            if not g:
                continue
            left = [s.left_pct for s in g if s.left_pct is not None]
            out.append({"driver": d, "stocks": len(g), "avg_change": round(statistics.mean(s.change for s in g), 2),
                        "with_timing": len(left), "avg_left": round(statistics.mean(left), 2) if left else None,
                        "left_positive": sum(1 for x in left if x > 0)})
        return out

    gainers, losers = ranked[::-1][:TOP_N], ranked[:TOP_N]
    ours = []
    for sym, t in (traded or {}).items():
        s = next((x for x in all_shares if x.symbol == sym), None)
        ours.append({**t, "symbol": sym, "change": round(s.change, 2) if s else None,
                     "driver": s.driver if s else "", "tags": s.tags if s else []})
    up = sum(1 for s in all_shares if s.change > 0)
    return {
        "day": day.isoformat(), "generated": datetime.now().isoformat(timespec="seconds"),
        "shares": len(all_shares), "nse": sum(1 for s in all_shares if s.exchange != "BSE"),
        "bse_only": sum(1 for s in all_shares if s.exchange == "BSE"), "up": up,
        "down": sum(1 for s in all_shares if s.change < 0), "ranked": len(ranked),
        "thin_at_limit": thin_limits, "market_pct": ctx.market_pct,
        "news_filings": sum(len(v) for v in ctx.filings.values()), "deals": sum(len(v) for v in ctx.deals.values()),
        "with_sector": sum(1 for s in all_shares if ctx.sectors.get(s.symbol)),
        "with_timing": sum(1 for s in all_shares if s.left_pct is not None),
        "movers": [row(s) for s in movers],
        "gainers_by_driver": by_driver(gainers), "losers_by_driver": by_driver(losers),
        "gainers": [row(s) for s in gainers], "losers": [row(s) for s in losers], "ours": ours,
    }


def _pct(x) -> str:
    return "-" if x is None else f"{x:+.2f}%"


def render(rep: dict) -> str:
    mk = "" if rep.get("market_pct") is None else f"; Nifty 50 {rep['market_pct']:+.2f}%"
    L = [f"# Market review {rep['day']}", "",
         "Every NSE and BSE share, and what went with each big move. A tag says what went with a move, not that "
         "it caused it; the across-days summary says which drivers were followed by more rise after 09:55. "
         "Read-only: nothing here changes a rule.", "",
         f"**{rep['shares']:,} shares** ({rep['nse']:,} on NSE, {rep['bse_only']:,} only on BSE): {rep['up']:,} up, "
         f"{rep['down']:,} down{mk}. Ranked below: the {rep['ranked']:,} that traded at least Rs 1 crore today "
         f"({rep['thin_at_limit']:,} thinner shares closed at a likely price limit and are not ranked). "
         f"{rep['news_filings']:,} NSE news filings since the last close, {rep['deals']} bulk/block deals. "
         f"Sector known for {rep['with_sector']:,} shares; minute timing for {rep['with_timing']:,}.", "",
         "'Left after 09:55' is the close against the price at 09:55, the first cycle that can buy.", ""]
    for title, key in (("Top 50 gainers by driver", "gainers_by_driver"), ("Top 50 losers by driver", "losers_by_driver")):
        L += [f"## {title}", "", "| driver | stocks | avg change | with timing | avg left after 09:55 | higher at close than at 09:55 |",
              "|---|---|---|---|---|---|"]
        for d in rep[key]:
            L.append(f"| {d['driver']} | {d['stocks']} | {d['avg_change']:+.2f}% | {d['with_timing']} | {_pct(d['avg_left'])} | "
                     f"{d['left_positive']} of {d['with_timing']} |")
        L.append("")
    for title, key in (("Top 50 gainers", "gainers"), ("Top 50 losers", "losers")):
        L += [f"## {title}", "", "| stock | exch | change | left after 09:55 | traded | normally | driver | what went with it |",
              "|---|---|---|---|---|---|---|---|"]
        for r in rep[key]:
            normal = f"Rs {r['normal_cr']:.2f} cr" if r["normal_cr"] is not None else "-"
            L.append(f"| {r['symbol']} | {r['exchange']} | {r['change']:+.2f}% | {_pct(r['left_after_0955'])} | "
                     f"Rs {r['value_cr']:.2f} cr | {normal} | {r['driver']} | {'; '.join(r['tags'])} |")
        L.append("")
    if rep.get("ours"):
        L += ["## Axon's paper trades today against their drivers", "",
              "| stock | part | trades | net | stock's day | driver | what went with it |", "|---|---|---|---|---|---|---|"]
        for r in sorted(rep["ours"], key=lambda r: -(r.get("pnl") or 0)):
            L.append(f"| {r['symbol']} | {r['part']} | {r['trades']} | Rs {r['pnl']:+,.0f} | {_pct(r['change'])} | "
                     f"{r['driver'] or '-'} | {'; '.join(r['tags'])} |")
        L.append("")
    return "\n".join(L)


# ------------------------------------------------------------------ across days
def aggregate(folder: Path) -> dict:
    """Movers (|change| >= 5%, traded >= Rs 1 crore) of every saved day, by driver."""
    days, rows = [], []
    for f in sorted(Path(folder).glob("market_review_????-??-??.json")):
        try:
            rep = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        days.append(rep["day"])
        rows += rep.get("movers", [])
    out = []
    for side, pick in (("up", lambda r: r["change"] > 0), ("down", lambda r: r["change"] < 0)):
        for d in DRIVER_ORDER:
            g = [r for r in rows if pick(r) and r["driver"] == d]
            if not g:
                continue
            left = [r["left_after_0955"] for r in g if r["left_after_0955"] is not None]
            out.append({"side": side, "driver": d, "moves": len(g),
                        "avg_change": round(statistics.mean(r["change"] for r in g), 2), "with_timing": len(left),
                        "avg_left": round(statistics.mean(left), 2) if left else None,
                        "left_positive": sum(1 for x in left if x > 0)})
    return {"days": days, "judged": len(days) >= MIN_DAYS, "rows": out}


def render_aggregate(agg: dict) -> str:
    n = len(agg["days"])
    head = (f"# Market review across {n} day(s)" + (f", {agg['days'][0]} to {agg['days'][-1]}" if n else ""))
    verdict = ("Judged: drivers with more rise left after 09:55 than 'no visible cause' are leads for Research."
               if agg["judged"] else f"Not judged yet: needs {MIN_DAYS} days ({n} so far). Counts only.")
    L = [head, "", "Moves of 5% or more in shares that traded at least Rs 1 crore. " + verdict, "",
         "| side | driver | moves | avg change | with timing | avg left after 09:55 | higher at close than at 09:55 |",
         "|---|---|---|---|---|---|---|"]
    for r in agg["rows"]:
        L.append(f"| {r['side']} | {r['driver']} | {r['moves']} | {r['avg_change']:+.2f}% | {r['with_timing']} | "
                 f"{_pct(r['avg_left'])} | {r['left_positive']} of {r['with_timing']} |")
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ the evening run
def previous_trading_days(day: date, holidays: set, n: int) -> List[date]:
    out, d = [], day
    while len(out) < n:
        d -= timedelta(days=1)
        if d.weekday() < 5 and d not in holidays:
            out.append(d)
        if (day - d).days > 90:
            break
    return out


def fetch_day_files(folder: Path, day: date, get) -> bool:
    """The day's NSE file (and BSE's, if there) into data/market_files/. Unlike the stock-list build,
    a missing file is not remembered as a holiday: the files come out in the evening."""
    from axon.universe_builder import BSE_URL, NSE_URL

    p = nse_file(folder, day)
    if not p.exists():
        data = get(NSE_URL.format(d=day))
        if not data:
            return False
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        (p.parent / (p.name + ".none")).unlink(missing_ok=True)
    b = bse_file(folder, day)
    if not b.exists():
        try:
            data = get(BSE_URL.format(d=day))
        except Exception as exc:  # noqa: BLE001 - NSE alone still makes a review
            log.warning("BSE daily file for %s not fetched: %s", day, exc)
            data = None
        if data:
            b.parent.mkdir(parents=True, exist_ok=True)
            b.write_bytes(data)
            (b.parent / (b.name + ".none")).unlink(missing_ok=True)
    return True


def collect_filings(client, day: date, prev_day: date, folder: Path) -> List[dict]:
    """Every NSE filing of prev_day and day (both fetched again: the previous evening's filings
    came after yesterday's run), saved as a gzip CSV per day, trimmed."""
    from axon.nse_feeds import fetch_filings

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for d in (prev_day, day):
        path = folder / f"{d.isoformat()}.csv.gz"
        rows = [trim_filing(r) for r in (fetch_filings(client, d) or [])]
        with gzip.open(path, "wt", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, ["symbol", "type", "released", "subject"])
            w.writeheader()
            w.writerows(rows)
        for r in rows:
            out.append({**r, "day": d.isoformat()})
    return out


def news_by_symbol(filings: Iterable[dict], day: date, prev_day: date) -> Dict[str, List[dict]]:
    start = f"{prev_day.isoformat()} 15:30:00"
    end = f"{day.isoformat()} 15:30:00"
    out: Dict[str, List[dict]] = defaultdict(list)
    for f in filings:
        if not f.get("released") or not (start < f["released"] <= end):
            continue
        k = filing_kind(f.get("type", ""), f.get("subject", ""))
        if k:
            out[f["symbol"]].append({**f, "kind": k, "day": day.isoformat()})
    return dict(out)


def deals_by_symbol(data: dict, day: date) -> Dict[str, List[dict]]:
    out: Dict[str, List[dict]] = defaultdict(list)
    for kind, key in (("bulk", "BULK_DEALS_DATA"), ("block", "BLOCK_DEALS_DATA")):
        for d in (data or {}).get(key) or []:
            try:
                when = datetime.strptime(str(d.get("date", "")).strip(), "%d-%b-%Y").date()
            except ValueError:
                continue
            if when != day:
                continue
            qty, px = _num(d.get("qty")), _num(d.get("watp"))
            out[str(d.get("symbol", "")).strip()].append(
                {"kind": kind, "client": str(d.get("clientName", "")).strip(),
                 "side": "buy" if str(d.get("buySell", "")).upper().startswith("B") else "sell",
                 "cr": qty * px / 1e7})
    return dict(out)


def results_symbols(path: Path, day: date, prev_day: date) -> set:
    out = set()
    if not Path(path).exists():
        return out
    for r in csv.DictReader(l for l in open(path, encoding="utf-8") if not l.startswith("#")):
        if r.get("date") in (day.isoformat(), prev_day.isoformat()):
            out.add(r.get("symbol", ""))
    return out


def paper_trades(ledger, day: date) -> Dict[str, dict]:
    from axon.models import Part

    out: Dict[str, dict] = {}
    for part in (Part.INTRADAY, Part.SWING):
        for p in ledger.closed_positions("paper", part, day):
            t = out.setdefault(p["symbol"], {"part": part.value, "trades": 0, "pnl": 0.0})
            t["trades"] += 1
            t["pnl"] += p["realized_pnl"] or 0.0
        for sym in ledger.symbols_entered_today("paper", part, day):
            out.setdefault(sym, {"part": part.value, "trades": 1, "pnl": 0.0})
    return out


def run(settings, ledger, day: date, *, get=None, nse_client=None, wait_until: Optional[datetime] = None,
        sleep=None, clock=None) -> dict:
    """The evening market review for `day`. Waits (checking every 10 minutes) until `wait_until`
    for the exchanges' files. Returns {"path", "aggregate", "summary"} or {"skipped": why}."""
    import time as _time

    from axon.clock import TradingCalendar
    from axon.movers import MarketTape, default_tape_path
    from axon.sectors import load as load_sectors
    from axon.surveillance import load as load_surveillance
    from axon.universe_builder import fetch

    get = get or fetch
    sleep = sleep or _time.sleep
    clock = clock or datetime.now
    folder = Path(settings.market_files_dir)
    holidays = set(TradingCalendar.from_file(settings.holidays_file).holidays)
    if day.weekday() >= 5 or day in holidays:
        return {"skipped": f"{day} is not a trading day"}
    while not fetch_day_files(folder, day, get):
        if wait_until is None or clock() >= wait_until:
            return {"skipped": f"NSE's daily file for {day} is not out yet"}
        log.info("NSE's daily file for %s not out yet; trying again in 10 minutes", day)
        sleep(600)
    prev = previous_trading_days(day, holidays, NORMAL_DAYS)
    shares = shares_of_day(read_nse(nse_file(folder, day)), read_bse(bse_file(folder, day)))
    normals = normal_values(folder, prev)
    for s in shares.values():
        s.normal = normals.get(s.isin)
    notes = []
    filings, deals = {}, {}
    if settings.nse_feeds:
        from axon.nse_feeds import NseClient, fetch_large_deals

        client = nse_client or NseClient()
        try:
            filings = news_by_symbol(collect_filings(client, day, prev[0], Path(settings.db_path).parent / "filings_all"),
                                     day, prev[0])
        except Exception as exc:  # noqa: BLE001 - the review goes on without news
            notes.append(f"NSE filings not read: {exc}")
        try:
            raw = fetch_large_deals(client)
            deals = deals_by_symbol(raw, day)
            if str((raw or {}).get("as_on_date", "")) != f"{day:%d-%b-%Y}":
                notes.append(f"NSE's bulk/block deals for {day} were not out yet (page dated {raw.get('as_on_date')})")
        except Exception as exc:  # noqa: BLE001
            notes.append(f"NSE deals not read: {exc}")
    else:
        notes.append("NSE feeds switched off: no filings or deals")
    bench = ledger.benchmark_series()
    market = None
    if day.isoformat() in bench and prev and prev[0].isoformat() in bench:
        market = (bench[day.isoformat()] / bench[prev[0].isoformat()] - 1) * 100
    tape = MarketTape(default_tape_path(settings.db_path))
    sectors = load_sectors(Path(settings.market_files_dir).parent / "sectors")
    ctx = Context(filings=filings, deals=deals,
                  results=results_symbols(Path(settings.db_path).parent / "results_calendar.csv", day, prev[0]),
                  surveillance=load_surveillance(settings.surveillance_file, settings.surveillance_nse_file),
                  sectors=sectors, market_pct=market,
                  price_at=lambda sym, minute: tape.price_at(sym, day, minute))
    rep = review(day, shares, ctx, paper_trades(ledger, day))
    rep["notes"] = notes
    out_dir = Path(settings.reports_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    md = out_dir / f"market_review_{day.isoformat()}.md"
    md.write_text(render(rep) + ("\n" + "\n".join(f"_{n}_" for n in notes) + "\n" if notes else ""), encoding="utf-8")
    (out_dir / f"market_review_{day.isoformat()}.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    agg = aggregate(out_dir)
    (out_dir / "market_review_aggregate.md").write_text(render_aggregate(agg), encoding="utf-8")
    top = rep["gainers"][:3]
    summary = (f"Market review {day:%d %b}: {rep['shares']:,} shares, {rep['up']:,} up, {rep['down']:,} down. "
               "Top gainers: " + "; ".join(f"{r['symbol']} {r['change']:+.1f}% ({r['driver']})" for r in top)
               + f". Report: {md.name}")
    return {"path": str(md), "aggregate": agg, "summary": summary}
