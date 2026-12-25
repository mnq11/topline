"""Business-rule tests. Run:  python -m unittest discover -s tests -v"""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from http.cookiejar import CookieJar

TMP = tempfile.mkdtemp()
os.environ["TOPLINE_DB"] = os.path.join(TMP, "test.db")
os.environ["TOPLINE_PBKDF2"] = "1000"
os.environ["TOPLINE_QUIET"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))

import accounts, app, billing, catalog, cron, db, inventory, orders, seed  # noqa: E402
from db import ApiError  # noqa: E402


def acct(conn, email):
    return conn.execute("SELECT * FROM accounts WHERE email=?", (email,)).fetchone()


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = db.connect()
        db.migrate(cls.conn)

    def setUp(self):
        seed.wipe(self.conn)
        self.conn.execute("UPDATE settings SET value='1' WHERE key='vat_registered'")     # settings survive a wipe
        seed.run(self.conn, demo=True)
        self.conn.execute("UPDATE offers SET status='ended'")      # the demo offers would change the prices these tests count on
        c = self.conn
        self.admin, self.d1, self.d2 = acct(c, "admin@topline.test"), acct(c, "dist1@topline.test"), acct(c, "dist2@topline.test")
        self.c1, self.c2, self.c3, self.c4 = (acct(c, "cust%d@topline.test" % i) for i in (1, 2, 3, 4))
        self.p = self.product("MR-001")
        self.q = self.product("PF-001")

    def product(self, sku):
        return self.conn.execute("SELECT * FROM products WHERE sku=?", (sku,)).fetchone()

    def stock(self, pid, on_hand):
        self.conn.execute("DELETE FROM stock_batches WHERE product_id=?", (pid,))      # tests work with un-batched stock
        self.conn.execute("UPDATE inventory_balances SET on_hand=?, reserved=0, backordered=0 WHERE product_id=?", (on_hand, pid))

    def bal(self, pid):
        return dict(self.conn.execute("SELECT * FROM inventory_balances WHERE product_id=?", (pid,)).fetchone())

    def order(self, actor, customer, pid, qty, **kw):
        return orders.create_reservation(self.conn, actor, customer["id"], [{"product_id": pid, "qty": qty}], **kw)["order"]


class TestSeed(Base):
    def test_catalogue_loaded(self):
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM products WHERE root_id IS NULL").fetchone()[0], 157)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM products WHERE root_id IS NULL AND image IS NOT NULL").fetchone()[0], 157)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0], 23)

    def test_check_constraints_block_overreserve(self):
        with self.assertRaises(Exception):
            self.conn.execute("UPDATE inventory_balances SET reserved=on_hand+1 WHERE product_id=?", (self.p["id"],))


