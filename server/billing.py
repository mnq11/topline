"""Invoices, payments, overdue handling."""
from db import ApiError, whole, log_event, notify_many, now_iso, one, rows, set_code, today, tx
from inventory import allocate_backorders, parse_date, restock_units
from orders import line_vat
from linecalc import share
import events
import accounting  # noqa: F401  (registers the ledger handlers)


def derive_status(total_p, paid_p, due_date, day=None):
    day = day or today()
    if paid_p >= total_p:
        return "paid"
    if due_date < day:
        return "overdue"
    return "partially_paid" if paid_p > 0 else "issued"


def _access_sql(actor):
    if actor["role"] in ("admin", "accountant"):
        return "1=1", []
    if actor["role"] == "distributor":
        return "(i.creator_account_id=? OR cu.created_by_id=?)", [actor["id"], actor["id"]]
    return "i.customer_account_id=?", [actor["id"]]


def list_invoices(conn, actor, status=None, q=None, limit=300):
    where, args = _access_sql(actor)
    if status == "open":
        where += " AND i.status IN ('issued','partially_paid','overdue')"
    elif status:
        where += " AND i.status=?"
        args.append(status)
    if q:
        where += " AND (i.code LIKE ? OR cu.name LIKE ? OR cu.business_name LIKE ?)"
        args += ["%" + q + "%"] * 3
    return rows(conn.execute(
        """SELECT i.*, cu.name AS customer_name, cu.business_name AS customer_business, MAX(i.total_p-i.credited_p-i.paid_p,0) AS due_p,
                  r.code AS reservation_code
           FROM invoices i JOIN accounts cu ON cu.id=i.customer_account_id
           LEFT JOIN reservations r ON r.id=i.reservation_id
           WHERE %s ORDER BY i.id DESC LIMIT ?""" % where, args + [limit]))


def get_invoice(conn, iid, actor=None):
    where, args = _access_sql(actor) if actor else ("1=1", [])
    inv = one(conn.execute(
        """SELECT i.*, cu.name AS customer_name, cu.business_name AS customer_business, cu.address AS customer_address,
                  cu.city AS customer_city, cu.postcode AS customer_postcode, cu.email AS customer_email,
                  cr.name AS creator_name, r.code AS reservation_code, MAX(i.total_p-i.credited_p-i.paid_p,0) AS due_p,
                  MAX(i.paid_p-(i.total_p-i.credited_p),0) AS refund_due_p
           FROM invoices i JOIN accounts cu ON cu.id=i.customer_account_id
           JOIN accounts cr ON cr.id=i.creator_account_id LEFT JOIN reservations r ON r.id=i.reservation_id
           WHERE i.id=? AND %s""" % where, [iid] + args))
    if not inv:
        raise ApiError(404, "invoice_not_found", "Invoice not found")
    inv["items"] = rows(conn.execute(
        """SELECT ii.*, COALESCE((SELECT SUM(qty) FROM credit_note_items c WHERE c.invoice_item_id=ii.id),0) AS credited_qty
           FROM invoice_items ii WHERE invoice_id=? ORDER BY id""", (iid,)))
    inv["charges"] = rows(conn.execute(
        """SELECT ic.*, COALESCE((SELECT SUM(net_p) FROM credit_note_charges c WHERE c.invoice_charge_id=ic.id),0) AS credited_net_p
           FROM invoice_charges ic WHERE invoice_id=? ORDER BY id""", (iid,)))
    inv["discount_p"] = sum(i["disc_p"] for i in inv["items"])
    inv["credit_notes"] = rows(conn.execute("SELECT * FROM credit_notes WHERE invoice_id=? ORDER BY id", (iid,)))
    inv["payments"] = rows(conn.execute(
        "SELECT p.*, a.name AS by_name FROM payments p LEFT JOIN accounts a ON a.id=p.by_account_id WHERE invoice_id=? ORDER BY p.id",
        (iid,)))
    if actor:
        private(inv, actor)
    return inv


