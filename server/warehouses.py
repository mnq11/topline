"""Warehouses: where the physical stock is, and moving it between them.

inventory_balances.on_hand (company stock) is what reservations work with. warehouse_stock splits the same units by
location. `sync` repairs any difference (old data, direct edits in tests) by treating the default warehouse as the
balancing figure, so the two can never disagree for long.
"""
from db import ApiError, whole, log_event, now_iso, one, rows, set_code, tx

DEFAULT_ORDER = "w.is_default DESC, w.id"


def default_id(conn):
    r = conn.execute("SELECT id FROM warehouses WHERE is_default=1 AND active=1").fetchone() \
        or conn.execute("SELECT id FROM warehouses WHERE active=1 ORDER BY id").fetchone() \
        or conn.execute("SELECT id FROM warehouses ORDER BY id").fetchone()
    return r["id"]


def resolve(conn, wid, must_be_active=True):
    """Validate a warehouse id coming from a request (None -> default)."""
    if wid in (None, "", 0):
        return default_id(conn)
    try:
        wid = int(wid)
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_id", "Invalid warehouse")
    w = conn.execute("SELECT * FROM warehouses WHERE id=?", (wid,)).fetchone()
    if not w:
        raise ApiError(404, "warehouse_not_found", "Warehouse not found")
    if must_be_active and not w["active"]:
        raise ApiError(409, "warehouse_inactive", "This warehouse is not active")
    return wid


def _qty(conn, wid, pid):
    r = conn.execute("SELECT qty FROM warehouse_stock WHERE warehouse_id=? AND product_id=?", (wid, pid)).fetchone()
    return r["qty"] if r else 0


def add(conn, wid, pid, qty):
    conn.execute("INSERT INTO warehouse_stock(warehouse_id,product_id,qty) VALUES(?,?,?) "
                 "ON CONFLICT(warehouse_id,product_id) DO UPDATE SET qty=MAX(qty+excluded.qty,0)", (wid, pid, qty))


def sub(conn, wid, pid, qty):
    conn.execute("UPDATE warehouse_stock SET qty=MAX(qty-?,0) WHERE warehouse_id=? AND product_id=?", (qty, wid, pid))


def heal(conn):
    """Repair every product whose warehouse split no longer adds up (cheap check first, write lock only if needed)."""
    bad = conn.execute("""SELECT b.product_id FROM inventory_balances b
                          WHERE b.on_hand <> COALESCE((SELECT SUM(qty) FROM warehouse_stock s WHERE s.product_id=b.product_id),0)""").fetchall()
    if bad:
        with tx(conn):
            for r in bad:
                sync(conn, r["product_id"])


def sync(conn, pid):
    """Make SUM(warehouse_stock) equal on_hand for this product (default warehouse absorbs the difference)."""
    on_hand = conn.execute("SELECT on_hand FROM inventory_balances WHERE product_id=?", (pid,)).fetchone()
    on_hand = on_hand["on_hand"] if on_hand else 0
    total = conn.execute("SELECT COALESCE(SUM(qty),0) FROM warehouse_stock WHERE product_id=?", (pid,)).fetchone()[0]
    diff = on_hand - total
    if diff > 0:
        add(conn, default_id(conn), pid, diff)
    elif diff < 0:
        left = -diff
        for r in rows(conn.execute(
                "SELECT w.id FROM warehouses w JOIN warehouse_stock s ON s.warehouse_id=w.id AND s.product_id=? "
                "WHERE s.qty>0 ORDER BY %s" % DEFAULT_ORDER, (pid,))):
            take = min(left, _qty(conn, r["id"], pid))
            sub(conn, r["id"], pid, take)
            left -= take
            if left <= 0:
                break


def unbatched_by_wh(conn, pid, only=None):
    """[(warehouse_id, qty)] of stock that is not tracked in a batch, default warehouse first."""
    out = []
    for r in rows(conn.execute(
            """SELECT w.id, COALESCE(s.qty,0) AS qty,
                      (SELECT COALESCE(SUM(b.qty_remaining),0) FROM stock_batches b WHERE b.product_id=? AND b.warehouse_id=w.id) AS batched
               FROM warehouses w LEFT JOIN warehouse_stock s ON s.warehouse_id=w.id AND s.product_id=? ORDER BY %s""" % DEFAULT_ORDER,
            (pid, pid))):
        if only is not None and r["id"] != only:
            continue
        q = max(r["qty"] - r["batched"], 0)
        if q:
            out.append((r["id"], q))
    return out


# ---- admin: list / create / update ---------------------------------------------
def list_warehouses(conn):
    return rows(conn.execute(
        """SELECT w.*, COALESCE((SELECT SUM(qty) FROM warehouse_stock s WHERE s.warehouse_id=w.id),0) AS units,
                  (SELECT COUNT(*) FROM warehouse_stock s WHERE s.warehouse_id=w.id AND s.qty>0) AS products,
                  (SELECT COUNT(*) FROM stock_batches b WHERE b.warehouse_id=w.id AND b.qty_remaining>0) AS batches
           FROM warehouses w ORDER BY %s""" % DEFAULT_ORDER))


