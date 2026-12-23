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


# ------------------------------------------------------------------ company profit beside distributor profit
def company_split(conn):
    """{distributor id (0 = direct sales): sales, cost, distributor profit, company profit} after credit notes. Goods only: delivery charges and VAT are left out."""
    out = {}
    for r in conn.execute("""SELECT COALESCE(i.distributor_id,0) AS did, SUM(it.line_net_p) AS net, SUM(COALESCE(it.unit_cost_p,0)*it.qty) AS cost, SUM(it.dist_profit_p) AS dp,
                                    SUM(it.unit_cost_p IS NULL) AS uncosted FROM invoice_items it JOIN invoices i ON i.id=it.invoice_id GROUP BY 1"""):              # an invoice is only void once it is fully credited, and the credits are taken off below
        out[r["did"]] = {"sales_p": r["net"], "cost_p": r["cost"], "dist_profit_p": r["dp"], "uncosted": r["uncosted"]}
    for r in conn.execute("""SELECT COALESCE(i.distributor_id,0) AS did, SUM(c.line_net_p) AS net, SUM(CASE WHEN n.restocked THEN COALESCE(c.unit_cost_p,0)*c.qty ELSE 0 END) AS cost, SUM(c.dist_profit_p) AS dp
                             FROM credit_note_items c JOIN credit_notes n ON n.id=c.credit_note_id JOIN invoices i ON i.id=n.invoice_id GROUP BY 1"""):
        o = out[r["did"]]
        o["sales_p"], o["cost_p"], o["dist_profit_p"] = o["sales_p"] - r["net"], o["cost_p"] - r["cost"], o["dist_profit_p"] - r["dp"]
    for o in out.values():
        o["company_p"] = o["sales_p"] - o["cost_p"] - o["dist_profit_p"]
    return out


# ------------------------------------------------------------------ statement of account
def statement(conn, actor, did, date_from=None, date_to=None):
    """Distributor statement for a period: what was sold at which price, the discounts, and the running balance of the distributor's profit account."""
    now = detail(conn, actor, did)
    a, b = date_from or "0000-01-01", date_to or today()
    sold = one(conn.execute("""SELECT COALESCE(SUM(it.qty*it.unit_price_p),0) AS gross_p, COALESCE(SUM(it.disc_p),0) AS discount_p, COALESCE(SUM(it.line_net_p),0) AS net_p,
                                      COALESCE(SUM(it.qty*it.dist_unit_p),0) AS dist_value_p, COALESCE(SUM(it.dist_profit_p),0) AS profit_p, COALESCE(SUM(it.qty),0) AS units
                               FROM invoice_items it JOIN invoices i ON i.id=it.invoice_id WHERE i.distributor_id=? AND i.issue_date BETWEEN ? AND ?""", (did, a, b)))
    back = one(conn.execute("""SELECT COALESCE(SUM(c.line_net_p),0) AS net_p, COALESCE(SUM(c.qty*it.dist_unit_p),0) AS dist_value_p, COALESCE(SUM(c.dist_profit_p),0) AS profit_p
                               FROM credit_note_items c JOIN credit_notes n ON n.id=c.credit_note_id JOIN invoices i ON i.id=n.invoice_id JOIN invoice_items it ON it.id=c.invoice_item_id
                               WHERE i.distributor_id=? AND n.issue_date BETWEEN ? AND ?""", (did, a, b)))
    ev = [(r["issue_date"], 0, r["code"], "profit", r["code"], r["p"]) for r in conn.execute(
        "SELECT i.code, i.issue_date, (SELECT COALESCE(SUM(dist_profit_p),0) FROM invoice_items WHERE invoice_id=i.id) AS p FROM invoices i WHERE i.distributor_id=?", (did,))]
    ev += [(r["issue_date"], 1, r["code"], "credit_note", r["icode"], -r["p"]) for r in conn.execute(
        """SELECT n.code, n.issue_date, i.code AS icode, (SELECT COALESCE(SUM(dist_profit_p),0) FROM credit_note_items WHERE credit_note_id=n.id) AS p
           FROM credit_notes n JOIN invoices i ON i.id=n.invoice_id WHERE i.distributor_id=?""", (did,))]
    ev += [(r["paid_on"], 2, r["code"], "payout", r["reference"], -r["amount_p"]) for r in conn.execute("SELECT * FROM distributor_payouts WHERE distributor_id=?", (did,))]
    ev.sort(key=lambda x: x[:3])
    opening = run = sum(e[5] for e in ev if e[0] < a)
    lines = []
    for d, _o, ref, kind, link, amt in ev:
        if a <= d <= b and amt:
            run += amt
            lines.append({"date": d, "ref": ref, "type": kind, "invoice": link, "in_p": max(amt, 0), "out_p": max(-amt, 0), "balance_p": run})
    inv = [i for i in now["invoices"] if a <= i["issue_date"] <= b]
    paid_period = sum(l["out_p"] for l in lines if l["type"] == "payout")
    s = now["summary"]
    return {"distributor": now["distributor"], "date_from": date_from, "date_to": b, "opening_p": opening, "closing_p": run, "lines": lines, "invoices": inv,
            "totals": {"units": sold["units"], "gross_p": sold["gross_p"], "discount_p": sold["discount_p"], "returns_p": back["net_p"], "sales_p": sold["net_p"] - back["net_p"],
                       "dist_value_p": sold["dist_value_p"] - back["dist_value_p"], "profit_p": sold["profit_p"] - back["profit_p"], "settled_p": paid_period,
                       "paid_invoices": sum(not i["due_p"] for i in inv), "open_invoices": sum(bool(i["due_p"]) for i in inv), "open_p": sum(i["due_p"] for i in inv)},
            "now": {"due_p": s["available_p"], "waiting_p": s["pending_p"], "settled_p": s["paid_p"], "remaining_p": s["earned_p"] - s["paid_p"]}}


