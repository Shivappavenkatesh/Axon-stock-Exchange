"""Owner, 30 Dec 2026: "take calculated risk" - the cycle's top 5 signals get 1.5x size in the paper
book only, and the size-up turns itself off when the peer review shows the top 5 not beating the rest."""

import dataclasses
import json

import axon.engine as engine_mod
from axon.config import load_settings
from axon.engine import top_pick_evidence
from axon.models import Mode, Part, Signal
from tests.conftest import at


def _agg(tmp_path, results, min_days=20):
    p = tmp_path / "agg.json"
    p.write_text(json.dumps({"min_days": min_days, "results": results}))
    return p


def _row(name="top 5 vs other signals", part="intraday", n=7, mean=0.1, verdict="inconclusive: 7 of 20 days"):
    return {"name": name, "part": part, "verdict": verdict, "whole": {"n": n, "mean": mean}}


def test_default_is_1_5x_for_the_top_5_and_capped_at_2x(monkeypatch):
    s = load_settings()
    assert s.top_pick_size == 1.5 and s.top_pick_n == 5
    monkeypatch.setenv("AXON_TOP_PICK_SIZE", "3")
    assert load_settings().top_pick_size == 2.0


def test_evidence_keeps_it_on_until_the_top_5_fail(tmp_path):
    assert top_pick_evidence(tmp_path / "missing.json", Part.INTRADAY) == ""
    assert top_pick_evidence(_agg(tmp_path, [_row(n=7, mean=-0.3)]), Part.INTRADAY) == ""   # too few days
    assert "no better over 20 days" in top_pick_evidence(_agg(tmp_path, [_row(n=20, mean=-0.05)]), Part.INTRADAY)
    worse = _row(n=25, mean=0.2, verdict="confirmed on later days (worse)")
    assert "(worse)" in top_pick_evidence(_agg(tmp_path, [worse]), Part.INTRADAY)
    assert top_pick_evidence(_agg(tmp_path, [_row(n=30, mean=0.4)]), Part.INTRADAY) == ""
    swing = _row(name="swing 5d top 5 vs other signals", part="swing", n=20, mean=-0.1)
    assert top_pick_evidence(_agg(tmp_path, [swing]), Part.INTRADAY) == ""
    assert "swing 5d" in top_pick_evidence(_agg(tmp_path, [swing]), Part.SWING)


def test_multiplier_is_paper_only_and_follows_the_evidence(system, tmp_path):
    engine = system.engine
    engine.s = dataclasses.replace(engine.s, top_pick_size=1.5)
    assert engine.top_pick_multiplier(Mode.PAPER, Part.INTRADAY, at(10, 20)) == 1.0, "charter: paper equals LIVE"
    engine.s = dataclasses.replace(engine.s, paper_equals_live=False)
    assert engine.top_pick_multiplier(Mode.PAPER, Part.INTRADAY, at(10, 20)) == 1.5
    assert engine.top_pick_multiplier(Mode.LIVE, Part.INTRADAY, at(10, 20)) == 1.0
    assert engine.top_pick_multiplier(Mode.PAPER, Part.CORE, at(10, 20)) == 1.0
    engine.s.reports_dir.mkdir(parents=True, exist_ok=True)
    (engine.s.reports_dir / "peer_review_aggregate_paper.json").write_text(
        json.dumps({"min_days": 20, "results": [_row(n=21, mean=-0.2)]}))
    assert engine.top_pick_multiplier(Mode.PAPER, Part.INTRADAY, at(10, 25)) == 1.5   # cached for the day
    engine._top_pick_cache.clear()
    assert engine.top_pick_multiplier(Mode.PAPER, Part.INTRADAY, at(10, 25)) == 1.0


def test_enter_scales_every_cap_in_paper_but_not_live(system, monkeypatch):
    seen = []
    real = engine_mod.size_position

    def spy(**kw):
        seen.append(kw)
        return real(**kw)

    monkeypatch.setattr(engine_mod, "size_position", spy)
    engine = system.engine
    inst = engine.candidates(Part.INTRADAY)[0]
    brakes = engine.risk.evaluate_brakes("paper", at(10, 20))
    sig = Signal(Part.INTRADAY, inst, 1000.0, 990.0, 1020.0, 1.0, "test")
    approve = engine.risk.approve_entry
    ok = approve(sig, "paper", at(10, 20), brakes, engine.ledger.nav("paper"))
    assert ok.ok
    engine.risk.approve_entry = lambda *a, **k: ok   # LIVE would stop earlier; test the size guard itself
    engine._enter(sig, Mode.PAPER, at(10, 20), brakes, {}, size_mult=1.5)
    engine._enter(sig, Mode.LIVE, at(10, 20), brakes, {}, size_mult=1.5)
    r = engine.rules_for(Part.INTRADAY)
    paper, live = seen[0], seen[1]
    assert paper["capital_cap_pct"] == r.capital_cap_pct * 1.5 and paper["adtv_cap_pct"] == r.adtv_cap_pct * 1.5
    assert paper["risk_multiplier"] == 1.5 * live["risk_multiplier"]
    assert live["capital_cap_pct"] == r.capital_cap_pct and live["adtv_cap_pct"] == r.adtv_cap_pct
