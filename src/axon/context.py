"""Wires settings, ledger, data sources, brokers and strategies together. The scheduler,
the web app, the CLI and the tests all build the system through here, so the tested code
path is the one that trades (finding 4)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from axon.alerts import Alerter
from axon.broker.base import RateLimiter
from axon.broker.paper import PaperBroker
from axon.clock import TradingCalendar
from axon.config import Settings, load_settings
from axon.costs import CostModel
from axon.engine import Engine
from axon.events import EventCalendar
from axon.ledger import Ledger
from axon.market_data import BrokerMarketData, RandomMarketData
from axon.models import Mode, Part
from axon.strategies.core import load_core_assets
from axon.strategies.intraday_vwap import IntradayVwapStrategy
from axon.strategies.swing_trend import SwingTrendStrategy
from axon.universe import load_symbol_set, load_universe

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

            tokens = sorted({i.token for i in self.engine.universe + self.engine.intraday_universe
                             if i.exchange == "NSE" and i.token})
            self._stream = FeedGroup.of(angel_feed(self.angel()), tokens,
                                        journal=BarJournal(self.settings.feed_bars_dir))
        self._stream.start()
        return True

    def stop_stream(self) -> None:
        if self._stream is not None:
            self._stream.stop()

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
        surveillance=load_symbol_set(settings.surveillance_file),
        core_assets=load_core_assets(settings.core_assets_file),
        events=EventCalendar.from_file(settings.events_file),
    )
    axon = Axon(settings, ledger, calendar, alerter, engine,
                stream_enabled=settings.live_stream and real_data is None, orb_planner=orb_planner)
    holder["axon"] = axon
    install_agents(axon)
    return axon


def install_agents(axon: Axon):
    """The eight agents (axon/agents.py). Risk and Compliance check every order from here on;
    the Supervisor (axon/scheduler.py) registers the scheduled jobs of the others. Inline until
    `python -m axon run` starts their threads."""
    from axon.agents import AgentHub, Compliance, OrderGate, risk_check_order

    hub = AgentHub(axon.ledger, axon.alerter)
    compliance = Compliance(axon.engine)

    def halt(p: dict) -> str:
        book = p.get("book") or "paper"
        parts = [Part(p["part"])] if p.get("part") else [Part.SWING, Part.INTRADAY]
        now = hub.clock()
        for part in parts:
            axon.ledger.halt_part_for_day(book, part, now.date(), now, f"alarm: {p.get('text', '')}"[:200])
        return f"new {', '.join(x.value for x in parts)} entries halted for today ({book})"

    hub.register("risk", check_order=lambda p: risk_check_order(axon.engine, p), halt=halt)
    hub.register("compliance", check_order=compliance.check_order, audit=lambda p: compliance.audit(hub.clock()))
    axon.engine.gate = OrderGate(hub)
    axon.agents = hub
    return hub
