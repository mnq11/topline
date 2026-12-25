"""Warehouse operations: barcodes and scan lookup, pick lists built from invoices, exceptions, stocktakes,
replenishment suggestions and pick accuracy / cost metrics."""
import contextlib
import datetime as dt
import math
import re

import barcodes
import inventory
import warehouses as wh
from db import ApiError, date_plus, get_setting, log_event, now_iso, one, rows, set_code, today, tx

EXC_KINDS = ("wrong_item", "short_pick", "damaged", "count_variance", "other")


def _int(v, label, lo=0, hi=10**7, required=True):
    if v in (None, ""):
        if required:
            raise ApiError(400, "invalid_qty", "%s is required" % label)
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_qty", "%s must be a whole number" % label)
    if not lo <= n <= hi:
        raise ApiError(400, "invalid_qty", "%s must be between %d and %d" % (label, lo, hi))
    return n


def _mins(a, b):
    try:
        f = lambda s: dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        return max((f(b) - f(a)).total_seconds() / 60.0, 0)
    except (TypeError, ValueError, AttributeError):
        return 0


# ---------------------------------------------------------------- barcodes
def resolve(conn, raw):
    """Understand whatever the scanner typed: unit barcode, carton barcode, SKU or GS1-128 (GTIN + batch + expiry).
    Returns {"product", "scanned_as": unit|carton|sku, "gs1", "batch_no", "expiry_date", "qty"} or a rack location."""
    code, aim = barcodes.normalize(raw)
    if not code:
        raise ApiError(400, "invalid_code", "Scan or type a code")
    g = barcodes.parse_gs1(code, aim)
    keys = barcodes.gtin_keys(g["gtin"]) if g and g.get("gtin") else barcodes.gtin_keys(code)
    p, how = None, None
    for k in keys:
        p = one(conn.execute("SELECT * FROM products WHERE barcode=?", (k,)))
        if p:
            how = "unit"
            break
        p = one(conn.execute("SELECT * FROM products WHERE carton_barcode=?", (k,)))
        if p:
            how = "carton"
            break
    if not p and not g:
        p = one(conn.execute("SELECT * FROM products WHERE UPPER(sku)=UPPER(?)", (code,)))
        how = "sku" if p else None
    if not p:
        if g and g.get("sscc") and not g.get("gtin"):
            raise ApiError(404, "code_unknown", "This pallet code (SSCC) is not linked to a product")
        raise ApiError(404, "code_unknown", "No product has this barcode or SKU")
    return {"product": p, "scanned_as": how, "gs1": g, "batch_no": (g or {}).get("batch"), "expiry_date": (g or {}).get("expiry"),
            "qty": (g or {}).get("count") or 1, "code": code}


def product_by_code(conn, code):
    return resolve(conn, code)["product"]


def _check_labels(conn, pid, code, column, old):
    if not code or code == old:
        return
    err = barcodes.validate_for_storage(code)
    if err == "invalid_check_digit":
        raise ApiError(400, err, "The last digit of %s is wrong (it should be %s)" % (code, barcodes.check_digit(code[:-1])))
    if err:
        raise ApiError(400, err, "Barcode must be 4-40 letters, digits or dashes")
    for k in barcodes.gtin_keys(code):
        clash = conn.execute("SELECT id FROM products WHERE (barcode=? OR carton_barcode=?) AND id<>?", (k, k, pid)).fetchone()
        if clash:
            raise ApiError(409, "barcode_taken", "Another product already uses this barcode")


def set_labels(conn, actor, pid, d):
    cur = one(conn.execute("SELECT id, barcode, carton_barcode FROM products WHERE id=?", (pid,)))
    if not cur:
        raise ApiError(404, "product_not_found", "Product not found")
    unit = barcodes.normalize(d.get("barcode"))[0] or None
    carton = barcodes.normalize(d.get("carton_barcode") if "carton_barcode" in d else cur["carton_barcode"])[0] or None
    if unit and unit == carton:
        raise ApiError(400, "barcode_same", "The unit and carton barcodes must be different")
    loc = (d.get("pick_location") or "").strip()[:30] or None
    with contextlib.nullcontext() if conn.in_transaction else tx(conn):          # the product form saves everything in one step
        _check_labels(conn, pid, unit, "barcode", cur["barcode"])
        _check_labels(conn, pid, carton, "carton_barcode", cur["carton_barcode"])
        conn.execute("UPDATE products SET barcode=?, carton_barcode=?, pick_location=? WHERE id=?", (unit, carton, loc, pid))
        log_event(conn, actor["id"], "product.labels", "product", pid, barcode=unit, carton_barcode=carton, pick_location=loc)
    return one(conn.execute("SELECT id, sku, name, barcode, carton_barcode, pick_location FROM products WHERE id=?", (pid,)))


