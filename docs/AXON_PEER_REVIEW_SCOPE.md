# Axon Peer Review and Pattern Analysis Scope

## Purpose

Build a reproducible end-of-day review that explains what Axon selected, what it did
not select, and whether any differences reveal a repeatable, testable pattern. The
review must distinguish a genuine strategy miss from a stock that only looked
attractive in hindsight, a risk-control rejection, or a data/scan failure.

This is a research and observability feature. It does not create a new trading
strategy, promise returns, or give an AI agent authority to trade.

## Agreed portfolio behavior

- The **5% daily profit lock** applies to the swing and intraday sleeves, not the
  core long-term holdings.
- It is measured against each active sleeve's allocation. When that sleeve's
  defined P&L for the day reaches its 5% threshold, Axon closes that sleeve's open
  positions and blocks new entries there for the rest of the session.
- This is a risk/behavior rule, **not a promise to earn 5% each day**. The report
  must show how often it triggered and the effect of realistic execution prices.
- A fixed **5% per-position take-profit is not the selected rule**. It remains off
  unless separately approved and evaluated.
- Existing stop-losses, daily loss controls, drawdown brakes, forced exits, and
  the core's long-term behavior remain in force.

See [the 5% target research note](research/2026-12-15-profit-targets-5pct.md) for
the current backtest results and fill caveats.

## Questions the review must answer

For each swing or intraday decision:

1. What did Axon buy, at what decision time and reference price, and which rules
   qualified and ranked it?
2. Which comparable stocks were considered but not bought, and why?
3. Which stocks were not evaluated because they were outside the eligible
   universe, had missing/stale data, were refused by the broker, or fell beyond a
   scan budget?
4. At the same decision time, how did selected and eligible-but-unselected
   stocks perform after realistic costs over the strategy's relevant horizons?
5. Across many sessions, do any selection or rejection conditions predict a
   repeatable difference in outcomes, or is the observed pattern noise?

An outperformer is not automatically a missed trade. A stock that rose before
Axon's valid entry time, never met the setup, or could not be traded within the
risk and cost limits must be identified as such.

## In scope

### 1. Auditable decision capture

Record a decision snapshot for each symbol that reaches the selection pipeline.
Capture the decision timestamp and strategy, book/mode, symbol, universe and
liquidity eligibility, available-data status, strategy-rule results, signal score
and rank, risk/cost result, allocation or duplicate-position block, and final
action.

Use explicit terminal reason categories, including:

- `outside_universe` / `liquidity_or_surveillance`
- `not_scanned` / `scan_budget` / `broker_rate_limit`
- `missing_or_stale_data`
- `market_filter`
- `strategy_rule_failed` (with the failed rule and relevant observed values)
- `qualified_ranked_lower`
- `risk_limit` / `cost_test` / `exposure_or_duplicate`
- `selected` / `order_failed` / `filled`

A symbol with unavailable data must not be reported as if it failed the trading
setup. Preserve enough input values and data timestamps to reproduce why the
decision was made. Do not retain credentials or unrelated personal data.

### 2. Apples-to-apples peer outcomes

Compare selected stocks against:

- Qualified but unselected candidates from the same strategy and decision window.
- Sector peers where sector data is available.
- The eligible universe and relevant benchmark as context.

Anchor all returns to the decision/achievable entry time, never to the day's
eventual high or another hindsight-selected price. Report gross and net results,
including the configured trading costs and slippage assumptions. Include relevant
forward returns and maximum favorable/adverse excursion; for intraday, use
intraday bars and the actual exit window, and for swing use defined multi-session
horizons.

Keep strategy comparisons separate. Do not rank an intraday setup against a
swing entry as if they shared the same holding period or execution assumptions.

### 3. End-of-day and aggregate reporting

Produce a deterministic daily report (Markdown plus machine-readable JSON) with:

- Today's entries and exits, decision reasons, and the sleeve profit-lock status.
- Top selected and eligible-but-unselected peers, with time-aligned net outcomes.
- A concise reason for each missed candidate, including explicit `not evaluated`
  and data-quality counts.
- Unavailable evidence clearly marked; do not fill gaps with guesses.

