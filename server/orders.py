"""Reservations (hard lock, 7 days), back-orders and conversion to invoices."""
import events
import accounting  # noqa: F401  (registers the ledger handlers)
import linecalc
import profits
import receivables
from catalog import active_rules, effective_price, hidden_product_ids
from db import (MAX_LINE_QTY, whole, ApiError, date_plus, get_setting, log_event, notify_many, now_iso, one, plus, rows,
                set_code, today, tx)
from inventory import allocate_backorders, balance, consume_stock, ensure, move
from inventory import held as inv_held


def vat_on(conn):
    return get_setting(conn, "vat_registered", "1") == "1"


def line_vat(net_p, rate, enabled):
    return (net_p * rate + 50) // 100 if enabled and rate else 0


# ---- visibility of orders per role ---------------------------------------
def _access_sql(actor):
    if actor["role"] in ("admin", "warehouse", "accountant"):      # staff read everything (writes are blocked by role)
        return "1=1", []
    if actor["role"] == "distributor":
        return "(r.creator_account_id=? OR cu.created_by_id=?)", [actor["id"], actor["id"]]
    return "r.customer_account_id=?", [actor["id"]]


def list_orders(conn, actor, status=None, q=None, limit=300):
    where, args = _access_sql(actor)
    if status:
        where += " AND r.status=?"
        args.append(status)
    if q:
        where += " AND (r.code LIKE ? OR cu.name LIKE ? OR cu.business_name LIKE ?)"
        args += ["%" + q + "%"] * 3
    return rows(conn.execute(
        """SELECT r.*, cu.name AS customer_name, cu.business_name AS customer_business, cr.name AS creator_name,
             (SELECT COUNT(*) FROM reservation_items WHERE reservation_id=r.id) AS line_count,
             (SELECT COALESCE(SUM(qty_requested),0) FROM reservation_items WHERE reservation_id=r.id) AS units_requested,
             (SELECT COALESCE(SUM(qty_reserved),0) FROM reservation_items WHERE reservation_id=r.id) AS units_held,
             (SELECT COALESCE(SUM(qty_reserved*unit_price_p-{disc}),0) FROM reservation_items WHERE reservation_id=r.id)
               + CASE WHEN r.status='backordered' THEN 0 ELSE (SELECT COALESCE(SUM(amount_p),0) FROM reservation_charges WHERE reservation_id=r.id) END AS net_p,
             (SELECT COALESCE(SUM(qty_needed-qty_allocated),0) FROM backorders b
                WHERE b.origin_reservation_id=r.id AND b.status IN ('queued','partially_allocated')) AS units_waiting,
             (SELECT group_concat(sku) FROM (SELECT p.sku AS sku FROM reservation_items ri JOIN products p ON p.id=ri.product_id
                WHERE ri.reservation_id=r.id ORDER BY ri.id LIMIT 4)) AS thumb_skus
           FROM reservations r
           JOIN accounts cu ON cu.id=r.customer_account_id JOIN accounts cr ON cr.id=r.creator_account_id
           WHERE %s ORDER BY r.id DESC LIMIT ?""".replace("{disc}", linecalc.sql()) % where, args + [limit]))


