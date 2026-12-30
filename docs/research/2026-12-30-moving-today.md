# Moving today: stocks outside the lists that surge (30 Dec 2026)

**Owner, 30 Dec 2026**, after a screenshot of the day's top gainers (SHEMAROO +20%, HBSL +20%,
MASKINVEST +16%, ...): "why these stocks were not considered?" and "while data helps, we also
need to check how they are behaving on a given day."

## Why the eleven were not bought

- **Eight trade too little.** In December they averaged ₹9,400 (MASKINVEST) to ₹4.4 crore
  (GENESYS) a day, against the ₹5 crore minimum.
- **FLUOROCHEM was bought.** 10:25 at ₹5,511, sold at its target at 12:40, ₹+11,210.
- **MPIMANIPAL** stayed under VWAP until after 13:00, when new intraday buying stops.
- **SUMICHEM** was partly missed. After the late start (power cut, boot 09:37), its morning bars
  were still loading at 12:55.

## What surging stocks do next

Daily data, every stock, Nov 2025 to Dec 2026 (`research/moving_today_daily.py`). A "surge day" is
traded value at least ₹5 crore and at least 5 times normal, up at least 5%.

| after a surge day | cases | next day open to close | 5 days, from the close | up after 5 days |
|---|---|---|---|---|
| every stock-day | 675,812 | -0.30% | -0.08% | 44% |
| normally < ₹5 cr/day | 3,660 | -0.54% | -0.92% | 38% |
| ... closed at the high | 250 | -0.24% | +0.91% (the next open gaps +3.8%) | 42% |
| normally >= ₹5 cr/day | 3,838 | -0.22% | -0.29% | 45% |
| ... closed at the high | 152 | +1.37% | +2.43% | 59% |

- Thinly traded stocks that surge do worse than average afterwards.
- Liquid stocks that surge and close at the high kept rising. This was tested on ten years below.

## Ten years: liquid stocks that surge and close at the high

`research/surge_close_high.py`, 706 names: today's Nifty 500 plus 210 earlier members. The rules
were fixed first: buy at the close, sell 5 or 20 days later, delivery costs at ₹1 lakh. The
"edge" column is the gross return over the average stock held for the same days.

| hold | period | trades | net % a trade | median net % | PF | edge over the average stock |
|---|---|---|---|---|---|---|
| 5 days | 2017 - mid-2022 | 1,062 | +0.68 | -0.46 | 1.26 | +0.69 |
| 5 days | mid-2022 - 2026 | 2,216 | +0.31 | -0.49 | 1.13 | +0.30 |
| 20 days | 2017 - mid-2022 | 1,062 | +1.36 | -0.55 | 1.28 | +0.13 |
| 20 days | mid-2022 - 2026 | 2,193 | +1.83 | +0.27 | 1.49 | +0.60 |

- Both holds pass the pre-set test: net above zero and above the average stock, in both periods.
- The edge is small and fading. The 5-day gross was +0.28% in 2025 and -0.16% in 2026.
- The typical trade loses (negative median). A few large winners carry the average.
- Not adopted: a candidate for a swing challenger arm, for the owner's decision.

## Built (30 Dec 2026)

1. **A late start checks stocks on the feed's own bars** (`stream.py` LATE_START_BARS). Each bar
   carries the exchange's VWAP for the whole day. A stock is checked after 7 closed feed bars,
   about 35 minutes, while its morning bars load in the background. On 30 Dec, Angel One refused
   most morning-bar requests (about 2-3 a minute got through), so the backlog took 5 hours.
2. **Every feed stock's day is saved at the close** in `data/market_tape.sqlite3`: 5-minute bars
   with the exchange's VWAP and the day's volume, plus each stock's day and its normal traded
   value. About 10 MB a trading day.
3. **"Moving today" in the lab book only** (`movers.py`, `engine._lab_movers`). A stock outside
   the intraday list qualifies when it has traded at least ₹5 crore so far and at least 5 times
   its normal pace for the time of day. It must not be on the surveillance or restricted list,
   and not within 2% of its upper price limit (from Angel One's price request). It gets the same
   VWAP rules. Trades are labelled "outside the list, moving today" and sized on today's traded
   value. The paper and live books are unchanged.
4. **Top movers in the daily peer review.** The day's 20 biggest gainers, with the first reason
   each was not bought, and a count of the reasons across days.
