"""Repacking and light production from a bill of materials: components are consumed (first expiry first), the finished
product is received as a new batch costed from the components. Stock only moves between products, so the ledger's
stock account is untouched; labour is recorded for margin reporting but is not added to the stock value."""
import csv
import io

import inventory
import warehouses as wh
from db import ApiError, admin_ids, date_plus, log_event, now_iso, one, rows, set_code, today, tx


def _int(v, label, lo=1, hi=10**7, required=True):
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


def _free(conn, pid):
    b = inventory.balance(conn, pid)
    return b["on_hand"] - b["reserved"] - inventory.held(conn, pid)


# ---------------------------------------------------------------- bills of materials
def bom_get(conn, bid):
    b = one(conn.execute(
        """SELECT m.*, p.sku AS output_sku, p.name AS output_name, p.sale_unit AS output_unit FROM boms m
           JOIN products p ON p.id=m.output_product_id WHERE m.id=?""", (bid,)))
    if not b:
        raise ApiError(404, "bom_not_found", "Recipe not found")
    b["items"] = rows(conn.execute(
        """SELECT i.id, i.product_id, i.qty, p.sku, p.name, p.sale_unit, COALESCE(p.cost_p,0) AS cost_p FROM bom_items i
           JOIN products p ON p.id=i.product_id WHERE i.bom_id=? ORDER BY i.id""", (bid,)))
    max_runs = None
    cost = 0
    for it in b["items"]:
        it["free"] = _free(conn, it["product_id"])
        possible = max(it["free"], 0) // it["qty"]
        max_runs = possible if max_runs is None else min(max_runs, possible)
        cost += it["qty"] * it["cost_p"]
    b["max_runs"] = max_runs or 0
    b["material_cost_p"] = cost
    b["unit_cost_p"] = int(round((cost) / float(b["output_qty"]))) if b["output_qty"] else 0
    return b


def bom_list(conn, include_inactive=False):
    ids = [r["id"] for r in conn.execute("SELECT id FROM boms %s ORDER BY active DESC, name" % ("" if include_inactive else "WHERE active=1"))]
    return [bom_get(conn, i) for i in ids]


def bom_save(conn, actor, d, bid=None):
    name = (d.get("name") or "").strip()
    if len(name) < 2:
        raise ApiError(400, "invalid_name", "Give the recipe a name")
    out = _int(d.get("output_product_id"), "Output product", 1)
    if not conn.execute("SELECT 1 FROM products WHERE id=?", (out,)).fetchone():
        raise ApiError(404, "product_not_found", "Output product not found")
    out_qty = _int(d.get("output_qty"), "Output quantity")
    labour = _int(d.get("labour_p", 0) or 0, "Labour", 0, 10**8, required=False) or 0
    shelf = _int(d.get("shelf_life_days"), "Shelf life", 1, 3650, required=False)
    items = d.get("items") or []
    if not items:
        raise ApiError(400, "no_items", "Add at least one component")
    seen, clean = set(), []
    for it in items:
        pid, q = _int(it.get("product_id"), "Component", 1), _int(it.get("qty"), "Component quantity")
        if pid == out:
            raise ApiError(400, "output_is_component", "The finished product cannot be its own component")
        if pid in seen:
            raise ApiError(400, "duplicate_component", "A component is listed twice")
        if not conn.execute("SELECT 1 FROM products WHERE id=?", (pid,)).fetchone():
            raise ApiError(404, "product_not_found", "Component not found")
        seen.add(pid)
        clean.append((pid, q))
    active = 0 if d.get("active") in (0, False, "0") else 1
    with tx(conn):
        if bid is None:
            cur = conn.execute("INSERT INTO boms(name,output_product_id,output_qty,labour_p,shelf_life_days,notes,active,created_at) VALUES(?,?,?,?,?,?,?,?)",
                               (name, out, out_qty, labour, shelf, (d.get("notes") or "").strip()[:300] or None, active, now_iso()))
            bid = cur.lastrowid
            set_code(conn, "boms", bid, "BM", 4)
        else:
            if not conn.execute("SELECT 1 FROM boms WHERE id=?", (bid,)).fetchone():
                raise ApiError(404, "bom_not_found", "Recipe not found")
            conn.execute("UPDATE boms SET name=?, output_product_id=?, output_qty=?, labour_p=?, shelf_life_days=?, notes=?, active=? WHERE id=?",
                         (name, out, out_qty, labour, shelf, (d.get("notes") or "").strip()[:300] or None, active, bid))
            conn.execute("DELETE FROM bom_items WHERE bom_id=?", (bid,))
        for pid, q in clean:
            conn.execute("INSERT INTO bom_items(bom_id,product_id,qty) VALUES(?,?,?)", (bid, pid, q))
        log_event(conn, actor["id"], "bom.save", "bom", bid, name=name)
    return bom_get(conn, bid)