def get_order(conn, rid, actor=None):
    where, args = _access_sql(actor) if actor else ("1=1", [])
    r = one(conn.execute(
        """SELECT r.*, cu.name AS customer_name, cu.business_name AS customer_business, cu.email AS customer_email,
                  cr.name AS creator_name, inv.code AS invoice_code
           FROM reservations r JOIN accounts cu ON cu.id=r.customer_account_id
           JOIN accounts cr ON cr.id=r.creator_account_id LEFT JOIN invoices inv ON inv.id=r.invoice_id
           WHERE r.id=? AND %s""" % where, [rid] + args))
    if not r:
        raise ApiError(404, "order_not_found", "Order not found")
    r["items"] = rows(conn.execute(
        """SELECT i.*, p.name, p.sku, p.sale_unit, p.pack_desc, p.root_id FROM reservation_items i
           JOIN products p ON p.id=i.product_id WHERE i.reservation_id=? ORDER BY i.id""", (rid,)))
    r["backorders"] = rows(conn.execute(
        """SELECT b.*, p.name, p.sku FROM backorders b JOIN products p ON p.id=b.product_id
           WHERE b.origin_reservation_id=? ORDER BY b.id""", (rid,)))
    enabled = vat_on(conn)
    for i in r["items"]:
        i["disc_p"] = linecalc.discount(i["disc_kind"], i["disc_value"], i["qty_reserved"], i["qty_requested"], i["unit_price_p"])
        i["line_net_p"] = i["qty_reserved"] * i["unit_price_p"] - i["disc_p"]
        i["line_vat_p"] = line_vat(i["line_net_p"], i["vat_rate"], enabled)
    r["charges"] = rows(conn.execute("SELECT * FROM reservation_charges WHERE reservation_id=? ORDER BY id", (rid,)))
    for ch in r["charges"]:
        ch["vat_p"] = line_vat(ch["amount_p"], ch["vat_rate"], enabled)
    held = any(i["qty_reserved"] for i in r["items"])          # nothing held yet = nothing to invoice, so charges wait with the back-order
    live = r["charges"] if held else []
    r["goods_p"], r["charges_p"] = sum(i["line_net_p"] for i in r["items"]), sum(ch["amount_p"] for ch in live)
    r["discount_p"] = sum(i["disc_p"] for i in r["items"])
    net = r["goods_p"] + r["charges_p"]
    vat = sum(i["line_vat_p"] for i in r["items"]) + sum(ch["vat_p"] for ch in live)
    r["net_p"], r["vat_p"], r["total_p"] = net, vat, net + vat
    r["source_code"] = None
    if r["source_backorder_id"]:
        b = conn.execute("SELECT code FROM backorders WHERE id=?", (r["source_backorder_id"],)).fetchone()
        r["source_code"] = b["code"] if b else None
    return r


def _merge(items):
    merged = {}
    for it in items or []:
        try:
            pid, qty = whole(it["product_id"]), whole(it["qty"])
        except (KeyError, TypeError, ValueError):
            raise ApiError(400, "invalid_item", "Each line needs product_id and a whole-number qty")
        if qty <= 0:
            raise ApiError(400, "invalid_qty", "Quantity must be positive")
        if qty > MAX_LINE_QTY:
            raise ApiError(400, "invalid_qty", "Quantity is too large (maximum %d per line)" % MAX_LINE_QTY)
        merged[pid] = merged.get(pid, 0) + qty
    if not merged:
        raise ApiError(400, "no_items", "Add at least one product")
    return merged


def _discounts(items):
    """{product_id: line} for lines that carry a discount. A discounted product may appear only once in the request."""
    seen, out = set(), {}
    for it in items or []:
        pid = whole(it["product_id"])
        if it.get("disc_kind") and it.get("disc_value"):
            out[pid] = it
        if pid in seen and pid in out:
            raise ApiError(400, "duplicate_line", "A discounted product may appear only once on an order")
        seen.add(pid)
    return out


def _floor(conn, actor, product, qty, customer_unit_p, offer=False):
    """Lowest net price per unit this actor may sell at. Administrators have no limit; a distributor never sells below the price
    the company set for the distributor. The one exception is a running company offer: then the offer price itself is the limit."""
    if actor["role"] != "distributor":
        return 0
    own = effective_price(product["base_price_p"], active_rules(conn, actor).get(product["id"], []), qty)["unit_price_p"]
    return min(own, customer_unit_p) if offer else own


def _check_floor(conn, actor, product, qty, unit_p, kind, value, offer=False):
    floor = _floor(conn, actor, product, qty, unit_p, offer)
    if unit_p < floor:
        raise ApiError(409, "sale_below_own", "The customer's price for %s is below your own price" % product["name"], product=product["name"], own_p=floor, price_p=unit_p)
    if kind and qty * unit_p - linecalc.discount(kind, value, qty, qty, unit_p) < qty * floor:
        raise ApiError(409, "discount_too_large", "The discount takes %s below your own price" % product["name"], product=product["name"])