class TestReservations(Base):
    def test_full_hold_for_seven_days(self):
        self.stock(self.p["id"], 50)
        o = self.order(self.d1, self.c1, self.p["id"], 20)
        self.assertEqual(o["status"], "active")
        self.assertEqual(self.bal(self.p["id"])["reserved"], 20)
        self.assertEqual(o["items"][0]["qty_reserved"], 20)
        days = (db.dt.datetime.strptime(o["expires_at"], "%Y-%m-%dT%H:%M:%SZ") - db.utcnow().replace(tzinfo=None)).total_seconds() / 86400
        self.assertTrue(6.99 < days <= 7.0, days)

    def test_partial_hold_rest_backordered(self):
        self.stock(self.p["id"], 10)
        o = self.order(self.d1, self.c1, self.p["id"], 25)
        b = self.bal(self.p["id"])
        self.assertEqual((b["reserved"], b["backordered"], b["on_hand"]), (10, 15, 10))
        self.assertEqual(o["items"][0]["qty_requested"], 25)
        self.assertEqual(o["backorders"][0]["qty_needed"], 15)

    def test_zero_stock_only_backorder_no_hold(self):
        self.stock(self.p["id"], 0)
        o = self.order(self.d1, self.c1, self.p["id"], 7)
        self.assertEqual(o["status"], "backordered")
        self.assertIsNone(o["expires_at"])
        self.assertEqual(self.bal(self.p["id"])["backordered"], 7)
        self.assertEqual(self.bal(self.p["id"])["reserved"], 0)

    def test_no_double_booking_under_concurrency(self):
        self.stock(self.p["id"], 30)
        errors = []

        def worker(i):
            conn = db.connect()
            try:
                orders.create_reservation(conn, self.d1 if i % 2 else self.admin, self.c1["id"] if i % 2 else self.c1["id"],
                                          [{"product_id": self.p["id"], "qty": 4}])
            except Exception as ex:  # pragma: no cover
                errors.append(ex)
            finally:
                conn.close()
        ts = [threading.Thread(target=worker, args=(i,)) for i in range(16)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(errors, [])
        b = self.bal(self.p["id"])
        self.assertEqual(b["reserved"], 30)          # 7 orders x 4 fit; the 8th takes the last 2 -> exactly on_hand, never more
        self.assertLessEqual(b["reserved"], b["on_hand"])
        self.assertEqual(b["reserved"] + b["backordered"], 16 * 4)

    def test_idempotency_key_replays(self):
        self.stock(self.p["id"], 50)
        a = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": 3}], idem="k1")
        b = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": 3}], idem="k1")
        self.assertTrue(b["replayed"])
        self.assertEqual(a["order"]["id"], b["order"]["id"])
        self.assertEqual(self.bal(self.p["id"])["reserved"], 3)

    def test_permissions_and_rules(self):
        self.stock(self.p["id"], 50)
        with self.assertRaises(ApiError) as e:       # another distributor's customer
            self.order(self.d1, self.c4, self.p["id"], 1)
        self.assertEqual(e.exception.status, 403)
        with self.assertRaises(ApiError) as e:       # pending customer
            self.order(self.d1, self.c3, self.p["id"], 1)
        self.assertEqual(e.exception.code, "customer_not_active")
        with self.assertRaises(ApiError):            # customers cannot create orders
            self.order(self.c1, self.c1, self.p["id"], 1)
        accounts.set_hidden_products(self.conn, self.admin, self.c1["id"], [self.p["id"]])
        with self.assertRaises(ApiError) as e:       # hidden product
            self.order(self.d1, self.c1, self.p["id"], 1)
        self.assertEqual(e.exception.code, "product_unavailable")


class TestBackorderFlow(Base):
    def test_receipt_allocates_fifo_with_new_seven_day_holds(self):
        pid = self.p["id"]
        self.stock(pid, 0)
        first = self.order(self.d1, self.c1, pid, 10)
        second = self.order(self.d1, self.c2, pid, 10)
        res = inventory.receive_stock(self.conn, self.admin, [{"product_id": pid, "qty": 14}], "SUP-1")
        self.assertEqual([a["qty"] for a in res["allocations"]], [10, 4])      # oldest first
        b = self.bal(pid)
        self.assertEqual((b["on_hand"], b["reserved"], b["backordered"]), (14, 14, 6))
        bos = {x["origin_reservation_id"]: x for x in orders.list_backorders(self.conn, self.admin)}
        self.assertEqual(bos[first["id"]]["status"], "allocated")
        self.assertEqual(bos[second["id"]]["status"], "partially_allocated")
        new = [o for o in orders.list_orders(self.conn, self.admin) if o["source"] == "backorder"]
        self.assertEqual(len(new), 2)
        self.assertTrue(all(o["status"] == "active" and o["expires_at"] for o in new))
        n = self.conn.execute("SELECT COUNT(*) FROM notifications WHERE type='backorder_fulfilled'").fetchone()[0]
        self.assertGreaterEqual(n, 2)

    def test_expiry_releases_stock_and_feeds_waiting_queue(self):
        pid = self.p["id"]
        self.stock(pid, 10)
        held = self.order(self.d1, self.c1, pid, 10)
        waiting = self.order(self.d1, self.c2, pid, 6)
        self.assertEqual(waiting["status"], "backordered")
        self.conn.execute("UPDATE reservations SET expires_at=? WHERE id=?", (db.plus(hours=-1), held["id"]))
        out = cron.run_once(self.conn)
        self.assertIn(held["code"], out["expired"])
        self.assertEqual(orders.get_order(self.conn, held["id"])["status"], "expired")
        b = self.bal(pid)
        self.assertEqual((b["on_hand"], b["reserved"], b["backordered"]), (10, 6, 0))   # released 10 -> 6 went to the queue
        again = cron.run_once(self.conn)               # idempotent
        self.assertEqual(again["expired"], [])
        self.assertEqual(self.bal(pid)["reserved"], 6)

    def test_expiring_warning_sent_once(self):
        self.stock(self.p["id"], 10)
        o = self.order(self.d1, self.c1, self.p["id"], 2)
        self.conn.execute("UPDATE reservations SET expires_at=? WHERE id=?", (db.plus(hours=10), o["id"]))
        self.assertEqual(cron.run_once(self.conn)["expiring_warned"], [o["code"]])
        self.assertEqual(cron.run_once(self.conn)["expiring_warned"], [])

    def test_cancel_releases_and_withdraws_backorder(self):
        pid = self.p["id"]
        self.stock(pid, 5)
        o = self.order(self.d1, self.c1, pid, 12)
        orders.cancel_reservation(self.conn, self.d1, o["id"])
        b = self.bal(pid)
        self.assertEqual((b["reserved"], b["backordered"]), (0, 0))
        with self.assertRaises(ApiError):
            orders.cancel_reservation(self.conn, self.d1, o["id"])

    def test_adjust_cannot_go_below_reserved(self):
        self.stock(self.p["id"], 10)
        self.order(self.d1, self.c1, self.p["id"], 8)
        with self.assertRaises(ApiError) as e:
            inventory.adjust_stock(self.conn, self.admin, self.p["id"], -5)
        self.assertEqual(e.exception.code, "below_reserved")
        inventory.adjust_stock(self.conn, self.admin, self.p["id"], -2)
        self.assertEqual(self.bal(self.p["id"])["on_hand"], 8)


class TestInvoicing(Base):
    def make_invoice(self, qty=10):
        self.stock(self.p["id"], 40)
        o = self.order(self.d1, self.c2, self.p["id"], qty)
        inv = orders.convert_to_invoice(self.conn, self.d1, o["id"])
        return o, billing.get_invoice(self.conn, inv["invoice_id"])

    def test_convert_moves_stock_and_prices(self):
        o, inv = self.make_invoice(10)
        b = self.bal(self.p["id"])
        self.assertEqual((b["on_hand"], b["reserved"]), (30, 0))
        self.assertEqual(inv["subtotal_p"], 10 * self.p["base_price_p"])
        self.assertEqual(inv["vat_p"], inv["subtotal_p"] * 20 // 100)   # VAT-registered by default
        self.assertEqual(orders.get_order(self.conn, o["id"])["status"], "converted")
        with self.assertRaises(ApiError):
            orders.convert_to_invoice(self.conn, self.d1, o["id"])

    def test_no_vat_when_not_registered(self):
        self.conn.execute("UPDATE settings SET value='0' WHERE key='vat_registered'")
        _, inv = self.make_invoice(10)
        self.assertEqual(inv["vat_p"], 0)
        self.assertEqual(inv["total_p"], inv["subtotal_p"])

    def test_payments_partial_full_and_overpay(self):
        _, inv = self.make_invoice(10)
        billing.record_payment(self.conn, self.admin, inv["id"], 1000, idem="p1")
        again = billing.record_payment(self.conn, self.admin, inv["id"], 1000, idem="p1")
        self.assertTrue(again["replayed"])
        cur = billing.get_invoice(self.conn, inv["id"])
        self.assertEqual((cur["paid_p"], cur["status"]), (1000, "partially_paid"))
        with self.assertRaises(ApiError) as e:
            billing.record_payment(self.conn, self.admin, inv["id"], inv["total_p"])
        self.assertEqual(e.exception.code, "overpayment")
        billing.record_payment(self.conn, self.admin, inv["id"], inv["total_p"] - 1000)
        self.assertEqual(billing.get_invoice(self.conn, inv["id"])["status"], "paid")

    def test_overdue_job(self):
        _, inv = self.make_invoice(2)
        self.conn.execute("UPDATE invoices SET due_date=? WHERE id=?", (db.date_plus(-3), inv["id"]))
        self.assertEqual(cron.run_once(self.conn)["overdue"], [inv["code"]])
        self.assertEqual(billing.get_invoice(self.conn, inv["id"])["status"], "overdue")
        self.assertEqual(cron.run_once(self.conn)["overdue"], [])

    def test_expired_reservation_cannot_be_invoiced(self):
        self.stock(self.p["id"], 5)
        o = self.order(self.d1, self.c1, self.p["id"], 2)
        self.conn.execute("UPDATE reservations SET expires_at=? WHERE id=?", (db.plus(hours=-2), o["id"]))
        with self.assertRaises(ApiError) as e:
            orders.convert_to_invoice(self.conn, self.d1, o["id"])
        self.assertEqual(e.exception.code, "reservation_expired")


class TestPricing(Base):
    def test_precedence_and_validity(self):
        pid = self.q["id"]
        base = self.q["base_price_p"]
        c = self.conn
        c.execute("DELETE FROM price_rules WHERE product_id=?", (pid,))
        catalog.replace_rules(c, pid, [
            {"role_scope": "distributor", "min_qty": 1, "unit_price_p": base - 100},
            {"min_qty": 10, "unit_price_p": base - 200},                                 # tier for everybody
            {"account_id": self.c1["id"], "min_qty": 1, "unit_price_p": base - 50, "valid_to": db.date_plus(5)},
            {"account_id": self.c2["id"], "min_qty": 1, "unit_price_p": 1, "valid_to": db.date_plus(-1)},  # expired
        ])
        rules = lambda acc: catalog.active_rules(c, acc).get(pid, [])
        self.assertEqual(catalog.effective_price(base, rules(self.c1), 1)["unit_price_p"], base - 50)    # account beats tier
        self.assertEqual(catalog.effective_price(base, rules(self.c2), 1)["unit_price_p"], base)         # expired ignored
        self.assertEqual(catalog.effective_price(base, rules(self.c2), 12)["unit_price_p"], base - 200)  # tier
        self.assertEqual(catalog.effective_price(base, rules(self.d1), 1)["unit_price_p"], base - 100)   # role price
        self.assertEqual(catalog.price_tiers(base, rules(self.c2)), [{"min_qty": 10, "unit_price_p": base - 200}])

    def test_hidden_cascades_to_distributor_customers(self):
        accounts.set_hidden_products(self.conn, self.admin, self.d1["id"], [self.q["id"]])
        skus = {p["sku"] for p in catalog.list_products(self.conn, self.c1)}
        self.assertNotIn("PF-001", skus)
        skus4 = {p["sku"] for p in catalog.list_products(self.conn, self.c4)}      # other distributor's customer
        self.assertNotIn("PF-001", skus4)                                          # (d2 hides perfumes in the seed)
        self.assertIn("SN-001", skus4)


class TestHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        c = db.connect()
        db.migrate(c)
        seed.wipe(c)
        seed.run(c, demo=True)
        c.execute("UPDATE offers SET status='ended'")      # the demo offers would change the prices these tests count on
        c.close()
        cls.srv = app.make_server("127.0.0.1", 0)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def client(self):
        jar = CookieJar()
        op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

        def call(method, path, body=None, headers=None):
            req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), method=method,
                                         data=json.dumps(body).encode() if body is not None else None,
                                         headers=dict({"Content-Type": "application/json"}, **(headers or {})))
            try:
                r = op.open(req)
                return r.status, json.loads(r.read() or b"{}")
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read() or b"{}")
        return call

    def login(self, email, pw):
        call = self.client()
        st, _ = call("POST", "/api/v1/auth/login", {"email": email, "password": pw})
        self.assertEqual(st, 200)
        return call

    def test_auth_and_roles(self):
        anon = self.client()
        self.assertEqual(anon("GET", "/api/v1/products")[0], 401)
        self.assertEqual(anon("POST", "/api/v1/auth/login", {"email": "admin@topline.test", "password": "nope"})[0], 401)
        cust = self.login("cust1@topline.test", "Cust123!")
        st, prods = cust("GET", "/api/v1/products")
        self.assertEqual(st, 200)
        self.assertGreater(len(prods), 100)
        self.assertNotIn("on_hand", prods[0])                    # customers never see stock numbers
        self.assertEqual(cust("GET", "/api/v1/inventory")[0], 403)
        self.assertEqual(cust("POST", "/api/v1/reservations", {"customer_id": 1, "items": []})[0], 403)
        self.assertEqual(cust("PUT", "/api/v1/admin/settings", {"vat_registered": 1})[0], 403)

    def test_pending_account_cannot_login(self):
        call = self.client()
        st, body = call("POST", "/api/v1/auth/login", {"email": "cust3@topline.test", "password": "Cust123!"})
        self.assertEqual((st, body["error"]["code"]), (403, "account_pending"))

    def test_distributor_creates_customer_admin_approves(self):
        dist, admin = self.login("dist1@topline.test", "Dist123!"), self.login("admin@topline.test", "Admin123!")
        st, acc = dist("POST", "/api/v1/accounts", {"name": "New Shop", "email": "newshop@example.com", "role": "customer"})
        self.assertEqual(st, 201)
        self.assertEqual(acc["status"], "pending_approval")
        self.assertTrue(acc["temp_password"])
        self.assertEqual(dist("PATCH", "/api/v1/admin/accounts/%d/approve" % acc["id"])[0], 403)
        st, ok = admin("PATCH", "/api/v1/admin/accounts/%d/approve" % acc["id"])
        self.assertEqual((st, ok["status"]), (200, "active"))
        newc = self.client()
        self.assertEqual(newc("POST", "/api/v1/auth/login", {"email": "newshop@example.com", "password": acc["temp_password"]})[0], 200)

    def test_order_over_http_with_idempotency(self):
        admin, dist = self.login("admin@topline.test", "Admin123!"), self.login("dist1@topline.test", "Dist123!")
        pid = db.connect().execute("SELECT id FROM products WHERE sku='SC-001'").fetchone()[0]
        admin("POST", "/api/v1/admin/inventory/receipts", {"items": [{"product_id": pid, "qty": 40}]})
        cid = db.connect().execute("SELECT id FROM accounts WHERE email='cust1@topline.test'").fetchone()[0]
        body = {"customer_id": cid, "items": [{"product_id": pid, "qty": 5}]}
        st1, r1 = dist("POST", "/api/v1/reservations", body, {"Idempotency-Key": "abc"})
        st2, r2 = dist("POST", "/api/v1/reservations", body, {"Idempotency-Key": "abc"})
        self.assertEqual((st1, st2), (201, 200))
        self.assertEqual(r1["order"]["id"], r2["order"]["id"])
        st, inv = dist("POST", "/api/v1/reservations/%d/convert-to-invoice" % r1["order"]["id"])
        self.assertEqual(st, 200)
        st, _ = admin("POST", "/api/v1/invoices/%d/payments" % inv["invoice_id"], {"amount_p": 100})
        self.assertEqual(st, 201)
        st, dash = admin("GET", "/api/v1/dashboard")
        self.assertEqual(st, 200)
        self.assertIn("outstanding_p", dash)

    def test_static_and_exports(self):
        call = self.login("admin@topline.test", "Admin123!")
        st, data = call("GET", "/api/v1/catalogs/export?format=json")
        self.assertEqual(st, 200)
        self.assertGreater(len(data), 100)


if __name__ == "__main__":
    unittest.main()
