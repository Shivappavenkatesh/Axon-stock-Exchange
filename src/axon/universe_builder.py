"""The intraday universe: the top N stocks of NSE and BSE by traded value (owner, 17 Dec 2026).

  1 the daily "bhavcopy" files of NSE and BSE (every listed security's OHLC, volume and traded
    value; one file per exchange per day), downloaded once each into data/market_files/ and kept
  2 company shares (NSE series EQ, ISIN INE), and since 29 Dec 2026 (owner: "all the stocks,
    mutual funds, ETF etc") also ETFs (series EQ, ISIN INF) except money-market and bond ETFs,
    and REITs and InvITs (series RR, IV). Left out: SME shares (sold in lots), trade-for-trade
    shares (BE/BZ: the exchange's own warning flag, no intraday), bonds and government
    securities. Mutual funds are not traded on the exchange during the day (one NAV after the
    close, through a fund platform), so they cannot be candidates
  3 each stock's daily traded value on NSE + BSE (joined by ISIN), median over the last `days`
    trading days; a stock needs at least 3/4 of those days. Ranked by that median: the top N
  4 traded on NSE (the live feed and nearly all the liquidity are there). A BSE-only listing
    is left out: no NSE feed, and too thin to trade intraday
  5 Angel One's NSE token from its instrument list (OpenAPIScripMaster.json); a stock without
    one is left out
  6 liquidity: the NSE median traded value is stored as the stock's ADTV, so the liquidity
    tiers and the 0.25%-of-ADTV size cap work without 1,000 price-history requests

  7 the market list (29 Dec 2026): the same ranking, top `market_list_top` (2,900), written to
    market_list.csv next to the intraday list. The live feed streams it (Angel One: 1,000 stocks
    a connection, 3 connections) so the monitor's Market page shows live prices across NSE and
    BSE's traded stocks. Watching only: it changes no trading list

  python -m axon build-universe [--top 1000] [--days 20]
"""

from __future__ import annotations

import csv
import io
import json
import logging
import statistics
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

log = logging.getLogger(__name__)

NSE_URL = "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"
BSE_URL = "https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_{d:%Y%m%d}_F_0000.CSV"
ANGEL_URL = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Referer": "https://www.bseindia.com/"}
MIN_SHARE_OF_DAYS = 0.75
MAX_LOOKBACK_DAYS = 60       # calendar days searched for `days` trading days


# money-market and bond ETFs: they barely move, so they are no swing or intraday candidate
DEBT_ETF_WORDS = ("LIQUID", "LIQ", "CASH", "GILT", "GSEC", "G-SEC", "SDL", "BOND", "BBETF", "TBILL", "T-BILL",
                  "OVERNIGHT", "MONEY", "DEBT", "CRISIL", "IBX", "1D", "CPSEBOND", "GOVT", "GSC")
SERIES_SUFFIX = {"EQ": "EQ", "RR": "RR", "IV": "IV"}  # REITs trade as -RR, InvITs as -IV at Angel One


def is_debt_etf(symbol: str, name: str) -> bool:
    text = f"{symbol} {name}".upper()
    return any(w in text for w in DEBT_ETF_WORDS)


def kind_of(symbol: str, isin: str) -> str:
    """stock, etf or reit (REITs and InvITs) from the Axon symbol and the ISIN."""
    if symbol.endswith(("-RR", "-IV")):
        return "reit"
    return "etf" if isin.startswith("INF") else "stock"


def sector_of_fund(r) -> str:
    """A sector label for an ETF or REIT/InvIT (NSE's industry lists cover company shares only)."""
    if r.kind == "reit":
        return "REIT/InvIT"
    text = f"{r.symbol} {r.name}".upper()
    if any(w in text for w in ("SILVER", "SILV", "SLVR")):
        return "ETF: silver"
    if "GOLD" in text:
        return "ETF: gold"
    if any(w in text for w in ("NASDAQ", "MON100", "MONQ", "FANG", "S&P", "HANG", "HKTECH", "NYSE", "US ", "GLOBAL")):
        return "ETF: international"
    return "ETF: equity"


