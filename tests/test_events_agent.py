"""The Events agent (owner's charter, 31 Dec 2026): exchange filings as checked facts, never signals."""

from __future__ import annotations

from datetime import timedelta

from axon.events_agent import EventWatcher, event_type, make_event, surveillance_events
from tests.conftest import at


def _row(sym, desc, text, hhmm, seq, day="05-Jan-2026"):
    return {"symbol": sym, "desc": desc, "attchmntText": text, "an_dt": f"{day} {hhmm}:00",
            "exchdisstime": f"{day} {hhmm}:05", "sort_date": f"x {hhmm}", "seq_id": seq,
            "attchmntFile": f"https://nsearchives.nseindia.com/corporate/{seq}.pdf"}


def test_types_follow_the_charters_fixed_list():
    assert event_type("Bagging/Receiving of orders/contracts", "order worth Rs 120 crore") == "order win"
    assert event_type("Action(s) taken or orders passed", "orders passed by the court") == "other"
    assert event_type("Outcome of Board Meeting", "Un-audited Financial Results") == "results"
    assert event_type("Credit Rating", "CRISIL reaffirmed") == "rating change"
    assert event_type("General Updates", "something") == "other"


def test_an_event_carries_what_the_charter_asks():
    now = at(10, 0)
    e = make_event(_row("NELCAST", "Bagging/Receiving of orders/contracts", "an order of Rs 120 crore",
                        "09:59", "1", day=now.strftime("%d-%b-%Y")), now, {"NELCAST-EQ"})
    assert e["stock"] == "NELCAST-EQ" and e["type"] == "order win" and e["figures"] == ["Rs 120 cr"]
    assert e["figures_checked"] is False and e["confidence"] == "high" and e["held"]
    assert 50 < e["delay_s"] < 60 and not e["late"] and e["link"].endswith("1.pdf")


def test_poll_sends_each_new_filing_once_for_followed_stocks():
    day = at(10, 0).strftime("%d-%b-%Y")
    rows = [_row("NELCAST", "Credit Rating", "upgrade", "09:58", "1", day),
            _row("ELSEWHERE", "Credit Rating", "upgrade", "09:58", "2", day)]
    w = EventWatcher(lambda d: rows, clock=lambda: at(10, 0))
    first = w.poll(at(10, 0), {"NELCAST-EQ"}, set())
    assert [e["stock"] for e in first] == ["NELCAST-EQ"]
    assert w.poll(at(10, 2), {"NELCAST-EQ"}, set()) == []        # already sent
    assert w.stats()["events"] == 1


def test_a_failed_feed_is_a_level_1_alarm_after_5_minutes():
    def down(d):
        raise OSError("NSE refused")

    w = EventWatcher(down, clock=lambda: at(10, 0))
    w.poll(at(10, 0), {"X-EQ"}, set())
    start = at(9, 15)
    assert w.health_alarm(at(9, 19), start) is None
    level, part, text = w.health_alarm(at(10, 0), start)
    assert level == 1 and part is None and "NSE refused" in text and "unaffected" in text


def test_digest_takes_filings_since_the_last_close_held_first():
    today, yday = at(8, 30), at(8, 30) - timedelta(days=1)
    rows = {yday.date(): [_row("OLD", "Credit Rating", "x", "14:00", "1", yday.strftime("%d-%b-%Y")),
                          _row("AAA", "Credit Rating", "x", "17:00", "2", yday.strftime("%d-%b-%Y"))],
            today.date(): [_row("HELD", "Outcome of Board Meeting", "Financial Results", "07:00", "3",
                                today.strftime("%d-%b-%Y"))]}
    w = EventWatcher(lambda d: rows.get(d, []), clock=lambda: today)
    since = yday.replace(hour=15, minute=30)
    out = w.digest(today, since, {"OLD-EQ", "AAA-EQ", "HELD-EQ"}, {"HELD-EQ"})
    assert [e["stock"] for e in out] == ["HELD-EQ", "AAA-EQ"]        # before the close left out; held first
    assert w.poll(today + timedelta(minutes=50), {"HELD-EQ", "AAA-EQ"}, set()) == []  # not sent twice


def test_stocks_that_join_surveillance_become_events():
    out = surveillance_events({"A-EQ"}, {"A-EQ", "B-EQ", "C-EQ"}, {"B-EQ", "A-EQ"}, {"B-EQ"},
                              {"B-EQ": "LTASM - I (13)"}, at(8, 40))
    assert [(e["stock"], e["type"], e["held"]) for e in out] == [("B-EQ", "surveillance", True)]
    assert "LTASM" in out[0]["subject"]


def test_the_scheduler_publishes_events_and_tells_you_about_held_stocks(system):
    from axon.scheduler import Scheduler

    sch = Scheduler(system, clock=lambda: at(10, 0))
    day = at(10, 0).strftime("%d-%b-%Y")
    sch.events.fetch = lambda d: [_row("HELD", "Credit Rating", "downgrade", "09:59", "9", day)]
    sch._held = lambda: {"HELD-EQ"}
    sch._follow = lambda: {"HELD-EQ"}
    sent = []
    system.alerter.send = lambda text, now, key=None, **k: sent.append(text)
    assert sch._events_poll(at(10, 0)) == "1 new events"
    assert any("HELD-EQ rating change" in s for s in sent)
    msgs = system.ledger.messages(kinds=["event"], limit=5)
    assert msgs and msgs[0]["sender"] == "events"


def test_routine_filings_on_held_stocks_stay_on_the_board(system):
    from axon.scheduler import Scheduler

    sch = Scheduler(system, clock=lambda: at(10, 0))
    day = at(10, 0).strftime("%d-%b-%Y")
    sch.events.fetch = lambda d: [_row("HELD", "Trading Window", "closure of trading window", "09:59", "7", day)]
    sch._held = lambda: {"HELD-EQ"}
    sch._follow = lambda: {"HELD-EQ"}
    sent = []
    system.alerter.send = lambda text, now, key=None, **k: sent.append(text)
    sch._events_poll(at(10, 0))
    assert sent == [] and system.ledger.messages(kinds=["event"], limit=5)


def test_bulk_and_block_deals_become_events():
    from axon.events_agent import deal_events

    data = {"BLOCK_DEALS_DATA": [{"buySell": "BUY", "clientName": "SOCIETE  GENERALE", "date": "31-Dec-2026",
                                  "qty": "65000", "symbol": "DIVISLAB", "watp": "12575.47"}],
            "BULK_DEALS_DATA": [{"buySell": "SELL", "clientName": "X FUND", "date": "31-Dec-2026",
                                 "qty": "1,600,000", "symbol": "AEROPLANE", "watp": "192.18"},
                                {"buySell": "BUY", "clientName": "Y", "date": "31-Dec-2026", "qty": "10",
                                 "symbol": "NOTOURS", "watp": "5"}]}
    seen: set = set()
    evs = deal_events(data, {"DIVISLAB-EQ", "AEROPLANE-EQ"}, {"AEROPLANE-EQ"}, seen, at(10, 0))
    assert [e["stock"] for e in evs] == ["AEROPLANE-EQ", "DIVISLAB-EQ"]  # held first
    a, d = evs
    assert a["type"] == "block deal" and a["direction"] == "sell" and a["figures_checked"]
    assert "bulk deal: X FUND sell 1,600,000 shares" in a["subject"] and a["figures"][1] == "Rs 30.75 cr"
    assert "SOCIETE GENERALE" in d["subject"] and d["source"] == "NSE block deals"
    assert deal_events(data, {"DIVISLAB-EQ", "AEROPLANE-EQ"}, set(), seen, at(10, 15)) == []  # seen once