def internal(conn, actor, iid):
    """The invoice with everything the company's own copy needs, after credit notes. Returned goods give their cost back only when they went back into stock."""
    inv = get_invoice(conn, iid, actor)
    d = conn.execute("SELECT COALESCE(business_name,name) FROM accounts WHERE id=?", (inv["distributor_id"],)).fetchone()
    inv["distributor_name"] = d[0] if d else None
    after_credits(conn, inv)
    return inv


def after_credits(conn, inv):
    for i in inv["items"]:
        r = conn.execute("""SELECT COALESCE(SUM(c.line_net_p),0), COALESCE(SUM(c.dist_profit_p),0), COALESCE(SUM(CASE WHEN n.restocked THEN c.cost_total_p ELSE 0 END),0)
                            FROM credit_note_items c JOIN credit_notes n ON n.id=c.credit_note_id WHERE c.invoice_item_id=?""", (i["id"],)).fetchone()
        i["credited_net_p"], i["credited_dist_p"] = r[0], r[1]
        i["cost_p"] = (i.get("cost_total_p") or 0) - r[2]


def private(inv, actor):
    """Take out what this role must not see: the purchase cost is for the office only, the distributor's price for the office and that distributor."""
    if actor["role"] in ("admin", "accountant"):
        return
    own = actor["role"] == "distributor" and inv.get("distributor_id") == actor["id"]
    for i in inv["items"]:
        i.pop("unit_cost_p", None)
        i.pop("cost_total_p", None)
        if not own:
            i.pop("dist_unit_p", None)
            i.pop("dist_profit_p", None)
    if not own:
        inv.pop("distributor_id", None)


def update_invoice(conn, actor, iid, data):
    """Due date and printed note only. Amounts on an issued invoice are corrected with a credit note, never by editing."""
    due = parse_date(data.get("due_date"), "due_date")
    if not due:
        raise ApiError(400, "invalid_date", "Due date is required")
    note = str(data.get("note") or "").strip()[:1000] or None
    with tx(conn):
        inv = get_invoice(conn, iid)
        if inv["status"] in ("void", "draft"):
            raise ApiError(409, "invoice_closed", "This invoice can no longer be changed")
        if due < inv["issue_date"]:
            raise ApiError(400, "due_before_issue", "The due date cannot be before the issue date")
        status = derive_status(inv["total_p"] - inv["credited_p"], inv["paid_p"], due)
        conn.execute("UPDATE invoices SET due_date=?, note=?, status=? WHERE id=?", (due, note, status, iid))
        log_event(conn, actor["id"], "invoice.edit", "invoice", iid, due_before=inv["due_date"], due_after=due)
    return get_invoice(conn, iid)


def record_payment(conn, actor, iid, amount_p, method="bank_transfer", reference=None, note=None, idem=None):
    try:
        amount_p = whole(amount_p)
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_amount", "Amount must be a number of pence")
    if amount_p <= 0:
        raise ApiError(400, "invalid_amount", "Amount must be positive")
    if method not in ("cash", "bank_transfer", "card", "cheque", "other"):
        raise ApiError(400, "invalid_method", "Unknown payment method")
    key = "%s:%s" % (actor["id"], idem) if idem else None
    with tx(conn):
        if key and conn.execute("SELECT 1 FROM payments WHERE idempotency_key=?", (key,)).fetchone():
            return {"invoice": get_invoice(conn, iid), "replayed": True}
        inv = get_invoice(conn, iid)
        if inv["status"] in ("void", "draft"):
            raise ApiError(409, "invoice_closed", "This invoice cannot take payments")
        outstanding = inv["total_p"] - inv["credited_p"] - inv["paid_p"]
        if outstanding <= 0:
            raise ApiError(409, "already_paid", "This invoice is already paid")
        if amount_p > outstanding:
            raise ApiError(400, "overpayment", "Payment is larger than the outstanding balance", outstanding_p=outstanding)
        pid = conn.execute(
            """INSERT INTO payments(invoice_id,amount_p,method,reference,note,received_at,by_account_id,idempotency_key)
               VALUES(?,?,?,?,?,?,?,?)""", (iid, amount_p, method, reference or None, note or None, now_iso(), actor["id"], key)).lastrowid
        paid = inv["paid_p"] + amount_p
        status = derive_status(inv["total_p"] - inv["credited_p"], paid, inv["due_date"])
        conn.execute("UPDATE invoices SET paid_p=?, status=? WHERE id=?", (paid, status, iid))
        notify_many(conn, [inv["creator_account_id"], inv["customer_account_id"]], "payment_recorded",
                    {"code": inv["code"], "amount_p": amount_p, "paid": status == "paid"}, "#/invoices/%d" % iid)
        log_event(conn, actor["id"], "payment.record", "invoice", iid, amount_p=amount_p, method=method)
        events.emit("payment", conn, pid)
    return {"invoice": get_invoice(conn, iid), "replayed": False}


