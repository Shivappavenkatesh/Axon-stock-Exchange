"""Learner: a machine-learning model that picks intraday trades, tested walk-forward on NSE 5-minute bars.

What it learns
  At eight decision times a day (09:30, 10:00, ... 13:00) every tier A stock is a candidate.
  For each one the model sees 24 facts known at that moment (its returns over the last 5 to 60
  minutes and since the open, the gap, distance from VWAP in ATRs, volatility, volume against
  its usual volume at that time of day, where it sits in the day's range, the previous days'
  moves, the market's and its sector's move today, its rank among all stocks, the time, the
  weekday and the Nifty trend) and predicts the stock's return over the next hold:
    60 min    buy (or short) at the decision bar's open, out at the open 60 minutes later
    to 14:45  the same, out at the 14:45 open (the live forced exit)

How it trades
  Long when the prediction beats the cost hurdle (0.20%, the round trip at Rs 1 lakh with
  slippage), short when it is below minus the hurdle; at most 3 longs and 3 shorts per
  decision time, the strongest predictions first; one trade per stock per day.

How it learns (walk-forward, as it would live)
  Each month the model is trained afresh on the 24 months before it and then trades that
  month: it never sees a price from the month it trades. Model and settings were fixed before
  the first run (gradient-boosted trees, depth 3, 200 rounds, at least 400 rows per leaf) and
  never tuned on the results.

Judged by the scope's pass rules on the last 40% of the walk-forward days, at Rs 1 lakh a trade:
  1 avg net >= 0.30%  2 >= 60 trades  3 profit factor > 1.3  4 last 40% >= half of the first 60%
  5 rules 1 and 3 at 0.10% slippage a side  6 no month > 40% of the profit
and against "Random picks": the same selection with random predictions (what luck and costs give).

  python -m research.learner_backtest [--start 2020-01-01] [--end YYYY-MM-DD]
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

import numpy as np
import pandas as pd

from axon.config import Settings, load_settings
from axon.costs import CostModel
from axon.models import Product, Side
from research.intraday_scorecard import EXIT, _pf, day_table, nifty_regime, prepare, sqlite_loader

DECISIONS = (570, 600, 630, 660, 690, 720, 750, 780)  # 09:30 .. 13:00, the minute the trade is entered
HOLD = 60
HURDLE = 0.20       # % round trip at Rs 1 lakh with slippage: a prediction must beat it
PER_SLOT = 3
TRAIN_MONTHS = 24
OOS_FRAC = 0.4
SLIPS = (0.05, 0.10)
NOTIONALS = (100_000.0, 10_000.0)
LABELS = {"60 min": "y60", "to 14:45": "yeod"}

STOCK_FEATURES = ["r1", "r3", "r6", "r12", "ret_open", "gap", "vwap_dist", "atr_pct", "range_pos", "high_dist",
                  "rvol_cum", "fb_range", "prev_ret", "ret5d", "vol20"]
CROSS_FEATURES = ["mkt_open", "mkt_r3", "rel_open", "rel_sector", "rank_r3", "rank_open", "rank_vwap", "rank_rvol"]
FEATURES = STOCK_FEATURES + CROSS_FEATURES + ["minute", "dow", "regime"]


# --------------------------------------------------------------------------- features
def stock_rows(raw: pd.DataFrame, tier_min: float, decisions=DECISIONS, hold=HOLD) -> pd.DataFrame:
    """One row per (day, decision time) for one stock: features from bars that closed before the
    decision, entry at the decision bar's open, exits 60 minutes later and at 14:45."""
    df = prepare(raw)
    if df.empty:
        return pd.DataFrame()
    fb = day_table(df, tier_min).set_index("day")
    g = df.groupby("day", sort=False)
    c = df["close"]
    for k in (1, 3, 6, 12):
        df[f"r{k}"] = c / g["close"].shift(k) - 1
    df["day_open"] = g["open"].transform("first")
    df["ret_open"] = c / df["day_open"] - 1
    df["vwap_dist"] = (c - df["vwap"]) / df["atr"]
    df["atr_pct"] = df["atr"] / c
    hi, lo = g["high"].cummax(), g["low"].cummin()
    df["range_pos"] = ((c - lo) / (hi - lo).replace(0, np.nan)).fillna(0.5)
    df["high_dist"] = c / hi - 1
    df["cumvol"] = g["volume"].cumsum()

    feat_min = [t - 5 for t in decisions]
    f = df[df["minute"].isin(feat_min)].copy()
    cv = f.pivot(index="day", columns="minute", values="cumvol")
    base = cv.shift(1).rolling(14, min_periods=10).mean()
    f["rvol_cum"] = (cv / base).stack().reindex(pd.MultiIndex.from_arrays([f["day"], f["minute"]])).to_numpy()

    dclose = g["close"].last()
    prev = dclose.shift(1)
    dret = dclose / prev - 1
    day = pd.DataFrame({"gap": df.groupby("day")["day_open"].first() / prev - 1,
                        "prev_ret": dret.shift(1), "ret5d": prev / dclose.shift(6) - 1,
                        "vol20": dret.shift(1).rolling(20, min_periods=15).std()})
    day["fb_range"] = fb["range"]
    day["tier_a"] = fb["tier_a"]
    f = f.join(day, on="day")

    op = df.pivot(index="day", columns="minute", values="open")
    parts = []
    for t in decisions:
        if t not in op.columns:
            continue
        x60, xe = min(t + hold, EXIT), EXIT
        parts.append(pd.DataFrame({"day": op.index, "minute": t - 5, "entry": op[t].to_numpy(),
                                   "exit60": op[x60].to_numpy() if x60 in op.columns else np.nan,
                                   "exiteod": op[xe].to_numpy() if xe in op.columns else np.nan}))
    px = pd.concat(parts, ignore_index=True)
    f = f.merge(px, on=["day", "minute"], how="inner")
    f = f[f["tier_a"].fillna(False).astype(bool)]
    f = f.dropna(subset=["entry", "exit60", "exiteod"])
    f["minute"] = f["minute"] + 5  # the decision time
    f["y60"] = (f["exit60"] / f["entry"] - 1) * 100
    f["yeod"] = (f["exiteod"] / f["entry"] - 1) * 100
    keep = ["day", "minute", "entry", "exit60", "exiteod", "y60", "yeod"] + STOCK_FEATURES
    return f[keep].reset_index(drop=True)


