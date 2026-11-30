# Research: intraday and short-hold edges (30 Nov 2026)

**Result:** no engine passes. Nine strategy families built only on price were tested on Axon's 72 liquid NSE stocks, and every one earns about zero before costs (−0.04% to +0.12% a trade out of sample). Trade size lowers the cost (0.37% at ₹10,000, 0.18% at ₹1 lakh, slippage included) but can't rescue an engine that earns about zero before costs. Intraday stays in paper for learning, and its money stays in the core. Any future edge has to come from information beyond price, such as results announcements or the pre-open auction plus news.

Method: everything runs on owned data. That is 5-minute bars in `data/intraday.sqlite3` (Mar 2020 – Nov 2026) and adjusted daily bars in `data/history.sqlite3` (Dec 2016 – Nov 2026, with the Nifty 50). Only tier A days count (tier A or B for the daily test). Charges come from `axon.costs`, with 0.05% slippage a side and a second run at 0.10%. All rules and variants were fixed before each run. Out of sample means the last 40% of days.

Pass rules (from the Intraday Scope doc), all out of sample:
1. average net profit of at least +0.30% a trade
2. at least 60 trades
3. profit factor above 1.3
4. out-of-sample result at least half the in-sample result
5. rules 1 and 3 still hold at 0.10% slippage
6. no single month gives more than 40% of the profit
7. (stock-picking engines only) beats the average stock over the same period, after costs

## Results (out of sample)

| Engine | Script | Trades | Gross / trade | Net / trade | Profit factor |
|---|---|---|---|---|---|
| ORB long, top stock a day | `research/intraday_scorecard.py` | 439 | +0.08% | −0.29% (₹10k) | 0.61 |
| ORB long, every qualifying stock | same | 1,837 | 0.00% | −0.37% (₹10k) | 0.52 |
| ORB short, Bear days | same | 328 | +0.12% | −0.25% (₹10k) | 0.68 |
| VWAP momentum, every signal | same | 40,266 | 0.00% | −0.37% (₹10k) | 0.24 |
| VWAP reversion, wide-range days | same | 15,122 | −0.01% | −0.38% (₹10k) | 0.13 |
| Short-term reversal, 3–5 day hold (16 variants) | `research/reversal_backtest.py` | ~2,100–2,900 | 0.00–0.07% above the average stock | −0.32 to −0.39% vs the average stock (₹1L) | 0.71–0.97 |
| Sector leader long (4 variants) | `research/sector_lasthour_backtest.py` | ~605 | −0.04 to −0.02% | −0.20 to −0.23% (₹1L) | 0.63–0.70 |
| Sector leader short (4 variants) | same | ~590 | +0.02 to +0.11% | −0.08 to −0.16% (₹1L) | 0.72–0.87 |
| Last-hour momentum (16 variants) | same | 104–45,090 | −0.02 to +0.01% | about −0.18% (₹1L) | 0.07–0.30 |

Every engine is negative in every year of its test. A delivery round trip at ₹1 lakh costs 0.39% (STT is 0.1% on each side), more than intraday at ₹10,000.

## Notes

- **Self-tests:** each script checks that it finds no edge in random prices and does find a planted one (`tests/test_intraday_scorecard.py`, `tests/test_reversal_backtest.py`, `tests/test_sector_lasthour_backtest.py`).
- **Missing bars:** since Aug 2026, `data/intraday.sqlite3` has almost no 15:15 or 15:20 bars (15:25 is still there). The cause is not yet known. The last-hour test therefore ends on 31 Jul 2026. Check this before intraday exits are trusted near the square-off.
- **Survivorship bias:** only today's stocks are tested. Dividends are ignored in the daily test.
- **Not tested yet:** post-results drift (needs results dates), and the pre-open plus news ORB (needs a daily archive of pre-open data and announcements).

Rerun: `PYTHONPATH=src python -m research.<script>`. Reports are saved under `reports/`.