REFUND_METHODS = ("bank_transfer", "cash", "card", "cheque", "other")


def refund(conn, actor, iid, amount_p, method="bank_transfer", reference=None, to_invoice=None, idem=None):
    """Money the customer is owed after a return on a paid invoice: hand it back, or put it on another open invoice of the same customer."""
    try:
        amount_p = whole(amount_p)
        to_invoice = whole(to_invoice) if to_invoice else None
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_amount", "Amount must be a number of pence")
    if amount_p <= 0:
        raise ApiError(400, "invalid_amount", "Amount must be positive")
    if not to_invoice and method not in REFUND_METHODS:
        raise ApiError(400, "invalid_method", "Unknown payment method")
    key = "%s:refund:%s" % (actor["id"], idem) if idem else None
    with tx(conn):
        if key and conn.execute("SELECT 1 FROM payments WHERE idempotency_key=?", (key,)).fetchone():
            return {"invoice": get_invoice(conn, iid), "replayed": True}
        inv = get_invoice(conn, iid)
        if amount_p > inv["refund_due_p"]:
            raise ApiError(409, "over_refund", "Only the amount owed to the customer can be refunded", refund_due_p=inv["refund_due_p"])
        moves = [(inv, -amount_p, reference)]
        if to_invoice:
            other = get_invoice(conn, to_invoice)
            if other["id"] == inv["id"] or other["customer_account_id"] != inv["customer_account_id"]:
                raise ApiError(400, "invoice_mismatch", "Choose another invoice of the same customer")
            if other["status"] in ("void", "draft") or amount_p > other["due_p"]:
                raise ApiError(409, "overpayment", "That is more than the other invoice still needs", outstanding_p=other["due_p"])
            method, moves = "credit", [(inv, -amount_p, other["code"]), (other, amount_p, inv["code"])]
        for n, (x, amt, ref) in enumerate(moves):
            pid = conn.execute("INSERT INTO payments(invoice_id,amount_p,method,reference,received_at,by_account_id,idempotency_key) VALUES(?,?,?,?,?,?,?)",
                               (x["id"], amt, method, str(ref or "").strip()[:120] or None, now_iso(), actor["id"], key if n == 0 else None)).lastrowid
            paid = x["paid_p"] + amt
            status = x["status"] if x["status"] == "void" else derive_status(x["total_p"] - x["credited_p"], paid, x["due_date"])
            conn.execute("UPDATE invoices SET paid_p=?, status=? WHERE id=?", (paid, status, x["id"]))
            events.emit("payment", conn, pid)
        log_event(conn, actor["id"], "payment.refund", "invoice", iid, amount_p=amount_p, method=method, to_invoice=to_invoice)
    return {"invoice": get_invoice(conn, iid), "replayed": False}


