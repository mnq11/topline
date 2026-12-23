"""Credit control, customer statements and receivables ageing. Money is integer pence."""
import csv
import datetime as dt
import io

from db import ApiError, log_event, one, rows, today

OPEN = ("issued", "partially_paid", "overdue")
BUCKETS = ("current", "d1_30", "d31_60", "d61_90", "d90_plus")


def _bucket(days_over):
    if days_over <= 0:
        return "current"
    return "d1_30" if days_over <= 30 else "d31_60" if days_over <= 60 else "d61_90" if days_over <= 90 else "d90_plus"


def _days_over(due, day=None):
    return (dt.datetime.strptime(day or today(), "%Y-%m-%d") - dt.datetime.strptime(due, "%Y-%m-%d")).days


def customer_for(conn, actor, cid):
    """The customer row if this actor may see it (admin/accountant any, distributor their own, customer themselves)."""
    try:
        cu = conn.execute("SELECT * FROM accounts WHERE id=? AND role='customer'", (int(cid),)).fetchone()
    except (TypeError, ValueError):
        cu = None
    if not cu:
        raise ApiError(404, "customer_not_found", "Customer not found")
    r = actor["role"]
    if r in ("admin", "accountant") or (r == "distributor" and cu["created_by_id"] == actor["id"]) or (r == "customer" and cu["id"] == actor["id"]):
        return cu
    raise ApiError(403, "forbidden", "Not allowed")


def _held_value(conn, cid, exclude_rid=None):
    from linecalc import discount
    from orders import line_vat, vat_on
    on = vat_on(conn)
    total = 0
    for r in conn.execute("""SELECT c.amount_p, c.vat_rate FROM reservation_charges c JOIN reservations r ON r.id=c.reservation_id
                             WHERE r.customer_account_id=? AND r.status='active' AND r.id<>?""", (cid, exclude_rid or 0)):
        total += r["amount_p"] + line_vat(r["amount_p"], r["vat_rate"], on)
    for r in conn.execute("""SELECT ri.qty_requested, ri.disc_kind, ri.disc_value, ri.qty_reserved, ri.unit_price_p, ri.vat_rate FROM reservation_items ri JOIN reservations r ON r.id=ri.reservation_id
                             WHERE r.customer_account_id=? AND r.status IN ('active','backordered') AND r.id<>? AND ri.qty_reserved>0""", (cid, exclude_rid or 0)):
        net = r["qty_reserved"] * r["unit_price_p"] - discount(r["disc_kind"], r["disc_value"], r["qty_reserved"], r["qty_requested"], r["unit_price_p"])
        total += net + line_vat(net, r["vat_rate"], on)
    return total


def exposure(conn, cid, exclude_rid=None):
    inv = conn.execute("""SELECT COALESCE(SUM(MAX(total_p-credited_p-paid_p,0)),0) AS out_p,
                          COALESCE(SUM(CASE WHEN due_date<? THEN MAX(total_p-credited_p-paid_p,0) ELSE 0 END),0) AS overdue_p
                          FROM invoices WHERE customer_account_id=? AND status IN ('issued','partially_paid','overdue')""", (today(), cid)).fetchone()
    held = _held_value(conn, cid, exclude_rid)
    return {"invoices_p": inv["out_p"], "overdue_p": inv["overdue_p"], "orders_p": held, "total_p": inv["out_p"] + held}


def credit_status(conn, actor, cid):
    cu = customer_for(conn, actor, cid)
    ex = exposure(conn, cu["id"])
    limit = cu["credit_limit_p"] or None
    return dict(ex, credit_limit_p=limit, credit_hold=bool(cu["credit_hold"]), payment_terms_days=cu["payment_terms_days"],
                available_p=(limit - ex["total_p"]) if limit else None)


def check_credit(conn, actor, customer, order_total_p, rid=None, override=False):
    """Called while an order is being created. Raises unless the customer may take on `order_total_p` more."""
    if customer["credit_hold"] and not (override and actor["role"] == "admin"):
        raise ApiError(409, "credit_hold", "This customer is on credit hold")
    limit = customer["credit_limit_p"] or None
    if not limit:
        return
    ex = exposure(conn, customer["id"], rid)
    if ex["total_p"] + order_total_p > limit:
        if override and actor["role"] == "admin":
            log_event(conn, actor["id"], "credit.override", "account", customer["id"], limit_p=limit, exposure_p=ex["total_p"], order_p=order_total_p)
            return
        raise ApiError(409, "credit_limit_exceeded", "This order would take the customer over their credit limit",
                       limit_p=limit, exposure_p=ex["total_p"], order_p=order_total_p, available_p=max(limit - ex["total_p"], 0))


