"""Paper equals LIVE (agent charter, owner 31 Dec 2026): the list of ways the paper book would
still trade differently from LIVE. Empty is the goal. The Supervisor checks it at the morning
start; any difference is a level 2 alarm. The lab book is meant to differ and is not checked."""

from __future__ import annotations

from typing import List


def exceptions(s) -> List[str]:
    """Differences from LIVE the owner chose on purpose while paper equals LIVE. A note, not an alarm."""
    out = []
    if s.paper_equals_live and s.paper_tier_b:
        out.append("paper intraday also trades tier B stocks (owner, 1 Jan 2027); LIVE needs tier A")
    return out


def differences(s) -> List[str]:
    if s.paper_equals_live:
        return []
    out = []
    if not s.paper_money_stops:
        out.append("paper ignores the money limits (loss stops, profit lock, brakes)")
    if not s.intraday.cost_test:
        out.append("paper intraday skips the cost test")
    if s.intraday_min_tier == "B" or s.paper_tier_b:
        out.append("paper intraday trades tier B stocks")
    if s.paper_alarm_auto_clear:
        out.append("paper alarm halts auto-clear without your /clear")
    if s.top_pick_size > 1.0:
        out.append(f"paper top picks at {s.top_pick_size:g}x size")
    return out or ["paper_equals_live is off (no other difference found)"]
