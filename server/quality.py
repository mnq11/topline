"""Cold chain and quality: storage zones with temperature limits, temperature logs, non-conformances with corrective
action, batch traceability (forward to customers, back to the receipt), quarantine and recalls, HACCP report."""
import csv
import io

import inventory
from db import ApiError, admin_ids, date_plus, log_event, notify_many, now_iso, one, plus, rows, set_code, today, tx

NC_SOURCES = ("temperature", "receipt", "customer", "audit", "recall", "other")
SEVERITIES = ("minor", "major", "critical")


def _num(v, label, lo, hi):
    try:
        n = float(v)
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_temp", "%s must be a number" % label)
    if not lo <= n <= hi:
        raise ApiError(400, "invalid_temp", "%s must be between %g and %g" % (label, lo, hi))
    return round(n, 1)


# ---------------------------------------------------------------- zones and temperature
def zones_list(conn, include_inactive=False):
    out = rows(conn.execute(
        """SELECT z.*, w.name AS warehouse_name FROM storage_zones z LEFT JOIN warehouses w ON w.id=z.warehouse_id
           %s ORDER BY z.active DESC, z.name""" % ("" if include_inactive else "WHERE z.active=1")))
    for z in out:
        last = one(conn.execute("SELECT temp_c, in_range, logged_at FROM temp_logs WHERE zone_id=? ORDER BY logged_at DESC, id DESC LIMIT 1", (z["id"],)))
        z["last"] = last
        z["stale"] = (not last) or last["logged_at"] < plus(hours=-24)
        z["open_nc"] = conn.execute("SELECT COUNT(*) FROM non_conformances WHERE zone_id=? AND status='open'", (z["id"],)).fetchone()[0]
    return out


def zone_save(conn, actor, d, zid=None):
    name = (d.get("name") or "").strip()
    if len(name) < 2:
        raise ApiError(400, "invalid_name", "Give the zone a name")
    lo, hi = _num(d.get("min_c"), "Minimum", -60, 80), _num(d.get("max_c"), "Maximum", -60, 80)
    if lo >= hi:
        raise ApiError(400, "invalid_range", "Minimum must be below maximum")
    wid = d.get("warehouse_id") or None
    if wid and not conn.execute("SELECT 1 FROM warehouses WHERE id=?", (wid,)).fetchone():
        raise ApiError(404, "warehouse_not_found", "Warehouse not found")
    active = 0 if d.get("active") in (0, False, "0") else 1
    with tx(conn):
        if zid is None:
            cur = conn.execute("INSERT INTO storage_zones(name,warehouse_id,min_c,max_c,active,created_at) VALUES(?,?,?,?,?,?)",
                               (name, wid, lo, hi, active, now_iso()))
            zid = cur.lastrowid
        else:
            if not conn.execute("SELECT 1 FROM storage_zones WHERE id=?", (zid,)).fetchone():
                raise ApiError(404, "zone_not_found", "Zone not found")
            conn.execute("UPDATE storage_zones SET name=?, warehouse_id=?, min_c=?, max_c=?, active=? WHERE id=?", (name, wid, lo, hi, active, zid))
        log_event(conn, actor["id"], "zone.save", "storage_zone", zid, name=name, min_c=lo, max_c=hi)
    return one(conn.execute("SELECT * FROM storage_zones WHERE id=?", (zid,)))


def _nc_insert(conn, actor_id, source, severity, description, zone_id=None, batch_id=None, product_id=None):
    cur = conn.execute(
        """INSERT INTO non_conformances(source,severity,zone_id,batch_id,product_id,description,created_by,created_at)
           VALUES(?,?,?,?,?,?,?,?)""", (source, severity, zone_id, batch_id, product_id, description[:600], actor_id, now_iso()))
    code = set_code(conn, "non_conformances", cur.lastrowid, "NC", 5)
    log_event(conn, actor_id, "nc.create", "non_conformance", cur.lastrowid, source=source, severity=severity)
    return cur.lastrowid, code


