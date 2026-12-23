"""CRM: sales leads with a simple pipeline, follow-up activities, and a customer overview that shows who has gone quiet."""
from db import ApiError, date_plus, get_setting, log_event, now_iso, one, rows, set_code, today, tx

SOURCES = ("walk_in", "referral", "phone", "whatsapp", "website", "visit", "other")
STATUSES = ("new", "contacted", "qualified", "won", "lost")
KINDS = ("call", "visit", "email", "whatsapp", "note", "task")


def _date(v):
    if not v:
        return None
    s = str(v)
    if len(s) != 10 or s[4] != "-" or s[7] != "-":
        raise ApiError(400, "invalid_date", "Date must be YYYY-MM-DD")
    return s


def _pence(v):
    try:
        n = int(v or 0)
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_amount", "Amount must be a number of pence")
    if n < 0 or n > 10**9:
        raise ApiError(400, "invalid_amount", "Amount is out of range")
    return n


def lead_get(conn, lid):
    l = one(conn.execute("SELECT l.*, o.name AS owner_name, c.name AS customer_name FROM leads l LEFT JOIN accounts o ON o.id=l.owner_id "
                         "LEFT JOIN accounts c ON c.id=l.customer_id WHERE l.id=?", (lid,)))
    if not l:
        raise ApiError(404, "lead_not_found", "Lead not found")
    l["activities"] = rows(conn.execute("SELECT a.*, u.name AS by_name FROM crm_activities a LEFT JOIN accounts u ON u.id=a.by_account_id WHERE a.lead_id=? ORDER BY a.id DESC", (lid,)))
    return l


def lead_list(conn, status=None, owner_id=None, q=None):
    where, args = ["1=1"], []
    if status in STATUSES:
        where.append("l.status=?"); args.append(status)
    if owner_id:
        where.append("l.owner_id=?"); args.append(owner_id)
    if q:
        where.append("(l.name LIKE ? OR l.business_name LIKE ? OR l.phone LIKE ?)"); args += ["%" + q + "%"] * 3
    return rows(conn.execute(
        """SELECT l.*, o.name AS owner_name, (l.next_action_date IS NOT NULL AND l.next_action_date < ? AND l.status NOT IN ('won','lost')) AS overdue
           FROM leads l LEFT JOIN accounts o ON o.id=l.owner_id WHERE %s ORDER BY l.status IN ('won','lost'), l.next_action_date IS NULL, l.next_action_date, l.id DESC LIMIT 300"""
        % " AND ".join(where), [today()] + args))


