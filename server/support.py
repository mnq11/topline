"""Support tickets with SLA. Customers and distributors open tickets for themselves; admins and accountants answer them.
SLA hours come from settings by priority; a ticket is 'breached' when it is unresolved past its due time."""
from datetime import datetime, timedelta

from db import ApiError, admin_ids, get_setting, log_event, notify, notify_many, now_iso, one, plus, rows, set_code, tx

CATEGORIES = ("order", "delivery", "product", "invoice", "other")
PRIORITIES = ("low", "normal", "high", "urgent")
STATUSES = ("open", "pending", "resolved", "closed")
HANDLERS = ("admin", "accountant")
DEFAULT_SLA = {"urgent": 4, "high": 8, "normal": 24, "low": 72}


def _sla_hours(conn, priority):
    try:
        return max(1, int(get_setting(conn, "ticket_sla_%s_hours" % priority, str(DEFAULT_SLA[priority]))))
    except ValueError:
        return DEFAULT_SLA[priority]


def _is_handler(actor):
    return actor["role"] in HANDLERS


def _visible(conn, actor, tid):
    t = one(conn.execute(
        """SELECT t.*, c.name AS customer_name, c.business_name AS customer_business, a.name AS assignee_name, i.code AS invoice_code,
                  (t.status IN ('open','pending') AND t.sla_due_at < ?) AS breached
           FROM tickets t LEFT JOIN accounts c ON c.id=t.customer_id LEFT JOIN accounts a ON a.id=t.assigned_to LEFT JOIN invoices i ON i.id=t.invoice_id
           WHERE t.id=?""", (now_iso(), tid)))
    if not t or (not _is_handler(actor) and t["customer_id"] != actor["id"]):
        raise ApiError(404, "ticket_not_found", "Ticket not found")
    return t


def get(conn, actor, tid):
    t = _visible(conn, actor, tid)
    where = "" if _is_handler(actor) else "AND m.internal=0"
    t["messages"] = rows(conn.execute(
        "SELECT m.*, u.name AS author_name, u.role AS author_role FROM ticket_messages m JOIN accounts u ON u.id=m.author_id WHERE m.ticket_id=? %s ORDER BY m.id" % where, (tid,)))
    return t


def list_(conn, actor, status=None, q=None, mine=False):
    where, args = ["1=1"], [now_iso()]
    if not _is_handler(actor):
        where.append("t.customer_id=?"); args.append(actor["id"])
    elif mine:
        where.append("t.assigned_to=?"); args.append(actor["id"])
    if status == "active":
        where.append("t.status IN ('open','pending')")
    elif status in STATUSES:
        where.append("t.status=?"); args.append(status)
    if q:
        where.append("(t.subject LIKE ? OR t.code LIKE ?)"); args += ["%" + q + "%"] * 2
    return rows(conn.execute(
        """SELECT t.*, c.name AS customer_name, c.business_name AS customer_business, a.name AS assignee_name,
                  (t.status IN ('open','pending') AND t.sla_due_at < ?) AS breached
           FROM tickets t LEFT JOIN accounts c ON c.id=t.customer_id LEFT JOIN accounts a ON a.id=t.assigned_to
           WHERE %s ORDER BY t.status IN ('resolved','closed'), t.sla_due_at LIMIT 300""" % " AND ".join(where), args))


def create(conn, actor, d):
    subject = (d.get("subject") or "").strip()
    body = (d.get("body") or "").strip()
    if len(subject) < 3 or len(body) < 3:
        raise ApiError(400, "invalid_ticket", "Write a subject and a message")
    cat = d.get("category") or "other"
    pri = d.get("priority") or "normal"
    if cat not in CATEGORIES or pri not in PRIORITIES:
        raise ApiError(400, "invalid_kind", "Unknown category or priority")
    if _is_handler(actor):
        cust = d.get("customer_id") or None
        if cust and not conn.execute("SELECT 1 FROM accounts WHERE id=? AND role IN ('customer','distributor')", (cust,)).fetchone():
            raise ApiError(404, "customer_not_found", "Customer not found")
    else:
        cust, pri = actor["id"], ("normal" if pri == "urgent" else pri)           # customers cannot self-declare urgent
    inv = d.get("invoice_id") or None
    if inv:
        row = conn.execute("SELECT customer_account_id FROM invoices WHERE id=?", (inv,)).fetchone()
        if not row or (cust and row[0] != cust):
            raise ApiError(404, "invoice_not_found", "Invoice not found")
    with tx(conn):
        due = (datetime.utcnow() + timedelta(hours=_sla_hours(conn, pri))).strftime("%Y-%m-%dT%H:%M:%SZ")
        cur = conn.execute(
            """INSERT INTO tickets(customer_id,subject,category,priority,invoice_id,created_by,sla_due_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)""",
            (cust, subject[:150], cat, pri, inv, actor["id"], due, now_iso(), now_iso()))
        tid = cur.lastrowid
        code = set_code(conn, "tickets", tid, "TK", 5)
        conn.execute("INSERT INTO ticket_messages(ticket_id,author_id,body,internal,created_at) VALUES(?,?,?,0,?)", (tid, actor["id"], body[:4000], now_iso()))
        if not _is_handler(actor):
            notify_many(conn, admin_ids(conn), "ticket_new", {"code": code, "subject": subject[:80]}, "#/support/%d" % tid)
        log_event(conn, actor["id"], "ticket.create", "ticket", tid, priority=pri)
    return get(conn, actor, tid)


