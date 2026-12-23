"""Cash-and-carry point of sale. A sale goes through the normal order -> invoice -> payment path, so stock, VAT, the ledger
and receipts behave exactly as for any invoice; the till adds shifts (opening float, expected cash, counted cash, variance)."""
import secrets

import auth
import billing
import inventory
import orders
import warehouse_ops
from catalog import active_rules, effective_price
from db import ApiError, whole, admin_ids, log_event, notify_many, now_iso, one, rows, set_code, today, tx

WALKIN_EMAIL = "walkin@pos.test"          # .test addresses are never emailed
METHODS = ("cash", "card", "other")


def walkin_id(conn):
    r = conn.execute("SELECT id FROM accounts WHERE email=?", (WALKIN_EMAIL,)).fetchone()
    if r:
        return r[0]
    with tx(conn):
        cur = conn.execute(
            """INSERT INTO accounts(role,status,name,business_name,email,password_hash,notify_email,created_at,approved_at)
               VALUES('customer','active','Walk-in customer','Cash & carry',?,?,0,?,?)""",
            (WALKIN_EMAIL, auth.hash_password(secrets.token_urlsafe(24)), now_iso(), now_iso()))
        set_code(conn, "accounts", cur.lastrowid, "CU", 4)
        return cur.lastrowid


def _int(v, label, lo=0, hi=10**9):
    try:
        n = whole(v)
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_amount", "%s must be a whole number of pence" % label)
    if not lo <= n <= hi:
        raise ApiError(400, "invalid_amount", "%s is out of range" % label)
    return n


# ---------------------------------------------------------------- shifts
def current_shift(conn, actor):
    s = one(conn.execute("SELECT * FROM pos_shifts WHERE cashier_id=? AND status='open'", (actor["id"],)))
    return _shift_totals(conn, s) if s else None


def _shift_totals(conn, s):
    t = one(conn.execute("SELECT COUNT(*) AS sales, COALESCE(SUM(total_p),0) AS total_p, COALESCE(SUM(cash_p),0) AS cash_p, COALESCE(SUM(card_p),0) AS card_p, "
                         "COALESCE(SUM(other_p),0) AS other_p FROM pos_sales WHERE shift_id=?", (s["id"],)))
    s.update(t)
    s["expected_cash_now_p"] = s["opening_float_p"] + t["cash_p"]
    return s


def shift_open(conn, actor, d):
    opening = _int(d.get("opening_float_p") or 0, "Opening float", 0, 10**7)
    with tx(conn):
        if conn.execute("SELECT 1 FROM pos_shifts WHERE cashier_id=? AND status='open'", (actor["id"],)).fetchone():
            raise ApiError(409, "shift_open", "You already have an open till shift")
        cur = conn.execute("INSERT INTO pos_shifts(cashier_id,opening_float_p,opened_at) VALUES(?,?,?)", (actor["id"], opening, now_iso()))
        set_code(conn, "pos_shifts", cur.lastrowid, "SH", 5)
        log_event(conn, actor["id"], "pos.shift_open", "pos_shift", cur.lastrowid, opening_float_p=opening)
    return current_shift(conn, actor)


def shift_close(conn, actor, d):
    counted = _int(d.get("counted_cash_p"), "Counted cash", 0, 10**9)
    with tx(conn):
        s = one(conn.execute("SELECT * FROM pos_shifts WHERE cashier_id=? AND status='open'", (actor["id"],)))
        if not s:
            raise ApiError(409, "no_shift", "There is no open till shift")
        s = _shift_totals(conn, s)
        expected = s["expected_cash_now_p"]
        variance = counted - expected
        conn.execute("UPDATE pos_shifts SET status='closed', closed_at=?, expected_cash_p=?, counted_cash_p=?, variance_p=?, note=? WHERE id=?",
                     (now_iso(), expected, counted, variance, (d.get("note") or "").strip()[:200] or None, s["id"]))
        log_event(conn, actor["id"], "pos.shift_close", "pos_shift", s["id"], variance_p=variance)
        if variance:
            notify_many(conn, admin_ids(conn), "till_variance", {"shift": s["code"], "variance": "%+.2f" % (variance / 100.0)}, "#/pos/shifts")
    return shift_get(conn, s["id"])


