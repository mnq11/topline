"""Role-specific dashboard figures."""
from db import one, plus, now_iso, rows, today


def _scope(actor, alias_creator, alias_customer_owner):
    if actor["role"] in ("admin", "warehouse", "accountant"):
        return "1=1", []
    if actor["role"] == "distributor":
        return "(%s=? OR %s=?)" % (alias_creator, alias_customer_owner), [actor["id"], actor["id"]]
    return None, None


def dashboard(conn, actor):
    out = {"role": actor["role"]}
    now = now_iso()
    if actor["role"] == "customer":
        me = actor["id"]
        out["active_orders"] = one(conn.execute(
            "SELECT COUNT(*) n FROM reservations WHERE customer_account_id=? AND status='active'", (me,)))["n"]
        out["waiting_units"] = one(conn.execute(
            """SELECT COALESCE(SUM(qty_needed-qty_allocated),0) n FROM backorders WHERE customer_account_id=?
               AND status IN ('queued','partially_allocated')""", (me,)))["n"]
        inv = one(conn.execute(
            """SELECT COALESCE(SUM(MAX(total_p-credited_p-paid_p,0)),0) due, COUNT(*) n,
                      COALESCE(SUM(CASE WHEN status='overdue' THEN MAX(total_p-credited_p-paid_p,0) ELSE 0 END),0) overdue
               FROM invoices WHERE customer_account_id=? AND status IN ('issued','partially_paid','overdue')""", (me,)))
        out.update(outstanding_p=inv["due"], open_invoices=inv["n"], overdue_p=inv["overdue"])
        return out

    if actor["role"] == "driver":
        return out
    ow = actor["role"] in ("admin", "warehouse")                # stock & approvals view
    sc_r, a_r = _scope(actor, "r.creator_account_id", "cu.created_by_id")
    out["active_orders"] = one(conn.execute(
        """SELECT COUNT(*) n FROM reservations r JOIN accounts cu ON cu.id=r.customer_account_id
           WHERE r.status='active' AND %s""" % sc_r, a_r))["n"]
    out["expiring"] = rows(conn.execute(
        """SELECT r.id, r.code, r.expires_at, cu.name AS customer_name, cu.business_name AS customer_business,
                  (SELECT COALESCE(SUM(qty_reserved),0) FROM reservation_items WHERE reservation_id=r.id) AS units_held
           FROM reservations r JOIN accounts cu ON cu.id=r.customer_account_id
           WHERE r.status='active' AND r.expires_at IS NOT NULL AND r.expires_at<=? AND %s
           ORDER BY r.expires_at LIMIT 8""" % sc_r, [plus(hours=48)] + a_r))
    sc_b, a_b = _scope(actor, "b.creator_account_id", "cu.created_by_id")
    wb = one(conn.execute(
        """SELECT COUNT(*) n, COALESCE(SUM(b.qty_needed-b.qty_allocated),0) units FROM backorders b
           JOIN accounts cu ON cu.id=b.customer_account_id
           WHERE b.status IN ('queued','partially_allocated') AND %s""" % sc_b, a_b))
    out.update(backorder_lines=wb["n"], backorder_units=wb["units"])
    sc_i, a_i = _scope(actor, "i.creator_account_id", "cu.created_by_id")
    inv = one(conn.execute(
        """SELECT COALESCE(SUM(MAX(i.total_p-i.credited_p-i.paid_p,0)),0) due, COUNT(*) n,
                  COALESCE(SUM(CASE WHEN i.status='overdue' THEN MAX(i.total_p-i.credited_p-i.paid_p,0) ELSE 0 END),0) overdue,
                  COALESCE(SUM(CASE WHEN i.status='overdue' THEN 1 ELSE 0 END),0) overdue_n
           FROM invoices i JOIN accounts cu ON cu.id=i.customer_account_id
           WHERE i.status IN ('issued','partially_paid','overdue') AND %s""" % sc_i, a_i))
    out.update(outstanding_p=inv["due"], open_invoices=inv["n"], overdue_p=inv["overdue"], overdue_invoices=inv["overdue_n"])
    if actor["role"] == "accountant":
        out["pending_approvals"] = 0
        out["unconfirmed_prices"] = one(conn.execute("SELECT COUNT(*) n FROM products WHERE active=1 AND price_confirmed=0"))["n"]
        import purchasing
        out["payables"] = purchasing.summary(conn)
        out["expenses_pending"] = one(conn.execute("SELECT COUNT(*) n FROM expenses WHERE status='pending'"))["n"]
    elif ow:
        out["pending_approvals"] = one(conn.execute(
            "SELECT COUNT(*) n FROM accounts WHERE status='pending_approval'"))["n"] if actor["role"] == "admin" else 0
        from inventory import HELD_SQL
        out["low_stock"] = rows(conn.execute(
            """SELECT p.id, p.sku, p.name, b.on_hand-b.reserved-{h} AS available, b.min_level, b.backordered
               FROM inventory_balances b JOIN products p ON p.id=b.product_id
               WHERE p.active=1 AND p.source_id IS NULL AND b.on_hand-b.reserved-{h}<=b.min_level ORDER BY b.on_hand-b.reserved-{h}, p.name LIMIT 10""".format(h=HELD_SQL)))
        s = one(conn.execute(
            """SELECT COALESCE(SUM(b.on_hand),0) on_hand, COALESCE(SUM(b.reserved),0) reserved,
                      COALESCE(SUM(CASE WHEN b.on_hand-b.reserved<=0 THEN 1 ELSE 0 END),0) out_of_stock,
                      COUNT(*) products FROM inventory_balances b JOIN products p ON p.id=b.product_id WHERE p.active=1 AND p.source_id IS NULL"""))
        out.update(stock=s)
        out.update(inventory_alerts(conn))
        if actor["role"] == "admin":
            out["expenses_pending"] = one(conn.execute("SELECT COUNT(*) n FROM expenses WHERE status='pending'"))["n"]
    if actor["role"] == "warehouse":                           # a storekeeper does not see the money side
        for k in ("outstanding_p", "open_invoices", "overdue_p", "overdue_invoices"):
            out.pop(k, None)
    if actor["role"] == "distributor":
        out["customers"] = one(conn.execute(
            "SELECT COUNT(*) n, COALESCE(SUM(CASE WHEN status='pending_approval' THEN 1 ELSE 0 END),0) pending "
            "FROM accounts WHERE role='customer' AND created_by_id=?", (actor["id"],)))
    return out


