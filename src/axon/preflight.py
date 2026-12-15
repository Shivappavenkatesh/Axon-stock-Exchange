"""Readiness check before a paper (or later live) run: `python -m axon preflight`.

Checks the settings, data files, ledger and, unless --offline, the Angel One connection
(login, Nifty 50 and India VIX, every core ETF, daily candles for one stock). Prints one
line per check: PASS, WARN or FAIL. Exits 1 if anything FAILs. Never prints secrets.
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta
from typing import List, Tuple

from axon.models import Instrument, Mode, Part

Check = Tuple[str, str, str]  # status, name, detail


def offline_checks(axon, now: datetime) -> List[Check]:
    s = axon.settings
    out: List[Check] = []
    missing = [k for k in ("ANGEL_ONE_API_KEY", "ANGEL_ONE_CLIENT_ID", "ANGEL_ONE_PIN", "ANGEL_ONE_TOTP_SECRET")
               if not os.getenv(k)]
    out.append(("FAIL", "Angel One credentials", f"missing in .env: {', '.join(missing)}") if missing
               else ("PASS", "Angel One credentials", "all four set"))
    web = os.getenv("AXON_WEB_USERNAME") and (os.getenv("AXON_WEB_PASSWORD_HASH") or os.getenv("AXON_WEB_PASSWORD"))
    out.append(("PASS", "Dashboard login", "set") if web else
               ("WARN", "Dashboard login", "AXON_WEB_USERNAME / AXON_WEB_PASSWORD_HASH not set; the dashboard won't start"))
    tg = s.telegram_token and s.telegram_chat_id
    out.append(("PASS", "Telegram alerts", "set") if tg else
               ("WARN", "Telegram alerts", "not set; alerts only go to the log and the dashboard"))
    years = sorted({(now + timedelta(days=d)).year for d in (0, 60)})
    gaps = [y for y in years if not axon.calendar.has_year(y)]
    out.append(("WARN", "NSE holidays", f"no holiday list for {', '.join(map(str, gaps))}: add it to "
                                        f"{s.holidays_file.name} when NSE publishes it") if gaps
               else ("PASS", "NSE holidays", f"covers {', '.join(map(str, years))}"))
    assets = axon.engine.core_assets
    miss = assets.missing()
    out.append(("FAIL", "Core ETFs", f"no token for {', '.join(miss)} in {s.core_assets_file.name}") if miss
               else ("PASS", "Core ETFs", ", ".join(f"{r}={i.symbol}" for r, i in assets.by_role().items())))
    from axon.strategies.core import load_fundamentals

    funds = load_fundamentals(s.fundamentals_file)
    latest = max((f.as_of for f in funds.values()), default=None)
    if not funds:
        out.append(("WARN", "Fundamentals", f"{s.fundamentals_file.name} is empty: the core holds ETFs only"))
    elif (now.date() - latest).days > s.core.fundamentals_max_age_days:
        out.append(("WARN", "Fundamentals", f"{len(funds)} rows, newest {latest}: too old, the core adds no stocks"))
    else:
        unknown = sorted(set(funds) - {i.symbol for i in axon.engine.universe})
        detail = f"{len(funds)} rows, newest {latest}"
        out.append(("WARN", "Fundamentals", f"{detail}; not in universe.csv: {', '.join(unknown[:5])}") if unknown
                   else ("PASS", "Fundamentals", detail))
    modes = axon.ledger.modes()
    live = [p.value for p, m in modes.items() if m is Mode.LIVE]
    out.append(("FAIL", "Modes", f"LIVE for {', '.join(live)}: paper run only") if live
               else ("PASS", "Modes", ", ".join(f"{p.value}={m.value}" for p, m in modes.items())))
    paper_on = [p for p, m in modes.items() if m is Mode.PAPER]
    nav = axon.ledger.nav("paper")
    if paper_on and nav <= 0:
        out.append(("FAIL", "Paper book", "no money: python -m axon deposit paper 10000000"))
    else:
        out.append(("PASS", "Paper book", f"value {nav:,.0f}"))
    from axon.diskspace import LOW_GB, free_gb, message

    if str(s.db_path) != ":memory:":
        free = free_gb(s.db_path)
        if free is None:
            out.append(("WARN", "Disk space", "could not read the free space"))
        elif free < LOW_GB:
            # a warning, not a failure: not trading would also leave the stops unwatched
            out.append(("WARN", "Disk space", message(s.db_path, free)))
        else:
            out.append(("PASS", "Disk space", f"{free:.1f} GB free"))
    out.append(("PASS", "Live orders", "blocked (AXON_STATIC_IP empty)") if not s.static_ip
               else ("WARN", "Live orders", "AXON_STATIC_IP is set: LIVE is possible once a part passes its gate"))
    return out


# servers whose HTTP Date header gives the time (Angel One's API sends none)
CLOCK_URLS = ("https://api.telegram.org", "https://www.google.com")
CLOCK_TOLERANCE_S = 30.0


def clock_skew(urls=CLOCK_URLS, timeout: float = 10.0) -> float:
    """Seconds the PC clock is ahead (+) or behind (-) of the first server that answers with a Date header."""
    from email.utils import parsedate_to_datetime

    import requests

    last: Exception = RuntimeError("no server sent its time")
    for url in urls:
        try:
            date_hdr = requests.head(url, timeout=timeout, allow_redirects=False).headers.get("Date")
            if date_hdr:
                server = parsedate_to_datetime(date_hdr)
                return (datetime.now(server.tzinfo) - server).total_seconds()
        except Exception as exc:  # noqa: BLE001
            last = exc
    raise last


def clock_check(skew_fn=clock_skew) -> Check:
    """The Angel One login code (TOTP) and every trading time depend on the PC clock. A PC that
    lost power with a flat motherboard battery boots with the wrong time (4 Dec 2026: 7.5 hours
    slow, every login refused as 'Invalid totp')."""
    try:
        skew = skew_fn()
    except Exception as exc:  # noqa: BLE001
        return ("WARN", "PC clock", f"could not compare with internet time: {_clean(exc)}")
    if abs(skew) > CLOCK_TOLERANCE_S:
        way = "ahead of" if skew > 0 else "behind"
        return ("FAIL", "PC clock", f"{abs(skew) / 60:,.1f} min {way} internet time; fix it in Windows "
                                    "Settings > Time & language > Date & time > Sync now (Set time automatically on)")
    return ("PASS", "PC clock", f"within {abs(skew):.0f}s of internet time")


def online_checks(axon, now: datetime, skew_fn=clock_skew) -> List[Check]:
    out: List[Check] = [clock_check(skew_fn)]
    if out[0][0] == "FAIL":
        return out  # the login would fail with a misleading 'Invalid totp' message
    try:
        client = axon.angel()
        started = time.monotonic()
        client.api()
        out.append(("PASS", "Angel One login", f"session started in {time.monotonic() - started:.1f}s"))
    except Exception as exc:  # noqa: BLE001
        return [("FAIL", "Angel One login", _clean(exc))]
    in_session = axon.calendar.in_session(now)
    for symbol, token in (("NIFTY 50", axon.settings.nifty_token), ("INDIA VIX", axon.settings.vix_token)):
        try:
            q = client.get_quote(Instrument(symbol, token, "NSE"))
            age = (now - q.ts).total_seconds() / 60 if q.ts else 0
            if in_session and age > axon.settings.stale_after_seconds / 60:
                out.append(("WARN", symbol, f"{q.price:,.2f} but {age:.0f} min old during market hours"))
            else:
                out.append(("PASS", symbol, f"{q.price:,.2f}"))
        except Exception as exc:  # noqa: BLE001
            out.append(("FAIL", symbol, _clean(exc)))
    for role, inst in axon.engine.core_assets.by_role().items():
        try:
            q = client.get_quote(inst)
            out.append(("PASS", f"ETF {inst.symbol}", f"{q.price:,.2f} ({role})"))
        except Exception as exc:  # noqa: BLE001
            out.append(("FAIL", f"ETF {inst.symbol}", _clean(exc)))
    sample = axon.engine.universe[0] if axon.engine.universe else None
    if sample:
        try:
            daily = client.get_candles(sample, "ONE_DAY", now - timedelta(days=40), now)
            out.append(("PASS" if len(daily) >= 20 else "WARN", f"Daily candles {sample.symbol}",
                        f"{len(daily)} days"))
        except Exception as exc:  # noqa: BLE001
            text = _clean(exc)
            # Angel One refuses some candle requests with a false rate-limit error; quotes
            # still work and Axon retries and skips stocks during the day, so don't block it
            limited = any(k in text.lower() for k in ("exceeding access rate", "too many requests", "ab1021"))
            out.append(("WARN" if limited else "FAIL", f"Daily candles {sample.symbol}",
                        ("Angel One rate-limited this request; Axon retries during the day. " if limited else "")
                        + text))
    return out


def _clean(exc: Exception) -> str:
    """Error text without anything that looks like a credential."""
    text = str(exc)
    for key in ("ANGEL_ONE_API_KEY", "ANGEL_ONE_PIN", "ANGEL_ONE_TOTP_SECRET", "ANGEL_ONE_CLIENT_ID"):
        val = os.getenv(key)
        if val:
            text = text.replace(val, "***")
    return text[:200]


def run(axon, now: datetime, offline: bool = False) -> int:
    checks = offline_checks(axon, now)
    if not offline:
        if any(c[0] == "FAIL" and c[1] == "Angel One credentials" for c in checks):
            checks.append(("FAIL", "Angel One login", "skipped: credentials missing"))
        else:
            checks += online_checks(axon, now)
    width = max(len(c[1]) for c in checks)
    for status, name, detail in checks:
        print(f"{status:<4}  {name:<{width}}  {detail}")
    fails = sum(c[0] == "FAIL" for c in checks)
    warns = sum(c[0] == "WARN" for c in checks)
    print(f"\n{'NOT READY' if fails else 'READY'}: {fails} fail, {warns} warn")
    try:
        axon.logout()
    except Exception:  # noqa: BLE001
        pass
    return 1 if fails else 0


__all__ = ["run", "offline_checks", "online_checks", "Part"]