def save(conn, actor, data, wid=None):
    if wid is not None:                                   # partial update: keep what the request does not mention
        cur_w = conn.execute("SELECT * FROM warehouses WHERE id=?", (wid,)).fetchone()
        if not cur_w:
            raise ApiError(404, "warehouse_not_found", "Warehouse not found")
        data = dict({k: cur_w[k] for k in ("name", "address", "city", "postcode", "phone", "notes")}, **data)
    name = (data.get("name") or "").strip()
    if not name:
        raise ApiError(400, "name_required", "Name is required")
    vals = (name, data.get("address") or None, data.get("city") or None, data.get("postcode") or None,
            data.get("phone") or None, data.get("notes") or None)
    with tx(conn):
        if wid is None:
            cur = conn.execute("INSERT INTO warehouses(name,address,city,postcode,phone,notes,created_at) VALUES(?,?,?,?,?,?,?)",
                               vals + (now_iso(),))
            wid = cur.lastrowid
            set_code(conn, "warehouses", wid, "WH", 2)
        else:
            if not conn.execute("SELECT 1 FROM warehouses WHERE id=?", (wid,)).fetchone():
                raise ApiError(404, "warehouse_not_found", "Warehouse not found")
            conn.execute("UPDATE warehouses SET name=?,address=?,city=?,postcode=?,phone=?,notes=? WHERE id=?", vals + (wid,))
            if "active" in data:
                active = 1 if data["active"] else 0
                w = conn.execute("SELECT * FROM warehouses WHERE id=?", (wid,)).fetchone()
                if not active:
                    if w["is_default"]:
                        raise ApiError(409, "default_warehouse", "The default warehouse cannot be switched off")
                    if _qty_total(conn, wid):
                        raise ApiError(409, "warehouse_not_empty", "Move the stock out of this warehouse first")
                conn.execute("UPDATE warehouses SET active=? WHERE id=?", (active, wid))
            if data.get("is_default"):
                conn.execute("UPDATE warehouses SET is_default=0")
                conn.execute("UPDATE warehouses SET is_default=1, active=1 WHERE id=?", (wid,))
        log_event(conn, actor["id"], "warehouse.save", "warehouse", wid)
    return one(conn.execute("SELECT * FROM warehouses WHERE id=?", (wid,)))


def _qty_total(conn, wid):
    return conn.execute("SELECT COALESCE(SUM(qty),0) FROM warehouse_stock WHERE warehouse_id=?", (wid,)).fetchone()[0]


def stock_of(conn, wid):
    resolve(conn, wid, must_be_active=False)
    heal(conn)
    return rows(conn.execute(
        """SELECT p.id AS product_id, p.sku, p.name, p.sale_unit, s.qty,
                  (SELECT COUNT(*) FROM stock_batches b WHERE b.product_id=p.id AND b.warehouse_id=s.warehouse_id AND b.qty_remaining>0) AS batches
           FROM warehouse_stock s JOIN products p ON p.id=s.product_id WHERE s.warehouse_id=? AND s.qty>0
           ORDER BY p.sku""", (wid,)))


def stock_matrix(conn):
    """{product_id: {warehouse_id: qty}} for the inventory screen."""
    out = {}
    for r in conn.execute("SELECT product_id, warehouse_id, qty FROM warehouse_stock WHERE qty>0"):
        out.setdefault(r["product_id"], {})[r["warehouse_id"]] = r["qty"]
    return out