@dataclass(frozen=True)
class Ranked:
    symbol: str          # Axon form, e.g. RELIANCE-EQ
    token: str
    isin: str
    name: str
    value: float         # median NSE + BSE traded value a day, rupees
    nse_value: float     # median NSE traded value a day, rupees (stored as ADTV)
    kind: str = "stock"  # stock, etf or reit (REITs and InvITs)


# --------------------------------------------------------------------------- downloads
def fetch(url: str, timeout: float = 60.0) -> Optional[bytes]:
    """The file, or None when the exchange has none for that day (a holiday: 404)."""
    req = urllib.request.Request(url, headers=HEADERS)
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            if attempt:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt:
                raise
    return None


def cached(folder: Path, name: str, url: str, get: Callable[[str], Optional[bytes]] = fetch) -> Optional[Path]:
    """Download once; a day with no file is remembered (an empty .none marker)."""
    folder.mkdir(parents=True, exist_ok=True)
    path, none = folder / name, folder / (name + ".none")
    if path.exists() and path.stat().st_size > 0:
        return path
    if none.exists():
        return None
    data = get(url)
    if not data:
        none.write_bytes(b"")
        return None
    path.write_bytes(data)
    return path


# --------------------------------------------------------------------------- parsing
def _rows_nse(path: Path) -> List[dict]:
    with zipfile.ZipFile(path) as z:
        with z.open(z.namelist()[0]) as f:
            return list(csv.DictReader(io.TextIOWrapper(f, encoding="utf-8")))


def _rows_bse(path: Path) -> List[dict]:
    return list(csv.DictReader(io.StringIO(path.read_bytes().decode("utf-8", errors="replace"))))


def _num(x) -> float:
    try:
        return float(x or 0)
    except ValueError:
        return 0.0


def nse_day(rows: Iterable[dict]) -> Dict[str, Tuple[str, str, float]]:
    """ISIN -> (Axon symbol, name, traded value): company shares and REITs/InvITs (ISIN INE, series
    EQ, RR, IV) and ETFs (ISIN INF, series EQ) other than money-market and bond ETFs."""
    out = {}
    for r in rows:
        isin = (r.get("ISIN") or "").strip()
        series = (r.get("SctySrs") or "").strip()
        sym, name = (r.get("TckrSymb") or "").strip(), (r.get("FinInstrmNm") or "").strip()
        if isin.startswith("INE") and series in SERIES_SUFFIX:
            pass
        elif isin.startswith("INF") and series == "EQ" and not is_debt_etf(sym, name):
            pass
        else:
            continue
        out[isin] = (f"{sym}-{SERIES_SUFFIX[series]}", name, _num(r.get("TtlTrfVal")))
    return out


def bse_day(rows: Iterable[dict]) -> Dict[str, float]:
    """ISIN -> BSE traded value (company shares, REITs/InvITs and ETFs; NSE decides which count)."""
    out: Dict[str, float] = {}
    for r in rows:
        isin = (r.get("ISIN") or "").strip()
        if isin.startswith(("INE", "INF")):
            out[isin] = out.get(isin, 0.0) + _num(r.get("TtlTrfVal"))
    return out


