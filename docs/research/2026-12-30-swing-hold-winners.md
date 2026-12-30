# The owner's swing rule: hold winners, sell when a gain turns down (30 Dec 2026)

**Owner, 30 Dec 2026:** "the risk per trade should be maximum of 1%, and the profit should be 20%.
if a stock starts at INR 100, if it steadily grows do not sell. if it grows to INR 110 and steadily
decline plz sell it."

**Test:** `research/swing_hold_winners.py`, with the real engine and daily history.
- The 72-stock list, core plus swing at 70/20/10, the same setup as the other swing tests.
- In-sample 2018-01-01 to 2022-06-14; out-of-sample 2022-06-15 to 29 Dec 2026.
- The rule is expressed by `SwingRules.hold_winners`, `trail_start_pct` and `trail_pct`:
  - **hold winners:** no half sale at the 2-3R target, and no 15-day time stop while the price is
    above entry and above its 20-day average;
  - **trail:** once the highest close since entry is up 10%, sell everything on a fall of 5% from
    that high (110 then 104.50);
  - before that, the 3 × ATR stop and the time stop apply as before.

| period | rules | book a year | worst drawdown | Sharpe | swing trades | swing avg ₹ | swing PF |
|---|---|---|---|---|---|---|---|
| in-sample | before (risk 0.75%) | 12.76% | 15.5% | 1.41 | 411 | +1,852 | 1.24 |
| in-sample | before, risk 1% | 12.76% | 15.5% | 1.41 | 411 | +1,852 | 1.24 |
| in-sample | owner, sell all at +20% | 10.95% | 15.1% | 1.22 | 332 | +564 | 1.10 |
| in-sample | **owner (5% trail after +10%)** | 11.55% | 15.2% | 1.28 | 294 | +1,273 | 1.17 |
| in-sample | owner, 8% trail | 10.94% | 16.1% | 1.20 | 244 | +613 | 1.12 |
| in-sample | owner, 20-day average trail | 11.66% | 15.3% | 1.29 | 288 | +1,261 | 1.17 |
| out-of-sample | before (risk 0.75%) | 10.22% | 9.6% | 1.39 | 389 | -25 | 1.05 |
| out-of-sample | before, risk 1% | 10.22% | 9.6% | 1.39 | 389 | -25 | 1.05 |
| out-of-sample | owner, sell all at +20% | 11.08% | 9.4% | 1.51 | 291 | +1,122 | 1.18 |
| out-of-sample | **owner (5% trail after +10%)** | 11.10% | 8.9% | 1.54 | 241 | +2,175 | 1.31 |
| out-of-sample | owner, 8% trail | 11.09% | 8.8% | 1.51 | 188 | +3,010 | 1.37 |
| out-of-sample | owner, 20-day average trail | 10.43% | 8.6% | 1.42 | 254 | +934 | 1.16 |

**What it shows:**
- **Risk 1% changes nothing.** Each swing position is also capped at 3% of capital. With the stop 3
  × ATR below entry (often 6-9% of the price), the cap limits the real risk to about 0.2-0.3% a trade
  before the risk setting matters. Taking real risk to 1% would need positions of 10-15% of the book.
  That is a separate concentration decision, and it was not made.
- **Holding winners is mixed but better recently.**
  - Out of sample it turns the old rules' loss (₹-25 a trade, PF 1.05) into ₹+2,175 a trade, PF 1.31.
    The drawdown and Sharpe are better too.
  - In 2018-2022 it does worse than the old rules (₹+1,273 against ₹+1,852 a trade).
  - It passes the swing pass test in both periods.
  - The old rules' half sale at the target and the 15-day time stop were making money in 2018-2022
    and none after.
- **Selling everything at +20% hurts in both periods.** It cuts off the trades that run furthest,
  which pay for the losers. So 20% is treated as a gain to aim for, not a level to sell at.
- **The trail width.** 5% is the most even across both periods. 8% is best recently and worst in
  2018-2022. The 20-day-average trail is weaker out of sample.

**Adopted 30 Dec 2026 (owner's instruction, paper book):**
- `hold_winners` on, trail 5% from the high once up 10%, no +20% sale;
- `risk_pct` 1.0 (the owner's maximum; the 3% position cap still limits it);
- effective from the next start (31 Dec).

**To go back:** `AXON_SWING_HOLD_WINNERS=false` and `AXON_SWING_TRAIL_START_PCT=0` restore the rules
from before 30 Dec.

**Limits:**
- The 72 list carries survivorship bias, as noted in the 29 Dec research.
- One market history.
- Six versions were tried, so the best one is somewhat flattered by having been picked.