# ---------------------------------------------------------------- production orders
def order_get(conn, oid):
    o = one(conn.execute(
        """SELECT o.*, m.code AS bom_code, m.name AS bom_name, m.output_product_id, m.output_qty AS per_run, m.labour_p AS bom_labour_p,
                  p.sku AS output_sku, p.name AS output_name, w.name AS warehouse_name, a.name AS created_name, c.name AS completed_name
           FROM production_orders o JOIN boms m ON m.id=o.bom_id JOIN products p ON p.id=m.output_product_id
           LEFT JOIN warehouses w ON w.id=o.warehouse_id LEFT JOIN accounts a ON a.id=o.created_by LEFT JOIN accounts c ON c.id=o.completed_by
           WHERE o.id=?""", (oid,)))
    if not o:
        raise ApiError(404, "order_not_found", "Production order not found")
    o["requirements"] = [dict(i, needed=i["qty"] * o["runs"], free=_free(conn, i["product_id"]),
                              short=max(i["qty"] * o["runs"] - _free(conn, i["product_id"]), 0))
                         for i in rows(conn.execute("SELECT i.product_id, i.qty, p.sku, p.name FROM bom_items i JOIN products p ON p.id=i.product_id WHERE i.bom_id=? ORDER BY i.id", (o["bom_id"],)))]
    o["can_complete"] = o["status"] == "planned" and not any(r["short"] for r in o["requirements"])
    if o["status"] == "planned":
        o["expected_qty"] = o["expected_qty"] or o["per_run"] * o["runs"]
    return o


def order_list(conn, status=None):
    where, args = ["1=1"], []
    if status:
        where.append("o.status=?"); args.append(status)
    return rows(conn.execute(
        """SELECT o.id, o.code, o.status, o.runs, o.planned_date, o.completed_at, o.output_qty, o.expected_qty, o.unit_cost_p, o.material_cost_p,
                  m.name AS bom_name, m.output_qty AS per_run, p.sku AS output_sku, p.name AS output_name
           FROM production_orders o JOIN boms m ON m.id=o.bom_id JOIN products p ON p.id=m.output_product_id
           WHERE %s ORDER BY o.status='planned' DESC, o.id DESC LIMIT 200""" % " AND ".join(where), args))


def order_create(conn, actor, d):
    bom = one(conn.execute("SELECT * FROM boms WHERE id=?", (_int(d.get("bom_id"), "Recipe", 1),)))
    if not bom or not bom["active"]:
        raise ApiError(404, "bom_not_found", "Recipe not found or inactive")
    runs = _int(d.get("runs"), "Runs", 1, 10000)
    wid = wh.resolve(conn, d.get("warehouse_id"))
    planned = d.get("planned_date") or None
    if planned and (len(planned) != 10 or planned[4] != "-"):
        raise ApiError(400, "invalid_date", "Date must be YYYY-MM-DD")
    with tx(conn):
        cur = conn.execute("INSERT INTO production_orders(bom_id,runs,warehouse_id,planned_date,note,created_by,created_at,expected_qty) VALUES(?,?,?,?,?,?,?,?)",
                           (bom["id"], runs, wid, planned, (d.get("note") or "").strip()[:300] or None, actor["id"], now_iso(), bom["output_qty"] * runs))
        oid = cur.lastrowid
        set_code(conn, "production_orders", oid, "PR", 5)
        log_event(conn, actor["id"], "production.create", "production_order", oid, bom=bom["id"], runs=runs)
    return order_get(conn, oid)


def order_cancel(conn, actor, oid):
    o = order_get(conn, oid)
    if o["status"] != "planned":
        raise ApiError(409, "bad_status", "Only a planned order can be cancelled")
    with tx(conn):
        conn.execute("UPDATE production_orders SET status='cancelled' WHERE id=?", (oid,))
        log_event(conn, actor["id"], "production.cancel", "production_order", oid)
    return order_get(conn, oid)


