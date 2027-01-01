# Axon agent roles and responsibilities

> Adopted by the owner on 31 Dec 2026 (pasted in full twice, after the agent review that day). This charter
> overrides the agent duties in `AXON_BASE_SCOPE.md` section 10 where they differ. Build status is kept in
> the "Build status" section at the end; the charter text above it is the owner's and is not edited.

## Summary

Each of Axon's 10 agents gets exactly one kind of authority: it runs things, supplies facts, proposes, approves, judges or advises. No agent both proposes and approves, and no advisory agent can change how Axon trades. Every decision about real money, limits, strategies or LIVE stays with the owner.

Eight places where the 31 Dec setup broke or blurred these rules:

1. Two agents claim the LIVE decision. Supervisor "decides whether a part may go LIVE" and Research "decides whether a part has earned LIVE". The LIVE decision is the owner's alone, based on Research's verdict.
2. Bad data can't stop trading. Data only logs a warning. A failed data check must trigger an automatic halt by Risk.
3. An advisory agent changes sizing. Peer review switches off the 1.5× top-picks size. Only Risk applies sizing, and only after the owner approves the change.
4. No one owns sending the order. Trading proposes, Risk and Compliance approve, but who sends it to Angel One isn't stated.
5. Telegram commands sit with Supervisor. /kill must make Risk halt; Supervisor only carries the message.
6. A failed release gate doesn't stop trading. On 23 Dec the gate failed 46 tests and Safety still said "All clear".
7. Paper doesn't use LIVE's rules. The cost test was switched off on paper, so pass verdicts are measured on different rules.
8. The market-mood label has no user. Analytics makes it, no rule uses it, yet it appears on Home as if it mattered.

## Principles

| # | Rule | What it means in practice |
|---|---|---|
| 1 | One owner per decision | Every decision has one agent (or the owner) that makes it. Others may supply input or be told, never decide too. |
| 2 | Six kinds of authority | Each agent has one: run (Supervisor), supply (Data, Events), propose (Trading), approve (Risk, Compliance), judge (Research), report and advise (Analytics, Learning, Peer review). |
| 3 | Propose, approve and act are split | Trading proposes. Risk and Compliance approve. Trading's order gateway sends only orders carrying both approvals. |
| 4 | Fail closed | Missing approval, a timeout, stale data or a stuck agent means no new buy. Exits and broker-side stops keep working. |
| 5 | Only Risk halts trading | Any agent can raise an alarm. Risk alone turns an alarm into a halt, by written rules, within seconds. |
| 6 | Advisory agents never act | Analytics, Learning and Peer review write reports and proposals. Nothing they write changes trading until the owner approves it and the owning agent applies it. |
| 7 | People own money and rules | The owner alone: go LIVE, retire or promote a strategy, change a limit, add or withdraw money, approve a sizing or rule change. |
| 8 | Paper equals LIVE | Paper runs every rule LIVE would. A rule switched off on paper makes that part's pass verdict invalid. |
| 9 | Code must pass before it trades | A release that fails Supervisor's gate does not start trading. The status turns red. |
| 10 | Everything is logged | Every proposal, approval, block, alarm, halt and decision goes to the message log, with who, when and why. Compliance audits it daily. |

## Who decides what

D decides · V can block it · S supplies input · X carries it out · I is told. Each row has exactly one D.

| Decision | Supervisor | Data | Events | Trading | Risk | Compliance | Research | Analytics | Learning | Peer review | Owner |
|---|---|---|---|---|---|---|---|---|---|---|---|
| When each job runs; market calendar | D | S | S | | | | | | | | I |
| Restart a stuck agent | D | | | | I | | | | | | I |
| Code may run (release gate) | D | | | | I | | S | | | | I |
| Paper runs the same rules as LIVE | D | | | | S | S | S | | | | I |
| Data is fresh and complete | I | D | | | I | | | | | | |
| Event facts are correct and on time | I | | D | | I | | I | | | | |
| Daily stock list and liquidity groups | | D | S | | S | | S | | | | |
| Which event types count as trading signals | | | S | | | | D | | S | | I |
| A signal becomes a proposed order | | S | S | D | | | | S | | | |
| Order size (approve, reduce or block) | | | | S | D | V | | | | | |
| Rule check on each order | | | S | S | I | D | | | | | |
| Send an approved order to Angel One | | | | D | V | V | | | | | |
| Exit an open trade (stop, target, 14:45, event) | | S | S | D | V | | | | | | I |
| Halt new trades (alarm or brake) | S | S | S | S | D | S | | | | | I |
| Resume after a halt | | | | | S | | | | | | D |
| Pass-test verdict for a part | | S | S | | | | D | S | I | I | I |
| Move a strategy to the next stage or retire it | | | | | | | S | | S | S | D |
| Turn LIVE on for a part | S | | | | S | S | S | | | | D |
| Change a risk limit | | | | | X | | S | | S | | D |
| Change sizing or a rule (e.g. 1.5× top picks) | | | | X | X | | S | | S | S | D |
| Which news sources and AI model Events may use | | | S | | | V | S | | | | D |
| Market-mood label (display only) | | S | | | | | | D | | | I |
| Use the mood label in any rule | | | | | | | S | | | | D |
| Official books, P&L and tax figures | | | | S | | | | D | | | I |
| Monthly payout amount | | | | | | | | D | | | I |
| Withdraw a payout; add or withdraw money | | | | | S | | | S | | | D |
| Books match Angel One's contract notes | | | | | | I | | D | | | I |
| Daily broker login and logout | D | | | X | | V | | | | | I |
| Audit of the message log; record keeping | | | | | | D | | | | | I |
| Urgent alerts reach the owner | D | | | | | | | | | | I |
| Morning brief, daily, weekly, monthly reports | | | S | | | | | D | | | I |
| A strategy has stopped working (drift) | | | | | | | S | S | D | | I |
| What Axon bought vs passed over | | S | S | | | | | S | I | D | I |