def scan_info(conn, raw):
    code, _aim = barcodes.normalize(raw)
    try:
        r = resolve(conn, raw)
    except ApiError as e:
        if e.status == 404 and code:
            here = rows(conn.execute("SELECT id, sku, name, barcode FROM products WHERE active=1 AND UPPER(pick_location)=UPPER(?) ORDER BY sku", (code,)))
            if here:
                return {"location": code, "products": here}
        raise
    p = r["product"]
    bal = inventory.balance(conn, p["id"])
    held = inventory.held(conn, p["id"])
    batches = rows(conn.execute(
        """SELECT b.id, b.batch_no, b.expiry_date, b.qty_remaining, b.quarantined, w.name AS warehouse_name
           FROM stock_batches b LEFT JOIN warehouses w ON w.id=b.warehouse_id
           WHERE b.product_id=? AND b.qty_remaining>0
           ORDER BY b.quarantined, b.expiry_date IS NULL, b.expiry_date, b.id""", (p["id"],)))
    return {"product": {k: p[k] for k in ("id", "sku", "name", "name_ar", "barcode", "carton_barcode", "pick_location", "pack_desc", "sale_unit", "units_per_carton", "image")},
            "on_hand": bal["on_hand"], "reserved": bal["reserved"], "held": held,
            "available": inventory.sellable(conn, p["id"]) if p["source_id"] else bal["on_hand"] - bal["reserved"] - held, "batches": batches,
            "scanned_as": r["scanned_as"], "gs1": r["gs1"], "batch_no": r["batch_no"], "expiry_date": r["expiry_date"], "qty": r["qty"]}


def link_code(conn, actor, pid, code, kind):
    """Scanned an unknown barcode and picked the product by hand: remember it."""
    if kind not in ("unit", "carton"):
        raise ApiError(400, "invalid_code", "kind must be unit or carton")
    cur = one(conn.execute("SELECT barcode, carton_barcode, pick_location FROM products WHERE id=?", (pid,)))
    if not cur:
        raise ApiError(404, "product_not_found", "Product not found")
    cur["barcode" if kind == "unit" else "carton_barcode"] = code
    return set_labels(conn, actor, pid, cur)


def resolve_light(conn, raw):
    r = resolve(conn, raw)
    p = r["product"]
    return {"product": {k: p[k] for k in ("id", "sku", "name", "name_ar", "image", "units_per_carton", "sale_unit")}, "scanned_as": r["scanned_as"],
            "gs1": r["gs1"], "batch_no": r["batch_no"], "expiry_date": r["expiry_date"], "qty": r["qty"]}


def labels_list(conn, missing=None):
    where = "WHERE p.active=1"
    if missing == "1":
        where += " AND p.barcode IS NULL"
    elif missing == "carton":
        where += " AND p.carton_barcode IS NULL"
    out = rows(conn.execute(
        "SELECT p.id, p.sku, p.name, p.name_ar, p.barcode, p.carton_barcode, p.pick_location, p.pack_desc, p.units_per_carton FROM products p %s "
        "ORDER BY p.pick_location IS NULL, p.pick_location, p.sku" % where))
    for r in out:
        for k in ("barcode", "carton_barcode"):
            v = r[k]
            r[k + "_ok"] = True if not v else not barcodes.must_check(v) or barcodes.is_gs1_number(v)
            r[k + "_kind"] = barcodes.symbology(v) if v else None
    return out


def labels_for(conn, ids):
    ids = [int(i) for i in ids if str(i).isdigit()][:500]
    if not ids:
        return []
    q = ",".join("?" * len(ids))
    return rows(conn.execute("SELECT id, sku, name, name_ar, barcode, carton_barcode, pick_location, pack_desc, units_per_carton FROM products "
                             "WHERE id IN (%s) ORDER BY pick_location IS NULL, pick_location, sku" % q, ids))