def log_temp(conn, actor, zone_id, temp_c, note=None, source="manual"):
    z = one(conn.execute("SELECT * FROM storage_zones WHERE id=?", (zone_id,)))
    if not z:
        raise ApiError(404, "zone_not_found", "Zone not found")
    if not z["active"]:
        raise ApiError(409, "zone_inactive", "This zone is not active")
    t = _num(temp_c, "Temperature", -60, 80)
    ok = z["min_c"] <= t <= z["max_c"]
    nc = None
    with tx(conn):
        cur = conn.execute("INSERT INTO temp_logs(zone_id,temp_c,in_range,logged_at,logged_by,source,note) VALUES(?,?,?,?,?,?,?)",
                           (zone_id, t, 1 if ok else 0, now_iso(), actor["id"] if actor else None, source, (note or "").strip()[:200] or None))
        if not ok:
            dev = (z["min_c"] - t) if t < z["min_c"] else (t - z["max_c"])
            sev = "minor" if dev <= 2 else "major" if dev <= 5 else "critical"
            already = conn.execute("SELECT id FROM non_conformances WHERE zone_id=? AND source='temperature' AND status='open'", (zone_id,)).fetchone()
            if not already:
                nid, ncode = _nc_insert(conn, actor["id"] if actor else None, "temperature", sev,
                                        "%s read %.1f °C (allowed %.1f to %.1f °C)" % (z["name"], t, z["min_c"], z["max_c"]), zone_id)
                nc = ncode
                notify_many(conn, admin_ids(conn), "temp_alert", {"zone": z["name"], "temp": t, "min": z["min_c"], "max": z["max_c"], "severity": sev}, "#/quality")
    return {"id": cur.lastrowid, "in_range": ok, "temp_c": t, "non_conformance": nc}


def temp_history(conn, zone_id, days=7):
    days = max(1, min(int(days or 7), 90))
    z = one(conn.execute("SELECT * FROM storage_zones WHERE id=?", (zone_id,)))
    if not z:
        raise ApiError(404, "zone_not_found", "Zone not found")
    z["logs"] = rows(conn.execute(
        """SELECT t.id, t.temp_c, t.in_range, t.logged_at, t.note, t.source, a.name AS by_name
           FROM temp_logs t LEFT JOIN accounts a ON a.id=t.logged_by WHERE t.zone_id=? AND substr(t.logged_at,1,10)>=?
           ORDER BY t.logged_at DESC, t.id DESC LIMIT 500""", (zone_id, date_plus(-days))))
    return z


# ---------------------------------------------------------------- non-conformances
def nc_get(conn, nid):
    r = one(conn.execute(
        """SELECT n.*, z.name AS zone_name, p.sku, p.name AS product_name, b.batch_no, a.name AS created_name, c.name AS closed_name
           FROM non_conformances n LEFT JOIN storage_zones z ON z.id=n.zone_id LEFT JOIN products p ON p.id=n.product_id
           LEFT JOIN stock_batches b ON b.id=n.batch_id LEFT JOIN accounts a ON a.id=n.created_by LEFT JOIN accounts c ON c.id=n.closed_by
           WHERE n.id=?""", (nid,)))
    if not r:
        raise ApiError(404, "nc_not_found", "Record not found")
    return r


def nc_list(conn, status=None, limit=300):
    where, args = ["1=1"], []
    if status in ("open", "closed"):
        where.append("n.status=?"); args.append(status)
    return rows(conn.execute(
        """SELECT n.id, n.code, n.source, n.severity, n.status, n.description, n.corrective_action, n.created_at, n.closed_at,
                  z.name AS zone_name, p.sku, b.batch_no
           FROM non_conformances n LEFT JOIN storage_zones z ON z.id=n.zone_id LEFT JOIN products p ON p.id=n.product_id
           LEFT JOIN stock_batches b ON b.id=n.batch_id WHERE %s
           ORDER BY n.status='closed', n.severity='critical' DESC, n.severity='major' DESC, n.id DESC LIMIT %d""" % (" AND ".join(where), limit), args))


def nc_create(conn, actor, d):
    source, sev = d.get("source") or "other", d.get("severity") or "minor"
    if source not in NC_SOURCES or sev not in SEVERITIES:
        raise ApiError(400, "invalid_kind", "Unknown source or severity")
    desc = (d.get("description") or "").strip()
    if len(desc) < 3:
        raise ApiError(400, "invalid_note", "Describe the problem")
    bid, pid = d.get("batch_id") or None, d.get("product_id") or None
    if bid:
        b = conn.execute("SELECT product_id FROM stock_batches WHERE id=?", (bid,)).fetchone()
        if not b:
            raise ApiError(404, "batch_not_found", "Batch not found")
        pid = pid or b["product_id"]
    with tx(conn):
        nid, _c = _nc_insert(conn, actor["id"], source, sev, desc, d.get("zone_id") or None, bid, pid)
    return nc_get(conn, nid)


