"""Angel One SmartAPI adapter (live orders and real market data for PAPER and LIVE).

Compliance items handled here (spec: go-live checklist):
- one API key, read from ANGEL_ONE_API_KEY
- daily login (session is renewed when the date changes) and logout after close
- hard order-rate limit of at most 2 orders per second
- orders carry AXON_ALGO_ID in the order tag
- live orders are refused if this machine's public IP is not AXON_STATIC_IP (or the
  registered backup, AXON_BACKUP_STATIC_IP)
- small caps are bought with limit orders (set by the engine)
- market data is throttled under Angel One's limits (candles: 1 a second, 35 a minute, as
  measured), and a rate-limit refusal is retried after 5 and then 30 seconds
- quotes for many stocks come 50 to a request (getMarketData FULL), so the whole universe
  is priced in two requests instead of 76
- delivery (CNC) orders for core and swing, intraday (MIS) for intraday
- no consent flag for surveillance stocks: those are excluded, not traded

Requires `smartapi-python` and `pyotp` (in requirements.txt). Nothing here runs in tests;
the payload builders are tested with a fake client.
"""

from __future__ import annotations

import dataclasses

import logging
import os
import time
from collections import deque
from datetime import date, datetime
from typing import Callable, Deque, Dict, List, Optional, Sequence

from axon.broker.base import DataRateLimiter, RateLimiter
from axon.clock import IST
from axon.models import Candle, Instrument, OrderIntent, OrderResult, Quote

log = logging.getLogger(__name__)


class AngelOneError(Exception):
    pass


def build_order_payload(intent: OrderIntent, algo_id: str) -> dict:
    """The exact SmartAPI placeOrder payload for an order intent."""
    is_limit = intent.order_type == "LIMIT"
    if is_limit and not intent.limit_price:
        raise AngelOneError("LIMIT order without a limit price")
    return {
        "variety": "NORMAL",
        "tradingsymbol": intent.instrument.symbol,
        "symboltoken": intent.instrument.token,
        "transactiontype": intent.side.value,
        "exchange": intent.instrument.exchange,
        "ordertype": "LIMIT" if is_limit else "MARKET",
        "producttype": intent.product.value,  # INTRADAY or DELIVERY (CNC)
        "duration": "DAY",
        "price": f"{intent.limit_price:.2f}" if is_limit else "0",
        "squareoff": "0",
        "stoploss": "0",
        "quantity": str(intent.quantity),
        "ordertag": (algo_id or "AXON")[:20],
    }


def parse_candles(rows: list) -> List[Candle]:
    out = []
    for row in rows or []:
        if len(row) < 6:
            continue
        start = datetime.fromisoformat(str(row[0]))
        if start.tzinfo is None:
            start = start.replace(tzinfo=IST)
        out.append(Candle(start.astimezone(IST), float(row[1]), float(row[2]), float(row[3]), float(row[4]),
                          float(row[5])))
    return out


SMARTAPI_IMPORT_TIMEOUT = 20.0  # seconds


def load_smartapi():
    """Import Angel One's SmartApi package with a network time limit.

    Loading SmartApi.smartConnect calls https://api.ipify.org with no timeout. On 18 Dec 2026 the
    PC booted with the internet half up, that call never returned, and the 08:31 preflight hung
    until it was stopped by hand at 08:42. Sockets opened during the import now give up after
    SMARTAPI_IMPORT_TIMEOUT seconds (the library then uses its fixed fallback address)."""
    import socket
    import sys

    if "SmartApi.smartConnect" in sys.modules:
        import SmartApi  # type: ignore

        return SmartApi
    old = socket.getdefaulttimeout()
    socket.setdefaulttimeout(SMARTAPI_IMPORT_TIMEOUT)
    try:
        import SmartApi  # type: ignore
    finally:
        socket.setdefaulttimeout(old)
    return SmartApi


