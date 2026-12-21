"""Build src/axon/data/fundamentals.csv from Screener.in company-page figures (JSON Lines, one
company a line, as copied from the pages) and Axon's own daily price history.

Per stock:
  roe_pct, revenue_growth_3y_pct   as Screener prints them (ROE; 3-year compounded sales growth)
  debt_to_equity                   borrowings / (equity capital + reserves), latest annual balance sheet
  free_cash_flow                   Screener's "Free Cash Flow" row; if absent, operating + investing cash flow
  pe                               Screener's current P/E
  pe_10y_p90, pe_10y_median        from the daily closes since Nov 2016 divided by the latest annual
                                   EPS published by then (a fiscal year's EPS is used from 60 days
                                   after its year end, for at most 15 months; partial or long years,
                                   e.g. "15m", and negative EPS are skipped). Closes are adjusted for
                                   splits and bonuses found in the history (a one-day move beyond
                                   -40% / +67% at the open). Needs 3 years of points, else blank.
  eps_min_5y                       the lowest of the last 5 full fiscal years' EPS (blank if fewer than 5)
  cap_class                        large from a ₹1,00,000 crore market cap (about the 100th company),
                                   else mid
Checks printed for review: P/E against price / TTM EPS, our last close against Screener's price,
missing fields.

  python -m research.build_fundamentals <folder with *.jsonl> [--as-of YYYY-MM-DD] [--write]
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

LARGE_CAP_CR = 100_000.0
MONTHS = {m: i for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct",
                                      "Nov", "Dec"), start=1)}
HEADER_COMMENT = """# Core fundamental screen (spec Part 1). Update every quarter, after results.
# One row per stock; the symbol must also be in universe.csv. A missing number fails the screen.
#   as_of                 date the figures are from (YYYY-MM-DD); the quarter is taken from it
#   roe_pct               return on equity, % (screen: above 15)
#   debt_to_equity        (screen: below 0.5)
#   revenue_growth_3y_pct 3-year revenue growth, % a year (screen: above 10)
#   free_cash_flow        latest year, any unit (screen: positive)
#   pe, pe_10y_p90        P/E now, and the 90th percentile of its own 10-year P/E range
#                         (valuation guard: no new buy when pe >= pe_10y_p90)
#   pe_10y_median         median of its own 10-year P/E range (quality on discount: a new buy needs
#                         pe below it and at most 40; blank = unknown, not bought)
#   eps_min_5y            lowest EPS of the last 5 fiscal years (screen: above 0, a profit every year)
#   cap_class             large, mid or small (core limits: 30% mid, 20% small)
#   sector                optional; overrides universe.csv
# Until this file has rows less than 135 days old, the core holds index, gold and debt ETFs only.
# Built by research/build_fundamentals.py from Screener.in company pages (consolidated figures).
"""


def num(v) -> Optional[float]:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").replace("%", "").replace("₹", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def fy_end(label: str) -> Optional[date]:
    """'Mar 2024' -> 31 Mar 2024; partial or long years ('Mar 2016 9m', 'Mar 2024 15m') -> None."""
    if re.search(r"\d+m\b", label) or label.strip().upper() == "TTM":
        return None
    m = re.match(r"([A-Z][a-z]{2}) (\d{4})", label.strip())
    if not m or m.group(1) not in MONTHS:
        return None
    y, mo = int(m.group(2)), MONTHS[m.group(1)]
    nxt = date(y + (mo == 12), mo % 12 + 1, 1)
    return nxt - timedelta(days=1)


def adjusted_closes(candles) -> List[Tuple[date, float]]:
    """Closes adjusted back for splits and bonuses (a one-day open/previous-close jump)."""
    closes = [(c.start.date(), c.close, c.open) for c in candles]
    factor = [1.0] * len(closes)
    f = 1.0
    for i in range(len(closes) - 1, 0, -1):
        factor[i] = f
        r = closes[i][2] / closes[i - 1][1] if closes[i - 1][1] else 1.0
        if r < 0.6 or r > 1.67:
            f *= r
    factor[0] = f
    return [(d, c * k) for (d, c, _), k in zip(closes, factor)]


def pe_range(eps: Dict[str, float], prices: List[Tuple[date, float]]) -> Tuple[Optional[float], Optional[float], int]:
    years = sorted((d, v) for lab, v in eps.items() if (d := fy_end(lab)) is not None and v is not None)
    pes = []
    for d, p in prices:
        avail = [(fy, v) for fy, v in years if fy + timedelta(days=60) <= d <= fy + timedelta(days=60 + 456)]
        if not avail:
            continue
        v = avail[-1][1]
        if v > 0:
            pes.append(p / v)
    if len(pes) < 3 * 245:
        return None, None, len(pes)
    pes.sort()
    return pes[int(0.9 * (len(pes) - 1))], statistics.median(pes), len(pes)


def build(folder: Path, as_of: date) -> Tuple[List[dict], List[str]]:
    from axon.history import HistoryStore, default_path

    store = HistoryStore(default_path())
    rows, flags = [], []
    for path in sorted(folder.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            j = json.loads(line)
            code = j["code"]
            sym = f"{code}-EQ"
            bs, cf = j.get("balance_sheet") or {}, j.get("cash_flow") or {}
            eq = (num(bs.get("equity_capital")) or 0) + (num(bs.get("reserves")) or 0)
            borrow = num(bs.get("borrowings"))
            de = round(borrow / eq, 3) if borrow is not None and eq > 0 else None
            fcf = num(cf.get("free_cash_flow"))
            if fcf is None and num(cf.get("cash_from_operating")) is not None:
                fcf = num(cf.get("cash_from_operating")) + (num(cf.get("cash_from_investing")) or 0)
            eps = {k: num(v) for k, v in (j.get("eps_in_rs") or {}).items()}
            price, pe = num(j.get("current_price")), num(j.get("stock_pe"))
            mcap = num(j.get("market_cap_cr"))
            candles = store.candles(sym)
            prices = adjusted_closes(candles) if candles else []
            p90, med, n = pe_range(eps, prices)
            ttm = eps.get("TTM")
            if pe and price and ttm and ttm > 0 and abs(price / ttm / pe - 1) > 0.25:
                flags.append(f"{code}: P/E {pe} but price/TTM EPS = {price / ttm:.1f}")
            if candles and price and not 0.75 < candles[-1].close / price < 1.33:
                flags.append(f"{code}: our last close {candles[-1].close:.1f} vs Screener {price:.1f} "
                             f"(a corporate action after our history ends?): P/E range left blank")
                p90 = med = None
            for k, v in (("roe", num(j.get("roe_pct"))), ("sales growth", num(j.get("sales_growth_3y_pct"))),
                         ("P/E", pe), ("D/E", de), ("FCF", fcf)):
                if v is None:
                    flags.append(f"{code}: no {k}")
            if p90 is None and n:
                flags.append(f"{code}: P/E range not computed ({n} days with EPS)")
            full = [v for lab, v in sorted(((fy_end(k), v) for k, v in eps.items() if fy_end(k) and v is not None))]
            eps_min_5y = min(full[-5:]) if len(full) >= 5 else None
            if eps_min_5y is None:
                flags.append(f"{code}: fewer than 5 full fiscal years of EPS")
            rows.append(dict(symbol=sym, eps_min_5y=eps_min_5y, as_of=as_of.isoformat(), roe_pct=num(j.get("roe_pct")), debt_to_equity=de,
                             revenue_growth_3y_pct=num(j.get("sales_growth_3y_pct")), free_cash_flow=fcf, pe=pe,
                             pe_10y_p90=None if p90 is None else round(p90, 1),
                             pe_10y_median=None if med is None else round(med, 1),
                             cap_class="large" if (mcap or 0) >= LARGE_CAP_CR else "mid", sector=""))
    return rows, flags


COLUMNS = ("symbol", "as_of", "roe_pct", "debt_to_equity", "revenue_growth_3y_pct", "free_cash_flow", "pe",
           "pe_10y_p90", "pe_10y_median", "eps_min_5y", "cap_class", "sector")


def write(rows: List[dict], path: Path) -> None:
    fmt = lambda v: "" if v is None else (f"{v:g}" if isinstance(v, float) else str(v))  # noqa: E731
    lines = [",".join(COLUMNS)] + [",".join(fmt(r[c]) for c in COLUMNS) for r in sorted(rows, key=lambda r: r["symbol"])]
    path.write_text(HEADER_COMMENT + "\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder")
    ap.add_argument("--as-of", default=date.today().isoformat())
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    rows, flags = build(Path(a.folder), date.fromisoformat(a.as_of))
    for f in flags:
        print("CHECK", f)
    print(f"{len(rows)} rows")
    if a.write:
        from axon.config import load_settings

        path = load_settings().fundamentals_file
        write(rows, path)
        print(f"written {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
