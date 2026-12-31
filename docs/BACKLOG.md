# Axon backlog

From the full review on 24 Dec 2026. Worked top to bottom, one item at a time.
Status: `todo`, `doing`, `done (commit)`, `parked` (needs the owner's decision or is for LIVE).

## Now: protect the paper run

| # | Item | Why | Status |
|---|---|---|---|
| 1 | Release gate runs the tests without the app's `.env` settings | Fails every day (46-47 tests) because paper overrides leak into the tests; LIVE would stay blocked and a false alarm fires daily | done |
| 2 | NSE holiday list for 2027 | Only 2026 dates; from 1 Jan Axon treats holidays (26 Jan ...) as trading days | done |
| 3 | Nightly backup of the databases | `axon.sqlite3` holds the whole paper record, not in git, one manual copy from 30 Nov; three power cuts this month | done |
| 4 | Live feed: fix the reconnect error and alert when the feed is down | 113 reconnects and 0 bars on 24 Dec morning (also 21-22 Dec); stops fall back to the 5-minute cycle silently | done |
| 5 | Alerts retry when Telegram fails | Failed sends are logged and dropped (4 on 24 Dec) | done |

## Next: keep the paper day running

| # | Item | Why | Status |
|---|---|---|---|
| 6 | A slow cycle must not stop paper for the day | 24 Dec: one cycle over 600 s, Supervisor halted swing and intraday until /clear | done |
| 7 | Size the intraday scan to Angel One's rate limit | 36 scan-budget stops, 130 refusal pauses, ~1,550 history requests on 24 Dec | built 29 Dec, to measure 30 Dec: two causes found. (a) a failed bulk price request fell back to one request per stock (~2 s each; 18-24 Dec, even with no history requests), (b) after a late start each stock's morning bars were fetched inside the scan. Fixes: prices from the live feed; a failed 50-stock chunk costs only its stocks; morning bars fetched by a background thread; each scan records 'checked X of Y' and the intraday LIVE gate needs 90% complete scans over 5 days |
| 8 | Upcoming results dates in the event list | `events.csv` has no results rows; NSE results page empty since Mar 2025; Q3 season starts mid-Jan | done |

## Then: make paper evidence count for LIVE

| # | Item | Why | Status |
|---|---|---|---|
| 9 | Shadow record of the LIVE rules on paper trades | Paper runs 0/100/100, cost test off, no money limits; the LIVE gate is judged on trades made under other rules | done: paper equals LIVE (charter, 31 Dec 2026) |
| 10 | Reminders for manual data (fundamentals each quarter, events.csv) | Nothing checks their age | done 31 Dec 2026: level 1 alarm each morning (`data_alarms.manual_data_alarm`) |
| 11 | 5-minute history: missing 15:15 and 15:20 bars since Aug 2026 | Weakens last-hour research | todo |
| 12 | Update `AXON_SPEC_STATUS.md`; PR for commits not yet in `main` | Status note last updated 25 Nov | done 31 Dec 2026: current-status section; PRs #13-#15 merged |

## Before LIVE (parked until the owner confirms LIVE)

| # | Item | Why | Status |
|---|---|---|---|
| 13 | Stop orders placed at the broker | Stops live only in Axon; a dead PC leaves a LIVE position without a stop | parked |
| 14 | Second price feed | No fallback when Angel One's feed fails | parked |
| 15 | Power and uptime: UPS or cloud fallback | Outages 2 Dec, 4 Dec, 24 Dec | parked (owner) |
| 16 | Still-alive check: confirm `AXON_DEADMAN_URL` is set in `.env` | No pings in the log | parked (owner) |

## Product

| # | Item | Why | Status |
|---|---|---|---|
| 17 | In-app actions with PIN and sign-in (Figma A01-A09, B01-B08, C04, E06, F03/F04, G07, H08) | Monitor is read-only; actions are in Telegram | parked (owner decision) |
| 18 | Peer review: AI reviewer and NSE feed | Still to do since 16 Dec | todo |

## Found 25-29 Dec

| # | Item | Why | Status |
|---|---|---|---|
| 19 | Start script: start the monitor even when preflight fails; retry preflight after 15:50 too | 25 Dec: no internet at 18:20, script quit after one try and never started the monitor | done: monitor starts first; the after-15:50 single try stays (no trading left to start) |
| 20 | A late start must not hold up trading behind the morning liquidity job | 29 Dec: PC off on 28 Dec; the job ran 20+ min (Angel One refusals) and blocked the feed and cycles | done: after 09:00 the stored figures are used if under a week old |
| 21 | Angel One price-history refusals slow every cycle | 29 Dec: refusal pauses on every scan; measure with item 7 | built with item 7: history is now asked only by the background morning-bar thread, never in a scan |
| 22 | Risk's all-clear counted the Supervisor as stuck after 15 min; monitor said "not running" during long cycles | 29 Dec: paper could not resume, /clear would fail; banner wrong | done |