def statement_csv(st):
    import csv
    import io
    buf, g = io.StringIO(), lambda p: "%.2f" % (p / 100)
    w = csv.writer(buf)
    w.writerow(["Distributor", st["distributor"]["name"], "From", st["date_from"] or "", "To", st["date_to"]])
    for k, label in (("gross_p", "Sales before discount"), ("discount_p", "Discounts"), ("returns_p", "Returns"), ("sales_p", "Sales to customers"), ("dist_value_p", "Value at distributor price"), ("profit_p", "Distributor profit")):
        w.writerow([label, g(st["totals"][k])])
    w.writerow([])
    w.writerow(["Date", "Reference", "Type", "Invoice / reference", "Profit", "Paid or returned", "Balance"])
    w.writerow(["", "Opening balance", "", "", "", "", g(st["opening_p"])])
    for l in st["lines"]:
        w.writerow([l["date"], l["ref"], l["type"].replace("_", " "), str(l["invoice"] or "").lstrip("=+-@"), g(l["in_p"]) if l["in_p"] else "", g(l["out_p"]) if l["out_p"] else "", g(l["balance_p"])])
    return "\ufeff" + buf.getvalue()


# ------------------------------------------------------------------ separate invoice for the price difference
def _uninvoiced(conn, did, ids=None):
    """Per invoice: profit after credit notes minus what earlier profit invoices already carry. This is what makes a second invoice for the same profit impossible."""
    done = {r[0]: r[1] for r in conn.execute("""SELECT x.invoice_id, SUM(x.amount_p) FROM profit_invoice_items x JOIN profit_invoices p ON p.id=x.profit_invoice_id
                                                WHERE p.distributor_id=? AND p.status='issued' GROUP BY 1""", (did,))}
    out = []
    for i in rows(conn.execute(_INV + " AND i.distributor_id=? ORDER BY i.id", (did,))):
        left = i["profit_p"] - done.get(i["id"], 0)
        if left and (ids is None or i["id"] in ids or left < 0):          # a later credit note is always taken along
            out.append(dict(i, left_p=left))
    return out


