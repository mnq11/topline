"""Container / shipment costing: goods cost + freight, duty, clearance ... = landed cost per sale unit.

The extra costs are shared over the lines either by value (default) or by quantity. Shares are whole pence and always add
up exactly to the total (largest-remainder), so the books never drift by a penny. Receiving a container posts the stock
as one receipt with one batch per line carrying the landed unit cost."""
from db import ApiError, whole, log_event, now_iso, one, rows, set_code, today, tx
from inventory import _norm_line, parse_date, post_receipt

KINDS = ("freight", "duty", "clearance", "insurance", "port", "transport", "other")


def _int(v, what, minimum=0):
    try:
        n = whole(v)
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_number", "%s must be a whole number" % what)
    if n < minimum:
        raise ApiError(400, "invalid_number", "%s is too small" % what)
    return n


def allocate(amounts, weights):
    """Split `amounts` (an int) over `weights` with the largest-remainder method. Returns a list of ints summing to amounts."""
    total_w = sum(weights)
    if not weights:
        return []
    if total_w <= 0:
        weights, total_w = [1] * len(weights), len(weights)
    base = [amounts * w // total_w for w in weights]
    rest = amounts - sum(base)
    order = sorted(range(len(weights)), key=lambda i: (-((amounts * weights[i]) % total_w), i))
    for i in order[:rest]:
        base[i] += 1
    return base


def compute(items, costs, basis="value"):
    """Pure function used by the preview, the save and the tests.
    items: [{qty, unit_cost_p}], costs: [{amount_p}]. Returns lines with alloc_p / landed_total_p / landed_unit_p plus totals."""
    extra = sum(c["amount_p"] for c in costs)
    goods = [i["qty"] * i["unit_cost_p"] for i in items]
    weights = goods if basis == "value" and sum(goods) > 0 else [i["qty"] for i in items]
    shares = allocate(extra, weights)
    lines = []
    for i, g, a in zip(items, goods, shares):
        landed = g + a
        lines.append({"goods_p": g, "alloc_p": a, "landed_total_p": landed,
                      "landed_unit_p": (landed * 2 + i["qty"]) // (2 * i["qty"]),     # round half up
                      "uplift_pct": round(a * 100.0 / g, 1) if g else None})
    return {"lines": lines, "goods_p": sum(goods), "extra_p": extra, "landed_p": sum(goods) + extra,
            "units": sum(i["qty"] for i in items)}


def _clean(data, conn):
    items, costs = [], []
    for it in data.get("items") or []:
        n = _norm_line(dict(it, unit_cost_p=it.get("unit_cost_p") if it.get("unit_cost_p") not in (None, "") else 0))
        if not conn.execute("SELECT 1 FROM products WHERE id=?", (n["product_id"],)).fetchone():
            raise ApiError(404, "product_not_found", "Unknown product %s" % n["product_id"])
        items.append(n)
    if not items:
        raise ApiError(400, "no_items", "Add at least one product line")
    for c in data.get("costs") or []:
        if c.get("amount_p") in (None, "", 0, "0"):
            continue
        kind = c.get("kind") or "other"
        if kind not in KINDS:
            raise ApiError(400, "invalid_cost_kind", "Unknown cost type")
        costs.append({"kind": kind, "amount_p": _int(c.get("amount_p"), "Cost amount"), "note": (c.get("note") or "").strip() or None})
    basis = data.get("alloc_basis") or "value"
    if basis not in ("value", "qty"):
        raise ApiError(400, "invalid_basis", "Allocation basis must be value or qty")
    return items, costs, basis


def preview(conn, data):
    items, costs, basis = _clean(data, conn)
    res = compute(items, costs, basis)
    for line, it in zip(res["lines"], items):
        line["product_id"] = it["product_id"]
    return res


def _save_children(conn, cid, items, costs, calc):
    conn.execute("DELETE FROM container_items WHERE container_id=?", (cid,))
    conn.execute("DELETE FROM container_costs WHERE container_id=?", (cid,))
    for it, ln in zip(items, calc["lines"]):
        conn.execute(
            """INSERT INTO container_items(container_id,product_id,qty,unit_cost_p,batch_no,expiry_date,alloc_p,landed_total_p,landed_unit_p)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (cid, it["product_id"], it["qty"], it["unit_cost_p"], it["batch_no"], it["expiry_date"], ln["alloc_p"],
             ln["landed_total_p"], ln["landed_unit_p"]))
    for c in costs:
        conn.execute("INSERT INTO container_costs(container_id,kind,amount_p,note) VALUES(?,?,?,?)", (cid, c["kind"], c["amount_p"], c["note"]))


def save(conn, actor, data, cid=None):
    items, costs, basis = _clean(data, conn)
    calc = compute(items, costs, basis)
    arrival = parse_date(data.get("arrival_date"), "arrival_date")
    with tx(conn):
        if cid:
            cur = one(conn.execute("SELECT * FROM containers WHERE id=?", (cid,)))
            if not cur:
                raise ApiError(404, "container_not_found", "Container not found")
            if cur["status"] != "draft":
                raise ApiError(409, "container_received", "A received container can no longer be edited")
            conn.execute("UPDATE containers SET supplier=?, reference=?, arrival_date=?, alloc_basis=?, note=? WHERE id=?",
                         (data.get("supplier") or None, data.get("reference") or None, arrival, basis, data.get("note") or None, cid))
        else:
            c = conn.execute(
                "INSERT INTO containers(supplier,reference,arrival_date,alloc_basis,note,by_account_id,created_at) VALUES(?,?,?,?,?,?,?)",
                (data.get("supplier") or None, data.get("reference") or None, arrival, basis, data.get("note") or None, actor["id"], now_iso()))
            cid = c.lastrowid
            set_code(conn, "containers", cid, "CT", 4)
        _save_children(conn, cid, items, costs, calc)
        log_event(conn, actor["id"], "container.save", "container", cid, lines=len(items), extra_p=calc["extra_p"])
    return get(conn, cid)


def get(conn, cid):
    c = one(conn.execute(
        """SELECT c.*, r.code AS receipt_code, a.name AS by_name FROM containers c LEFT JOIN stock_receipts r ON r.id=c.receipt_id
           LEFT JOIN accounts a ON a.id=c.by_account_id WHERE c.id=?""", (cid,)))
    if not c:
        raise ApiError(404, "container_not_found", "Container not found")
    c["items"] = rows(conn.execute(
        """SELECT i.*, p.sku, p.name, p.sale_unit, i.qty*i.unit_cost_p AS goods_p FROM container_items i
           JOIN products p ON p.id=i.product_id WHERE i.container_id=? ORDER BY i.id""", (cid,)))
    c["costs"] = rows(conn.execute("SELECT * FROM container_costs WHERE container_id=? ORDER BY id", (cid,)))
    c["goods_p"] = sum(i["goods_p"] for i in c["items"])
    c["extra_p"] = sum(x["amount_p"] for x in c["costs"])
    c["landed_p"] = c["goods_p"] + c["extra_p"]
    c["units"] = sum(i["qty"] for i in c["items"])
    return c


def list_all(conn):
    return rows(conn.execute(
        """SELECT c.id, c.code, c.supplier, c.reference, c.arrival_date, c.status, c.created_at, c.received_at,
                  (SELECT COUNT(*) FROM container_items i WHERE i.container_id=c.id) AS lines,
                  (SELECT COALESCE(SUM(qty),0) FROM container_items i WHERE i.container_id=c.id) AS units,
                  (SELECT COALESCE(SUM(qty*unit_cost_p),0) FROM container_items i WHERE i.container_id=c.id) AS goods_p,
                  (SELECT COALESCE(SUM(amount_p),0) FROM container_costs x WHERE x.container_id=c.id) AS extra_p
           FROM containers c ORDER BY c.id DESC LIMIT 200"""))


def delete(conn, actor, cid):
    with tx(conn):
        c = one(conn.execute("SELECT status FROM containers WHERE id=?", (cid,)))
        if not c:
            raise ApiError(404, "container_not_found", "Container not found")
        if c["status"] != "draft":
            raise ApiError(409, "container_received", "A received container cannot be deleted")
        conn.execute("DELETE FROM containers WHERE id=?", (cid,))
        log_event(conn, actor["id"], "container.delete", "container", cid)
    return {"ok": True}


def receive(conn, actor, cid):
    """Post the container to stock at landed cost. One receipt, one batch per line; waiting back-orders are filled."""
    with tx(conn):
        c = get(conn, cid)
        if c["status"] != "draft":
            raise ApiError(409, "container_received", "This container is already received")
        if not c["items"]:
            raise ApiError(400, "no_items", "Add at least one product line")
        lines = []
        for i in c["items"]:
            if i["expiry_date"] and i["expiry_date"] < today():
                raise ApiError(400, "expired_batch", "Batch expiry date is in the past", product_id=i["product_id"])
            lines.append({"product_id": i["product_id"], "qty": i["qty"], "unit_cost_p": i["landed_unit_p"],
                          "expiry_date": i["expiry_date"], "batch_no": i["batch_no"] or c["code"]})
        res = post_receipt(conn, actor, lines, c["reference"] or c["code"], "Container %s" % c["code"], container_id=cid)
        conn.execute("UPDATE containers SET status='received', receipt_id=?, received_at=? WHERE id=?", (res["id"], now_iso(), cid))
        log_event(conn, actor["id"], "container.receive", "container", cid, receipt=res["code"], landed_p=c["landed_p"])
    return dict(res, container=get(conn, cid))
