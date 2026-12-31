"""Container / shipment costing: goods cost + freight, duty, clearance ... = landed cost per sale unit.

Goods and each cost can be in their own currency; one saved exchange rate per currency turns them into pounds. Approved expenses
linked to the container join its costs by themselves until it is received.

The extra costs are shared over the lines either by value (default) or by quantity. Shares are whole pence and always add
up exactly to the total (largest-remainder), so the books never drift by a penny. Receiving a container posts the stock
as one receipt with one batch per line carrying the landed unit cost."""
import json

import fx
from db import ApiError, whole, log_event, now_iso, one, rows, set_code, today, tx
from expenses import CATEGORIES
from inventory import _norm_line, parse_date, post_receipt
from xlsxio import HEADER, write_xlsx

KINDS = ("freight", "duty", "clearance", "insurance", "port", "transport", "loading", "storage", "other")
SHIPPING = ("freight",)            # shown apart from every other cost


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


def _pct(part, base):
    return round(part * 100.0 / base, 1) if base else None


def compute(items, costs, basis="value"):
    """Pure function used by the preview, the save and the tests.
    items: [{qty, unit_cost_p, goods_p?, sell_price_p?}], costs: [{amount_p}]. Returns lines with alloc_p / landed_total_p / landed_unit_p,
    the planned profit per line (selling price ex VAT minus landed cost) and the totals."""
    ship = sum(c["amount_p"] for c in costs if c.get("kind") in SHIPPING)
    extra = sum(c["amount_p"] for c in costs)
    goods = [i["goods_p"] if i.get("goods_p") is not None else i["qty"] * i["unit_cost_p"] for i in items]
    weights = goods if basis == "value" and sum(goods) > 0 else [i["qty"] for i in items]
    ships, others = allocate(ship, weights), allocate(extra - ship, weights)
    lines, revenue, profit = [], 0, 0
    for i, g, sh, ot in zip(items, goods, ships, others):
        a = sh + ot
        landed, qty, sell = g + a, i["qty"], i.get("sell_price_p")
        bp = i.get("sell_disc_bp") or 0
        ln = {"goods_p": g, "alloc_p": a, "ship_p": sh, "other_p": ot, "ship_unit_p": (sh * 2 + qty) // (2 * qty), "sell_disc_bp": bp, "sell_net_p": None, "markup_pct": None, "landed_total_p": landed,
              "landed_unit_p": (landed * 2 + qty) // (2 * qty),     # round half up
              "uplift_pct": _pct(a, g), "sell_price_p": sell, "revenue_p": None, "profit_p": None, "profit_unit_p": None, "margin_pct": None}
        if sell is not None:
            ln["revenue_p"] = qty * sell - (qty * sell * bp + 5000) // 10000
            ln["sell_net_p"] = sell - (sell * bp + 5000) // 10000
            ln["markup_pct"] = _pct(ln["revenue_p"] - landed, landed)
            ln["profit_p"] = ln["revenue_p"] - landed
            ln["profit_unit_p"] = ln["sell_net_p"] - ln["landed_unit_p"]
            ln["margin_pct"] = _pct(ln["profit_p"], ln["revenue_p"])
            revenue += ln["revenue_p"]
            profit += ln["profit_p"]
        lines.append(ln)
    return {"lines": lines, "goods_p": sum(goods), "extra_p": extra, "ship_p": ship, "other_p": extra - ship, "landed_p": sum(goods) + extra,
            "markup_pct": _pct(profit, sum(goods) + extra) if revenue else None, "units": sum(i["qty"] for i in items),
            "uplift_pct": _pct(extra, sum(goods)), "revenue_p": revenue, "profit_p": profit, "margin_pct": _pct(profit, revenue)}


def _rates(data, needed):
    """{currency: Decimal} for every foreign currency used; `data['fx']` = {USD: {rate, source, rate_date}}."""
    given, out, keep = data.get("fx") or {}, {"GBP": None}, {}
    if not isinstance(given, dict):
        raise ApiError(400, "invalid_rate", "fx must be an object")
    for cur in sorted(needed - {"GBP"}):
        r = given.get(cur)
        r = r if isinstance(r, dict) else {"rate": r}
        if r.get("rate") in (None, ""):
            raise ApiError(400, "fx_rate_required", "Enter the exchange rate for %s" % cur, currency=cur)
        out[cur] = fx.parse_rate(r["rate"])
        keep[cur] = {"rate": fx.text(out[cur]), "source": "live" if r.get("source") == "live" else "manual", "rate_date": parse_date(r.get("rate_date"), "rate_date")}
    return out, keep


