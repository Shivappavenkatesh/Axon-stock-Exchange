"""Stocks that surge on unusual volume: what they do the next days (all-stock daily store, 30 Dec 2026).

  python research/moving_today_daily.py   (reads data/daily_all.sqlite3)
"""
import sqlite3, sys, numpy as np, pandas as pd
c = sqlite3.connect('file:data/daily_all.sqlite3?mode=ro', uri=True)
df = pd.read_sql("select symbol,day,open,high,low,close,volume from prices where symbol like '%-EQ' order by symbol,day", c)
df = df[(df.close > 0) & (df.volume >= 0)]
g = df.groupby('symbol', sort=False)
df['val'] = df.close * df.volume
df['med'] = g['val'].transform(lambda s: s.shift(1).rolling(20, min_periods=20).median())
df['prev'] = g['close'].shift(1)
df['ret'] = df.close / df.prev - 1
for k in (1, 5, 20):
    df[f'fwd{k}'] = g['close'].shift(-k) / df.close - 1
df['n_o'] = g['open'].shift(-1); df['n_c'] = g['close'].shift(-1)
df['n_oc'] = df.n_c / df.n_o - 1          # next day, open to close (an intraday trade the next day)
df['gap'] = df.n_o / df.close - 1
df['at_high'] = df.close >= df.high * 0.999
df = df.dropna(subset=['med', 'fwd5'])
surge = df.val / df.med
base = df
def row(name, s):
    return dict(case=name, events=len(s), stocks=s.symbol.nunique(), day_ret=s.ret.mean()*100,
                gap=s.gap.mean()*100, next_oc=s.n_oc.mean()*100, next_oc_win=(s.n_oc > 0).mean()*100,
                fwd1=s.fwd1.mean()*100, fwd5=s.fwd5.mean()*100, fwd5_med=s.fwd5.median()*100,
                fwd20=s.fwd20.mean()*100, fwd5_win=(s.fwd5 > 0).mean()*100)
rows = [row('every stock-day (baseline)', base)]
for lo_liq in (True, False):
    for up in (0.05, 0.10):
        m = (df.val >= 5e7) & (surge >= 5) & (df.ret >= up) & ((df.med < 5e7) if lo_liq else (df.med >= 5e7))
        tag = 'normally < Rs5 cr/day' if lo_liq else 'normally >= Rs5 cr/day'
        rows.append(row(f'{tag}, today >= Rs5 cr and 5x normal, up >= {up:.0%}', df[m]))
        rows.append(row(f'  same, closed at the day high', df[m & df.at_high]))
        rows.append(row(f'  same, closed below the high', df[m & ~df.at_high]))
pd.set_option('display.width', 250); pd.set_option('display.max_columns', 20)
out = pd.DataFrame(rows).round(2)
print(df.day.min(), df.day.max()); print(out.to_string(index=False))
