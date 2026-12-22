"""Admin: audit log and system overview."""
import csv
import io
import os
import sqlite3
import sys

import backup
import db
import outbox
from db import ApiError, one, rows


def audit(conn, action=None, entity=None, actor_id=None, q=None, before=None, limit=100):
    where, args = ["1=1"], []
    if action:
        where.append("e.action LIKE ?"); args.append(action.replace("%", "") + "%")
    if entity:
        where.append("e.entity=?"); args.append(entity)
    if actor_id:
        try:
            where.append("e.actor_id=?"); args.append(int(actor_id))
        except ValueError:
            raise ApiError(400, "invalid_id", "Invalid id")
    if q:
        where.append("(e.detail LIKE ? OR e.action LIKE ?)"); args += ["%" + q + "%"] * 2
    if before:
        try:
            where.append("e.id<?"); args.append(int(before))
        except ValueError:
            raise ApiError(400, "invalid_id", "Invalid id")
    try:
        limit = max(1, min(int(limit), 1000))
    except ValueError:
        limit = 100
    return rows(conn.execute(
        "SELECT e.id,e.at,e.actor_id,a.name actor_name,a.role actor_role,e.action,e.entity,e.entity_id,e.detail "
        "FROM event_log e LEFT JOIN accounts a ON a.id=e.actor_id WHERE %s ORDER BY e.id DESC LIMIT ?" % " AND ".join(where), args + [limit]))


def audit_csv(items):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["id", "at", "actor", "role", "action", "entity", "entity_id", "detail"])
    for r in items:
        w.writerow([r["id"], r["at"], r["actor_name"] or "", r["actor_role"] or "", r["action"], r["entity"] or "", r["entity_id"] or "", r["detail"] or ""])
    return out.getvalue()


def overview(conn, production, dev, trust_proxy):
    size = os.path.getsize(db.DB_PATH) if os.path.exists(db.DB_PATH) else 0
    mig = [r[0] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]
    bl = backup.listing()
    return {
        "production": production, "dev": dev, "trust_proxy": trust_proxy,
        "tls": bool(os.environ.get("TOPLINE_TLS_CERT") and os.environ.get("TOPLINE_TLS_KEY")),
        "python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version,
        "db_bytes": size, "migrations": mig,
        "counts": {k: one(conn.execute("SELECT COUNT(*) n FROM %s" % t))["n"] for k, t in
                   (("accounts", "accounts"), ("products", "products"), ("invoices", "invoices"), ("audit", "event_log"))},
        "backup": {"dir": backup.backup_dir(), "hours": backup.interval_hours(), "keep": backup.keep(), "items": bl},
        "outbox": outbox.overview(conn),
    }