# ---------------------------------------------------------------- exceptions
def _exc_insert(conn, actor_id, kind, product_id=None, batch_id=None, pick_list_id=None, qty=None, note=None):
    cur = conn.execute(
        """INSERT INTO wh_exceptions(kind,product_id,batch_id,pick_list_id,qty,note,created_by,created_at)
           VALUES(?,?,?,?,?,?,?,?)""", (kind, product_id, batch_id, pick_list_id, qty, note, actor_id, now_iso()))
    code = set_code(conn, "wh_exceptions", cur.lastrowid, "EX", 5)
    log_event(conn, actor_id, "exception.create", "wh_exception", cur.lastrowid, kind=kind, product_id=product_id, qty=qty)
    return cur.lastrowid, code


def exc_get(conn, eid):
    r = one(conn.execute(
        """SELECT x.*, p.sku, p.name AS product_name, b.batch_no, pl.code AS pick_code,
                  a.name AS created_name, ra.name AS resolved_name
           FROM wh_exceptions x LEFT JOIN products p ON p.id=x.product_id LEFT JOIN stock_batches b ON b.id=x.batch_id
           LEFT JOIN pick_lists pl ON pl.id=x.pick_list_id LEFT JOIN accounts a ON a.id=x.created_by
           LEFT JOIN accounts ra ON ra.id=x.resolved_by WHERE x.id=?""", (eid,)))
    if not r:
        raise ApiError(404, "exception_not_found", "Exception not found")
    return r


def exc_create(conn, actor, d):
    kind = d.get("kind")
    if kind not in EXC_KINDS:
        raise ApiError(400, "invalid_kind", "Unknown exception type")
    pid = _int(d.get("product_id"), "Product", 1, required=False)
    bid = _int(d.get("batch_id"), "Batch", 1, required=False)
    qty = _int(d.get("qty"), "Quantity", 0, required=False)
    note = (d.get("note") or "").strip()[:500] or None
    if pid and not conn.execute("SELECT 1 FROM products WHERE id=?", (pid,)).fetchone():
        raise ApiError(404, "product_not_found", "Product not found")
    if bid:
        b = conn.execute("SELECT product_id FROM stock_batches WHERE id=?", (bid,)).fetchone()
        if not b:
            raise ApiError(404, "batch_not_found", "Batch not found")
        pid = pid or b["product_id"]
    if not (note or pid):
        raise ApiError(400, "invalid_note", "Say what happened")
    with tx(conn):
        eid, _c = _exc_insert(conn, actor["id"], kind, pid, bid, None, qty, note)
    return exc_get(conn, eid)


def exc_list(conn, status=None, limit=300):
    where, args = ["1=1"], []
    if status in ("open", "resolved"):
        where.append("x.status=?"); args.append(status)
    return rows(conn.execute(
        """SELECT x.id, x.code, x.kind, x.status, x.qty, x.note, x.created_at, x.resolved_at, x.resolution,
                  p.sku, p.name AS product_name, pl.code AS pick_code, a.name AS created_name
           FROM wh_exceptions x LEFT JOIN products p ON p.id=x.product_id LEFT JOIN pick_lists pl ON pl.id=x.pick_list_id
           LEFT JOIN accounts a ON a.id=x.created_by WHERE %s ORDER BY x.status='resolved', x.id DESC LIMIT %d""" % (" AND ".join(where), limit), args))


def exc_resolve(conn, actor, eid, d):
    x = exc_get(conn, eid)
    if x["status"] != "open":
        raise ApiError(409, "exception_closed", "Already resolved")
    resolution = (d.get("resolution") or "").strip()
    if len(resolution) < 2:
        raise ApiError(400, "resolution_required", "Say how it was resolved")
    wrote_off = False
    if d.get("write_off"):
        if x["kind"] != "damaged" or not x["product_id"] or not x["qty"]:
            raise ApiError(400, "cannot_write_off", "Only a damaged item with a product and quantity can be written off")
        inventory.adjust_stock(conn, actor, x["product_id"], -int(x["qty"]), "Damaged: %s" % x["code"], batch_id=x["batch_id"])
        wrote_off = True
    with tx(conn):
        conn.execute("UPDATE wh_exceptions SET status='resolved', resolved_by=?, resolved_at=?, resolution=? WHERE id=? AND status='open'",
                     (actor["id"], now_iso(), resolution[:500], eid))
        log_event(conn, actor["id"], "exception.resolve", "wh_exception", eid, write_off=wrote_off)
    return exc_get(conn, eid)


