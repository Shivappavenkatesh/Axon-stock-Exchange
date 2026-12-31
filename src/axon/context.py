"""Wires settings, ledger, data sources, brokers and strategies together. The scheduler,
the web app, the CLI and the tests all build the system through here, so the tested code
path is the one that trades (finding 4)."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from axon.alerts import Alerter
from axon.broker.base import RateLimiter
from axon.broker.paper import PaperBroker
from axon.clock import IST, TradingCalendar
from axon.config import Settings, load_settings
from axon.costs import CostModel
from axon.engine import Engine
from axon.events import EventCalendar
from axon.nse_feeds import RESULTS_CALENDAR
from axon.ledger import Ledger
from axon.market_data import BrokerMarketData, RandomMarketData
from axon.models import Mode, Part
from axon.strategies.core import load_core_assets
from axon.strategies.intraday_vwap import IntradayVwapStrategy
from axon.strategies.swing_trend import SwingTrendStrategy
from axon.universe import load_universe
from axon.surveillance import load as load_surveillance

log = logging.getLogger(__name__)


@dataclass
class Axon:
    settings: Settings
    ledger: Ledger
    calendar: TradingCalendar
    alerter: Alerter
    engine: Engine
    _angel: Optional[object] = None
    stream_enabled: bool = False      # the live feed (settings.live_stream, and real Angel One data)
    _stream: Optional[object] = None
    _prices: Optional[object] = None  # the Market page snapshot writer (axon/live_prices.py)
    feed_names: Optional[dict] = None  # token -> (symbol, name) of every stock on the live feed
    _market: Optional[object] = None
    orb_planner: Optional[object] = None  # the opening-range setups, when intraday runs that strategy
    agents: Optional[object] = None       # the eight agents and their message board (axon/agents.py)

    def angel(self):
        """One Angel One client (one API key), created only when PAPER or LIVE needs it."""
        if self._angel is None:
            from axon.broker.angel_one import AngelOneClient

            self._angel = AngelOneClient.from_env(algo_id=self.settings.algo_id, static_ip=self.settings.static_ip,
                                                  backup_static_ip=self.settings.backup_static_ip)
            self._angel.rate = RateLimiter(self.settings.max_orders_per_second)
        return self._angel

    def market_data(self):
        """The PAPER/LIVE data source: Angel One, with the live feed in front of the 5-minute history."""
        if self._market is None:
            base = BrokerMarketData(self.angel())
            if self.stream_enabled:
                from axon.stream import StreamingMarketData

                base = StreamingMarketData(base, lambda: self._stream)
            self._market = base
        return self._market

    def start_stream(self) -> bool:
        """Start the live feed (idempotent). False when it is switched off."""
        if not self.stream_enabled:
            return False
        if self._stream is None:
            from axon.feed_journal import BarJournal
            from axon.stream import FeedGroup, angel_feed

            from axon.live_prices import PriceSnapshot, snapshot_path

            listed = [i for i in self.engine.universe + self.engine.intraday_universe if i.exchange == "NSE" and i.token]
            names = {i.token: (i.symbol, "") for i in listed}
            watch = self.make_price_watch()
            extra = [str(self.settings.nifty_token)] if watch is not None else []
            tokens = market_feed_tokens(sorted(names), self.market_list(), names, len(extra))
            self._stream = FeedGroup.of(angel_feed(self.angel()), tokens,
                                        journal=BarJournal(self.settings.feed_bars_dir), extra=extra)
            if watch is not None:
                self._stream.builder.listeners.append(watch.on_tick)
            self._prices = PriceSnapshot(snapshot_path(self.settings.feed_bars_dir), self._stream.builder, names)
            self.feed_names = names
            self.engine.movers = self.make_movers()
            self.engine.today = self.make_today()
        self._stream.start()
        self._prices.start()
        md = self.market_data()
        if hasattr(md, "start_backfill"):
            md.start_backfill()  # a late start's morning bars, fetched in the background
        return True

    def make_movers(self):
        """Stocks outside the lists moving today (axon/movers.py), from the live feed: for the lab."""
        from axon.movers import find

        def movers(now, exclude):
            names = self.feed_names or {}
            stats = self._stream.builder.day_stats(now.astimezone(IST).date()) if self._stream is not None else {}
            normals = self.ledger.latest_adtvs([s for s, _ in names.values() if s])
            return find(stats, names, normals, now, exclude=exclude)

        return movers

    def make_today(self):
        """symbol -> its move today (%), traded value so far and pace against normal, from the feed."""
        from axon.movers import pace, traded_value

        def today(now):
            names = self.feed_names or {}
            stats = self._stream.builder.day_stats(now.astimezone(IST).date()) if self._stream is not None else {}
            normals = self.ledger.latest_adtvs([s for s, _ in names.values() if s])
            out = {}
            for token, (price, _ts, prev, volume, vwap) in stats.items():
                sym = names.get(str(token), ("", ""))[0]
                if not sym:
                    continue
                value = traded_value(volume, vwap, price)
                out[sym] = {"change": (price / prev - 1) * 100 if prev else None, "value": value,
                            "pace": pace(value, normals.get(sym), now)}
            return out

        return today

    def market_list(self):
        """The market list's (symbol, token, name) in rank order; [] when it is off or not built yet."""
        if self.settings.market_list_top <= 0:
            return []
        from axon.universe_builder import load_market_list, market_list_path

        return load_market_list(market_list_path(self.settings))[:self.settings.market_list_top]

    def make_price_watch(self):
        """The price watch (axon/price_watch.py) on the live feed: a crossed stop or target asks
        the Trading agent for an exit check at once; a sharp Nifty move sends you a message."""
        if not self.settings.price_watch:
            return None
        from axon.price_watch import PriceWatch

        def trigger(symbols, ts):
            if self.agents is not None:
                self.agents.tell("data", "trading", "quick_exits", {"symbols": list(symbols)})

        watch = PriceWatch(trigger, lambda text, ts, key: self.alerter.send(text, ts, key=key),
                           nifty_token=self.settings.nifty_token, move_pct=self.settings.nifty_move_pct,
                           window_min=self.settings.nifty_move_minutes)
        self.engine.price_watch = watch
        self.engine.refresh_watch()
        return watch

    def stop_stream(self) -> None:
        md = self._market
        if md is not None and hasattr(md, "stop_backfill"):
            md.stop_backfill()
        if self._stream is not None:
            self._stream.stop()
        if self._prices is not None:
            self._prices.stop()

    def logout(self) -> None:
        if self._angel is not None:
            self._angel.logout()