def refresh_overdue(conn):
    flagged = []
    with tx(conn):
        due = rows(conn.execute(
            """SELECT * FROM invoices WHERE status IN ('issued','partially_paid') AND due_date<? AND total_p-credited_p>paid_p""", (today(),)))
        for inv in due:
            conn.execute("UPDATE invoices SET status='overdue', overdue_notified_at=? WHERE id=?", (now_iso(), inv["id"]))
            notify_many(conn, [inv["creator_account_id"], inv["customer_account_id"]], "invoice_overdue",
                        {"code": inv["code"], "due_p": inv["total_p"] - inv["credited_p"] - inv["paid_p"]}, "#/invoices/%d" % inv["id"])
            flagged.append(inv["code"])
    return flagged


# ---- returns & credit notes -----------------------------------------------
REASONS = ("returned", "damaged", "wrong_item", "expired", "other")


def create_credit_note(conn, actor, iid, lines, reason, restock=False, note=None, charge_ids=None):
    """Credit part or all of an invoice. VAT is reversed at the rate of the original line, the invoice balance falls,
    and (optionally) the goods go back into stock. Admin only."""
    if actor["role"] not in ("admin", "accountant"):
        raise ApiError(403, "forbidden", "Only an administrator or accountant can issue credit notes")
    if reason not in REASONS:
        raise ApiError(400, "invalid_reason", "Unknown return reason")
    wanted = {}
    for ln in lines or []:
        try:
            k, q = whole(ln["invoice_item_id"]), whole(ln["qty"])
        except (KeyError, TypeError, ValueError):
            raise ApiError(400, "invalid_item", "Each line needs invoice_item_id and qty")
        if q < 0:
            raise ApiError(400, "invalid_qty", "Quantity cannot be negative")
        if q:
            wanted[k] = wanted.get(k, 0) + q
    try:
        charge_ids = {whole(x) for x in (charge_ids or [])}
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_item", "charge_ids must be a list of ids")
    if not wanted and not charge_ids:
        raise ApiError(400, "no_items", "Choose at least one item to credit")
    with tx(conn):
        inv = get_invoice(conn, iid)
        if inv["status"] in ("draft", "void"):
            raise ApiError(409, "invoice_closed", "This invoice cannot be credited")
        by_id = {i["id"]: i for i in inv["items"]}
        calc, net_total, vat_total = [], 0, 0
        for k, q in sorted(wanted.items()):
            it = by_id.get(k)
            if not it:
                raise ApiError(404, "item_not_found", "Line %s is not on this invoice" % k)
            left = it["qty"] - it["credited_qty"]
            if q > left:
                raise ApiError(409, "over_credit", "Only %d of %s can still be credited" % (left, it["description"]), left=left)
            net = share(it["line_net_p"], it["credited_qty"] + q, it["qty"]) - share(it["line_net_p"], it["credited_qty"], it["qty"])   # after discount
            if q == left:                                   # last piece: take the exact remainder so VAT never drifts
                done_vat = conn.execute("SELECT COALESCE(SUM(line_vat_p),0) FROM credit_note_items WHERE invoice_item_id=?", (k,)).fetchone()[0]
                vat = it["line_vat_p"] - done_vat
            else:
                vat = line_vat(net, it["vat_rate"], it["vat_rate"] > 0)
            calc.append((it, q, net, vat))
            net_total += net
            vat_total += vat
        credit_charges = []
        for k in sorted(charge_ids):
            ch = next((x for x in inv["charges"] if x["id"] == k), None)
            if not ch:
                raise ApiError(404, "item_not_found", "Charge %s is not on this invoice" % k)
            if ch["credited_net_p"]:
                raise ApiError(409, "over_credit", "%s is already credited" % ch["description"], left=0)
            credit_charges.append(ch)
            net_total += ch["net_p"]
            vat_total += ch["vat_p"]
        cur = conn.execute(
            """INSERT INTO credit_notes(invoice_id,customer_account_id,creator_account_id,reason,restocked,issue_date,
                                        subtotal_p,vat_p,total_p,note,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (iid, inv["customer_account_id"], actor["id"], reason, 1 if restock else 0, today(), net_total, vat_total,
             net_total + vat_total, note or None, now_iso()))
        cid = cur.lastrowid
        code = set_code(conn, "credit_notes", cid, "CN")
        for ch in credit_charges:
            conn.execute("INSERT INTO credit_note_charges(credit_note_id,invoice_charge_id,description,net_p,vat_rate,vat_p) VALUES(?,?,?,?,?,?)",
                         (cid, ch["id"], ch["description"], ch["net_p"], ch["vat_rate"], ch["vat_p"]))
        touched = set()
        for it, q, net, vat in calc:
            line = conn.execute(
                """INSERT INTO credit_note_items(credit_note_id,invoice_item_id,product_id,description,qty,unit_price_p,vat_rate,
                                                 line_net_p,line_vat_p,unit_cost_p,dist_profit_p) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (cid, it["id"], it["product_id"], it["description"], q, it["unit_price_p"], it["vat_rate"], net, vat, it["unit_cost_p"],
                 share(it["dist_profit_p"], it["credited_qty"] + q, it["qty"]) - share(it["dist_profit_p"], it["credited_qty"], it["qty"]))).lastrowid
            if restock:
                picks = rows(conn.execute("SELECT * FROM invoice_item_batches WHERE invoice_item_id=? ORDER BY id", (it["id"],)))
                value = restock_units(conn, it["product_id"], picks, q, cid, actor["id"])
                conn.execute("UPDATE credit_note_items SET cost_total_p=? WHERE id=?", (value, line))
                touched.add(it["product_id"])
        credited = inv["credited_p"] + net_total + vat_total
        net_due_base = inv["total_p"] - credited
        status = "void" if net_due_base <= 0 else derive_status(net_due_base, inv["paid_p"], inv["due_date"])
        conn.execute("UPDATE invoices SET credited_p=?, status=? WHERE id=?", (credited, status, iid))
        for pid in sorted(touched):
            allocate_backorders(conn, pid)
        notify_many(conn, [inv["creator_account_id"], inv["customer_account_id"]], "credit_note_issued",
                    {"code": code, "invoice": inv["code"], "total_p": net_total + vat_total}, "#/invoices/%d" % iid)
        log_event(conn, actor["id"], "credit_note.issue", "credit_note", cid, invoice=inv["code"], total_p=net_total + vat_total,
                  restock=bool(restock), reason=reason)
        events.emit("credit_note", conn, cid)
    return {"id": cid, "code": code, "invoice": get_invoice(conn, iid)}