# ---------------------------------------------------------------- pick lists
def pick_get(conn, pid):
    pl = one(conn.execute(
        """SELECT l.*, i.code AS invoice_code, i.status AS invoice_status, c.name AS customer_name, c.business_name,
                  pk.name AS picker_name
           FROM pick_lists l JOIN invoices i ON i.id=l.invoice_id JOIN accounts c ON c.id=i.customer_account_id
           LEFT JOIN accounts pk ON pk.id=l.picker_id WHERE l.id=?""", (pid,)))
    if not pl:
        raise ApiError(404, "pick_list_not_found", "Pick list not found")
    items = rows(conn.execute(
        """SELECT x.*, p.sku, p.name, p.name_ar, p.barcode, p.pick_location, p.sale_unit
           FROM pick_list_items x JOIN products p ON p.id=x.product_id WHERE x.pick_list_id=?
           ORDER BY p.pick_location IS NULL, p.pick_location, p.sku, x.id""", (pid,)))
    for it in items:
        it["batches"] = rows(conn.execute(
            """SELECT b.batch_no, b.expiry_date, ib.qty, w.name AS warehouse_name
               FROM invoice_item_batches ib LEFT JOIN stock_batches b ON b.id=ib.batch_id LEFT JOIN warehouses w ON w.id=ib.warehouse_id
               WHERE ib.invoice_item_id=? ORDER BY b.expiry_date IS NULL, b.expiry_date""", (it["invoice_item_id"],))) if it["invoice_item_id"] else []
    pl["items"] = items
    pl["lines"] = len(items)
    pl["lines_done"] = sum(1 for i in items if i["picked_qty"] >= i["qty"])
    pl["units"] = sum(i["qty"] for i in items)
    pl["units_picked"] = sum(i["picked_qty"] for i in items)
    return pl


def pick_list(conn, status=None, active_only=False, limit=200):
    where, args = ["1=1"], []
    if status:
        where.append("l.status=?"); args.append(status)
    if active_only:
        where.append("l.status IN ('open','picking','picked')")
    return rows(conn.execute(
        """SELECT l.id, l.code, l.status, l.created_at, l.started_at, l.picked_at, l.packed_at, i.code AS invoice_code,
                  c.name AS customer_name, c.business_name, pk.name AS picker_name,
                  (SELECT COUNT(*) FROM pick_list_items x WHERE x.pick_list_id=l.id) AS lines,
                  (SELECT COUNT(*) FROM pick_list_items x WHERE x.pick_list_id=l.id AND x.picked_qty>=x.qty) AS lines_done
           FROM pick_lists l JOIN invoices i ON i.id=l.invoice_id JOIN accounts c ON c.id=i.customer_account_id
           LEFT JOIN accounts pk ON pk.id=l.picker_id WHERE %s
           ORDER BY l.status IN ('packed','cancelled'), l.id DESC LIMIT %d""" % (" AND ".join(where), limit), args))


def pick_create(conn, actor, invoice_id):
    inv = one(conn.execute("SELECT id, code, status FROM invoices WHERE id=?", (invoice_id,)))
    if not inv:
        raise ApiError(404, "invoice_not_found", "Invoice not found")
    if inv["status"] in ("draft", "void"):
        raise ApiError(409, "invoice_not_ready", "Only an issued invoice can be picked")
    with tx(conn):
        if conn.execute("SELECT 1 FROM pick_lists WHERE invoice_id=? AND status<>'cancelled'", (invoice_id,)).fetchone():
            raise ApiError(409, "pick_list_exists", "This invoice already has a pick list")
        cur = conn.execute("INSERT INTO pick_lists(invoice_id,created_by,created_at) VALUES(?,?,?)", (invoice_id, actor["id"], now_iso()))
        pid = cur.lastrowid
        set_code(conn, "pick_lists", pid, "PK", 5)
        for it in rows(conn.execute("SELECT id, product_id, qty FROM invoice_items WHERE invoice_id=? ORDER BY id", (invoice_id,))):
            conn.execute("INSERT INTO pick_list_items(pick_list_id,invoice_item_id,product_id,qty) VALUES(?,?,?,?)",
                         (pid, it["id"], it["product_id"], it["qty"]))
        log_event(conn, actor["id"], "pick.create", "pick_list", pid, invoice=inv["code"])
    return pick_get(conn, pid)