def _orig(d, orig_key, pence_key, what, cur):
    """Amount in thousandths of its own currency; plain pence are accepted for GBP."""
    if d.get(orig_key) not in (None, ""):
        n = _int(d[orig_key], what)
    elif cur != "GBP":
        raise ApiError(400, "invalid_number", "%s is required in %s" % (what, cur))
    else:
        n = _int(d.get(pence_key) or 0, what) * 10
    if n > 10 ** 13:
        raise ApiError(400, "invalid_number", "%s is too large" % what)
    return n


def _clean(data, conn):
    items, costs = [], []
    if not isinstance(data.get("items") or [], list) or not isinstance(data.get("costs") or [], list):
        raise ApiError(400, "invalid_item", "items and costs must be lists")
    goods_cur = fx.currency(data.get("goods_currency"))
    raw_costs = [c for c in data.get("costs") or [] if c.get("amount_p") not in (None, "", 0, "0") or c.get("amount_orig_m") not in (None, "", 0, "0")]
    for c in raw_costs:
        c["currency"] = fx.currency(c.get("currency"))
    rates, keep = _rates(data, ({goods_cur} if data.get("items") or not data.get("form") else set()) | {c["currency"] for c in raw_costs})
    for it in data.get("items") or []:
        n = _norm_line(dict(it, unit_cost_p=0))
        p = conn.execute("SELECT base_price_p FROM products WHERE id=?", (n["product_id"],)).fetchone()
        if not p:
            raise ApiError(404, "product_not_found", "Unknown product %s" % n["product_id"])
        orig = _orig(it, "unit_cost_orig_m", "unit_cost_p", "Unit cost", goods_cur)
        rate = rates[goods_cur] or 1
        n.update(unit_cost_orig_m=orig, unit_cost_p=fx.to_pence(orig, rate), goods_p=fx.to_pence(orig, rate, n["qty"]))
        sell = it.get("sell_price_p")
        n["sell_price_p"] = p["base_price_p"] if sell in (None, "") else _int(sell, "Selling price")
        n["sell_disc_bp"] = _int(it.get("sell_disc_bp") or 0, "Discount")
        if n["sell_disc_bp"] > 10000:
            raise ApiError(400, "invalid_discount", "The discount cannot be more than 100%")
        items.append(n)
    if not items and not data.get("form"):
        raise ApiError(400, "no_items", "Add at least one product line")
    for c in raw_costs:
        kind = c.get("kind") or "other"
        if kind not in KINDS:
            raise ApiError(400, "invalid_cost_kind", "Unknown cost type")
        orig = _orig(c, "amount_orig_m", "amount_p", "Cost amount", c["currency"])
        costs.append({"kind": kind, "currency": c["currency"], "amount_orig_m": orig, "amount_p": fx.to_pence(orig, rates[c["currency"]] or 1),
                      "note": str(c.get("note") or "").strip() or None})
    basis = data.get("alloc_basis") or "value"
    if basis not in ("value", "qty"):
        raise ApiError(400, "invalid_basis", "Allocation basis must be value or qty")
    return items, costs, basis, goods_cur, keep


def expense_costs(conn, cid):
    """Approved expenses linked to this container, as cost lines. They follow the Expenses section until the container is received."""
    if not cid:
        return []
    return [{"kind": CATEGORIES.get(e["category"], "other"), "amount_p": e["cost_p"], "currency": e["currency"], "note": e["vendor"], "expense_id": e["id"],
             "expense_code": e["code"], "amount_orig_m": (e["total_c"] - e["vat_c"] if e["cost_p"] == e["net_p"] else e["total_c"]) * 10}
            for e in rows(conn.execute("SELECT * FROM expenses WHERE container_id=? AND status='approved' ORDER BY id", (cid,)))]


def preview(conn, data):
    items, costs, basis, _cur, _fx = _clean(data, conn)
    linked = []
    if data.get("id"):
        c = conn.execute("SELECT status FROM containers WHERE id=?", (_int(data["id"], "id"),)).fetchone()
        linked = expense_costs(conn, data["id"]) if c and c["status"] == "draft" else []
    res = compute(items, costs + linked, basis)
    for line, it in zip(res["lines"], items):
        line.update(product_id=it["product_id"], unit_cost_p=it["unit_cost_p"])
    res["costs"] = [{"amount_p": c["amount_p"]} for c in costs]
    res["expenses_p"] = sum(c["amount_p"] for c in linked)
    return res


