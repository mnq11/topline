"""A customer fills a basket and sends it to the distributor (or the company). Nothing is reserved until that person turns it into an order."""
import json

from catalog import list_products
from db import ApiError, admin_ids, log_event, notify_many, now_iso, one, rows, set_code, tx
from orders import _merge


def _scope(actor):
    if actor["role"] == "admin":
        return "1=1", []
    if actor["role"] == "distributor":
        return "cu.created_by_id=?", [actor["id"]]
    return "q.customer_id=?", [actor["id"]]


def _view(conn, r, names):
    r["items"] = [dict(i, **names.get(i["product_id"], {"sku": "?", "name": "?"})) for i in json.loads(r["items"])]
    return r


def listing(conn, actor, status=None):
    where, args = _scope(actor)
    if status:
        where += " AND q.status=?"
        args.append(status)
    names = {p["id"]: {"sku": p["sku"], "name": p["name"]} for p in conn.execute("SELECT id, sku, name FROM products")}
    return [_view(conn, r, names) for r in rows(conn.execute(
        """SELECT q.*, cu.name AS customer_name, cu.business_name AS customer_business, r.code AS reservation_code FROM order_requests q
           JOIN accounts cu ON cu.id=q.customer_id LEFT JOIN reservations r ON r.id=q.reservation_id WHERE %s ORDER BY q.id DESC LIMIT 100""" % where, args))]


def create(conn, actor, items, note=None):
    merged = _merge(items)
    if len(merged) > 200:
        raise ApiError(400, "invalid_item", "Too many lines")
    seen = {p["id"]: p for p in list_products(conn, actor)}
    for pid, qty in merged.items():
        p = seen.get(pid)
        if not p:
            raise ApiError(400, "product_unavailable", "Product %s is not available" % pid)
        if qty < p["min_order_qty"]:
            raise ApiError(400, "below_min_order", "Minimum order for %s is %d" % (p["name"], p["min_order_qty"]), product_id=pid, min_order_qty=p["min_order_qty"])
    with tx(conn):
        if conn.execute("SELECT COUNT(*) FROM order_requests WHERE customer_id=? AND status='new'", (actor["id"],)).fetchone()[0] >= 10:
            raise ApiError(409, "too_many_requests", "Several of your requests are still waiting for an answer")
        rid = conn.execute("INSERT INTO order_requests(customer_id,items,note,created_at) VALUES(?,?,?,?)",
                           (actor["id"], json.dumps([{"product_id": k, "qty": v} for k, v in merged.items()]), str(note or "").strip()[:500] or None, now_iso())).lastrowid
        code = set_code(conn, "order_requests", rid, "RQ")
        boss = conn.execute("SELECT id, role, status FROM accounts WHERE id=?", (actor["created_by_id"],)).fetchone()
        to = [boss["id"]] if boss and boss["role"] == "distributor" and boss["status"] == "active" else admin_ids(conn)
        notify_many(conn, to, "order_request", {"code": code, "from": actor["business_name"] or actor["name"], "n": len(merged)}, "#/orders")
        log_event(conn, actor["id"], "order_request.create", "order_request", rid)
    return {"id": rid, "code": code}


def close(conn, actor, rid):
    """Customer withdraws it, or the distributor / administrator declines it."""
    where, args = _scope(actor)
    with tx(conn):
        r = one(conn.execute("SELECT q.* FROM order_requests q JOIN accounts cu ON cu.id=q.customer_id WHERE q.id=? AND " + where, [rid] + args))
        if not r:
            raise ApiError(404, "not_found", "Request not found")
        if r["status"] != "new":
            raise ApiError(409, "bad_status", "This request was already handled")
        mine = actor["role"] == "customer"
        conn.execute("UPDATE order_requests SET status=?, handled_by=?, handled_at=? WHERE id=?", ("cancelled" if mine else "rejected", actor["id"], now_iso(), rid))
        if not mine:
            notify_many(conn, [r["customer_id"]], "order_request_rejected", {"code": r["code"]}, "#/orders")
    return {"ok": True}
