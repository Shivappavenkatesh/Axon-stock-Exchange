"""The Data agent's alarms (agent charter, owner 31 Dec 2026).

Each check is a plain function that returns None (all well) or (level, part, text). The scheduler
calls them at their times and raises the alarm through the hub, once per day per check
(`AgentHub.alarm` drops a key it has already seen).

  08:45  daily store not fresh                   level 2, swing   (swing would scan a stale list)
  09:10  no "data ready" on the board today       level 3, all     (nothing trades on unchecked data)
  cycle  newest live price over 60 s old          level 2          (stops and signals need live prices)
  10:00+ live-feed bars still not complete        level 1
  30 min price delay: 99 in 100 over 5 s, or over 1% of prices later than 5 s   level 1
  close  bar audit: feed bars differ from Angel One's candles by over 0.1%      level 1
"""

from __future__ import annotations

from datetime import datetime, time
from pathlib import Path
from typing import Optional, Tuple

from axon.models import Part

STALE_PRICE_S = 60.0
LAG_P99_S = 5.0
LAG_OVER5_PCT = 1.0
AUDIT_DIFF_PCT = 0.1
BARS_BY = time(10, 0)
DATA_READY_BY = time(9, 10)

Alarm = Optional[Tuple[int, Optional[Part], str]]


def store_alarm(fresh: bool, last_day, store_path: Optional[Path]) -> Alarm:
    if fresh:
        return None
    why = f"daily store not fresh (Nifty to {last_day or 'unknown'})"
    if store_path is not None:
        new = Path(store_path).with_name(Path(store_path).stem + ".new.sqlite3")
        if new.exists():
            why += f"; last night's download is stranded in {new.name} (the old file could not be replaced)"
    return 2, Part.SWING, why + "; swing holds new entries today"


def data_ready_alarm(ready_seen: bool, now: datetime) -> Alarm:
    if ready_seen or now.time() < DATA_READY_BY:
        return None
    return 3, None, f"no 'data ready' from the Data agent by {DATA_READY_BY:%H:%M}; nothing trades on unchecked data"


def stale_price_alarm(newest: Optional[datetime], now: datetime) -> Alarm:
    if newest is None:
        return None  # no price yet today: the feed-down alert and the 10:00 bar check cover it
    age = (now - newest).total_seconds()
    if age <= STALE_PRICE_S:
        return None
    return 2, None, f"newest live price is {age:.0f} s old (limit {STALE_PRICE_S:.0f} s; last at {newest:%H:%M:%S})"


def bars_alarm(state: dict, now: datetime) -> Alarm:
    if now.time() < BARS_BY or state.get("complete_from") or state.get("off"):
        return None
    return 1, None, f"live-feed bars still not complete at {now:%H:%M} ({state.get('error') or 'no error text'})"


def lag_alarm(report: dict) -> Alarm:
    if not report.get("prices"):
        return None
    p99, over5 = float(report.get("p99_s") or 0), float(report.get("over_5s_pct") or 0)
    if p99 <= LAG_P99_S and over5 <= LAG_OVER5_PCT:
        return None
    return 1, None, (f"prices arriving late: 99 in 100 within {p99:.1f} s, {over5:g}% over 5 s "
                     f"(limits {LAG_P99_S:g} s and {LAG_OVER5_PCT:g}%)")


def audit_alarm(result: dict) -> Alarm:
    diff = float(result.get("close_diff_pct") or 0)
    if not result.get("bars") or diff <= AUDIT_DIFF_PCT:
        return None
    return 1, None, (f"bar audit ({result.get('group', '')}): feed closes differ from Angel One's candles by "
                     f"{diff:.2f}% on average (limit {AUDIT_DIFF_PCT}%)")


def raise_alarm(hub, alarm: Alarm, key: str, sender: str = "data") -> bool:
    if alarm is None or hub is None:
        return False
    level, part, text = alarm
    hub.alarm(sender, text, level, key=key, part=part)
    return True


# ------------------------------------------------------------------ data the owner keeps by hand (backlog 10)
FUNDAMENTALS_MAX_DAYS = 100   # a quarter and a little: refresh after each results season
EVENTS_MIN_AHEAD_DAYS = 45    # the event calendar must reach this far ahead


def manual_data_alarm(today, fundamentals_file: Optional[Path], last_event_day) -> Alarm:
    """Level 1, once a day: the fundamentals file older than a quarter, or the event calendar running out."""
    import datetime as _dt

    why = []
    if fundamentals_file is not None and Path(fundamentals_file).exists():
        age = (today - _dt.date.fromtimestamp(Path(fundamentals_file).stat().st_mtime)).days
        if age > FUNDAMENTALS_MAX_DAYS:
            why.append(f"fundamentals.csv last updated {age} days ago (refresh it from Screener after results)")
    if last_event_day is None:
        why.append("the event calendar (events.csv) has no market events")
    elif (last_event_day - today).days < EVENTS_MIN_AHEAD_DAYS:
        why.append(f"the event calendar ends {last_event_day:%d %b %Y} (add RBI, Budget and election dates)")
    return (1, None, "; ".join(why)) if why else None