def overview(conn):
    out = []
    owed = {r[0]: r[1] for r in conn.execute("SELECT customer_account_id, SUM(paid_p-(total_p-credited_p)) FROM invoices WHERE paid_p>total_p-credited_p GROUP BY 1")}
    for cu in rows(conn.execute("SELECT * FROM accounts WHERE role='customer' AND status='active' ORDER BY business_name, name")):
        ex = exposure(conn, cu["id"])
        limit = cu["credit_limit_p"] or None
        out.append({"id": cu["id"], "code": cu["code"], "name": cu["business_name"] or cu["name"], "credit_limit_p": limit, "credit_hold": bool(cu["credit_hold"]),
                    "payment_terms_days": cu["payment_terms_days"], "credit_p": owed.get(cu["id"], 0), **ex, "available_p": (limit - ex["total_p"]) if limit else None,
                    "over_limit": bool(limit and ex["total_p"] > limit)})
    return out


def ageing(conn, actor=None):
    per, totals = {}, dict.fromkeys(BUCKETS, 0)
    for r in conn.execute("""SELECT i.id, i.code, i.due_date, i.total_p-i.credited_p-i.paid_p AS bal, a.id AS cid, a.code AS ccode, COALESCE(a.business_name,a.name) AS cname
                             FROM invoices i JOIN accounts a ON a.id=i.customer_account_id WHERE i.status IN ('issued','partially_paid','overdue')
                             AND i.total_p-i.credited_p-i.paid_p>0 ORDER BY a.business_name, i.due_date"""):
        b = _bucket(_days_over(r["due_date"]))
        c = per.setdefault(r["cid"], {"id": r["cid"], "code": r["ccode"], "name": r["cname"], "total_p": 0, **dict.fromkeys(BUCKETS, 0)})
        c[b] += r["bal"]
        c["total_p"] += r["bal"]
        totals[b] += r["bal"]
    return {"as_of": today(), "customers": sorted(per.values(), key=lambda x: -x["total_p"]), "totals": dict(totals, total_p=sum(totals.values()))}


def statement(conn, actor, cid, date_from=None, date_to=None):
    cu = customer_for(conn, actor, cid)
    a, b = date_from or "0000-01-01", date_to or today()
    ev = []
    for i in conn.execute("SELECT code, issue_date AS d, total_p FROM invoices WHERE customer_account_id=?", (cu["id"],)):
        ev.append((i["d"], 0, i["code"], "invoice", i["total_p"], 0, i["code"], None))
    for n in conn.execute("SELECT n.code, n.issue_date AS d, n.total_p, i.code AS icode FROM credit_notes n JOIN invoices i ON i.id=n.invoice_id WHERE n.customer_account_id=?", (cu["id"],)):
        ev.append((n["d"], 1, n["code"], "credit_note", 0, n["total_p"], n["icode"], None))
    for p in conn.execute("""SELECT p.id, substr(p.received_at,1,10) AS d, p.amount_p, p.method, i.code AS icode FROM payments p JOIN invoices i ON i.id=p.invoice_id
                             WHERE i.customer_account_id=?""", (cu["id"],)):
        back = p["amount_p"] < 0
        ev.append((p["d"], 2, "PAY-%05d" % p["id"], "credit_moved" if p["method"] == "credit" else "refund" if back else "payment", -p["amount_p"] if back else 0, 0 if back else p["amount_p"], p["icode"], p["method"]))
    ev.sort(key=lambda x: x[:3])
    opening = sum(e[4] - e[5] for e in ev if e[0] < a)
    run, lines = opening, []
    for d, _o, ref, kind, deb, cre, icode, method in ev:
        if a <= d <= b:
            run += deb - cre
            lines.append({"date": d, "ref": ref, "type": kind, "invoice": icode, "method": method, "debit_p": deb, "credit_p": cre, "balance_p": run})
    age = dict.fromkeys(BUCKETS, 0)
    for r in conn.execute("SELECT due_date, total_p-credited_p-paid_p AS bal FROM invoices WHERE customer_account_id=? AND status IN ('issued','partially_paid','overdue')", (cu["id"],)):
        if r["bal"] > 0:
            age[_bucket(_days_over(r["due_date"]))] += r["bal"]
    return {"customer": {"id": cu["id"], "code": cu["code"], "name": cu["business_name"] or cu["name"], "address": cu["address"], "city": cu["city"], "postcode": cu["postcode"]},
            "date_from": date_from, "date_to": b, "opening_p": opening, "lines": lines, "closing_p": run, "ageing": age, "overdue_p": sum(v for k, v in age.items() if k != "current"),
            "totals": {k: sum(l["debit_p"] + l["credit_p"] for l in lines if l["type"] == t) for k, t in (("invoices_p", "invoice"), ("payments_p", "payment"), ("credits_p", "credit_note"), ("refunds_p", "refund"))},
            "credit_p": conn.execute("SELECT COALESCE(SUM(MAX(paid_p-(total_p-credited_p),0)),0) FROM invoices WHERE customer_account_id=?", (cu["id"],)).fetchone()[0]}