def lead_save(conn, actor, d, lid=None):
    name = (d.get("name") or "").strip()
    if len(name) < 2:
        raise ApiError(400, "invalid_name", "Enter the contact name")
    source = d.get("source") or "other"
    status = d.get("status") or "new"
    if source not in SOURCES or status not in STATUSES:
        raise ApiError(400, "invalid_kind", "Unknown source or status")
    cust = d.get("customer_id") or None
    if cust and not conn.execute("SELECT 1 FROM accounts WHERE id=? AND role='customer'", (cust,)).fetchone():
        raise ApiError(404, "customer_not_found", "Customer not found")
    if status == "won" and not cust:
        raise ApiError(400, "won_needs_customer", "Link the customer account before marking a lead as won")
    lost = (d.get("lost_reason") or "").strip()[:200] or None
    if status == "lost" and not lost:
        raise ApiError(400, "lost_needs_reason", "Say why the lead was lost")
    vals = (name, (d.get("business_name") or "").strip()[:100] or None, (d.get("phone") or "").strip()[:40] or None,
            (d.get("email") or "").strip()[:120] or None, (d.get("city") or "").strip()[:60] or None, source, status,
            d.get("owner_id") or actor["id"], _pence(d.get("est_monthly_p")), _date(d.get("next_action_date")), lost, cust,
            (d.get("notes") or "").strip()[:400] or None)
    with tx(conn):
        if lid is None:
            cur = conn.execute("""INSERT INTO leads(name,business_name,phone,email,city,source,status,owner_id,est_monthly_p,next_action_date,lost_reason,customer_id,notes,created_at,updated_at)
                                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", vals + (now_iso(), now_iso()))
            lid = cur.lastrowid
            set_code(conn, "leads", lid, "LD", 4)
        else:
            if not conn.execute("SELECT 1 FROM leads WHERE id=?", (lid,)).fetchone():
                raise ApiError(404, "lead_not_found", "Lead not found")
            conn.execute("""UPDATE leads SET name=?,business_name=?,phone=?,email=?,city=?,source=?,status=?,owner_id=?,est_monthly_p=?,next_action_date=?,
                            lost_reason=?,customer_id=?,notes=?,updated_at=? WHERE id=?""", vals + (now_iso(), lid))
        log_event(conn, actor["id"], "lead.save", "lead", lid, status=status)
    return lead_get(conn, lid)


def activity_add(conn, actor, d):
    lead, cust = d.get("lead_id") or None, d.get("customer_id") or None
    if not lead and not cust or isinstance(lead, (list, dict)) or isinstance(cust, (list, dict)):
        raise ApiError(400, "invalid_target", "Pick a lead or a customer")
    if lead and not conn.execute("SELECT 1 FROM leads WHERE id=?", (lead,)).fetchone():
        raise ApiError(404, "lead_not_found", "Lead not found")
    if cust and not conn.execute("SELECT 1 FROM accounts WHERE id=? AND role='customer'", (cust,)).fetchone():
        raise ApiError(404, "customer_not_found", "Customer not found")
    kind = d.get("kind") or "note"
    summary = (d.get("summary") or "").strip()
    if kind not in KINDS or len(summary) < 2:
        raise ApiError(400, "invalid_activity", "Choose a type and write a short summary")
    due = _date(d.get("due_date"))
    done = 0 if kind == "task" else 1
    with tx(conn):
        cur = conn.execute("INSERT INTO crm_activities(lead_id,customer_id,kind,summary,due_date,done,by_account_id,created_at) VALUES(?,?,?,?,?,?,?,?)",
                           (lead, cust, kind, summary[:300], due, done, actor["id"], now_iso()))
        if lead and due and kind == "task":
            conn.execute("UPDATE leads SET next_action_date=?, updated_at=? WHERE id=?", (due, now_iso(), lead))
        elif lead:
            conn.execute("UPDATE leads SET updated_at=?, status=CASE WHEN status='new' THEN 'contacted' ELSE status END WHERE id=?", (now_iso(), lead))
    return {"id": cur.lastrowid}


def activity_done(conn, actor, aid):
    with tx(conn):
        if not conn.execute("SELECT 1 FROM crm_activities WHERE id=?", (aid,)).fetchone():
            raise ApiError(404, "activity_not_found", "Task not found")
        conn.execute("UPDATE crm_activities SET done=1 WHERE id=?", (aid,))
    return {"ok": True}


def tasks(conn):
    return rows(conn.execute(
        """SELECT a.*, l.name AS lead_name, c.name AS customer_name, u.name AS by_name, (a.due_date IS NOT NULL AND a.due_date < ?) AS overdue
           FROM crm_activities a LEFT JOIN leads l ON l.id=a.lead_id LEFT JOIN accounts c ON c.id=a.customer_id LEFT JOIN accounts u ON u.id=a.by_account_id
           WHERE a.kind='task' AND a.done=0 ORDER BY a.due_date IS NULL, a.due_date LIMIT 200""", (today(),)))


def customer_activities(conn, cid):
    return rows(conn.execute("SELECT a.*, u.name AS by_name FROM crm_activities a LEFT JOIN accounts u ON u.id=a.by_account_id WHERE a.customer_id=? ORDER BY a.id DESC LIMIT 100", (cid,)))


def customers(conn, quiet_only=False):
    quiet = int(get_setting(conn, "quiet_customer_days", "30"))
    cutoff = date_plus(-quiet)
    d90 = date_plus(-90)
    out = rows(conn.execute(
        """SELECT a.id, a.code, a.name, a.business_name, a.phone, a.city,
             (SELECT MAX(i.issue_date) FROM invoices i WHERE i.customer_account_id=a.id AND i.status<>'void') AS last_order,
             (SELECT COUNT(*) FROM invoices i WHERE i.customer_account_id=a.id AND i.status<>'void' AND i.issue_date>=?) AS orders_90d,
             (SELECT COALESCE(SUM(i.total_p-i.credited_p),0) FROM invoices i WHERE i.customer_account_id=a.id AND i.status<>'void' AND i.issue_date>=?) AS revenue_90d_p,
             (SELECT COALESCE(SUM(MAX(i.total_p-i.credited_p-i.paid_p,0)),0) FROM invoices i WHERE i.customer_account_id=a.id AND i.status IN ('issued','partially_paid','overdue')) AS outstanding_p,
             (SELECT MAX(substr(x.created_at,1,10)) FROM crm_activities x WHERE x.customer_id=a.id AND x.kind<>'task') AS last_contact
           FROM accounts a WHERE a.role='customer' AND a.status='active' AND a.email<>'walkin@pos.test' ORDER BY revenue_90d_p DESC""", (d90, d90)))
    for c in out:
        c["quiet"] = bool(c["last_order"] is None or c["last_order"] < cutoff)
        c["days_since"] = None if not c["last_order"] else (__import__("datetime").date.fromisoformat(today()) - __import__("datetime").date.fromisoformat(c["last_order"])).days
    return [c for c in out if c["quiet"]] if quiet_only else out


def summary(conn):
    c = lambda sql, *a: conn.execute(sql, a).fetchone()[0]
    pipeline = rows(conn.execute("SELECT status, COUNT(*) AS n, COALESCE(SUM(est_monthly_p),0) AS value_p FROM leads GROUP BY status"))
    won, lost = c("SELECT COUNT(*) FROM leads WHERE status='won'"), c("SELECT COUNT(*) FROM leads WHERE status='lost'")
    return {"pipeline": {r["status"]: r for r in pipeline}, "overdue_follow_ups": c("SELECT COUNT(*) FROM leads WHERE next_action_date<? AND status NOT IN ('won','lost')", today()),
            "tasks_open": c("SELECT COUNT(*) FROM crm_activities WHERE kind='task' AND done=0"),
            "quiet_customers": len(customers(conn, True)), "win_rate_pct": round(100.0 * won / (won + lost), 1) if won + lost else None}