def build_rows(load: Callable[[str], pd.DataFrame], symbols: Iterable[str], tier_min: float,
               sectors: Optional[Dict[str, str]] = None, regime: Optional[Dict[str, str]] = None,
               start: str = "", end: str = "", progress=None) -> pd.DataFrame:
    symbols = list(symbols)
    frames = []
    for k, sym in enumerate(symbols):
        r = stock_rows(load(sym), tier_min)
        if not r.empty:
            r.insert(0, "symbol", sym)
            num = r.select_dtypes("float64").columns
            r[num] = r[num].astype("float32")
            frames.append(r)
        if progress:
            progress("features", k + 1, len(symbols), sym)
    rows = pd.concat(frames, ignore_index=True)
    if start:
        rows = rows[rows["day"] >= start]
    if end:
        rows = rows[rows["day"] <= end]
    return add_cross_features(rows.reset_index(drop=True), sectors or {}, regime)


def add_cross_features(rows: pd.DataFrame, sectors: Dict[str, str], regime: Optional[Dict[str, str]]) -> pd.DataFrame:
    slot = rows.groupby(["day", "minute"])
    rows["mkt_open"] = slot["ret_open"].transform("median")
    rows["mkt_r3"] = slot["r3"].transform("median")
    rows["rel_open"] = rows["ret_open"] - rows["mkt_open"]
    rows["sector"] = rows["symbol"].map(sectors).fillna("")
    sec = rows.groupby(["day", "minute", "sector"])["ret_open"].transform("median")
    rows["rel_sector"] = np.where(rows["sector"] != "", rows["ret_open"] - sec, 0.0)
    for name, col in (("rank_r3", "r3"), ("rank_open", "ret_open"), ("rank_vwap", "vwap_dist"), ("rank_rvol", "rvol_cum")):
        rows[name] = slot[col].rank(pct=True)
    rows["dow"] = pd.to_datetime(rows["day"]).dt.dayofweek
    codes = {"Bull": 1.0, "Sideways": 0.0, "Bear": -1.0}
    rows["regime"] = rows["day"].map(lambda d: codes.get((regime or {}).get(d, ""), np.nan))
    rows["month"] = rows["day"].str[:7]
    rows[FEATURES] = rows[FEATURES].astype("float32")
    return rows