Produce a separate weekly/monthly aggregate for recurring patterns by strategy,
sector, market regime, signal strength, rejection reason, and data availability.
Include sample counts and uncertainty alongside averages and win rates.

### 4. Pattern validation and anti-overfitting

- Separate exploratory observations from confirmed findings.
- Form hypotheses on earlier data, freeze the rule, and evaluate it on later,
  untouched dates using walk-forward or equivalent time-ordered validation.
- Include realistic fills, costs, slippage, corporate actions, and the limitations
  of the available universe and price history.
- Compare against simple baselines (eligible-universe and sector-peer returns),
  not only against Axon's chosen stock.
- Show sample sizes and uncertainty. Avoid treating many symbol-days from one
  market event as independent evidence.
- Account for the number of patterns/variants examined; no promotion based solely
  on the best result among many experiments.
- A pattern may be proposed for a separate paper/backtest experiment, but it does
  not modify production settings automatically.

The existing strategy pass criteria remain the gate for live eligibility; this
peer-review project does not weaken or replace them. See
[intraday edge research](research/2026-11-30-intraday-edges.md) and
[intraday scope](AXON_INTRADAY_SCOPE.md).

## Agent roles and trust boundaries

All metrics, ranks, rule evaluations, peer comparisons, and reports are computed
deterministically from Axon's recorded data. Optional agents may:

- **Peer analyst:** summarize the measured comparisons and identify candidate
  hypotheses.
- **Skeptical reviewer:** try to falsify each hypothesis, check timing, sample
  size, costs, regime dependence, and data gaps.
- **Learning/research reviewer:** propose a test plan for human review.

Agent outputs are advisory text only. Each claim must cite the report rows or
decision records that support it. Record the agent/model version and inputs used
for an analysis. Agents may not invent market observations, submit orders, change
live settings, or self-certify a strategy.

Multiple agents are not independent confirmation if they share the same data,
features, or model assumptions. The deterministic risk engine and existing human
LIVE gates remain authoritative. Do not consume unverified signals or trade
instructions from external bots or agents.

## Out of scope

- Automatically buying the highest-return stock after the session.
- Adding predictive AI/LLM signals or treating agent consensus as an edge.
- Automatic strategy tuning, learning-to-trade, or live parameter changes.
- Changing the core/swing/intraday allocations or existing risk limits.
- Treating the 5% daily profit lock as an expected daily return.
- Live trading changes as part of the reporting implementation.

## Implementation boundaries

1. Extend the existing engine/strategy decision path to emit structured outcomes
   without changing the decisions it makes.
2. Persist decision records in Axon's local ledger with stable reason codes and
   reproducible timestamps.
3. Add a research/reporting module that joins those records to later prices using
   explicit, no-lookahead evaluation windows.
4. Generate daily and aggregate reports from the same deterministic calculations.
5. If an AI reviewer is added, make it a read-only consumer of those reports.

The implementation must preserve existing PAPER/TEST/LIVE isolation, data guards,
risk checks, and order flow. It must not slow or block order processing; reporting
failure must be visible but must not silently change a trade decision.

## Acceptance criteria

- Every scanned candidate has one terminal outcome and a traceable reason; scan
  omissions and unavailable data are separately counted.
- For a fixed snapshot and configuration, the decision classification and
  calculated outcomes are reproducible.
- Peer returns use the same decision-time anchor and documented fill/cost
  assumptions; no future information influences entry eligibility or ranking.
- Daily reports disclose missing coverage and do not describe unavailable
  candidates as rejected by a strategy rule.
- Aggregate reports show sample counts, uncertainty, baselines, costs, and the
  validation period for every claimed pattern.
- Tests cover each outcome category, no-lookahead boundaries, realistic target
  fills, incomplete scans, and data gaps.
- Existing tests and the current daily profit-lock behavior continue to pass.
- No pattern or AI recommendation can place an order or change live rules.

## Rollout

1. Add passive decision capture and verify it does not change order decisions.
2. Run reports in PAPER/research mode and reconcile them with the ledger and raw
   market data.
3. Review patterns only after enough observations exist; label weak evidence as
   inconclusive.
4. Backtest any proposed rule separately, freeze it, validate out of sample, and
   run it in PAPER under the existing pass gates.
5. Require the existing human-controlled LIVE approval process for any later
   production change.
