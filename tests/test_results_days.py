"""Results days: one release per stock and quarter, the right reaction day, the gate's days."""

import pandas as pd

from research.results_days import GROUPS, load_filings, releases, tag

DAYS = ["2024-07-18", "2024-07-19", "2024-07-22", "2024-07-23"]  # Thu, Fri, Mon, Tue
HEAD = ('"COMPANY NAME","AUDITED / UNAUDITED","CUMULATIVE / NON-CUMULATIVE","CONSOLIDATED / NON-CONSOLIDATED",'
        '"IND AS/ NON IND AS","PERIOD","PERIOD ENDED","RELATING TO","** XBRL","Exchange Received Time",'
        '"Exchange Dissemination Time","Time Taken"')


def _row(name, period, recv, diss):
    return f'"{name}","Un-Audited","Non-cumulative","Consolidated","Ind-AS New","Quarterly","{period}",' \
           f'"First Quarter","x","{recv}","{diss}","00:00:01"'


def test_one_release_per_quarter_and_reaction_days(tmp_path):
    rows = [
        _row("HDFC Bank Limited", "30-Jun-2024", "20-Jul-2024 13:00:00", "20-Jul-2024 13:00:02"),   # Saturday
        _row("Infosys Limited", "30-Jun-2024", "18-Jul-2024 15:40:00", "18-Jul-2024 15:40:05"),     # after close
        _row("Infosys Limited", "30-Jun-2024", "19-Jul-2024 10:00:00", "19-Jul-2024 10:00:05"),     # later re-filing
        _row("WIPRO LIMITED", "30-Jun-2024", "19-Jul-2024 12:25:00", ""),                           # blank: received
        _row("Some Other Company Limited", "30-Jun-2024", "19-Jul-2024 12:25:00", "19-Jul-2024 12:25:01"),
        _row("TCS", "30-Jun-2024", "19-Jul-2024 08:00:00", "19-Jul-2024 08:00:01"),                 # unmapped name
    ]
    (tmp_path / "a.csv").write_text("﻿" + HEAD + "\n" + "\n".join(rows) + "\n", encoding="utf-8")
    r = releases(load_filings(tmp_path), DAYS).set_index("symbol")
    assert set(r.index) == {"HDFCBANK-EQ", "INFY-EQ", "WIPRO-EQ"}
    assert (r.loc["INFY-EQ", "timing"], r.loc["INFY-EQ", "trade_date"], r.loc["INFY-EQ", "reaction_day"]) == \
        ("after close", "2024-07-18", "2024-07-19")
    assert (r.loc["WIPRO-EQ", "timing"], r.loc["WIPRO-EQ", "reaction_day"]) == ("market hours", "2024-07-19")
    assert (r.loc["HDFCBANK-EQ", "timing"], r.loc["HDFCBANK-EQ", "reaction_day"]) == ("after close", "2024-07-22")
    assert r.loc["HDFCBANK-EQ", "next_day"] == "2024-07-23"


def test_tag_reaction_gated_and_other():
    rel = pd.DataFrame({"symbol": ["INFY-EQ"], "trade_date": ["2024-07-18"], "reaction_day": ["2024-07-19"],
                        "next_day": ["2024-07-19"]})
    t = pd.DataFrame({"symbol": ["INFY-EQ", "INFY-EQ", "INFY-EQ", "TCS-EQ"],
                      "day": ["2024-07-18", "2024-07-19", "2024-07-22", "2024-07-19"]})
    assert tag(t, rel).tolist() == [GROUPS[1], GROUPS[0], GROUPS[2], GROUPS[2]]


def test_integrated_filing_originals_only(tmp_path):
    from research.results_days import load_integrated

    head = ",".join(f'"{c} \n"' for c in ("SYMBOL", "COMPANY NAME", "QUARTER END DATE", "TYPE OF SUBMISSION",
                                          "AUDITED / UNAUDITED", "CONSOLIDATED / STANDALONE", "DETAILS", "XBRL",
                                          "BROADCAST DATE/TIME", "REVISED DATE/TIME", "REVISION REMARKS",
                                          "EXCHANGE DISSEMINATION TIME", "TIME TAKEN"))
    rows = ['"TCS","Tata Consultancy Services Limited","30-SEP-2026","Original","Un-Audited","Consolidated","x","y",'
            '"09-Oct-2026 15:45:00",,,"09-Oct-2026 15:45:10","00:00:10"',
            '"TCS","Tata Consultancy Services Limited","30-SEP-2026","Revision","Un-Audited","Consolidated","x","y",'
            ',"08-OCT-2026 10:00:00","fix","08-Oct-2026 10:00:05","00:00:05"',
            '"INFY","Infosys Limited","30-SEP-2026","Original","Un-Audited","Standalone","x","y",'
            '"16-Oct-2026 16:00:00",,,,"00:00:00"']
    (tmp_path / "i.csv").write_text("﻿" + head + "\n" + "\n".join(rows) + "\n", encoding="utf-8")
    d = load_integrated(tmp_path).set_index("symbol")
    assert str(d.loc["TCS-EQ", "released"]) == "2026-10-09 15:45:10"   # the revision is ignored
    assert str(d.loc["INFY-EQ", "released"]) == "2026-10-16 16:00:00"  # blank dissemination: broadcast time
