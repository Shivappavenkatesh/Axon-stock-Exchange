"""31 Dec 2026: NSE's ASM/GSM/ESM lists downloaded each morning and used by every part and book."""

from __future__ import annotations

from datetime import timedelta

from axon import surveillance as sv
from axon.universe import load_symbol_set
from tests.conftest import at

ASM = {"longterm": {"data": [{"symbol": "NELCAST", "survCode": "LTASM - I (13)"}]},
       "shortterm": {"data": [{"symbol": "ABINFRA", "survCode": "STASM - I (11)"}]}}
GSM = [{"symbol": "AGSTRA", "survCode": "IBC - Receipt & GSM 0 (62)"}]
ESM = [{"symbol": "NELCAST", "survCode": "ESM - I (34)"}] + [{"symbol": f"X{i}", "survCode": "ESM - I"} for i in range(60)]


def _get(url):
    return {sv.URLS["ASM"]: ASM, sv.URLS["GSM"]: GSM, sv.URLS["ESM"]: ESM}[url]


def test_parse_joins_the_three_lists():
    lists = sv.parse({"ASM": ASM, "GSM": GSM, "ESM": ESM})
    assert lists["NELCAST-EQ"] == "ESM - I (34); LTASM - I (13)"
    assert {"ABINFRA-EQ", "AGSTRA-EQ"} <= set(lists)


def test_refresh_writes_the_file_and_updates_the_shared_set(tmp_path):
    manual = tmp_path / "manual.txt"
    manual.write_text("# by hand\nHANDPICK-EQ  # owner\n", encoding="utf-8")
    path = tmp_path / "surveillance_nse.txt"
    shared = {"OLD-EQ"}
    ok, note = sv.refresh(shared, manual, path, at(8, 40), get=_get)
    assert ok and "63 stocks" in note  # NELCAST is on two lists
    assert {"NELCAST-EQ", "HANDPICK-EQ", "AGSTRA-EQ"} <= shared and "OLD-EQ" not in shared
    assert "NELCAST-EQ" in load_symbol_set(path)           # inline comments are allowed
    assert sv.downloaded_on(path) == at(8, 40).date()


def test_a_failed_download_keeps_the_last_good_file(tmp_path):
    path = tmp_path / "surveillance_nse.txt"
    sv.refresh(set(), None, path, at(8, 40), get=_get)

    def down(url):
        raise OSError("NSE refused")

    shared = set()
    ok, note = sv.refresh(shared, None, path, at(8, 40) + timedelta(days=1), get=down)
    assert not ok and "NELCAST-EQ" in shared and "NSE refused" in note
    day = at(8, 40).date()
    assert sv.stale_alarm(ok, day, day + timedelta(days=1), note)[0] == 1
    assert sv.stale_alarm(ok, day, day + timedelta(days=4), note)[0] == 2
    assert sv.stale_alarm(ok, None, day, note)[0] == 2


def test_too_few_symbols_is_a_failure(tmp_path):
    ok, _ = sv.refresh(set(), None, tmp_path / "s.txt", at(8, 40), get=lambda u: [])
    assert not ok


def test_the_engine_and_risk_share_one_set(system):
    eng = system.engine
    assert eng.risk.surveillance is eng.surveillance
    sv.refresh(eng.surveillance, None, system.settings.surveillance_nse_file, at(8, 40), get=_get)
    assert "NELCAST-EQ" in eng.risk.surveillance
