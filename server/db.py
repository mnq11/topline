"""SQLite access, migrations, time helpers and the shared error type."""
import re
import datetime as dt
import json
import os
import sqlite3
from contextlib import contextmanager

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
DB_PATH = os.environ.get("TOPLINE_DB", os.path.join(ROOT, "data", "topline.db"))


class ApiError(Exception):
    def __init__(self, status, code, message=None, **extra):
        super().__init__(message or code)
        self.status, self.code, self.message, self.extra = status, code, message or code, extra


def whole(v):
    """Strict whole-number parsing for request values: 3 and "3" are fine; 1.5, true, null, "1e9" and absurdly large numbers are not.
    Raises TypeError/ValueError so callers can keep their own error message."""
    if v is None or isinstance(v, bool):
        raise TypeError("not a whole number")
    if isinstance(v, float):
        if not v.is_integer():
            raise ValueError("not a whole number")
        v = int(v)
    elif isinstance(v, str):
        s = v.strip()
        if not re.fullmatch(r"[+-]?\d{1,15}", s):
            raise ValueError("not a whole number")
        v = int(s)
    elif not isinstance(v, int):
        raise TypeError("not a whole number")
    if abs(v) > 10 ** 15:
        raise ValueError("number too large")
    return v


MAX_LINE_QTY = 100000          # largest quantity accepted on one order / stock line


# ---- time -----------------------------------------------------------------
def utcnow():
    return dt.datetime.now(dt.timezone.utc)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def now_iso():
    return iso(utcnow())


def plus(days=0, hours=0, minutes=0):
    return iso(utcnow() + dt.timedelta(days=days, hours=hours, minutes=minutes))


def today():
    return now_iso()[:10]


def date_plus(days):
    return (utcnow() + dt.timedelta(days=days)).strftime("%Y-%m-%d")


# ---- connection -----------------------------------------------------------
def connect(path=None):
    path = path or DB_PATH
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None, timeout=10)   # we manage transactions
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=8000")
    return conn


@contextmanager
def tx(conn):
    """Write transaction. BEGIN IMMEDIATE takes the write lock up front, so two
    concurrent reservations can never both read the same 'available' figure."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def migrate(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations(version TEXT PRIMARY KEY, applied_at TEXT)")
    done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    folder = os.path.join(BASE, "migrations")
    for name in sorted(os.listdir(folder)):
        if name.endswith(".sql") and name not in done:
            with open(os.path.join(folder, name), encoding="utf8") as f:
                conn.executescript(f.read())
            conn.execute("INSERT INTO schema_migrations VALUES(?,?)", (name, now_iso()))


# ---- small helpers --------------------------------------------------------
def rows(cur):
    return [dict(r) for r in cur.fetchall()]


def one(cur):
    r = cur.fetchone()
    return dict(r) if r else None


def get_setting(conn, key, default=None):
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else default


def get_settings(conn):
    return {r["key"]: r["value"] for r in conn.execute("SELECT key,value FROM settings")}


def log_event(conn, actor_id, action, entity=None, entity_id=None, **detail):
    conn.execute(
        "INSERT INTO event_log(at,actor_id,action,entity,entity_id,detail) VALUES(?,?,?,?,?,?)",
        (now_iso(), actor_id, action, entity, entity_id, json.dumps(detail, ensure_ascii=False)),
    )


def set_code(conn, table, row_id, prefix, width=5):
    code = "%s-%0*d" % (prefix, width, row_id)
    conn.execute("UPDATE %s SET code=? WHERE id=?" % table, (code, row_id))
    return code


NOTIFY_HOOKS = []          # e.g. outbox: called as hook(conn, account_id, type_, payload, link) in the same transaction


def notify(conn, account_id, type_, payload=None, link=None):
    for hook in NOTIFY_HOOKS:
        hook(conn, account_id, type_, payload or {}, link)
    conn.execute(
        "INSERT INTO notifications(account_id,type,payload,link,created_at) VALUES(?,?,?,?,?)",
        (account_id, type_, json.dumps(payload or {}, ensure_ascii=False), link, now_iso()),
    )


def notify_many(conn, account_ids, type_, payload=None, link=None):
    for a in sorted(set(i for i in account_ids if i)):
        notify(conn, a, type_, payload, link)


def admin_ids(conn):
    return [r[0] for r in conn.execute("SELECT id FROM accounts WHERE role='admin' AND status='active'")]
