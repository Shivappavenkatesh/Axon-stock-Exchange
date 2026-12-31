"""Proposals and decisions on the message board (agent charter, owner 31 Dec 2026).

The owner alone decides on money, limits, strategies and LIVE. An agent (or Claude) that wants a
change posts a PROPOSAL: what, why, and the evidence. The owner answers on Telegram:

  /proposals              the open proposals
  /approve <id> <PIN>     approve (PIN checked against AXON_APPROVAL_PIN_HASH in .env)
  /reject <id>            reject

The answer is a DECISION message that refers to the proposal. A decision changes nothing by
itself: the change is then made in the code or settings, tested, and released through the gate.
The monitor shows both lists read-only.
"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

# Decisions the owner made before the board kept them (seeded once, so the record is complete).
PAST = [
    ("approved", "Paper split 20/30/50 (core/swing/intraday)", "owner 30 Dec 2026: 50/30/20 intraday, swing, long term"),
    ("approved", "Swing holds winners: no half sale or time stop on winners, 5% trail after +10%",
     "owner 30 Dec 2026; backtest in docs/research"),
    ("approved", "Intraday stop at most 1% of the trade", "owner 30 Dec 2026: the 1% is per trade, not per book"),
    ("approved", "Intraday exits on a 5-min close below VWAP, no 2 ATR target",
     "owner 31 Dec 2026; research/intraday_hold_winners.py: every exit ~-0.37% net, VWAP no worse"),
    ("approved", "Agent charter adopted (docs/AXON_AGENT_CHARTER.md)", "owner 31 Dec 2026"),
    ("approved", "Intraday first, then swing, then long term: keep the paper split 20/30/50 (core/swing/intraday); "
     "Research works on an intraday edge first", "owner 31 Dec 2026: 'my focus is more on Intraday. swing and longterm "
     "are my secondary'; rejects moving intraday's 50% to long term"),
    ("approved", "Daily playbook off (A-grade, 09:20-11:00, 3 a day, 0.5% risk, daily stop, protect mode, ceiling) "
     "so paper intraday trades; paper still equals LIVE", "owner 31 Dec 2026: 'turn off the playbook so paper "
     "intraday trades'"),
]
OPEN = [
    ("Top picks at 1.5x size", "Owner 30 Dec 2026 'take calculated risk'. Under the charter paper equals LIVE, so "
     "it is off in paper; approve to run it in paper and LIVE alike once the peer review's 20-day check shows the "
     "top 5 beating the other signals.", "peer review aggregate: top 5 vs others (20 days needed)"),
]


def propose(ledger, now: datetime, sender: str, what: str, why: str, evidence: str = "") -> int:
    return ledger.post_message(now, sender, "proposal", what[:300], {"what": what, "why": why, "evidence": evidence},
                               recipient="owner")


def _decisions(ledger) -> dict:
    return {m["ref"]: m for m in ledger.messages(kinds=["decision"], limit=2000) if m.get("ref")}


def open_proposals(ledger) -> List[dict]:
    done = _decisions(ledger)
    return [m for m in reversed(ledger.messages(kinds=["proposal"], limit=2000)) if m["id"] not in done]


def decided(ledger, limit: int = 50) -> List[dict]:
    props = {m["id"]: m for m in ledger.messages(kinds=["proposal"], limit=2000)}
    out = []
    for m in ledger.messages(kinds=["decision"], limit=limit):
        p = props.get(m.get("ref"))
        out.append({**m, "proposal": p["subject"] if p else m["subject"]})
    return out


def decide(ledger, now: datetime, pid: int, approved: bool, by: str = "owner", note: str = "") -> str:
    props = {m["id"]: m for m in ledger.messages(kinds=["proposal"], limit=2000)}
    if pid not in props:
        return f"No proposal {pid}."
    if pid in _decisions(ledger):
        return f"Proposal {pid} was already decided."
    word = "approved" if approved else "rejected"
    ledger.post_message(now, by, "decision", f"{word}: {props[pid]['subject']}"[:300],
                        {"decision": word, "note": note}, recipient="learning", ref=pid)
    return (f"Proposal {pid} {word}: {props[pid]['subject']}. "
            + ("Nothing changes by itself: the change is made, tested and released through the gate."
               if approved else "Recorded."))


def seed(ledger, now: datetime) -> int:
    """Once: the owner's earlier decisions as DECISIONs, and the open questions as PROPOSALs."""
    if ledger.messages(kinds=["proposal"], limit=1):
        return 0
    n = 0
    for word, what, why in PAST:
        pid = propose(ledger, now, "learning", what, why, "decided before the board kept decisions")
        ledger.post_message(now, "owner", "decision", f"{word}: {what}"[:300], {"decision": word, "note": why},
                            recipient="learning", ref=pid)
        n += 1
    for what, why, evidence in OPEN:
        propose(ledger, now, "learning", what, why, evidence)
        n += 1
    return n


def pin_ok(pin_hash: str, pin: str) -> Optional[bool]:
    """None: no PIN hash set (approvals refused). True/False: the PIN matches or not."""
    if not pin_hash:
        return None
    from werkzeug.security import check_password_hash

    try:
        return bool(check_password_hash(pin_hash, pin))
    except Exception:  # noqa: BLE001 - a malformed hash never approves
        return False


def lines(ledger) -> str:
    rows = open_proposals(ledger)
    if not rows:
        return "No open proposals."
    out = ["Open proposals (reply /approve <id> <PIN> or /reject <id>):"]
    for m in rows:
        b = m["body"]
        out.append(f"#{m['id']} {m['subject']}\n  why: {b.get('why', '')[:300]}"
                   + (f"\n  evidence: {b['evidence'][:200]}" if b.get("evidence") else ""))
    return "\n".join(out)
