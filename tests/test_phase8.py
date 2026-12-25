"""Sale units, barcodes on the product form, expiry dates (batch and product), who sees them, reminders."""
import json
import unittest

from test_all_roles import Server
from test_phase5 import Base, ApiError, catalog, db
import accounts, inventory, orders  # noqa: E401


class TestExpiry(Base):
    def note(self, kind):
        return [json.loads(r[0]) for r in self.conn.execute("SELECT payload FROM notifications WHERE type=? AND account_id=? ORDER BY id", (kind, self.adm["id"]))]

    def fresh(self, **k):
        return catalog.save_product(self.conn, dict({"sku": "EX-%d" % self.conn.execute("SELECT COUNT(*) FROM products").fetchone()[0], "name": "Dated", "category": "tea", "base_price_p": 100}, **k))

    def near(self, pid):
        return inventory.expiry_map(self.conn).get(pid, inventory.NO_EXPIRY)["expiry_date"]

    def test_units(self):
        for u in catalog.SALE_UNITS:
            self.fresh(sale_unit=u)
        self.err("invalid_unit", self.fresh, sale_unit="handful")

    def test_unit_is_on_the_invoice_line(self):
        p = self.fresh(sale_unit="kg", name="Loose dates")
        inventory.receive_stock(self.conn, self.adm, [{"product_id": p, "qty": 5}])
        o = orders.create_reservation(self.conn, self.adm, self.c1["id"], [{"product_id": p, "qty": 2}])["order"]
        i = orders.convert_to_invoice(self.conn, self.adm, o["id"])
        self.assertEqual(self.conn.execute("SELECT description FROM invoice_items WHERE invoice_id=?", (i.get("invoice_id") or i["id"],)).fetchone()[0], "Loose dates (per kg)")

    def test_nearest_date(self):
        p = self.fresh(expiry_date=db.date_plus(200))
        self.assertEqual(self.near(p), db.date_plus(200))                                        # nothing received yet: the typed date
        inventory.receive_stock(self.conn, self.adm, [{"product_id": p, "qty": 5, "expiry_date": db.date_plus(90)}, {"product_id": p, "qty": 5, "expiry_date": db.date_plus(300)}])
        self.assertEqual(self.near(p), db.date_plus(90))                                         # the nearest date wins
        typed = lambda d: self.conn.execute("UPDATE products SET expiry_date=? WHERE id=?", (db.date_plus(d), p))
        typed(10)
        self.assertEqual(self.near(p), db.date_plus(10))                                         # a nearer typed date is shown at once
        typed(-1)
        self.assertEqual(self.near(p), db.date_plus(90))                                         # once it has passed, the dated batches speak for themselves
        self.assertNotIn(p, [b["product_id"] for b in inventory.list_batches(self.conn, "expired")])
        inventory.receive_stock(self.conn, self.adm, [{"product_id": p, "qty": 3}])
        self.assertIn(p, [b["product_id"] for b in inventory.list_batches(self.conn, "expired")])    # undated stock is what the passed date is about
        self.err("invalid_date", self.fresh, expiry_date="31/12/2027")

    def test_who_sees_the_date(self):
        p = self.fresh(expiry_date=db.date_plus(20))
        old = self.fresh(expiry_date=db.date_plus(-3))
        see = lambda who, target=None: {x["id"]: x.get("expiry_date") for x in catalog.list_products(self.conn, who, target)}
        self.assertEqual((see(self.adm)[p], see(self.d1)[p], see(self.d1, self.c1)[p], see(self.c1)[p]), (db.date_plus(20), db.date_plus(20), db.date_plus(20), None))
        self.conn.execute("UPDATE settings SET value='1' WHERE key='show_expiry_customers'")
        mine = see(self.c1)
        self.assertEqual((mine[p], mine[old]), (db.date_plus(20), None))                         # never "expired" to a customer
        self.assertNotIn("expiry_state", next(x for x in catalog.list_products(self.conn, self.c1) if x["id"] == p))

    def test_reminders(self):
        inventory.check_batches(self.conn)                                                       # whatever the demo data holds
        self.conn.execute("DELETE FROM notifications")
        p = self.fresh(expiry_date=db.date_plus(30))
        inventory.check_batches(self.conn)
        inventory.check_batches(self.conn)
        self.assertEqual([n["expiry"] for n in self.note("product_expiring")], [db.date_plus(30)])   # once
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM notifications n JOIN accounts a ON a.id=n.account_id WHERE a.role='warehouse'").fetchone()[0], 1)
        row = dict(self.conn.execute("SELECT * FROM products WHERE id=?", (p,)).fetchone())
        catalog.save_product(self.conn, dict(row, expiry_date=db.date_plus(-1)), p)
        inventory.check_batches(self.conn)
        self.assertEqual(len(self.note("product_expired")), 1)                                   # a corrected date is told again
        for _ in range(5):
            self.fresh(expiry_date=db.date_plus(15))
        inventory.check_batches(self.conn)
        self.assertEqual([n["n"] for n in self.note("many_expiring")], [5])                      # a long list is one message
        self.assertIn(p, [b["product_id"] for b in inventory.list_batches(self.conn, "expired")])


