"""Loads the catalogue (seed/products.csv) and, in dev, demo accounts + a few sample orders.
   python server/seed.py            -> seed whatever is missing
   python server/seed.py --reset    -> wipe business data and seed again (dev only)"""
import csv
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import auth  # noqa: E402
import billing  # noqa: E402
import db  # noqa: E402
import deliveries  # noqa: E402
import outbox  # noqa: E402,F401  (registers the notification hook)
import accounting  # noqa: E402
import inventory  # noqa: E402
import accounts  # noqa: E402
import orders  # noqa: E402
import purchasing  # noqa: E402

SEED_DIR = os.path.join(db.ROOT, "seed")
DEMO_PASSWORDS = {
    "admin@topline.test": "Admin123!",
    "dist1@topline.test": "Dist123!",
    "dist2@topline.test": "Dist123!",
    "cust1@topline.test": "Cust123!",
    "cust2@topline.test": "Cust123!",
    "cust3@topline.test": "Cust123!",
    "cust4@topline.test": "Cust123!",
    "wh1@topline.test": "Wh123!",
    "acc1@topline.test": "Acc123!",
    "drv1@topline.test": "Drv123!",
}


def seed_catalog(conn):
    if conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]:
        return 0
    with open(os.path.join(SEED_DIR, "categories.json"), encoding="utf-8") as f:
        cats = json.load(f)
    with db.tx(conn):
        for i, (slug, group, en, ar) in enumerate(cats):
            conn.execute("INSERT INTO categories(slug,group_slug,name_en,name_ar,sort) VALUES(?,?,?,?,?)",
                         (slug, group, en, ar, i * 10))
        cat_id = {r["slug"]: r["id"] for r in conn.execute("SELECT id,slug FROM categories")}
        n = 0
        with open(os.path.join(SEED_DIR, "products.csv"), encoding="utf-8-sig", newline="") as f:
            for i, row in enumerate(csv.DictReader(f)):
                cur = conn.execute(
                    """INSERT INTO products(sku,name,category_id,pack_desc,units_per_carton,sale_unit,base_price_p,vat_rate,
                                            notes,sort,created_at,image) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (row["sku"], row["name"], cat_id[row["category"]], row["pack_desc"] or None,
                     int(row["units_per_carton"]) if row["units_per_carton"] else None, row["sale_unit"] or "carton",
                     int(round(float(row["base_price_gbp"]) * 100)), int(row["vat_rate"] or 0), row["notes"] or None,
                     i, db.now_iso(), row.get("image") or None))
                conn.execute("INSERT INTO inventory_balances(product_id,min_level) VALUES(?,?)",
                             (cur.lastrowid, int(row["min_level"] or 0)))
                n += 1
    return n


def ensure_admin(conn, email="admin@topline.test", password="Admin123!"):
    if conn.execute("SELECT 1 FROM accounts WHERE role='admin'").fetchone():
        return
    with db.tx(conn):
        cur = conn.execute(
            """INSERT INTO accounts(role,status,name,business_name,email,password_hash,created_at,approved_at)
               VALUES('admin','active','Topline Admin','Topline Wholesale Group Ltd',?,?,?,?)""",
            (email, auth.hash_password(password), db.now_iso(), db.now_iso()))
        db.set_code(conn, "accounts", cur.lastrowid, "AD", 4)


def _add_account(conn, role, status, name, business, email, owner, city, postcode, phone):
    cur = conn.execute(
        """INSERT INTO accounts(role,status,name,business_name,email,phone,city,postcode,password_hash,created_by_id,
                                created_at,approved_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (role, status, name, business, email, phone, city, postcode, auth.hash_password(DEMO_PASSWORDS[email]),
         owner, db.now_iso(), db.now_iso() if status == "active" else None))
    db.set_code(conn, "accounts", cur.lastrowid, accounts.PREFIX[role], 4)
    return cur.lastrowid


def seed_demo(conn):
    if conn.execute("SELECT COUNT(*) FROM accounts WHERE role<>'admin'").fetchone()[0]:
        return
    ensure_admin(conn)
    admin = conn.execute("SELECT id FROM accounts WHERE role='admin'").fetchone()[0]
    with db.tx(conn):
        d1 = _add_account(conn, "distributor", "active", "Demo Distributor Midlands", "Midlands Foods Distribution",
                          "dist1@topline.test", admin, "Birmingham", "B12 8QA", "0121 000 0001")
        d2 = _add_account(conn, "distributor", "active", "Demo Distributor London", "London Ethnic Foods",
                          "dist2@topline.test", admin, "London", "E1 6AN", "020 0000 0002")
        c1 = _add_account(conn, "customer", "active", "Demo Customer Grocery", "Al Noor Grocery", "cust1@topline.test",
                          d1, "Birmingham", "B11 1AA", "0121 000 0011")
        c2 = _add_account(conn, "customer", "active", "Demo Customer Restaurant", "Sheba Restaurant", "cust2@topline.test",
                          d1, "Coventry", "CV1 2AB", "024 0000 0012")
        c3 = _add_account(conn, "customer", "pending_approval", "Demo Customer New", "Fresh Corner Mini Market",
                          "cust3@topline.test", d1, "Leicester", "LE1 3CD", "0116 000 0013")
        c4 = _add_account(conn, "customer", "active", "Demo Customer Shop", "Yemen Souq London", "cust4@topline.test",
                          d2, "London", "E3 4EF", "020 0000 0014")
        _add_account(conn, "warehouse", "active", "Demo Warehouse Keeper", "Topline Wholesale Group Ltd", "wh1@topline.test",
                     admin, "Birmingham", "B12 8QA", "0121 000 0101")
        _add_account(conn, "accountant", "active", "Demo Accountant", "Topline Wholesale Group Ltd", "acc1@topline.test",
                     admin, "Birmingham", "B12 8QA", "0121 000 0102")
        _add_account(conn, "driver", "active", "Demo Driver", "Topline Wholesale Group Ltd", "drv1@topline.test",
                     admin, "Birmingham", "B12 8QA", "07700 900103")
        conn.execute("""INSERT INTO warehouses(code,name,address,city,postcode,created_at) VALUES('WH-02','London depot',
                        'Unit 4, Trade Park','London','E3 4EF',?)""", (db.now_iso(),))
        conn.execute("INSERT INTO vehicles(code,plate,name,kind,capacity_kg,created_at) VALUES('VH-001','BX21 TLD','Van 1','van',1200,?)", (db.now_iso(),))
        conn.execute("""UPDATE vehicles SET make='Ford', model='Transit', year=2021, fuel_type='diesel', mot_due=?, insurance_due=?, tax_due=?,
                        service_interval_km=15000, service_interval_days=365, odometer_km=48200 WHERE code='VH-001'""",
                     (db.date_plus(12), db.date_plus(200), db.date_plus(150)))
        conn.execute("INSERT INTO fuel_logs(vehicle_id,date,litres,cost_p,odometer_km,created_at) VALUES(1,?,52.4,8210,48000,?)", (db.date_plus(-6), db.now_iso()))
        conn.execute("INSERT INTO vehicle_services(vehicle_id,date,kind,odometer_km,cost_p,supplier,created_at) VALUES(1,?,'service',40100,21500,'Midlands Van Centre',?)", (db.date_plus(-120), db.now_iso()))
        for nm, cat, sn in (("Walk-in chiller", "chiller", "CH-2201"), ("Reach forklift", "forklift", "FK-8841")):
            cur = conn.execute("INSERT INTO assets(name,category,warehouse_id,serial_no,status,created_at) VALUES(?,?,1,?,'active',?)", (nm, cat, sn, db.now_iso()))
            db.set_code(conn, "assets", cur.lastrowid, "AS", 4)
        conn.execute("INSERT INTO asset_schedules(asset_id,title,every_days,next_due,priority) VALUES(1,'Quarterly chiller service',90,?, 'normal')", (db.date_plus(30),))
        import maintenance
        maintenance.wo_create(conn, {"id": admin}, {"title": "Replace forklift battery", "asset_id": 2, "priority": "high", "description": "Battery holds charge for under 2 hours."}, _in_tx=True)
        import barcodes
        for pid, in conn.execute("SELECT id FROM products").fetchall():
            conn.execute("UPDATE products SET barcode=?, carton_barcode=?, pick_location='A'||((id-1)/8+1)||'-'||printf('%02d', (id-1)%8+1) WHERE id=?",
                         (barcodes.with_check("5060%08d" % pid), barcodes.with_check("1506%09d" % pid), pid))
        for nm, lo, hi, temps in (("Chiller room", 0.0, 5.0, (3.2, 3.8, 4.1)), ("Dry store", 5.0, 25.0, (18.5, 19.2, 20.0))):
            cur = conn.execute("INSERT INTO storage_zones(name,warehouse_id,min_c,max_c,created_at) VALUES(?,1,?,?,?)", (nm, lo, hi, db.now_iso()))
            for i, t in enumerate(temps):
                conn.execute("INSERT INTO temp_logs(zone_id,temp_c,in_range,logged_at,logged_by) VALUES(?,?,1,?,?)",
                             (cur.lastrowid, t, db.plus(hours=-(len(temps) - i) * 6), admin))
        # prices: distributors get 8% off, bulk tiers on drinks, a time-limited special price for one customer
        prods = db.rows(conn.execute("SELECT p.id, p.sku, p.base_price_p, c.slug, c.group_slug FROM products p JOIN categories c ON c.id=p.category_id"))
        now = db.now_iso()
        for p in prods:
            conn.execute("INSERT INTO price_rules(product_id,role_scope,min_qty,unit_price_p,label,created_at) VALUES(?,?,?,?,?,?)",
                         (p["id"], "distributor", 1, int(p["base_price_p"] * 0.92) // 5 * 5, "Distributor price", now))
            if p["slug"] in ("fruit-juice", "soft-drinks", "energy-drinks"):
                conn.execute("INSERT INTO price_rules(product_id,min_qty,unit_price_p,label,created_at) VALUES(?,?,?,?,?)",
                             (p["id"], 10, int(p["base_price_p"] * 0.95) // 5 * 5, "10+ cartons", now))
                conn.execute("INSERT INTO price_rules(product_id,min_qty,unit_price_p,label,created_at) VALUES(?,?,?,?,?)",
                             (p["id"], 40, int(p["base_price_p"] * 0.93) // 5 * 5, "Pallet offer", now))
        import catalog
        by_sku = {p["sku"]: p["id"] for p in prods}
        for sku, units in (("EN-001", [("piece", 24, 69, 62)]), ("SC-015", [("kg", 60, 195, 178), ("half_kg", 120, 105, 96)])):
            if sku in by_sku:                                # one product, several sale units
                catalog.save_units(conn, {"id": admin}, by_sku[sku], [{"sale_unit": u, "qty": q, "price_p": a, "dist_price_p": d, "barcode": barcodes.with_check("50609%07d" % (by_sku[sku] * 100 + q))} for u, q, a, d in units])
        for p in prods[:3]:
            conn.execute("""INSERT INTO price_rules(product_id,account_id,min_qty,unit_price_p,valid_from,valid_to,label,created_at)
                            VALUES(?,?,?,?,?,?,?,?)""",
                         (p["id"], c1, 1, int(p["base_price_p"] * 0.95) // 5 * 5, db.today(), db.date_plus(30),
                          "Launch special", now))
        # distributor 2 does not sell fragrances
        for p in prods:
            if p["slug"] in ("perfume", "perfumed-water", "solid-perfume"):
                conn.execute("INSERT INTO product_visibility_rules(account_id,product_id) VALUES(?,?)", (d2, p["id"]))
        # stock: deterministic mix of healthy / low / zero so every flow can be tried
        rnd = random.Random(7)
        for p in prods:
            roll = rnd.random()
            qty = 0 if roll < 0.10 else rnd.randint(2, 9) if roll < 0.25 else rnd.randint(25, 160)
            conn.execute("UPDATE inventory_balances SET on_hand=? WHERE product_id=?", (qty, p["id"]))
            conn.execute("UPDATE products SET cost_p=? WHERE id=?", (int(p["base_price_p"] * 0.72), p["id"]))   # demo cost, ~28% margin
            if qty:
                conn.execute("""INSERT INTO stock_movements(product_id,type,qty,note,by_account_id,created_at)
                                VALUES(?,?,?,?,?,?)""", (p["id"], "receipt", qty, "Opening stock (demo)", admin, now))
                # demo batches: food & drinks carry an expiry date, a few are close to it
                expiry = None
                if p["group_slug"] in ("beverages", "food"):
                    expiry = db.date_plus(rnd.choice([21, 38, 55] if rnd.random() < 0.15 else [150, 240, 330, 420]))
                conn.execute(
                    """INSERT INTO stock_batches(product_id,batch_no,expiry_date,qty_received,qty_remaining,unit_cost_p,received_at)
                       VALUES(?,?,?,?,?,?,?)""", (p["id"], "OPEN-" + p["sku"], expiry, qty, qty, int(p["base_price_p"] * 0.72), now))
    # repacking recipe (two big packs make three retail packs) and a few staff records
    big = [r["product_id"] for r in db.rows(conn.execute("SELECT product_id FROM inventory_balances WHERE on_hand>=60 ORDER BY product_id LIMIT 3"))]
    if len(big) == 3:
        cur = conn.execute("INSERT INTO boms(name,output_product_id,output_qty,labour_p,shelf_life_days,notes,created_at) VALUES('Repack into retail packs',?,?,?,?,?,?)",
                           (big[0], 24, 600, 120, "Demo recipe", db.now_iso()))
        db.set_code(conn, "boms", cur.lastrowid, "BM", 4)
        conn.execute("INSERT INTO bom_items(bom_id,product_id,qty) VALUES(?,?,?)", (cur.lastrowid, big[1], 6))
        conn.execute("INSERT INTO bom_items(bom_id,product_id,qty) VALUES(?,?,?)", (cur.lastrowid, big[2], 4))
    for nm, em, title, dept, ptype, rate, hrs in (("Omar Hassan", "wh1@topline.test", "Warehouse lead", "Warehouse", "hourly", 1250, 40),
                                                  ("Sara Ali", "acc1@topline.test", "Accounts assistant", "Office", "salary", 2600000, 37.5),
                                                  ("Khalid Saleh", "drv1@topline.test", "Delivery driver", "Transport", "hourly", 1180, 40)):
        acct = conn.execute("SELECT id FROM accounts WHERE email=?", (em,)).fetchone()
        cur = conn.execute("""INSERT INTO employees(name,job_title,department,employment_type,pay_type,pay_rate_p,hours_per_week,leave_days,start_date,account_id,created_at)
                              VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (nm, title, dept, "full_time", ptype, rate, hrs, 28, db.date_plus(-400), acct[0] if acct else None, db.now_iso()))
        db.set_code(conn, "employees", cur.lastrowid, "EMP", 4)
    accounting.start(conn)          # books open with the demo stock; everything after this posts automatically
    # sample orders through the real service layer
    adm = conn.execute("SELECT * FROM accounts WHERE id=?", (admin,)).fetchone()
    dist1 = conn.execute("SELECT * FROM accounts WHERE id=?", (d1,)).fetchone()
    stocked = [p["id"] for p in db.rows(conn.execute(
        "SELECT product_id AS id FROM inventory_balances WHERE on_hand-reserved>=30 ORDER BY product_id LIMIT 6"))]
    low = db.rows(conn.execute("SELECT product_id AS id, on_hand FROM inventory_balances WHERE on_hand BETWEEN 1 AND 9 LIMIT 1"))
    if len(stocked) >= 4:
        o1 = orders.create_reservation(conn, dist1, c1, [{"product_id": stocked[0], "qty": 12}, {"product_id": stocked[1], "qty": 6}],
                                       "Weekly order")["order"]
        o2 = orders.create_reservation(conn, dist1, c2, [{"product_id": stocked[2], "qty": 8}], "Restaurant order")["order"]
        inv = orders.convert_to_invoice(conn, dist1, o1["id"])
        orders.convert_to_invoice(conn, dist1, o2["id"])          # a second, unpaid invoice that is ready to ship
        billing.record_payment(conn, adm, inv["invoice_id"], 5000, "bank_transfer", "BACS demo")
        drv = conn.execute("SELECT id FROM accounts WHERE email='drv1@topline.test'").fetchone()[0]
        deliveries.create(conn, adm, {"invoice_id": inv["invoice_id"], "driver_id": drv, "vehicle_id": 1, "scheduled_date": db.today(), "window_from": "09:00", "window_to": "12:00"})
        orders.create_reservation(conn, dist1, c2, [{"product_id": stocked[3], "qty": 5, "disc_kind": "pct", "disc_value": 500}],
                                  charges=[{"kind": "shipping", "description": "Delivery to Coventry", "amount_p": 1500, "vat_rate": 20}])
        if low:
            orders.create_reservation(conn, adm, c4, [{"product_id": low[0]["id"], "qty": low[0]["on_hand"] + 15}],
                                      "Will partly back-order")
    seed_purchasing(conn)
    seed_container(conn, adm)
    for nm, biz, src, st, val, nxt in (("Hamza Noor", "Al-Noor Grocers", "walk_in", "new", 180000, 2), ("Yusuf Rahman", "Spice Route Cafe", "referral", "contacted", 90000, -3),
                                       ("Mariam Aziz", "Aziz Mini Market", "whatsapp", "qualified", 250000, 5)):
        cur = conn.execute("INSERT INTO leads(name,business_name,city,source,status,owner_id,est_monthly_p,next_action_date,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (nm, biz, "Birmingham", src, st, admin, val, db.date_plus(nxt), db.now_iso(), db.now_iso()))
        db.set_code(conn, "leads", cur.lastrowid, "LD", 4)
    import support
    support.create(conn, conn.execute("SELECT * FROM accounts WHERE id=?", (c1,)).fetchone(),
                   {"subject": "Two cartons arrived damaged", "body": "Delivery yesterday: two juice cartons were crushed. Photos available.", "category": "delivery", "priority": "high"})
    import whatsapp_in
    conn.execute("UPDATE accounts SET whatsapp_number='+44 7700 900101' WHERE id=?", (c1,))
    whatsapp_in.handle_payload(conn, {"entry": [{"changes": [{"value": {"messages": [{"id": "wamid.demo1", "from": "447700900101", "type": "text",
                                                                                      "text": {"body": "Hi, please send:\nEN-001 x 4\n2 cartons EN-003\nand something for the shop"}}]}}]}]})
    seed_offers(conn, adm, dist1, c1)


WIPE_ORDER = ["profit_invoice_items", "profit_invoices", "category_covers", "offer_sends", "offer_items", "offers", "order_requests", "distributor_payouts", "wa_messages", "cash_plan_items", "ticket_messages", "tickets", "crm_activities", "leads", "pos_sales", "pos_shifts", "payroll_records", "attendance", "leave_requests", "employees", "production_orders", "bom_items", "boms", "recalls", "non_conformances", "temp_logs", "storage_zones", "stocktake_lines", "stocktakes", "wh_exceptions", "pick_list_items", "pick_lists", "fleet_alert_log", "work_orders", "asset_schedules", "assets", "vehicle_checks", "vehicle_services", "fuel_logs", "outbox", "password_resets", "delivery_events", "deliveries", "vehicles", "bank_lines", "journal_lines", "journal_entries", "supplier_payments", "supplier_bills", "purchase_order_items", "purchase_orders", "suppliers", "stock_transfer_items", "stock_transfers", "warehouse_stock", "event_log", "notifications", "payments", "credit_note_charges", "credit_note_items", "credit_notes", "invoice_charges", "invoice_item_batches",
              "invoice_items", "invoices", "expense_files", "container_costs", "expenses", "expense_exports", "container_fx", "fx_cache", "container_items", "containers", "stock_batches", "backorders", "reservation_charges", "reservation_items",
              "reservations", "stock_receipt_items", "stock_receipts", "stock_movements", "inventory_balances",
              "product_visibility_rules", "price_rules", "products", "categories", "sessions", "accounts"]


def wipe(conn):
    conn.execute("PRAGMA foreign_keys=OFF")
    with db.tx(conn):
        for t in WIPE_ORDER:
            conn.execute("DELETE FROM %s" % t)
        conn.execute("DELETE FROM warehouses WHERE id<>1")
        conn.execute("DELETE FROM settings WHERE key IN ('accounting_start','books_locked_until')")
    conn.execute("PRAGMA foreign_keys=ON")


def run(conn, demo=True):
    n = seed_catalog(conn)
    ensure_admin(conn)
    if demo:
        seed_demo(conn)
        inventory.check_batches(conn)
    return n




def seed_container(conn, adm):
    """A container bought in US dollars with one approved cost from the Expenses section, plus a receipt waiting for approval."""
    import containers
    import expenses
    acc = conn.execute("SELECT * FROM accounts WHERE email='acc1@topline.test'").fetchone()
    prods = db.rows(conn.execute("SELECT id, base_price_p FROM products WHERE active=1 AND base_price_p>0 ORDER BY id LIMIT 4"))
    c = containers.save(conn, adm, {"supplier": "Hodeidah Foods Export", "reference": "MSKU-DEMO-01", "arrival_date": db.date_plus(14), "goods_currency": "USD", "note": "Demo container - example rate",
                                    "fx": {"USD": {"rate": "0.75", "source": "manual"}},
                                    "items": [{"product_id": p["id"], "qty": q, "unit_cost_orig_m": int(p["base_price_p"] * 0.6 / 0.75) * 10} for p, q in zip(prods, (240, 180, 120, 60))],
                                    "costs": [{"kind": "freight", "currency": "USD", "amount_orig_m": 1850000, "note": "Sea freight"}, {"kind": "duty", "amount_p": 32000}]})
    e = expenses.save(conn, acc, {"vendor": "Midlands Customs Brokers", "invoice_no": "MCB-1042", "expense_date": db.today(), "category": "clearance", "total_c": 28800, "vat_c": 4800,
                                  "pay_method": "bank_transfer", "container_id": c["id"], "note": "Demo expense"})
    expenses.approve(conn, adm, e["id"])
    expenses.save(conn, acc, {"vendor": "Albion Road Service Station", "invoice_no": "R-55817", "expense_date": db.today(), "category": "fuel", "total_c": 6420, "vat_c": 1070, "pay_method": "card", "note": "Van 1 - demo"})


def seed_purchasing(conn):
    """Two demo suppliers and an ordered purchase order (called at the end of seed_demo)."""
    if conn.execute("SELECT COUNT(*) FROM suppliers").fetchone()[0]:
        return
    adm = conn.execute("SELECT * FROM accounts WHERE role='admin'").fetchone()
    s1 = purchasing.save_supplier(conn, adm, {"name": "Al Yemen Imports Ltd", "contact_name": "Khaled", "email": "orders@alyemen.test",
                                              "phone": "020 0000 0201", "city": "London", "postcode": "E16 2AB", "payment_terms_days": 30})
    purchasing.save_supplier(conn, adm, {"name": "Midlands Packaging & Supplies", "city": "Birmingham", "payment_terms_days": 14})
    prods = db.rows(conn.execute("SELECT id FROM products WHERE active=1 AND cost_p IS NOT NULL ORDER BY id LIMIT 3"))
    if prods:
        po = purchasing.save_po(conn, adm, {"supplier_id": s1["id"], "expected_date": db.date_plus(10), "note": "Demo order",
                                            "items": [{"product_id": p["id"], "qty": 40} for p in prods]})
        purchasing.set_po_status(conn, adm, po["id"], "send")


def seed_offers(conn, adm, dist1, customer_id):
    """One running company offer, one of the distributor's own, a basket request, and a WhatsApp question with the agent's suggested answer."""
    import json
    import offers
    import order_requests
    import wa_agent
    pick = lambda cat, n: db.rows(conn.execute("""SELECT p.id, p.base_price_p FROM products p JOIN categories c ON c.id=p.category_id JOIN inventory_balances b ON b.product_id=p.id
                                                  WHERE c.slug=? AND b.on_hand>=10 ORDER BY p.sort LIMIT ?""", (cat, n)))
    juice = pick("fruit-juice", 5) + pick("energy-drinks", 2) + pick("snacks", 1)
    sweet = pick("biscuits", 2) + pick("dates", 2) + pick("tea", 2)
    for who, title, note, items, pct, token in ((adm, "عروض المشروبات | Drinks offers", "Order this week while stocks last.", juice, 95, "demo-drinks-offer"),
                                                (dist1, "ضيافة نهاية الأسبوع | Weekend hospitality", None, sweet, 96, "demo-weekend-offer")):
        if items:
            o = offers.save(conn, who, {"title": title, "note": note, "valid_from": db.today(), "valid_to": db.date_plus(21),
                                        "items": [{"product_id": i["id"], "price_p": (i["base_price_p"] * pct // 100 + 4) // 5 * 5} for i in items]})
            conn.execute("UPDATE offers SET token=? WHERE id=?", (token, o["id"]))
            offers.set_status(conn, who, o["id"], "active")
    cust = conn.execute("SELECT * FROM accounts WHERE id=?", (customer_id,)).fetchone()
    order_requests.create(conn, cust, [{"product_id": i["id"], "qty": q} for i, q in zip(juice, (3, 2, 5))], "Please deliver before noon")
    text = "السلام عليكم، هل عصير راني مانجو متوفر؟"
    ans = wa_agent.answer(conn, text, customer_id, [])
    conn.execute("INSERT INTO wa_messages(wa_message_id,from_number,account_id,msg_type,body,parsed,received_at,intent,reply) VALUES('wamid.demo2','+447700900101',?,'text',?,?,?,?,?)",
                 (customer_id, text, json.dumps([]), db.now_iso(), ans["intent"], ans["reply"]))


if __name__ == "__main__":
    c = db.connect()
    db.migrate(c)
    if "--reset" in sys.argv:
        wipe(c)
    print("products seeded:", run(c, demo="--no-demo" not in sys.argv))
