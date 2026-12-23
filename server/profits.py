"""Distributor profit = what the customer pays for the goods (after discount, before VAT) minus the price registered for the distributor.

Both prices are frozen on the invoice line, so later price changes never rewrite history. The profit belongs to the distributor who owns
the customer, whoever typed the order. It is never negative: when the administrator gives a customer a price below the distributor's own,
the line simply earns nothing. Delivery and other charges earn no profit. A credit note takes back its share.
It becomes payable once the customer has settled the invoice."""
from catalog import active_rules, effective_price
from db import ApiError, get_setting, log_event, notify_many, now_iso, one, rows, set_code, today, tx, whole
from inventory import parse_date

METHODS = ("bank_transfer", "cash", "cheque", "card", "other")


def owner_of(conn, customer_id):
    return conn.execute("""SELECT d.* FROM accounts c JOIN accounts d ON d.id=c.created_by_id WHERE c.id=? AND d.role='distributor'""", (customer_id,)).fetchone()


def line(conn, dist, rules, product_id, qty_tier, qty, net_p):
    """(distributor unit price, profit) for one invoice line. qty_tier: ordered quantity, which decides the distributor's quantity price."""
    base = conn.execute("SELECT base_price_p FROM products WHERE id=?", (product_id,)).fetchone()[0]
    unit = effective_price(base, rules.get(product_id, []), qty_tier)["unit_price_p"]
    return unit, max(net_p - qty * unit, 0)


def rules_for(conn, dist):
    return active_rules(conn, dist)


_INV = """SELECT i.id, i.code, i.issue_date, i.status, i.subtotal_p, i.distributor_id, cu.name AS customer_name, cu.business_name AS customer_business,
                 MAX(i.total_p-i.credited_p-i.paid_p,0) AS due_p,
                 (SELECT COALESCE(SUM(line_net_p),0) FROM invoice_items WHERE invoice_id=i.id)
                   - (SELECT COALESCE(SUM(ci.line_net_p),0) FROM credit_note_items ci JOIN credit_notes n ON n.id=ci.credit_note_id WHERE n.invoice_id=i.id) AS goods_p,
                 (SELECT COALESCE(SUM(dist_profit_p),0) FROM invoice_items WHERE invoice_id=i.id)
                   - (SELECT COALESCE(SUM(ci.dist_profit_p),0) FROM credit_note_items ci JOIN credit_notes n ON n.id=ci.credit_note_id WHERE n.invoice_id=i.id) AS profit_p
          FROM invoices i JOIN accounts cu ON cu.id=i.customer_account_id WHERE i.distributor_id IS NOT NULL"""


def _summary(inv, paid):
    earned = sum(i["profit_p"] for i in inv)
    settled = sum(i["profit_p"] for i in inv if not i["due_p"])
    goods = sum(i["goods_p"] for i in inv)
    month = today()[:7]
    return {"earned_p": earned, "settled_p": settled, "pending_p": earned - settled, "paid_p": paid, "available_p": settled - paid, "sales_p": goods,
            "pct": round(earned * 100.0 / goods, 1) if goods else None, "month_p": sum(i["profit_p"] for i in inv if i["issue_date"][:7] == month), "invoices": len(inv)}


def overview(conn):
    inv = {}
    for i in rows(conn.execute(_INV)):
        inv.setdefault(i["distributor_id"], []).append(i)
    paid = {r[0]: r[1] for r in conn.execute("SELECT distributor_id, SUM(amount_p) FROM distributor_payouts GROUP BY distributor_id")}
    return [dict({"id": d["id"], "name": d["business_name"] or d["name"], "code": d["code"]}, **_summary(inv.get(d["id"], []), paid.get(d["id"], 0)))
            for d in rows(conn.execute("SELECT id, code, name, business_name FROM accounts WHERE role='distributor' ORDER BY COALESCE(business_name,name)"))]


def detail(conn, actor, did):
    if actor["role"] == "distributor" and did != actor["id"]:
        raise ApiError(403, "forbidden", "You can only see your own profits")
    d = one(conn.execute("SELECT id, code, name, business_name FROM accounts WHERE id=? AND role='distributor'", (did,)))
    if not d:
        raise ApiError(404, "account_not_found", "Distributor not found")
    inv = rows(conn.execute(_INV + " AND i.distributor_id=? ORDER BY i.id DESC", (did,)))
    pays = rows(conn.execute("SELECT * FROM distributor_payouts WHERE distributor_id=? ORDER BY id DESC", (did,)))
    for i in inv:
        i["pct"] = round(i["profit_p"] * 100.0 / i["goods_p"], 1) if i["goods_p"] else None
    return {"distributor": {"id": d["id"], "code": d["code"], "name": d["business_name"] or d["name"]}, "summary": _summary(inv, sum(p["amount_p"] for p in pays)),
            "invoices": inv[:300], "payouts": pays}


def payout(conn, actor, did, data):
    import accounting
    import events
    try:
        amount = whole(data.get("amount_p"))
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_amount", "Enter the amount")
    method = data.get("method") or "bank_transfer"
    if method not in METHODS:
        raise ApiError(400, "invalid_method", "Unknown payment method")
    day = parse_date(data.get("paid_on"), "paid_on") or today()
    if day > today():
        raise ApiError(400, "invalid_date", "The payment date is in the future")
    with tx(conn):
        s = detail(conn, actor, did)["summary"]
        if amount <= 0:
            raise ApiError(400, "invalid_amount", "The amount must be positive")
        if amount > s["available_p"]:
            raise ApiError(409, "over_payout", "Only the profit on settled invoices can be paid out", available_p=s["available_p"])
        accounting._check_open_period(conn, day)
        pid = conn.execute("INSERT INTO distributor_payouts(distributor_id,amount_p,method,reference,paid_on,by_account_id,created_at) VALUES(?,?,?,?,?,?,?)",
                           (did, amount, method, str(data.get("reference") or "").strip()[:120] or None, day, actor["id"], now_iso())).lastrowid
        code = set_code(conn, "distributor_payouts", pid, "DP")
        events.emit("distributor_payout", conn, pid)
        notify_many(conn, [did], "profit_paid", {"code": code, "amount_p": amount}, "#/profits")
        log_event(conn, actor["id"], "distributor.payout", "distributor_payout", pid, amount_p=amount, distributor=did)
    return detail(conn, actor, did)