def _editable(pl, actor):
    if pl["status"] not in ("open", "picking"):
        raise ApiError(409, "bad_status", "This pick list is %s" % pl["status"])
    if pl["picker_id"] and pl["picker_id"] != actor["id"] and actor["role"] != "admin":
        raise ApiError(409, "picking_by_other", "Another person is picking this list")


def _begin(conn, pl, actor):
    if pl["status"] == "open":
        conn.execute("UPDATE pick_lists SET status='picking', picker_id=?, started_at=? WHERE id=?", (actor["id"], now_iso(), pl["id"]))
    elif not pl["picker_id"]:
        conn.execute("UPDATE pick_lists SET picker_id=? WHERE id=?", (actor["id"], pl["id"]))


def pick_scan(conn, actor, pid, code, qty=1):
    pl = pick_get(conn, pid)
    _editable(pl, actor)
    qty = _int(qty, "Quantity", 1, 10**5)
    p = product_by_code(conn, code)
    item = next((i for i in pl["items"] if i["product_id"] == p["id"] and i["picked_qty"] < i["qty"]), None) \
        or next((i for i in pl["items"] if i["product_id"] == p["id"]), None)
    if not item:
        with tx(conn):
            _eid, ecode = _exc_insert(conn, actor["id"], "wrong_item", p["id"], None, pid, qty, "Scanned %s which is not on %s" % (p["sku"], pl["code"]))
        raise ApiError(409, "wrong_item", "%s is not on this pick list" % p["sku"], exception=ecode)
    if item["picked_qty"] + qty > item["qty"]:
        raise ApiError(409, "over_pick", "Only %d of %s are needed" % (item["qty"], p["sku"]), needed=item["qty"], picked=item["picked_qty"])
    with tx(conn):
        _begin(conn, pl, actor)
        conn.execute("UPDATE pick_list_items SET picked_qty=picked_qty+?, short_reason=NULL WHERE id=?", (qty, item["id"]))
    return pick_get(conn, pid)


def pick_set_item(conn, actor, pid, item_id, d):
    pl = pick_get(conn, pid)
    _editable(pl, actor)
    item = next((i for i in pl["items"] if i["id"] == item_id), None)
    if not item:
        raise ApiError(404, "pick_item_not_found", "Line not found")
    qty = _int(d.get("picked_qty"), "Picked quantity", 0, item["qty"])
    reason = (d.get("short_reason") or "").strip()[:200] or None
    with tx(conn):
        _begin(conn, pl, actor)
        conn.execute("UPDATE pick_list_items SET picked_qty=?, short_reason=? WHERE id=?", (qty, reason if qty < item["qty"] else None, item_id))
    return pick_get(conn, pid)


def pick_action(conn, actor, pid, action):
    pl = pick_get(conn, pid)
    if action == "start":
        _editable(pl, actor)
        with tx(conn):
            _begin(conn, pl, actor)
    elif action == "complete":
        if pl["status"] != "picking":
            raise ApiError(409, "bad_status", "Start picking first")
        _editable(pl, actor)
        short = [i for i in pl["items"] if i["picked_qty"] < i["qty"]]
        missing = [i["id"] for i in short if not (i["short_reason"] or "").strip()]
        if missing:
            raise ApiError(400, "short_reason_required", "Give a reason for every line that is short", items=missing)
        with tx(conn):
            for i in short:
                _exc_insert(conn, actor["id"], "short_pick", i["product_id"], None, pid, i["qty"] - i["picked_qty"],
                            "%s: %s" % (pl["code"], i["short_reason"]))
            conn.execute("UPDATE pick_lists SET status='picked', picked_at=? WHERE id=?", (now_iso(), pid))
            log_event(conn, actor["id"], "pick.complete", "pick_list", pid, short_lines=len(short))
    elif action == "pack":
        if pl["status"] != "picked":
            raise ApiError(409, "bad_status", "Only a picked list can be packed")
        with tx(conn):
            conn.execute("UPDATE pick_lists SET status='packed', packed_at=? WHERE id=?", (now_iso(), pid))
            log_event(conn, actor["id"], "pick.pack", "pick_list", pid)
    elif action == "cancel":
        if pl["status"] not in ("open", "picking"):
            raise ApiError(409, "bad_status", "This pick list is %s" % pl["status"])
        with tx(conn):
            conn.execute("UPDATE pick_lists SET status='cancelled' WHERE id=?", (pid,))
            log_event(conn, actor["id"], "pick.cancel", "pick_list", pid)
    else:
        raise ApiError(404, "unknown_action", "Unknown action")
    return pick_get(conn, pid)