def build(settings: Optional[Settings] = None, ledger: Optional[Ledger] = None, *, alert_sender=None,
          test_data: Optional[RandomMarketData] = None, real_data=None, live_broker=None) -> Axon:
    settings = settings or load_settings()
    ledger = ledger or Ledger(settings.db_path)
    calendar = TradingCalendar.from_file(settings.holidays_file)
    alerter = Alerter(ledger, settings.telegram_token, settings.telegram_chat_id, sender=alert_sender)
    paper_broker = PaperBroker(CostModel(settings.costs))
    test_source = test_data or RandomMarketData()
    holder: dict = {}

    def data_for_mode(mode: Mode):
        if mode is Mode.TEST:
            return test_source
        if real_data is not None:
            return real_data
        return holder["axon"].market_data()

    def broker_for_mode(mode: Mode):
        if mode is Mode.LIVE:
            return live_broker if live_broker is not None else holder["axon"].angel()
        return paper_broker

    universe = load_universe(settings.universe_file)
    intraday_universe = None
    if settings.intraday_universe_file is not None:
        if settings.intraday_universe_file.exists():
            intraday_universe = load_universe(settings.intraday_universe_file)
        else:
            log.warning("intraday universe %s not built yet; intraday uses %s until "
                        "`python -m axon build-universe` runs", settings.intraday_universe_file,
                        settings.universe_file.name)
    swing_universe = None
    if settings.swing_universe_file is not None:
        if settings.swing_universe_file.exists():
            wide = load_universe(settings.swing_universe_file)
            have = {i.symbol for i in wide}
            swing_universe = wide + [i for i in universe if i.symbol not in have]  # the 72 always in
        else:
            log.warning("swing list %s not built yet; swing uses %s until `python -m axon build-universe` runs",
                        settings.swing_universe_file, settings.universe_file.name)
    daily_store = None
    if swing_universe is not None and settings.daily_store_path is not None and real_data is None:
        if Path(settings.daily_store_path).exists():
            from axon.history import HistoryStore

            daily_store = HistoryStore(settings.daily_store_path)
        else:
            log.warning("daily store %s not built yet (`python -m axon daily-store`, nightly after 16:00); "
                        "swing scans only %s until then", settings.daily_store_path, settings.universe_file.name)
    orb_planner = None
    if settings.intraday_strategy == "orb":
        from axon.intraday_history import IntradayStore, default_path
        from axon.strategies.orb import OpeningRangeBreakoutStrategy, OrbPlanner

        orb_planner = OrbPlanner(IntradayStore(default_path()), settings.orb, universe)
        intraday_strategy = OpeningRangeBreakoutStrategy(settings.orb, orb_planner.setups)
    else:
        intraday_strategy = IntradayVwapStrategy(settings.intraday)
    lab = None
    if settings.lab:
        from axon.lab import Lab, default_path as lab_path

        main = str(getattr(ledger, "path", settings.db_path))
        path = settings.lab_db_path or (":memory:" if main == ":memory:" else lab_path(Path(main)))
        lab = Lab(Ledger(path), paper_broker, CostModel(settings.costs), settings.restricted_symbols)
    engine = Engine(
        settings=settings, ledger=ledger, calendar=calendar, lab=lab,
        strategies={Part.INTRADAY: intraday_strategy,
                    Part.SWING: SwingTrendStrategy(settings.swing, calendar),
                    Part.CORE: "core"},  # the core is planned by Engine._run_core (strategies/core.py)
        data_for_mode=data_for_mode, broker_for_mode=broker_for_mode, alerter=alerter,
        universe=universe, intraday_universe=intraday_universe,
        swing_universe=swing_universe, daily_store=daily_store,
        surveillance=load_surveillance(settings.surveillance_file, settings.surveillance_nse_file),
        core_assets=load_core_assets(settings.core_assets_file),
        events=EventCalendar.from_files(settings.events_file, Path(settings.db_path).parent / RESULTS_CALENDAR),
    )
    axon = Axon(settings, ledger, calendar, alerter, engine,
                stream_enabled=settings.live_stream and real_data is None, orb_planner=orb_planner)
    holder["axon"] = axon
    install_agents(axon)
    return axon