def nc_update(conn, actor, nid, d):
    n = nc_get(conn, nid)
    if n["status"] == "closed":
        raise ApiError(409, "nc_closed", "This record is closed")
    action = (d.get("corrective_action") or "").strip()[:600]
    sev = d.get("severity") or n["severity"]
    if sev not in SEVERITIES:
        raise ApiError(400, "invalid_kind", "Unknown severity")
    with tx(conn):
        conn.execute("UPDATE non_conformances SET corrective_action=?, severity=? WHERE id=?", (action or None, sev, nid))
        log_event(conn, actor["id"], "nc.update", "non_conformance", nid)
    return nc_get(conn, nid)


def nc_close(conn, actor, nid, d):
    n = nc_get(conn, nid)
    if n["status"] == "closed":
        raise ApiError(409, "nc_closed", "This record is closed")
    action = (d.get("corrective_action") or n["corrective_action"] or "").strip()
    if len(action) < 3:
        raise ApiError(400, "corrective_action_required", "Write the corrective action before closing")
    with tx(conn):
        conn.execute("UPDATE non_conformances SET status='closed', corrective_action=?, closed_by=?, closed_at=? WHERE id=?",
                     (action[:600], actor["id"], now_iso(), nid))
        log_event(conn, actor["id"], "nc.close", "non_conformance", nid)
    return nc_get(conn, nid)


# ---------------------------------------------------------------- traceability
def batch_search(conn, q=None, limit=100):
    where, args = ["1=1"], []
    if q:
        where.append("(b.batch_no LIKE ? OR p.sku LIKE ? OR p.name LIKE ?)")
        args += ["%" + q + "%"] * 3
    return rows(conn.execute(
        """SELECT b.id, b.batch_no, b.expiry_date, b.qty_received, b.qty_remaining, b.quarantined, b.received_at, p.sku, p.name AS product_name,
                  (SELECT COUNT(*) FROM recalls r WHERE r.batch_id=b.id AND r.status='active') AS recall_active
           FROM stock_batches b JOIN products p ON p.id=b.product_id WHERE %s ORDER BY b.id DESC LIMIT %d""" % (" AND ".join(where), limit), args))


def opened_from(conn, bid):
    """This batch and every batch that was opened out of it (carton -> piece -> ...)."""
    return [r[0] for r in conn.execute("WITH RECURSIVE f(id) AS (SELECT ? UNION SELECT b.id FROM stock_batches b JOIN f ON b.source_batch_id=f.id) SELECT id FROM f", (bid,))]


def first_batch(conn, bid):
    while True:
        up = conn.execute("SELECT source_batch_id FROM stock_batches WHERE id=?", (bid,)).fetchone()
        if not up or not up[0]:
            return bid
        bid = up[0]


def trace(conn, bid):
    b = one(conn.execute(
        """SELECT b.*, p.sku, p.name AS product_name, w.name AS warehouse_name FROM stock_batches b
           JOIN products p ON p.id=b.product_id LEFT JOIN warehouses w ON w.id=b.warehouse_id WHERE b.id=?""", (bid,)))
    if not b:
        raise ApiError(404, "batch_not_found", "Batch not found")
    src = one(conn.execute(
        "SELECT code AS receipt_code, supplier_ref, note AS receipt_note, created_at AS receipt_at FROM stock_receipts WHERE id=?",
        (b["receipt_id"],))) if b["receipt_id"] else None
    if b["container_id"]:
        cont = one(conn.execute("SELECT code, reference, supplier, arrival_date FROM containers WHERE id=?", (b["container_id"],)))
        src = dict(src or {}, container_code=cont and cont["code"], container_ref=cont and cont["reference"], supplier_name=cont and cont["supplier"])
    sales = rows(conn.execute(
        """SELECT i.id AS invoice_id, i.code AS invoice_code, i.issue_date, a.id AS account_id, a.name AS customer_name,
                  a.business_name, a.phone, (SELECT sale_unit FROM products WHERE id=ii.product_id) AS sale_unit, SUM(ib.qty) AS qty, SUM(ib.returned_qty) AS returned_qty,
                  (SELECT d.status FROM deliveries d WHERE d.invoice_id=i.id AND d.status<>'cancelled' ORDER BY d.id DESC LIMIT 1) AS delivery_status
           FROM invoice_item_batches ib JOIN invoice_items ii ON ii.id=ib.invoice_item_id JOIN invoices i ON i.id=ii.invoice_id
           JOIN accounts a ON a.id=i.customer_account_id
           WHERE ib.batch_id IN (%s) AND i.status<>'void' GROUP BY i.id, ii.product_id ORDER BY i.issue_date, i.id""" % ",".join(map(str, opened_from(conn, bid)))))
    moves = rows(conn.execute(
        "SELECT type, qty, note, created_at FROM stock_movements WHERE ref_type='batch' AND ref_id=? ORDER BY id DESC LIMIT 20", (bid,)))
    return {"batch": b, "source": src, "sales": sales, "movements": moves,
            "sold_qty": sum(s["qty"] for s in sales), "customers": len({s["account_id"] for s in sales}),
            "recalls": rows(conn.execute("SELECT id, code, status, reason, created_at FROM recalls WHERE batch_id=? ORDER BY id DESC", (bid,)))}