def _on_offer(conn, customer_id, product, qty, unit_p):
    """True when the price frozen on an order line is that of an offer still running for this customer."""
    cu = conn.execute("SELECT * FROM accounts WHERE id=?", (customer_id,)).fetchone()
    now = effective_price(product["base_price_p"], active_rules(conn, cu).get(product["id"], []), qty)
    return now["source"] == "offer" and now["unit_price_p"] == unit_p


def _save_charges(conn, rid, charges):
    conn.execute("DELETE FROM reservation_charges WHERE reservation_id=?", (rid,))
    for ch in charges:
        conn.execute("INSERT INTO reservation_charges(reservation_id,kind,description,amount_p,vat_rate) VALUES(?,?,?,?,?)",
                     (rid, ch["kind"], ch["description"], ch["amount_p"], ch["vat_rate"]))


def create_reservation(conn, actor, customer_id, items, note=None, idem=None, override_credit=False, charges=None, request_id=None):
    """Hard-lock reservation. Whatever is available is held for 7 days; the rest becomes a back-order."""
    if actor["role"] not in ("admin", "distributor"):
        raise ApiError(403, "forbidden", "Only staff and distributors can create orders")
    merged = _merge(items)
    discounts, charges = _discounts(items), linecalc.parse_charges(charges)
    idem_key = "%s:%s" % (actor["id"], idem) if idem else None
    hold_days = int(get_setting(conn, "reservation_hold_days", "7"))
    with tx(conn):
        if idem_key:
            old = conn.execute("SELECT id FROM reservations WHERE idempotency_key=?", (idem_key,)).fetchone()
            if old:
                return {"order": get_order(conn, old["id"]), "replayed": True}
        try:
            customer = conn.execute("SELECT * FROM accounts WHERE id=? AND role='customer'", (int(customer_id),)).fetchone()
        except (TypeError, ValueError):
            customer = None
        if not customer:
            raise ApiError(404, "customer_not_found", "Customer not found")
        if actor["role"] == "distributor" and customer["created_by_id"] != actor["id"]:
            raise ApiError(403, "forbidden", "This customer does not belong to you")
        if customer["status"] != "active":
            raise ApiError(409, "customer_not_active", "The customer account is not active yet")
        hidden = hidden_product_ids(conn, customer)
        if actor["role"] == "distributor":
            hidden |= hidden_product_ids(conn, actor)
        rules = active_rules(conn, customer)
        now = now_iso()
        cur = conn.execute(
            """INSERT INTO reservations(creator_account_id,customer_account_id,status,source,note,created_at,expires_at,
                                        idempotency_key) VALUES(?,?,'active','order',?,?,?,?)""",
            (actor["id"], customer["id"], note or None, now, plus(days=hold_days), idem_key))
        rid = cur.lastrowid
        code = set_code(conn, "reservations", rid, "RS")
        held_total = waiting_total = 0
        order_value = 0
        vat_enabled = vat_on(conn)
        for pid, qty in sorted(merged.items()):
            p = conn.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
            if not p or not p["active"] or pid in hidden:
                raise ApiError(400, "product_unavailable", "Product %s is not available" % (p["name"] if p else pid))
            if qty < p["min_order_qty"]:
                raise ApiError(400, "below_min_order", "Minimum order for %s is %d" % (p["name"], p["min_order_qty"]),
                               product_id=pid, min_order_qty=p["min_order_qty"])
            price = effective_price(p["base_price_p"], rules.get(pid, []), qty)
            dk, dv = linecalc.parse_discount(discounts.get(pid, {}), qty, price["unit_price_p"])
            _check_floor(conn, actor, p, qty, price["unit_price_p"], dk, dv, price["source"] == "offer")
            line_net = qty * price["unit_price_p"] - linecalc.discount(dk, dv, qty, qty, price["unit_price_p"])
            order_value += line_net + line_vat(line_net, p["vat_rate"], vat_enabled)
            bal = balance(conn, pid)
            avail = max(bal["on_hand"] - bal["reserved"] - inv_held(conn, pid), 0)
            if avail < qty and p["source_id"]:                  # open a carton (sack ...) for the pieces that are missing
                avail = ensure(conn, pid, qty, actor["id"])
            hold, over = min(qty, avail), qty - min(qty, avail)
            conn.execute(
                """INSERT INTO reservation_items(reservation_id,product_id,qty_requested,qty_reserved,unit_price_p,vat_rate,disc_kind,disc_value)
                   VALUES(?,?,?,?,?,?,?,?)""", (rid, pid, qty, hold, price["unit_price_p"], p["vat_rate"], dk, dv))
            if hold:
                conn.execute("UPDATE inventory_balances SET reserved=reserved+? WHERE product_id=?", (hold, pid))
                move(conn, pid, "reserve", 0, hold, "reservation", rid, None, actor["id"])
                held_total += hold
            if over:
                bcur = conn.execute(
                    """INSERT INTO backorders(product_id,creator_account_id,customer_account_id,origin_reservation_id,
                                              qty_needed,unit_price_p,vat_rate,created_at,updated_at,disc_kind,disc_value)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (pid, actor["id"], customer["id"], rid, over, price["unit_price_p"], p["vat_rate"], now, now, dk,
                     dv - linecalc.share(dv, hold, qty) if dk == "amount" else dv))
                set_code(conn, "backorders", bcur.lastrowid, "BO")
                conn.execute("UPDATE inventory_balances SET backordered=backordered+? WHERE product_id=?", (over, pid))
                waiting_total += over
        _save_charges(conn, rid, charges)
        order_value += sum(ch["amount_p"] + line_vat(ch["amount_p"], ch["vat_rate"], vat_enabled) for ch in charges)
        receivables.check_credit(conn, actor, customer, order_value, rid, override_credit)
        if request_id:                  # the customer's own basket request is answered by this order
            conn.execute("UPDATE order_requests SET status='converted', reservation_id=?, handled_by=?, handled_at=? WHERE id=? AND customer_id=? AND status='new'",
                         (rid, actor["id"], now, request_id, customer["id"]))
        if held_total == 0:            # nothing could be locked: the order only waits in the queue
            conn.execute("UPDATE reservations SET status='backordered', expires_at=NULL WHERE id=?", (rid,))
        payload = {"code": code, "held": held_total, "waiting": waiting_total}
        notify_many(conn, [actor["id"], customer["id"]], "reservation_created", payload, "#/orders/%d" % rid)
        if waiting_total:
            notify_many(conn, [actor["id"]], "backorder_queued", payload, "#/orders/%d" % rid)
        log_event(conn, actor["id"], "order.create", "reservation", rid, held=held_total, waiting=waiting_total)
    return {"order": get_order(conn, rid), "replayed": False}


def _release_items(conn, rid, note):
    touched = set()
    for it in rows(conn.execute("SELECT product_id, qty_reserved FROM reservation_items WHERE reservation_id=?", (rid,))):
        if it["qty_reserved"] > 0:
            conn.execute("UPDATE inventory_balances SET reserved=reserved-? WHERE product_id=?",
                         (it["qty_reserved"], it["product_id"]))
            move(conn, it["product_id"], "release", 0, -it["qty_reserved"], "reservation", rid, note)
            touched.add(it["product_id"])
    return touched


def _check_actor_owns(actor, order):
    if actor["role"] == "admin":
        return
    if actor["role"] == "distributor" and order["creator_account_id"] == actor["id"]:
        return
    raise ApiError(403, "forbidden", "You cannot change this order")


def cancel_reservation(conn, actor, rid):
    """User-initiated cancel: releases the held stock AND withdraws any back-order lines of that order."""
    with tx(conn):
        order = get_order(conn, rid, actor)
        _check_actor_owns(actor, order)
        if order["status"] not in ("active", "backordered"):
            raise ApiError(409, "not_cancellable", "Only active orders can be cancelled")
        touched = _release_items(conn, rid, "cancelled")
        for bo in rows(conn.execute("SELECT * FROM backorders WHERE origin_reservation_id=? AND status IN ('queued','partially_allocated')", (rid,))):
            waiting = bo["qty_needed"] - bo["qty_allocated"]
            conn.execute("UPDATE inventory_balances SET backordered=backordered-? WHERE product_id=?", (waiting, bo["product_id"]))
            conn.execute("UPDATE backorders SET status='cancelled', updated_at=? WHERE id=?", (now_iso(), bo["id"]))
        conn.execute("UPDATE reservations SET status='cancelled', closed_at=? WHERE id=?", (now_iso(), rid))
        for pid in sorted(touched):
            allocate_backorders(conn, pid)
        notify_many(conn, [order["creator_account_id"], order["customer_account_id"]], "reservation_cancelled",
                    {"code": order["code"]}, "#/orders/%d" % rid)
        log_event(conn, actor["id"], "order.cancel", "reservation", rid)
    return get_order(conn, rid)


def update_pricing(conn, actor, rid, lines, charges, override_credit=False):
    """Change the discounts and the delivery / other charges of an order that is not invoiced yet."""
    charges = linecalc.parse_charges(charges)
    if not isinstance(lines, list) or not all(isinstance(x, dict) for x in lines):
        raise ApiError(400, "invalid_item", "items must be a list")
    with tx(conn):
        order = get_order(conn, rid, actor)
        _check_actor_owns(actor, order)
        if order["status"] not in ("active", "backordered"):
            raise ApiError(409, "order_closed", "Only an open order can be changed")
        by_id = {i["id"]: i for i in order["items"]}
        for ln in lines:
            it = by_id.get(ln.get("id"))
            if not it:
                raise ApiError(404, "item_not_found", "That line is not on this order")
            qty = it["qty_requested"]
            dk, dv = linecalc.parse_discount(ln, qty, it["unit_price_p"])
            if (dk, dv) == (it["disc_kind"], it["disc_value"]):
                continue
            p = conn.execute("SELECT * FROM products WHERE id=?", (it["product_id"],)).fetchone()
            _check_floor(conn, actor, p, qty, it["unit_price_p"], dk, dv, _on_offer(conn, order["customer_account_id"], p, qty, it["unit_price_p"]))
            conn.execute("UPDATE reservation_items SET disc_kind=?, disc_value=? WHERE id=?", (dk, dv, it["id"]))
            # the part still waiting in the queue gets the same discount, unless some of it was already allocated at the old terms
            conn.execute("UPDATE backorders SET disc_kind=?, disc_value=? WHERE origin_reservation_id=? AND product_id=? AND qty_allocated=0 AND status='queued'",
                         (dk, dv - linecalc.share(dv, it["qty_reserved"], qty) if dk == "amount" else dv, rid, it["product_id"]))
        _save_charges(conn, rid, charges)
        after = get_order(conn, rid)
        if after["total_p"] > order["total_p"]:
            customer = conn.execute("SELECT * FROM accounts WHERE id=?", (order["customer_account_id"],)).fetchone()
            receivables.check_credit(conn, actor, customer, after["total_p"], rid, override_credit)
        log_event(conn, actor["id"], "order.pricing", "reservation", rid, before_p=order["total_p"], after_p=after["total_p"],
                  discount_p=after["discount_p"], charges_p=after["charges_p"])
    return after


def cancel_backorder(conn, actor, bid):
    if actor["role"] == "customer":
        raise ApiError(403, "forbidden", "Ask your distributor to cancel a back-order")
    with tx(conn):
        bo = one(conn.execute("SELECT * FROM backorders WHERE id=?", (bid,)))
        if not bo:
            raise ApiError(404, "backorder_not_found", "Back-order not found")
        if actor["role"] == "distributor" and bo["creator_account_id"] != actor["id"]:
            raise ApiError(403, "forbidden", "You cannot change this back-order")
        if bo["status"] not in ("queued", "partially_allocated"):
            raise ApiError(409, "not_cancellable", "This back-order is already closed")
        waiting = bo["qty_needed"] - bo["qty_allocated"]
        conn.execute("UPDATE inventory_balances SET backordered=backordered-? WHERE product_id=?", (waiting, bo["product_id"]))
        conn.execute("UPDATE backorders SET status='cancelled', updated_at=? WHERE id=?", (now_iso(), bid))
        log_event(conn, actor["id"], "backorder.cancel", "backorder", bid)
    return {"ok": True}


def list_backorders(conn, actor, status=None):
    where, args = "1=1", []
    if actor["role"] == "distributor":
        where, args = "(b.creator_account_id=? OR cu.created_by_id=?)", [actor["id"], actor["id"]]
    elif actor["role"] == "customer":
        where, args = "b.customer_account_id=?", [actor["id"]]
    if status:
        where += " AND b.status=?"
        args.append(status)
    return rows(conn.execute(
        """SELECT b.*, p.name, p.sku, p.sale_unit, cu.name AS customer_name, cu.business_name AS customer_business,
                  cr.name AS creator_name, r.code AS origin_code, b.qty_needed-b.qty_allocated AS waiting
           FROM backorders b JOIN products p ON p.id=b.product_id
           JOIN accounts cu ON cu.id=b.customer_account_id JOIN accounts cr ON cr.id=b.creator_account_id
           LEFT JOIN reservations r ON r.id=b.origin_reservation_id
           WHERE %s ORDER BY b.created_at, b.id LIMIT 500""" % where, args))


# ---- scheduled work (idempotent) -------------------------------------------
def warn_expiring(conn):
    hours = int(get_setting(conn, "expiry_warning_hours", "24"))
    sent = []
    with tx(conn):
        due = rows(conn.execute(
            """SELECT * FROM reservations WHERE status='active' AND expires_at IS NOT NULL AND expires_at>?
               AND expires_at<=? AND expiring_notified_at IS NULL""", (now_iso(), plus(hours=hours))))
        for r in due:
            notify_many(conn, [r["creator_account_id"]], "reservation_expiring",
                        {"code": r["code"], "expires_at": r["expires_at"]}, "#/orders/%d" % r["id"])
            conn.execute("UPDATE reservations SET expiring_notified_at=? WHERE id=?", (now_iso(), r["id"]))
            sent.append(r["code"])
    return sent


def expire_due(conn):
    expired = []
    with tx(conn):
        now = now_iso()
        due = rows(conn.execute(
            "SELECT * FROM reservations WHERE status='active' AND expires_at IS NOT NULL AND expires_at<=? ORDER BY id", (now,)))
        touched = set()
        for r in due:
            touched |= _release_items(conn, r["id"], "expired")
            conn.execute("UPDATE reservations SET status='expired', closed_at=? WHERE id=?", (now, r["id"]))
            notify_many(conn, [r["creator_account_id"], r["customer_account_id"]], "reservation_expired",
                        {"code": r["code"]}, "#/orders/%d" % r["id"])
            log_event(conn, None, "order.expire", "reservation", r["id"])
            expired.append(r["code"])
        for pid in sorted(touched):          # freed stock goes to the waiting queue first
            allocate_backorders(conn, pid)
    return expired


# ---- conversion to invoice -------------------------------------------------
def convert_to_invoice(conn, actor, rid):
    terms = int(get_setting(conn, "invoice_terms_days", "14"))
    with tx(conn):
        order = get_order(conn, rid, actor)
        _check_actor_owns(actor, order)
        cterms = conn.execute("SELECT payment_terms_days FROM accounts WHERE id=?", (order["customer_account_id"],)).fetchone()[0]
        if cterms is not None:
            terms = int(cterms)
        if order["status"] != "active":
            raise ApiError(409, "not_convertible", "Only an active reservation can be invoiced")
        if order["expires_at"] and order["expires_at"] <= now_iso():
            raise ApiError(409, "reservation_expired", "This reservation has expired")
        lines = [i for i in order["items"] if i["qty_reserved"] > 0]
        if not lines:
            raise ApiError(409, "nothing_reserved", "Nothing is reserved on this order")
        enabled = vat_on(conn)
        calc = []
        for i in lines:
            calc.append((i, i["line_net_p"], i["line_vat_p"]))
        subtotal = sum(c[1] for c in calc) + sum(ch["amount_p"] for ch in order["charges"])
        vat = sum(c[2] for c in calc) + sum(ch["vat_p"] for ch in order["charges"])
        dist = profits.owner_of(conn, order["customer_account_id"])
        drules = profits.rules_for(conn, dist) if dist else {}
        cur = conn.execute(
            """INSERT INTO invoices(reservation_id,customer_account_id,creator_account_id,status,issue_date,due_date,
                                    subtotal_p,vat_p,total_p,created_at,distributor_id) VALUES(?,?,?,'issued',?,?,?,?,?,?,?)""",
            (rid, order["customer_account_id"], order["creator_account_id"], today(), date_plus(terms),
             subtotal, vat, subtotal + vat, now_iso(), dist["id"] if dist else None))
        iid = cur.lastrowid
        code = set_code(conn, "invoices", iid, "INV")
        for ch in order["charges"]:
            conn.execute("INSERT INTO invoice_charges(invoice_id,kind,description,net_p,vat_rate,vat_p) VALUES(?,?,?,?,?,?)",
                         (iid, ch["kind"], ch["description"] or linecalc.CHARGE_LABEL[ch["kind"]], ch["amount_p"], ch["vat_rate"] if enabled else 0, ch["vat_p"]))
        for i, net, v in calc:
            desc = i["name"] + ((" — " + i["pack_desc"]) if i["pack_desc"] else "") + (" (per %s)" % i["sale_unit"] if i["sale_unit"] not in ("carton", "sack", "box") and not i["root_id"] else "")
            picks = consume_stock(conn, i["product_id"], i["qty_reserved"])     # FEFO, before on_hand changes
            cogs = sum(q * (c or 0) for _, q, c, _w in picks)
            known = all(c is not None for _, _, c, _w in picks)
            dunit, dprofit = profits.line(conn, dist, drules, i["product_id"], i["qty_requested"], i["qty_reserved"], net) if dist else (None, 0)
            icur = conn.execute(
                """INSERT INTO invoice_items(invoice_id,product_id,description,qty,unit_price_p,vat_rate,line_net_p,line_vat_p,unit_cost_p,disc_kind,disc_value,disc_p,dist_unit_p,dist_profit_p,cost_total_p)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (iid, i["product_id"], desc, i["qty_reserved"], i["unit_price_p"], i["vat_rate"] if enabled else 0, net, v,
                 (cogs + i["qty_reserved"] // 2) // i["qty_reserved"] if known else None,
                 i["disc_kind"], i["disc_value"], i["disc_p"], dunit, dprofit, cogs))
            for bid, q, c, w in picks:
                conn.execute("INSERT INTO invoice_item_batches(invoice_item_id,batch_id,qty,unit_cost_p,warehouse_id) VALUES(?,?,?,?,?)",
                             (icur.lastrowid, bid, q, c, w))
            conn.execute("UPDATE inventory_balances SET on_hand=on_hand-?, reserved=reserved-? WHERE product_id=?",
                         (i["qty_reserved"], i["qty_reserved"], i["product_id"]))
            move(conn, i["product_id"], "sale", -i["qty_reserved"], -i["qty_reserved"], "invoice", iid, None, actor["id"])
        conn.execute("UPDATE reservations SET status='converted', closed_at=?, invoice_id=? WHERE id=?",
                     (now_iso(), iid, rid))
        notify_many(conn, [order["creator_account_id"], order["customer_account_id"]], "invoice_issued",
                    {"code": code, "reservation": order["code"], "total_p": subtotal + vat}, "#/invoices/%d" % iid)
        log_event(conn, actor["id"], "invoice.issue", "invoice", iid, reservation=order["code"])
        events.emit("invoice_issued", conn, iid)
    return {"invoice_id": iid, "code": code}