# --------------------------------------------------------------------------- learning
def default_model():
    from sklearn.ensemble import HistGradientBoostingRegressor
    return HistGradientBoostingRegressor(max_iter=200, learning_rate=0.05, max_depth=3, min_samples_leaf=400,
                                         l2_regularization=1.0, random_state=0)


def walk_forward(rows: pd.DataFrame, label: str, train_months: int = TRAIN_MONTHS,
                 model_factory=default_model, progress=None) -> pd.Series:
    """Predictions for every month after the first `train_months`, each from a model trained only
    on the `train_months` months before it. Labels are clipped at the 1st/99th percentile for training."""
    months = sorted(rows["month"].unique())
    pred = pd.Series(np.nan, index=rows.index, dtype="float64")
    X = rows[FEATURES].to_numpy()
    y = rows[label].to_numpy(dtype="float64")
    for i in range(train_months, len(months)):
        tr = rows["month"].isin(months[i - train_months:i]).to_numpy()
        te = (rows["month"] == months[i]).to_numpy()
        if not te.any() or tr.sum() < 1000:
            continue
        lo, hi = np.nanpercentile(y[tr], [1, 99])
        m = model_factory()
        m.fit(X[tr], np.clip(y[tr], lo, hi))
        pred[te] = m.predict(X[te])
        if progress:
            progress(f"learning {label}", i - train_months + 1, len(months) - train_months, months[i])
    return pred


def select(rows: pd.DataFrame, pred: pd.Series, label: str, hurdle: float = HURDLE,
           per_slot: int = PER_SLOT) -> pd.DataFrame:
    """Trades from predictions: top longs above the hurdle and shorts below minus it, per decision
    time; one trade per stock per day (the earliest)."""
    exit_col = "exit60" if label == "y60" else "exiteod"
    d = rows[["symbol", "day", "minute", "entry", exit_col]].assign(pred=pred.to_numpy()).dropna(subset=["pred"])
    d = d.rename(columns={exit_col: "exit"})
    out = []
    for side, mask in ((1, d["pred"] > hurdle), (-1, d["pred"] < -hurdle)):
        c = d[mask].assign(strength=lambda x: x["pred"] * side, side=side)
        c = c.sort_values("strength", ascending=False).groupby(["day", "minute"]).head(per_slot)
        out.append(c)
    t = pd.concat(out).sort_values(["day", "minute", "strength"], ascending=[True, True, False])
    t = t.drop_duplicates(["symbol", "day"], keep="first")
    return t[["symbol", "day", "minute", "side", "entry", "exit", "pred"]].reset_index(drop=True)


def rank_ic(rows: pd.DataFrame, pred: pd.Series, label: str) -> pd.Series:
    """Spearman correlation of prediction and outcome inside each decision time, by day."""
    d = rows[["day", "minute", label]].assign(pred=pred.to_numpy()).dropna()
    d = d.assign(rp=d.groupby(["day", "minute"])["pred"].rank(), ry=d.groupby(["day", "minute"])[label].rank())
    ic = d.groupby(["day", "minute"])[["rp", "ry"]].corr().xs("rp", level=2)["ry"]
    return ic.groupby(level=0).mean()


