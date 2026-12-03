# SPDX-License-Identifier: GPL-2.0-only
"""SQLite persistence: users, roles, sessions, tasks, events, audit log and the inventory."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable, Optional

SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS roles (
    name TEXT PRIMARY KEY,
    description TEXT NOT NULL DEFAULT '',
    permissions TEXT NOT NULL,           -- JSON list
    builtin INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    full_name TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL REFERENCES roles(name),
    enabled INTEGER NOT NULL DEFAULT 1,
    must_change_password INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL,
    password_changed REAL NOT NULL,
    last_login REAL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    csrf TEXT NOT NULL,
    created REAL NOT NULL,
    last_seen REAL NOT NULL,
    ip TEXT NOT NULL,
    user_agent TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    description TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    target_name TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,
    progress INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL,
    started REAL,
    finished REAL,
    result TEXT
);
CREATE INDEX IF NOT EXISTS tasks_created ON tasks(created);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    severity TEXT NOT NULL,
    category TEXT NOT NULL,
    message TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    target_name TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    username TEXT NOT NULL,
    ip TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS audit_ts ON audit(ts);
-- inventory of the console
CREATE TABLE IF NOT EXISTS datacenters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS hosts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    datacenter_id INTEGER NOT NULL REFERENCES datacenters(id),
    address TEXT NOT NULL,
    port INTEGER NOT NULL DEFAULT 443,
    thumbprint TEXT NOT NULL,             -- SHA-256 of the accepted host certificate
    token TEXT NOT NULL,                  -- the host's bearer token for this console (account lsxmc on the host)
    name TEXT NOT NULL DEFAULT '',
    added REAL NOT NULL,
    added_by TEXT NOT NULL DEFAULT '',
    disconnected INTEGER NOT NULL DEFAULT 0,
    UNIQUE(address, port)
);
"""

PERMISSIONS = {
    "inventory.view": "View the inventory: datacenters, hosts, VMs, containers, datastores, networks, tasks, alarms",
    "inventory.manage": "Add, move, connect, disconnect and remove hosts; create and remove datacenters",
    "vm.power": "Power operations on virtual machines and containers",
    "vm.snapshot": "Create, revert and delete VM snapshots",
    "vm.migrate": "Move virtual machines to another host",
    "vm.config": "Change the settings of virtual machines (Edit Settings: hardware, options, autostart)",
    "hosts.maintenance": "Put hosts into and out of maintenance mode",
    "hosts.update": "Check for and install updates on hosts",
    "hosts.power": "Restart or shut down hosts",
    "host.view": "View the console appliance (summary, configuration, update state)",
    "host.config": "Configure the console appliance (name, DNS, NTP, time, services, SSH, firewall, certificate, updates)",
    "host.power": "Restart or shut down the console appliance",
    "security.manage": "Manage users, roles and the directory (LDAP / Active Directory) of the console",
    "logs.view": "View system logs, events and the audit log",
}

BUILTIN_ROLES = {
    "Administrator": ("Full control of the console and of the hosts it manages", sorted(PERMISSIONS)),
    "Operator": ("Operate virtual machines and containers; read-only elsewhere",
                 ["inventory.view", "vm.power", "vm.snapshot", "host.view", "logs.view"]),
    "ReadOnly": ("View everything, change nothing", ["inventory.view", "host.view", "logs.view"]),
}


class Database:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(SCHEMA)
        self._seed()

    def _seed(self) -> None:
        with self._lock:
            for name, (desc, perms) in BUILTIN_ROLES.items():
                self._conn.execute(
                    "INSERT INTO roles(name, description, permissions, builtin) VALUES(?,?,?,1) "
                    "ON CONFLICT(name) DO UPDATE SET permissions=excluded.permissions, description=excluded.description",
                    (name, desc, json.dumps(perms)))
            # schema 2 (LSX-MC 1.1.0): directory accounts. source = local | ldap; a directory account has no
            # usable password hash, external_dn is its entry in the directory.
            cols = {r[1] for r in self._conn.execute("PRAGMA table_info(users)").fetchall()}
            if "source" not in cols:
                self._conn.execute("ALTER TABLE users ADD COLUMN source TEXT NOT NULL DEFAULT 'local'")
            if "external_dn" not in cols:
                self._conn.execute("ALTER TABLE users ADD COLUMN external_dn TEXT NOT NULL DEFAULT ''")
            self._conn.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('schema_version', ?)", (str(SCHEMA_VERSION),))
            self._conn.execute("UPDATE meta SET value=? WHERE key='schema_version' AND CAST(value AS INTEGER) < ?",
                               (str(SCHEMA_VERSION), SCHEMA_VERSION))

    # -- generic helpers -------------------------------------------------
    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, tuple(params))

    def one(self, sql: str, params: Iterable[Any] = ()) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(sql, tuple(params)).fetchone()
        return dict(row) if row else None

    def all(self, sql: str, params: Iterable[Any] = ()) -> list:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, tuple(params)).fetchall()]

    def transaction(self):
        return _Tx(self)

    # -- meta ------------------------------------------------------------
    def get_meta(self, key: str, default: Optional[str] = None) -> Optional[str]:
        r = self.one("SELECT value FROM meta WHERE key=?", (key,))
        return r["value"] if r else default

    def set_meta(self, key: str, value: str) -> None:
        self.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, value))

    # -- audit -----------------------------------------------------------
    def audit(self, username: str, ip: str, action: str, target: str, outcome: str, details: Optional[dict] = None):
        self.execute("INSERT INTO audit(ts, username, ip, action, target, outcome, details) VALUES(?,?,?,?,?,?,?)",
                     (time.time(), username, ip, action, target, outcome, json.dumps(details or {}, default=str)))

    def prune(self, keep_days: int = 90) -> None:
        cutoff = time.time() - keep_days * 86400
        for table, col in (("events", "ts"), ("audit", "ts"), ("tasks", "created")):
            self.execute(f"DELETE FROM {table} WHERE {col} < ?", (cutoff,))


class _Tx:
    def __init__(self, db: Database):
        self.db = db

    def __enter__(self):
        self.db._lock.acquire()
        self.db._conn.execute("BEGIN IMMEDIATE")
        return self.db._conn

    def __exit__(self, exc_type, exc, tb):
        try:
            self.db._conn.execute("ROLLBACK" if exc_type else "COMMIT")
        finally:
            self.db._lock.release()
        return False


def create_user(db: Database, username: str, password_hash: str, role: str, full_name: str = "",
                must_change: bool = False) -> int:
    now = time.time()
    cur = db.execute(
        "INSERT INTO users(username, full_name, password_hash, role, enabled, must_change_password, created, password_changed)"
        " VALUES(?,?,?,?,1,?,?,?)", (username, full_name, password_hash, role, int(must_change), now, now))
    return int(cur.lastrowid)