# ---------------------------------------------------------------- quarantine and recall
def quarantine(conn, actor, bid, reason):
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise ApiError(400, "invalid_note", "Give a reason")
    with tx(conn):
        b = one(conn.execute("SELECT * FROM stock_batches WHERE id=?", (bid,)))
        if not b:
            raise ApiError(404, "batch_not_found", "Batch not found")
        for b in rows(conn.execute("SELECT * FROM stock_batches WHERE quarantined=0 AND id IN (%s)" % ",".join(map(str, opened_from(conn, bid))))):
            bal = inventory.balance(conn, b["product_id"])
            if b["qty_remaining"] and bal["on_hand"] - inventory.held(conn, b["product_id"]) - b["qty_remaining"] < bal["reserved"]:
                raise ApiError(409, "held_exceeds_free", "Reserved orders still need this stock; resolve those reservations first",
                               reserved=bal["reserved"])
            conn.execute("UPDATE stock_batches SET quarantined=1, quarantine_reason=? WHERE id=?", (reason[:200], b["id"]))
            log_event(conn, actor["id"], "batch.quarantine", "batch", b["id"], reason=reason)
    return trace(conn, bid)["batch"]


def release(conn, actor, bid):
    with tx(conn):
        b = one(conn.execute("SELECT * FROM stock_batches WHERE id=?", (bid,)))
        if not b:
            raise ApiError(404, "batch_not_found", "Batch not found")
        if conn.execute("SELECT 1 FROM recalls WHERE batch_id=? AND status='active'", (bid,)).fetchone():
            raise ApiError(409, "recall_active", "Close the recall before releasing this batch")
        for x in opened_from(conn, bid):
            pid = conn.execute("SELECT product_id FROM stock_batches WHERE id=?", (x,)).fetchone()[0]
            conn.execute("UPDATE stock_batches SET quarantined=0, quarantine_reason=NULL WHERE id=?", (x,))
            log_event(conn, actor["id"], "batch.release", "batch", x)
            inventory.allocate_backorders(conn, pid)
    return trace(conn, bid)["batch"]


def recall_start(conn, actor, bid, reason):
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise ApiError(400, "invalid_note", "Give a reason for the recall")
    bid = first_batch(conn, bid)                       # a recall is about the delivery, not about one opened carton
    t = trace(conn, bid)
    b = t["batch"]
    if conn.execute("SELECT 1 FROM recalls WHERE batch_id=? AND status='active'", (bid,)).fetchone():
        raise ApiError(409, "recall_active", "This batch is already under recall")
    if not b["quarantined"]:
        quarantine(conn, actor, bid, "Recall: %s" % reason)
    accounts = sorted({s["account_id"] for s in t["sales"] if s["qty"] - s["returned_qty"] > 0})
    with tx(conn):
        cur = conn.execute("INSERT INTO recalls(batch_id,reason,customers_notified,created_by,created_at) VALUES(?,?,?,?,?)",
                           (bid, reason[:300], len(accounts), actor["id"], now_iso()))
        rid = cur.lastrowid
        code = set_code(conn, "recalls", rid, "RC", 4)
        _nc_insert(conn, actor["id"], "recall", "critical", "Recall %s: %s batch %s - %s" % (code, b["product_name"], b["batch_no"], reason),
                   None, bid, b["product_id"])
        payload = {"product": b["product_name"], "batch": b["batch_no"], "reason": reason, "code": code}
        notify_many(conn, accounts, "product_recall", payload, "#/orders")
        notify_many(conn, admin_ids(conn), "product_recall", dict(payload, customers=len(accounts)), "#/quality")
        log_event(conn, actor["id"], "recall.start", "recall", rid, batch=bid, customers=len(accounts))
    return recall_get(conn, rid)