def angel_tokens(path: Path) -> Dict[str, str]:
    """'RELIANCE-EQ' (and REITs '-RR', InvITs '-IV') -> NSE token."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return {str(x["symbol"]): str(x["token"]) for x in data
            if x.get("exch_seg") == "NSE" and str(x.get("symbol", "")).endswith(("-EQ", "-RR", "-IV"))}


# --------------------------------------------------------------------------- ranking
def rank(nse_days: Sequence[Dict[str, Tuple[str, str, float]]], bse_days: Sequence[Dict[str, float]],
         tokens: Dict[str, str], top: int) -> Tuple[List[Ranked], Dict[str, int]]:
    """The top `top` stocks by median NSE + BSE traded value. Also counts what was left out."""
    n = len(nse_days)
    need = max(1, int(n * MIN_SHARE_OF_DAYS + 0.999))
    latest = nse_days[0] if nse_days else {}
    isins: Set[str] = set().union(*[d.keys() for d in nse_days]) if nse_days else set()
    left = {"too few days": 0, "no Angel One token": 0}
    ranked = []
    for isin in isins:
        seen = [d[isin] for d in nse_days if isin in d]
        if len(seen) < need:
            left["too few days"] += 1
            continue
        sym, name, _ = latest.get(isin) or seen[0]
        nse_vals = [d[isin][2] if isin in d else 0.0 for d in nse_days]
        both = [v + (bse_days[k].get(isin, 0.0) if k < len(bse_days) else 0.0) for k, v in enumerate(nse_vals)]
        axon_sym = sym if "-" in sym[-3:] else f"{sym}-EQ"
        token = tokens.get(axon_sym)
        if not token:
            left["no Angel One token"] += 1
            continue
        ranked.append(Ranked(axon_sym, token, isin, name, float(statistics.median(both)),
                             float(statistics.median(nse_vals)), kind_of(axon_sym, isin)))
    ranked.sort(key=lambda r: (-r.value, r.symbol))
    return ranked[:top], left


def trading_days(end: date, days: int, holidays: Set[date]) -> List[date]:
    """Up to MAX_LOOKBACK_DAYS weekdays before `end` (newest first) that are not holidays."""
    out, d = [], end
    while len(out) < days + 10 and (end - d).days <= MAX_LOOKBACK_DAYS:
        if d.weekday() < 5 and d not in holidays:
            out.append(d)
        d -= timedelta(days=1)
    return out


def build(folder: Path, end: date, days: int, top: int, holidays: Set[date],
          get: Callable[[str], Optional[bytes]] = fetch) -> Tuple[List[Ranked], dict]:
    """Download (or reuse) the files, rank, and return the top list and a summary."""
    nse_days, bse_days, used = [], [], []
    for d in trading_days(end, days, holidays):
        if len(nse_days) >= days:
            break
        p = cached(folder / "nse", f"nse_{d:%Y%m%d}.csv.zip", NSE_URL.format(d=d), get)
        if p is None:
            continue
        nse_days.append(nse_day(_rows_nse(p)))
        b = cached(folder / "bse", f"bse_{d:%Y%m%d}.csv", BSE_URL.format(d=d), get)
        bse_days.append(bse_day(_rows_bse(b)) if b is not None else {})
        used.append(d)
    if len(nse_days) < max(2, days // 2):
        raise RuntimeError(f"only {len(nse_days)} NSE daily files found in the last {MAX_LOOKBACK_DAYS} days")
    angel = cached(folder / "angel", f"OpenAPIScripMaster_{end:%Y%m%d}.json", ANGEL_URL, get)
    if angel is None:
        raise RuntimeError("Angel One instrument list unavailable")
    top_list, left = rank(nse_days, bse_days, angel_tokens(angel), top)
    summary = {"days": len(used), "from": used[-1].isoformat(), "to": used[0].isoformat(),
               "bse_days": sum(1 for b in bse_days if b), "kept": len(top_list),
               "last_value_cr": round(top_list[-1].value / 1e7, 2) if top_list else 0.0, **left}
    return top_list, summary


def write_universe(path: Path, ranked: Sequence[Ranked], summary: dict, sectors: Dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        f.write(f"# Intraday universe: top {summary['kept']} NSE+BSE stocks by median traded value, "
                f"{summary['from']} to {summary['to']} ({summary['days']} days). Built by "
                f"`python -m axon build-universe`; do not edit by hand.\n")
        w = csv.writer(f)
        w.writerow(["symbol", "token", "exchange", "sector"])
        for r in ranked:
            w.writerow([r.symbol, r.token, "NSE", sectors.get(r.symbol, "")])
    tmp.replace(path)


def market_list_path(settings) -> Optional[Path]:
    """market_list.csv next to the intraday list (None when there is no intraday list file)."""
    f = settings.intraday_universe_file
    return f.with_name("market_list.csv") if f is not None else None


def write_market_list(path: Path, ranked: Sequence[Ranked], summary: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        f.write(f"# Market list: top {len(ranked)} NSE+BSE stocks by median traded value, {summary['from']} to "
                f"{summary['to']}, for the live feed and the monitor's Market page. Built by "
                f"`python -m axon build-universe`; do not edit by hand.\n")
        w = csv.writer(f)
        w.writerow(["symbol", "token", "name", "value_cr"])
        for r in ranked:
            w.writerow([r.symbol, r.token, r.name, round(r.value / 1e7, 2)])
    tmp.replace(path)


def write_swing_list(path: Path, market: Sequence[Ranked], base, sectors: Dict[str, str], summary: dict) -> int:
    """Swing's list (owner, 29 Dec 2026: every stock on the market list): the 72 of universe_file
    first, then the market list in rank order, with sectors. Swing's liquidity tiers decide which
    of them it may buy (tier A or B, at least the tier B traded value a day)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    seen = set()
    with tmp.open("w", encoding="utf-8", newline="") as f:
        f.write(f"# Swing list: the 72 of the base list plus the market list (top {len(market)} NSE+BSE stocks by "
                f"median traded value, {summary['from']} to {summary['to']}). Built by "
                f"`python -m axon build-universe`; do not edit by hand.\n")
        w = csv.writer(f)
        w.writerow(["symbol", "token", "exchange", "sector"])
        for i in base:
            if i.symbol not in seen and i.token:
                seen.add(i.symbol)
                w.writerow([i.symbol, i.token, i.exchange, sectors.get(i.symbol, i.sector)])
        for r in market:
            if r.symbol not in seen:
                seen.add(r.symbol)
                w.writerow([r.symbol, r.token, "NSE", sectors.get(r.symbol, "")])
    tmp.replace(path)
    return len(seen)