# --------------------------------------------------------------------------- costs and scoring
def cost_trades(t: pd.DataFrame, settings: Settings, slip_pct: float, notional: float) -> pd.DataFrame:
    t = t.copy()
    cm = CostModel(settings.costs, slippage_pct=slip_pct)
    qty = np.maximum(1, np.floor(notional / t["entry"])).astype(int)
    buy = np.where(t["side"] > 0, t["entry"], t["exit"])
    sell = np.where(t["side"] > 0, t["exit"], t["entry"])
    t["gross"] = qty * (sell - buy)
    t["cost"] = [cm.one_side(Side.BUY, Product.INTRADAY, b, q).total + cm.one_side(Side.SELL, Product.INTRADAY, s, q).total
                 for b, s, q in zip(buy, sell, qty)]
    t["net"] = t["gross"] - t["cost"]
    pos = qty * t["entry"]
    t["gross_pct"], t["cost_pct"], t["net_pct"] = (t[k] / pos * 100 for k in ("gross", "cost", "net"))
    return t


def score_engine(t: pd.DataFrame, settings: Settings, oos_start: str, notional: float) -> dict:
    lo, hi = (cost_trades(t, settings, s, notional) if len(t) else t.assign(net=[], net_pct=[], gross_pct=[], cost_pct=[])
              for s in SLIPS)
    ins, oos, oos2 = lo[lo["day"] < oos_start], lo[lo["day"] >= oos_start], hi[hi["day"] >= oos_start]
    r = dict(trades_in=len(ins), trades_out=len(oos),
             long_share=float((oos["side"] > 0).mean() * 100) if len(oos) else np.nan,
             gross_out=oos["gross_pct"].mean(), cost_out=oos["cost_pct"].mean(),
             net_in=ins["net_pct"].mean(), net_out=oos["net_pct"].mean(),
             win_out=(oos["net"] > 0).mean() * 100 if len(oos) else np.nan,
             pf_out=_pf(oos["net"]) if len(oos) else np.nan,
             net_out_10bp=oos2["net_pct"].mean(), pf_out_10bp=_pf(oos2["net"]) if len(oos2) else np.nan,
             rupees_out=float(oos["net"].sum()))
    month = oos.groupby(oos["day"].str[:7])["net"].sum()
    top = (month.max() / oos["net"].sum()) if len(oos) and oos["net"].sum() > 0 else np.nan
    r["rules"] = [bool(r["net_out"] >= 0.30), bool(r["trades_out"] >= 60), bool(r["pf_out"] > 1.3),
                  bool(r["net_in"] > 0 and r["net_out"] >= 0.5 * r["net_in"]),
                  bool(r["net_out_10bp"] >= 0.30 and r["pf_out_10bp"] > 1.3), bool(top == top and top <= 0.40)]
    r["passes"] = all(r["rules"])
    return r


def evaluate(rows: pd.DataFrame, settings: Settings, train_months: int = TRAIN_MONTHS, model_factory=default_model,
             seed: int = 0, progress=None) -> dict:
    """Walk-forward predictions, trades and scores for both holds, plus the random-picks control."""
    out = {"engines": [], "ic": {}, "deciles": {}}
    rng = np.random.default_rng(seed)
    for name, label in LABELS.items():
        pred = walk_forward(rows, label, train_months, model_factory, progress)
        tested = pred.notna()
        days = sorted(rows.loc[tested, "day"].unique())
        if not days:
            continue
        oos_start = days[int(len(days) * (1 - OOS_FRAC))]
        out["oos_start"], out["span"] = oos_start, (days[0], days[-1])
        ic = rank_ic(rows[tested], pred[tested], label)
        out["ic"][name] = (float(ic[ic.index < oos_start].mean()), float(ic[ic.index >= oos_start].mean()))
        oos = tested & (rows["day"] >= oos_start)
        dec = pd.qcut(pred[oos].rank(method="first"), 10, labels=False)
        out["deciles"][name] = rows.loc[oos, label].groupby(dec.to_numpy()).mean().round(3).tolist()
        noise = pd.Series(np.where(tested, rng.permutation(pred.fillna(0).to_numpy()), np.nan), index=rows.index)
        for eng, p in ((f"Learner ({name})", pred), (f"Random picks ({name})", noise)):
            trades = select(rows, p, label)
            for notional in NOTIONALS:
                out["engines"].append(dict(engine=eng, notional=notional, **score_engine(trades, settings, oos_start, notional)))
    return out