def statement_csv(st):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Reference", "Type", "Invoice", "Debit", "Credit", "Balance"])
    w.writerow(["", "Opening balance", "", "", "", "", "%.2f" % (st["opening_p"] / 100)])
    for l in st["lines"]:
        w.writerow([l["date"], l["ref"], l["type"], l["invoice"], "%.2f" % (l["debit_p"] / 100) if l["debit_p"] else "", "%.2f" % (l["credit_p"] / 100) if l["credit_p"] else "", "%.2f" % (l["balance_p"] / 100)])
    return "\ufeff" + buf.getvalue()


# ------------------------------------------------------------------ sales reports
GROUPS = {
    "product": ("p.id", "COALESCE(p.sku || ' · ' || p.name, 'Shipping & other charges')", "LEFT JOIN products p ON p.id=s.pid"),
    "category": ("c.id", "COALESCE(c.name_en, 'Shipping & other charges')", "LEFT JOIN products p ON p.id=s.pid LEFT JOIN categories c ON c.id=p.category_id"),
    "customer": ("a.id", "COALESCE(a.business_name,a.name)", "LEFT JOIN accounts a ON a.id=s.cu"),
    "distributor": ("COALESCE(d.id,0)", "COALESCE(d.business_name, d.name, '—')", "LEFT JOIN accounts a ON a.id=s.cu LEFT JOIN accounts d ON d.id=a.created_by_id AND d.role='distributor'"),
    "month": ("substr(s.d,1,7)", "substr(s.d,1,7)", ""),
}


def sales(conn, date_from=None, date_to=None, group="product", limit=200):
    if group not in GROUPS:
        raise ApiError(400, "invalid_group", "Unknown grouping")
    key, label, join = GROUPS[group]
    a, b = date_from or "0000-01-01", date_to or "9999-12-31"
    sql = """SELECT %s AS k, %s AS label, SUM(s.q) AS qty, SUM(s.net) AS net_p, SUM(s.cost) AS cost_p, SUM(s.uncosted) AS uncosted, COUNT(DISTINCT s.doc) AS docs
             FROM (SELECT i.issue_date AS d, i.customer_account_id AS cu, ii.product_id AS pid, ii.qty AS q, ii.line_net_p AS net,
                          ii.qty*COALESCE(ii.unit_cost_p,0) AS cost, CASE WHEN ii.unit_cost_p IS NULL THEN 1 ELSE 0 END AS uncosted, 'I'||i.id AS doc
                   FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id
                   UNION ALL
                   SELECT cn.issue_date, cn.customer_account_id, ci.product_id, -ci.qty, -ci.line_net_p,
                          -(CASE WHEN cn.restocked=1 THEN ci.qty*COALESCE(ci.unit_cost_p,0) ELSE 0 END), 0, 'C'||cn.id
                   FROM credit_note_items ci JOIN credit_notes cn ON cn.id=ci.credit_note_id
                   UNION ALL
                   SELECT i.issue_date, i.customer_account_id, NULL, 0, ic.net_p, 0, 0, 'I'||i.id FROM invoice_charges ic JOIN invoices i ON i.id=ic.invoice_id
                   UNION ALL
                   SELECT cn.issue_date, cn.customer_account_id, NULL, 0, -cc.net_p, 0, 0, 'C'||cn.id FROM credit_note_charges cc JOIN credit_notes cn ON cn.id=cc.credit_note_id) s
             %s WHERE s.d BETWEEN ? AND ? GROUP BY k ORDER BY %s LIMIT ?""" % (key, label, join, "k DESC" if group == "month" else "net_p DESC")
    data = rows(conn.execute(sql, (a, b, limit)))
    for r in data:
        r["margin_p"] = r["net_p"] - r["cost_p"]
        r["margin_pct"] = round(r["margin_p"] * 100.0 / r["net_p"], 1) if r["net_p"] > 0 else None
    tot = {"net_p": sum(r["net_p"] for r in data), "cost_p": sum(r["cost_p"] for r in data), "qty": sum(r["qty"] or 0 for r in data), "uncosted": sum(r["uncosted"] or 0 for r in data)}
    tot["margin_p"] = tot["net_p"] - tot["cost_p"]
    tot["margin_pct"] = round(tot["margin_p"] * 100.0 / tot["net_p"], 1) if tot["net_p"] > 0 else None
    return {"group": group, "date_from": date_from, "date_to": date_to, "rows": data, "totals": tot}


def sales_csv(rep):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([rep["group"].title(), "Units", "Net sales", "Cost", "Margin", "Margin %"])
    for r in rep["rows"]:
        w.writerow([r["label"], r["qty"], "%.2f" % (r["net_p"] / 100), "%.2f" % (r["cost_p"] / 100), "%.2f" % (r["margin_p"] / 100), r["margin_pct"] if r["margin_pct"] is not None else ""])
    return "\ufeff" + buf.getvalue()
