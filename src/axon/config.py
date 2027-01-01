"""All settings in one place. Rules are percentages, R-multiples or shares of liquidity,
never rupee amounts (spec: design principles for scale).

Every value can be overridden with an AXON_* environment variable. Safety ceilings
(order rate, brake levels) can only be made stricter, never looser.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional

from axon.models import Part

PACKAGE_DIR = Path(__file__).resolve().parent
DATA_DIR = PACKAGE_DIR / "data"


def _f(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


def _i(name: str, default: int) -> int:
    return int(_f(name, default))


def _s(name: str, default: str) -> str:
    raw = os.getenv(name)
    return default if raw is None or raw.strip() == "" else raw.strip()


def _b(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


# Hard ceiling from the compliance checklist: never more than 2 orders a second.
# An environment variable may lower this, never raise it.
MAX_ORDERS_PER_SECOND_CEILING = 2.0


@dataclass(frozen=True)
class LiquidityTiers:
    # 20-day median daily traded value, in rupees (spec starting values)
    tier_a_min: float = 50e7   # ₹50 crore
    tier_b_min: float = 5e7    # ₹5 crore
    tier_c_min: float = 50e5   # ₹50 lakh


@dataclass(frozen=True)
class IntradayRules:
    entry_start: str = "09:30"
    entry_end: str = "13:00"
    forced_exit: str = "14:45"
    stop_atr: float = 1.5
    stop_max_pct: float = 1.0       # stop at most this % below the buy price (owner 30 Dec 2026: no trade loses
                                    # more than 1% of the money in it; research/stop_pct.py; 0 = the ATR stop alone)
    target_atr: float = 2.0
    use_target: bool = False        # sell at the 2 ATR target? Owner 31 Dec 2026: no. Intraday holds winners and
                                    # sells on a 5-minute close below VWAP, the stop or 14:45, in every book
                                    # (paper equals LIVE; research/intraday_hold_winners.py: -0.37% vs -0.38% a trade)
    movers: bool = True             # also trade stocks outside the list that are moving today (owner 31 Dec 2026;
                                    # axon/movers.py: >= Rs 5 crore traded so far, 5x normal pace); every book
    take_profit_pct: float = 0.0    # per trade: sell all once up this % on entry (0 = off; see the research note)
    daily_profit_lock_pct: float = 5.0  # the day's intraday P&L reaches 5% of the intraday allocation: close
                                        # everything and stop for the day (owner's rule, 15 Dec 2026; 0 = off)
    atr_period: int = 14
    risk_pct: float = 0.25          # % of total capital per trade
    adtv_cap_pct: float = 0.25      # capacity: at most 0.25% of the stock's ADTV
    capital_cap_pct: float = 2.5    # % of total capital per position: 4 fit in the 10% sleeve at once
    max_trades_per_day: int = 0     # 0 = no limit (paper phase, 27 Nov 2026; was 3). The money in the
                                    # 10% allocation and the daily loss stop still limit the day
    daily_loss_stop_pct: float = 1.0  # % of total capital
    max_vix: float = 20.0           # review fix: the spec names India VIX but no level
    cost_test: bool = True          # False: the PAPER book takes intraday trades that fail the cost
                                    # test (owner, 17 Dec 2026); each one is still logged. LIVE always tests
    pass_test_trades: int = 60
    lucky_days_excluded: int = 3    # result must survive removing the best 3 days


@dataclass(frozen=True)
class Playbook:
    """The daily playbook (agent charter, owner 31 Dec 2026), for swing and intraday in the paper
    and LIVE books. The lab book and backtests do not use it. Owner, 31 Dec 2026: off ("turn off the
    playbook so paper intraday trades"); AXON_PLAYBOOK=true turns it on."""

    on: bool = False
    intraday_start: str = "09:20"   # the main window for new intraday trades
    intraday_end: str = "11:00"
    max_intraday_trades: int = 3    # new intraday trades a day
    a_grade_multiple: float = 3.0   # A-grade: expected net (Research's tested edge x size) >= 3x round-trip cost
    max_risk_pct: float = 0.5       # each trade risks at most 0.5% of capital
    daily_stop_pct: float = 1.0     # swing + intraday down 1% of capital today: no new trades today
    protect_at_pct: float = 0.5     # up 0.5% today (the goal): new trades at half size ...
    protect_floor_pct: float = 0.25  # ... and once back to +0.25%, no more new trades today
    ceiling_pct: float = 20.0       # up 20% today: no new trades (replaces the 5% profit lock)
    half_after_losing_days: int = 2  # this many losing days in a row: the next day at half size
    leverage: float = 1.0           # 1x until the owner approves a step up the ladder


@dataclass(frozen=True)
class OrbRules:
    """5-minute opening-range breakout on stocks in play (Zarattini, Barbon and Aziz, 2024).
    The paper's rules, with the session times moved to NSE. Sizing, the trade limit, the cost
    test and the daily loss stop come from IntradayRules, as for every intraday strategy."""

    lookback_days: int = 14         # relative volume and ATR: the previous 14 trading days
    min_rvol: float = 1.0           # opening-range turnover at least the 14-day average
    top: int = 5                    # most in play first; the paper's 20 of 7,000 stocks, scaled down
    stop_atr: float = 0.10          # stop 10% of the 14-day ATR from the entry price
    entry_end: str = "15:00"        # the paper allows a breakout at any time in the session
    forced_exit: str = "15:15"      # held to the close; 15:15 is before Angel One's intraday square-off
    gap_skip_pct: float = 25.0      # an overnight gap this large is a corporate action: skip 14 days
    take_profit_pct: float = 0.0    # per trade: sell all once up this % on entry (0 = off)


@dataclass(frozen=True)
class SwingRules:
    """Part 2: swing trend (spec rules)."""

    decision_time: str = "15:15"     # daily decisions on the near-close price (review fix)
    sma_fast: int = 20
    sma_mid: int = 50
    sma_slow: int = 200
    pullback_lookback: int = 5       # sessions in which the pullback to the 20-day average must happen
    pullback_tolerance_pct: float = 1.0  # a low within 1% above the 20-day average counts as a touch
    atr_period: int = 14
    stop_atr: float = 3.0            # spec said 2.0; 3.0 from research (docs/research/2026-11-22-...)
    stop_max_pct: float = 0.0        # stop at most this % below the buy price (0 = off). Not used for swing:
                                     # at 1% the cost test blocks every trade, at 2% it loses (research/stop_pct.py)
    risk_pct: float = 1.0            # % of total capital per trade (owner 30 Dec 2026: max 1%; was 0.75)
    adtv_cap_pct: float = 1.0        # capacity: at most 1% of the stock's ADTV
    capital_cap_pct: float = 3.0     # % of total capital per position: 6 fit in the 20% sleeve (was 10.0)
    target_r_low: float = 2.0        # 2R when costs are under 0.1R ...
    target_r_high: float = 3.0       # ... rising to 3R when costs approach 0.2R
    cost_r_low: float = 0.1
    cost_r_high: float = 0.2
    target_pct: float = 0.0          # research only: sell half at this % gain instead of the R target (0 = off)
    take_profit_pct: float = 0.0     # per trade: sell all once up this % on entry (0 = off); checked before the
                                     # half-sale target. Backtest mixed: docs/research/2026-12-15-profit-targets-5pct.md
    daily_profit_lock_pct: float = 5.0  # the day's swing P&L reaches 5% of the swing allocation: sell every swing
                                        # position and stop for the day (owner's rule, 15 Dec 2026; 0 = off)
    time_stop_days: int = 15         # trading days
    # the owner's rule (30 Dec 2026): "if it steadily grows do not sell; if it grows to 110 and
    # steadily declines, sell". hold_winners: no half sale at the R target and no time stop while
    # the price is above entry and above its 20-day average. Once the highest close since entry
    # is up trail_start_pct, a fall of trail_pct from that high sells everything (0 = a close
    # under the 20-day average instead). AXON_SWING_HOLD_WINNERS=false and AXON_SWING_TRAIL_START_PCT=0
    # bring back the rules before 30 Dec (half at 2-3R, 15-day time stop)
    hold_winners: bool = True        # adopted 30 Dec 2026: research/swing_hold_winners.py
    trail_start_pct: float = 10.0
    trail_pct: float = 5.0
    # swing variant E, adopted 22 Nov 2026 after the in- and out-of-sample backtests in
    # docs/research/2026-11-22-swing-and-core-mix.md; the spec's original rules are
    # stop_atr=2.0, require_ma_stack=false, near_high_pct=0
    require_ma_stack: bool = True    # also require the 50-day average above the 200-day (research: on)
    near_high_pct: float = 10.0      # also require the price within this % of its 52-week high (0 = off)
    max_open: int = 0                # 0 = no limit (paper phase, 27 Nov 2026; was 10)
    max_per_sector: int = 0          # 0 = no limit (paper phase, 27 Nov 2026; was 3)
    pass_test_trades: int = 30
    daily_history_days: int = 260


@dataclass(frozen=True)
class CoreRules:
    """Part 1: core compounder (spec rules)."""

    decision_time: str = "10:00"     # one core decision a day
    equity_pct: float = 50.0         # asset mix within the core: 50/25/25 adopted 22 Nov 2026 (spec said
    gold_pct: float = 25.0           # 70/15/15, which fell 18.8% in 2020; 50/25/25 held 14.4%, see
    debt_pct: float = 25.0           # docs/research/2026-11-22-swing-and-core-mix.md)
    drift_points: float = 5.0        # rebalance when any asset drifts 5 points ...
    rebalance_days: int = 365        # ... or once a year
    next50_share_pct: float = 0.0    # share of the ETF equity in the Nifty Next 50 ETF (optional)
    min_roe_pct: float = 15.0        # fundamental screen
    max_debt_to_equity: float = 0.5
    min_revenue_growth_3y_pct: float = 10.0
    require_5y_profits: bool = True  # screen: positive EPS in each of the last 5 fiscal years (eps_min_5y > 0;
                                     # Buffett's consistent earning power, added 16 Dec 2026)
    quality_on_discount: bool = True  # a NEW stock buy also needs P/E below its own 10-year median and at most
    max_pe_new_buy: float = 40.0      # max_pe_new_buy (owner's "buy low", 16 Dec 2026; docs/research/2026-12-16-buy-low.md);
                                      # held stocks are kept; otherwise the money stays in the Nifty ETF
    stock_cost_max_pct: float = 0.5  # a stock is bought only if round-trip costs <= 0.5% of the position
    order_cost_max_pct: float = 0.5  # any core order waits until its costs are <= 0.5% of its value
    min_stocks: int = 15             # 15-30 stocks at full scale
    max_stocks: int = 30
    max_stock_pct: float = 10.0      # % of the core per stock
    max_sector_pct: float = 25.0
    max_mid_pct: float = 30.0
    max_small_pct: float = 20.0
    adtv_cap_pct: float = 2.0        # capacity: one position at most 2% of ADTV
    tier_c_tranches: int = 3         # tier C stocks are bought over at least 3 days
    small_cap_limit_pct: float = 0.5  # small caps use limit orders this far from the quote
    crash_first_pct: float = 20.0    # Nifty 20% below peak: a third of the debt into equity
    crash_second_pct: float = 30.0   # 30% below: another third
    fundamentals_max_age_days: int = 135
    nifty_history_days: int = 750


@dataclass(frozen=True)
class Brakes:
    halve_risk_at: float = 8.0
    no_new_entries_at: float = 12.0
    close_satellites_at: float = 15.0


@dataclass(frozen=True)
class CostSchedule:
    """Angel One equity charges. Defaults as understood on 21 Nov 2026; verify against
    Angel One's charges page. The cost ledger replaces estimates with measured figures."""

    brokerage_pct: float = 0.1          # % of order value ...
    brokerage_cap: float = 20.0         # ... capped at ₹20 per executed order ...
    brokerage_min: float = 5.0          # ... with a ₹5 minimum (spec source)
    stt_delivery_pct: float = 0.1       # buy and sell
    stt_intraday_sell_pct: float = 0.025
    exchange_txn_pct_nse: float = 0.00297
    exchange_txn_pct_bse: float = 0.00375
    sebi_fee_pct: float = 0.0001        # ₹10 per crore
    stamp_delivery_buy_pct: float = 0.015
    stamp_intraday_buy_pct: float = 0.003
    gst_pct: float = 18.0               # on brokerage + exchange + SEBI fees
    dp_charge: float = 20.0             # per scrip sold from demat, plus GST
    slippage_pct: float = 0.05          # per side, until 50 measured orders exist
    max_cost_to_risk: float = 0.20      # cost test: round trip <= 20% of planned risk
    measured_after_orders: int = 50


@dataclass(frozen=True)
class TaxRates:
    """Estimated tax counted as a cost in pass tests. Confirm treatment with a CA."""

    intraday_pct: float = 30.0   # speculative income at slab rate; set your own slab
    stcg_pct: float = 20.0
    ltcg_pct: float = 12.5


@dataclass(frozen=True)
class Settings:
    db_path: Path
    capital_split: Dict[Part, float]
    tiers: LiquidityTiers
    intraday: IntradayRules
    brakes: Brakes
    costs: CostSchedule
    tax: TaxRates
    swing: SwingRules
    core: CoreRules
    monthly_income: float            # take-home pay per month, for the savings rate (0 = unknown)
    payday: int                      # day of the month new savings arrive (0 = no reminder)
    paper_run_days: int              # core and swing need this long on paper before LIVE
    cycle_minutes: int
    stale_after_seconds: int
    max_orders_per_second: float
    one_position_per_stock_across_parts: bool
    restricted_symbols: frozenset
    nifty_token: str
    vix_token: str
    algo_id: str
    static_ip: str
    backup_static_ip: str
    telegram_token: str
    telegram_chat_id: str
    reports_dir: Path
    universe_file: Path
    holidays_file: Path
    surveillance_file: Path
    core_assets_file: Path
    fundamentals_file: Path
    extra: dict = field(default_factory=dict)
    live_stream: bool = True         # 5-minute bars from Angel One's live feed (False: price history requests)
    price_watch: bool = True         # stops and targets checked on every live price, not only each cycle
    nifty_move_pct: float = 1.0      # a Nifty 50 move this size inside nifty_move_minutes sends a message
    nifty_move_minutes: int = 5      # (information only; no trading rule)
    deadman_url: str = ""            # the outside still-alive check's address (axon/deadman.py); "" = off
    intraday_strategy: str = "vwap"  # "vwap" (VWAP momentum) or "orb" (opening-range breakout)
    orb: OrbRules = field(default_factory=OrbRules)
    lab: bool = True                 # the lab book: every signal, no limits (axon/lab.py)
    lab_db_path: Optional[Path] = None  # default: lab.sqlite3 next to the ledger
    events_file: Path = DATA_DIR / "events.csv"  # known-event calendar (axon/events.py)
    event_filter: bool = True        # skip new swing/intraday entries around known events
    # Owner, 24 Dec 2026: the money limits (intraday 1% day loss stop, daily profit lock,
    # drawdown brakes) are LIVE values. In paper they only alert; paper keeps trading.
    paper_money_stops: bool = False
    # top picks sized up, paper only (owner 30 Dec 2026: "take calculated risk"): the strongest
    # top_pick_n signals of a cycle get top_pick_size x the usual size (risk, position and ADTV caps);
    # it turns itself off once the peer review shows the top picks not beating the other signals
    top_pick_size: float = 1.5
    top_pick_n: int = 5
    # Backlog 6 (24 Dec 2026): in paper, Risk lifts an alarm halt itself once its all-clear holds
    # (LIVE still needs the owner's /clear). 24 Dec: one slow cycle stopped paper from 09:45.
    paper_alarm_auto_clear: bool = True
    # Agent charter (owner 31 Dec 2026): paper equals LIVE. While True, every paper-only setting
    # above (paper_money_stops off, the intraday cost-test waiver, tier B, the alarm auto-clear,
    # top picks at 1.5x) is ignored and paper runs LIVE's rules. Broad testing is the lab book's job.
    paper_equals_live: bool = True
    # Owner exception to paper equals LIVE (1 Jan 2027, "allow tier B stocks in paper intraday
    # again"): the PAPER book's intraday may trade tier B (>= tier_b_min, not under surveillance)
    # as well as tier A. LIVE intraday still needs tier A. Listed by axon/parity.py as an owner
    # exception (a note at the morning start), not as a difference (which would be a level 2 alarm).
    paper_tier_b: bool = True
    playbook: Playbook = field(default_factory=Playbook)
    approval_pin_hash: str = ""       # the owner's /approve PIN, hashed (python -m axon hash-pin); "" = approvals refused
    results_lookahead_days: int = 5  # swing: no new entry this many trading days before results
    # intraday's own, wider stock list (owner, 17 Dec 2026): top N of NSE + BSE by traded value,
    # rebuilt nightly by axon/universe_builder.py. None = intraday uses universe_file like swing
    intraday_universe_file: Optional[Path] = None
    intraday_universe_top: int = 1000
    # the market list (29 Dec 2026): top N of NSE + BSE streamed for the monitor's Market page
    # (watching only; trading lists unchanged). Angel One's feed takes 3 x 1,000; 0 = off
    market_list_top: int = 2900
    # swing's own list (owner, 29 Dec 2026: "all the stocks in consideration"): every stock on the
    # market list, with NSE sectors, written next to it each night (axon/universe_builder.py). The
    # 72 stocks of universe_file are always in it. None = swing uses universe_file
    swing_universe_file: Optional[Path] = None
    # every swing stock's daily candles, fetched each night after 16:00 (`python -m axon daily-store`),
    # so the 08:45 refresh and the 15:15 decision need no price-history request for them
    daily_store_path: Optional[Path] = None
    intraday_min_tier: str = "A"     # "B": the PAPER book's intraday may also trade tier B (>= tier_b_min);
                                     # LIVE intraday always needs tier A
    market_files_dir: Path = Path("data/market_files")  # downloaded NSE/BSE daily files, Angel One list
    feed_bars_dir: Path = Path("data/feed_bars")  # the live feed's bars, saved every minute for a restart
    # NSE's ASM/GSM/ESM lists, downloaded at 08:40 (axon/surveillance.py); used with surveillance_file
    surveillance_nse_file: Path = Path("data/surveillance_nse.txt")
    # Compliance (base scope section 10): LIVE orders only from a family member's own Angel One
    # account. The client ids allowed, e.g. AXON_FAMILY_CLIENT_IDS=A123,B456; empty = no LIVE orders.
    family_client_ids: frozenset = frozenset()
    records_dir: Path = Path("records")  # Compliance's daily archive of orders and the message board
    records_keep_years: int = 5          # SEBI: algo order records are kept at least five years
    backup_dir: Optional[Path] = None    # nightly database copies; default data/backup (axon/backup.py)
    release_gate: bool = True            # Supervisor: LIVE orders only on code whose tests passed
    nse_feeds: bool = True               # Data: NSE FII/DII flows and filings after the close


INTRADAY_STRATEGIES = ("vwap", "orb")


def _tier(value: str) -> str:
    v = value.strip().upper()
    if v not in ("A", "B"):
        raise ValueError(f"AXON_INTRADAY_MIN_TIER must be A or B, not {value!r}")
    return v


def _swing_list(raw: str, intraday_file: str) -> Optional[Path]:
    """AXON_SWING_UNIVERSE_FILE, "off", or (unset) swing_universe.csv next to the intraday list."""
    if raw.strip().lower() == "off":
        return None
    if raw.strip():
        return Path(raw.strip())
    return Path(intraday_file).with_name("swing_universe.csv") if intraday_file else None


def _capital_split(raw: str) -> Dict[Part, float]:
    """"core/swing/intraday" percentages, e.g. "70/20/10" (default) or "0/100/100".

    Swing and intraday may each go up to 100% because they share the cash: intraday is out of
    the market by its forced exit (14:45), and swing decides at 15:15. Neither can share with the
    core, which holds its money overnight, so core + swing and core + intraday must each be
    <= 100. Every buy is also capped by the book's free cash (RiskEngine.sleeve_room)."""
    bits = [b.strip() for b in raw.replace(",", "/").split("/")]
    try:
        core, swing, intraday = (float(b) for b in bits)
    except ValueError:
        raise ValueError(f"AXON_CAPITAL_SPLIT must be core/swing/intraday percentages like 70/20/10, not {raw!r}")
    if not all(0 <= x <= 100 for x in (core, swing, intraday)) or core + swing > 100 or core + intraday > 100:
        raise ValueError(f"AXON_CAPITAL_SPLIT {raw!r}: each 0-100, and core + swing and core + intraday "
                         f"each at most 100")
    return {Part.CORE: core, Part.SWING: swing, Part.INTRADAY: intraday}


def _intraday_strategy(value: str) -> str:
    v = value.strip().lower()
    if v not in INTRADAY_STRATEGIES:
        raise ValueError(f"AXON_INTRADAY_STRATEGY must be one of {', '.join(INTRADAY_STRATEGIES)}, not {value!r}")
    return v


def load_settings() -> Settings:
    rate = min(_f("AXON_MAX_ORDERS_PER_SECOND", MAX_ORDERS_PER_SECOND_CEILING), MAX_ORDERS_PER_SECOND_CEILING)
    brakes = Brakes(
        halve_risk_at=min(_f("AXON_BRAKE_HALVE_RISK_PCT", 8.0), 8.0),
        no_new_entries_at=min(_f("AXON_BRAKE_NO_ENTRIES_PCT", 12.0), 12.0),
        close_satellites_at=min(_f("AXON_BRAKE_CLOSE_PCT", 15.0), 15.0),
    )
    intraday = IntradayRules(
        max_vix=_f("AXON_INTRADAY_MAX_VIX", 20.0),
        risk_pct=_f("AXON_INTRADAY_RISK_PCT", 0.25),
        capital_cap_pct=_f("AXON_INTRADAY_POSITION_CAP_PCT", 2.5),
        stop_max_pct=_f("AXON_INTRADAY_STOP_MAX_PCT", 1.0),
        use_target=_b("AXON_INTRADAY_TARGET", False),
        movers=_b("AXON_INTRADAY_MOVERS", True),
        max_trades_per_day=_i("AXON_INTRADAY_MAX_TRADES", 0),
        take_profit_pct=_f("AXON_TAKE_PROFIT_PCT", 0.0),
        daily_profit_lock_pct=_f("AXON_DAILY_PROFIT_LOCK_PCT", 5.0),
        cost_test=_b("AXON_INTRADAY_COST_TEST", True),
    )
    restricted = frozenset(
        s.strip().upper() for s in os.getenv("AXON_RESTRICTED_SYMBOLS", "").split(",") if s.strip()
    )
    return Settings(
        db_path=Path(_s("AXON_DB_PATH", "data/axon.sqlite3")),
        # 70/20/10 from 15 Dec 2026 (was 60/30/10): swing cut to 20% at the owner's direction, the 10%
        # to the core; out of sample 2022-26 it returned 10.7% a year against 9.3% (reports/
        # allocation_backtest_2026-12-15.md). Intraday stays 10%: its allocation never limited a trade.
        # AXON_CAPITAL_SPLIT overrides it (17 Dec 2026: the owner set 0/100/100 for the paper book).
        capital_split=_capital_split(_s("AXON_CAPITAL_SPLIT", "70/20/10")),
        tiers=LiquidityTiers(
            tier_a_min=_f("AXON_TIER_A_MIN", 50e7),
            tier_b_min=_f("AXON_TIER_B_MIN", 5e7),
            tier_c_min=_f("AXON_TIER_C_MIN", 50e5),
        ),
        intraday=intraday,
        brakes=brakes,
        costs=CostSchedule(slippage_pct=_f("AXON_SLIPPAGE_PCT", 0.05)),
        tax=TaxRates(intraday_pct=_f("AXON_TAX_INTRADAY_PCT", 30.0)),
        swing=SwingRules(
            decision_time=_s("AXON_SWING_DECISION_TIME", "15:15"),
            risk_pct=_f("AXON_SWING_RISK_PCT", 1.0),
            capital_cap_pct=_f("AXON_SWING_POSITION_CAP_PCT", 3.0),
            stop_max_pct=_f("AXON_SWING_STOP_MAX_PCT", 0.0),
            max_open=_i("AXON_SWING_MAX_OPEN", 0),
            max_per_sector=_i("AXON_SWING_MAX_PER_SECTOR", 0),
            take_profit_pct=_f("AXON_TAKE_PROFIT_PCT", 0.0),
            daily_profit_lock_pct=_f("AXON_DAILY_PROFIT_LOCK_PCT", 5.0),
            hold_winners=_b("AXON_SWING_HOLD_WINNERS", True),
            trail_start_pct=_f("AXON_SWING_TRAIL_START_PCT", 10.0),
            trail_pct=_f("AXON_SWING_TRAIL_PCT", 5.0),
        ),
        core=CoreRules(
            decision_time=_s("AXON_CORE_DECISION_TIME", "10:00"),
            next50_share_pct=_f("AXON_CORE_NEXT50_SHARE_PCT", 0.0),
        ),
        monthly_income=_f("AXON_MONTHLY_INCOME", 0.0),
        payday=_i("AXON_PAYDAY", 0),
        paper_run_days=_i("AXON_PAPER_RUN_DAYS", 60),
        cycle_minutes=_i("AXON_CYCLE_MINUTES", 5),
        stale_after_seconds=_i("AXON_STALE_AFTER_SECONDS", 600),
        live_stream=_b("AXON_STREAM", True),
        price_watch=_b("AXON_PRICE_WATCH", True),
        nifty_move_pct=_f("AXON_NIFTY_MOVE_PCT", 1.0),
        nifty_move_minutes=_i("AXON_NIFTY_MOVE_MINUTES", 5),
        deadman_url=_s("AXON_DEADMAN_URL", ""),
        intraday_strategy=_intraday_strategy(_s("AXON_INTRADAY_STRATEGY", "vwap")),
        lab=_b("AXON_LAB", True),
        lab_db_path=Path(_s("AXON_LAB_DB_PATH", "")) if _s("AXON_LAB_DB_PATH", "") else None,
        orb=OrbRules(stop_atr=_f("AXON_ORB_STOP_ATR", 0.10), top=_i("AXON_ORB_TOP", 5),
                    take_profit_pct=_f("AXON_TAKE_PROFIT_PCT", 0.0)),
        max_orders_per_second=rate,
        one_position_per_stock_across_parts=_b("AXON_ONE_POSITION_ACROSS_PARTS", True),
        restricted_symbols=restricted,
        nifty_token=_s("AXON_NIFTY_TOKEN", "99926000"),
        vix_token=_s("AXON_VIX_TOKEN", "99926017"),
        algo_id=_s("AXON_ALGO_ID", ""),
        static_ip=_s("AXON_STATIC_IP", ""),
        backup_static_ip=_s("AXON_BACKUP_STATIC_IP", ""),
        telegram_token=_s("TELEGRAM_BOT_TOKEN", ""),
        telegram_chat_id=_s("TELEGRAM_CHAT_ID", ""),
        reports_dir=Path(_s("AXON_REPORTS_DIR", "reports")),
        universe_file=Path(_s("AXON_UNIVERSE_FILE", str(DATA_DIR / "universe.csv"))),
        intraday_universe_file=Path(_s("AXON_INTRADAY_UNIVERSE_FILE", "")) if _s("AXON_INTRADAY_UNIVERSE_FILE", "") else None,
        intraday_universe_top=_i("AXON_INTRADAY_UNIVERSE_TOP", 1000),
        market_list_top=_i("AXON_MARKET_LIST_TOP", 2900),
        swing_universe_file=_swing_list(_s("AXON_SWING_UNIVERSE_FILE", ""), _s("AXON_INTRADAY_UNIVERSE_FILE", "")),
        daily_store_path=None if _s("AXON_DAILY_STORE", "data/daily_all.sqlite3").lower() in {"", "off"}
        else Path(_s("AXON_DAILY_STORE", "data/daily_all.sqlite3")),
        intraday_min_tier=_tier(_s("AXON_INTRADAY_MIN_TIER", "A")),
        holidays_file=Path(_s("AXON_HOLIDAYS_FILE", str(DATA_DIR / "nse_holidays.csv"))),
        surveillance_file=Path(_s("AXON_SURVEILLANCE_FILE", str(DATA_DIR / "surveillance.txt"))),
        core_assets_file=Path(_s("AXON_CORE_ASSETS_FILE", str(DATA_DIR / "core_assets.csv"))),
        fundamentals_file=Path(_s("AXON_FUNDAMENTALS_FILE", str(DATA_DIR / "fundamentals.csv"))),
        events_file=Path(_s("AXON_EVENTS_FILE", str(DATA_DIR / "events.csv"))),
        event_filter=_b("AXON_EVENT_FILTER", True),
        paper_money_stops=_b("AXON_PAPER_MONEY_STOPS", False),
        top_pick_size=min(max(_f("AXON_TOP_PICK_SIZE", 1.5), 1.0), 2.0),
        top_pick_n=_i("AXON_TOP_PICK_N", 5),
        paper_alarm_auto_clear=_b("AXON_PAPER_ALARM_AUTO_CLEAR", True),
        paper_equals_live=_b("AXON_PAPER_EQUALS_LIVE", True),
        paper_tier_b=_b("AXON_PAPER_TIER_B", True),
        approval_pin_hash=_s("AXON_APPROVAL_PIN_HASH", ""),
        playbook=Playbook(on=_b("AXON_PLAYBOOK", False)),
        results_lookahead_days=_i("AXON_RESULTS_LOOKAHEAD_DAYS", 5),
        family_client_ids=frozenset(s.strip().upper() for s in os.getenv("AXON_FAMILY_CLIENT_IDS", "").split(",")
                                    if s.strip()),
        records_dir=Path(_s("AXON_RECORDS_DIR", "records")),
        backup_dir=Path(_s("AXON_BACKUP_DIR", "")) if _s("AXON_BACKUP_DIR", "") else None,
        release_gate=_b("AXON_RELEASE_GATE", True),
        nse_feeds=_b("AXON_NSE_FEEDS", True),
    )