class TestForm(Server):
    def test_barcode_expiry_and_catalogue(self):
        do, A = self.do, "admin"
        self.assertEqual(do(A, "GET", "/settings")["company_name"], "Topline Wholesale Group Ltd")
        new = {"sku": "BC-1", "name": "Scan me", "category": "tea", "base_price_p": 500, "sale_unit": "piece", "barcode": "5012345678900", "carton_barcode": "", "expiry_date": "2031-05-09"}
        p = do(A, "POST", "/admin/products", new)["id"]
        for who in ("distributor", "warehouse", "customer"):
            st, r = self.ask(who, "GET", "/scan?code=5012345678900")
            if st != 403:
                self.assertEqual(r["product"]["id"], p, who)
        self.assertEqual(self.ask(A, "POST", "/admin/products", dict(new, sku="BC-2"))[1]["error"]["code"], "barcode_taken")
        self.assertFalse([x for x in do(A, "GET", "/admin/products") if x["sku"] == "BC-2"])     # refused as a whole, no half-saved product
        self.assertEqual(self.ask(A, "PUT", "/admin/products/%d" % p, dict(new, barcode="5012345678901"))[1]["error"]["code"], "invalid_check_digit")
        do("warehouse", "PUT", "/warehouse/labels/%d" % p, {"barcode": "5012345678900", "pick_location": "C1-01"})
        do(A, "PUT", "/admin/products/%d" % p, dict(new, name="Scan me too"))
        x = next(x for x in do(A, "GET", "/admin/products") if x["id"] == p)
        self.assertEqual((x["pick_location"], x["barcode"], x["expiry_date"], x["own_expiry_date"], x["sale_unit"]), ("C1-01", "5012345678900", "2031-05-09", "2031-05-09", "piece"))
        c1 = next(a["id"] for a in do(A, "GET", "/accounts") if a["email"] == "cust1@topline.test")
        page = lambda who, q="": self.raw("GET", "/api/v1/catalogs/export?format=html&cats=tea" + q, None, self.cookie[who])[2].decode()
        D = "Expiry: 9 May 2031"
        self.assertIn("Topline Wholesale Group Ltd", page(A))
        self.assertEqual([D in page(A), D in page(A, "&expiry=1"), D in page("customer"), D in page("distributor", "&expiry=1"), D in page("distributor", "&expiry=1&for_account_id=%d" % c1)], [False, True, False, True, False])
        do(A, "PUT", "/admin/settings", {"show_expiry_customers": 1})
        self.assertEqual([D in page("customer"), D in page("distributor", "&expiry=1&for_account_id=%d" % c1)], [True, True])


if __name__ == "__main__":
    unittest.main()
