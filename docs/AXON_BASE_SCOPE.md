# Axon Base Scope and Strategy (v1)

6 Dec 2026 · @Shiva

> **Status note (added 22 Dec 2026; the document below is unchanged except section 10, which now includes the ninth agent, Peer review).** Where the running system differs from this version:
>
> - **Capital split.** The code's default is **70/20/10** (core/swing/intraday), adopted on 15 Dec 2026 after the allocation backtest; 40/20/40 was rejected by that test (`docs/research/2026-12-15-what-past-data-teaches.md`). Since 17 Dec the **paper book** runs a test override of **0/100/100** (no core; intraday by day, swing from 15:15), set in `.env` as `AXON_CAPITAL_SPLIT`.
> - **Intraday.** None of the strategies in section 5 passed (opening breakout, VWAP momentum and bounce, sector leader, last hour, results-day drift, shorts, morning move; see `docs/research/`). Intraday trades **only in paper**, on the top 1,000 NSE+BSE stocks, as a one-month test to about 21 Jan 2027. LIVE stays blocked by the gates.
> - **Data.** 5-minute history for 2020-2026 and results dates for 2020-2026 are now in place (section 6 describes the position on 6 Dec).
> - **Section 10, the eight agents.** Built (22 Dec 2026, `src/axon/agents.py`) as separate agents, plus a ninth, **Peer review** (22 Dec 2026), which took the 15:35 peer review over from Learning and adds a pattern check across days (`src/axon/peer_aggregate.py`, step 3 of the peer-review scope: the day is the unit, earlier days explore and later days must confirm, nothing is judged before 20 days; findings go to Learning as advice only). The agents are threads inside one program, because Angel One allows one login session and both the feed and the orders need it. Each agent has its own work queue and heartbeat, and the Supervisor (the scheduler) hands each job to the agent that owns it, restarts a stopped agent and alarms on one stuck more than 15 minutes. Every job, result, order proposal, verdict and alarm goes on a message board (the `messages` table). Each order goes Trading → Risk (approve, reduce or block) → Compliance (approve or block) → broker; a sell is never blocked by money limits, and if Risk or Compliance does not answer within 15 seconds a buy is blocked and a sell goes ahead with an alarm. Compliance audits every filled order after the close. The monitor's Agents page shows who is doing what. The remaining duties of section 10 were added the same day: the Supervisor runs the test suite after the close whenever the code has changed, and LIVE orders are blocked until the running code has a passing run (`src/axon/release_gate.py`); Data collects NSE's FII/DII figures and the day's filings with their plain facts (type, amounts, dates) for Research (`src/axon/nse_feeds.py`, saved in `data/`); Research runs a weekly backtest of each paper strategy over its recent months as the expectation for Learning (`src/axon/expectations.py`); any warning or halt alarm halts new entries in every active book for the day, and `/clear` on Telegram lifts it only after Risk's all-clear (agents alive, no alarm for 10 minutes) and the owner's CLEAR reply, never a loss stop, profit lock or brake; Compliance blocks LIVE orders from an account not on the family list (`AXON_FAMILY_CLIENT_IDS`) and keeps every day's orders, trades, brakes, message board and run log in `records/` for five years; Analytics reconciles LIVE fills with Angel One's trade book and writes a weekly report (`src/axon/reconcile.py`); Learning keeps the strategy register (stages change only by the owner, `python -m axon strategy`) and writes a review after any losing week or brake, with proposals for the owner's decision (`src/axon/learning_review.py`); Peer review can add an advisory AI review of its across-days report (`src/axon/ai_reviewer.py`, off unless `AXON_AI_REVIEWER=true`). Differences from section 10 that remain: the halt lasts for the rest of the day unless lifted with /clear, a missing Algo ID is noted rather than blocked (below SEBI's order-rate threshold the broker tags orders), Data does not yet check filings or flows for errors beyond a failed download, and backtests skip the Risk and Compliance agents (they measure the strategy, not the operations).
> - **Unchanged and enforced in code:** the safety rules in section 3 (brakes at 8%, 12% and 15%; intraday stopped for the day at a 1% loss; crash buying at 20% and 30% below the Nifty peak) and the income rule in section 4 (half of a month's real profit, none in a losing month or more than 5% below the peak).

## 1. What Axon is

Axon is a computer program that invests and trades on the Indian stock market (NSE) through an Angel One account. It follows written rules instead of feelings, keeps strict safety limits, and records every rupee it earns and spends. Its job is to grow money steadily over years, pay out some income along the way, and never lose so much in a bad year that you want to switch it off.

The short version: the money is split 30% long-term investing, 30% swing trading for income and 40% day trading; the day-trading share waits in a safe liquid fund until a strategy proves itself on paper. Nothing gets real money until it has proved itself.

## 2. The big idea: three money buckets

Every rupee in Axon sits in one of three buckets, each with one job and its own rules.

| Bucket | Share | Job | How it works, simply |
|---|---|---|---|
| Core | 30% | Grow money over years | Low-cost index funds (Nifty 50) plus gold and debt funds; adds carefully chosen quality companies as money grows; buys more when markets crash |
| Swing | 30% | Earn income | Buys strong large and mid-sized companies when they dip in an up-trend; holds days to a few weeks; every trade has a pre-set exit |
| Intraday | 40% | Test day-trading ideas | Buys and sells within the same day; runs on paper until a strategy proves it beats its charges |

Inside the core: about 70% shares, 15% gold, 15% debt. Gold and debt soften the blow when share prices fall.

Changed on 6 December 2026: the split moved from 60/30/10 to 30/30/40 (long term / swing / intraday) by Shiva's choice. Because intraday is not yet proven, its 40% is switched on in steps:

| Stage | Intraday money actually trading | Gate to the next stage |
|---|---|---|
| Now | 0% (the 40% sits in a liquid fund) | A strategy passes the test in section 5 |
| Step 1 | 10% of total money | 60 paper trades, then 3 months live with profit after charges |
| Step 2 | 20% | 3 more months live, results within the backtest's range |
| Step 3 | 40% | Full allocation; the portfolio brakes in section 3 still apply |

If intraday fails at any step, the unused share moves back to the core.

## 3. Safety rules that never change

**Before any money goes in**

- Keep 6 months of living expenses as an emergency fund, outside Axon.
- Never put in money you will need within 3 years.
- Add new savings automatically every payday; at small amounts, saving more matters far more than trading cleverly.

**While Axon is running**

| If the whole portfolio falls this much from its best level | Axon does this |
|---|---|
| 8% | Takes half the usual risk on each new swing and intraday trade |
| 12% | Stops opening new swing and intraday trades |
| 15% | Closes all swing and intraday trades and waits for your review |
| Intraday loses 1% of total money in a day | Stops day trading for the rest of that day |

The core is never forced to sell by these brakes. In a crash it does the opposite: when the Nifty 50 is 20% below its peak, it moves a third of its debt money into shares, and another third at 30% below.

## 4. How income is paid out

Income comes only from real trading profit, so it arrives in lumps and some months pay nothing.

- At each month end, Axon adds up the real profit from the swing and intraday buckets.
- Half is paid out to you; the other half goes back into the core.
- No payout in a losing month, or when the portfolio is more than 5% below its best level.

## 5. What we are testing right now: day trading

The one question: does any day-trading strategy make more money than it pays in charges, on real Indian market data? If yes, it moves to paper trading. If no, day trading stays off and its 40% stays in the liquid fund and core.

Why charges matter: on a ₹10,000 trade, charges are about ₹27; with slippage the total cost is about 0.35% per trade, so a strategy must earn more than that just to break even. On a ₹1 lakh trade, charges fall to about 0.08% because brokerage is capped at ₹20 per order.

**The four strategies tested first**

| Strategy | What it does, in plain words |
|---|---|
| Opening breakout (buy) | Picks the stock with unusually heavy trading in the first 5 minutes that moved up; buys above that first 5-minute high; exits below its low or at 2:45 PM; one trade a day |
| Opening breakout (sell first) | The mirror image for falling stocks, used only on days the market is in a downtrend |
| VWAP momentum | Axon's current rule: buys a stock that keeps trading above its average price for the day, with a fixed stop and target |
| VWAP bounce | On choppy days, buys a strong stock that has dropped well below its day's average price, expecting it to bounce back |

Three more ideas wait for data being collected: the leading stock in the strongest sector, stocks with news and a big opening gap, and the price reaction after quarterly results.

Calendar check (added 6 December 2026): test whether returns differ by weekday (Monday to Friday) and around option-expiry days, using the Nifty 50 as the market index. Since September 2025 Nifty weekly options expire on Tuesday and Sensex options on Thursday, so only data from that date reflects today's expiry pattern. A weekday pattern is used only as a filter on the strategies above, never as a strategy on its own.

**What counts as a pass** (all must hold, on data never used for tuning)

- [ ] At least 0.30% profit per trade after all charges on ₹10,000 trades
- [ ] At least 60 test trades, so the result is not luck
- [ ] Winning trades earn at least 1.3 times what losing trades lose
- [ ] Still works with the slippage cost doubled
- [ ] No single month provides most of the profit

A strategy that passes then runs on paper for another 60 trades with live prices before any real money.

## 6. Data: what we have and what is missing

| Data | Status | Plain meaning |
|---|---|---|
| 5-minute price history | Free for the last 12 months (Fyers) | Enough for a first test, but covers only one sideways market; a full test needs paid history back to 2017 |
| Quarterly results dates | Being downloaded from NSE by hand | Needed for the after-results strategy; integrated filings (March 2025 onward) done, older years one click each |
| Pre-open prices (9:00–9:15 AM) | To be collected daily from Angel One | Shows which stocks will open with a big jump; must be saved each morning |
| Company announcements | Not available automatically | NSE blocks automated downloads; needs a paid feed or manual export |
| Market closing changes | Known and handled | Since 3 August 2026 many stocks stop normal trading at 3:15 PM for a closing auction; timing changes again from 7 December 2026; Axon exits day trades by 2:45 PM |

## 7. What happens next

1. Finish downloading the NSE results files (one click per year) and the BSE files.
2. Build and check the morning pre-open data collector on Angel One.
3. Run all four strategies on 12 months of real 5-minute data and score them.
4. If one passes: 60 paper trades. If none pass: day trading stays off.
5. In parallel: keep the core and swing buckets on track, and fix the safety and code issues from the original Axon review before anything goes live.

## 8. What Axon will not do

- Trade futures and options for profit; SEBI found about 9 in 10 individual F&O traders lost money in 2025–26.
- Chase penny stocks, Telegram or WhatsApp tips, or stocks stuck at their daily price limit.
- Trade for anyone outside your immediate family, or share its signals; that would need SEBI registration.
- Go live without passing the safety tests, the SEBI static-IP rules and the go-live checklist.

## 9. Open decisions to work on together

These are the choices still open; we settle them one at a time and record the answer here.

| # | Decision | Options | Decided by |
|---|---|---|---|
| 1 | Monthly addition to the core | ₹0, ₹2,000, ₹5,000 or more | You |
| 2 | Core funds | Nifty 50 only, or Nifty 50 plus Nifty Next 50; which gold and debt funds | You, with fund costs compared |
| 3 | Core mix | Fixed 70/15/15 shares–gold–debt, or monthly rotation between them | Backtest |
| 4 | Income payout | 50% from day one, or lower while the account is small | You |
| 5 | Swing profit target | Sell half at 2× or 3× the risk | Backtest at real costs |
| 6 | Paid price history | Stay on 12 months free, or buy history back to 2017 | You, after the first test |
| 7 | Code path | Rebuild Axon cleanly, or fix the existing code step by step | You |

**A few words explained**

| Word | Meaning |
|---|---|
| Index fund / ETF | One investment holding all the companies in an index such as the Nifty 50 |
| Stop-loss | A pre-set price at which a losing trade is sold automatically |
| VWAP | The average price a stock has traded at so far today, weighted by volume |
| Slippage | The gap between the price you wanted and the price you got |
| Paper trading | Practice trading with pretend money but real prices |
| Drawdown | How far the portfolio has fallen from its highest value |

This is a system design and research plan, not investment advice; backtests do not guarantee future returns, and tax treatment should be confirmed with a chartered accountant.

## 10. The nine Axon agents

Axon is run by nine agents (eight in v1, plus Peer review added on 22 Dec 2026), each with one job and clear limits, so that no agent can both invent a strategy and put money behind it, and no agent polices itself. You (Shiva) stay the approver for anything that moves real money or changes risk.

| Agent | Owns (only this agent does it) | Does not do (owned elsewhere) |
|---|---|---|
| Axon Supervisor Agent | Daily schedule and market calendar (holidays, session times, closing auction); starting, stopping and restarting agents; agent health checks every minute; the release gate (runs the 14 engineering tests before any code change goes live); urgent alerts to you on Telegram | Data quality (Data); trading halts (Risk); scheduled reports (Analytics) |
| Axon Data Agent | Collecting all outside data (prices, pre-open, results dates, sectors, filings, VIX, FII/DII); checking data content for gaps, jumps, stale prices and split adjustments; marking bad data; extracting plain facts from filings (type, amount, date) | Deciding what any data means for trading (Research); checking whether agents are running (Supervisor) |
| Axon Research Agent | Turning ideas into testable rules; the backtest harness and the cost model; pass-rule verdicts; evidence reports; deciding which filing facts count as a signal | Collecting data (Data); running anything live (Trading); recording strategy stages (Learning) |
| Axon Trading Agent | Live signals from approved rules only; proposing orders; sending orders that passed both checks; managing exits, stops and the 2:45 PM exit; core rebalancing and crash-buying orders; the working view of positions during the day | Approving its own orders (Risk, Compliance); setting limits (Risk); the official books (Analytics) |
| Axon Risk Agent | Risk limits; the money check on every order (size, daily loss, exposure, correlation); live portfolio exposure; drawdown brakes; the kill switch and every decision to halt trading or close positions | Rule and regulatory checks (Compliance); placing or executing orders (Trading) |
| Axon Compliance Agent | The rule check on every order (static IP, order-rate limit, Algo ID, family-only accounts, restricted list); private alerts; the regulatory go-live checklist; keeping records for the required period; daily audit of the message log | Money and risk limits (Risk); calculating tax (Analytics); engineering tests (Supervisor) |
| Axon Analytics Agent | The official books: P&L, positions, costs and tax, reconciled daily with Angel One's contract notes; the daily regime label; the monthly payout figure; benchmark comparison with a Nifty 50 fund; scheduled daily, weekly and monthly reports | Explaining why results changed (Learning); urgent alerts (Supervisor) |
| Axon Learning Agent | Comparing live results (from Analytics) with backtest expectations (from Research); spotting strategies that stop working; reviews after losing weeks and brake events; improvement proposals; the strategy register, recording each strategy's stage after your decisions | Calculating performance figures (Analytics); testing fixes (Research); changing live rules (nobody does this without Research and you) |
| Axon Peer Review Agent | The daily peer review after the close: what the strategies bought compared with the whole universe and with random picks; the pattern check across days (earlier days explore, later days must confirm, nothing judged before 20 days); findings for Learning; the optional AI review of its own reports | Placing or changing orders, settings or strategy stages; deciding what a finding means for trading (Learning, Research and you); any LIVE action. Its output is advice only |
| You (Shiva) | Approving a strategy for live trading or retirement; adding or removing capital; changing any risk limit; withdrawing the monthly payout | Day-to-day running, which the agents handle |

**Who owns what: one owner per job**

| Job | Owner | Gets input from | Used by |
|---|---|---|---|
| Market calendar and session times | Supervisor | Data (exchange notices) | All agents |
| Agent health and restarts | Supervisor | All agents (heartbeats) | You |
| Engineering tests before release | Supervisor | Research (test cases) | You |
| Raw data and data quality | Data | Exchanges, broker, filings | All agents |
| Facts extracted from filings | Data | NSE/BSE filings | Research |
| Which facts are trading signals | Research | Data | Trading |
| Cost model | Research | Analytics (measured costs) | Research, Risk |
| Evidence report and pass verdict | Research | Data | You, Learning |
| Live signals and order proposals | Trading | Data, Analytics (regime) | Risk |
| Money check on each order | Risk | Trading, Analytics (books) | Compliance, Trading |
| Rule check on each order | Compliance | Trading | Trading |
| Kill switch and halts | Risk | Any agent's alarm | Trading, Supervisor |
| Order execution and exits | Trading | Risk, Compliance | Analytics |
| Official books and reconciliation | Analytics | Trading (fills), Angel One (contract notes) | Risk, Learning, you |
| Regime label | Analytics | Data (Nifty, VIX) | Trading, Risk |
| Monthly payout figure | Analytics | Books | You |
| Tax calculation | Analytics | Books | Compliance (records), you |
| Record keeping and audit | Compliance | Message log | You |
| Drift detection and reviews | Learning | Analytics, Research, Peer review (findings) | Research, you |
| Daily peer review and pattern check across days | Peer review | Analytics (books), Data (saved feed bars) | Learning, you |
| Strategy register (stages) | Learning | Your decisions | Trading, Supervisor |
| Urgent alerts | Supervisor | Any agent | You |
| Scheduled reports | Analytics | Books | You |

**How the agents talk to each other**

Agents never call each other directly. Every message goes onto one shared message board, stored in the Axon database with its sender, time and content, so any decision can be traced later.

*(The original document has a diagram here, not included in this copy.)*

Every order follows the bottom row left to right: Trading proposes, Risk and Compliance each check it, and only then does it reach Angel One.

| When | Message flow |
|---|---|
| 8:55 AM | Supervisor wakes the agents → Data checks overnight data and posts "data ready" or "data bad" → Analytics posts today's regime → Trading loads the approved strategies |
| Every order | Trading proposes an order → Risk approves, reduces or blocks → Compliance approves or blocks → only then Trading sends it to Angel One → the fill goes to Analytics |
| Any alarm | Any agent posts an alarm → Risk halts new trades first, questions later → Supervisor alerts you |
| After close | Analytics updates ledgers and reports → Peer review writes the day's review and the pattern check, and sends findings to Learning → Compliance audits the day's log → Learning compares results with expectations |
| New idea | Learning or you suggest an idea → Research tests it → evidence report to you → your approval → Trading runs it on paper, then live |

**Rules every agent follows**

- One source of truth: all nine read and write the same Axon database and message board.
- Separate permissions: only the Trading Agent holds the broker login, and it cannot use it without Risk and Compliance approval on each order.
- Two independent checks: Risk (money) and Compliance (rules) are separate agents, so one failing does not silence the other.
- Human gate: moving a strategy to live, adding capital or changing a risk limit needs your approval.
- Safety wins: any agent can raise an alarm, but only the Risk Agent halts trading; restarting needs the Risk Agent's all-clear and your confirmation.