def recall_get(conn, rid):
    r = one(conn.execute(
        """SELECT r.*, b.batch_no, p.sku, p.name AS product_name FROM recalls r JOIN stock_batches b ON b.id=r.batch_id
           JOIN products p ON p.id=b.product_id WHERE r.id=?""", (rid,)))
    if not r:
        raise ApiError(404, "recall_not_found", "Recall not found")
    r["trace"] = trace(conn, r["batch_id"])
    return r


def recall_list(conn):
    return rows(conn.execute(
        """SELECT r.id, r.code, r.batch_id, r.status, r.reason, r.created_at, r.closed_at, r.customers_notified, b.batch_no, p.sku, p.name AS product_name,
                  b.qty_remaining
           FROM recalls r JOIN stock_batches b ON b.id=r.batch_id JOIN products p ON p.id=b.product_id ORDER BY r.status='closed', r.id DESC LIMIT 100"""))


def recall_close(conn, actor, rid, note):
    r = recall_get(conn, rid)
    if r["status"] != "active":
        raise ApiError(409, "recall_closed", "Already closed")
    note = (note or "").strip()
    if len(note) < 3:
        raise ApiError(400, "invalid_note", "Say what was done with the stock")
    with tx(conn):
        conn.execute("UPDATE recalls SET status='closed', closed_at=?, close_note=? WHERE id=?", (now_iso(), note[:300], rid))
        log_event(conn, actor["id"], "recall.close", "recall", rid)
    return recall_get(conn, rid)


# ---------------------------------------------------------------- HACCP report and summary
def haccp(conn, frm=None, to=None):
    to = to or today()
    frm = frm or date_plus(-30)
    zs = rows(conn.execute(
        """SELECT z.id, z.name, z.min_c, z.max_c, COUNT(t.id) AS readings,
                  COALESCE(SUM(CASE WHEN t.in_range=0 THEN 1 ELSE 0 END),0) AS out_of_range,
                  MIN(t.temp_c) AS lowest, MAX(t.temp_c) AS highest
           FROM storage_zones z LEFT JOIN temp_logs t ON t.zone_id=z.id AND substr(t.logged_at,1,10) BETWEEN ? AND ?
           WHERE z.active=1 GROUP BY z.id ORDER BY z.name""", (frm, to)))
    for z in zs:
        z["compliance_pct"] = round(100.0 * (z["readings"] - z["out_of_range"]) / z["readings"], 1) if z["readings"] else None
    ncs = rows(conn.execute(
        """SELECT n.code, n.source, n.severity, n.status, n.description, n.corrective_action, n.created_at, n.closed_at
           FROM non_conformances n WHERE substr(n.created_at,1,10) BETWEEN ? AND ? ORDER BY n.id""", (frm, to)))
    return {"from": frm, "to": to, "zones": zs, "non_conformances": ncs, "recalls": [r for r in recall_list(conn) if frm <= r["created_at"][:10] <= to],
            "open_nc": conn.execute("SELECT COUNT(*) FROM non_conformances WHERE status='open'").fetchone()[0]}


def haccp_csv(conn, frm=None, to=None):
    h = haccp(conn, frm, to)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["HACCP report", h["from"], h["to"]])
    w.writerow([])
    w.writerow(["Zone", "Min C", "Max C", "Readings", "Out of range", "Lowest", "Highest", "Compliance %"])
    for z in h["zones"]:
        w.writerow([z["name"], z["min_c"], z["max_c"], z["readings"], z["out_of_range"], z["lowest"], z["highest"], z["compliance_pct"]])
    w.writerow([])
    w.writerow(["Non-conformance", "Source", "Severity", "Status", "Description", "Corrective action", "Opened", "Closed"])
    for n in h["non_conformances"]:
        w.writerow([n["code"], n["source"], n["severity"], n["status"], n["description"], n["corrective_action"] or "", n["created_at"], n["closed_at"] or ""])
    return buf.getvalue()


def summary(conn):
    c = lambda sql: conn.execute(sql).fetchone()[0]
    return {"nc_open": c("SELECT COUNT(*) FROM non_conformances WHERE status='open'"),
            "nc_critical": c("SELECT COUNT(*) FROM non_conformances WHERE status='open' AND severity='critical'"),
            "recalls_active": c("SELECT COUNT(*) FROM recalls WHERE status='active'"),
            "quarantined_batches": c("SELECT COUNT(*) FROM stock_batches WHERE quarantined=1 AND qty_remaining>0"),
            "zones_stale": sum(1 for z in zones_list(conn) if z["stale"]),
            "zones_out": sum(1 for z in zones_list(conn) if z["last"] and not z["last"]["in_range"])}
