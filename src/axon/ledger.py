"""The one ledger: every fill, position, cost, tax estimate, cash flow, brake, mode change,
alert and heartbeat lives here, so state survives restarts (findings 2, 6, 10, 11, 14).

Uses SQLite (standard library) in WAL mode so the trading loop and the web app can share
it on one machine. Money is tracked per *book* (test / paper / live) so practice results
never mix with real money.

Drawdown is measured on value per unit, like a mutual fund NAV (review fix): deposits buy
units and payouts redeem them, so moving money in or out never looks like profit or loss.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

from axon.models import Mode, Part, Position

log = logging.getLogger(__name__)

START_NAV_PER_UNIT = 100.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book TEXT NOT NULL, part TEXT NOT NULL, symbol TEXT NOT NULL, token TEXT NOT NULL,
    exchange TEXT NOT NULL, quantity INTEGER NOT NULL, entry_price REAL NOT NULL,
    entry_ts TEXT NOT NULL, stop REAL, target REAL, entry_costs REAL NOT NULL DEFAULT 0,
    last_price REAL NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'open',
    exit_price REAL, exit_ts TEXT, exit_reason TEXT, exit_costs REAL, realized_pnl REAL,
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ix_positions_open ON positions(book, status);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL, book TEXT NOT NULL, part TEXT NOT NULL, symbol TEXT NOT NULL,
    side TEXT NOT NULL, quantity INTEGER NOT NULL, order_type TEXT NOT NULL,
    reference_price REAL NOT NULL, status TEXT NOT NULL, broker_order_id TEXT,
    fill_price REAL, filled_quantity INTEGER, expected_cost REAL, actual_cost REAL,
    slippage_pct REAL, reason TEXT, position_id INTEGER, message TEXT
);
CREATE INDEX IF NOT EXISTS ix_orders_day ON orders(book, ts);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL, sender TEXT NOT NULL, recipient TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL, subject TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '{}', ref INTEGER
);
CREATE INDEX IF NOT EXISTS ix_messages_ts ON messages(ts);
CREATE INDEX IF NOT EXISTS ix_messages_ref ON messages(ref);
CREATE TABLE IF NOT EXISTS release_gate (
    fingerprint TEXT NOT NULL, ts TEXT NOT NULL, passed INTEGER NOT NULL, detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS strategies (
    name TEXT PRIMARY KEY, part TEXT NOT NULL, stage TEXT NOT NULL, since TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS strategy_stages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, name TEXT NOT NULL, stage TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '', by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS books (
    book TEXT PRIMARY KEY, cash REAL NOT NULL DEFAULT 0, units REAL NOT NULL DEFAULT 0,
    peak_nav_per_unit REAL NOT NULL DEFAULT 0, brake_level REAL NOT NULL DEFAULT 0,
    brake_locked INTEGER NOT NULL DEFAULT 0, updated_ts TEXT
);
CREATE TABLE IF NOT EXISTS cash_flows (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, book TEXT NOT NULL,
    kind TEXT NOT NULL, amount REAL NOT NULL, nav_per_unit REAL NOT NULL, units REAL NOT NULL,
    note TEXT
);
CREATE TABLE IF NOT EXISTS nav_history (
    ts TEXT NOT NULL, book TEXT NOT NULL, nav REAL NOT NULL, units REAL NOT NULL,
    nav_per_unit REAL NOT NULL, drawdown_pct REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS part_modes (
    part TEXT PRIMARY KEY, mode TEXT NOT NULL, updated_ts TEXT
);
CREATE TABLE IF NOT EXISTS mode_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, part TEXT NOT NULL,
    old_mode TEXT NOT NULL, new_mode TEXT NOT NULL, actor TEXT NOT NULL, note TEXT
);
CREATE TABLE IF NOT EXISTS kill_switch (
    id INTEGER PRIMARY KEY CHECK (id = 1), active INTEGER NOT NULL, ts TEXT, actor TEXT, note TEXT
);
CREATE TABLE IF NOT EXISTS brake_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, book TEXT NOT NULL,
    level REAL NOT NULL, drawdown_pct REAL NOT NULL, note TEXT
);
CREATE TABLE IF NOT EXISTS day_halts (
    book TEXT NOT NULL, part TEXT NOT NULL, day TEXT NOT NULL, ts TEXT NOT NULL, reason TEXT,
    PRIMARY KEY (book, part, day)
);
CREATE TABLE IF NOT EXISTS tax_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, book TEXT NOT NULL,
    part TEXT NOT NULL, symbol TEXT NOT NULL, gain REAL NOT NULL, category TEXT NOT NULL,
    est_tax REAL NOT NULL, position_id INTEGER
);
CREATE TABLE IF NOT EXISTS data_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, book TEXT NOT NULL,
    symbol TEXT NOT NULL, check_name TEXT NOT NULL, ok INTEGER NOT NULL, detail TEXT
);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, dedupe_key TEXT, message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS heartbeat (
    name TEXT PRIMARY KEY, ts TEXT NOT NULL, detail TEXT
);
CREATE TABLE IF NOT EXISTS adtv (
    symbol TEXT NOT NULL, day TEXT NOT NULL, value REAL NOT NULL, PRIMARY KEY (symbol, day)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT
);
CREATE TABLE IF NOT EXISTS core_state (
    book TEXT PRIMARY KEY, crash_stage INTEGER NOT NULL DEFAULT 0, nifty_peak REAL NOT NULL DEFAULT 0,
    last_rebalance TEXT, updated_ts TEXT
);
CREATE TABLE IF NOT EXISTS marks (
    ts TEXT NOT NULL, book TEXT NOT NULL, symbol TEXT NOT NULL, price REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_marks ON marks(book, symbol, ts);
CREATE TABLE IF NOT EXISTS benchmark (
    day TEXT PRIMARY KEY, close REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS core_screen (
    symbol TEXT NOT NULL, quarter TEXT NOT NULL, passed INTEGER NOT NULL, ts TEXT NOT NULL,
    PRIMARY KEY (symbol, quarter)
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, day TEXT NOT NULL, book TEXT NOT NULL,
    part TEXT NOT NULL, strategy TEXT NOT NULL, symbol TEXT NOT NULL, sector TEXT, outcome TEXT NOT NULL,
    reason TEXT, detail TEXT, score REAL, rank INTEGER, price REAL, price_ts TEXT
);
CREATE INDEX IF NOT EXISTS ix_decisions_day ON decisions(book, day, part);
"""