# ---------------------------------------------------------------- stocktake
def st_get(conn, sid):
    s = one(conn.execute("SELECT t.*, w.name AS warehouse_name FROM stocktakes t JOIN warehouses w ON w.id=t.warehouse_id WHERE t.id=?", (sid,)))
    if not s:
        raise ApiError(404, "stocktake_not_found", "Stocktake not found")
    s["lines"] = rows(conn.execute(
        """SELECT l.*, p.sku, p.name, p.barcode, p.pick_location, p.cost_p,
                  CASE WHEN l.counted_qty IS NULL THEN NULL ELSE l.counted_qty-l.system_qty END AS variance
           FROM stocktake_lines l JOIN products p ON p.id=l.product_id WHERE l.stocktake_id=?
           ORDER BY p.pick_location IS NULL, p.pick_location, p.sku""", (sid,)))
    s["counted"] = sum(1 for l in s["lines"] if l["counted_qty"] is not None)
    s["variance_units"] = sum(l["variance"] or 0 for l in s["lines"])
    s["variance_value_p"] = sum((l["variance"] or 0) * (l["cost_p"] or 0) for l in s["lines"])
    s["variance_lines"] = sum(1 for l in s["lines"] if l["variance"])
    return s


def st_list(conn):
    return rows(conn.execute(
        """SELECT t.id, t.code, t.status, t.created_at, t.posted_at, w.name AS warehouse_name,
                  (SELECT COUNT(*) FROM stocktake_lines l WHERE l.stocktake_id=t.id) AS lines,
                  (SELECT COUNT(*) FROM stocktake_lines l WHERE l.stocktake_id=t.id AND l.counted_qty IS NOT NULL) AS counted
           FROM stocktakes t JOIN warehouses w ON w.id=t.warehouse_id ORDER BY t.id DESC LIMIT 100"""))


def st_create(conn, actor, d):
    wid = wh.resolve(conn, d.get("warehouse_id"), must_be_active=False)
    lines = wh.stock_of(conn, wid)
    if not lines:
        raise ApiError(409, "nothing_to_count", "This warehouse has no stock to count")
    with tx(conn):
        if conn.execute("SELECT 1 FROM stocktakes WHERE warehouse_id=? AND status='open'", (wid,)).fetchone():
            raise ApiError(409, "stocktake_open", "A stocktake is already open for this warehouse")
        cur = conn.execute("INSERT INTO stocktakes(warehouse_id,note,created_by,created_at) VALUES(?,?,?,?)",
                           (wid, (d.get("note") or "").strip()[:200] or None, actor["id"], now_iso()))
        sid = cur.lastrowid
        set_code(conn, "stocktakes", sid, "ST", 5)
        for l in lines:
            conn.execute("INSERT INTO stocktake_lines(stocktake_id,product_id,system_qty) VALUES(?,?,?)", (sid, l["product_id"], l["qty"]))
        log_event(conn, actor["id"], "stocktake.create", "stocktake", sid, lines=len(lines))
    return st_get(conn, sid)


def _open_take(conn, sid):
    s = st_get(conn, sid)
    if s["status"] != "open":
        raise ApiError(409, "stocktake_closed", "This stocktake is %s" % s["status"])
    return s


def st_count(conn, actor, sid, line_id=None, code=None, qty=None, add=False):
    s = _open_take(conn, sid)
    if line_id is None:
        p = product_by_code(conn, code)
        line = next((l for l in s["lines"] if l["product_id"] == p["id"]), None)
        if not line:
            raise ApiError(404, "not_in_count", "%s is not part of this stocktake" % p["sku"])
    else:
        line = next((l for l in s["lines"] if l["id"] == line_id), None)
        if not line:
            raise ApiError(404, "line_not_found", "Line not found")
    n = _int(qty, "Counted quantity", 0 if not add else 1, 10**7)
    new = (line["counted_qty"] or 0) + n if add else n
    with tx(conn):
        conn.execute("UPDATE stocktake_lines SET counted_qty=?, applied=0, apply_error=NULL WHERE id=? AND applied=0", (new, line["id"]))
    return st_get(conn, sid)


