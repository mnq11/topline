"""Assets, preventive-maintenance schedules and work orders with SLA deadlines (also used for vehicle defects)."""
import datetime as dt
import re

import db
from db import ApiError, admin_ids, log_event, notify_many, now_iso, one, plus, rows, set_code, today, tx

PRIORITIES = ("low", "normal", "high", "urgent")
CATEGORIES = ("chiller", "forklift", "racking", "scales", "vehicle_equipment", "it", "building", "other")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _date(v, label="Date", required=False):
    v = (v or "").strip() if isinstance(v, str) else v
    if not v:
        if required:
            raise ApiError(400, "invalid_date", "%s is required" % label)
        return None
    try:
        return dt.datetime.strptime(v, "%Y-%m-%d").strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        raise ApiError(400, "invalid_date", "%s must be YYYY-MM-DD" % label)


def _int(v, label, lo=0, hi=10**9, required=False):
    if v in (None, ""):
        if required:
            raise ApiError(400, "invalid_number", "%s is required" % label)
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_number", "%s must be a whole number" % label)
    if not lo <= n <= hi:
        raise ApiError(400, "invalid_number", "%s must be between %d and %d" % (label, lo, hi))
    return n


def sla_hours(conn, priority):
    default = {"urgent": 4, "high": 24, "normal": 72, "low": 168}[priority]
    try:
        return int(db.get_setting(conn, "sla_%s_hours" % priority, default))
    except ValueError:
        return default


# ---------------------------------------------------------------- assets
def asset_list(conn, status=None):
    where, args = ["1=1"], []
    if status:
        where.append("a.status=?"); args.append(status)
    return rows(conn.execute(
        """SELECT a.*, w.name warehouse_name,
                  (SELECT COUNT(*) FROM work_orders x WHERE x.asset_id=a.id AND x.status IN ('open','in_progress')) open_orders,
                  (SELECT MIN(next_due) FROM asset_schedules s WHERE s.asset_id=a.id AND s.active=1) next_service
           FROM assets a LEFT JOIN warehouses w ON w.id=a.warehouse_id WHERE %s ORDER BY a.status='retired', a.code""" % " AND ".join(where), args))


def asset_get(conn, aid):
    a = conn.execute("SELECT a.*, w.name warehouse_name FROM assets a LEFT JOIN warehouses w ON w.id=a.warehouse_id WHERE a.id=?", (aid,)).fetchone()
    if not a:
        raise ApiError(404, "asset_not_found", "Asset not found")
    a = dict(a)
    a["schedules"] = rows(conn.execute("SELECT * FROM asset_schedules WHERE asset_id=? ORDER BY next_due", (aid,)))
    a["orders"] = work_orders(conn, asset_id=aid, limit=50)
    a["maintenance_cost_p"] = one(conn.execute("SELECT COALESCE(SUM(cost_p),0) n FROM work_orders WHERE asset_id=? AND status='done'", (aid,)))["n"]
    return a


def _asset_values(conn, d, cur=None):
    cur = cur or {}
    name = (d.get("name", cur.get("name")) or "").strip()
    if not name:
        raise ApiError(400, "name_required", "Name is required")
    cat = d.get("category", cur.get("category") or "other")
    if cat not in CATEGORIES:
        raise ApiError(400, "invalid_category", "Unknown category")
    wid = d.get("warehouse_id", cur.get("warehouse_id")) or None
    if wid and not conn.execute("SELECT 1 FROM warehouses WHERE id=?", (int(wid),)).fetchone():
        raise ApiError(400, "invalid_warehouse", "Unknown warehouse")
    status = d.get("status", cur.get("status") or "active")
    if status not in ("active", "repair", "retired"):
        raise ApiError(400, "invalid_status", "Unknown status")
    return (name, cat, wid, (d.get("serial_no", cur.get("serial_no")) or None), (d.get("supplier", cur.get("supplier")) or None),
            _date(d.get("purchase_date", cur.get("purchase_date")), "Purchase date"), _int(d.get("cost_p", cur.get("cost_p")), "Cost"),
            _date(d.get("warranty_until", cur.get("warranty_until")), "Warranty"), status, (d.get("notes", cur.get("notes")) or None))


