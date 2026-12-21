"""Fixes from the first paper days' logs (22-27 Nov 2026)."""

from __future__ import annotations

from axon.models import Instrument, Mode, Part, Signal
from tests.conftest import at


def test_one_value_snapshot_per_moment(system):
    now = at(10, 20)
    system.ledger.snapshot_nav("paper", now)
    system.ledger.snapshot_nav("paper", now)  # swing's and intraday's cycles, same moment
    rows = [r for r in system.ledger._q("SELECT * FROM nav_history WHERE book='paper'")]
    assert len(rows) == 1


def test_full_allocation_is_named_as_the_reason(system):
    # 26 Nov: GRASIM was skipped as "size rounds to zero (capital)" when swing's money was used up
    ledger, now = system.ledger, at(15, 15)
    ledger.open_position(ts=now, book="paper", part=Part.SWING, symbol="AAA-EQ", token="1", exchange="NSE",
                         quantity=1995, price=100, costs=0, stop=90, target=120, meta={})  # ₹500 short of the 20% sleeve
    sig = Signal(Part.SWING, Instrument("BBB-EQ", "2"), 1000, 950, None, 1, "t")
    out = system.engine._enter(sig, Mode.PAPER, now,
                               system.engine.risk.current_brakes("paper"), {})
    assert "swing money all in use" in out, out
    assert "size rounds to zero" not in out


def test_downloads_keep_windows_awake(monkeypatch):
    import axon.keepawake as ka
    from axon.__main__ import _awake

    calls = []
    monkeypatch.setattr(ka, "keep_awake", lambda: calls.append("awake") or True)
    monkeypatch.setattr(ka, "allow_sleep", lambda: calls.append("sleep"))
    with _awake():
        calls.append("download")
    assert calls == ["awake", "download", "sleep"]