# Columns added after the first release; added to older databases on open.
MIGRATIONS = [
    ("positions", "realized_partial", "REAL NOT NULL DEFAULT 0"),
    ("orders", "proposal_id", "INTEGER"),  # the message-board proposal Risk and Compliance checked
    ("alerts", "pending", "INTEGER NOT NULL DEFAULT 0"),  # 1: Telegram send failed, retried (alerts.py)
]

DEFAULT_MODES = {Part.CORE: Mode.OFF, Part.SWING: Mode.OFF, Part.INTRADAY: Mode.PAPER}


def _iso(ts: datetime) -> str:
    return ts.isoformat()


class Ledger:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), timeout=30, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        if str(path) != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)
        for table, column, decl in MIGRATIONS:
            cols = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
            if column not in cols:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")

    def close(self) -> None:
        self._conn.close()

    BEGIN_RETRIES = 2          # after the 30 s busy wait; nothing is written yet, so a retry is safe
    BEGIN_RETRY_PAUSE = 2.0    # seconds

    def _begin(self) -> None:
        """Start a write transaction. On 18 Dec 2026 the file stayed locked past the 30 s wait four
        times (no other Axon writer: most likely the antivirus scanning it), and each time a whole
        swing cycle or scheduler tick was skipped; now the start is tried again before giving up."""
        for attempt in range(self.BEGIN_RETRIES + 1):
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                return
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() or attempt == self.BEGIN_RETRIES:
                    raise
                log.warning("ledger locked by another program; trying again (%d of %d)", attempt + 1,
                            self.BEGIN_RETRIES)
                time.sleep(self.BEGIN_RETRY_PAUSE)

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._begin()
            try:
                yield self._conn
                self._conn.execute("COMMIT")
            except Exception:
                if self._conn.in_transaction:
                    # when COMMIT itself fails (30 Nov 2026: "database or disk is full") SQLite
                    # has already rolled back; a second ROLLBACK raised "cannot rollback - no
                    # transaction is active" and hid the real error
                    try:
                        self._conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                raise

    def _q(self, sql: str, args: tuple = ()) -> List[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, args))

    # ------------------------------------------------------------------ books & NAV
    def _ensure_book(self, conn: sqlite3.Connection, book: str) -> sqlite3.Row:
        conn.execute("INSERT OR IGNORE INTO books(book) VALUES (?)", (book,))
        return conn.execute("SELECT * FROM books WHERE book=?", (book,)).fetchone()

    def book_state(self, book: str) -> dict:
        with self.tx() as conn:
            return dict(self._ensure_book(conn, book))

    def nav(self, book: str) -> float:
        """Cash plus open positions at their latest prices."""
        state = self.book_state(book)
        mtm = sum(p.market_value for p in self.open_positions(book))
        return state["cash"] + mtm

    def nav_per_unit(self, book: str) -> float:
        state = self.book_state(book)
        if state["units"] <= 0:
            return START_NAV_PER_UNIT
        return self.nav(book) / state["units"]

    def record_cash_flow(self, book: str, kind: str, amount: float, ts: datetime, note: str = "") -> dict:
        """Deposits buy units at today's value per unit; withdrawals and payouts redeem them."""
        if kind not in {"deposit", "withdrawal", "payout"}:
            raise ValueError(f"unknown cash flow kind: {kind}")
        if amount <= 0:
            raise ValueError("amount must be positive")
        npu = self.nav_per_unit(book)
        units = amount / npu
        with self.tx() as conn:
            state = self._ensure_book(conn, book)
            sign = 1 if kind == "deposit" else -1
            if sign < 0 and amount > state["cash"] + 1e-6:
                raise ValueError("not enough cash in the book for this withdrawal")
            new_units = state["units"] + sign * units
            peak = state["peak_nav_per_unit"] or npu
            conn.execute(
                "UPDATE books SET cash=cash+?, units=?, peak_nav_per_unit=?, updated_ts=? WHERE book=?",
                (sign * amount, new_units, max(peak, npu), _iso(ts), book),
            )
            conn.execute(
                "INSERT INTO cash_flows(ts, book, kind, amount, nav_per_unit, units, note) VALUES (?,?,?,?,?,?,?)",
                (_iso(ts), book, kind, amount, npu, sign * units, note),
            )
        return {"nav_per_unit": npu, "units": sign * units}

    def snapshot_nav(self, book: str, ts: datetime) -> dict:
        """Save value per unit and update the high-water mark. The peak is never reset."""
        state = self.book_state(book)
        nav = self.nav(book)
        units = state["units"]
        npu = nav / units if units > 0 else START_NAV_PER_UNIT
        peak = max(state["peak_nav_per_unit"] or npu, npu)
        drawdown = 0.0 if peak <= 0 else max(0.0, (peak - npu) / peak * 100.0)
        with self.tx() as conn:
            conn.execute("UPDATE books SET peak_nav_per_unit=?, updated_ts=? WHERE book=?", (peak, _iso(ts), book))
            # each part's cycle takes a snapshot at the same moment: keep one row per moment
            conn.execute("DELETE FROM nav_history WHERE ts=? AND book=?", (_iso(ts), book))
            conn.execute(
                "INSERT INTO nav_history(ts, book, nav, units, nav_per_unit, drawdown_pct) VALUES (?,?,?,?,?,?)",
                (_iso(ts), book, nav, units, npu, drawdown),
            )
        return {"nav": nav, "units": units, "nav_per_unit": npu, "peak": peak, "drawdown_pct": drawdown}

    def set_brake(self, book: str, level: float, drawdown: float, ts: datetime, lock: bool, note: str = "") -> None:
        with self.tx() as conn:
            self._ensure_book(conn, book)
            conn.execute(
                "UPDATE books SET brake_level=?, brake_locked=CASE WHEN ? THEN 1 ELSE brake_locked END, updated_ts=? WHERE book=?",
                (level, 1 if lock else 0, _iso(ts), book),
            )
            conn.execute(
                "INSERT INTO brake_events(ts, book, level, drawdown_pct, note) VALUES (?,?,?,?,?)",
                (_iso(ts), book, level, drawdown, note),
            )

    def unlock_brakes(self, book: str, ts: datetime, actor: str) -> None:
        with self.tx() as conn:
            conn.execute("UPDATE books SET brake_locked=0, brake_level=0, updated_ts=? WHERE book=?", (_iso(ts), book))
            conn.execute(
                "INSERT INTO brake_events(ts, book, level, drawdown_pct, note) VALUES (?,?,?,?,?)",
                (_iso(ts), book, 0, 0, f"unlocked by {actor} after review"),
            )

    def brake_events(self, book: Optional[str] = None, day: Optional[date] = None) -> List[dict]:
        sql, args = "SELECT * FROM brake_events WHERE 1=1", []
        if book:
            sql += " AND book=?"
            args.append(book)
        if day:
            sql += " AND substr(ts,1,10)=?"
            args.append(day.isoformat())
        return [dict(r) for r in self._q(sql + " ORDER BY id", tuple(args))]

    # ------------------------------------------------------------------ positions & orders
    def open_positions(self, book: Optional[str] = None, part: Optional[Part] = None) -> List[Position]:
        sql, args = "SELECT * FROM positions WHERE status='open'", []
        if book:
            sql += " AND book=?"
            args.append(book)
        if part:
            sql += " AND part=?"
            args.append(part.value)
        return [self._to_position(r) for r in self._q(sql + " ORDER BY id", tuple(args))]

    def all_open_symbols(self) -> Dict[str, List[str]]:
        """symbol -> list of 'book:part' holding it (for the one-position-per-stock rule)."""
        out: Dict[str, List[str]] = {}
        for r in self._q("SELECT symbol, book, part FROM positions WHERE status='open'"):
            out.setdefault(r["symbol"], []).append(f"{r['book']}:{r['part']}")
        return out

    @staticmethod
    def _to_position(r: sqlite3.Row) -> Position:
        return Position(
            id=r["id"], book=r["book"], part=Part(r["part"]), symbol=r["symbol"], token=r["token"],
            exchange=r["exchange"], quantity=r["quantity"], entry_price=r["entry_price"],
            entry_ts=datetime.fromisoformat(r["entry_ts"]), stop=r["stop"], target=r["target"],
            entry_costs=r["entry_costs"], last_price=r["last_price"], meta=json.loads(r["meta"] or "{}"),
        )

    def record_order(self, *, ts: datetime, book: str, part: Part, symbol: str, side: str, quantity: int,
                     order_type: str, reference_price: float, status: str, broker_order_id: str = "",
                     fill_price: float = 0.0, filled_quantity: int = 0, expected_cost: float = 0.0,
                     actual_cost: float = 0.0, reason: str = "", position_id: Optional[int] = None,
                     message: str = "", proposal_id: Optional[int] = None) -> int:
        slippage = None
        if fill_price and reference_price:
            direction = 1 if side == "BUY" else -1
            slippage = direction * (fill_price - reference_price) / reference_price * 100.0
        with self.tx() as conn:
            cur = conn.execute(
                """INSERT INTO orders(ts, book, part, symbol, side, quantity, order_type, reference_price, status,
                   broker_order_id, fill_price, filled_quantity, expected_cost, actual_cost, slippage_pct, reason,
                   position_id, message, proposal_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (_iso(ts), book, part.value, symbol, side, quantity, order_type, reference_price, status,
                 broker_order_id, fill_price, filled_quantity, expected_cost, actual_cost, slippage, reason,
                 position_id, message, proposal_id),
            )
            return int(cur.lastrowid)

    def open_position(self, *, ts: datetime, book: str, part: Part, symbol: str, token: str, exchange: str,
                      quantity: int, price: float, costs: float, stop: Optional[float], target: Optional[float],
                      meta: Optional[dict] = None) -> int:
        with self.tx() as conn:
            self._ensure_book(conn, book)
            cur = conn.execute(
                """INSERT INTO positions(book, part, symbol, token, exchange, quantity, entry_price, entry_ts, stop,
                   target, entry_costs, last_price, meta) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (book, part.value, symbol, token, exchange, quantity, price, _iso(ts), stop, target, costs, price,
                 json.dumps(meta or {})),
            )
            conn.execute("UPDATE books SET cash=cash-?, updated_ts=? WHERE book=?",
                         (quantity * price + costs, _iso(ts), book))
            return int(cur.lastrowid)

    def close_position(self, position_id: int, *, ts: datetime, price: float, costs: float, reason: str) -> float:
        with self.tx() as conn:
            r = conn.execute("SELECT * FROM positions WHERE id=? AND status='open'", (position_id,)).fetchone()
            if r is None:
                raise ValueError(f"position {position_id} is not open")
            pnl = (r["quantity"] * (price - r["entry_price"]) - r["entry_costs"] - costs
                   + (r["realized_partial"] or 0.0))
            conn.execute(
                """UPDATE positions SET status='closed', exit_price=?, exit_ts=?, exit_reason=?, exit_costs=?,
                   realized_pnl=?, last_price=? WHERE id=?""",
                (price, _iso(ts), reason, costs, pnl, price, position_id),
            )
            conn.execute("UPDATE books SET cash=cash+?, updated_ts=? WHERE book=?",
                         (r["quantity"] * price - costs, _iso(ts), r["book"]))
            return pnl

    def reduce_position(self, position_id: int, quantity: int, *, ts: datetime, price: float, costs: float,
                        reason: str) -> float:
        """Sell part of a position. Returns the profit on the shares sold (after their share of
        the entry costs). Selling everything closes the position."""
        rows = self._q("SELECT * FROM positions WHERE id=? AND status='open'", (position_id,))
        if not rows:
            raise ValueError(f"position {position_id} is not open")
        r = rows[0]
        held = r["quantity"]
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        if quantity >= held:
            before = float(r["realized_partial"] or 0.0)
            return self.close_position(position_id, ts=ts, price=price, costs=costs, reason=reason) - before
        with self.tx() as conn:
            share = r["entry_costs"] * quantity / held
            pnl = quantity * (price - r["entry_price"]) - share - costs
            meta = json.loads(r["meta"] or "{}")
            meta.setdefault("partials", []).append({"ts": _iso(ts), "quantity": quantity, "price": price,
                                                    "reason": reason})
            conn.execute(
                """UPDATE positions SET quantity=quantity-?, entry_costs=entry_costs-?,
                   realized_partial=realized_partial+?, last_price=?, meta=? WHERE id=?""",
                (quantity, share, pnl, price, json.dumps(meta), position_id),
            )
            conn.execute("UPDATE books SET cash=cash+?, updated_ts=? WHERE book=?",
                         (quantity * price - costs, _iso(ts), r["book"]))
            return pnl

    def add_to_position(self, position_id: int, quantity: int, *, ts: datetime, price: float,
                        costs: float) -> None:
        """Buy more of an open position (the core builds positions over several days)."""
        with self.tx() as conn:
            r = conn.execute("SELECT * FROM positions WHERE id=? AND status='open'", (position_id,)).fetchone()
            if r is None:
                raise ValueError(f"position {position_id} is not open")
            total = r["quantity"] + quantity
            avg = (r["quantity"] * r["entry_price"] + quantity * price) / total
            conn.execute("UPDATE positions SET quantity=?, entry_price=?, entry_costs=entry_costs+?, last_price=? "
                         "WHERE id=?", (total, avg, costs, price, position_id))
            conn.execute("UPDATE books SET cash=cash-?, updated_ts=? WHERE book=?",
                         (quantity * price + costs, _iso(ts), r["book"]))

    def update_marks(self, prices: Dict[str, float], book: Optional[str] = None,
                     ts: Optional[datetime] = None) -> None:
        """Latest price for open positions; with `ts`, also kept as price history for
        held stocks (the monitoring dashboard charts it)."""
        with self.tx() as conn:
            for symbol, price in prices.items():
                if book:
                    cur = conn.execute("UPDATE positions SET last_price=? WHERE status='open' AND symbol=? AND book=?",
                                       (price, symbol, book))
                else:
                    cur = conn.execute("UPDATE positions SET last_price=? WHERE status='open' AND symbol=?",
                                       (price, symbol))
                if ts is not None and book and cur.rowcount:
                    conn.execute("INSERT INTO marks(ts, book, symbol, price) VALUES (?,?,?,?)",
                                 (_iso(ts), book, symbol, price))

    def adjust_for_corporate_action(self, position_id: int, qty_num: int, qty_den: int, ts: datetime,
                                    label: str) -> dict:
        """A bonus or split on a held stock: quantity times qty_num/qty_den (rounded down, as
        the depository credits whole shares), entry, stop, target and last price divided by
        the same ratio. Value, cost and risk are unchanged. Returns old and new figures."""
        f = qty_den / qty_num
        with self.tx() as conn:
            r = conn.execute("SELECT * FROM positions WHERE id=? AND status='open'", (position_id,)).fetchone()
            if r is None:
                raise ValueError(f"no open position {position_id}")
            meta = json.loads(r["meta"] or "{}")
            new_qty = r["quantity"] * qty_num // qty_den

            def scale(x):
                return None if x is None else round(x * f, 4)

            if meta.get("original_quantity"):
                meta["original_quantity"] = meta["original_quantity"] * qty_num // qty_den
            meta.setdefault("corporate_actions", []).append(
                {"ts": _iso(ts), "action": label, "price_factor": f,
                 "quantity_before": r["quantity"], "quantity_after": new_qty,
                 "entry_before": r["entry_price"], "stop_before": r["stop"]})
            conn.execute("UPDATE positions SET quantity=?, entry_price=?, stop=?, target=?, last_price=?, meta=? "
                         "WHERE id=?",
                         (new_qty, scale(r["entry_price"]), scale(r["stop"]), scale(r["target"]),
                          scale(r["last_price"]), json.dumps(meta), position_id))
            conn.execute("INSERT INTO events(ts, kind, detail) VALUES (?,?,?)",
                         (_iso(ts), "corporate_action",
                          json.dumps({"book": r["book"], "symbol": r["symbol"], "position": position_id,
                                      "action": label, "quantity": [r["quantity"], new_qty]})))
        return {"symbol": r["symbol"], "quantity": (r["quantity"], new_qty),
                "entry": (r["entry_price"], scale(r["entry_price"])), "stop": (r["stop"], scale(r["stop"]))}

    def mark_history(self, book: str, since: Optional[datetime] = None) -> List[dict]:
        sql, args = "SELECT ts, symbol, price FROM marks WHERE book=?", [book]
        if since:
            sql += " AND ts>=?"
            args.append(_iso(since))
        return [dict(r) for r in self._q(sql + " ORDER BY ts", tuple(args))]

    def update_position_meta(self, position_id: int, **changes) -> None:
        with self.tx() as conn:
            r = conn.execute("SELECT meta FROM positions WHERE id=?", (position_id,)).fetchone()
            meta = json.loads(r["meta"] or "{}")
            meta.update(changes)
            conn.execute("UPDATE positions SET meta=? WHERE id=?", (json.dumps(meta), position_id))

    def closed_positions(self, book: Optional[str] = None, part: Optional[Part] = None,
                         day: Optional[date] = None) -> List[dict]:
        sql, args = "SELECT * FROM positions WHERE status='closed'", []
        if book:
            sql += " AND book=?"
            args.append(book)
        if part:
            sql += " AND part=?"
            args.append(part.value)
        if day:
            sql += " AND substr(exit_ts,1,10)=?"
            args.append(day.isoformat())
        return [dict(r) for r in self._q(sql + " ORDER BY id", tuple(args))]

    def orders(self, book: Optional[str] = None, day: Optional[date] = None, part: Optional[Part] = None) -> List[dict]:
        sql, args = "SELECT * FROM orders WHERE 1=1", []
        if book:
            sql += " AND book=?"
            args.append(book)
        if day:
            sql += " AND substr(ts,1,10)=?"
            args.append(day.isoformat())
        if part:
            sql += " AND part=?"
            args.append(part.value)
        return [dict(r) for r in self._q(sql + " ORDER BY id", tuple(args))]

    def symbols_entered_today(self, book: str, part: Part, day: date) -> set:
        rows = self._q(
            "SELECT DISTINCT symbol FROM orders WHERE book=? AND part=? AND side='BUY' AND status='FILLED' AND substr(ts,1,10)=?",
            (book, part.value, day.isoformat()),
        )
        return {r["symbol"] for r in rows}

    def entries_today(self, book: str, part: Part, day: date) -> int:
        rows = self._q(
            "SELECT COUNT(*) AS n FROM orders WHERE book=? AND part=? AND side='BUY' AND status='FILLED' AND substr(ts,1,10)=?",
            (book, part.value, day.isoformat()),
        )
        return int(rows[0]["n"])

    def measured_slippage_pct(self, book: str, min_orders: int) -> Optional[float]:
        rows = self._q(
            "SELECT AVG(ABS(slippage_pct)) AS s, COUNT(*) AS n FROM orders WHERE book=? AND status='FILLED' AND slippage_pct IS NOT NULL",
            (book,),
        )
        if rows and rows[0]["n"] >= min_orders:
            return float(rows[0]["s"])
        return None

    # ------------------------------------------------------------------ tax
    def record_tax(self, *, ts: datetime, book: str, part: Part, symbol: str, gain: float, category: str,
                   est_tax: float, position_id: int) -> None:
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO tax_events(ts, book, part, symbol, gain, category, est_tax, position_id) VALUES (?,?,?,?,?,?,?,?)",
                (_iso(ts), book, part.value, symbol, gain, category, est_tax, position_id),
            )

    def tax_for_position(self, position_id: int) -> float:
        rows = self._q("SELECT COALESCE(SUM(est_tax),0) AS t FROM tax_events WHERE position_id=?", (position_id,))
        return float(rows[0]["t"])

    # ------------------------------------------------------------------ modes, kill switch, halts
    def get_mode(self, part: Part) -> Mode:
        rows = self._q("SELECT mode FROM part_modes WHERE part=?", (part.value,))
        return Mode(rows[0]["mode"]) if rows else DEFAULT_MODES[part]

    def modes(self) -> Dict[Part, Mode]:
        return {p: self.get_mode(p) for p in Part}

    def set_mode(self, part: Part, mode: Mode, ts: datetime, actor: str, note: str = "") -> Mode:
        old = self.get_mode(part)
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO part_modes(part, mode, updated_ts) VALUES (?,?,?) "
                "ON CONFLICT(part) DO UPDATE SET mode=excluded.mode, updated_ts=excluded.updated_ts",
                (part.value, mode.value, _iso(ts)),
            )
            conn.execute(
                "INSERT INTO mode_changes(ts, part, old_mode, new_mode, actor, note) VALUES (?,?,?,?,?,?)",
                (_iso(ts), part.value, old.value, mode.value, actor, note),
            )
        return old

    def mode_changes(self) -> List[dict]:
        return [dict(r) for r in self._q("SELECT * FROM mode_changes ORDER BY id")]

    def kill_switch(self) -> dict:
        rows = self._q("SELECT * FROM kill_switch WHERE id=1")
        return dict(rows[0]) if rows else {"active": 0}

    def set_kill_switch(self, active: bool, ts: datetime, actor: str, note: str = "") -> None:
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO kill_switch(id, active, ts, actor, note) VALUES (1,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET active=excluded.active, ts=excluded.ts, actor=excluded.actor, note=excluded.note",
                (1 if active else 0, _iso(ts), actor, note),
            )
        self.log_event(ts, "kill_switch", f"{'ON' if active else 'OFF'} by {actor}: {note}")

    def halt_part_for_day(self, book: str, part: Part, day: date, ts: datetime, reason: str) -> bool:
        with self.tx() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO day_halts(book, part, day, ts, reason) VALUES (?,?,?,?,?)",
                (book, part.value, day.isoformat(), _iso(ts), reason),
            )
            if cur.rowcount == 0 and not str(reason).startswith("alarm:"):
                # A rule halt (loss stop, profit lock, brake) after an alarm halt takes its place,
                # so /clear, which lifts only alarm halts, cannot lift the rule's halt.
                conn.execute("UPDATE day_halts SET reason=?, ts=? WHERE book=? AND part=? AND day=? "
                             "AND reason LIKE 'alarm:%'", (reason, _iso(ts), book, part.value, day.isoformat()))
            return cur.rowcount > 0

    def lift_alarm_halts(self, day: date, book: Optional[str] = None) -> int:
        """Remove today's halts that an alarm caused (Risk's all-clear plus the owner's confirmation;
        in paper, the all-clear alone). Halts from the daily loss stop, the profit lock or brakes are
        never lifted here. `book`: only that book's."""
        sql, args = "DELETE FROM day_halts WHERE day=? AND reason LIKE 'alarm:%'", [day.isoformat()]
        if book:
            sql += " AND book=?"
            args.append(book)
        with self.tx() as conn:
            return conn.execute(sql, tuple(args)).rowcount

    def alarm_halts(self, day: date, book: str) -> List[dict]:
        return [dict(r) for r in self._q("SELECT * FROM day_halts WHERE day=? AND book=? AND reason LIKE 'alarm:%'",
                                         (day.isoformat(), book))]

    # ------------------------------------------------------------------ release gate (Supervisor)
    def record_gate(self, fingerprint: str, ts: datetime, passed: bool, detail: str = "") -> None:
        with self.tx() as conn:
            conn.execute("INSERT INTO release_gate(fingerprint, ts, passed, detail) VALUES (?,?,?,?)",
                         (fingerprint, _iso(ts), int(passed), detail[:2000]))

    def gate_runs(self, fingerprint: Optional[str] = None, limit: int = 20) -> List[dict]:
        sql, args = "SELECT * FROM release_gate", ()
        if fingerprint:
            sql, args = sql + " WHERE fingerprint=?", (fingerprint,)
        return [dict(r) for r in self._q(sql + " ORDER BY rowid DESC LIMIT ?", args + (limit,))]

    def gate_passed(self, fingerprint: str) -> bool:
        runs = self.gate_runs(fingerprint, limit=1)
        return bool(runs and runs[0]["passed"])

    # ------------------------------------------------------------------ strategy register (Learning)
    def set_strategy(self, name: str, part: str, stage: str, ts: datetime, note: str = "", by: str = "") -> None:
        with self.tx() as conn:
            conn.execute("INSERT INTO strategies(name, part, stage, since, note) VALUES (?,?,?,?,?) "
                         "ON CONFLICT(name) DO UPDATE SET part=excluded.part, stage=excluded.stage, "
                         "since=excluded.since, note=excluded.note", (name, part, stage, _iso(ts), note))
            conn.execute("INSERT INTO strategy_stages(ts, name, stage, note, by) VALUES (?,?,?,?,?)",
                         (_iso(ts), name, stage, note, by))

    def strategies(self) -> List[dict]:
        return [dict(r) for r in self._q("SELECT * FROM strategies ORDER BY part, name")]

    def strategy_history(self, name: Optional[str] = None) -> List[dict]:
        sql, args = "SELECT * FROM strategy_stages", ()
        if name:
            sql, args = sql + " WHERE name=?", (name,)
        return [dict(r) for r in self._q(sql + " ORDER BY id", args)]

    def is_halted(self, book: str, part: Part, day: date) -> bool:
        return bool(self._q("SELECT 1 FROM day_halts WHERE book=? AND part=? AND day=?",
                            (book, part.value, day.isoformat())))

    def halt_reason(self, book: str, part: Part, day: date) -> Optional[str]:
        rows = self._q("SELECT reason FROM day_halts WHERE book=? AND part=? AND day=?",
                       (book, part.value, day.isoformat()))
        return (rows[0]["reason"] or "") if rows else None

    def last_mark_before(self, book: str, symbol: str, ts: datetime, since: datetime) -> Optional[float]:
        """The last recorded price of a held stock before `ts` and not before `since` (the
        position's entry: an earlier holding of the same stock has its own, older marks)."""
        rows = self._q("SELECT price FROM marks WHERE book=? AND symbol=? AND ts<? AND ts>=? "
                       "ORDER BY ts DESC LIMIT 1", (book, symbol, _iso(ts), _iso(since)))
        return rows[0]["price"] if rows else None

    # ------------------------------------------------------------------ data checks, alerts, heartbeat
    def record_data_check(self, ts: datetime, book: str, symbol: str, check: str, ok: bool, detail: str = "") -> None:
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO data_checks(ts, book, symbol, check_name, ok, detail) VALUES (?,?,?,?,?,?)",
                (_iso(ts), book, symbol, check, 1 if ok else 0, detail),
            )

    def data_checks(self, day: date, failed_only: bool = True) -> List[dict]:
        sql = "SELECT * FROM data_checks WHERE substr(ts,1,10)=?" + (" AND ok=0" if failed_only else "")
        return [dict(r) for r in self._q(sql + " ORDER BY id", (day.isoformat(),))]

    def recent_checks(self, check: str, book: str, limit: int = 5000) -> List[dict]:
        """The latest rows of one kind of data check for a book, newest first."""
        return [dict(r) for r in self._q("SELECT * FROM data_checks WHERE check_name=? AND book=? ORDER BY id DESC "
                                         "LIMIT ?", (check, book, int(limit)))]

    def record_alert(self, ts: datetime, message: str, dedupe_key: Optional[str] = None) -> int:
        """The new alert's id, or 0 if an alert with the same key was already sent (deduplicated)."""
        with self.tx() as conn:
            if dedupe_key and conn.execute("SELECT 1 FROM alerts WHERE dedupe_key=?", (dedupe_key,)).fetchone():
                return 0
            cur = conn.execute("INSERT INTO alerts(ts, dedupe_key, message) VALUES (?,?,?)",
                               (_iso(ts), dedupe_key, message))
            return int(cur.lastrowid)

    def set_alert_pending(self, alert_id: int, pending: int) -> None:
        """1: waiting for a retry; 0: sent; 2: given up."""
        with self.tx() as conn:
            conn.execute("UPDATE alerts SET pending=? WHERE id=?", (pending, alert_id))

    def pending_alerts(self, limit: int = 20) -> List[dict]:
        return [dict(r) for r in self._q("SELECT * FROM alerts WHERE pending=1 ORDER BY id LIMIT ?", (limit,))]

    def alerts(self, limit: int = 100) -> List[dict]:
        return [dict(r) for r in self._q("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,))]

    def beat(self, name: str, ts: datetime, detail: str = "") -> None:
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO heartbeat(name, ts, detail) VALUES (?,?,?) "
                "ON CONFLICT(name) DO UPDATE SET ts=excluded.ts, detail=excluded.detail",
                (name, _iso(ts), detail),
            )

    def last_beat(self, name: str) -> Optional[datetime]:
        rows = self._q("SELECT ts FROM heartbeat WHERE name=?", (name,))
        return datetime.fromisoformat(rows[0]["ts"]) if rows else None

    def beat_detail(self, name: str) -> Optional[dict]:
        """{'ts': datetime, 'detail': str} of a heartbeat, or None."""
        rows = self._q("SELECT ts, detail FROM heartbeat WHERE name=?", (name,))
        return {"ts": datetime.fromisoformat(rows[0]["ts"]), "detail": rows[0]["detail"] or ""} if rows else None

    # ------------------------------------------------------------------ the agents' message board
    def post_message(self, ts: datetime, sender: str, kind: str, subject: str = "", body: Optional[dict] = None,
                     recipient: str = "", ref: Optional[int] = None) -> int:
        """One message on the board (axon/agents.py): every job, result, order proposal, verdict and
        alarm, with its sender and time, so any decision can be traced later."""
        with self.tx() as conn:
            cur = conn.execute("INSERT INTO messages(ts, sender, recipient, kind, subject, body, ref) "
                               "VALUES (?,?,?,?,?,?,?)",
                               (_iso(ts), sender, recipient, kind, subject[:300],
                                json.dumps(body or {}, default=str), ref))
            return int(cur.lastrowid)

    def messages(self, *, since: Optional[datetime] = None, agent: Optional[str] = None,
                 kinds: Optional[Sequence[str]] = None, ref: Optional[int] = None, limit: int = 200) -> List[dict]:
        """Newest first. `agent` matches the sender or the recipient."""
        sql, args = "SELECT * FROM messages WHERE 1=1", []
        if since is not None:
            sql += " AND ts >= ?"
            args.append(_iso(since))
        if agent:
            sql += " AND (sender=? OR recipient=?)"
            args += [agent, agent]
        if kinds:
            sql += f" AND kind IN ({','.join('?' * len(kinds))})"
            args += list(kinds)
        if ref is not None:
            sql += " AND (ref=? OR id=?)"
            args += [ref, ref]
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        out = []
        for r in self._q(sql, tuple(args)):
            d = dict(r)
            try:
                d["body"] = json.loads(d["body"] or "{}")
            except ValueError:
                d["body"] = {}
            out.append(d)
        return out

    # ------------------------------------------------------------------ decision capture (peer review)
    def record_decisions(self, rows: Sequence[dict]) -> int:
        """One row per scanned symbol per decision cycle: its terminal outcome and why
        (axon/decisions.py). Passive: written after the cycle's decisions are made."""
        if not rows:
            return 0
        with self.tx() as conn:
            conn.executemany(
                "INSERT INTO decisions(ts, day, book, part, strategy, symbol, sector, outcome, reason, detail, "
                "score, rank, price, price_ts) VALUES (:ts,:day,:book,:part,:strategy,:symbol,:sector,:outcome,"
                ":reason,:detail,:score,:rank,:price,:price_ts)", rows)
        return len(rows)

    def decisions(self, book: str, day: Optional[date] = None, part: Optional[Part] = None,
                  since: Optional[date] = None) -> List[dict]:
        sql, args = "SELECT * FROM decisions WHERE book=?", [book]
        if day:
            sql += " AND day=?"
            args.append(day.isoformat())
        if since:
            sql += " AND day>=?"
            args.append(since.isoformat())
        if part:
            sql += " AND part=?"
            args.append(part.value)
        return [dict(r) for r in self._q(sql + " ORDER BY ts, id", tuple(args))]

    def log_event(self, ts: datetime, kind: str, detail: str) -> None:
        with self.tx() as conn:
            conn.execute("INSERT INTO events(ts, kind, detail) VALUES (?,?,?)", (_iso(ts), kind, detail))

    def events(self, kind: Optional[str] = None, since: Optional[datetime] = None) -> List[dict]:
        where, args = [], []
        if kind:
            where.append("kind=?")
            args.append(kind)
        if since:
            where.append("ts>=?")
            args.append(_iso(since))
        sql = "SELECT * FROM events" + (" WHERE " + " AND ".join(where) if where else "")
        return [dict(r) for r in self._q(sql + " ORDER BY id", tuple(args))]

    # ------------------------------------------------------------------ savings and activity
    def deposits(self, book: str, month: str) -> float:
        """New money recorded in a month (YYYY-MM)."""
        rows = self._q("SELECT COALESCE(SUM(amount),0) AS a FROM cash_flows WHERE book=? AND kind='deposit' "
                       "AND substr(ts,1,7)=?", (book, month))
        return float(rows[0]["a"])

    def first_activity(self, book: str, part: Part) -> Optional[datetime]:
        """When the part first held a position in this book (length of the paper run)."""
        rows = self._q("SELECT MIN(entry_ts) AS t FROM positions WHERE book=? AND part=?", (book, part.value))
        return datetime.fromisoformat(rows[0]["t"]) if rows and rows[0]["t"] else None

    def order_counts(self, book: str, month: str) -> dict:
        """Orders placed and filled in a month (order-to-trade ratio for the monthly review)."""
        rows = self._q("SELECT COUNT(*) AS n, SUM(CASE WHEN status='FILLED' THEN 1 ELSE 0 END) AS f FROM orders "
                       "WHERE book=? AND substr(ts,1,7)=?", (book, month))
        return {"placed": int(rows[0]["n"] or 0), "filled": int(rows[0]["f"] or 0)}

    # ------------------------------------------------------------------ core state
    def core_state(self, book: str) -> dict:
        with self.tx() as conn:
            conn.execute("INSERT OR IGNORE INTO core_state(book) VALUES (?)", (book,))
            return dict(conn.execute("SELECT * FROM core_state WHERE book=?", (book,)).fetchone())

    def set_core_state(self, book: str, ts: datetime, **changes) -> None:
        allowed = {"crash_stage", "nifty_peak", "last_rebalance"}
        bad = set(changes) - allowed
        if bad:
            raise ValueError(f"unknown core state fields: {bad}")
        self.core_state(book)
        with self.tx() as conn:
            for key, value in changes.items():
                conn.execute(f"UPDATE core_state SET {key}=?, updated_ts=? WHERE book=?", (value, _iso(ts), book))

    def record_screen(self, symbol: str, quarter: str, passed: bool, ts: datetime) -> None:
        with self.tx() as conn:
            conn.execute("INSERT OR REPLACE INTO core_screen(symbol, quarter, passed, ts) VALUES (?,?,?,?)",
                         (symbol, quarter, 1 if passed else 0, _iso(ts)))

    def screen_history(self, symbol: str) -> List[dict]:
        """Newest quarter first."""
        return [dict(r) for r in self._q("SELECT * FROM core_screen WHERE symbol=? ORDER BY quarter DESC",
                                         (symbol,))]

    # ------------------------------------------------------------------ benchmark (Nifty 50 daily close)
    def save_benchmark(self, day: date, close: float) -> None:
        with self.tx() as conn:
            conn.execute("INSERT OR REPLACE INTO benchmark(day, close) VALUES (?,?)", (day.isoformat(), close))

    def benchmark_series(self) -> Dict[str, float]:
        return {r["day"]: float(r["close"]) for r in self._q("SELECT day, close FROM benchmark ORDER BY day")}

    # ------------------------------------------------------------------ liquidity
    def save_adtv(self, symbol: str, day: date, value: float) -> None:
        with self.tx() as conn:
            conn.execute("INSERT OR REPLACE INTO adtv(symbol, day, value) VALUES (?,?,?)",
                         (symbol, day.isoformat(), value))

    def save_adtvs(self, rows: Sequence[Tuple[str, date, float]]) -> None:
        """Many stocks' ADTV in one transaction (the intraday universe builder)."""
        with self.tx() as conn:
            conn.executemany("INSERT OR REPLACE INTO adtv(symbol, day, value) VALUES (?,?,?)",
                             [(s, d.isoformat(), v) for s, d, v in rows])

    def latest_adtv_day(self, symbol: str) -> Optional[date]:
        rows = self._q("SELECT MAX(day) AS d FROM adtv WHERE symbol=?", (symbol,))
        return date.fromisoformat(rows[0]["d"]) if rows and rows[0]["d"] else None

    def latest_adtvs(self, symbols: Sequence[str]) -> Dict[str, float]:
        """Each stock's latest ADTV in one query (1,000 stocks a cycle for intraday)."""
        if not symbols:
            return {}
        rows = self._q("SELECT a.symbol, a.value FROM adtv a JOIN (SELECT symbol, MAX(day) AS d FROM adtv "
                       "GROUP BY symbol) m ON a.symbol = m.symbol AND a.day = m.d")
        want = set(symbols)
        return {r["symbol"]: float(r["value"]) for r in rows if r["symbol"] in want}

    def latest_adtv(self, symbol: str) -> Optional[float]:
        rows = self._q("SELECT value FROM adtv WHERE symbol=? ORDER BY day DESC LIMIT 1", (symbol,))
        return float(rows[0]["value"]) if rows else None