def reply(conn, actor, tid, d):
    t = _visible(conn, actor, tid)
    body = (d.get("body") or "").strip()
    if len(body) < 2:
        raise ApiError(400, "invalid_ticket", "Write a message")
    internal = 1 if (d.get("internal") and _is_handler(actor)) else 0
    if t["status"] == "closed":
        raise ApiError(409, "ticket_closed", "This ticket is closed")
    with tx(conn):
        conn.execute("INSERT INTO ticket_messages(ticket_id,author_id,body,internal,created_at) VALUES(?,?,?,?,?)", (tid, actor["id"], body[:4000], internal, now_iso()))
        if _is_handler(actor):
            if not internal:
                if not t["first_response_at"]:
                    conn.execute("UPDATE tickets SET first_response_at=? WHERE id=?", (now_iso(), tid))
                if t["status"] == "open":
                    conn.execute("UPDATE tickets SET status='pending' WHERE id=?", (tid,))
                if t["customer_id"]:
                    notify(conn, t["customer_id"], "ticket_reply", {"code": t["code"]}, "#/support/%d" % tid)
            if not t["assigned_to"]:
                conn.execute("UPDATE tickets SET assigned_to=? WHERE id=?", (actor["id"], tid))
        else:
            if t["status"] in ("pending", "resolved"):
                conn.execute("UPDATE tickets SET status='open', resolved_at=NULL WHERE id=?", (tid,))
            notify_many(conn, [t["assigned_to"]] if t["assigned_to"] else admin_ids(conn), "ticket_customer_reply", {"code": t["code"]}, "#/support/%d" % tid)
        conn.execute("UPDATE tickets SET updated_at=? WHERE id=?", (now_iso(), tid))
    return get(conn, actor, tid)


def update(conn, actor, tid, d):
    if not _is_handler(actor):
        raise ApiError(403, "forbidden", "Not allowed")
    t = _visible(conn, actor, tid)
    sets, args = [], []
    if "status" in d:
        if d["status"] not in STATUSES:
            raise ApiError(400, "invalid_kind", "Unknown status")
        sets.append("status=?"); args.append(d["status"])
        if d["status"] in ("resolved", "closed"):
            sets.append("resolved_at=COALESCE(resolved_at,?)"); args.append(now_iso())
        else:
            sets.append("resolved_at=NULL")
    if "priority" in d:
        if d["priority"] not in PRIORITIES:
            raise ApiError(400, "invalid_kind", "Unknown priority")
        due = datetime.strptime(t["created_at"], "%Y-%m-%dT%H:%M:%SZ") + timedelta(hours=_sla_hours(conn, d["priority"]))
        sets += ["priority=?", "sla_due_at=?"]; args += [d["priority"], due.strftime("%Y-%m-%dT%H:%M:%SZ")]
    if "assigned_to" in d:
        a = d["assigned_to"] or None
        if a and not conn.execute("SELECT 1 FROM accounts WHERE id=? AND role IN ('admin','accountant') AND status='active'", (a,)).fetchone():
            raise ApiError(400, "invalid_account", "Pick an admin or accountant")
        sets.append("assigned_to=?"); args.append(a)
    if not sets:
        return get(conn, actor, tid)
    with tx(conn):
        conn.execute("UPDATE tickets SET %s, updated_at=? WHERE id=?" % ", ".join(sets), args + [now_iso(), tid])
        if d.get("status") == "resolved" and t["customer_id"]:
            notify(conn, t["customer_id"], "ticket_resolved", {"code": t["code"]}, "#/support/%d" % tid)
        log_event(conn, actor["id"], "ticket.update", "ticket", tid, **{k: d[k] for k in ("status", "priority", "assigned_to") if k in d})
    return get(conn, actor, tid)


def summary(conn, actor):
    if not _is_handler(actor):
        r = one(conn.execute("SELECT COUNT(*) AS open FROM tickets WHERE customer_id=? AND status IN ('open','pending')", (actor["id"],)))
        return {"open": r["open"]}
    c = lambda sql, *a: conn.execute(sql, a).fetchone()[0]
    avg = c("SELECT AVG((julianday(first_response_at)-julianday(created_at))*24) FROM tickets WHERE first_response_at IS NOT NULL AND created_at>=?", plus(days=-30))
    res = c("SELECT COUNT(*) FROM tickets WHERE resolved_at IS NOT NULL AND resolved_at>=?", plus(days=-30))
    ok = c("SELECT COUNT(*) FROM tickets WHERE resolved_at IS NOT NULL AND resolved_at>=? AND resolved_at<=sla_due_at", plus(days=-30))
    return {"open": c("SELECT COUNT(*) FROM tickets WHERE status='open'"), "pending": c("SELECT COUNT(*) FROM tickets WHERE status='pending'"),
            "breached": c("SELECT COUNT(*) FROM tickets WHERE status IN ('open','pending') AND sla_due_at<?", now_iso()),
            "unassigned": c("SELECT COUNT(*) FROM tickets WHERE status IN ('open','pending') AND assigned_to IS NULL"),
            "avg_first_response_h": round(avg, 1) if avg is not None else None,
            "sla_met_pct": round(100.0 * ok / res, 1) if res else None}


def handlers(conn):
    return rows(conn.execute("SELECT id, name FROM accounts WHERE role IN ('admin','accountant') AND status='active' ORDER BY name"))


def alert_breaches(conn):
    """Called by the daily job: tell the admins once about tickets that just passed their SLA."""
    n = 0
    for t in rows(conn.execute("SELECT id, code FROM tickets WHERE status IN ('open','pending') AND sla_due_at<? AND sla_alerted=0", (now_iso(),))):
        with tx(conn):
            conn.execute("UPDATE tickets SET sla_alerted=1 WHERE id=?", (t["id"],))
            notify_many(conn, admin_ids(conn), "ticket_breach", {"code": t["code"]}, "#/support/%d" % t["id"])
        n += 1
    return n
