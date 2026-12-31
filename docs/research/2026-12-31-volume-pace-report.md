# Intraday: skip buys on heavy volume? (2020-03-02 to 2026-12-31)

72 stocks, tier A days, live VWAP entry (steady or bounce), VWAP exit, Rs 10,000 a trade. Out of sample from 2024-04-08. 104,894 trades.

| rule | trades in | trades out | net % in | net % out | net % in (0.10%) | net % out (0.10%) | PF out | beats none | passes |
|---|---|---|---|---|---|---|---|---|---|
| none | 60846 | 44048 | -0.36 | -0.37 | -0.46 | -0.47 | 0.22 | - | no |
| skip pace > 3x | 48322 | 37079 | -0.36 | -0.37 | -0.46 | -0.47 | 0.20 | no | no |
| skip pace > 5x | 56061 | 41252 | -0.36 | -0.37 | -0.46 | -0.47 | 0.21 | no | no |
| only pace <= 1x | 10440 | 12645 | -0.37 | -0.37 | -0.47 | -0.47 | 0.16 | no | no |
| skip down > 2% | 59033 | 42969 | -0.36 | -0.37 | -0.46 | -0.47 | 0.22 | no | no |

## Net % a trade by pace at the signal (0.05% slippage)

| bucket | trades | share | gross % | net % in | net % out | win % |
|---|---|---|---|---|---|---|
| under 0.5x | 2524 | 2% | +0.017 | -0.34 | -0.36 | 10 |
| 0.5 to 1x | 20560 | 20% | +0.002 | -0.37 | -0.37 | 10 |
| 1 to 2x | 43125 | 41% | +0.004 | -0.36 | -0.37 | 12 |
| 2 to 3x | 19191 | 18% | +0.002 | -0.36 | -0.38 | 13 |
| 3 to 5x | 11912 | 11% | +0.018 | -0.35 | -0.36 | 15 |
| 5x and over | 7581 | 7% | +0.034 | -0.32 | -0.36 | 18 |

## Net % a trade by day change at the signal (0.05% slippage)

| bucket | trades | share | gross % | net % in | net % out | win % |
|---|---|---|---|---|---|---|
| under -2% | 2892 | 3% | +0.045 | -0.32 | -0.34 | 14 |
| -2 to 0% | 36301 | 35% | +0.011 | -0.35 | -0.37 | 12 |
| 0 to 2% | 59959 | 57% | -0.002 | -0.37 | -0.37 | 12 |
| 2 to 4% | 4821 | 5% | +0.057 | -0.30 | -0.35 | 20 |
| 4% and over | 921 | 1% | +0.071 | -0.30 | -0.30 | 21 |

## Net % a trade by year, pace over 3x against the rest (0.05% slippage)

| year | over 3x trades | over 3x net % | rest trades | rest net % |
|---|---|---|---|---|
| 2020 | 2301 | -0.32 | 9418 | -0.35 |
| 2021 | 3024 | -0.34 | 11200 | -0.37 |
| 2022 | 3294 | -0.34 | 11589 | -0.36 |
| 2023 | 3073 | -0.34 | 12691 | -0.37 |
| 2024 | 2830 | -0.34 | 13269 | -0.37 |
| 2025 | 2415 | -0.41 | 13895 | -0.36 |
| 2026 | 2556 | -0.33 | 13339 | -0.38 |