"""Strict input handling: no float/bool/huge quantities, no 5xx on odd request bodies."""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_flows import Base, orders, db, ApiError, catalog, inventory, billing  # noqa: E402


class TestWhole(unittest.TestCase):
    def test_accepts(self):
        for v, n in ((3, 3), ("3", 3), (" 7 ", 7), (4.0, 4), (-2, -2), ("+5", 5)):
            self.assertEqual(db.whole(v), n)

    def test_rejects(self):
        for v in (1.5, True, False, None, "1e9", "abc", "", [], {}, 10 ** 16, float("inf"), float("nan"), "9" * 30, "1.0"):
            with self.assertRaises((TypeError, ValueError, OverflowError), msg=repr(v)):
                db.whole(v)


class TestOrderQuantities(Base):
    def reserve(self, qty):
        return self.order(self.d1, self.c1, self.p["id"], qty)

    def test_bad_quantities_rejected(self):
        self.stock(self.p["id"], 100)
        for q in (1.5, True, "x", None, 0, -1, db.MAX_LINE_QTY + 1, 10 ** 12, float("inf")):
            with self.assertRaises(ApiError, msg=repr(q)):
                self.reserve(q)
        self.assertEqual(self.bal(self.p["id"])["reserved"], 0)

    def test_integer_like_quantities_accepted(self):
        self.stock(self.p["id"], 100)
        self.reserve("2")
        self.reserve(3.0)
        self.assertEqual(self.bal(self.p["id"])["reserved"], 5)


class TestProductValidation(Base):
    def test_ranges(self):
        for bad in ({"base_price_p": -1}, {"base_price_p": 10 ** 10}, {"base_price_p": 1.5}, {"vat_rate": 150}, {"vat_rate": -1},
                    {"name": 5}, {"units_per_carton": -3}):
            data = dict({"name": "X", "base_price_p": 100, "vat_rate": 0}, **bad)
            with self.assertRaises(ApiError, msg=str(bad)):
                catalog.save_product(self.conn, data, self.p["id"])

    def test_price_rules_validation(self):
        for rules in ("x", [5], [{"unit_price_p": -1}], [{"unit_price_p": 1.5}], [{}]):
            with self.assertRaises(ApiError, msg=repr(rules)):
                catalog.replace_rules(self.conn, self.p["id"], rules)
        with self.assertRaises(ApiError):
            catalog.replace_rules(self.conn, 10 ** 9, [])

    def test_min_level_validation(self):
        for bad in (None, "x", 1.5, True):
            with self.assertRaises(ApiError):
                inventory.set_min_level(self.conn, self.admin, self.p["id"], bad)
        with self.assertRaises(ApiError):
            inventory.set_min_level(self.conn, self.admin, 10 ** 9, 5)


class TestHttpFuzz(unittest.TestCase):
    """Odd bodies must never produce a 5xx."""

    @classmethod
    def setUpClass(cls):
        import app as appmod
        from http.server import ThreadingHTTPServer
        cls.conn = db.connect()
        db.migrate(cls.conn)
        import seed
        seed.wipe(cls.conn)
        seed.run(cls.conn, demo=True)
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), appmod.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def call(self, path, body, method="POST", cookie=None):
        req = urllib.request.Request("http://127.0.0.1:%d/api/v1%s" % (self.port, path), json.dumps(body).encode(), method=method,
                                     headers={"Content-Type": "application/json", **({"Cookie": cookie} if cookie else {})})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.headers.get("Set-Cookie")
        except urllib.error.HTTPError as e:
            return e.code, None

    def test_login_with_wrong_types(self):
        for body in ({"email": 5, "password": "x"}, {"email": [], "password": []}, {"email": "a@b.c", "password": {"x": 1}}, [], "s", None):
            code, _ = self.call("/auth/login", body)
            self.assertLess(code, 500, msg=repr(body))
            self.assertGreaterEqual(code, 400)

    def test_huge_path_id(self):
        code, ck = self.call("/auth/login", {"email": "admin@topline.test", "password": "Admin123!"})
        self.assertEqual(code, 200)
        cookie = ck.split(";")[0]
        for path, m in (("/admin/products/99999999999999999999", "PUT"), ("/admin/warehouses/99999999999999999999", "PUT"),
                        ("/admin/inventory/99999999999999999999/min-level", "PUT"), ("/admin/outbox/99999999999999999999/retry", "POST")):
            code, _ = self.call(path, {"name": "x", "min_level": 1}, m, cookie)
            self.assertIn(code, (400, 404), msg=path)
        code, _ = self.call("/admin/inventory/receipts", {"items": 5}, "POST", cookie)
        self.assertEqual(code, 400)
        code, _ = self.call("/admin/products/1", {"name": "x", "base_price_p": 10 ** 40}, "PUT", cookie)
        self.assertEqual(code, 400)


if __name__ == "__main__":
    unittest.main()
