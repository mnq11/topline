"""Stock balances, receipts, adjustments and the FIFO back-order allocator."""
import events
import accounting  # noqa: F401  (registers the ledger handlers)
import datetime as dt

import linecalc
import warehouses as wh
from db import (ApiError, whole, admin_ids, get_setting, log_event, notify_many, now_iso, one, plus, rows,
                set_code, today, tx)


def balance(conn, product_id):
    r = conn.execute("SELECT * FROM inventory_balances WHERE product_id=?", (product_id,)).fetchone()
    if r:
        return r
    if not conn.execute("SELECT 1 FROM products WHERE id=?", (product_id,)).fetchone():
        raise ApiError(404, "product_not_found", "Unknown product %s" % product_id)
    conn.execute("INSERT INTO inventory_balances(product_id) VALUES(?)", (product_id,))
    return conn.execute("SELECT * FROM inventory_balances WHERE product_id=?", (product_id,)).fetchone()


def move(conn, product_id, type_, qty=0, reserved_delta=0, ref_type=None, ref_id=None, note=None, by=None):
    conn.execute(
        """INSERT INTO stock_movements(product_id,type,qty,reserved_delta,ref_type,ref_id,note,by_account_id,created_at)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        (product_id, type_, qty, reserved_delta, ref_type, ref_id, note, by, now_iso()))


HELD_SQL = "(SELECT COALESCE(SUM(q.qty_remaining),0) FROM stock_batches q WHERE q.product_id=b.product_id AND q.quarantined=1)"


def held(conn, product_id):
    """Units sitting in quarantined batches: still on the shelf, but not for sale."""
    return conn.execute("SELECT COALESCE(SUM(qty_remaining),0) FROM stock_batches WHERE product_id=? AND quarantined=1",
                        (product_id,)).fetchone()[0]


def available(bal, held_qty=0):
    return bal["on_hand"] - bal["reserved"] - held_qty


def list_inventory(conn, warehouse_id=None):
    out = rows(conn.execute(
        """SELECT p.id, p.sku, p.name, p.pack_desc, p.sale_unit, p.active, p.root_id, p.source_id, p.source_qty, c.slug AS category, c.name_en AS category_en,
                  c.name_ar AS category_ar, b.on_hand, b.reserved, b.backordered, b.min_level,
                  b.on_hand-b.reserved-%s AS available, %s AS held
           FROM products p JOIN categories c ON c.id=p.category_id
           JOIN inventory_balances b ON b.product_id=p.id
           ORDER BY c.sort, p.sort, p.name""" % (HELD_SQL, HELD_SQL)))
    wh.heal(conn)                       # self-heal: the warehouse split always adds up to on_hand
    matrix = wh.stock_matrix(conn)
    for r in out:
        r["from_source"] = sellable(conn, r["source_id"]) * r["source_qty"] if r["source_id"] and r["active"] else 0          # still inside unopened cartons
        r["by_warehouse"] = matrix.get(r["id"], {})
        if warehouse_id:
            r["wh_qty"] = r["by_warehouse"].get(int(warehouse_id), 0)
    return out


# ---- several sale units of one product ----------------------------------------
def free_now(conn, product_id):
    return max(available(balance(conn, product_id), held(conn, product_id)), 0)


def sellable(conn, product_id, own=None):
    """What can be sold now: the loose stock of this unit plus what comes out of the larger units that are free to open."""
    p = conn.execute("SELECT source_id, source_qty FROM products WHERE id=?", (product_id,)).fetchone()
    n = free_now(conn, product_id) if own is None else own
    return n + (sellable(conn, p["source_id"]) * p["source_qty"] if p and p["source_id"] else 0)


def unpack(conn, source, product, qty, by=None):
    """Open `qty` of the larger unit. Batches keep their number and expiry date, and their value goes over to the penny, so the ledger does not move."""
    per = product["source_qty"]
    picks = consume_stock(conn, source["id"], qty)
    bal = balance(conn, product["id"])
    wh.sync(conn, product["id"])
    value = 0
    for bid, q, cost, wid in picks:
        b = one(conn.execute("SELECT * FROM stock_batches WHERE id=?", (bid,))) if bid else None
        n, total = q * per, q * (cost or 0)
        low, more = divmod(total or 0, n)                    # stock without a known cost is in the books at nothing, and stays so
        for part, unit in (((more, low + 1), (n - more, low)) if more else ((n, low),)):          # 50p x 14 + 51p x 10 = exactly one carton
            conn.execute(
                """INSERT INTO stock_batches(product_id,receipt_id,container_id,batch_no,expiry_date,qty_received,qty_remaining,unit_cost_p,received_at,warehouse_id,source_batch_id)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (product["id"], b and b["receipt_id"], b and b["container_id"], b["batch_no"] if b else source["sku"], b["expiry_date"] if b else source["expiry_date"],
                 part, part, unit, b["received_at"] if b else now_iso(), wid, bid))
        wh.add(conn, wid, product["id"], n)
        value += total
    made = qty * per
    old = conn.execute("SELECT cost_p FROM products WHERE id=?", (product["id"],)).fetchone()[0]
    if value:
        have = bal["on_hand"] if old is not None else 0
        conn.execute("UPDATE products SET cost_p=? WHERE id=?", ((have * (old or 0) + value + (have + made) // 2) // (have + made), product["id"]))
    conn.execute("UPDATE inventory_balances SET on_hand=on_hand-? WHERE product_id=?", (qty, source["id"]))
    conn.execute("UPDATE inventory_balances SET on_hand=on_hand+? WHERE product_id=?", (made, product["id"]))
    move(conn, source["id"], "unpack", -qty, 0, "product", product["id"], "-> %s" % product["sku"], by)
    move(conn, product["id"], "unpack", made, 0, "product", source["id"], "<- %s" % source["sku"], by)


def follow_cost(conn, root_id):
    """Units that are not in stock yet cost their share of the main product; opened stock keeps the cost it was opened at."""
    conn.execute("""UPDATE products SET cost_p=(SELECT (r.cost_p+products.root_qty/2)/products.root_qty FROM products r WHERE r.id=products.root_id)
                    WHERE root_id=? AND root_qty>0 AND (SELECT cost_p FROM products r WHERE r.id=products.root_id) IS NOT NULL
                    AND COALESCE((SELECT on_hand FROM inventory_balances b WHERE b.product_id=products.id),0)=0""", (root_id,))


def ensure(conn, product_id, want, by=None):
    """Open just enough larger units to have `want` free of this one, as far as the stock goes. Returns what is free. Inside a write transaction."""
    have = free_now(conn, product_id)
    p = one(conn.execute("SELECT * FROM products WHERE id=?", (product_id,)))
    if have >= want or not p or not p["source_id"]:
        return have
    n = -(-(want - have) // p["source_qty"])
    n = min(n, ensure(conn, p["source_id"], n, by))
    if n > 0:
        unpack(conn, one(conn.execute("SELECT * FROM products WHERE id=?", (p["source_id"],))), p, n, by)
    return free_now(conn, product_id)


def allocate_backorders(conn, product_id):
    """Serve this product's queue, then the queues of the smaller units that can be made from what is left."""
    done = _allocate(conn, product_id)
    for r in conn.execute("SELECT id FROM products WHERE source_id=? ORDER BY source_qty, id", (product_id,)).fetchall():
        done += allocate_backorders(conn, r[0])
    return done


def _allocate(conn, product_id):
    """Give freed / newly received stock to the oldest waiting back-orders first.
    Each allocation becomes a fresh 7-day reservation owned by the original requester.
    Must be called inside a write transaction."""
    hold = int(get_setting(conn, "reservation_hold_days", "7"))
    waiting = conn.execute("SELECT COALESCE(SUM(qty_needed-qty_allocated),0) FROM backorders WHERE product_id=? AND status IN ('queued','partially_allocated')", (product_id,)).fetchone()[0]
    avail = ensure(conn, product_id, waiting) if waiting else 0
    done = []
    if avail <= 0:
        return done
    product = one(conn.execute("SELECT name, sku FROM products WHERE id=?", (product_id,)))
    queue = rows(conn.execute(
        """SELECT * FROM backorders WHERE product_id=? AND status IN ('queued','partially_allocated')
           ORDER BY created_at, id""", (product_id,)))
    for bo in queue:
        if avail <= 0:
            break
        take = min(avail, bo["qty_needed"] - bo["qty_allocated"])
        if take <= 0:
            continue
        expires = plus(days=hold)
        done_qty, disc = bo["qty_allocated"], bo["disc_value"]
        if bo["disc_kind"] == "amount":                     # split a fixed amount over the partial deliveries without losing a penny
            disc = linecalc.share(disc, done_qty + take, bo["qty_needed"]) - linecalc.share(disc, done_qty, bo["qty_needed"])
        cur = conn.execute(
            """INSERT INTO reservations(creator_account_id,customer_account_id,status,source,source_backorder_id,
                                        created_at,expires_at)
               VALUES(?,?,'active','backorder',?,?,?)""",
            (bo["creator_account_id"], bo["customer_account_id"], bo["id"], now_iso(), expires))
        rid = cur.lastrowid
        code = set_code(conn, "reservations", rid, "RS")
        conn.execute(
            """INSERT INTO reservation_items(reservation_id,product_id,qty_requested,qty_reserved,unit_price_p,vat_rate,disc_kind,disc_value)
               VALUES(?,?,?,?,?,?,?,?)""", (rid, product_id, take, take, bo["unit_price_p"], bo["vat_rate"], bo["disc_kind"], disc))
        # the original order never held anything, so its delivery charge travels with the first goods that become available
        conn.execute("""UPDATE reservation_charges SET reservation_id=? WHERE reservation_id=?
                        AND (SELECT status FROM reservations WHERE id=?)='backordered'""", (rid, bo["origin_reservation_id"], bo["origin_reservation_id"]))
        conn.execute("UPDATE inventory_balances SET reserved=reserved+?, backordered=backordered-? WHERE product_id=?",
                     (take, take, product_id))
        move(conn, product_id, "reserve", 0, take, "reservation", rid, "back-order %s" % bo["code"])
        allocated = bo["qty_allocated"] + take
        status = "allocated" if allocated >= bo["qty_needed"] else "partially_allocated"
        conn.execute("UPDATE backorders SET qty_allocated=?, status=?, updated_at=? WHERE id=?",
                     (allocated, status, now_iso(), bo["id"]))
        notify_many(conn, [bo["creator_account_id"], bo["customer_account_id"]], "backorder_fulfilled",
                    {"backorder": bo["code"], "reservation": code, "reservation_id": rid, "product": product["name"],
                     "sku": product["sku"], "qty": take, "complete": status == "allocated", "expires_at": expires},
                    "#/orders/%d" % rid)
        done.append({"backorder": bo["code"], "reservation": code, "product_id": product_id, "qty": take})
        avail -= take
    return done


def parse_date(value, what="expiry_date"):
    if value in (None, ""):
        return None
    try:
        return dt.datetime.strptime(str(value)[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise ApiError(400, "invalid_date", "%s must be YYYY-MM-DD" % what)


def _norm_line(it):
    try:
        pid, qty = whole(it["product_id"]), whole(it["qty"])
        cost = None if it.get("unit_cost_p") in (None, "") else whole(it["unit_cost_p"])
    except (KeyError, TypeError, ValueError):
        raise ApiError(400, "invalid_item", "Each line needs product_id and qty")
    if qty <= 0:
        raise ApiError(400, "invalid_qty", "Quantity must be positive")
    if qty > 10 ** 7:
        raise ApiError(400, "invalid_qty", "Quantity is too large")
    if cost is not None and cost < 0:
        raise ApiError(400, "invalid_cost", "Cost cannot be negative")
    expiry = parse_date(it.get("expiry_date"))
    if expiry and expiry < today():
        raise ApiError(400, "expired_batch", "Batch expiry date is in the past", product_id=pid)
    return {"product_id": pid, "qty": qty, "unit_cost_p": cost, "expiry_date": expiry,
            "batch_no": (it.get("batch_no") or "").strip() or None}


def post_receipt(conn, actor, lines, supplier_ref=None, note=None, container_id=None, warehouse_id=None, po_id=None):
    """Create the receipt, one batch per line, move stock and feed the back-order queue.
    Must run inside a write transaction. `lines` are already normalised by _norm_line."""
    wid = wh.resolve(conn, warehouse_id)
    cur = conn.execute("INSERT INTO stock_receipts(supplier_ref,note,by_account_id,created_at,warehouse_id) VALUES(?,?,?,?,?)",
                       (supplier_ref or None, note or None, actor["id"], now_iso(), wid))
    rid = cur.lastrowid
    code = set_code(conn, "stock_receipts", rid, "RC")
    for ln in lines:
        pid, qty, cost = ln["product_id"], ln["qty"], ln["unit_cost_p"]
        if cost is None:           # not stated: the product's current cost, so that the stock enters the books at the value it will leave with
            cost = conn.execute("SELECT cost_p FROM products WHERE id=?", (pid,)).fetchone()["cost_p"]
        bal = balance(conn, pid)
        wh.sync(conn, pid)
        batch_no = ln["batch_no"] or code
        bcur = conn.execute(
            """INSERT INTO stock_batches(product_id,receipt_id,container_id,batch_no,expiry_date,qty_received,qty_remaining,
                                         unit_cost_p,received_at,warehouse_id) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (pid, rid, container_id, batch_no, ln["expiry_date"], qty, qty, cost, now_iso(), wid))
        conn.execute("""INSERT INTO stock_receipt_items(receipt_id,product_id,qty,unit_cost_p,batch_id) VALUES(?,?,?,?,?)""",
                     (rid, pid, qty, cost, bcur.lastrowid))
        if cost is not None:       # moving weighted-average cost of everything on hand
            old = conn.execute("SELECT cost_p FROM products WHERE id=?", (pid,)).fetchone()["cost_p"]
            if old is not None and bal["on_hand"] > 0:
                new = (bal["on_hand"] * old + qty * cost + (bal["on_hand"] + qty) // 2) // (bal["on_hand"] + qty)
            else:
                new = cost
            conn.execute("UPDATE products SET cost_p=? WHERE id=?", (new, pid))
            follow_cost(conn, pid)
        conn.execute("UPDATE inventory_balances SET on_hand=on_hand+? WHERE product_id=?", (qty, pid))
        wh.add(conn, wid, pid, qty)
        move(conn, pid, "receipt", qty, 0, "receipt", rid, ("%s · %s" % (supplier_ref, batch_no)) if supplier_ref else batch_no,
             actor["id"])
    allocations = []
    for pid in sorted({ln["product_id"] for ln in lines}):
        allocations += allocate_backorders(conn, pid)
    log_event(conn, actor["id"], "stock.receipt", "stock_receipt", rid, lines=len(lines), allocated=len(allocations),
              container_id=container_id)
    events.emit("receipt", conn, rid)
    return {"id": rid, "code": code, "lines": len(lines), "allocations": allocations, "warehouse_id": wid}


def receive_stock(conn, actor, items, supplier_ref=None, note=None, warehouse_id=None):
    if items is not None and not isinstance(items, list):
        raise ApiError(400, "invalid_items", "items must be a list")
    lines = [_norm_line(it) for it in (items or [])]
    if not lines:
        raise ApiError(400, "no_items", "Add at least one line")
    with tx(conn):
        return post_receipt(conn, actor, lines, supplier_ref, note, warehouse_id=warehouse_id)


def unbatched_qty(conn, product_id, on_hand=None):
    if on_hand is None:
        on_hand = balance(conn, product_id)["on_hand"]
    batched = conn.execute("SELECT COALESCE(SUM(qty_remaining),0) FROM stock_batches WHERE product_id=?", (product_id,)).fetchone()[0]
    return max(on_hand - batched, 0)


def loose_cost(conn, product_id):
    """Unit cost of stock that is not in a batch. The product's own cost is a moving average, so it cannot be used once it has changed."""
    r = conn.execute("SELECT COALESCE(b.loose_cost_p,p.cost_p) FROM products p LEFT JOIN inventory_balances b ON b.product_id=p.id WHERE p.id=?", (product_id,)).fetchone()
    return r[0] if r else None


def blend_loose(conn, product_id, qty, cost):
    """`qty` units at `cost` are about to join the stock outside batches (call before on_hand changes)."""
    if cost is None:
        return
    have, old = unbatched_qty(conn, product_id), loose_cost(conn, product_id)
    new = cost if not have or old is None else (have * old + qty * cost + (have + qty) // 2) // (have + qty)
    conn.execute("UPDATE inventory_balances SET loose_cost_p=? WHERE product_id=?", (new, product_id))


def revalue_loose(conn, product_id, old_cost, by=None):
    """The administrator typed a new cost. Stock outside batches takes it, and the books follow (batches keep the cost they were bought at)."""
    new = conn.execute("SELECT cost_p FROM products WHERE id=?", (product_id,)).fetchone()[0]
    if new == old_cost or new is None:
        return
    balance(conn, product_id)
    was = conn.execute("SELECT loose_cost_p FROM inventory_balances WHERE product_id=?", (product_id,)).fetchone()[0]
    was = was if was is not None else old_cost
    conn.execute("UPDATE inventory_balances SET loose_cost_p=? WHERE product_id=?", (new, product_id))
    value = unbatched_qty(conn, product_id) * (new - (was or 0))
    if value:
        events.emit("revalue", conn, product_id, value, was is None)


def consume_stock(conn, product_id, qty, batch_id=None, warehouse_id=None):
    """Decide where `qty` units physically come from. Order: dated batches that are still in date (first expiry first),
    then undated batches and unbatched stock, and only as a last resort batches that are already past their date.
    Updates stock_batches and warehouse_stock and returns [(batch_id | None, qty, unit_cost_p, warehouse_id)].
    With `warehouse_id` only that warehouse is used. The caller adjusts inventory_balances."""
    wh.sync(conn, product_id)
    if batch_id is not None:
        b = one(conn.execute("SELECT * FROM stock_batches WHERE id=? AND product_id=?", (batch_id, product_id)))
        if not b:
            raise ApiError(404, "batch_not_found", "Batch not found")
        if qty > b["qty_remaining"]:
            raise ApiError(409, "batch_short", "Only %d left in this batch" % b["qty_remaining"], remaining=b["qty_remaining"])
        conn.execute("UPDATE stock_batches SET qty_remaining=qty_remaining-? WHERE id=?", (qty, batch_id))
        wh.sub(conn, b["warehouse_id"], product_id, qty)
        return [(batch_id, qty, b["unit_cost_p"], b["warehouse_id"])]
    day = today()
    cost_default = loose_cost(conn, product_id)
    batches = rows(conn.execute("SELECT * FROM stock_batches WHERE product_id=? AND qty_remaining>0 AND quarantined=0 ORDER BY id", (product_id,)))
    if warehouse_id is not None:
        batches = [b for b in batches if b["warehouse_id"] == warehouse_id]
    fresh = sorted([b for b in batches if b["expiry_date"] and b["expiry_date"] >= day], key=lambda b: (b["expiry_date"], b["id"]))
    undated = [b for b in batches if not b["expiry_date"]]
    stale = sorted([b for b in batches if b["expiry_date"] and b["expiry_date"] < day], key=lambda b: (b["expiry_date"], b["id"]))
    plan = [(b["id"], b["qty_remaining"], b["unit_cost_p"], b["warehouse_id"]) for b in fresh + undated]
    plan += [(None, q, cost_default, w) for w, q in wh.unbatched_by_wh(conn, product_id, warehouse_id)]
    plan += [(b["id"], b["qty_remaining"], b["unit_cost_p"], b["warehouse_id"]) for b in stale]
    out, left = [], qty
    for bid, avail, cost, wid in plan:
        if left <= 0:
            break
        take = min(left, avail)
        if take <= 0:
            continue
        if bid is not None:
            conn.execute("UPDATE stock_batches SET qty_remaining=qty_remaining-? WHERE id=?", (take, bid))
        wh.sub(conn, wid, product_id, take)
        out.append((bid, take, cost if cost is not None else cost_default, wid))
        left -= take
    if left > 0:      # should not happen (on_hand >= batches + unbatched); never lose track of units
        wid = warehouse_id if warehouse_id is not None else wh.default_id(conn)
        wh.sub(conn, wid, product_id, left)
        out.append((None, left, cost_default, wid))
    return out


def adjust_stock(conn, actor, product_id, delta, note=None, batch_id=None, warehouse_id=None):
    try:
        delta = whole(delta)
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_qty", "Adjustment must be a whole number")
    if delta == 0:
        raise ApiError(400, "invalid_qty", "Adjustment cannot be zero")
    if batch_id and delta > 0:
        raise ApiError(400, "invalid_qty", "A batch can only be written off (negative change)")
    with tx(conn):
        bal = balance(conn, product_id)
        wid = wh.resolve(conn, warehouse_id, must_be_active=delta > 0) if warehouse_id else None
        if bal["on_hand"] + delta < bal["reserved"]:
            raise ApiError(409, "below_reserved",
                           "Cannot go below the reserved quantity (%d)" % bal["reserved"])
        picks = []
        if delta < 0:
            picks = consume_stock(conn, product_id, -delta, int(batch_id) if batch_id else None, wid)
        else:
            wh.sync(conn, product_id)
            wh.add(conn, wid or wh.default_id(conn), product_id, delta)
        conn.execute("UPDATE inventory_balances SET on_hand=on_hand+? WHERE product_id=?", (delta, product_id))
        move(conn, product_id, "adjust", delta, 0, "batch" if batch_id else None, batch_id, note, actor["id"])
        mid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        if delta < 0:
            value = -sum(q * (c or 0) for _b, q, c, _w in picks)
        else:
            value = delta * (loose_cost(conn, product_id) or 0)
        events.emit("adjust", conn, mid, value, "Stock adjustment" + (": %s" % note if note else ""))
        allocations = allocate_backorders(conn, product_id) if delta > 0 else []
        log_event(conn, actor["id"], "stock.adjust", "product", product_id, delta=delta, note=note, batch_id=batch_id)
    return {"allocations": allocations}


def restock_units(conn, product_id, item_batches, qty, ref_id, by):
    """Put returned units back on the shelf: into the batches they were picked from (oldest pick first), the rest unbatched.
    `item_batches` are invoice_item_batches rows. Caller guarantees qty is within what was sold.
    Returns what the goods cost, to the penny."""
    left, value = qty, 0
    back_to = {}
    for ib in item_batches:
        if left <= 0:
            break
        room = ib["qty"] - ib["returned_qty"]
        take = min(room, left)
        if take <= 0:
            continue
        conn.execute("UPDATE invoice_item_batches SET returned_qty=returned_qty+? WHERE id=?", (take, ib["id"]))
        if not ib["batch_id"]:
            blend_loose(conn, product_id, take, ib["unit_cost_p"])
        else:
            conn.execute("UPDATE stock_batches SET qty_remaining=qty_remaining+? WHERE id=?", (take, ib["batch_id"]))
            b = conn.execute("SELECT warehouse_id FROM stock_batches WHERE id=?", (ib["batch_id"],)).fetchone()
            back_to[b["warehouse_id"]] = back_to.get(b["warehouse_id"], 0) + take
        left -= take
        value += take * (ib["unit_cost_p"] or 0)
    balance(conn, product_id)
    wh.sync(conn, product_id)
    for wid, q in back_to.items():
        wh.add(conn, wid, product_id, q)
    if qty - sum(back_to.values()) > 0:
        wh.add(conn, wh.default_id(conn), product_id, qty - sum(back_to.values()))
    conn.execute("UPDATE inventory_balances SET on_hand=on_hand+? WHERE product_id=?", (qty, product_id))
    move(conn, product_id, "return", qty, 0, "credit_note", ref_id, None, by)
    return value


# ---- expiry of a product ----------------------------------------------------
NO_EXPIRY = {"expiry_date": None, "expiry_state": None, "days_left": None}


def _alert_day(conn):
    return (dt.datetime.strptime(today(), "%Y-%m-%d") + dt.timedelta(days=int(get_setting(conn, "expiry_alert_days", "60")))).strftime("%Y-%m-%d")


def _state(date, day, soon):
    return {"expiry_date": date, "expiry_state": "expired" if date < day else "expiring" if date <= soon else "ok",
            "days_left": (dt.datetime.strptime(date, "%Y-%m-%d") - dt.datetime.strptime(day, "%Y-%m-%d")).days}


def own_dates(conn):
    """Products whose typed date counts, with the quantity it covers. The nearest date wins, so a typed date is used until it passes;
    after that only if there is stock it can be about: stock outside dated batches, or no dated batch at all."""
    return rows(conn.execute(
        """SELECT * FROM (SELECT p.id, p.sku, p.name, p.sale_unit, p.expiry_date, p.expiry_notified_at, p.expired_notified_at, COALESCE(b.on_hand,0) AS on_hand,
                  COALESCE((SELECT SUM(qty_remaining) FROM stock_batches s WHERE s.product_id=p.id AND s.expiry_date IS NOT NULL),0) AS dated
           FROM products p LEFT JOIN inventory_balances b ON b.product_id=p.id WHERE p.expiry_date IS NOT NULL AND p.active=1)
           WHERE dated=0 OR on_hand>dated OR expiry_date>=?""", (today(),)))


def expiry_map(conn):
    """{product id: nearest date it will be sold at}. In-date stock comes first, as it does when stock is picked; only expired stock left = its date, marked expired."""
    day, soon, best = today(), _alert_day(conn), {}
    found = [(r["product_id"], r["d"]) for r in conn.execute(
        "SELECT product_id, expiry_date AS d FROM stock_batches WHERE qty_remaining>0 AND expiry_date IS NOT NULL AND COALESCE(quarantined,0)=0")]
    for pid, d in found + [(p["id"], p["expiry_date"]) for p in own_dates(conn)]:
        if pid not in best or (d < day, d) < (best[pid] < day, best[pid]):
            best[pid] = d
    return {pid: _state(d, day, soon) for pid, d in best.items()}


# ---- batch views & alerts --------------------------------------------------
def list_batches(conn, flt="active", limit=500):
    day, soon = today(), None
    soon = (dt.datetime.strptime(day, "%Y-%m-%d") + dt.timedelta(days=int(get_setting(conn, "expiry_alert_days", "60")))).strftime("%Y-%m-%d")
    where = {"active": "b.qty_remaining>0", "expired": "b.qty_remaining>0 AND b.expiry_date<'%s'" % day,
             "expiring": "b.qty_remaining>0 AND b.expiry_date>='%s' AND b.expiry_date<='%s'" % (day, soon),
             "all": "1=1"}.get(flt, "b.qty_remaining>0")
    out = rows(conn.execute(
        """SELECT b.*, p.sku, p.name, p.sale_unit, r.code AS receipt_code, w.name AS warehouse_name
           FROM stock_batches b JOIN products p ON p.id=b.product_id LEFT JOIN stock_receipts r ON r.id=b.receipt_id
           LEFT JOIN warehouses w ON w.id=b.warehouse_id
           WHERE %s ORDER BY b.expiry_date IS NULL, b.expiry_date, b.id LIMIT ?""" % where, (limit,)))
    for b in out:
        b["state"] = ("expired" if b["expiry_date"] < day else "expiring" if b["expiry_date"] <= soon else "ok") if b["expiry_date"] else "ok"
        b["days_left"] = (dt.datetime.strptime(b["expiry_date"], "%Y-%m-%d") - dt.datetime.strptime(day, "%Y-%m-%d")).days if b["expiry_date"] else None
    if flt in ("expired", "expiring"):                                     # dates typed on the product itself belong in the same list
        for p in own_dates(conn):
            s = _state(p["expiry_date"], day, soon)
            if s["expiry_state"] == flt:
                out.append({"id": None, "product_id": p["id"], "sku": p["sku"], "name": p["name"], "sale_unit": p["sale_unit"], "batch_no": None, "expiry_date": p["expiry_date"],
                            "qty_remaining": p["on_hand"] - p["dated"] or p["on_hand"], "qty_received": None, "unit_cost_p": None, "received_at": None, "warehouse_name": None,
                            "state": flt, "days_left": s["days_left"]})
        out.sort(key=lambda b: b["expiry_date"])
    return out


def check_batches(conn):
    """Cron: tell the administrators and the store once when stock enters the alert window and once more when it has expired.
    Up to three items are named one by one; a longer list (a first run, a big delivery) comes as one message."""
    day, soon, sent = today(), _alert_day(conn), []
    with tx(conn):
        who = [r[0] for r in conn.execute("SELECT id FROM accounts WHERE role IN ('admin','warehouse') AND status='active'")]
        due = {"expiring": [], "expired": []}
        items = rows(conn.execute(
            """SELECT b.id, 'stock_batches' AS tbl, b.batch_no, b.expiry_date, b.qty_remaining AS qty, b.expiry_notified_at, b.expired_notified_at, p.sku, p.name
               FROM stock_batches b JOIN products p ON p.id=b.product_id WHERE b.qty_remaining>0 AND b.expiry_date IS NOT NULL AND b.expiry_date<=?""", (soon,)))
        items += [dict(p, tbl="products", batch_no=None, qty=p["on_hand"] - p["dated"] or p["on_hand"]) for p in own_dates(conn) if p["expiry_date"] <= soon]
        for b in sorted(items, key=lambda b: b["expiry_date"]):
            kind = "expired" if b["expiry_date"] < day else "expiring"
            if b[kind + "_notified_at" if kind == "expired" else "expiry_notified_at"]:
                continue
            due[kind].append(b)
            conn.execute("UPDATE %s SET %s expiry_notified_at=COALESCE(expiry_notified_at,?) WHERE id=?" % (b["tbl"], "expired_notified_at='%s'," % now_iso() if kind == "expired" else ""), (now_iso(), b["id"]))
            sent.append("%s/%s %s" % (b["sku"], b["batch_no"] or "-", kind))
        for kind, got in due.items():
            link = "#/inventory?tab=batches&bf=" + kind
            if len(got) > 3:
                names = list(dict.fromkeys(b["name"] for b in got))
                notify_many(conn, who, "many_" + kind, {"n": len(got), "list": ", ".join(names[:4]) + (" …" if len(names) > 4 else ""), "first": got[0]["expiry_date"]}, link)
                continue
            for b in got:
                payload = {"sku": b["sku"], "product": b["name"], "expiry": b["expiry_date"], "qty": b["qty"]}
                notify_many(conn, who, ("batch_" if b["batch_no"] else "product_") + kind, dict(payload, batch=b["batch_no"]) if b["batch_no"] else payload, link)
    return sent


def set_min_level(conn, actor, product_id, min_level):
    try:
        level = whole(min_level)
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_number", "Minimum level must be a whole number")
    if not conn.execute("SELECT 1 FROM products WHERE id=?", (product_id,)).fetchone():
        raise ApiError(404, "product_not_found", "Product not found")
    balance(conn, product_id)
    conn.execute("UPDATE inventory_balances SET min_level=? WHERE product_id=?", (min(max(level, 0), 10 ** 9), product_id))


def receipts(conn, limit=50):
    recs = rows(conn.execute(
        """SELECT r.*, a.name AS by_name, w.name AS warehouse_name,
                  (SELECT COALESCE(SUM(qty),0) FROM stock_receipt_items i WHERE i.receipt_id=r.id) AS units,
                  (SELECT COUNT(*) FROM stock_receipt_items i WHERE i.receipt_id=r.id) AS lines
           FROM stock_receipts r LEFT JOIN accounts a ON a.id=r.by_account_id LEFT JOIN warehouses w ON w.id=r.warehouse_id ORDER BY r.id DESC LIMIT ?""", (limit,)))
    return recs


def movements(conn, product_id, limit=100):
    return rows(conn.execute(
        """SELECT m.*, a.name AS by_name FROM stock_movements m LEFT JOIN accounts a ON a.id=m.by_account_id
           WHERE m.product_id=? ORDER BY m.id DESC LIMIT ?""", (product_id, limit)))