def load_market_list(path: Optional[Path]) -> List[Tuple[str, str, str]]:
    """(symbol, NSE token, name) in rank order; empty when the file is missing."""
    if path is None or not Path(path).exists():
        return []
    with Path(path).open(encoding="utf-8") as f:
        rows = csv.DictReader(line for line in f if not line.startswith("#"))
        return [(r["symbol"], r["token"], r.get("name", "")) for r in rows if r.get("token")]


def run(settings, ledger, today: date, top: int = 1000, days: int = 20,
        get: Callable[[str], Optional[bytes]] = fetch, market_top: int = 0) -> dict:
    """Build the file named by settings.intraday_universe_file and store each stock's ADTV.
    With `market_top`, also the wider market list for the live feed (watching only)."""
    from axon.clock import TradingCalendar
    from axon.universe import load_universe

    holidays = set(TradingCalendar.from_file(settings.holidays_file).holidays)
    folder = settings.market_files_dir
    from axon.strategies.core import load_core_assets

    full, summary = build(folder, today - timedelta(days=1), days, 100_000, holidays, get)
    # the core's own ETFs stay the core's: no other part trades the same units
    core = {i.symbol for i in load_core_assets(settings.core_assets_file).by_role().values()}
    market = full[:market_top]
    ranked = [r for r in full if r.kind != "reit" and r.symbol not in core][:top]  # REITs: swing only
    summary["kinds"] = {k: sum(1 for r in market if r.kind == k) for k in ("stock", "etf", "reit")}
    summary["kept"] = len(ranked)
    summary["last_value_cr"] = round(ranked[-1].value / 1e7, 2) if ranked else 0.0
    from axon import sectors as nse_sectors

    base = load_universe(settings.universe_file)
    folder = Path(settings.market_files_dir).parent / "sectors"
    nse_sectors.refresh(folder, get)
    # NSE's industry first (one set of labels for sector peers), the 72-stock list's own otherwise
    sectors = {**{i.symbol: i.sector for i in base if i.sector}, **nse_sectors.load(folder),
               **{r.symbol: sector_of_fund(r) for r in full if r.kind != "stock"}}
    summary["with_sector"] = sum(1 for r in ranked if sectors.get(r.symbol))
    write_universe(settings.intraday_universe_file, ranked, summary, sectors)
    if market:
        write_market_list(market_list_path(settings), market, summary)
        summary["market_list"] = len(market)
        if getattr(settings, "swing_universe_file", None) is not None:
            summary["swing_list"] = write_swing_list(settings.swing_universe_file,
                                                     [r for r in market if r.symbol not in core], base, sectors, summary)
    as_of = date.fromisoformat(summary["to"])
    # every stock on the market list, so swing's liquidity tiers need no price-history request
    ledger.save_adtvs([(r.symbol, as_of, r.nse_value) for r in (market if len(market) > len(ranked) else ranked)])
    log.info("intraday universe: %s", summary)
    return summary
