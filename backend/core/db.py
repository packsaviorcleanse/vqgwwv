# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""SQLite persistence: journal, trades, accounts, strategy deployments, orders (idempotency), paper books,
position metadata, persisted AEGIS state, agent events, reviews and settings.

The schema is additive: ``_migrate`` adds new tables and columns to databases created by older versions, so an
existing ``quantpilot.db`` upgrades in place without losing anything.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("quantpilot.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    instrument TEXT,
    signal_id TEXT,
    outcome TEXT NOT NULL,
    summary TEXT,
    trace TEXT
);
CREATE TABLE IF NOT EXISTS trades (
    id TEXT PRIMARY KEY,
    signal_id TEXT,
    instrument TEXT,
    direction TEXT,
    venue TEXT,
    ticket INTEGER,
    volume REAL,
    entry REAL,
    exit REAL,
    pnl REAL,
    opened_at REAL,
    closed_at REAL,
    reason TEXT
);
CREATE TABLE IF NOT EXISTS mt5_orders (
    signal_id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    ticket INTEGER,
    status TEXT NOT NULL,
    retcode INTEGER,
    message TEXT,
    price REAL,
    request TEXT
);
CREATE TABLE IF NOT EXISTS mt5_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT,
    symbol TEXT,
    retcode INTEGER,
    ticket INTEGER,
    price REAL,
    volume REAL,
    message TEXT,
    request TEXT
);
CREATE TABLE IF NOT EXISTS reviews (
    day TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    text TEXT
);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    broker TEXT NOT NULL,
    label TEXT,
    config TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    armed INTEGER NOT NULL DEFAULT 0,
    created REAL,
    updated REAL
);
CREATE TABLE IF NOT EXISTS deployments (
    id TEXT PRIMARY KEY,
    strategy TEXT NOT NULL,
    account_id TEXT NOT NULL,
    instruments TEXT NOT NULL,
    params TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created REAL,
    updated REAL
);
CREATE TABLE IF NOT EXISTS orders (
    key TEXT PRIMARY KEY,
    account_id TEXT,
    deployment_id TEXT,
    signal_id TEXT,
    ts REAL NOT NULL,
    status TEXT NOT NULL,
    broker_order_id TEXT,
    position_id TEXT,
    message TEXT,
    price REAL,
    volume REAL,
    request TEXT
);
CREATE TABLE IF NOT EXISTS positions_meta (
    account_id TEXT NOT NULL,
    position_id TEXT NOT NULL,
    data TEXT NOT NULL,
    open INTEGER NOT NULL DEFAULT 1,
    updated REAL,
    PRIMARY KEY (account_id, position_id)
);
CREATE TABLE IF NOT EXISTS paper_books (
    account_id TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    updated REAL
);
CREATE TABLE IF NOT EXISTS equity_points (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id TEXT NOT NULL,
    ts INTEGER NOT NULL,
    equity REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_equity_acc ON equity_points (account_id, id);
CREATE TABLE IF NOT EXISTS agent_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS instrument_catalog (
    account_id TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    updated REAL
);
"""

# columns added after the first release: (table, column, type)
ADDED_COLUMNS = [
    ("trades", "account_id", "TEXT"), ("trades", "deployment_id", "TEXT"), ("trades", "strategy", "TEXT"),
    ("decisions", "account_id", "TEXT"), ("decisions", "deployment_id", "TEXT"), ("decisions", "strategy", "TEXT"),
]
SCHEMA_VERSION = 2
EVENTS_KEEP = 600
EQUITY_KEEP = 3000


class Database:
    """Thread-safe thin wrapper over sqlite3."""

    def __init__(self, path: str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(SCHEMA)
            self._migrate()
            self._conn.commit()
        self.path = path

    def _migrate(self) -> None:
        for table, col, typ in ADDED_COLUMNS:
            cols = {r[1] for r in self._conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if col not in cols:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        self._conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _exec(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur

    def _all(self, sql: str, params: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    # ---------------------------------------------------------------- decisions
    def log_decision(self, instrument: str, signal_id: Optional[str], outcome: str, summary: str, trace: list[dict],
                     account_id: Optional[str] = None, deployment_id: Optional[str] = None, strategy: Optional[str] = None) -> int:
        cur = self._exec(
            "INSERT INTO decisions (ts, instrument, signal_id, outcome, summary, trace, account_id, deployment_id, strategy)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (time.time(), instrument, signal_id, outcome, summary, json.dumps(trace, default=str), account_id, deployment_id, strategy),
        )
        return int(cur.lastrowid or 0)

    def decisions(self, limit: int = 200, outcome: Optional[str] = None) -> list[dict]:
        if outcome:
            rows = self._all("SELECT * FROM decisions WHERE outcome=? ORDER BY id DESC LIMIT ?", (outcome, limit))
        else:
            rows = self._all("SELECT * FROM decisions ORDER BY id DESC LIMIT ?", (limit,))
        for r in rows:
            r["trace"] = json.loads(r["trace"] or "[]")
        return rows

    def decisions_since(self, ts: float) -> list[dict]:
        rows = self._all("SELECT * FROM decisions WHERE ts>=? ORDER BY id", (ts,))
        for r in rows:
            r["trace"] = json.loads(r["trace"] or "[]")
        return rows

    # ---------------------------------------------------------------- trades
    def record_trade(self, p: dict) -> None:
        self._exec(
            "INSERT OR REPLACE INTO trades (id, signal_id, instrument, direction, venue, ticket, volume, entry, exit, pnl,"
            " opened_at, closed_at, reason, account_id, deployment_id, strategy) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (p["id"], p["signal_id"], p["instrument"], p["direction"], p.get("venue", "paper"), p.get("ticket"),
             p["initial_volume"], p["entry_price"], p.get("exit_price"), p.get("realized_pnl", 0.0),
             p["opened_at"], p.get("closed_at"), p.get("close_reason"), p.get("account_id"), p.get("deployment_id"),
             p.get("strategy")),
        )

    def has_trade(self, trade_id: str) -> bool:
        return bool(self._all("SELECT 1 FROM trades WHERE id=?", (trade_id,)))

    def trades(self, limit: int = 500, account_id: Optional[str] = None) -> list[dict]:
        if account_id:
            return self._all("SELECT * FROM trades WHERE account_id=? ORDER BY closed_at DESC LIMIT ?", (account_id, limit))
        return self._all("SELECT * FROM trades ORDER BY closed_at DESC LIMIT ?", (limit,))

    def trades_since(self, ts: float) -> list[dict]:
        return self._all("SELECT * FROM trades WHERE closed_at>=?", (ts,))

    # ---------------------------------------------------------------- MT5 idempotency
    def claim_signal(self, signal_id: str, request: dict) -> bool:
        """Atomically reserve a signal for MT5 execution. False if it was already claimed."""
        try:
            self._exec(
                "INSERT INTO mt5_orders (signal_id, ts, status, request) VALUES (?,?,?,?)",
                (signal_id, time.time(), "pending", json.dumps(request, default=str)),
            )
            return True
        except sqlite3.IntegrityError:
            return False

    def finish_signal(self, signal_id: str, status: str, retcode: Optional[int], message: str, ticket: Optional[int], price: Optional[float]) -> None:
        self._exec(
            "UPDATE mt5_orders SET status=?, retcode=?, message=?, ticket=?, price=? WHERE signal_id=?",
            (status, retcode, message, ticket, price, signal_id),
        )

    def signal_order(self, signal_id: str) -> Optional[dict]:
        rows = self._all("SELECT * FROM mt5_orders WHERE signal_id=?", (signal_id,))
        return rows[0] if rows else None

    def log_mt5(self, kind: str, symbol: str, retcode: Optional[int], ticket: Optional[int], price: Optional[float],
                volume: Optional[float], message: str, request: Optional[dict] = None) -> dict:
        row = {"ts": time.time(), "kind": kind, "symbol": symbol, "retcode": retcode, "ticket": ticket,
               "price": price, "volume": volume, "message": message, "request": json.dumps(request or {}, default=str)}
        self._exec(
            "INSERT INTO mt5_log (ts, kind, symbol, retcode, ticket, price, volume, message, request) VALUES (?,?,?,?,?,?,?,?,?)",
            tuple(row.values()),
        )
        return row

    def mt5_log(self, limit: int = 100) -> list[dict]:
        return self._all("SELECT * FROM mt5_log ORDER BY id DESC LIMIT ?", (limit,))

    # ---------------------------------------------------------------- reviews / kv
    def save_review(self, day: str, text: str) -> None:
        self._exec("INSERT OR REPLACE INTO reviews VALUES (?,?,?)", (day, time.time(), text))

    def reviews(self, limit: int = 30) -> list[dict]:
        return self._all("SELECT * FROM reviews ORDER BY day DESC LIMIT ?", (limit,))

    def kv_get(self, key: str, default: Any = None) -> Any:
        rows = self._all("SELECT value FROM kv WHERE key=?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def kv_set(self, key: str, value: Any) -> None:
        self._exec("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, json.dumps(value, default=str)))

    def kv_delete(self, key: str) -> None:
        self._exec("DELETE FROM kv WHERE key=?", (key,))

    # ---------------------------------------------------------------- accounts / deployments
    def accounts(self) -> list[dict]:
        rows = self._all("SELECT * FROM accounts ORDER BY created")
        for r in rows:
            r["config"] = json.loads(r["config"] or "{}")
            r["enabled"], r["armed"] = bool(r["enabled"]), bool(r["armed"])
        return rows

    def save_account(self, a: dict) -> None:
        now = time.time()
        self._exec("INSERT INTO accounts (id, broker, label, config, enabled, armed, created, updated) VALUES (?,?,?,?,?,?,?,?)"
                   " ON CONFLICT(id) DO UPDATE SET broker=excluded.broker, label=excluded.label, config=excluded.config,"
                   " enabled=excluded.enabled, armed=excluded.armed, updated=excluded.updated",
                   (a["id"], a["broker"], a.get("label", ""), json.dumps(a.get("config") or {}), int(bool(a.get("enabled", True))),
                    int(bool(a.get("armed", False))), a.get("created") or now, now))

    def delete_account(self, account_id: str) -> None:
        self._exec("DELETE FROM accounts WHERE id=?", (account_id,))

    def deployments(self) -> list[dict]:
        rows = self._all("SELECT * FROM deployments ORDER BY created")
        for r in rows:
            r["instruments"] = json.loads(r["instruments"] or "[]")
            r["params"] = json.loads(r["params"] or "{}")
        return rows

    def save_deployment(self, d: dict) -> None:
        now = time.time()
        self._exec("INSERT INTO deployments (id, strategy, account_id, instruments, params, status, created, updated)"
                   " VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET strategy=excluded.strategy,"
                   " account_id=excluded.account_id, instruments=excluded.instruments, params=excluded.params,"
                   " status=excluded.status, updated=excluded.updated",
                   (d["id"], d["strategy"], d["account_id"], json.dumps(d["instruments"]), json.dumps(d.get("params") or {}),
                    d.get("status", "active"), d.get("created") or now, now))

    def delete_deployment(self, dep_id: str) -> None:
        self._exec("DELETE FROM deployments WHERE id=?", (dep_id,))

    # ---------------------------------------------------------------- order idempotency (every broker)
    def claim_order(self, account_id: str, signal_id: str, deployment_id: str, request: dict) -> bool:
        """Atomically reserve (account, signal) for execution. False if it was already claimed."""
        try:
            self._exec("INSERT INTO orders (key, account_id, deployment_id, signal_id, ts, status, request) VALUES (?,?,?,?,?,?,?)",
                       (f"{account_id}:{signal_id}", account_id, deployment_id, signal_id, time.time(), "pending",
                        json.dumps(request, default=str)))
            return True
        except sqlite3.IntegrityError:
            return False

    def finish_order(self, account_id: str, signal_id: str, status: str, message: str, broker_order_id: Optional[str] = None,
                     position_id: Optional[str] = None, price: Optional[float] = None, volume: Optional[float] = None) -> None:
        self._exec("UPDATE orders SET status=?, message=?, broker_order_id=?, position_id=?, price=?, volume=? WHERE key=?",
                   (status, message, broker_order_id, position_id, price, volume, f"{account_id}:{signal_id}"))

    def order(self, account_id: str, signal_id: str) -> Optional[dict]:
        rows = self._all("SELECT * FROM orders WHERE key=?", (f"{account_id}:{signal_id}",))
        return rows[0] if rows else None

    # ---------------------------------------------------------------- position metadata (management + attribution)
    def save_position_meta(self, account_id: str, position_id: str, data: dict, open_: bool = True) -> None:
        self._exec("INSERT OR REPLACE INTO positions_meta (account_id, position_id, data, open, updated) VALUES (?,?,?,?,?)",
                   (account_id, str(position_id), json.dumps(data, default=str), int(open_), time.time()))

    def positions_meta(self, account_id: str, open_only: bool = True) -> dict[str, dict]:
        sql = "SELECT position_id, data FROM positions_meta WHERE account_id=?" + (" AND open=1" if open_only else "")
        return {r["position_id"]: json.loads(r["data"]) for r in self._all(sql, (account_id,))}

    def close_position_meta(self, account_id: str, position_id: str) -> None:
        self._exec("UPDATE positions_meta SET open=0, updated=? WHERE account_id=? AND position_id=?",
                   (time.time(), account_id, str(position_id)))

    # ---------------------------------------------------------------- paper books + equity
    def save_paper_book(self, account_id: str, data: dict) -> None:
        self._exec("INSERT OR REPLACE INTO paper_books VALUES (?,?,?)", (account_id, json.dumps(data, default=str), time.time()))

    def paper_book(self, account_id: str) -> Optional[dict]:
        rows = self._all("SELECT data FROM paper_books WHERE account_id=?", (account_id,))
        return json.loads(rows[0]["data"]) if rows else None

    def add_equity_point(self, account_id: str, ts: int, equity: float) -> None:
        with self._lock:
            cur = self._conn.execute("INSERT INTO equity_points (account_id, ts, equity) VALUES (?,?,?)", (account_id, int(ts), float(equity)))
            if (cur.lastrowid or 0) % 200 == 0:  # trim now and then
                self._conn.execute("DELETE FROM equity_points WHERE account_id=? AND id <= (SELECT id FROM equity_points"
                                   " WHERE account_id=? ORDER BY id DESC LIMIT 1 OFFSET ?)", (account_id, account_id, EQUITY_KEEP))
            self._conn.commit()

    def equity_points(self, account_id: str, limit: int = 800) -> list[dict]:
        rows = self._all("SELECT ts AS time, equity FROM equity_points WHERE account_id=? ORDER BY id DESC LIMIT ?", (account_id, limit))
        return rows[::-1]

    # ---------------------------------------------------------------- agent events (restores the live feed after a reload)
    def add_event(self, kind: str, data: dict) -> None:
        with self._lock:
            cur = self._conn.execute("INSERT INTO agent_events (ts, kind, data) VALUES (?,?,?)",
                                     (time.time(), kind, json.dumps(data, default=str)))
            if (cur.lastrowid or 0) % 100 == 0:
                self._conn.execute("DELETE FROM agent_events WHERE id <= ?", ((cur.lastrowid or 0) - EVENTS_KEEP,))
            self._conn.commit()

    def events(self, limit: int = 300, kinds: Optional[tuple[str, ...]] = None) -> list[dict]:
        if kinds:
            q = ",".join("?" * len(kinds))
            rows = self._all(f"SELECT kind, data, ts FROM agent_events WHERE kind IN ({q}) ORDER BY id DESC LIMIT ?", (*kinds, limit))
        else:
            rows = self._all("SELECT kind, data, ts FROM agent_events ORDER BY id DESC LIMIT ?", (limit,))
        return [{"kind": r["kind"], "ts": r["ts"], "data": json.loads(r["data"])} for r in rows[::-1]]

    # ---------------------------------------------------------------- instrument catalog cache
    def save_catalog(self, account_id: str, entries: list[dict]) -> None:
        self._exec("INSERT OR REPLACE INTO instrument_catalog VALUES (?,?,?)", (account_id, json.dumps(entries), time.time()))

    def catalog(self, account_id: str) -> Optional[list[dict]]:
        rows = self._all("SELECT data FROM instrument_catalog WHERE account_id=?", (account_id,))
        return json.loads(rows[0]["data"]) if rows else None

    # ---------------------------------------------------------------- reset
    def wipe(self, keep_accounts: bool) -> None:
        """Delete all local trading data (Settings > Reset to fresh start)."""
        tables = ["decisions", "trades", "orders", "positions_meta", "paper_books", "equity_points", "agent_events",
                  "reviews", "deployments", "mt5_log", "mt5_orders"]
        if not keep_accounts:
            tables += ["accounts", "instrument_catalog"]
        with self._lock:
            for t in tables:
                self._conn.execute(f"DELETE FROM {t}")
            keep = ("rules",) + (("mt5_symbol_map", "live_unlocked_logins", "live_unlocked_accounts", "mt5_server_offsets")
                                 if keep_accounts else ())
            self._conn.execute(f"DELETE FROM kv WHERE key NOT IN ({','.join('?' * len(keep))})", keep)
            self._conn.commit()