def asset_create(conn, actor, d):
    v = _asset_values(conn, d)
    with tx(conn):
        cur = conn.execute("""INSERT INTO assets(name,category,warehouse_id,serial_no,supplier,purchase_date,cost_p,warranty_until,status,notes,created_at)
                              VALUES(?,?,?,?,?,?,?,?,?,?,?)""", v + (now_iso(),))
        code = set_code(conn, "assets", cur.lastrowid, "AS", 4)
        log_event(conn, actor["id"], "asset.create", "asset", cur.lastrowid, code=code)
    return asset_get(conn, cur.lastrowid)


def asset_update(conn, actor, aid, d):
    cur = asset_get(conn, aid)
    v = _asset_values(conn, d, cur)
    with tx(conn):
        conn.execute("""UPDATE assets SET name=?,category=?,warehouse_id=?,serial_no=?,supplier=?,purchase_date=?,cost_p=?,warranty_until=?,status=?,notes=? WHERE id=?""", v + (aid,))
        log_event(conn, actor["id"], "asset.update", "asset", aid)
    return asset_get(conn, aid)


def schedule_add(conn, actor, aid, d):
    asset_get(conn, aid)
    title = (d.get("title") or "").strip()
    if not title:
        raise ApiError(400, "title_required", "Title is required")
    every = _int(d.get("every_days"), "Every (days)", 1, 3650, True)
    pr = d.get("priority", "normal")
    if pr not in PRIORITIES:
        raise ApiError(400, "invalid_priority", "Unknown priority")
    nxt = _date(d.get("next_due"), "First due date") or plus(days=every)[:10]
    with tx(conn):
        cur = conn.execute("INSERT INTO asset_schedules(asset_id,title,every_days,next_due,priority) VALUES(?,?,?,?,?)", (aid, title, every, nxt, pr))
        log_event(conn, actor["id"], "asset.schedule", "asset", aid, title=title, every_days=every)
    return {"id": cur.lastrowid}


def schedule_update(conn, actor, sid, d):
    s = conn.execute("SELECT * FROM asset_schedules WHERE id=?", (sid,)).fetchone()
    if not s:
        raise ApiError(404, "schedule_not_found", "Schedule not found")
    with tx(conn):
        if "active" in d:
            conn.execute("UPDATE asset_schedules SET active=? WHERE id=?", (1 if d["active"] else 0, sid))
        if "next_due" in d:
            conn.execute("UPDATE asset_schedules SET next_due=? WHERE id=?", (_date(d["next_due"], "Next due", True), sid))
        if "every_days" in d:
            conn.execute("UPDATE asset_schedules SET every_days=? WHERE id=?", (_int(d["every_days"], "Every (days)", 1, 3650, True), sid))
        log_event(conn, actor["id"], "asset.schedule_update", "asset", s["asset_id"], schedule=sid)
    return {"ok": True}


# ---------------------------------------------------------------- work orders
WO_SELECT = """SELECT w.*, a.code asset_code, a.name asset_name, v.plate vehicle_plate, v.name vehicle_name,
                      u.name assigned_name, r.name requested_name,
                      CASE WHEN w.status IN ('open','in_progress') AND w.due_at < ? THEN 1 ELSE 0 END AS overdue,
                      CASE WHEN w.status='done' AND w.completed_at > w.due_at THEN 1 ELSE 0 END AS sla_breached
               FROM work_orders w LEFT JOIN assets a ON a.id=w.asset_id LEFT JOIN vehicles v ON v.id=w.vehicle_id
               LEFT JOIN accounts u ON u.id=w.assigned_to_id LEFT JOIN accounts r ON r.id=w.requested_by_id"""


def work_orders(conn, status=None, asset_id=None, vehicle_id=None, only_open=False, limit=200):
    where, args = ["1=1"], [now_iso()]
    if status:
        where.append("w.status=?"); args.append(status)
    if only_open:
        where.append("w.status IN ('open','in_progress')")
    if asset_id:
        where.append("w.asset_id=?"); args.append(int(asset_id))
    if vehicle_id:
        where.append("w.vehicle_id=?"); args.append(int(vehicle_id))
    args.append(min(int(limit), 500))
    return rows(conn.execute(WO_SELECT + " WHERE %s ORDER BY (w.status IN ('done','cancelled')), "
                             "CASE w.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 WHEN 'normal' THEN 2 ELSE 3 END, w.due_at LIMIT ?" % " AND ".join(where), args))