# --------------------------------------------------------------------------- report
def render(res: dict, n_syms: int, n_rows: int) -> str:
    f = lambda x, d=2: "-" if x != x else ("inf" if x == float("inf") else f"{x:+.{d}f}")
    a, b = res.get("span", ("", ""))
    L = [f"# Learner: walk-forward machine learning on NSE 5-minute bars (trading {a} to {b})", "",
         f"{n_syms} stocks, tier A days, {n_rows:,} candidate rows (stock x decision time). Each month's model is "
         f"trained on the {TRAIN_MONTHS} months before it. Long above +{HURDLE:.2f}% predicted, short below "
         f"-{HURDLE:.2f}%, at most {PER_SLOT} each per decision time, one trade per stock per day. "
         f"Angel One charges plus slippage. Out of sample for the rules: {res.get('oos_start', '-')} on.", "",
         "| engine | size | trades first / last | long % | gross % | cost % | net % first | net % last | win % "
         "| PF | net % @10bp | Rs last | rules 1-6 | passes |", "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in res["engines"]:
        marks = "".join("✓" if x else "✗" for x in r["rules"])
        L.append(f"| {r['engine']} | Rs {r['notional']:,.0f} | {r['trades_in']} / {r['trades_out']} | {f(r['long_share'], 0)} "
                 f"| {f(r['gross_out'])} | {f(r['cost_out'])} | {f(r['net_in'])} | {f(r['net_out'])} | {f(r['win_out'], 1)} "
                 f"| {f(r['pf_out'])} | {f(r['net_out_10bp'])} | {r['rupees_out']:,.0f} | {marks} | "
                 f"{'**yes**' if r['passes'] else 'no'} |")
    L += ["", "Rules (last 40%): 1 net >= +0.30% · 2 >= 60 trades · 3 PF > 1.3 · 4 last >= half of first · "
          "5 rules 1 and 3 at 10 bp · 6 no month > 40% of profit.", "",
          "## Does the model rank stocks at all?", "",
          "Rank IC: correlation between the predicted and the actual order of stocks at each decision time "
          "(0 = no skill; 0.02-0.05 is typical of a real but small signal).", "",
          "| hold | IC first 60% | IC last 40% | actual gross % by prediction decile, last 40% (lowest to highest) |",
          "|---|---|---|---|"]
    for name, (i1, i2) in res["ic"].items():
        L.append(f"| {name} | {f(i1, 3)} | {f(i2, 3)} | {' · '.join(f'{x:+.3f}' for x in res['deciles'][name])} |")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/intraday.sqlite3")
    ap.add_argument("--history", default="data/history.sqlite3")
    ap.add_argument("--universe", default="src/axon/data/universe.csv")
    ap.add_argument("--start", default="2020-01-01")
    ap.add_argument("--end", default="")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)
    from axon.universe import load_universe
    settings = load_settings()
    sectors = {i.symbol: i.sector for i in load_universe(Path(a.universe)) if i.sector}
    load = sqlite_loader(a.db)
    syms = load.symbols()
    prog = lambda stage, k, n, s: print(f"\r{stage} {k}/{n} {s:<16}", end="", flush=True)
    rows = build_rows(load, syms, settings.tiers.tier_a_min, sectors, nifty_regime(a.history), a.start, a.end, prog)
    print()
    res = evaluate(rows, settings, progress=prog)
    print()
    path = Path(a.out) / f"learner_backtest_{date.today():%Y-%m-%d}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(res, len(syms), len(rows)), encoding="utf-8")
    print(f"Saved {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
