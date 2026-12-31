"""NSE's surveillance lists, downloaded every morning (owner, 31 Dec 2026: "fill the surveillance list
before LIVE").

NSE puts stocks under surveillance when their price or trading looks abnormal, and updates the lists
most mornings (about 08:10):
  ASM   Additional Surveillance Measure, long term (LTASM) and short term (STASM)
  GSM   Graded Surveillance Measure
  ESM   Enhanced Surveillance Measure (small companies)
Brokers often refuse intraday orders in these stocks and ask for up to 100% margin. Axon makes no new
entry in any of them, in any part and in every book (paper equals LIVE); stops and exits of stocks
already held keep running.

  fetch()        the three lists from nseindia.com (the same JSON NSE's own report pages read)
  write()        data/surveillance_nse.txt: one symbol a line, with the list it is on
  refresh()      08:40 job: fetch, write, and update the engine's set in place; a failed download
                 keeps the last good file (load() still reads it)
  stale_alarm()  level 1 when today's download failed; level 2 when the file is older than
                 MAX_AGE_DAYS (new swing and intraday entries held until it is fresh again)

src/axon/data/surveillance.txt stays for symbols the owner adds by hand; Axon uses both.
"""

from __future__ import annotations

import http.cookiejar
import json
import logging
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Dict, Iterable, Optional, Set, Tuple

log = logging.getLogger(__name__)

URLS = {
    "ASM": "https://www.nseindia.com/api/reportASM",
    "GSM": "https://www.nseindia.com/api/reportGSM",
    "ESM": "https://www.nseindia.com/api/reportESM",
}
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120 Safari/537.36",
    "Accept": "application/json",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/reports/asm",
}
MAX_AGE_DAYS = 3        # older than this: level 2 (the lists change most days)
MIN_SYMBOLS = 50        # fewer means NSE sent something else (an error page, an empty list)


def _get_json(url: str, timeout: float = 30.0):
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    with opener.open(urllib.request.Request(url, headers=HEADERS), timeout=timeout) as r:
        return json.loads(r.read())


def _rows(payload) -> Iterable[dict]:
    """GSM and ESM are a list; ASM is {"longterm": {"data": [...]}, "shortterm": {"data": [...]}}."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        out = []
        for v in payload.values():
            if isinstance(v, dict) and isinstance(v.get("data"), list):
                out += v["data"]
        return out
    return []


def parse(payloads: Dict[str, object]) -> Dict[str, str]:
    """symbol (Axon form, XYZ-EQ) -> the lists and stages it is on, e.g. "LTASM - I (13); ESM - I (34)"."""
    out: Dict[str, Set[str]] = {}
    for name, payload in payloads.items():
        for r in _rows(payload):
            sym = str(r.get("symbol") or "").strip().upper()
            if sym:
                out.setdefault(f"{sym}-EQ", set()).add(str(r.get("survCode") or name).strip())
    return {s: "; ".join(sorted(v)) for s, v in sorted(out.items())}


def fetch(get: Callable[[str], object] = _get_json) -> Dict[str, str]:
    lists = parse({name: get(url) for name, url in URLS.items()})
    if len(lists) < MIN_SYMBOLS:
        raise ValueError(f"NSE sent only {len(lists)} surveillance symbols (expected hundreds)")
    return lists


def write(path: Path, lists: Dict[str, str], when: datetime) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"# NSE surveillance lists (ASM, GSM, ESM), downloaded {when:%Y-%m-%d %H:%M} by axon/surveillance.py.",
             "# Rebuilt every morning; do not edit. Add symbols by hand in src/axon/data/surveillance.txt.",
             f"# downloaded: {when.date().isoformat()}"]
    lines += [f"{s}  # {why}" for s, why in lists.items()]
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(path)


def downloaded_on(path: Path) -> Optional[date]:
    p = Path(path)
    if not p.exists():
        return None
    for line in p.read_text(encoding="utf-8").splitlines()[:5]:
        if line.startswith("# downloaded:"):
            try:
                return date.fromisoformat(line.split(":", 1)[1].strip())
            except ValueError:
                return None
    return None


def reasons(path: Path) -> Dict[str, str]:
    """symbol -> the lists it is on, from the downloaded file."""
    out: Dict[str, str] = {}
    p = Path(path)
    if p.exists():
        for ln in p.read_text(encoding="utf-8").splitlines():
            if ln.startswith("#") or "#" not in ln:
                continue
            sym, why = ln.split("#", 1)
            out[sym.strip().upper()] = why.strip()
    return out


def load(manual: Optional[Path], downloaded: Optional[Path]) -> Set[str]:
    from axon.universe import load_symbol_set

    out: Set[str] = set()
    for p in (manual, downloaded):
        if p is not None:
            out |= load_symbol_set(Path(p))
    return out


def refresh(target: Set[str], manual: Optional[Path], downloaded: Path, now: datetime,
            get: Callable[[str], object] = _get_json) -> Tuple[bool, str]:
    """Download, write, and update `target` (the engine's set, shared with Risk) in place."""
    try:
        lists = fetch(get)
        write(downloaded, lists, now)
        ok, note = True, f"surveillance lists: {len(lists)} stocks (ASM, GSM, ESM) from NSE"
    except Exception as exc:  # noqa: BLE001 - keep the last good file
        last = downloaded_on(downloaded)
        ok, note = False, f"surveillance lists not downloaded ({exc}); using the file from {last or 'never'}"
    fresh = load(manual, downloaded)
    target.clear()
    target.update(fresh)
    return ok, note


def stale_alarm(ok: bool, last: Optional[date], today: date, note: str):
    """(level, part, text) or None: level 2 when the lists are missing or older than MAX_AGE_DAYS."""
    if ok:
        return None
    if last is None or (today - last).days > MAX_AGE_DAYS:
        return 2, None, (f"{note}. Stocks under exchange surveillance cannot be screened out: new swing and "
                         f"intraday entries are held today")
    return 1, None, note