def install_agents(axon: Axon):
    """The agents (axon/agents.py). Risk and Compliance check every order from here on;
    the Supervisor (axon/scheduler.py) registers the scheduled jobs of the others. Inline until
    `python -m axon run` starts their threads."""
    from axon.agents import AgentHub, Compliance, OrderGate, risk_check_order

    hub = AgentHub(axon.ledger, axon.alerter)
    compliance = Compliance(axon.engine)

    def halt(p: dict) -> str:
        from axon.agents import LEVEL3_TAG
        from axon.models import Mode

        books = [p["book"]] if p.get("book") else sorted(
            {m.book for m in axon.ledger.modes().values() if m is not Mode.OFF}) or ["paper"]
        level3 = int(p.get("level") or 2) >= 3
        if level3:  # charter: level 3 stops every part, the core included
            parts = [Part.CORE, Part.SWING, Part.INTRADAY]
        else:
            parts = [Part(p["part"])] if p.get("part") else [Part.SWING, Part.INTRADAY]
        tag = LEVEL3_TAG if level3 else "alarm: "
        now = hub.clock()
        for book in books:
            for part in parts:
                axon.ledger.halt_part_for_day(book, part, now.date(), now, f"{tag}{p.get('text', '')}"[:200])
        return (f"level {3 if level3 else 2}: new {', '.join(x.value for x in parts)} entries halted for today "
                f"({', '.join(books)})")

    def gate_ok() -> bool:
        from axon import release_gate

        runs = axon.ledger.gate_runs(release_gate.LOADED, limit=1)
        return bool(runs and runs[0]["passed"])

    def level3_today() -> bool:
        from axon.agents import LEVEL3_TAG

        day = hub.clock().date()
        return any(str(h.get("reason", "")).startswith(LEVEL3_TAG)
                   for b in ("paper", "live", "lab") for h in axon.ledger.alarm_halts(day, b))

    def kill(p: dict) -> str:
        """The kill switch is Risk's to act on (charter): /kill comes here first."""
        now = hub.clock()
        axon.ledger.set_kill_switch(True, now, p.get("by", "telegram"), p.get("why", "/kill"))
        return "kill switch ON"

    def all_clear(p: dict) -> dict:
        """Risk's all-clear before an alarm halt is lifted: every agent running and none stuck, no
        alarm in the last ALL_CLEAR_QUIET minutes, and the kill switch (yours alone) is not touched."""
        from datetime import timedelta

        from axon.agents import ALL_CLEAR_QUIET, DOWN_AFTER, is_stuck

        now = hub.clock()
        problems = []
        if hub.threaded:
            for a in hub.agents.values():
                if a.name == "supervisor":
                    continue  # its job ("schedule") lasts all day; the beat check below covers it
                if not a.alive():
                    problems.append(f"{a.title} agent is not running")
                elif is_stuck(a, now):
                    problems.append(f"{a.title} agent stuck on {a.task}")
            beat = axon.ledger.last_beat("agent:supervisor")
            if beat is not None and (now - beat).total_seconds() > DOWN_AFTER:
                problems.append("the Supervisor has not checked in")
        recent = axon.ledger.messages(since=now - timedelta(minutes=ALL_CLEAR_QUIET), kinds=["alarm"], limit=5)
        if recent:
            problems.append(f"an alarm {ALL_CLEAR_QUIET} min ago or less: {recent[0]['subject'][:100]}")
        if level3_today() and not gate_ok():
            problems.append("a level 3 halt is on and the running code has no passing release gate "
                            "(python -m axon release-gate)")
        return {"ok": not problems, "problems": problems}

    def lift(p: dict) -> str:
        if level3_today() and not gate_ok():
            return "0 alarm halt(s) lifted: level 3 needs a passing release gate first"
        n = axon.ledger.lift_alarm_halts(hub.clock().date(), book=p.get("book") or None)
        return f"{n} alarm halt(s) lifted for today"

    def backup_sells(p: dict) -> str:
        """Risk's own 14:50 sells when Trading left intraday trades open after 14:45 (charter)."""
        out = axon.engine.backup_intraday_sells(hub.clock())
        return "; ".join(out) if out else "no intraday trade open"

    hub.register("risk", check_order=lambda p: risk_check_order(axon.engine, p), halt=halt,
                 all_clear=all_clear, lift=lift, kill=kill, backup_sells=backup_sells)
    log_file = Path(os.getenv("AXON_LOG_DIR", "logs")) / "axon-run.log"
    hub.register("compliance", check_order=compliance.check_order, audit=lambda p: compliance.audit(hub.clock()),
                 keep_records=lambda p: compliance.keep_records(p.get("now") or hub.clock(), log_file),
                 backup=lambda p: compliance.backup(p.get("now") or hub.clock()))
    try:  # Learning's strategy register, seeded once from the decisions made before it existed
        from axon.learning_review import seed
        from axon.proposals import seed as seed_proposals

        seed(axon.ledger, hub.clock())
        seed_proposals(axon.ledger, hub.clock())
    except Exception as exc:  # noqa: BLE001 - never stops a start
        log.warning("strategy register not seeded: %s", exc)
    axon.engine.gate = OrderGate(hub)
    axon.agents = hub
    return hub


def market_feed_tokens(trading: list, market: list, names: dict, extra: int) -> list:
    """The feed's stocks: every trading-list token first, then the market list in rank order
    until Angel One's 3 x 1,000 is full (less the `extra` index tokens). Fills `names`
    (token -> (symbol, name)) for the Market page."""
    from axon.stream import FEED_CONNECTIONS_MAX, FEED_SESSION_MAX

    room = FEED_CONNECTIONS_MAX * FEED_SESSION_MAX - extra
    tokens = list(dict.fromkeys(str(t) for t in trading))[:room]
    have = set(tokens)
    for sym, token, name in market:
        token = str(token)
        if token in have:
            names[token] = (sym, name)  # a trading-list stock: add its name
        elif len(tokens) < room:
            tokens.append(token)
            have.add(token)
            names[token] = (sym, name)
    return sorted(tokens)