def wo_get(conn, wid):
    r = conn.execute(WO_SELECT + " WHERE w.id=?", (now_iso(), wid)).fetchone()
    if not r:
        raise ApiError(404, "work_order_not_found", "Work order not found")
    return dict(r)


def _assignee(conn, v):
    if not v:
        return None
    r = conn.execute("SELECT id FROM accounts WHERE id=? AND role IN ('admin','warehouse') AND status='active'", (int(v),)).fetchone()
    if not r:
        raise ApiError(400, "invalid_assignee", "Assign to an admin or warehouse account")
    return r[0]


def wo_create(conn, actor, d, _in_tx=False):
    title = (d.get("title") or "").strip()
    if not title:
        raise ApiError(400, "title_required", "Title is required")
    pr = d.get("priority", "normal")
    if pr not in PRIORITIES:
        raise ApiError(400, "invalid_priority", "Unknown priority")
    aid, vid = d.get("asset_id") or None, d.get("vehicle_id") or None
    if aid:
        asset_get(conn, int(aid))
    if vid and not conn.execute("SELECT 1 FROM vehicles WHERE id=?", (int(vid),)).fetchone():
        raise ApiError(400, "invalid_vehicle", "Unknown vehicle")
    due = plus(hours=sla_hours(conn, pr))
    if d.get("due_at"):
        due = _date(d["due_at"], "Due date") + "T23:59:59Z"
    body = lambda: _wo_insert(conn, actor, title, d, pr, aid, vid, due)           # noqa: E731
    if _in_tx:
        return body()
    with tx(conn):
        return body()


def _wo_insert(conn, actor, title, d, pr, aid, vid, due):
    cur = conn.execute("""INSERT INTO work_orders(asset_id,vehicle_id,schedule_id,title,description,priority,assigned_to_id,requested_by_id,due_at,created_at)
                          VALUES(?,?,?,?,?,?,?,?,?,?)""",
                       (aid, vid, d.get("schedule_id"), title, (d.get("description") or None), pr, _assignee(conn, d.get("assigned_to_id")),
                        actor["id"] if actor else None, due, now_iso()))
    code = set_code(conn, "work_orders", cur.lastrowid, "WO", 5)
    if d.get("take_offline") and aid:
        conn.execute("UPDATE assets SET status='repair' WHERE id=? AND status='active'", (int(aid),))
    log_event(conn, actor["id"] if actor else None, "workorder.create", "work_order", cur.lastrowid, code=code, priority=pr)
    if pr in ("urgent", "high"):
        notify_many(conn, admin_ids(conn), "workorder_urgent", {"code": code, "title": title, "priority": pr}, "#/maintenance")
    return wo_get(conn, cur.lastrowid)


def wo_update(conn, actor, wid, d):
    w = wo_get(conn, wid)
    if w["status"] in ("done", "cancelled"):
        raise ApiError(409, "work_order_closed", "A finished work order cannot be edited")
    title = (d.get("title", w["title"]) or "").strip()
    pr = d.get("priority", w["priority"])
    if not title:
        raise ApiError(400, "title_required", "Title is required")
    if pr not in PRIORITIES:
        raise ApiError(400, "invalid_priority", "Unknown priority")
    with tx(conn):
        conn.execute("UPDATE work_orders SET title=?, description=?, priority=?, assigned_to_id=? WHERE id=?",
                     (title, d.get("description", w["description"]), pr, _assignee(conn, d["assigned_to_id"]) if "assigned_to_id" in d else w["assigned_to_id"], wid))
        log_event(conn, actor["id"], "workorder.update", "work_order", wid)
    return wo_get(conn, wid)