# ---- transfers ----------------------------------------------------------------------
def _move_batch_piece(conn, batch, qty, to_wid):
    """Move `qty` units of one batch to another warehouse; a partial move splits the batch."""
    if qty == batch["qty_remaining"]:
        conn.execute("UPDATE stock_batches SET warehouse_id=? WHERE id=?", (to_wid, batch["id"]))
        return batch["id"]
    conn.execute("UPDATE stock_batches SET qty_remaining=qty_remaining-? WHERE id=?", (qty, batch["id"]))
    cur = conn.execute(
        """INSERT INTO stock_batches(product_id,receipt_id,container_id,batch_no,expiry_date,qty_received,qty_remaining,
                                     unit_cost_p,received_at,warehouse_id) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (batch["product_id"], batch["receipt_id"], batch["container_id"], batch["batch_no"], batch["expiry_date"], qty, qty,
         batch["unit_cost_p"], batch["received_at"], to_wid))
    return cur.lastrowid


def transfer(conn, actor, from_id, to_id, items, note=None):
    from inventory import balance, move          # local import: inventory imports this module
    src, dst = resolve(conn, from_id), resolve(conn, to_id)
    if src == dst:
        raise ApiError(400, "same_warehouse", "Choose two different warehouses")
    merged = []
    for it in items or []:
        try:
            pid, qty = whole(it["product_id"]), whole(it["qty"])
            bid = int(it["batch_id"]) if it.get("batch_id") else None
        except (KeyError, TypeError, ValueError):
            raise ApiError(400, "invalid_item", "Each line needs product_id and qty")
        if qty <= 0:
            raise ApiError(400, "invalid_qty", "Quantity must be positive")
        merged.append((pid, qty, bid))
    if not merged:
        raise ApiError(400, "no_items", "Add at least one line")
    with tx(conn):
        names = {r["id"]: r["name"] for r in conn.execute("SELECT id,name FROM warehouses WHERE id IN (?,?)", (src, dst))}
        cur = conn.execute("INSERT INTO stock_transfers(from_wh_id,to_wh_id,note,by_account_id,created_at) VALUES(?,?,?,?,?)",
                           (src, dst, note or None, actor["id"], now_iso()))
        tid = cur.lastrowid
        code = set_code(conn, "stock_transfers", tid, "TR")
        for pid, qty, bid in merged:
            if not conn.execute("SELECT 1 FROM products WHERE id=?", (pid,)).fetchone():
                raise ApiError(404, "product_not_found", "Unknown product %s" % pid)
            balance(conn, pid)
            sync(conn, pid)
            have = _qty(conn, src, pid)
            if qty > have:
                raise ApiError(409, "transfer_short", "Only %d available in the source warehouse" % have, product_id=pid, available=have)
            pieces = []                                   # (batch_id | None, qty)
            if bid:
                b = one(conn.execute("SELECT * FROM stock_batches WHERE id=? AND product_id=?", (bid, pid)))
                if not b or b["warehouse_id"] != src:
                    raise ApiError(404, "batch_not_found", "That batch is not in the source warehouse")
                if qty > b["qty_remaining"]:
                    raise ApiError(409, "batch_short", "Only %d left in this batch" % b["qty_remaining"], remaining=b["qty_remaining"])
                pieces.append((b, qty))
            else:
                left = qty
                for b in rows(conn.execute(
                        "SELECT * FROM stock_batches WHERE product_id=? AND warehouse_id=? AND qty_remaining>0 "
                        "ORDER BY expiry_date IS NULL, expiry_date, id", (pid, src))):
                    take = min(left, b["qty_remaining"])
                    pieces.append((b, take))
                    left -= take
                    if left <= 0:
                        break
                if left > 0:
                    pieces.append((None, left))           # untracked units
            for b, q in pieces:
                new_bid = _move_batch_piece(conn, b, q, dst) if b else None
                conn.execute("INSERT INTO stock_transfer_items(transfer_id,product_id,qty,batch_id) VALUES(?,?,?,?)",
                             (tid, pid, q, new_bid))
            sub(conn, src, pid, qty)
            add(conn, dst, pid, qty)
            move(conn, pid, "transfer", 0, 0, "transfer", tid, "%s → %s" % (names[src], names[dst]), actor["id"])
        log_event(conn, actor["id"], "stock.transfer", "stock_transfer", tid, lines=len(merged), frm=src, to=dst)
    return get_transfer(conn, tid)


def get_transfer(conn, tid):
    t = one(conn.execute(
        """SELECT t.*, f.name AS from_name, w.name AS to_name, a.name AS by_name FROM stock_transfers t
           JOIN warehouses f ON f.id=t.from_wh_id JOIN warehouses w ON w.id=t.to_wh_id LEFT JOIN accounts a ON a.id=t.by_account_id
           WHERE t.id=?""", (tid,)))
    if not t:
        raise ApiError(404, "transfer_not_found", "Transfer not found")
    t["items"] = rows(conn.execute(
        """SELECT i.*, p.sku, p.name, b.batch_no, b.expiry_date FROM stock_transfer_items i JOIN products p ON p.id=i.product_id
           LEFT JOIN stock_batches b ON b.id=i.batch_id WHERE i.transfer_id=? ORDER BY i.id""", (tid,)))
    return t


def list_transfers(conn, limit=100):
    return rows(conn.execute(
        """SELECT t.*, f.name AS from_name, w.name AS to_name, a.name AS by_name,
                  (SELECT COALESCE(SUM(qty),0) FROM stock_transfer_items i WHERE i.transfer_id=t.id) AS units,
                  (SELECT COUNT(DISTINCT product_id) FROM stock_transfer_items i WHERE i.transfer_id=t.id) AS products
           FROM stock_transfers t JOIN warehouses f ON f.id=t.from_wh_id JOIN warehouses w ON w.id=t.to_wh_id
           LEFT JOIN accounts a ON a.id=t.by_account_id ORDER BY t.id DESC LIMIT ?""", (limit,)))