def documents(conn, actor, did):
    """Profit invoices with their state: payouts settle them oldest first."""
    paid = detail(conn, actor, did)["summary"]["paid_p"]
    out = rows(conn.execute("""SELECT p.*, (SELECT COUNT(*) FROM profit_invoice_items WHERE profit_invoice_id=p.id) AS n FROM profit_invoices p WHERE p.distributor_id=? ORDER BY p.id""", (did,)))
    for p in out:
        if p["status"] == "void":
            p["state"], p["paid_p"] = "void", 0
            continue
        p["paid_p"] = min(max(paid, 0), p["total_p"])
        paid -= p["paid_p"]
        p["state"] = "paid" if p["paid_p"] == p["total_p"] else "part_paid" if p["paid_p"] else "unpaid"
    return {"items": out[::-1], "uninvoiced_p": sum(i["left_p"] for i in _uninvoiced(conn, did))}


def invoice_profit(conn, actor, did, invoice_ids=None):
    """Issue the distributor's invoice to the company for the price difference. A document only: the profit was booked with the sale, so nothing is posted again."""
    if invoice_ids is not None:
        try:
            invoice_ids = {whole(x) for x in invoice_ids}
        except (TypeError, ValueError):
            raise ApiError(400, "invalid_item", "invoice_ids must be a list of ids")
    with tx(conn):
        detail(conn, actor, did)
        items = _uninvoiced(conn, did, invoice_ids)
        total = sum(i["left_p"] for i in items)
        if total <= 0:
            raise ApiError(409, "nothing_to_invoice", "This profit is already invoiced")
        pid = conn.execute("INSERT INTO profit_invoices(distributor_id,issue_date,total_p,by_account_id,created_at) VALUES(?,?,?,?,?)", (did, today(), total, actor["id"], now_iso())).lastrowid
        code = set_code(conn, "profit_invoices", pid, "PF")
        conn.executemany("INSERT INTO profit_invoice_items(profit_invoice_id,invoice_id,sales_p,dist_value_p,amount_p) VALUES(?,?,?,?,?)",
                         [(pid, i["id"], i["goods_p"], i["goods_p"] - i["profit_p"], i["left_p"]) for i in items])
        log_event(conn, actor["id"], "profit_invoice.create", "profit_invoice", pid, total_p=total, distributor=did)
    return {"id": pid, "code": code, "total_p": total, "count": len(items)}


def _document(conn, actor, pid):
    p = one(conn.execute("SELECT * FROM profit_invoices WHERE id=?", (pid,)))
    if not p or (actor["role"] == "distributor" and p["distributor_id"] != actor["id"]):
        raise ApiError(404, "invoice_not_found", "Invoice not found")
    return p


def document(conn, actor, pid):
    p = _document(conn, actor, pid)
    p.update(next({k: x[k] for k in ("state", "paid_p")} for x in documents(conn, actor, p["distributor_id"])["items"] if x["id"] == pid))
    p["distributor"] = one(conn.execute("SELECT * FROM accounts WHERE id=?", (p["distributor_id"],)))
    p["items"] = rows(conn.execute("""SELECT x.*, i.code, i.issue_date, i.status, COALESCE(cu.business_name,cu.name) AS customer FROM profit_invoice_items x JOIN invoices i ON i.id=x.invoice_id
                                      JOIN accounts cu ON cu.id=i.customer_account_id WHERE x.profit_invoice_id=? ORDER BY i.id""", (pid,)))
    return p


def void_document(conn, actor, pid):
    """Cancel a profit invoice issued by mistake; its amounts can then be invoiced again. The number stays used."""
    with tx(conn):
        p = _document(conn, actor, pid)
        if p["status"] == "void":
            raise ApiError(409, "bad_status", "This invoice is already cancelled")
        conn.execute("UPDATE profit_invoices SET status='void' WHERE id=?", (pid,))
        log_event(conn, actor["id"], "profit_invoice.void", "profit_invoice", pid)
    return {"ok": True}
