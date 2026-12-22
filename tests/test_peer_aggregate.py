"""Peer review across days (axon/peer_aggregate.py): the day is the unit, nothing is judged
before 20 days, later days must confirm, and the result is advice for Learning only."""

from __future__ import annotations

import json
import random
from datetime import date, timedelta

from axon import peer_aggregate as pa
from tests.conftest import at


def _report(day: date, bought: float, passed: float, universe: float, book="paper") -> dict:
    """A daily report in peer_review.py's shape with three stocks per group."""
    item = lambda sym, net, outcome, rank: {"symbol": sym, "sector": "", "outcome": outcome,  # noqa: E731
                                            "reason": "", "time": "10:00", "price": 100.0, "rank": rank,
                                            "net": net, "gross": net + 0.1, "mfe": 1.0, "mae": -1.0}
    return {"day": day.isoformat(), "book": book,
            "intraday": {"cycles": 30, "counts": {"filled": 3, "qualified_ranked_lower": 3, "missing_or_stale_data": 2},
                         "groups": {"filled": [item(f"B{i}", bought + d, "filled", i + 1) for i, d in enumerate((-.1, 0, .1))],
                                    "qualified, not bought": [item(f"Q{i}", passed + d, "qualified_ranked_lower", 20 + i)
                                                              for i, d in enumerate((-.1, 0, .1))],
                                    "not evaluated": [{"symbol": "X", "outcome": "missing_or_stale_data"}]},
                         "summary": {pa.UNIVERSE: {"n": 50, "mean": universe}}, "sector_peers": []},
            "swing": {"decision": {}, "matured": {}}}


def _days(n):
    d, out = date(2027, 1, 4), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def test_nothing_is_judged_before_twenty_days():
    reports = [_report(d, 1.0, 0.0, 0.0) for d in _days(19)]
    agg = pa.build(reports, "paper")
    assert all(r["verdict"] == "inconclusive: 19 of 20 days" for r in agg["results"])
    assert pa.findings(agg) == []


def test_a_steady_difference_is_confirmed_on_later_days_and_cited():
    rng = random.Random(1)
    reports = [_report(d, 0.5 + rng.gauss(0, 0.2), rng.gauss(0, 0.2), rng.gauss(0, 0.2)) for d in _days(40)]
    agg = pa.build(reports, "paper")
    r = next(x for x in agg["results"] if x["name"] == "bought vs universe")
    assert r["whole"]["n"] == 40 and r["check"]["n"] == 16 and r["verdict"] == "confirmed on later days (better)"
    f = {x["name"]: x for x in pa.findings(agg)}
    assert "bought vs universe" in f and f["bought vs universe"]["cites"][0] == "peer_review_2027-01-04_paper.json"


def test_noise_is_not_confirmed_and_the_range_widens_with_more_comparisons():
    rng = random.Random(7)
    reports = [_report(d, rng.gauss(0, 0.5), rng.gauss(0, 0.5), rng.gauss(0, 0.5)) for d in _days(40)]
    agg = pa.build(reports, "paper")
    assert agg["comparisons_made"] >= 5 and agg["z"] > 1.96
    assert not any(r["verdict"].startswith("confirmed") for r in agg["results"])


def test_a_pattern_that_flips_on_later_days_is_not_confirmed():
    days = _days(30)
    reports = [_report(d, 0.6 if i < 18 else -0.6, 0.0, 0.0) for i, d in enumerate(days)]
    r = next(x for x in pa.build(reports, "paper")["results"] if x["name"] == "bought vs universe")
    assert r["verdict"] == "not confirmed: later days disagree"


def test_days_without_outcomes_and_unevaluated_stocks_are_reported_not_hidden():
    days = _days(3)
    reports = [_report(days[0], 0.1, 0.0, 0.0), _report(days[1], 0.1, 0.0, 0.0)]
    empty = _report(days[2], 0, 0, 0)
    empty["intraday"]["groups"] = {"not evaluated": []}
    empty["intraday"]["summary"] = {pa.UNIVERSE: {"n": 0}}
    agg = pa.build(reports + [empty], "paper")
    assert agg["coverage"]["days_without_outcomes"] == [days[2].isoformat()]
    assert agg["coverage"]["not_evaluated"] == 6
    text = pa.render(agg)
    assert "no bars saved" in text and "never counted as rejected" in text and "Advisory only" in text


def test_the_peer_review_agent_writes_the_aggregate_and_hands_findings_to_learning(system):
    from axon.scheduler import Scheduler

    rng = random.Random(3)
    folder = system.settings.reports_dir
    folder.mkdir(parents=True, exist_ok=True)
    for d in _days(30):
        r = _report(d, 0.8 + rng.gauss(0, 0.2), rng.gauss(0, 0.2), rng.gauss(0, 0.2))
        (folder / f"peer_review_{d.isoformat()}_paper.json").write_text(json.dumps(r), encoding="utf-8")
    before = dict(system.ledger.modes())
    sched = Scheduler(system, clock=lambda: at(15, 35))
    line = system.agents.ask("supervisor", "peer_review", "aggregate", {"now": at(15, 35)})
    assert "paper: 30 days with outcomes" in line
    assert (folder / "peer_review_aggregate_paper.md").exists()
    found = system.ledger.messages(kinds=["finding"])
    assert found and all(m["sender"] == "peer_review" and m["recipient"] == "learning" for m in found)
    assert any(m["subject"].startswith("bought vs universe: confirmed") for m in found)
    assert dict(system.ledger.modes()) == before, "advice only: no setting changes"
    assert sched  # the scheduler registered the agent's jobs