def st_post(conn, actor, sid):
    s = _open_take(conn, sid)
    errors = []
    for l in s["lines"]:
        if l["counted_qty"] is None or l["applied"]:
            continue
        delta = l["counted_qty"] - l["system_qty"]
        if delta == 0:
            conn.execute("UPDATE stocktake_lines SET applied=1 WHERE id=?", (l["id"],))
            continue
        try:
            inventory.adjust_stock(conn, actor, l["product_id"], delta, "Stocktake %s" % s["code"], warehouse_id=s["warehouse_id"])
            conn.execute("UPDATE stocktake_lines SET applied=1, apply_error=NULL WHERE id=?", (l["id"],))
        except ApiError as e:
            conn.execute("UPDATE stocktake_lines SET apply_error=? WHERE id=?", (e.code, l["id"]))
            errors.append({"line_id": l["id"], "sku": l["sku"], "error": e.code})
    if errors:
        raise ApiError(409, "stocktake_partial", "%d line(s) could not be applied" % len(errors), lines=errors)
    with tx(conn):
        conn.execute("UPDATE stocktakes SET status='posted', posted_at=? WHERE id=?", (now_iso(), sid))
        log_event(conn, actor["id"], "stocktake.post", "stocktake", sid, variance_lines=s["variance_lines"], variance_units=s["variance_units"])
    return st_get(conn, sid)


def st_cancel(conn, actor, sid):
    s = _open_take(conn, sid)
    if any(l["applied"] and (l["counted_qty"] or 0) != l["system_qty"] for l in s["lines"]):
        raise ApiError(409, "stocktake_partial_applied", "Some variances were already applied; post it again to finish")
    with tx(conn):
        conn.execute("UPDATE stocktakes SET status='cancelled' WHERE id=?", (sid,))
        log_event(conn, actor["id"], "stocktake.cancel", "stocktake", sid)
    return st_get(conn, sid)


# ---------------------------------------------------------------- replenishment and metrics
def replenishment(conn, days=30, cover_days=21):
    days = max(7, min(int(days or 30), 365))
    cover_days = max(1, min(int(cover_days or 21), 180))
    since = date_plus(-days)
    out, extra = [], {}
    for u in rows(conn.execute(
            """SELECT p.root_id, SUM(b.backordered*1.0/p.root_qty) AS backordered,
                      SUM(COALESCE((SELECT SUM(ii.qty) FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id
                                    WHERE ii.product_id=p.id AND i.status NOT IN ('void','draft') AND i.issue_date>=?),0)*1.0/p.root_qty) AS sold
               FROM products p JOIN inventory_balances b ON b.product_id=p.id WHERE p.root_id IS NOT NULL GROUP BY p.root_id""", (since,))):
        extra[u.pop("root_id")] = u
    for r in rows(conn.execute(
            """SELECT p.id, p.sku, p.name, p.sale_unit, p.cost_p, b.on_hand, b.reserved, b.min_level, b.backordered,
                      %s AS held,
                      COALESCE((SELECT SUM(ii.qty) FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id
                                WHERE ii.product_id=p.id AND i.status<>'void' AND i.status<>'draft' AND i.issue_date>=?),0) AS sold,
                      COALESCE((SELECT SUM(x.qty-x.qty_received) FROM purchase_order_items x JOIN purchase_orders o ON o.id=x.po_id
                                WHERE x.product_id=p.id AND o.status IN ('ordered','partial')),0) AS on_order
               FROM products p JOIN inventory_balances b ON b.product_id=p.id WHERE p.active=1 AND p.source_id IS NULL""" % inventory.HELD_SQL, (since,))):
        avail = r["on_hand"] - r["reserved"] - r["held"]
        for k, n in extra.get(r["id"], {}).items():         # pieces sold or waited for, counted in whole cartons
            r[k] += int(math.ceil(n))
        rate = r["sold"] / float(days)
        target = max(r["min_level"], int(math.ceil(rate * cover_days)))
        need = max(target + r["backordered"] - avail - r["on_order"], 0)
        if need <= 0 and avail > r["min_level"]:
            continue
        out.append({"product_id": r["id"], "sku": r["sku"], "name": r["name"], "sale_unit": r["sale_unit"], "available": avail,
                    "min_level": r["min_level"], "backordered": r["backordered"], "on_order": r["on_order"],
                    "sold": r["sold"], "per_day": round(rate, 2), "days_cover": round(avail / rate, 1) if rate > 0 else None,
                    "suggested": need, "est_cost_p": need * (r["cost_p"] or 0)})
    out.sort(key=lambda x: (x["days_cover"] is None, x["days_cover"] if x["days_cover"] is not None else 0, x["sku"]))
    return out