def order_complete(conn, actor, oid, d):
    o = order_get(conn, oid)
    if o["status"] != "planned":
        raise ApiError(409, "bad_status", "This order is %s" % o["status"])
    produced = _int(d.get("output_qty") if d.get("output_qty") not in (None, "") else o["expected_qty"], "Quantity produced", 1)
    if produced > o["expected_qty"] * 2:
        raise ApiError(400, "invalid_qty", "Quantity produced looks wrong")
    labour = _int(d.get("labour_p") if d.get("labour_p") not in (None, "") else o["bom_labour_p"] * o["runs"], "Labour", 0, 10**9, required=False) or 0
    expiry = (d.get("expiry_date") or "").strip() or None
    if expiry:
        inventory.parse_date(expiry)
    wid = o["warehouse_id"] or wh.default_id(conn)
    comp = rows(conn.execute("SELECT product_id, qty FROM bom_items WHERE bom_id=?", (o["bom_id"],)))
    with tx(conn):
        total, earliest = 0, None
        for c in comp:
            need = c["qty"] * o["runs"]
            bal = inventory.balance(conn, c["product_id"])
            if bal["on_hand"] - bal["reserved"] - inventory.held(conn, c["product_id"]) < need:
                raise ApiError(409, "insufficient_components", "Not enough stock of a component", product_id=c["product_id"], needed=need)
            wh.sync(conn, c["product_id"])
            have = conn.execute("SELECT COALESCE(qty,0) FROM warehouse_stock WHERE warehouse_id=? AND product_id=?", (wid, c["product_id"])).fetchone()
            if (have[0] if have else 0) < need:
                raise ApiError(409, "insufficient_components", "This warehouse does not hold enough of a component", product_id=c["product_id"], needed=need)
            picks = inventory.consume_stock(conn, c["product_id"], need, None, wid)
            conn.execute("UPDATE inventory_balances SET on_hand=on_hand-? WHERE product_id=?", (need, c["product_id"]))
            inventory.move(conn, c["product_id"], "production_out", -need, 0, "production", oid, o["code"], actor["id"])
            for bid, q, cost, _w in picks:
                total += q * (cost or 0)
                if bid:
                    e = conn.execute("SELECT expiry_date FROM stock_batches WHERE id=?", (bid,)).fetchone()[0]
                    if e and (earliest is None or e < earliest):
                        earliest = e
        if not expiry:
            shelf = conn.execute("SELECT shelf_life_days FROM boms WHERE id=?", (o["bom_id"],)).fetchone()[0]
            expiry = date_plus(shelf) if shelf else earliest
        unit = int(round(total / float(produced)))
        pid = o["output_product_id"]
        bal = inventory.balance(conn, pid)
        wh.sync(conn, pid)
        bcur = conn.execute(
            """INSERT INTO stock_batches(product_id,receipt_id,batch_no,expiry_date,qty_received,qty_remaining,unit_cost_p,received_at,warehouse_id)
               VALUES(?,?,?,?,?,?,?,?,?)""", (pid, None, o["code"], expiry, produced, produced, unit, now_iso(), wid))
        old = conn.execute("SELECT cost_p FROM products WHERE id=?", (pid,)).fetchone()["cost_p"]
        if old is not None and bal["on_hand"] > 0:
            new = (bal["on_hand"] * old + produced * unit + (bal["on_hand"] + produced) // 2) // (bal["on_hand"] + produced)
        else:
            new = unit
        conn.execute("UPDATE products SET cost_p=? WHERE id=?", (new, pid))
        conn.execute("UPDATE inventory_balances SET on_hand=on_hand+? WHERE product_id=?", (produced, pid))
        wh.add(conn, wid, pid, produced)
        inventory.move(conn, pid, "production_in", produced, 0, "production", oid, o["code"], actor["id"])
        conn.execute("""UPDATE production_orders SET status='done', completed_by=?, completed_at=?, output_batch_id=?, output_qty=?, material_cost_p=?,
                        labour_p=?, unit_cost_p=? WHERE id=?""", (actor["id"], now_iso(), bcur.lastrowid, produced, total, labour, unit, oid))
        inventory.allocate_backorders(conn, pid)
        log_event(conn, actor["id"], "production.complete", "production_order", oid, produced=produced, material_cost_p=total)
    return order_get(conn, oid)


def report(conn, days=30):
    days = max(1, min(int(days or 30), 365))
    since = date_plus(-days)
    r = one(conn.execute(
        """SELECT COUNT(*) AS orders, COALESCE(SUM(expected_qty),0) AS expected, COALESCE(SUM(output_qty),0) AS produced,
                  COALESCE(SUM(material_cost_p),0) AS material_p, COALESCE(SUM(labour_p),0) AS labour_p
           FROM production_orders WHERE status='done' AND substr(completed_at,1,10)>=?""", (since,)))
    r["yield_pct"] = round(100.0 * r["produced"] / r["expected"], 1) if r["expected"] else None
    r["cost_per_unit_p"] = int(round((r["material_p"] + r["labour_p"]) / float(r["produced"]))) if r["produced"] else None
    r["days"] = days
    r["planned"] = conn.execute("SELECT COUNT(*) FROM production_orders WHERE status='planned'").fetchone()[0]
    return r


def orders_csv(conn):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Code", "Recipe", "Product", "Runs", "Status", "Expected", "Produced", "Material GBP", "Labour GBP", "Unit cost GBP", "Completed"])
    for r in rows(conn.execute(
            """SELECT o.code, m.name AS recipe, p.name AS product, o.runs, o.status, o.expected_qty, o.output_qty, o.material_cost_p, o.labour_p, o.unit_cost_p, o.completed_at
               FROM production_orders o JOIN boms m ON m.id=o.bom_id JOIN products p ON p.id=m.output_product_id ORDER BY o.id""")):
        money = lambda v: "" if v is None else "%.2f" % (v / 100.0)
        w.writerow([r["code"], r["recipe"], r["product"], r["runs"], r["status"], r["expected_qty"], r["output_qty"] or "", money(r["material_cost_p"]), money(r["labour_p"]), money(r["unit_cost_p"]), r["completed_at"] or ""])
    return buf.getvalue()