Two owner commands override the agents: stop everything (/kill or the Stop button) and sell this position now. Risk carries out the stop; Trading sends the sale after the usual Risk and Compliance checks.

## Agent charters

### Supervisor · runs Axon
- **Owns:** when every job runs; the market calendar; agent health and restarts; the release gate; that paper runs LIVE's rules; delivering urgent alerts and Telegram commands.
- **Does:** starts agents at 08:30; checks a heartbeat from each every 60 s; restarts an agent silent for 2 min; runs the release tests before trading starts; schedules broker login (08:50) and logout (23:30); passes /kill, /status, /clear and /resume to the agent that owns them.
- **Inputs:** heartbeats from all agents; exchange calendar and session changes from Data; test results.
- **Outputs:** JOB_START, HEALTH, RELEASE_OK or RELEASE_FAILED, ALARM (agent stuck), alerts to Telegram.
- **Can stop:** its own start of trading: no RELEASE_OK means Trading never starts.
- **Cannot do:** halt or resume trading, approve orders, decide LIVE, change limits.
- **If it fails:** an outside watchdog (a scheduled task on the PC) restarts it within 60 s; agents keep their current jobs; Risk treats missing health checks as an alarm and halts new buys.
- **Health check:** watchdog sees its heartbeat file update every 30 s.