def replenishment_csv(conn, days=30, cover_days=21):
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["SKU", "Product", "Available", "Min level", "Back-ordered", "On order", "Sold", "Per day", "Days of cover", "Suggested order", "Estimated cost GBP"])
    for r in replenishment(conn, days, cover_days):
        w.writerow([r["sku"], r["name"], r["available"], r["min_level"], r["backordered"], r["on_order"], r["sold"], r["per_day"],
                    "" if r["days_cover"] is None else r["days_cover"], r["suggested"], "%.2f" % (r["est_cost_p"] / 100.0)])
    return buf.getvalue()


def metrics(conn, days=30):
    days = max(1, min(int(days or 30), 365))
    since = date_plus(-days)
    lists = rows(conn.execute(
        "SELECT id, started_at, picked_at FROM pick_lists WHERE picked_at IS NOT NULL AND substr(picked_at,1,10)>=? AND status<>'cancelled'", (since,)))
    ids = [l["id"] for l in lists]
    lines = exact = 0
    if ids:
        q = "SELECT COUNT(*) n, COALESCE(SUM(CASE WHEN picked_qty=qty THEN 1 ELSE 0 END),0) ok FROM pick_list_items WHERE pick_list_id IN (%s)" % ",".join("?" * len(ids))
        r = conn.execute(q, ids).fetchone()
        lines, exact = r["n"], r["ok"]
    minutes = sum(_mins(l["started_at"], l["picked_at"]) for l in lists)
    hours = minutes / 60.0
    rate = int(get_setting(conn, "warehouse_labour_rate_p", "0") or 0)
    exc = {r["kind"]: r["n"] for r in conn.execute(
        "SELECT kind, COUNT(*) n FROM wh_exceptions WHERE substr(created_at,1,10)>=? GROUP BY kind", (since,))}
    return {"days": days, "lists": len(lists), "lines": lines,
            "accuracy_pct": round(100.0 * exact / lines, 1) if lines else None,
            "avg_minutes": round(minutes / len(lists), 1) if lists else None,
            "lines_per_hour": round(lines / hours, 1) if hours > 0 else None,
            "labour_rate_p": rate, "cost_per_line_p": int(round(rate * hours / lines)) if lines and rate else None,
            "cost_per_list_p": int(round(rate * hours / len(lists))) if lists and rate else None,
            "exceptions": exc}


def unpicked_invoices(conn):
    return rows(conn.execute(
        """SELECT i.id, i.code, i.issue_date, i.total_p, a.name AS customer_name, a.business_name FROM invoices i
           JOIN accounts a ON a.id=i.customer_account_id
           WHERE i.status NOT IN ('draft','void')
             AND NOT EXISTS (SELECT 1 FROM pick_lists l WHERE l.invoice_id=i.id AND l.status<>'cancelled')
             AND NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.invoice_id=i.id AND d.status IN ('out','delivered'))
           ORDER BY i.id DESC LIMIT 100"""))


def summary(conn):
    c = lambda sql, *a: conn.execute(sql, a).fetchone()[0]
    return {"pick_open": c("SELECT COUNT(*) FROM pick_lists WHERE status='open'"),
            "pick_picking": c("SELECT COUNT(*) FROM pick_lists WHERE status='picking'"),
            "pick_to_pack": c("SELECT COUNT(*) FROM pick_lists WHERE status='picked'"),
            "exceptions_open": c("SELECT COUNT(*) FROM wh_exceptions WHERE status='open'"),
            "stocktakes_open": c("SELECT COUNT(*) FROM stocktakes WHERE status='open'"),
            "no_barcode": c("SELECT COUNT(*) FROM products WHERE active=1 AND barcode IS NULL"),
            "invoices_unpicked": c("""SELECT COUNT(*) FROM invoices i WHERE i.status NOT IN ('draft','void')
                                      AND NOT EXISTS (SELECT 1 FROM pick_lists l WHERE l.invoice_id=i.id AND l.status<>'cancelled')
                                      AND NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.invoice_id=i.id AND d.status='delivered')""")}