def shift_get(conn, sid):
    s = one(conn.execute("SELECT s.*, a.name AS cashier_name FROM pos_shifts s JOIN accounts a ON a.id=s.cashier_id WHERE s.id=?", (sid,)))
    if not s:
        raise ApiError(404, "shift_not_found", "Shift not found")
    s = _shift_totals(conn, s)
    s["sales_list"] = rows(conn.execute("SELECT ps.*, i.code AS invoice_code FROM pos_sales ps JOIN invoices i ON i.id=ps.invoice_id WHERE ps.shift_id=? ORDER BY ps.id DESC", (sid,)))
    return s


def shift_list(conn, actor):
    where, args = ("1=1", []) if actor["role"] == "admin" else ("s.cashier_id=?", [actor["id"]])
    out = rows(conn.execute("SELECT s.*, a.name AS cashier_name FROM pos_shifts s JOIN accounts a ON a.id=s.cashier_id WHERE %s ORDER BY s.id DESC LIMIT 100" % where, args))
    return [_shift_totals(conn, s) for s in out]


# ---------------------------------------------------------------- selling
def lookup(conn, code):
    p = warehouse_ops.product_by_code(conn, code)
    bal = inventory.balance(conn, p["id"])
    return {"id": p["id"], "sku": p["sku"], "name": p["name"], "barcode": p["barcode"], "price_p": p["base_price_p"], "vat_rate": p["vat_rate"],
            "available": inventory.available(bal, inventory.held(conn, p["id"])), "active": p["active"]}


def search(conn, q):
    q = (q or "").strip()
    if len(q) < 2:
        return []
    like = "%" + q + "%"
    out = rows(conn.execute("SELECT sku FROM products WHERE active=1 AND (name LIKE ? OR sku LIKE ? OR barcode LIKE ?) ORDER BY name LIMIT 20", (like, like, like)))
    return [lookup(conn, r["sku"]) for r in out]


def quote(conn, items, customer_id=None):
    """Same price and VAT rules as the sale itself, so the till shows the real total before taking payment."""
    try:
        customer_id = int(customer_id) if customer_id else walkin_id(conn)
        items = [(int(it["product_id"]), it.get("qty")) for it in items]
    except (TypeError, ValueError, KeyError):
        raise ApiError(400, "invalid_item", "Each line needs product_id and qty")
    cust = conn.execute("SELECT * FROM accounts WHERE id=?", (customer_id,)).fetchone()
    if not cust:
        raise ApiError(404, "customer_not_found", "Customer not found")
    rules = active_rules(conn, cust)
    enabled = orders.vat_on(conn)
    lines, net_t, vat_t = [], 0, 0
    for pid, qty in items:
        qty = _int(qty, "Quantity", 1, 100000)
        p = conn.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
        if not p:
            raise ApiError(404, "product_not_found", "Product not found")
        price = effective_price(p["base_price_p"], rules.get(pid, []), qty)["unit_price_p"]
        net = qty * price
        vat = orders.line_vat(net, p["vat_rate"], enabled)
        lines.append({"product_id": pid, "qty": qty, "unit_price_p": price, "line_net_p": net, "line_vat_p": vat})
        net_t += net
        vat_t += vat
    return {"lines": lines, "subtotal_p": net_t, "vat_p": vat_t, "total_p": net_t + vat_t}