class AngelOneClient:
    def __init__(self, *, api_key: str, client_id: str, pin: str, totp_secret: str, algo_id: str = "",
                 static_ip: str = "", backup_static_ip: str = "", rate_limiter: Optional[RateLimiter] = None,
                 connect_factory: Optional[Callable] = None, public_ip_lookup: Optional[Callable[[], str]] = None):
        self.api_key = api_key
        self.client_id = client_id
        self.pin = pin
        self.totp_secret = totp_secret
        self.algo_id = algo_id
        self.static_ip = static_ip
        self.backup_static_ip = backup_static_ip
        self.rate = rate_limiter or RateLimiter()
        # Angel One documents 3 a second and 180 a minute for candles, but in practice (measured
        # 22 Nov 2026) it refuses after about 40 in a minute, so Axon stays at 35.
        self.candle_rate = DataRateLimiter(per_second=1.0, per_minute=35)
        self.quote_rate = DataRateLimiter(per_second=5.0, per_minute=280)
        self._history_calls: Deque[float] = deque()  # monotonic times of candle requests sent today
        self._history_day: Optional[date] = None
        self._history_today = 0
        self._connect_factory = connect_factory
        self._public_ip_lookup = public_ip_lookup or _lookup_public_ip
        self._api = None
        self._session_day: Optional[date] = None

    @classmethod
    def from_env(cls, algo_id: str = "", static_ip: str = "", backup_static_ip: str = "") -> "AngelOneClient":
        missing = [k for k in ("ANGEL_ONE_API_KEY", "ANGEL_ONE_CLIENT_ID", "ANGEL_ONE_PIN", "ANGEL_ONE_TOTP_SECRET")
                   if not os.getenv(k)]
        if missing:
            raise AngelOneError(f"missing environment variables: {', '.join(missing)}")
        return cls(api_key=os.environ["ANGEL_ONE_API_KEY"], client_id=os.environ["ANGEL_ONE_CLIENT_ID"],
                   pin=os.environ["ANGEL_ONE_PIN"], totp_secret=os.environ["ANGEL_ONE_TOTP_SECRET"],
                   algo_id=algo_id, static_ip=static_ip, backup_static_ip=backup_static_ip)

    # ------------------------------------------------------------------ session
    def _login(self) -> None:
        if self._connect_factory is None:
            SmartConnect = load_smartapi().SmartConnect
            import pyotp  # type: ignore

            api = SmartConnect(api_key=self.api_key)
            otp = pyotp.TOTP(self.totp_secret).now()
        else:
            api = self._connect_factory()
            otp = "000000"
        resp = api.generateSession(self.client_id, self.pin, otp)
        if not (isinstance(resp, dict) and resp.get("status")):
            raise AngelOneError(f"login failed: {resp.get('message') if isinstance(resp, dict) else resp}")
        self._api = api
        self._session_day = datetime.now(IST).date()
        log.info("Angel One session started")

    def api(self):
        """A logged-in session; renewed every day (daily login authentication)."""
        if self._api is None or self._session_day != datetime.now(IST).date():
            self._login()
        return self._api

    def logout(self) -> None:
        """End the API session after market close every day."""
        if self._api is None:
            return
        try:
            self._api.terminateSession(self.client_id)
            log.info("Angel One session ended")
        finally:
            self._api = None
            self._session_day = None

    def verify_static_ip(self) -> None:
        if not self.static_ip:
            raise AngelOneError("AXON_STATIC_IP is not set; live orders need the IP registered with Angel One")
        actual = self._public_ip_lookup()
        allowed = {ip for ip in (self.static_ip, self.backup_static_ip) if ip}
        if actual not in allowed:
            raise AngelOneError(f"public IP {actual} is not a registered static IP ({', '.join(sorted(allowed))})")

    # ------------------------------------------------------------------ data
    @staticmethod
    def _rate_limited(resp) -> bool:
        text = str(resp).lower()
        return "ab1021" in text or "too many requests" in text or "exceeding access rate" in text

    RETRY_PAUSES = (5.0, 30.0)

    def _call(self, limiter: DataRateLimiter, fn, patient: bool = True):
        """One throttled data call. A rate-limit refusal is retried after 5, then 30 seconds,
        unless `patient` is False (scanning candidates: a refused stock is just skipped)."""
        pauses = list(self.RETRY_PAUSES) if patient else []
        while True:
            limiter.wait()
            try:
                resp = fn()
            except Exception as exc:  # noqa: BLE001 - SmartAPI raises plain exceptions
                if pauses and self._rate_limited(exc):
                    time.sleep(pauses.pop(0))
                    continue
                raise
            if pauses and self._rate_limited(resp):
                time.sleep(pauses.pop(0))
                continue
            return resp

    QUOTE_BATCH = 50  # getMarketData takes up to 50 tokens per request

    @staticmethod
    def _full_quote(symbol: str, row: dict, now: datetime) -> Quote:
        ts = now
        feed = row.get("exchFeedTime")
        if feed:
            try:
                ts = datetime.strptime(feed, "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST)
            except ValueError:
                pass
        return Quote(symbol, float(row.get("ltp") or 0), ts, upper_circuit=_num(row.get("upperCircuit")),
                     lower_circuit=_num(row.get("lowerCircuit")), vwap=_num(row.get("avgPrice")))

    QUOTE_CHUNK_TRIES = 2  # a failed 50-stock request is tried once more, then left out

    def get_quotes(self, instruments: Sequence[Instrument], patient: bool = True) -> Dict[str, Quote]:
        """Quotes for many stocks, 50 to a request. Stocks Angel One does not return are left out.
        A request that fails twice (a dropped connection, 18-24 Dec 2026) costs only its own 50
        stocks; only when every request fails does the whole call fail."""
        api = self.api()
        now = datetime.now(IST)
        by_token = {str(i.token): i for i in instruments}
        unique = list(by_token.values())
        out: Dict[str, Quote] = {}
        failed: List[str] = []
        chunks = 0
        for k in range(0, len(unique), self.QUOTE_BATCH):
            chunks += 1
            request: Dict[str, List[str]] = {}
            for inst in unique[k:k + self.QUOTE_BATCH]:
                request.setdefault(inst.exchange, []).append(str(inst.token))
            resp, error = None, ""
            for _ in range(self.QUOTE_CHUNK_TRIES):
                try:
                    resp = self._call(self.quote_rate, lambda request=request: api.getMarketData("FULL", request),
                                      patient)
                except Exception as exc:  # noqa: BLE001 - SmartAPI raises plain exceptions
                    resp, error = None, str(exc)
                    continue
                if isinstance(resp, dict) and resp.get("status"):
                    break
                error = str(resp.get("message") if isinstance(resp, dict) else resp)
                resp = None
            if resp is None:
                failed.append(error[:120])
                continue
            for row in (resp.get("data") or {}).get("fetched") or []:
                inst = by_token.get(str(row.get("symbolToken")))
                if inst is not None:
                    q = self._full_quote(inst.symbol, row, now)
                    if q.price > 0:
                        out[inst.symbol] = q
        if failed and len(failed) == chunks:
            raise AngelOneError(f"quotes failed: {failed[0]}")
        if failed:
            log.warning("quotes: %d of %d requests failed (%s); %d stocks priced", len(failed), chunks, failed[0],
                        len(out))
        return out

    def get_quote(self, instrument: Instrument) -> Quote:
        api = self.api()
        now = datetime.now(IST)
        resp = self._call(self.quote_rate, lambda: api.getMarketData("FULL", {instrument.exchange: [instrument.token]}))
        fetched = (resp or {}).get("data", {}).get("fetched", []) if isinstance(resp, dict) else []
        if fetched:
            return self._full_quote(instrument.symbol, fetched[0], now)
        resp = self._call(self.quote_rate, lambda: api.ltpData(instrument.exchange, instrument.symbol, instrument.token))
        if isinstance(resp, dict) and resp.get("status"):
            return Quote(instrument.symbol, float(resp["data"]["ltp"]), now)
        raise AngelOneError(f"no quote for {instrument.symbol}: {resp}")

    def get_candles(self, instrument: Instrument, interval: str, start: datetime, end: datetime,
                    patient: bool = True) -> List[Candle]:
        params = {
            "exchange": instrument.exchange,
            "symboltoken": instrument.token,
            "interval": interval,
            "fromdate": start.astimezone(IST).strftime("%Y-%m-%d %H:%M"),
            "todate": end.astimezone(IST).strftime("%Y-%m-%d %H:%M"),
        }
        api = self.api()

        def send():
            self._note_history_call()
            return api.getCandleData(params)

        resp = self._call(self.candle_rate, send, patient)
        if not (isinstance(resp, dict) and resp.get("status")):
            raise AngelOneError(f"candles failed for {instrument.symbol}: {resp}")
        return parse_candles(resp.get("data") or [])

    def _note_history_call(self) -> None:
        now = time.monotonic()
        today = datetime.now(IST).date()
        if self._history_day != today:
            self._history_day, self._history_today = today, 0
            self._history_calls.clear()
        self._history_today += 1
        self._history_calls.append(now)
        while self._history_calls and now - self._history_calls[0] > 3600:
            self._history_calls.popleft()

    def history_stats(self) -> str:
        """How many price-history requests Axon sent: the evidence for which Angel One limit trips."""
        now = time.monotonic()
        minute = sum(1 for t in self._history_calls if now - t <= 60)
        hour = sum(1 for t in self._history_calls if now - t <= 3600)
        return f"history requests: {minute} in the last minute, {hour} in the last hour, {self._history_today} today"

    # ------------------------------------------------------------------ orders
    def place(self, intent: OrderIntent, quote: Quote) -> OrderResult:
        try:
            self.verify_static_ip()
        except AngelOneError as exc:
            return OrderResult(False, "REJECTED", message=str(exc))
        if quote.upper_circuit is None and quote.lower_circuit is None:
            # a live-feed price has no price limits (29 Dec 2026): ask Angel One once before the order
            try:
                limits = self.get_quote(intent.instrument)
                quote = dataclasses.replace(quote, upper_circuit=limits.upper_circuit,
                                            lower_circuit=limits.lower_circuit)
            except Exception as exc:  # noqa: BLE001 - the exchange still rejects an order beyond its limit
                log.warning("price limits for %s unavailable before the order: %s", intent.instrument.symbol, exc)
        if intent.side.value == "BUY" and quote.upper_circuit and quote.price >= quote.upper_circuit * 0.999:
            return OrderResult(False, "REJECTED", message="stock is at its upper price limit")
        if intent.side.value == "SELL" and quote.lower_circuit and quote.price <= quote.lower_circuit * 1.001:
            return OrderResult(False, "REJECTED", message="stock is at its lower price limit")
        payload = build_order_payload(intent, self.algo_id)
        self.rate.wait()
        try:
            order_id = self.api().placeOrder(payload)
        except Exception as exc:  # noqa: BLE001
            return OrderResult(False, "ERROR", message=f"placeOrder failed: {exc}")
        if not order_id:
            return OrderResult(False, "ERROR", message="placeOrder returned no order id")
        return self._await_fill(str(order_id))

    def trade_book(self) -> List[dict]:
        """Today's executed trades as Angel One records them (the figures its contract note uses):
        order id, symbol, side, quantity and price of each fill."""
        rows = (self.api().tradeBook() or {}).get("data") or []
        return [{"order_id": str(r.get("orderid") or ""), "symbol": str(r.get("tradingsymbol") or ""),
                 "side": str(r.get("transactiontype") or "").upper(),
                 "quantity": int(float(r.get("fillsize") or 0)), "price": float(r.get("fillprice") or 0)}
                for r in rows]

    def _await_fill(self, order_id: str, timeout_s: float = 15.0) -> OrderResult:
        deadline = time.monotonic() + timeout_s
        last_status = "PENDING"
        while time.monotonic() < deadline:
            book = self.api().orderBook()
            for row in (book or {}).get("data") or []:
                if str(row.get("orderid")) != order_id:
                    continue
                status = str(row.get("orderstatus") or row.get("status") or "").lower()
                last_status = status or last_status
                if status == "complete":
                    return OrderResult(True, "FILLED", broker_order_id=order_id,
                                       fill_price=float(row.get("averageprice") or 0),
                                       filled_quantity=int(float(row.get("filledshares") or row.get("quantity") or 0)))
                if status in {"rejected", "cancelled"}:
                    return OrderResult(False, "REJECTED", broker_order_id=order_id,
                                       message=str(row.get("text") or status))
            time.sleep(1.0)
        return OrderResult(False, "PENDING", broker_order_id=order_id, message=f"not filled yet ({last_status})")


def _num(value) -> Optional[float]:
    try:
        v = float(value)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def _lookup_public_ip() -> str:
    import requests

    return requests.get("https://api.ipify.org", timeout=5).text.strip()