### Data · supplies facts
- **Owns:** whether data is fresh and complete; the daily stock list and liquidity groups (built by Research's written rules); raw prices, bars, pre-open, holidays, F&O ban list, FII/DII.
- **Does:** streams live prices; checks every 5-minute bar for gaps, jumps and staleness; posts DATA_READY by 09:05; flags stocks with stale quotes; adjusts for splits and bonuses; loads exchange holiday and session circulars.
- **Inputs:** Angel One feed, NSE and BSE price and holiday files.
- **Outputs:** prices and bars, DATA_READY, DATA_ALARM with severity and the stocks affected, STOCK_LIST, LIQUIDITY (daily traded value, group, order cap).
- **Can stop:** nothing directly. A DATA_ALARM at severity 2 or 3 makes Risk halt new buys automatically.
- **Cannot do:** decide what data means for trading, propose orders, halt trading.
- **If it fails:** no fresh prices: Risk halts new buys after 60 s; exits run on broker-held stops.
- **Health check:** newest price under 10 s old during market hours; every stock in the list updated in the last cycle.

### Events · supplies facts from news and filings
- **Owns:** whether each event fact is correct and on time: company filings, results, exchange circulars and surveillance actions, block and bulk deals, credit rating changes, index changes, and news from approved sources.
- **Does:** watches the NSE and BSE announcement feeds and approved news sources all day; turns each item into a structured EVENT within 60 s of release (stock, type, numbers, direction, source link, confidence); checks every AI-read figure against the filing itself; groups repeat stories into one event; sends an overnight digest to Analytics at 08:30; flags events on stocks Axon holds at once.
- **Inputs:** exchange announcement feeds, approved news sources, the stock list and open positions (Data, Trading).
- **Outputs:** EVENT, EVENT_DIGEST, EVENT_ALARM (feed late or unreadable).
- **Can stop:** nothing directly. An EVENT on a held stock, such as a surveillance action or a results surprise, reaches Trading's exit rules and Risk's checks; whether it changes anything is decided by those agents' written rules.
- **Cannot do:** decide whether an event is a buy or sell signal (Research does), propose or size orders, trade on an event it couldn't check against the filing, use a source or AI model the owner hasn't approved.
- **If it fails:** Trading carries on without event signals; strategies that need events pause for that cycle; Risk tightens nothing on its own; EVENT_ALARM level 2 if the feed is over 5 minutes behind during market hours.
- **Health check:** newest exchange announcement under 2 minutes old in market hours; each AI-read figure matches the filing; a test announcement every 30 minutes is turned into the right EVENT.

What an EVENT must carry, so other agents can trust it:

| Field | Meaning | Rule |
|---|---|---|
| Stock and type | Which company; one of a fixed list (results, order win, rating change, block deal, surveillance, index change, management change, other) | "Other" is never a trading signal |
| Figures | The numbers in the item, such as revenue, profit, order size, deal price | Each figure is checked against the filing text; unchecked figures are marked "unverified" |
| Direction | Better, worse or neutral against the last period or estimate | Comes from the figures, not the headline's wording |
| Source and time | The exchange filing or the approved source, its link, and the release time | Time is the exchange's own timestamp |
| Confidence | High, medium or low | Only high-confidence events from exchange filings can be signals; news-only events are for information |
| Delay | Seconds from release to EVENT | Over 60 s: still sent, but marked late; strategies decide whether a late event counts |

### Trading · proposes and sends
- **Owns:** turning approved rules into proposed orders; sending orders that carry both approvals; managing exits; the working view of positions during the day.
- **Does:** runs a cycle every 5 minutes; proposes buys with stop, target and reason; places broker-side stop orders after a fill; exits by stop, target, rule or 14:45; sends the owner's Sell now after checks.
- **Inputs:** prices and stock list (Data), approved strategy list (owner decisions), RISK_DECISION, COMPLIANCE_DECISION.
- **Outputs:** ORDER_PROPOSAL, ORDER_SENT, FILL, EXIT, SKIPPED (with the reason).
- **Can stop:** its own proposal (skips a signal whose costs are over 20% of risk).
- **Cannot do:** approve its own orders, change size above what Risk approved, trade a strategy not approved for that book, ignore a halt.
- **If it fails:** no new proposals; open trades are protected by broker-side stops; Supervisor restarts it.
- **Health check:** a cycle finishes within 60 s of its start; every fill has a broker stop within 5 s.

### Risk · approves the money, owns halts
- **Owns:** the money check on every order; final order size; brakes; day halts; the kill switch; turning alarms into halts; the all-clear before a restart.
- **Does:** checks size, cash, daily loss, exposure, sector limit (30%), volume cap (0.25% of daily traded value) and correlation on every proposal within 2 s; applies brakes at −8%, −12%, −15%; halts on DATA_ALARM 2+, agent stuck, release failed, or /kill.
- **Inputs:** ORDER_PROPOSAL, books (Analytics), LIQUIDITY (Data), all ALARMs.
- **Outputs:** RISK_DECISION (approve, reduce with new size, block with reason), HALT, BRAKE, ALL_CLEAR.
- **Can stop:** any buy; all new trading.
- **Cannot do:** propose or send orders, change its own limits, resume trading without the owner.
- **If it fails:** no approvals, so no new buys (fail closed); exits still go out.
- **Health check:** answers every proposal within 2 s; a test proposal every 15 min gets the expected answer.

### Compliance · approves the rules
- **Owns:** the rule check on every order; the regulatory go-live checklist; record keeping; the daily audit of the message log.
- **Does:** checks static IP, Algo ID tag, order rate under 10 a second, family-only accounts, restricted and surveillance lists, market hours, and the daily logout; audits every order's approvals each evening.
- **Inputs:** ORDER_PROPOSAL, broker session state, exchange lists from Data.
- **Outputs:** COMPLIANCE_DECISION (approve or block with rule), AUDIT_REPORT, CHECKLIST status.
- **Can stop:** any order.
- **Cannot do:** money or size decisions, halting the whole system (it raises an alarm instead), calculating tax.
- **If it fails:** no approvals, so no orders (fail closed).
- **Health check:** answers every proposal within 2 s; nightly audit finds every order with both approvals.

### Research · judges the evidence
- **Owns:** backtests; the cost model; the 6 pass rules; the pass-test verdict for each part; the written rules for the stock list; which filing facts count as signals.
- **Does:** after the close, re-runs the pass tests on paper results; refreshes expected figures weekly; tests new ideas in the Lab book; writes an evidence report for every verdict.
- **Inputs:** paper and Lab book results (Analytics), data (Data), measured costs (Analytics).
- **Outputs:** VERDICT (pass, fail, too early, with the 6 values), EVIDENCE_REPORT, EXPECTATIONS.
- **Can stop:** nothing in live trading; a fail verdict keeps a part off LIVE.
- **Cannot do:** move a strategy's stage, turn LIVE on, change live rules.
- **If it fails:** no new verdicts; trading carries on unchanged.
- **Health check:** a verdict for every part by 17:00 each trading day.

### Analytics · keeps the books, reports
- **Owns:** official books (P&L, positions, costs, tax), reconciled with Angel One's contract notes; the monthly payout amount; the market-mood label (display only); the Nifty comparison; all scheduled reports.
- **Does:** 08:45 morning brief; hourly P&L; cash check; 15:35 daily report; contract-note matching each evening; weekly report Friday; month-end income and payout on the 1st.
- **Inputs:** FILLs (Trading), contract notes (Angel One), prices (Data).
- **Outputs:** BOOKS, REPORT, PAYOUT_FIGURE, RECON (matched, fixed, mismatch), MOOD.
- **Can stop:** nothing; a RECON mismatch is an alarm to Risk.
- **Cannot do:** change trading, pay out money, explain why results changed (Learning does that).
- **If it fails:** trading carries on; Risk uses Trading's working positions until books return; payout waits.
- **Health check:** books updated within 5 min of each fill; daily report by 15:45.

### Learning · advises on change
- **Owns:** spotting strategies that stop working; weekly reviews; reviews after a losing week or a brake; improvement proposals; the strategy register (stages as the owner decides them).
- **Does:** compares paper with Research's expectations every night; runs the nightly learner; turns Research verdicts and Peer review findings into proposals for the owner.
- **Inputs:** BOOKS (Analytics), VERDICT and EXPECTATIONS (Research), FINDINGS (Peer review).
- **Outputs:** PROPOSAL (to the owner's approvals), REVIEW, register updates after the owner's DECISION.
- **Can stop:** nothing.
- **Cannot do:** change any rule, size or stage; run backtests (Research does).
- **If it fails:** no proposals; trading carries on unchanged.
- **Health check:** weekly review written by Saturday 10:00.

### Peer review · independent check
- **Owns:** the after-close comparison of what Axon bought against what it passed over; the market review (every NSE and BSE share and what went with each big move, owner 1 Jan 2027); the pattern checks across days; the AI reviewer's notes.
- **Does:** after 15:35, scores the stocks bought against the best signals skipped; in the evening, once the exchanges' files are out, tags every share's move with what went with it (news, deal, results, sector, market, heavy trading, timing and the rise left after 09:55) and counts which drivers were followed by more rise after 09:55; flags patterns over 20 days; sends findings to Learning.
- **Inputs:** trades and skipped signals (Trading), books (Analytics).
- **Outputs:** FINDINGS only.
- **Can stop:** nothing.
- **Cannot do:** switch sizing (such as the 1.5× top picks) on or off, or change any rule. Its findings reach trading only through Learning → the owner's approval → Risk.
- **If it fails:** nothing changes in trading.
- **Health check:** findings written by 18:00.

### Owner · owns money and rules
- **Owns:** turning LIVE on; moving or retiring a strategy; changing a limit, size or rule; adding or withdrawing money; resuming after a halt; the owner's own stop and Sell now.
- **How:** in Approvals, with a PIN; or by Telegram for /kill and /status.
- **Never needed for:** running the day, approving each order, routine exits.

## Life of an order

An order passes six gates. Any gate that says no, or doesn't answer in time, ends that order with no buy; the reason is logged and shows under "Why Axon didn't trade".

1. **Data marks the prices good.** Every price in the cycle is under 10 s old and the bar passed its checks. Otherwise the stock is left out of this cycle. Strategies that trade on news also need a checked, high-confidence EVENT from Events.
2. **Trading proposes.** A rule fires on an approved strategy; Trading writes an ORDER_PROPOSAL with stock, part, side, size, stop, target, reason and estimated costs. If costs are over 20% of the planned risk, Trading skips it here.
3. **Risk checks the money (2 s).** Cash, daily loss, brakes, exposure, sector limit, volume cap and correlation. Risk approves, cuts the size, or blocks. No answer in 2 s = blocked.
4. **Compliance checks the rules (2 s).** Static IP, Algo ID, order rate, account, restricted and surveillance lists, market hours. No answer in 2 s = blocked.
5. **Trading sends it.** Only an order with both approvals, at Risk's size, within 5 s of the last approval. Older approvals expire and the order goes back to step 3.
6. **Fill, protection and books.** On the fill Trading places a broker-side stop within 5 s; if that fails, Trading sells the position and raises an alarm. Analytics books the trade within 5 minutes.

Exits run the same path in reverse with one exception: Risk can't block a sale that reduces risk, and Compliance blocks one only for a rule breach (for example, outside market hours).

## A trading day

| Time | Job | Owner | Must be done by | If late |
|---|---|---|---|---|
| 08:30 | Start agents; run the release gate | Supervisor | 08:45 | No trading today; red status; alert to the owner |
| 08:30 | Overnight digest of filings and news, including results released after yesterday's close | Events | 08:40 | Brief goes out without it; event strategies wait for the first live EVENT |
| 08:45 | Morning brief to Telegram | Analytics | 08:55 | Brief skipped; trading unaffected |
| 08:50 | Broker login | Trading (scheduled by Supervisor, checked by Compliance) | 09:00 | No orders until login works |
| 09:00 | Read pre-open prices; build the stock list | Data | 09:05 | Risk holds all buys |
| 09:05 | DATA_READY | Data | 09:10 | Risk holds all buys |
| 09:15 | Market opens; 5-minute cycles start | Trading | every 5 min | Missed cycle logged; two in a row = alarm |
| 09:00–15:30 | Watch exchange filings and approved news; send each EVENT within 60 s | Events | Continuous | Feed over 5 min behind: level 2 alarm, event strategies pause |
| 10:00 | Long-term decision: invest, hold or rebalance | Trading (rules), Risk (money), Compliance | 10:30 | Skipped to the next trading day |
| 14:45 | Sell everything intraday | Trading | 14:50 | Risk sends the sells itself and raises an alarm |
| 15:15 | Last swing entries | Trading | 15:15 | No swing entries after 15:15 |
| 15:30 | Market closes | | | |
| 15:35 | Daily report | Analytics | 15:45 | Alarm; report sent when ready |
| 15:35 | Bought-vs-passed review starts | Peer review | 18:00 | Findings wait a day |
| After the evening jobs (about 19:00) | Market review: every NSE and BSE share | Peer review | 22:00 | Skipped that day; noted in the log |
| 16:00 | Pass-test verdicts for each part | Research | 17:00 | Previous verdict stands |
| 19:00 | Match books with contract notes | Analytics | 21:00 | Alarm; next morning's buys held until matched |
| 20:00 | Audit of the day's message log | Compliance | 21:00 | Alarm to the owner |
| 22:00 | Nightly learner and drift check | Learning | 06:00 | Nothing changes in trading |
| 23:30 | Broker logout | Trading (checked by Compliance) | 23:45 | Alarm; required daily by SEBI's retail algo rules |
| Fri 16:30 | Weekly report and review | Analytics, Learning | Sat 10:00 | Sent late |
| 1st, 09:00 | Month-end income and payout figure | Analytics | 1st, 12:00 | Payout waits |

## Alarms, halts and restarts

Any agent can raise an alarm; Risk turns alarms into halts by this table, with no judgement involved. Restarting after a halt always needs the owner's confirmation.

| Level | Meaning | Examples | What Risk does | Who can lift it |
|---|---|---|---|---|
| 1 · Note | Worth knowing, no danger | One stock's quote failed once; report late | Nothing; logged and shown in Alerts | Clears itself |
| 2 · Hold | Some data or a job can't be trusted | Prices over 60 s old for any stock in the list; two missed cycles; agent stuck 2 min; contract-note mismatch; event feed over 5 minutes behind | Stops new buys in the affected part; exits continue | Risk's all-clear (10 min with no new alarm, data fresh, all agents running), then the owner confirms |
| 3 · Halt | The system itself can't be trusted | Release gate failed; Risk or Compliance not answering; broker stop not placed; DATA_READY missing at 09:10 | Stops all new buys in every part; alert to the owner at any hour | Same as level 2, plus the cause fixed and the release gate re-run |
| Brake | Losses reached a set level | Book −8%, −12%, −15% from peak; intraday daily stop | Applies that brake's rule | Lifts itself by its written rule (for example, back within 5% of the peak) |
| Owner's stop | The owner pressed Stop or sent /kill | | Stops all new buys at once | Only the owner, with /resume or Resume with PIN |

Every halt keeps: open trades keep their broker-side stops and exits; intraday still sells by 14:45; long-term holdings are never sold by a halt. Supervisor restarts agents (software); only the owner restarts trading.

## When an agent fails

| Agent down | What stops | What keeps working | Fallback | Alarm level |
|---|---|---|---|---|
| Supervisor | Scheduling, restarts, alerts | Agents finish current jobs | Outside watchdog restarts it in 60 s; Risk halts new buys if health checks stop | 3 |
| Data | Fresh prices | Broker-side stops | Risk stops new buys after 60 s of stale prices | 2, then 3 at 09:10 if no DATA_READY |
| Events | Event facts and event-driven signals | All price-based trading; broker-side stops | Event strategies pause; Supervisor restarts it | 2 if over 5 minutes behind in market hours |
| Trading | New proposals, exits by rule | Broker-side stops; Risk's 14:45 sells | Supervisor restarts it; Risk sends 14:45 sells itself | 2 |
| Risk | All approvals | Broker-side stops | No buys at all (fail closed) | 3 |
| Compliance | All approvals | Broker-side stops | No orders at all (fail closed) | 3 |
| Research | New verdicts | All trading | Previous verdict stands | 1 |
| Analytics | Books, reports, payout | All trading | Risk uses Trading's working positions; payout waits | 2 if books are over 1 hour behind |
| Learning | Proposals, reviews | All trading | Nothing changes | 1 |
| Peer review | Findings | All trading | Nothing changes | 1 |

Two agents down at once, or the PC losing power or internet, counts as level 3. Broker-side stops are the last line of defence, so Trading must place one within 5 s of every fill.

## Messages between agents

Agents talk only through the message log. Every message carries: id, time, sender, book (paper, lab or LIVE), and the id of the message it answers.

| Message | From | To | Must also carry | Answer due |
|---|---|---|---|---|
| HEARTBEAT | Every agent | Supervisor | Status, current job | Every 60 s |
| RELEASE_OK / RELEASE_FAILED | Supervisor | All, owner | Code version, tests passed and failed, paper-equals-LIVE check | Before 08:45 |
| DATA_READY | Data | Trading, Risk | Stocks loaded, stale stocks | By 09:05 |
| LIQUIDITY | Data | Trading, Risk | Daily traded value, group, order cap per stock | By 09:05 |
| ORDER_PROPOSAL | Trading | Risk, Compliance | Stock, part, side, size, stop, target, reason, estimated costs, strategy | n/a |
| RISK_DECISION | Risk | Trading | Approve, reduce (new size) or block, with reason | 2 s |
| COMPLIANCE_DECISION | Compliance | Trading | Approve or block, with the rule | 2 s |
| ORDER_SENT / FILL | Trading | Analytics, Risk | Broker order id, Algo ID, price, quantity, broker stop id | On fill |
| SKIPPED | Trading | Analytics, Peer review | Signal and the reason it wasn't traded | On skip |
| ALARM | Any agent | Risk, Supervisor | Level 1–3, cause, part and stocks affected | Risk acts within 5 s |
| HALT / BRAKE / ALL_CLEAR | Risk | All, owner | Scope, cause, what lifts it | n/a |
| VERDICT | Research | Learning, owner | Part, the 6 rule values, pass, fail or too early | By 17:00 |
| FINDINGS | Peer review | Learning | Pattern, evidence, days covered | By 18:00 |
| PROPOSAL | Learning | Owner (Approvals) | What changes, why, expected effect, who would apply it | n/a |
| DECISION | Owner | Owner named in the proposal, Learning | Approve or reject, PIN-confirmed | n/a |
| BOOKS / RECON / REPORT / PAYOUT_FIGURE | Analytics | Risk, owner | Figures and their period | See the day's schedule |
| EVENT | Events | Trading, Risk, Research, Peer review | Stock, type, figures (checked or unverified), direction, source link, exchange time, confidence, delay | Within 60 s of release |
| EVENT_DIGEST | Events | Analytics | Overnight events by stock, with the held stocks first | By 08:40 |

## Conflicts in the 31 Dec setup and the fixes

| # | Agent | 31 Dec | Problem | Fix |
|---|---|---|---|---|
| 1 | Supervisor | "Decides whether a part may go LIVE" | Overlaps Research's verdict and the owner's decision | Supervisor owns only the code release gate and the setup checklist status. Research gives the verdict; the owner decides LIVE |
| 2 | Research | "Decides whether a part has earned LIVE" | A verdict is evidence, not the decision | Research decides the verdict (pass, fail, too early). Moving to LIVE is the owner's |
| 3 | Data | "Can't stop trading on bad data; only logs a warning" | Stale prices (5 skipped cycles on 23 Dec) never halted anything | Data raises DATA_ALARM with a level; Risk halts by the alarm table |
| 4 | Peer review | "Drives the 1.5× top picks switching off" | An advisory agent changes sizing | Remove the switch. Findings go to Learning → owner approval → Risk applies the sizing |
| 5 | Trading | "Proposes every order" | Nobody is named as sending it | Trading's order gateway sends only orders carrying both approvals, within 5 s |
| 6 | Trading | "Logout" | A SEBI requirement with no checker | Supervisor schedules it, Trading does it, Compliance confirms it in the nightly audit |
| 7 | Supervisor | "Telegram commands" | /kill looked like Supervisor's power | Supervisor only carries messages. /kill goes to Risk, /resume to the owner via Risk's all-clear |
| 8 | Supervisor | "The LIVE release gate" | On 23 Dec the gate failed 46 tests and Safety still said "All clear" | A failed gate is a level 3 alarm: no trading starts, status red, alert to the owner |
| 9 | Analytics | "Market-mood label isn't used by any rule" | Shown on Home as if it drives decisions | Display only, labelled "for information". A rule may use it only after Research tests it and the owner approves |
| 10 | Risk | "Approves, reduces or blocks every buy" | Exits and paper parity aren't covered | Risk also checks that no exit raises risk. Supervisor's release gate checks that paper runs LIVE's rules |
| 11 | Learning | "Advisory only" | Correct, but the strategy register has no owner | Learning keeps the register, writing only what the owner decides |
| 12 | Compliance | Rule check and audit | Correct | No change; add the logout check from row 6 |

## Owner decisions (first option taken in each)

1. Keep Peer review as its own agent: yes.
2. Remove Peer review's 1.5× top-picks switch now: yes; the switch moves to Risk, behind the owner's approval.
3. Bad data halts automatically, by the alarm table: yes.
4. The market-mood label stays display only until Research shows a rule earns more with it.
5. Telegram: /kill at once; /resume only after Risk's all-clear and a confirmation; /clear never lifts a loss stop or a brake.
6. Events' sources and AI model: exchange filings (NSE, BSE) are the only sources that can become signals; one or two licensed news sources for information only; one AI model, with every figure it reads checked against the filing text.

## Daily goal: 0.5% to 20%

The goal is an average of at least 0.5% of capital a day after all costs, with a ceiling of 20% on any one day, met when the rolling 20-day average is 0.5% or more.

**The root equation:** day's result = trades a day × share of capital per trade × leverage × net edge per trade. Net edge per trade is the root; the other three only multiply it. The first job is to make the edge positive, not to trade more.

**The one rule above all others:** no agent may trade more, trade bigger or loosen a rule because the day's goal hasn't been reached.

| Agent | Term | Goal job | Reports daily | Never does for the goal |
|---|---|---|---|---|
| Research | Net edge | Finds and proves strategies with a net edge of at least +0.25% a trade without leverage; tests the stronger ideas first (company filings read with AI, forced flows such as index changes and the F&O ban list, the overnight gap, fading hype, mid-cap capacity); retires anything below 0 | Best tested edge per part, after costs | Passes a strategy on fewer than 60 trades |
| Data | Net edge | Supplies the inputs those edges need: pre-open prices, ban lists, liquidity | Data freshness and gaps | Fills missing data with guesses |
| Events | Net edge | Delivers checked event facts within 60 s: results surprises, order wins, block deals, index changes, surveillance actions; the raw material for Research's strongest ideas | Events sent, median delay, share checked against the filing | Sends an unchecked figure or a news-only story as a signal |
| Trading | Trades a day | Only A-grade signals (expected net at least 3× the round-trip cost); concentrates on 09:20–11:00; aims for 1–3 trades a day | Trades taken, A-grade share, skipped with reasons | Adds trades late in the day to reach the goal |
| Risk | Share of capital, leverage | Sizes each trade by its proven edge (a quarter of the Kelly size); applies the leverage ladder; holds the daily stop and the day's ceiling | Capital used, leverage, distance to daily stop | Raises size after a loss or to catch up |
| Compliance | All | Checks leverage stays within the broker's intraday margin and SEBI's algo rules | Orders blocked and why | Waives a rule on a good day |
| Analytics | Scorecard | Tracks the goal: today, rolling 20-day average, share of days at 0.5% or more, cost drag | Rolling 20-day average vs 0.5% | Hides losing days or reports before costs |
| Learning | Net edge | Finds the trades that drag the average down and proposes removing them; weekly gap review | Biggest drag on the average | Changes a rule without the owner's approval |
| Peer review | Net edge | Compares what Axon bought with the best signals it passed over; flags missed A-grade signals | Best missed signal and why | Switches sizing on or off |
| Supervisor | All | Keeps the day on time, so the best window isn't lost to a slow start | Jobs late | Starts trading on failed code |
| Owner | Leverage, goal | Approves each step up the ladder; reviews the scorecard monthly | | |

**The day, by result so far:**

| Day so far | What Axon does | Owner |
|---|---|---|
| Before 09:15 | Only strategies with a proven positive edge run. Daily stop −1% of capital; each trade risks at most 0.5% | Research, Risk |
| 09:20–11:00 | Main window. At most 3 new trades, A-grade only | Trading |
| Up 0.5% (goal reached) | Protect mode: new trades at half size; if the day falls back to +0.25%, no more new trades | Risk |
| Up 20% (ceiling) | No new trades; open trades keep their stops and exits | Risk |
| Down 1% (daily stop) | No new trades for the day | Risk |
| Two losing days in a row | Next day at half size | Risk |
| Book −8%, −12%, −15% from peak | Existing brakes apply; leverage drops to 1× | Risk |
| 14:45 | Every intraday trade sold | Trading |

**The leverage ladder** (Risk steps down by itself; only the owner steps up; each step tried on paper first, then LIVE with ₹2,000):

| Step | Leverage | To get here | Drops back when |
|---|---|---|---|
| 0 | 1× | Start, on paper and when LIVE begins | Never lower |
| 1 | 2× | 60 trades at 1× with net +0.25% a trade or better, profit factor above 1.3, worst drop under 10%, 20-day average of 0.25% a day or more | Any brake, or the 20-day average turns negative |
| 2 | 3× | 60 more trades at 2× that match step 1, worst drop under 12% | Same |
| 3 | Up to 5× | 60 more trades at 3× that match, worst drop under 15%; never above Angel One's intraday margin limit | Same |

**Goal scorecard** (Analytics, every evening): rolling 20-day average (goal 0.5% a day), days at 0.5% or more (6 in 10), net edge per intraday trade (+0.25%), trades a day (1–3, A-grade only), costs as a share of gross profit (under 30%), worst drop from peak (under 10% at 1×).

**Checkpoints:** after 20 trading days, if the net edge per trade is still below zero, the cause is the strategies, not effort, and Research's stronger ideas come first. After 60 trading days at 1×, if the 20-day average hasn't reached 0.25% a day, leverage stays at 1× and the goal is reviewed with real numbers. If the book reaches −15% from its peak, swing and intraday close and the goal is reviewed before trading resumes.

## Build status

Kept up to date as the charter is built (newest first).

- 31 Dec 2026 (night), owner's revised charter: a 10th agent, **Events** (`events_agent.py`), built.
  - Polls NSE's corporate announcements every 2 minutes in market hours on its own thread; each new filing
    for a followed stock (the intraday, swing and core lists, and every stock held) becomes an EVENT on the
    board with the charter's fields. Types are the charter's fixed list ("orders passed" by a court or
    regulator is "other", not an order win).
  - 08:30 EVENT_DIGEST: filings since the last close, held stocks first, in the 08:45 brief.
  - Owns surveillance actions: the 08:40 NSE ASM/GSM/ESM download moved from Data to Events, and stocks
    that join the lists become EVENTs.
  - A typed filing (results, order win, rating, management change, surveillance) on a stock Axon holds
    reaches the owner at once, for information; routine "other" filings stay on the board. Nothing changes trading:
    which event types are signals is Research's decision and none is tested.
  - Owner decision 6, first option: exchange filings only. Figures come from the announcement text and are
    marked unverified (the attached PDF is not read); direction is "not read". No news source or AI model
    until the owner approves one.
  - Feed over 5 minutes behind in market hours: level 1, not 2, while no strategy uses events (a level 2
    would stop price-based trading, which the charter says an Events failure must not do). It becomes
    level 2 for event-driven strategies when the first one is approved.
  - Bulk and block deals (built 31 Dec 2026, late evening): NSE's large-deals page every 15 minutes in market
    hours and at the 08:30 digest (the evening's bulk deals). Deals on followed stocks become EVENTs of type
    "block deal", with buyer or seller, shares, price and Rs crore from the exchange's own data (checked).
  - Not built yet: BSE announcements; an index-change feed; reading the filing PDF
    and checking figures with an AI model (needs the owner's model choice); grouping repeat stories; the
    30-minute test announcement (NSE has no test feed).

- 31 Dec 2026, owner's decision: the daily playbook is OFF ("turn off the playbook so paper intraday
  trades"), in both books, so paper still equals LIVE. Intraday runs its own rules again: 09:30-13:00, no
  daily trade limit, 0.25% risk, the 1% intraday loss stop, and the 5% profit lock. AXON_PLAYBOOK=true
  turns the playbook back on.
- 31 Dec 2026, owner's decision: intraday first, then swing, then long term. The paper split stays 20/30/50
  (core/swing/intraday), and Research works on an intraday edge first. Until Research proves an intraday
  edge, the A-grade rule keeps paper intraday from new trades; the lab book keeps testing every signal.
- 31 Dec 2026 (evening): built and tested; in force from the 1 Jan 2027 start.
  - Alarm levels 1-3 (`agents.py`). Level 2 holds the part named, or swing + intraday; level 3 stops every
    part, the core's buys included. Lifting a level 3 needs a passing release gate, Risk's all-clear and the
    owner's CLEAR. `/clear` never lifts a loss stop, the daily stop or a brake. `/kill` goes to Risk first.
  - Data alarms (`data_alarms.py`): stale daily store at 08:45 (2, swing; names a stranded `.new` file),
    no "data ready" by 09:10 (3), newest live price over 60 s old (2), bars still loading at 10:00 (1),
    price delay p99 over 5 s or over 1% of prices later than 5 s (1), bar audit over 0.1% (1). Each once a day.
  - Release gate before trading (08:30; about 3 minutes when the code changed). A failure is level 3. A
    failure after the close is level 3 too.
  - Paper equals LIVE (`paper_equals_live`, default on): money limits act in paper, no cost-test waiver, no
    tier B, no paper alarm auto-clear, no paper-only 1.5x top picks. The VWAP exit with no target is now the
    rule in every book. A parity check (`parity.py`) runs each morning; any difference is level 2. The lab
    stays broad.
  - Owner exception (1 Jan 2027, "allow tier B stocks in paper intraday again"): paper intraday also trades
    tier B stocks (at least Rs 5 crore a day, not under surveillance); LIVE still needs tier A
    (`paper_tier_b`, AXON_PAPER_TIER_B, default on). The parity check posts it each morning as a note, not
    a level 2 alarm. Paper intraday's pass verdict therefore covers a wider list than LIVE would trade.
  - Peer review no longer switches the 1.5x size; 1.5x is a pending PROPOSAL.
  - Proposals and decisions on the board (`proposals.py`): `/proposals`, `/approve <id> <PIN>`, `/reject <id>`.
    The PIN hash goes in `.env` as AXON_APPROVAL_PIN_HASH (`python -m axon hash-pin`); approvals are
    refused while it is unset. Past decisions are seeded as DECISIONs. The monitor's Agents page shows both.
  - Analytics in the daily report (`analytics_why.py`): a why section (by entry hour, the busiest cycle and
    a flag over 50% of the loss, exits, top picks against the rest), before/after for each rule change
    (inconclusive under 20 days, then a FINDING) and the 0.5% goal scorecard. The mood label is marked
    "for information".
  - Phase 2: Risk and Compliance answer within 2 s. An approval older than 5 s is checked again. One missed
    answer blocks that buy and raises level 1; the third in a day raises level 2. The nightly audit checks
    the previous day's broker logout.
  - Daily playbook (`Playbook`, paper and LIVE; not the lab or backtests): A-grade only (Research's tested
    edge x trade value at least 3x the round-trip cost). Quarter-Kelly is zero for an edge at or below 0.
    Intraday entries 09:20-11:00, at most 3 a day. Risk per trade at most 0.5% of capital. Daily stop -1% of
    capital (swing + intraday). Protect mode at +0.5% (half size; stop at +0.25%). The 20% ceiling replaces
    the 5% profit lock. Half size after two losing days. Leverage stays 1x.
  - Health and limits (built 31 Dec 2026, late evening):
    - Stuck limits by job. Risk and Compliance get 2 minutes. Trading gets one cycle (5 min), because its
      cycle took up to 136 s on 30-31 Dec. The other agents get 15 minutes. Stuck is level 2; two or more
      agents down or stuck at once is level 3.
    - Two missed cycles in a row is level 2. Missed means Trading was still busy, or the scheduler was
      held past a slot.
    - Risk's test proposal every 15 minutes (09:20-15:30). A buy far too big must not be approved, and a
      zero-share order must be blocked by Compliance, each within 2 s. Two failures in a row is level 3.
      The test waits while Trading, Risk or Compliance is busy, so it never queues behind real orders.
    - 14:50 backup sells. Any intraday trade still open in paper or LIVE is sold by Risk, on its latest
      live price, with a level 2 alarm. The backup waits while Trading is busy (it may still be selling).
    - Sector limit. After a buy, one sector holds at most 30% of the part's allocation (swing and
      intraday); Risk cuts the order or blocks it. Stocks with no sector (27% of the intraday list) and
      ETFs are not grouped. The 72-stock list's sector names ("Financials") differ from NSE's
      ("Financial Services"), so those two count apart.
  - Not built (before LIVE): broker-side stops within 5 s of every fill; contract-note matching; a
    correlation limit (the sector limit covers the main case; a correlation threshold is the owner's call);
    the leverage ladder beyond 1x.
- 31 Dec 2026: charter adopted. Build planned in phases; see the session notes and `docs/BACKLOG.md`.