def _save_children(conn, cid, items, costs, calc, rates):
    conn.execute("DELETE FROM container_items WHERE container_id=?", (cid,))
    conn.execute("DELETE FROM container_costs WHERE container_id=?", (cid,))
    conn.execute("DELETE FROM container_fx WHERE container_id=?", (cid,))
    for it, ln in zip(items, calc["lines"]):
        conn.execute(
            """INSERT INTO container_items(container_id,product_id,qty,unit_cost_p,batch_no,expiry_date,alloc_p,landed_total_p,landed_unit_p,
                                           unit_cost_orig_m,goods_p,sell_price_p,sell_disc_bp) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (cid, it["product_id"], it["qty"], it["unit_cost_p"], it["batch_no"], it["expiry_date"], ln["alloc_p"],
             ln["landed_total_p"], ln["landed_unit_p"], it["unit_cost_orig_m"], it["goods_p"], it["sell_price_p"], it["sell_disc_bp"]))
    for c in costs:
        conn.execute("INSERT INTO container_costs(container_id,kind,amount_p,note,currency,amount_orig_m) VALUES(?,?,?,?,?,?)",
                     (cid, c["kind"], c["amount_p"], c["note"], c["currency"], c["amount_orig_m"]))
    for cur, r in rates.items():
        conn.execute("INSERT INTO container_fx(container_id,currency,rate,source,rate_date) VALUES(?,?,?,?,?)", (cid, cur, r["rate"], r["source"], r["rate_date"]))


def _form(data):
    """What was typed, for a draft that is not complete yet. Only the lines that are ready are sent as items and costs."""
    f = data.get("form")
    if f in (None, ""):
        return None
    text = json.dumps(f, ensure_ascii=False)
    if not isinstance(f, dict) or not all(isinstance(f.get(k) or [], list) and all(isinstance(x, dict) for x in f.get(k) or []) for k in ("lines", "costs")) or len(text) > 200000:
        raise ApiError(400, "invalid_item", "form must be an object with lines and costs")
    return text


def save(conn, actor, data, cid=None):
    """Save a draft. With `form` it may be incomplete; it is then kept, but cannot be received or priced from."""
    form = _form(data)
    items, costs, basis, goods_cur, rates = _clean(data, conn)
    arrival = parse_date(data.get("arrival_date"), "arrival_date")
    with tx(conn):
        calc = compute(items, costs + expense_costs(conn, cid), basis)
        if cid:
            cur = one(conn.execute("SELECT * FROM containers WHERE id=?", (cid,)))
            if not cur:
                raise ApiError(404, "container_not_found", "Container not found")
            if cur["status"] != "draft":
                raise ApiError(409, "container_received", "A received container can no longer be edited")
            conn.execute("UPDATE containers SET supplier=?, reference=?, arrival_date=?, alloc_basis=?, note=?, goods_currency=?, form=? WHERE id=?",
                         (data.get("supplier") or None, data.get("reference") or None, arrival, basis, data.get("note") or None, goods_cur, form, cid))
        else:
            c = conn.execute(
                "INSERT INTO containers(supplier,reference,arrival_date,alloc_basis,note,goods_currency,form,by_account_id,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (data.get("supplier") or None, data.get("reference") or None, arrival, basis, data.get("note") or None, goods_cur, form, actor["id"], now_iso()))
            cid = c.lastrowid
            set_code(conn, "containers", cid, "CT", 4)
        _save_children(conn, cid, items, costs, calc, rates)
        log_event(conn, actor["id"], "container.save", "container", cid, lines=len(items), extra_p=calc["extra_p"])
    return get(conn, cid)


def get(conn, cid):
    c = one(conn.execute(
        """SELECT c.*, r.code AS receipt_code, a.name AS by_name FROM containers c LEFT JOIN stock_receipts r ON r.id=c.receipt_id
           LEFT JOIN accounts a ON a.id=c.by_account_id WHERE c.id=?""", (cid,)))
    if not c:
        raise ApiError(404, "container_not_found", "Container not found")
    c["form"] = json.loads(c["form"]) if c["form"] else None
    c["items"] = rows(conn.execute(
        """SELECT i.*, p.sku, p.name, p.sale_unit, p.units_per_carton, p.base_price_p FROM container_items i
           JOIN products p ON p.id=i.product_id WHERE i.container_id=? ORDER BY i.id""", (cid,)))
    for i in c["items"]:                                   # rows saved before foreign currency existed
        i["goods_p"] = i["qty"] * i["unit_cost_p"] if i["goods_p"] is None else i["goods_p"]
        i["unit_cost_orig_m"] = i["unit_cost_p"] * 10 if i["unit_cost_orig_m"] is None else i["unit_cost_orig_m"]
        i["sell_price_p"] = i["base_price_p"] if i["sell_price_p"] is None else i["sell_price_p"]
    saved = rows(conn.execute("SELECT x.*, e.code AS expense_code FROM container_costs x LEFT JOIN expenses e ON e.id=x.expense_id WHERE x.container_id=? ORDER BY x.id", (cid,)))
    for x in saved:
        x["amount_orig_m"] = x["amount_p"] * 10 if x["amount_orig_m"] is None else x["amount_orig_m"]
    linked = expense_costs(conn, cid)
    if c["status"] == "draft":
        c["costs"], c["expenses"], late = saved, linked, []
    else:                                                   # the costs are frozen in the stock; anything approved afterwards is shown on its own
        done = {x["expense_id"] for x in saved}
        c["costs"], c["expenses"] = [x for x in saved if not x["expense_id"]], [x for x in saved if x["expense_id"]]
        late = [x for x in linked if x["expense_id"] not in done]
    calc = compute(c["items"], c["costs"] + c["expenses"], c["alloc_basis"])
    for i, ln in zip(c["items"], calc["lines"]):
        i.update(ln)
    c.update({k: calc[k] for k in ("goods_p", "extra_p", "ship_p", "other_p", "landed_p", "units", "uplift_pct", "revenue_p")})
    c["late_expenses"], c["late_p"] = late, sum(x["amount_p"] for x in late)
    c["profit_p"] = calc["profit_p"] - c["late_p"]
    c["margin_pct"], c["markup_pct"] = _pct(c["profit_p"], c["revenue_p"]), _pct(c["profit_p"], c["landed_p"] + c["late_p"])
    c["fx"] = {r["currency"]: {"rate": r["rate"], "source": r["source"], "rate_date": r["rate_date"]} for r in conn.execute("SELECT * FROM container_fx WHERE container_id=?", (cid,))}
    p = one(conn.execute("SELECT COUNT(*) AS n, COALESCE(SUM(cost_p),0) AS p FROM expenses WHERE container_id=? AND status='pending'", (cid,)))
    c["pending_expenses"], c["pending_expenses_p"] = p["n"], p["p"]
    return c


def apply_prices(conn, actor, cid):
    """Copy the planned selling prices of a container to the catalogue's standard prices."""
    with tx(conn):
        c = get(conn, cid)
        if c["form"]:
            raise ApiError(409, "container_incomplete", "Complete every line first")
        n = 0
        for i in c["items"]:
            if i["sell_price_p"] and i["sell_price_p"] != i["base_price_p"]:
                conn.execute("UPDATE products SET base_price_p=?, price_confirmed=1 WHERE id=?", (i["sell_price_p"], i["product_id"]))
                log_event(conn, actor["id"], "product.price", "product", i["product_id"], before_p=i["base_price_p"], after_p=i["sell_price_p"], container=c["code"])
                n += 1
    return {"updated": n}


def sheet(conn, cid):
    """The whole calculation as an Excel sheet."""
    c = get(conn, cid)
    cur = c["goods_currency"]
    head = ["SKU", "Product", "Qty", "Unit cost %s" % cur, "Unit cost GBP", "Goods GBP", "Shipping GBP", "Other costs GBP", "Added %", "Landed total GBP", "Landed unit GBP", "Selling price GBP", "Discount %", "Revenue GBP", "Net profit GBP", "Markup %", "Margin %"]
    g = lambda p: None if p is None else p / 100
    body = [[i["sku"], i["name"], i["qty"], i["unit_cost_orig_m"] / 1000, g(i["unit_cost_p"]), g(i["goods_p"]), g(i["ship_p"]), g(i["other_p"]), i["uplift_pct"], g(i["landed_total_p"]), g(i["landed_unit_p"]),
             g(i["sell_price_p"]), i["sell_disc_bp"] / 100, g(i["revenue_p"]), g(i["profit_p"]), i["markup_pct"], i["margin_pct"]] for i in c["items"]]
    body.append(["", "TOTAL", c["units"], None, None, g(c["goods_p"]), g(c["ship_p"]), g(c["other_p"]), c["uplift_pct"], g(c["landed_p"]), None, None, None, g(c["revenue_p"]), g(c["profit_p"] + c["late_p"]), None, None])
    costs = [[x["kind"], x.get("note") or "", x.get("expense_code") or "", x["currency"], x["amount_orig_m"] / 1000, g(x["amount_p"])] for x in c["costs"] + c["expenses"] + c["late_expenses"]]
    fxr = [["Exchange rate (GBP for 1 %s)" % k, v["rate"], v["source"], v["rate_date"] or ""] for k, v in c["fx"].items()]
    return c["code"], write_xlsx([
        {"name": "Products", "rows": [[(x, HEADER) for x in head]] + body, "widths": [10, 36, 8, 12, 12, 12, 13, 13, 9, 14, 13, 14, 10, 13, 13, 10, 10], "header": True},
        {"name": "Costs", "rows": [[(x, HEADER) for x in ("Type", "Note", "Expense", "Currency", "Amount", "Amount GBP")]] + costs + [[]] + fxr, "widths": [30, 30, 12, 12, 14, 14]}])


def list_all(conn):
    return rows(conn.execute(
        """SELECT c.id, c.code, c.supplier, c.reference, c.arrival_date, c.status, c.form IS NOT NULL AS incomplete, c.created_at, c.received_at,
                  (SELECT COUNT(*) FROM container_items i WHERE i.container_id=c.id) AS lines,
                  (SELECT COALESCE(SUM(qty),0) FROM container_items i WHERE i.container_id=c.id) AS units,
                  (SELECT COALESCE(SUM(COALESCE(goods_p,qty*unit_cost_p)),0) FROM container_items i WHERE i.container_id=c.id) AS goods_p,
                  (SELECT COALESCE(SUM(amount_p),0) FROM container_costs x WHERE x.container_id=c.id)
                  + CASE WHEN c.status='draft' THEN (SELECT COALESCE(SUM(cost_p),0) FROM expenses e WHERE e.container_id=c.id AND e.status='approved') ELSE 0 END AS extra_p
           FROM containers c ORDER BY c.id DESC LIMIT 200"""))


def delete(conn, actor, cid):
    with tx(conn):
        c = one(conn.execute("SELECT status FROM containers WHERE id=?", (cid,)))
        if not c:
            raise ApiError(404, "container_not_found", "Container not found")
        if c["status"] != "draft":
            raise ApiError(409, "container_received", "A received container cannot be deleted")
        if conn.execute("SELECT 1 FROM expenses WHERE container_id=? AND status='approved'", (cid,)).fetchone():
            raise ApiError(409, "container_has_expenses", "Approved expenses are linked to this container")
        conn.execute("UPDATE expenses SET container_id=NULL WHERE container_id=?", (cid,))
        conn.execute("DELETE FROM containers WHERE id=?", (cid,))
        log_event(conn, actor["id"], "container.delete", "container", cid)
    return {"ok": True}


def receive(conn, actor, cid):
    """Post the container to stock at landed cost. One receipt, one batch per line; waiting back-orders are filled."""
    with tx(conn):
        c = get(conn, cid)
        if c["status"] != "draft":
            raise ApiError(409, "container_received", "This container is already received")
        if c["form"]:
            raise ApiError(409, "container_incomplete", "Complete every line first")
        if not c["items"]:
            raise ApiError(400, "no_items", "Add at least one product line")
        lines = []
        for i in c["items"]:
            if i["expiry_date"] and i["expiry_date"] < today():
                raise ApiError(400, "expired_batch", "Batch expiry date is in the past", product_id=i["product_id"])
            lines.append({"product_id": i["product_id"], "qty": i["qty"], "unit_cost_p": i["landed_unit_p"],
                          "expiry_date": i["expiry_date"], "batch_no": i["batch_no"] or c["code"]})
        for x in c["expenses"]:                             # freeze the expenses that are now part of the stock value
            conn.execute("INSERT INTO container_costs(container_id,kind,amount_p,note,currency,amount_orig_m,expense_id) VALUES(?,?,?,?,?,?,?)",
                         (cid, x["kind"], x["amount_p"], x["note"], x["currency"], x["amount_orig_m"], x["expense_id"]))
        for i in c["items"]:
            conn.execute("UPDATE container_items SET alloc_p=?, landed_total_p=?, landed_unit_p=?, sell_price_p=? WHERE id=?",
                         (i["alloc_p"], i["landed_total_p"], i["landed_unit_p"], i["sell_price_p"], i["id"]))
        res = post_receipt(conn, actor, lines, c["reference"] or c["code"], "Container %s" % c["code"], container_id=cid)
        conn.execute("UPDATE containers SET status='received', receipt_id=?, received_at=? WHERE id=?", (res["id"], now_iso(), cid))
        log_event(conn, actor["id"], "container.receive", "container", cid, receipt=res["code"], landed_p=c["landed_p"])
    return dict(res, container=get(conn, cid))