def wo_transition(conn, actor, wid, action, d=None):
    d = d or {}
    with tx(conn):
        w = wo_get(conn, wid)
        st = w["status"]
        if action == "start" and st == "open":
            conn.execute("UPDATE work_orders SET status='in_progress', started_at=?, assigned_to_id=COALESCE(assigned_to_id,?) WHERE id=?", (now_iso(), actor["id"], wid))
        elif action == "complete" and st in ("open", "in_progress"):
            res = (d.get("resolution") or "").strip()
            if not res:
                raise ApiError(400, "resolution_required", "Say what was done")
            conn.execute("UPDATE work_orders SET status='done', completed_at=?, resolution=?, cost_p=?, started_at=COALESCE(started_at,?) WHERE id=?",
                         (now_iso(), res, _int(d.get("cost_p"), "Cost", 0, 10**9) or 0, now_iso(), wid))
            if w["asset_id"]:
                still = one(conn.execute("SELECT COUNT(*) n FROM work_orders WHERE asset_id=? AND status IN ('open','in_progress') AND id<>?", (w["asset_id"], wid)))["n"]
                if not still:
                    conn.execute("UPDATE assets SET status='active' WHERE id=? AND status='repair'", (w["asset_id"],))
        elif action == "cancel" and st in ("open", "in_progress"):
            conn.execute("UPDATE work_orders SET status='cancelled', completed_at=?, resolution=? WHERE id=?", (now_iso(), d.get("resolution") or None, wid))
        elif action == "reopen" and st in ("done", "cancelled"):
            conn.execute("UPDATE work_orders SET status='open', completed_at=NULL, resolution=NULL WHERE id=?", (wid,))
        else:
            raise ApiError(409, "invalid_transition", "This work order cannot %s from status %s" % (action, st))
        log_event(conn, actor["id"], "workorder." + action, "work_order", wid)
    return wo_get(conn, wid)


def summary(conn):
    now = now_iso()
    r = one(conn.execute("""SELECT SUM(status='open') opened, SUM(status='in_progress') in_progress,
                                   SUM(status IN ('open','in_progress') AND due_at<?) overdue,
                                   SUM(status IN ('open','in_progress') AND priority IN ('urgent','high')) urgent
                            FROM work_orders""", (now,)))
    r = {k: (v or 0) for k, v in r.items()}
    r["assets_in_repair"] = one(conn.execute("SELECT COUNT(*) n FROM assets WHERE status='repair'"))["n"]
    r["schedules_due"] = one(conn.execute("SELECT COUNT(*) n FROM asset_schedules s JOIN assets a ON a.id=s.asset_id WHERE s.active=1 AND a.status<>'retired' AND s.next_due<=?", (today(),)))["n"]
    return r


# ---------------------------------------------------------------- scheduler
def run_schedules(conn):
    """Open a work order for every preventive schedule that has come due (once; the next date moves on)."""
    made = 0
    due = rows(conn.execute("""SELECT s.* FROM asset_schedules s JOIN assets a ON a.id=s.asset_id
                               WHERE s.active=1 AND a.status<>'retired' AND s.next_due<=?""", (today(),)))
    for s in due:
        with tx(conn):
            s2 = conn.execute("SELECT * FROM asset_schedules WHERE id=? AND next_due<=?", (s["id"], today())).fetchone()
            if not s2:
                continue
            if not conn.execute("SELECT 1 FROM work_orders WHERE schedule_id=? AND status IN ('open','in_progress')", (s["id"],)).fetchone():
                wo_create(conn, None, {"title": s["title"], "asset_id": s["asset_id"], "priority": s["priority"], "schedule_id": s["id"],
                                       "description": "Preventive maintenance (every %d days)" % s["every_days"]}, _in_tx=True)
                made += 1
            conn.execute("UPDATE asset_schedules SET next_due=? WHERE id=?",
                         ((dt.date.fromisoformat(today()) + dt.timedelta(days=s["every_days"])).isoformat(), s["id"]))
    return made


def notify_overdue(conn):
    """Tell the admins once when an open work order passes its SLA deadline."""
    n = 0
    for w in rows(conn.execute("SELECT * FROM work_orders WHERE status IN ('open','in_progress') AND due_at<? AND overdue_notified=0", (now_iso(),))):
        with tx(conn):
            notify_many(conn, admin_ids(conn), "workorder_overdue", {"code": w["code"], "title": w["title"]}, "#/maintenance")
            conn.execute("UPDATE work_orders SET overdue_notified=1 WHERE id=?", (w["id"],))
        n += 1
    return n
