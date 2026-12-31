# Intraday: skip buys on heavy volume? (31 Dec 2026)

**Question.** In the 31 Dec losers postmortem, paper intraday buys on 30-31 Dec made when the stock's
traded value ran over 3x its normal pace lost 0.52% net a trade (57 trades, -Rs 3.53 lakh); buys under
1x made +0.24%. Does that hold over six years?

**Test.** `python -m research.volume_pace`. 72 stocks, tier A days, 2020-03 to 2026-12, 104,894 trades:
the live entry (three closes above VWAP or a VWAP bounce, 09:30-13:00, first signal per stock-day), stop
the tighter of 1.5 ATR and 1%, VWAP exit, 14:45 at the latest, Rs 10,000 a trade, Angel One charges plus
0.05% (and 0.10%) slippage a side. Pace as live (`axon/movers.py`). Out of sample from 2024-04-08.
Rules and the verdict were fixed before running.

| rule | net % in | net % out | net % out (0.10%) | beats none |
|---|---|---|---|---|
| none (today) | -0.36 | -0.37 | -0.47 | - |
| skip pace > 3x | -0.36 | -0.37 | -0.47 | no |
| skip pace > 5x | -0.36 | -0.37 | -0.47 | no |
| only pace <= 1x | -0.37 | -0.37 | -0.47 | no |
| skip down > 2% | -0.36 | -0.37 | -0.47 | no |

Gross a trade is about zero in every pace bucket (+0.002% to +0.034%); heavy volume (5x and over) is
slightly the best, not the worst. By year, over-3x trades lose no more than the rest in 6 of 7 years
(2025: -0.41% against -0.36%).

**Verdict.** No volume or day-change filter helps; none passes. The 30-31 Dec pattern was two days of
noise (one Rs 99 lakh trade, KALYANKJIL, carried a third of it). The entry itself has no edge
(gross ~0), the same finding as the VWAP and scope tests: filtering which signals to take cannot fix
that. Nothing to propose. Limits: 72 large stocks; the paper list is 1000 stocks plus movers, and
paper trades are larger (lower cost %), but a gross of ~0 leaves nothing for costs at any size.
