"""Suppliers, purchase orders, partial receipts into a warehouse, supplier bills, payments and payables ageing."""
import events
import accounting  # noqa: F401  (registers the ledger handlers)
import datetime as dt

import inventory
import warehouses as wh
from db import (ApiError, whole, admin_ids, date_plus, get_setting, log_event, notify_many, now_iso, one, rows, set_code,
                today, tx)

METHODS = ("bank_transfer", "cash", "card", "cheque", "other")


def _vat_on(conn):
    return get_setting(conn, "vat_registered", "1") == "1"


def _int(v, what, lo=0):
    try:
        n = whole(v)
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_number", "%s must be a whole number" % what)
    if n < lo:
        raise ApiError(400, "invalid_number", "%s is out of range" % what)
    return n


def _date(v, what):
    if v in (None, ""):
        return None
    try:
        dt.datetime.strptime(v, "%Y-%m-%d")
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_date", "%s must be YYYY-MM-DD" % what)
    return v


# ------------------------------------------------------------------ suppliers
def product_picker(conn):
    return rows(conn.execute("SELECT id, sku, name, sale_unit, cost_p, vat_rate FROM products WHERE active=1 ORDER BY sku"))


def list_suppliers(conn, include_inactive=False):
    return rows(conn.execute(
        """SELECT s.*, COALESCE((SELECT SUM(total_p-paid_p) FROM supplier_bills b WHERE b.supplier_id=s.id AND b.status IN ('open','part_paid')),0) AS owed_p,
                  (SELECT COUNT(*) FROM purchase_orders p WHERE p.supplier_id=s.id AND p.status IN ('ordered','partial')) AS open_orders
           FROM suppliers s WHERE (? OR s.active=1) ORDER BY s.name""", (1 if include_inactive else 0,)))