def sale(conn, actor, d):
    shift = one(conn.execute("SELECT * FROM pos_shifts WHERE cashier_id=? AND status='open'", (actor["id"],)))
    if not shift:
        raise ApiError(409, "no_shift", "Open a till shift before selling")
    items = d.get("items") or []
    if not items:
        raise ApiError(400, "no_items", "Add at least one product")
    pays = d.get("payments") or []
    if not pays:
        raise ApiError(400, "no_payment", "Take a payment")
    clean = []
    for p in pays:
        m = p.get("method")
        if m not in METHODS:
            raise ApiError(400, "invalid_method", "Unknown payment method")
        clean.append((m, _int(p.get("amount_p"), "Payment", 1, 10**8)))
    cust = d.get("customer_id") or walkin_id(conn)
    # stock must be there now: a till never back-orders
    need = {}
    for it in items:
        need[int(it["product_id"])] = need.get(int(it["product_id"]), 0) + _int(it.get("qty"), "Quantity", 1, 100000)
    for pid, q in need.items():
        bal = inventory.balance(conn, pid)
        free = inventory.available(bal, inventory.held(conn, pid))
        if free < q:
            nm = conn.execute("SELECT name FROM products WHERE id=?", (pid,)).fetchone()
            raise ApiError(409, "insufficient_stock", "Not enough stock of %s" % (nm[0] if nm else pid), product_id=pid, available=free)
    op = dict(actor, role="admin")            # the sale is created as the cashier; the route already limits who may use the till
    order = orders.create_reservation(conn, op, cust, [{"product_id": pid, "qty": q} for pid, q in need.items()], "POS sale")["order"]
    try:
        total = order["total_p"]
        non_cash = sum(a for m, a in clean if m != "cash")
        cash_in = sum(a for m, a in clean if m == "cash")
        if non_cash > total:
            raise ApiError(400, "overpayment", "Card and other payments are more than the total", total_p=total)
        if non_cash + cash_in < total:
            raise ApiError(400, "underpaid", "The payments do not cover the total", total_p=total, short_p=total - non_cash - cash_in)
        cash_kept = total - non_cash
        change = cash_in - cash_kept
        if change and cash_in < cash_kept:
            raise ApiError(400, "underpaid", "The payments do not cover the total")
    except ApiError:
        orders.cancel_reservation(conn, op, order["id"])
        _tidy_notifications(conn, actor["id"], order["id"], None)
        raise
    inv = orders.convert_to_invoice(conn, op, order["id"])
    iid = inv["invoice_id"]
    card = sum(a for m, a in clean if m == "card")
    other = sum(a for m, a in clean if m == "other")
    for m, a in clean:
        if m == "cash":
            a = cash_kept
        if a > 0:
            billing.record_payment(conn, op, iid, a, m, "POS", None)
    with tx(conn):
        cur = conn.execute(
            """INSERT INTO pos_sales(shift_id,invoice_id,cashier_id,customer_id,total_p,cash_p,card_p,other_p,tendered_p,change_p,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (shift["id"], iid, actor["id"], int(cust), total, cash_kept, card, other, cash_in, change, now_iso()))
        set_code(conn, "pos_sales", cur.lastrowid, "SL", 6)
        log_event(conn, actor["id"], "pos.sale", "pos_sale", cur.lastrowid, total_p=total)
    _tidy_notifications(conn, actor["id"], order["id"], iid)
    return sale_get(conn, cur.lastrowid)


def _tidy_notifications(conn, account_id, rid, iid):
    """The till should not ping the cashier about every sale."""
    links = ["#/orders/%d" % rid] + (["#/invoices/%d" % iid] if iid else [])
    conn.execute("DELETE FROM notifications WHERE account_id=? AND type IN ('reservation_created','invoice_issued','payment_recorded','reservation_cancelled') AND link IN (%s)"
                 % ",".join("?" * len(links)), [account_id] + links)


def sale_get(conn, sid):
    s = one(conn.execute("SELECT ps.*, a.name AS cashier_name, i.code AS invoice_code, i.subtotal_p, i.vat_p FROM pos_sales ps JOIN accounts a ON a.id=ps.cashier_id "
                         "JOIN invoices i ON i.id=ps.invoice_id WHERE ps.id=?", (sid,)))
    if not s:
        raise ApiError(404, "sale_not_found", "Sale not found")
    s["items"] = rows(conn.execute("SELECT ii.description, ii.qty, ii.unit_price_p, ii.vat_rate, ii.line_net_p, ii.line_vat_p, ii.line_net_p+ii.line_vat_p AS line_total_p, ii.product_id, p.sku, p.image FROM invoice_items ii LEFT JOIN products p ON p.id=ii.product_id WHERE ii.invoice_id=? ORDER BY ii.id", (s["invoice_id"],)))
    return s