def inventory_alerts(conn):
    from db import get_setting
    import datetime as dt
    day = today()
    soon = (dt.datetime.strptime(day, "%Y-%m-%d") + dt.timedelta(days=int(get_setting(conn, "expiry_alert_days", "60")))).strftime("%Y-%m-%d")
    b = one(conn.execute(
        """SELECT COALESCE(SUM(CASE WHEN expiry_date<? THEN 1 ELSE 0 END),0) expired,
                  COALESCE(SUM(CASE WHEN expiry_date>=? AND expiry_date<=? THEN 1 ELSE 0 END),0) expiring
           FROM stock_batches WHERE qty_remaining>0 AND expiry_date IS NOT NULL""", (day, day, soon)))
    import inventory
    for p in inventory.own_dates(conn):                                     # dates typed on the product count too
        if p["expiry_date"] <= soon:
            b["expired" if p["expiry_date"] < day else "expiring"] += 1
    return {"batches_expired": b["expired"], "batches_expiring": b["expiring"],
            "unconfirmed_prices": one(conn.execute("SELECT COUNT(*) n FROM products WHERE active=1 AND price_confirmed=0"))["n"]}


def margins(conn, days=30):
    """Admin-only costing view: margin per product (customer and distributor price) and gross profit for the period."""
    import datetime as dt
    from db import get_setting
    floor = int(get_setting(conn, "min_margin_pct", "10"))
    out = []
    for p in rows(conn.execute(
            """SELECT p.id, p.sku, p.name, p.sale_unit, p.base_price_p, p.cost_p, p.price_confirmed, c.name_en AS category_en,
                      c.name_ar AS category_ar,
                      (SELECT MIN(unit_price_p) FROM price_rules r WHERE r.product_id=p.id AND r.account_id IS NULL
                         AND r.role_scope='distributor' AND r.min_qty=1 AND r.valid_from IS NULL AND r.valid_to IS NULL) AS dist_price_p,
                      COALESCE(b.on_hand,0) AS on_hand
               FROM products p JOIN categories c ON c.id=p.category_id LEFT JOIN inventory_balances b ON b.product_id=p.id
               WHERE p.active=1 ORDER BY c.sort, p.sort, p.name""")):
        cost = p["cost_p"]
        def mg(price):
            if cost is None or not price:
                return None, None
            return price - cost, round((price - cost) * 100.0 / price, 1)
        p["margin_p"], p["margin_pct"] = mg(p["base_price_p"])
        p["dist_margin_p"], p["dist_margin_pct"] = mg(p["dist_price_p"])
        p["flag"] = ("no_cost" if cost is None else "below_cost" if p["margin_p"] < 0 or (p["dist_margin_p"] is not None and p["dist_margin_p"] < 0)
                     else "low" if p["margin_pct"] < floor or (p["dist_margin_pct"] is not None and p["dist_margin_pct"] < floor) else "ok")
        out.append(p)
    since = (dt.datetime.strptime(today(), "%Y-%m-%d") - dt.timedelta(days=days)).strftime("%Y-%m-%d")
    inv = one(conn.execute("SELECT COALESCE(SUM(subtotal_p),0) net, COUNT(*) n FROM invoices WHERE issue_date>=?", (since,)))
    cn = one(conn.execute("SELECT COALESCE(SUM(subtotal_p),0) net FROM credit_notes WHERE issue_date>=?", (since,)))
    cogs = one(conn.execute(
        """SELECT COALESCE(SUM(ii.cost_total_p),0) cost,
                  COALESCE(SUM(CASE WHEN ii.unit_cost_p IS NULL THEN 1 ELSE 0 END),0) uncosted
           FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id WHERE i.issue_date>=?""", (since,)))
    back = one(conn.execute(
        """SELECT COALESCE(SUM(ci.cost_total_p),0) cost FROM credit_note_items ci
           JOIN credit_notes n ON n.id=ci.credit_note_id WHERE n.restocked=1 AND n.issue_date>=?""", (since,)))
    revenue = inv["net"] - cn["net"]
    cost = cogs["cost"] - back["cost"]
    summary = {"days": days, "since": since, "invoices": inv["n"], "revenue_p": revenue, "credits_p": cn["net"], "cogs_p": cost,
               "gross_profit_p": revenue - cost, "gross_margin_pct": round((revenue - cost) * 100.0 / revenue, 1) if revenue > 0 else None,
               "uncosted_lines": cogs["uncosted"]}
    return {"summary": summary, "products": out, "min_margin_pct": floor}