def get_credit_note(conn, cid, actor):
    where, args = _access_sql(actor)
    cn = one(conn.execute(
        """SELECT n.*, i.code AS invoice_code, cu.name AS customer_name, cu.business_name AS customer_business,
                  cu.address AS customer_address, cu.city AS customer_city, cu.postcode AS customer_postcode
           FROM credit_notes n JOIN invoices i ON i.id=n.invoice_id JOIN accounts cu ON cu.id=n.customer_account_id
           WHERE n.id=? AND %s""" % where, [cid] + args))
    if not cn:
        raise ApiError(404, "credit_note_not_found", "Credit note not found")
    cn["items"] = rows(conn.execute("SELECT * FROM credit_note_items WHERE credit_note_id=? ORDER BY id", (cid,)))
    cn["charges"] = rows(conn.execute("SELECT * FROM credit_note_charges WHERE credit_note_id=? ORDER BY id", (cid,)))
    private(cn, actor)
    return cn


def list_credit_notes(conn, actor, limit=300):
    where, args = _access_sql(actor)
    return rows(conn.execute(
        """SELECT n.*, i.code AS invoice_code, cu.name AS customer_name, cu.business_name AS customer_business
           FROM credit_notes n JOIN invoices i ON i.id=n.invoice_id JOIN accounts cu ON cu.id=n.customer_account_id
           WHERE %s ORDER BY n.id DESC LIMIT ?""" % where, args + [limit]))