def save_supplier(conn, actor, data, sid=None):
    if sid is not None:
        cur = conn.execute("SELECT * FROM suppliers WHERE id=?", (sid,)).fetchone()
        if not cur:
            raise ApiError(404, "supplier_not_found", "Supplier not found")
        data = dict({k: cur[k] for k in cur.keys()}, **data)
    name = (data.get("name") or "").strip()
    if not name:
        raise ApiError(400, "name_required", "Name is required")
    terms = _int(data.get("payment_terms_days", 30), "Payment terms")
    if terms > 365:
        raise ApiError(400, "invalid_number", "Payment terms are out of range")
    email = (data.get("email") or "").strip() or None
    if email and "@" not in email:
        raise ApiError(400, "invalid_email", "Invalid email address")
    vals = [name] + [(data.get(k) or None) for k in ("contact_name", "phone", "address", "city", "postcode", "vat_number", "notes")] + \
           [email, terms, (data.get("country") or "GB").strip().upper()[:2]]
    with tx(conn):
        if sid is None:
            c = conn.execute("""INSERT INTO suppliers(name,contact_name,phone,address,city,postcode,vat_number,notes,email,payment_terms_days,
                                country,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", vals + [now_iso()])
            sid = c.lastrowid
            set_code(conn, "suppliers", sid, "SU", 4)
        else:
            conn.execute("""UPDATE suppliers SET name=?,contact_name=?,phone=?,address=?,city=?,postcode=?,vat_number=?,notes=?,email=?,
                            payment_terms_days=?,country=?,active=? WHERE id=?""", vals + [1 if data.get("active", 1) else 0, sid])
        log_event(conn, actor["id"], "supplier.save", "supplier", sid)
    return one(conn.execute("SELECT * FROM suppliers WHERE id=?", (sid,)))


# ------------------------------------------------------------------ purchase orders
def _po_totals(conn, po_id):
    on = _vat_on(conn)
    net = vat = 0
    for i in conn.execute("SELECT * FROM purchase_order_items WHERE po_id=?", (po_id,)):
        n = i["qty"] * i["unit_cost_p"]
        net += n
        vat += (n * i["vat_rate"] + 50) // 100 if on and i["vat_rate"] else 0
    return net, vat


def get_po(conn, pid):
    po = one(conn.execute(
        """SELECT p.*, s.name AS supplier_name, w.name AS warehouse_name, a.name AS by_name FROM purchase_orders p
           JOIN suppliers s ON s.id=p.supplier_id JOIN warehouses w ON w.id=p.warehouse_id LEFT JOIN accounts a ON a.id=p.created_by_id
           WHERE p.id=?""", (pid,)))
    if not po:
        raise ApiError(404, "po_not_found", "Purchase order not found")
    po["items"] = rows(conn.execute(
        """SELECT i.*, pr.sku, pr.name, pr.sale_unit FROM purchase_order_items i JOIN products pr ON pr.id=i.product_id
           WHERE i.po_id=? ORDER BY i.id""", (pid,)))
    po["net_p"], po["vat_p"] = _po_totals(conn, pid)
    po["total_p"] = po["net_p"] + po["vat_p"]
    po["received_value_p"] = sum(i["qty_received"] * i["unit_cost_p"] for i in po["items"])
    po["bills"] = rows(conn.execute("SELECT id, code, total_p, paid_p, status FROM supplier_bills WHERE po_id=? AND status<>'void'", (pid,)))
    return po


def list_pos(conn, status=None, supplier_id=None):
    where, args = "1=1", []
    if status:
        where += " AND p.status=?"
        args.append(status)
    if supplier_id:
        where += " AND p.supplier_id=?"
        args.append(int(supplier_id))
    out = rows(conn.execute(
        """SELECT p.*, s.name AS supplier_name, w.name AS warehouse_name,
                  (SELECT COALESCE(SUM(qty),0) FROM purchase_order_items i WHERE i.po_id=p.id) AS units,
                  (SELECT COALESCE(SUM(qty_received),0) FROM purchase_order_items i WHERE i.po_id=p.id) AS units_received,
                  (SELECT COALESCE(SUM(qty*unit_cost_p),0) FROM purchase_order_items i WHERE i.po_id=p.id) AS net_p
           FROM purchase_orders p JOIN suppliers s ON s.id=p.supplier_id JOIN warehouses w ON w.id=p.warehouse_id
           WHERE %s ORDER BY p.id DESC LIMIT 300""" % where, args))
    return out


def _lines(conn, items):
    out = []
    for it in items or []:
        try:
            pid = int(it["product_id"])
        except (KeyError, TypeError, ValueError):
            raise ApiError(400, "invalid_item", "Each line needs a product and quantity")
        pr = conn.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
        if not pr:
            raise ApiError(404, "product_not_found", "Unknown product")
        qty = _int(it.get("qty"), "Quantity", 1)
        cost = it.get("unit_cost_p")
        cost = pr["cost_p"] if cost in (None, "") else _int(cost, "Unit cost")
        if cost is None:
            raise ApiError(400, "cost_required", "Enter a unit cost for %s" % pr["name"], product_id=pid)
        vr = pr["vat_rate"] if it.get("vat_rate") in (None, "") else _int(it["vat_rate"], "VAT rate")
        out.append((pid, qty, cost, vr))
    if not out:
        raise ApiError(400, "no_items", "Add at least one line")
    return out


def save_po(conn, actor, data, pid=None):
    sup = conn.execute("SELECT * FROM suppliers WHERE id=?", (data.get("supplier_id"),)).fetchone() if data.get("supplier_id") else None
    if pid is not None:
        cur = conn.execute("SELECT * FROM purchase_orders WHERE id=?", (pid,)).fetchone()
        if not cur:
            raise ApiError(404, "po_not_found", "Purchase order not found")
        if cur["status"] != "draft":
            raise ApiError(409, "po_locked", "Only a draft order can be edited")
        sup = sup or conn.execute("SELECT * FROM suppliers WHERE id=?", (cur["supplier_id"],)).fetchone()
    if not sup or not sup["active"]:
        raise ApiError(400, "supplier_required", "Choose an active supplier")
    wid = wh.resolve(conn, data.get("warehouse_id"))
    lines = _lines(conn, data.get("items"))
    exp = _date(data.get("expected_date"), "Expected date")
    with tx(conn):
        if pid is None:
            c = conn.execute("""INSERT INTO purchase_orders(supplier_id,warehouse_id,order_date,expected_date,supplier_ref,note,created_by_id,created_at)
                                VALUES(?,?,?,?,?,?,?,?)""", (sup["id"], wid, today(), exp, data.get("supplier_ref") or None,
                                                              data.get("note") or None, actor["id"], now_iso()))
            pid = c.lastrowid
            set_code(conn, "purchase_orders", pid, "PO")
        else:
            conn.execute("UPDATE purchase_orders SET supplier_id=?,warehouse_id=?,expected_date=?,supplier_ref=?,note=? WHERE id=?",
                         (sup["id"], wid, exp, data.get("supplier_ref") or None, data.get("note") or None, pid))
            conn.execute("DELETE FROM purchase_order_items WHERE po_id=?", (pid,))
        for l in lines:
            conn.execute("INSERT INTO purchase_order_items(po_id,product_id,qty,unit_cost_p,vat_rate) VALUES(?,?,?,?,?)", (pid, *l))
        log_event(conn, actor["id"], "po.save", "purchase_order", pid)
    return get_po(conn, pid)


def set_po_status(conn, actor, pid, action):
    po = one(conn.execute("SELECT * FROM purchase_orders WHERE id=?", (pid,)))
    if not po:
        raise ApiError(404, "po_not_found", "Purchase order not found")
    with tx(conn):
        if action == "send":
            if po["status"] != "draft":
                raise ApiError(409, "po_locked", "Only a draft order can be sent")
            conn.execute("UPDATE purchase_orders SET status='ordered', ordered_at=? WHERE id=?", (now_iso(), pid))
            notify_many(conn, [a["id"] for a in conn.execute("SELECT id FROM accounts WHERE role='warehouse' AND status='active'")]
                        + admin_ids(conn), "po_ordered", {"code": po["code"]}, "#/purchasing/orders/%d" % pid)
        elif action == "cancel":
            if po["status"] not in ("draft", "ordered"):
                raise ApiError(409, "po_locked", "Goods were already received; this order cannot be cancelled")
            conn.execute("UPDATE purchase_orders SET status='cancelled' WHERE id=?", (pid,))
        elif action == "close":                       # supplier will not deliver the rest
            if po["status"] != "partial":
                raise ApiError(409, "po_locked", "Only a partly received order can be closed")
            conn.execute("UPDATE purchase_orders SET status='received' WHERE id=?", (pid,))
        else:
            raise ApiError(400, "invalid_action", "Unknown action")
        log_event(conn, actor["id"], "po." + action, "purchase_order", pid)
    return get_po(conn, pid)


def receive_po(conn, actor, pid, lines, note=None):
    """lines: [{item_id, qty, batch_no, expiry_date}]. Posts a stock receipt (one batch per line) into the order's warehouse."""
    po = one(conn.execute("SELECT * FROM purchase_orders WHERE id=?", (pid,)))
    if not po:
        raise ApiError(404, "po_not_found", "Purchase order not found")
    if po["status"] not in ("ordered", "partial"):
        raise ApiError(409, "po_not_receivable", "This order is not waiting for goods")
    prepared = []
    with tx(conn):
        for ln in lines or []:
            item = conn.execute("SELECT * FROM purchase_order_items WHERE id=? AND po_id=?", (ln.get("item_id"), pid)).fetchone()
            if not item:
                raise ApiError(404, "item_not_found", "Line not found on this order")
            qty = _int(ln.get("qty"), "Quantity", 0)
            if qty == 0:
                continue
            if qty > item["qty"] - item["qty_received"]:
                raise ApiError(409, "over_receipt", "More than was ordered", item_id=item["id"], outstanding=item["qty"] - item["qty_received"])
            prepared.append((item, inventory._norm_line({"product_id": item["product_id"], "qty": qty, "unit_cost_p": item["unit_cost_p"],
                                                          "batch_no": ln.get("batch_no"), "expiry_date": ln.get("expiry_date")})))
        if not prepared:
            raise ApiError(400, "no_items", "Enter a received quantity on at least one line")
        res = inventory.post_receipt(conn, actor, [p[1] for p in prepared], supplier_ref=po["code"], note=note,
                                     warehouse_id=po["warehouse_id"], po_id=pid)
        for item, norm in prepared:
            conn.execute("UPDATE purchase_order_items SET qty_received=qty_received+? WHERE id=?", (norm["qty"], item["id"]))
        done = conn.execute("SELECT COUNT(*) FROM purchase_order_items WHERE po_id=? AND qty_received<qty", (pid,)).fetchone()[0] == 0
        conn.execute("UPDATE purchase_orders SET status=? WHERE id=?", ("received" if done else "partial", pid))
        notify_many(conn, [a["id"] for a in conn.execute("SELECT id FROM accounts WHERE role='accountant' AND status='active'")] + admin_ids(conn),
                    "po_received", {"code": po["code"], "complete": done}, "#/purchasing/orders/%d" % pid)
        log_event(conn, actor["id"], "po.receive", "purchase_order", pid, receipt=res["code"], complete=done)
    return {"receipt": res, "po": get_po(conn, pid)}


# ------------------------------------------------------------------ bills and payments
def _bill_status(total, paid, void=False):
    if void:
        return "void"
    return "paid" if paid >= total else "part_paid" if paid > 0 else "open"


def create_bill(conn, actor, data):
    sup = conn.execute("SELECT * FROM suppliers WHERE id=?", (data.get("supplier_id"),)).fetchone() if data.get("supplier_id") else None
    po = None
    if data.get("po_id"):
        po = conn.execute("SELECT * FROM purchase_orders WHERE id=?", (data["po_id"],)).fetchone()
        if not po:
            raise ApiError(404, "po_not_found", "Purchase order not found")
        sup = sup or conn.execute("SELECT * FROM suppliers WHERE id=?", (po["supplier_id"],)).fetchone()
    if not sup:
        raise ApiError(400, "supplier_required", "Choose a supplier")
    if po and po["supplier_id"] != sup["id"]:
        raise ApiError(400, "supplier_mismatch", "The order belongs to a different supplier")
    if data.get("net_p") in (None, "") and po:                      # bill what was actually received
        net = vat = 0
        on = _vat_on(conn)
        for i in conn.execute("SELECT * FROM purchase_order_items WHERE po_id=?", (po["id"],)):
            n = i["qty_received"] * i["unit_cost_p"]
            net += n
            vat += (n * i["vat_rate"] + 50) // 100 if on and i["vat_rate"] else 0
        if net == 0:
            raise ApiError(409, "nothing_received", "Nothing has been received on this order yet")
    else:
        net = _int(data.get("net_p"), "Net amount")
        vat = _int(data.get("vat_p") or 0, "VAT")
    if net + vat <= 0:
        raise ApiError(400, "invalid_amount", "The bill total must be more than zero")
    bdate = _date(data.get("bill_date"), "Bill date") or today()
    due = _date(data.get("due_date"), "Due date") or (dt.datetime.strptime(bdate, "%Y-%m-%d") + dt.timedelta(days=sup["payment_terms_days"])).strftime("%Y-%m-%d")
    inv_no = (data.get("supplier_invoice_no") or "").strip() or None
    if inv_no and conn.execute("SELECT 1 FROM supplier_bills WHERE supplier_id=? AND supplier_invoice_no=? AND status<>'void'", (sup["id"], inv_no)).fetchone():
        raise ApiError(409, "duplicate_bill", "This supplier invoice number is already recorded")
    exp_acct = str(data.get("expense_account") or "").strip() or None
    if exp_acct:
        r = conn.execute("SELECT type FROM ledger_accounts WHERE code=? AND active=1", (exp_acct,)).fetchone()
        if not r or r[0] not in ("expense", "asset"):
            raise ApiError(400, "invalid_account", "Pick an expense account")
    with tx(conn):
        c = conn.execute("""INSERT INTO supplier_bills(supplier_id,po_id,container_id,supplier_invoice_no,bill_date,due_date,net_p,vat_p,total_p,note,
                            created_by_id,created_at,expense_account) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (sup["id"], po["id"] if po else None, data.get("container_id") or None, inv_no, bdate, due, net, vat, net + vat,
                          data.get("note") or None, actor["id"], now_iso(), exp_acct))
        bid = c.lastrowid
        set_code(conn, "supplier_bills", bid, "SB")
        log_event(conn, actor["id"], "bill.create", "supplier_bill", bid, total_p=net + vat)
        events.emit("bill_created", conn, bid)
    return get_bill(conn, bid)


def get_bill(conn, bid):
    b = one(conn.execute("""SELECT b.*, s.name AS supplier_name, p.code AS po_code FROM supplier_bills b JOIN suppliers s ON s.id=b.supplier_id
                            LEFT JOIN purchase_orders p ON p.id=b.po_id WHERE b.id=?""", (bid,)))
    if not b:
        raise ApiError(404, "bill_not_found", "Bill not found")
    b["due_left_p"] = 0 if b["status"] == "void" else b["total_p"] - b["paid_p"]
    b["overdue"] = b["due_left_p"] > 0 and b["due_date"] < today()
    b["payments"] = rows(conn.execute("SELECT * FROM supplier_payments WHERE bill_id=? ORDER BY id", (bid,)))
    return b


def list_bills(conn, status=None, supplier_id=None):
    where, args = "1=1", []
    if status == "unpaid":
        where += " AND b.status IN ('open','part_paid')"
    elif status:
        where += " AND b.status=?"
        args.append(status)
    if supplier_id:
        where += " AND b.supplier_id=?"
        args.append(int(supplier_id))
    out = rows(conn.execute("""SELECT b.*, s.name AS supplier_name FROM supplier_bills b JOIN suppliers s ON s.id=b.supplier_id
                               WHERE %s ORDER BY b.due_date, b.id DESC LIMIT 500""" % where, args))
    for b in out:
        b["due_left_p"] = 0 if b["status"] == "void" else b["total_p"] - b["paid_p"]
        b["overdue"] = b["due_left_p"] > 0 and b["due_date"] < today()
    return out


def pay_bill(conn, actor, bid, amount_p, method, reference=None, paid_at=None):
    amount = _int(amount_p, "Amount", 1)
    if method not in METHODS:
        raise ApiError(400, "invalid_method", "Invalid payment method")
    with tx(conn):
        b = conn.execute("SELECT * FROM supplier_bills WHERE id=?", (bid,)).fetchone()
        if not b:
            raise ApiError(404, "bill_not_found", "Bill not found")
        if b["status"] == "void":
            raise ApiError(409, "bill_void", "This bill is void")
        if amount > b["total_p"] - b["paid_p"]:
            raise ApiError(409, "overpayment", "Payment is more than the balance", balance_p=b["total_p"] - b["paid_p"])
        c = conn.execute("""INSERT INTO supplier_payments(supplier_id,bill_id,amount_p,method,reference,paid_at,by_account_id,created_at)
                            VALUES(?,?,?,?,?,?,?,?)""", (b["supplier_id"], bid, amount, method, reference or None,
                                                         _date(paid_at, "Payment date") or today(), actor["id"], now_iso()))
        set_code(conn, "supplier_payments", c.lastrowid, "SP")
        paid = b["paid_p"] + amount
        conn.execute("UPDATE supplier_bills SET paid_p=?, status=? WHERE id=?", (paid, _bill_status(b["total_p"], paid), bid))
        log_event(conn, actor["id"], "bill.pay", "supplier_bill", bid, amount_p=amount, method=method)
        events.emit("supplier_payment", conn, c.lastrowid)
    return get_bill(conn, bid)


def void_bill(conn, actor, bid):
    with tx(conn):
        b = conn.execute("SELECT * FROM supplier_bills WHERE id=?", (bid,)).fetchone()
        if not b:
            raise ApiError(404, "bill_not_found", "Bill not found")
        if b["paid_p"] > 0:
            raise ApiError(409, "bill_has_payments", "A bill with payments cannot be voided")
        if b["status"] == "void":
            return get_bill(conn, bid)
        conn.execute("UPDATE supplier_bills SET status='void' WHERE id=?", (bid,))
        log_event(conn, actor["id"], "bill.void", "supplier_bill", bid)
        events.emit("bill_voided", conn, bid)
    return get_bill(conn, bid)


# ------------------------------------------------------------------ ageing & statements
BUCKETS = ("current", "d1_30", "d31_60", "d61_90", "d90_plus")


def _bucket(days_over):
    return "current" if days_over <= 0 else "d1_30" if days_over <= 30 else "d31_60" if days_over <= 60 else "d61_90" if days_over <= 90 else "d90_plus"


def payables_ageing(conn):
    day = dt.datetime.strptime(today(), "%Y-%m-%d")
    per, totals = {}, dict.fromkeys(BUCKETS, 0)
    for b in conn.execute("""SELECT b.*, s.name AS supplier_name FROM supplier_bills b JOIN suppliers s ON s.id=b.supplier_id
                             WHERE b.status IN ('open','part_paid')"""):
        left = b["total_p"] - b["paid_p"]
        over = (day - dt.datetime.strptime(b["due_date"], "%Y-%m-%d")).days
        k = _bucket(over)
        row = per.setdefault(b["supplier_id"], dict(supplier_id=b["supplier_id"], supplier_name=b["supplier_name"], total_p=0, **dict.fromkeys(BUCKETS, 0)))
        row[k] += left
        row["total_p"] += left
        totals[k] += left
    return {"suppliers": sorted(per.values(), key=lambda r: -r["total_p"]), "totals": dict(totals, total_p=sum(totals.values()))}


def supplier_statement(conn, sid):
    s = conn.execute("SELECT * FROM suppliers WHERE id=?", (sid,)).fetchone()
    if not s:
        raise ApiError(404, "supplier_not_found", "Supplier not found")
    ev = []
    for b in conn.execute("SELECT * FROM supplier_bills WHERE supplier_id=? AND status<>'void'", (sid,)):
        ev.append((b["bill_date"], b["id"], "bill", b["code"], b["supplier_invoice_no"], b["total_p"]))
    for p in conn.execute("SELECT * FROM supplier_payments WHERE supplier_id=?", (sid,)):
        ev.append((p["paid_at"], p["id"], "payment", p["code"], p["reference"], -p["amount_p"]))
    ev.sort(key=lambda e: (e[0], 0 if e[2] == "bill" else 1, e[1]))
    run, lines = 0, []
    for d, _i, kind, code, ref, amt in ev:
        run += amt
        lines.append({"date": d, "kind": kind, "code": code, "reference": ref, "amount_p": amt, "balance_p": run})
    return {"supplier": dict(s), "lines": lines, "balance_p": run}


def summary(conn):
    r = one(conn.execute("""SELECT COUNT(*) n, COALESCE(SUM(total_p-paid_p),0) owed,
                   COALESCE(SUM(CASE WHEN due_date<? THEN total_p-paid_p ELSE 0 END),0) overdue,
                   COALESCE(SUM(CASE WHEN due_date BETWEEN ? AND ? THEN total_p-paid_p ELSE 0 END),0) due_week
            FROM supplier_bills WHERE status IN ('open','part_paid')""", (today(), today(), date_plus(7))))
    return {"open_bills": r["n"], "owed_p": r["owed"], "overdue_p": r["overdue"], "due_week_p": r["due_week"]}
