"""Delivery notes, drivers and the daily route sheet.
Lifecycle: planned -> out (driver left) -> delivered | failed. A failed or cancelled delivery can be planned again for the same invoice."""
import datetime as dt
import re

from db import ApiError, log_event, notify_many, now_iso, one, rows, set_code, today, tx

STAFF_ALL = ("admin", "warehouse", "accountant")
TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _date(s, label="Date"):
    try:
        return dt.datetime.strptime(s or "", "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise ApiError(400, "invalid_date", "%s must be YYYY-MM-DD" % label)


def _time(v):
    v = (v or "").strip() or None
    if v and not TIME.match(v):
        raise ApiError(400, "invalid_time", "Time must be HH:MM")
    return v


def _access(actor):
    r = actor["role"]
    if r in STAFF_ALL:
        return "1=1", []
    if r == "driver":
        return "d.driver_id=?", [actor["id"]]
    if r == "distributor":
        return "cu.created_by_id=?", [actor["id"]]
    return "d.customer_account_id=?", [actor["id"]]


SELECT = """SELECT d.*, i.code AS invoice_code, i.total_p, COALESCE(cu.business_name, cu.name) AS customer_name, cu.code AS customer_code,
                   dr.name AS driver_name, v.plate AS vehicle_plate, v.name AS vehicle_name, w.name AS warehouse_name,
                   (SELECT group_concat(sku) FROM (SELECT p.sku AS sku FROM invoice_items ii JOIN products p ON p.id=ii.product_id WHERE ii.invoice_id=d.invoice_id ORDER BY ii.id LIMIT 4)) AS thumb_skus
            FROM deliveries d JOIN invoices i ON i.id=d.invoice_id JOIN accounts cu ON cu.id=d.customer_account_id
            LEFT JOIN accounts dr ON dr.id=d.driver_id LEFT JOIN vehicles v ON v.id=d.vehicle_id LEFT JOIN warehouses w ON w.id=d.warehouse_id"""


def get(conn, did, actor):
    acc, args = _access(actor)
    d = one(conn.execute(SELECT + " WHERE d.id=? AND " + acc, [did] + args))
    if not d:
        raise ApiError(404, "delivery_not_found", "Delivery not found")
    d["items"] = rows(conn.execute("SELECT ii.description, ii.qty, ii.product_id, p.sku, p.image FROM invoice_items ii LEFT JOIN products p ON p.id=ii.product_id WHERE ii.invoice_id=? ORDER BY ii.id", (d["invoice_id"],)))
    d["events"] = rows(conn.execute("""SELECT e.*, a.name AS by_name FROM delivery_events e LEFT JOIN accounts a ON a.id=e.by_account_id
                                       WHERE e.delivery_id=? ORDER BY e.id""", (did,)))
    if actor["role"] in ("customer", "distributor", "driver"):
        d.pop("total_p", None)
    return d


def listing(conn, actor, date_from=None, date_to=None, status=None, driver_id=None, limit=300):
    acc, args = _access(actor)
    where, params = [acc], list(args)
    if date_from:
        where.append("d.scheduled_date>=?"); params.append(date_from)
    if date_to:
        where.append("d.scheduled_date<=?"); params.append(date_to)
    if status == "open":
        where.append("d.status IN ('planned','out')")
    elif status:
        where.append("d.status=?"); params.append(status)
    if driver_id:
        where.append("d.driver_id=?"); params.append(int(driver_id))
    out = rows(conn.execute(SELECT + " WHERE " + " AND ".join(where) + " ORDER BY d.scheduled_date DESC, d.driver_id, d.seq, d.id LIMIT ?", params + [limit]))
    if actor["role"] in ("customer", "distributor", "driver"):
        for d in out:
            d.pop("total_p", None)
    return out


def ready_invoices(conn):
    """Invoices that have goods to send but no live or completed delivery yet."""
    return rows(conn.execute("""SELECT i.id, i.code, i.issue_date, i.total_p, COALESCE(cu.business_name, cu.name) AS customer_name, cu.city
                                FROM invoices i JOIN accounts cu ON cu.id=i.customer_account_id
                                WHERE i.status<>'void' AND NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.invoice_id=i.id AND d.status IN ('planned','out','delivered'))
                                ORDER BY i.issue_date, i.id LIMIT 300"""))


def _check_driver(conn, driver_id):
    if driver_id in (None, "", 0):
        return None
    r = conn.execute("SELECT id, role, status FROM accounts WHERE id=?", (int(driver_id),)).fetchone()
    if not r or r["role"] != "driver" or r["status"] != "active":
        raise ApiError(400, "invalid_driver", "Pick an active driver")
    return r["id"]


def _check_vehicle(conn, vid):
    if vid in (None, "", 0):
        return None
    r = conn.execute("SELECT id, active FROM vehicles WHERE id=?", (int(vid),)).fetchone()
    if not r or not r["active"]:
        raise ApiError(400, "invalid_vehicle", "Pick an active vehicle")
    return r["id"]


def _event(conn, did, status, note, actor):
    conn.execute("INSERT INTO delivery_events(delivery_id,status,note,by_account_id,at) VALUES(?,?,?,?,?)", (did, status, note or None, actor["id"], now_iso()))


def create(conn, actor, data):
    iid = data.get("invoice_id")
    with tx(conn):
        inv = conn.execute("SELECT i.*, cu.address, cu.city, cu.postcode, cu.phone, cu.business_name, cu.name AS cname FROM invoices i JOIN accounts cu ON cu.id=i.customer_account_id WHERE i.id=?",
                           (int(iid or 0),)).fetchone()
        if not inv:
            raise ApiError(404, "invoice_not_found", "Invoice not found")
        if inv["status"] == "void":
            raise ApiError(409, "invoice_void", "This invoice is void")
        if conn.execute("SELECT 1 FROM deliveries WHERE invoice_id=? AND status IN ('planned','out','delivered')", (inv["id"],)).fetchone():
            raise ApiError(409, "already_delivering", "This invoice already has a delivery")
        day = _date(data.get("scheduled_date") or today(), "Delivery date")
        ship = (data.get("ship_to") or "").strip() or ", ".join(x for x in [inv["business_name"] or inv["cname"], inv["address"], inv["city"], inv["postcode"]] if x)
        wrow = conn.execute("SELECT ib.warehouse_id FROM invoice_item_batches ib JOIN invoice_items ii ON ii.id=ib.invoice_item_id WHERE ii.invoice_id=? LIMIT 1", (inv["id"],)).fetchone()
        wid = data.get("warehouse_id") or (wrow[0] if wrow else None)
        seq = conn.execute("SELECT COALESCE(MAX(seq),0)+1 FROM deliveries WHERE scheduled_date=? AND status IN ('planned','out')", (day,)).fetchone()[0]
        cur = conn.execute("""INSERT INTO deliveries(invoice_id,customer_account_id,warehouse_id,driver_id,vehicle_id,scheduled_date,window_from,window_to,seq,ship_to,contact_phone,note,created_by_id,created_at)
                              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                           (inv["id"], inv["customer_account_id"], wid, _check_driver(conn, data.get("driver_id")), _check_vehicle(conn, data.get("vehicle_id")), day,
                            _time(data.get("window_from")), _time(data.get("window_to")), seq, ship, data.get("contact_phone") or inv["phone"], data.get("note") or None, actor["id"], now_iso()))
        did = cur.lastrowid
        set_code(conn, "deliveries", did, "DL")
        _event(conn, did, "planned", None, actor)
        log_event(conn, actor["id"], "delivery.create", "delivery", did, invoice=inv["code"])
    return get(conn, did, actor)


def update(conn, actor, did, data):
    with tx(conn):
        d = conn.execute("SELECT * FROM deliveries WHERE id=?", (did,)).fetchone()
        if not d:
            raise ApiError(404, "delivery_not_found", "Delivery not found")
        if d["status"] not in ("planned", "out"):
            raise ApiError(409, "delivery_closed", "This delivery is already closed")
        v = dict(d)
        if "scheduled_date" in data:
            v["scheduled_date"] = _date(data["scheduled_date"], "Delivery date")
        for k in ("window_from", "window_to"):
            if k in data:
                v[k] = _time(data[k])
        if "driver_id" in data:
            v["driver_id"] = _check_driver(conn, data["driver_id"])
        if "vehicle_id" in data:
            v["vehicle_id"] = _check_vehicle(conn, data["vehicle_id"])
        for k in ("ship_to", "contact_phone", "note"):
            if k in data:
                v[k] = (data[k] or "").strip() or None
        if not v["ship_to"]:
            raise ApiError(400, "address_required", "A delivery address is required")
        if "seq" in data:
            try:
                v["seq"] = int(data["seq"])
            except (TypeError, ValueError):
                raise ApiError(400, "invalid_seq", "Stop number must be a whole number")
        conn.execute("""UPDATE deliveries SET scheduled_date=?,window_from=?,window_to=?,driver_id=?,vehicle_id=?,ship_to=?,contact_phone=?,note=?,seq=? WHERE id=?""",
                     (v["scheduled_date"], v["window_from"], v["window_to"], v["driver_id"], v["vehicle_id"], v["ship_to"], v["contact_phone"], v["note"], v["seq"], did))
        log_event(conn, actor["id"], "delivery.update", "delivery", did)
    return get(conn, did, actor)


def _mine(d, actor):
    if actor["role"] == "driver" and d["driver_id"] != actor["id"]:
        raise ApiError(403, "forbidden", "This delivery is assigned to another driver")


def _notify(conn, d, kind, extra=None):
    inv = conn.execute("SELECT code, creator_account_id FROM invoices WHERE id=?", (d["invoice_id"],)).fetchone()
    notify_many(conn, [d["customer_account_id"], inv["creator_account_id"]], kind, dict({"code": d["code"], "invoice": inv["code"]}, **(extra or {})), "#/deliveries/%d" % d["id"])


def transition(conn, actor, did, action, data=None):
    data = data or {}
    with tx(conn):
        d = conn.execute("SELECT * FROM deliveries WHERE id=?", (did,)).fetchone()
        if not d:
            raise ApiError(404, "delivery_not_found", "Delivery not found")
        _mine(d, actor)
        st = d["status"]
        if action == "start":
            if st != "planned":
                raise ApiError(409, "bad_state", "Only a planned delivery can leave the depot")
            if not d["driver_id"]:
                raise ApiError(409, "no_driver", "Assign a driver first")
            conn.execute("UPDATE deliveries SET status='out', out_at=? WHERE id=?", (now_iso(), did))
            _event(conn, did, "out", data.get("note"), actor)
            _notify(conn, d, "delivery_out")
        elif action == "deliver":
            if st not in ("planned", "out"):
                raise ApiError(409, "bad_state", "This delivery is already closed")
            who = (data.get("received_by") or "").strip()
            if not who:
                raise ApiError(400, "receiver_required", "Enter the name of the person who received the goods")
            conn.execute("UPDATE deliveries SET status='delivered', done_at=?, received_by=?, out_at=COALESCE(out_at,?) WHERE id=?", (now_iso(), who, now_iso(), did))
            _event(conn, did, "delivered", data.get("note"), actor)
            _notify(conn, d, "delivery_done", {"received_by": who})
        elif action == "fail":
            if st not in ("planned", "out"):
                raise ApiError(409, "bad_state", "This delivery is already closed")
            why = (data.get("reason") or "").strip()
            if not why:
                raise ApiError(400, "reason_required", "Say why the delivery failed")
            conn.execute("UPDATE deliveries SET status='failed', done_at=?, failure_reason=? WHERE id=?", (now_iso(), why, did))
            _event(conn, did, "failed", why, actor)
            _notify(conn, d, "delivery_failed", {"reason": why})
        elif action == "cancel":
            if actor["role"] == "driver":
                raise ApiError(403, "forbidden", "Drivers cannot cancel deliveries")
            if st not in ("planned", "out"):
                raise ApiError(409, "bad_state", "This delivery is already closed")
            conn.execute("UPDATE deliveries SET status='cancelled', done_at=? WHERE id=?", (now_iso(), did))
            _event(conn, did, "cancelled", data.get("note"), actor)
        else:
            raise ApiError(400, "bad_action", "Unknown action")
        log_event(conn, actor["id"], "delivery." + action, "delivery", did)
    return get(conn, did, actor)


def summary(conn, actor):
    acc, args = _access(actor)
    r = one(conn.execute("""SELECT COALESCE(SUM(CASE WHEN d.scheduled_date=? AND d.status IN ('planned','out') THEN 1 ELSE 0 END),0) AS today_open,
                                   COALESCE(SUM(CASE WHEN d.status='out' THEN 1 ELSE 0 END),0) AS out_now,
                                   COALESCE(SUM(CASE WHEN d.scheduled_date=? AND d.status='delivered' THEN 1 ELSE 0 END),0) AS today_done,
                                   COALESCE(SUM(CASE WHEN d.status='failed' AND d.scheduled_date>=? THEN 1 ELSE 0 END),0) AS failed_week,
                                   COALESCE(SUM(CASE WHEN d.status IN ('planned','out') AND d.scheduled_date<? THEN 1 ELSE 0 END),0) AS late
                            FROM deliveries d JOIN accounts cu ON cu.id=d.customer_account_id WHERE """ + acc,
                           [today(), today(), (dt.datetime.strptime(today(), "%Y-%m-%d") - dt.timedelta(days=7)).strftime("%Y-%m-%d"), today()] + args))
    return r


def for_invoice(conn, actor, iid):
    acc, args = _access(actor)
    out = rows(conn.execute(SELECT + " WHERE d.invoice_id=? AND " + acc + " ORDER BY d.id DESC", [iid] + args))
    if actor["role"] not in STAFF_ALL:
        for d in out:
            d.pop("total_p", None)
    return out


def drivers(conn):
    return rows(conn.execute("SELECT id, code, name FROM accounts WHERE role='driver' AND status='active' ORDER BY name"))


# ---------------------------------------------------------------- vehicles (the fleet module extends these)
def list_vehicles(conn, all_=False):
    return rows(conn.execute("SELECT * FROM vehicles WHERE (? OR active=1) ORDER BY plate", (1 if all_ else 0,)))
