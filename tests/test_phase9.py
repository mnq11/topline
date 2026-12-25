"""One product in several sale units: prices, opening cartons, waiting orders, returns, recalls, the till, and the books."""
import unittest

from test_all_roles import Server
from test_phase5 import ApiError, Base, billing, catalog, db, orders, pos, warehouse_ops
from test_phase7 import Whole as _Whole
import catalogue_html, inventory, quality  # noqa: E401

Trading, _Whole = _Whole, None              # the inherited tests already run in test_phase7


class Units(Base):
    def setUp(self):
        super().setUp()
        self.k = catalog.save_product(self.conn, {"sku": "RICE", "name": "Rice", "name_ar": "رز", "category": "tea", "base_price_p": 3000, "sale_unit": "sack", "vat_rate": 0, "cost_p": 1210})
        self.set([("kg", 24, 200, 150), ("half_kg", 48, 110, None)])
        self.kg, self.half = self.unit("kg"), self.unit("half_kg")

    def set(self, units, pid=None):
        with db.tx(self.conn):
            return catalog.save_units(self.conn, self.adm, pid or self.k, [dict(zip(("sale_unit", "qty", "price_p", "dist_price_p", "barcode"), u)) for u in units])

    def unit(self, code):
        return self.conn.execute("SELECT id FROM products WHERE root_id=? AND sale_unit=?", (self.k, code)).fetchone()[0]

    def row(self, pid):
        return dict(self.conn.execute("SELECT p.*, b.on_hand, b.reserved, b.backordered FROM products p JOIN inventory_balances b ON b.product_id=p.id WHERE p.id=?", (pid,)).fetchone())

    def receive(self, qty, cost=1210, **k):
        inventory.receive_stock(self.conn, self.adm, [dict({"product_id": self.k, "qty": qty, "unit_cost_p": cost}, **k)])

    def order(self, *lines, by=None):
        return orders.create_reservation(self.conn, by or self.adm, self.c1["id"], [{"product_id": p, "qty": q} for p, q in lines])["order"]

    def books(self):
        q = lambda s: self.conn.execute(s).fetchone()[0] or 0
        stock = q("SELECT SUM(qty_remaining*COALESCE(unit_cost_p,0)) FROM stock_batches") + q(
            """SELECT SUM((b.on_hand-COALESCE((SELECT SUM(qty_remaining) FROM stock_batches s WHERE s.product_id=b.product_id),0))*COALESCE(b.loose_cost_p,p.cost_p,0))
               FROM inventory_balances b JOIN products p ON p.id=b.product_id""")
        return self.bal("1200") - stock

    def test_setting_up(self):
        kg, half = self.row(self.kg), self.row(self.half)
        self.assertEqual((kg["sku"], kg["name"], kg["name_ar"], kg["source_id"], kg["source_qty"]), ("RICE-KG", "Rice (kg)", "رز (كيلو)", self.k, 24))
        self.assertEqual((half["source_id"], half["source_qty"]), (self.kg, 2))                      # half a kilo comes out of a kilo
        self.assertEqual(kg["cost_p"], 50)
        for bad, code in (([("kg", 1, 5, None)], "invalid_unit_qty"), ([("sack", 5, 5, None)], "unit_twice"), ([("kg", 5, 5, None), ("kg", 6, 5, None)], "unit_twice"),
                          ([("kg", 5, 0, None)], "invalid_price"), ([("handful", 5, 5, None)], "invalid_unit"), ([("kg", "x", 5, None)], "invalid_number")):
            self.err(code, self.set, bad)
        self.err("unit_of_unit", self.set, [("piece", 2, 5, None)], self.kg)
        self.set([("half_kg", 48, 120, None)])                                                         # the kilo is no longer sold
        self.assertEqual((self.row(self.kg)["active"], self.row(self.half)["source_id"], self.row(self.half)["base_price_p"]), (0, self.k, 120))
        self.set([("kg", 24, 210, None)])
        self.assertEqual(self.unit("kg"), self.kg)                                                     # the same row comes back
        catalog.save_product(self.conn, dict(self.row(self.k), name="Basmati", active=0), self.k)
        with db.tx(self.conn):
            catalog.sync_units(self.conn, self.k)
        self.assertEqual((self.row(self.kg)["name"], self.row(self.kg)["active"]), ("Basmati (kg)", 0))

    def test_opening_is_exact(self):
        base = self.books()
        self.receive(2, expiry_date=db.date_plus(40), batch_no="B7")
        o = self.order((self.kg, 2), (self.half, 1))                                                  # 2.5 kg
        self.assertEqual((self.row(self.k)["on_hand"], self.row(self.kg)["on_hand"], self.row(self.half)["on_hand"]), (1, 23, 2))
        b = db.rows(self.conn.execute("SELECT * FROM stock_batches WHERE product_id IN (?,?)", (self.kg, self.half)))
        self.assertEqual({(x["batch_no"], x["expiry_date"]) for x in b}, {("B7", db.date_plus(40))})
        self.assertEqual(sum(x["qty_received"] * x["unit_cost_p"] for x in b if x["product_id"] == self.kg), 1210)      # not a penny lost
        self.assertEqual(self.books(), base)
        self.assertEqual(o["total_p"], 510)
        i = billing.get_invoice(self.conn, orders.convert_to_invoice(self.conn, self.adm, o["id"])["invoice_id"])
        self.assertEqual({x["description"] for x in i["items"]}, {"Rice (kg)", "Rice (half kg)"})
        billing.create_credit_note(self.conn, self.adm, i["id"], [{"invoice_item_id": i["items"][0]["id"], "qty": 1}], "returned", restock=True)
        self.assertEqual(self.books(), base)

    def test_available_counts_unopened_stock(self):
        self.receive(2)
        see = {p["id"]: p["available"] for p in catalog.list_products(self.conn, self.adm, show_stock=True)}
        self.assertEqual((see[self.k], see[self.kg], see[self.half]), (2, 48, 96))
        inv = {r["id"]: r for r in inventory.list_inventory(self.conn)}
        self.assertEqual((inv[self.kg]["available"], inv[self.kg]["from_source"], inv[self.half]["from_source"]), (0, 48, 96))
        self.assertNotIn(self.kg, [r["product_id"] for r in warehouse_ops.replenishment(self.conn)])

    def test_never_more_than_there_is(self):
        self.receive(1)
        o = self.order((self.k, 1), (self.kg, 5))                                                      # the only sack is taken, so the kilos wait
        self.assertEqual((self.row(self.k)["reserved"], self.row(self.kg)["reserved"], self.row(self.kg)["backordered"]), (1, 0, 5))
        self.receive(1)                                                                                # a new sack: opened for the waiting kilos
        self.assertEqual((self.row(self.k)["on_hand"], self.row(self.kg)["reserved"], self.row(self.kg)["backordered"], self.row(self.kg)["on_hand"]), (1, 5, 0, 24))
        orders.cancel_reservation(self.conn, self.adm, o["id"])
        self.order((self.half, 100))                                                                   # 19 loose kg + 1 sack = 86 halves
        self.assertEqual((self.row(self.half)["reserved"], self.row(self.half)["backordered"], self.row(self.k)["on_hand"], self.row(self.kg)["on_hand"]), (86, 14, 0, 5))

    def test_distributor_price_and_floor(self):
        self.receive(1)
        self.order((self.kg, 1), by=self.d1)
        see = {p["id"]: p["unit_price_p"] for p in catalog.list_products(self.conn, self.d1)}
        self.assertEqual((see[self.kg], see[self.half]), (150, 110))
        self.conn.execute("INSERT INTO product_visibility_rules(account_id,product_id,is_hidden) VALUES(?,?,1)", (self.d1["id"], self.k))
        self.assertFalse({self.k, self.kg, self.half} & {p["id"] for p in catalog.list_products(self.conn, self.d1)})

    def test_recall_reaches_the_pieces(self):
        self.receive(3, batch_no="BAD")
        o = self.order((self.kg, 2))
        orders.convert_to_invoice(self.conn, self.adm, o["id"])
        piece = self.conn.execute("SELECT id FROM stock_batches WHERE product_id=?", (self.kg,)).fetchone()[0]
        r = quality.recall_start(self.conn, self.adm, piece, "contaminated")
        self.assertEqual((r["batch_no"], len(r["trace"]["sales"]), r["customers_notified"]), ("BAD", 1, 1))
        self.assertEqual((inventory.sellable(self.conn, self.kg), inventory.sellable(self.conn, self.half)), (0, 0))
        quality.recall_close(self.conn, self.adm, r["id"], "checked, fine")
        quality.release(self.conn, self.adm, r["batch_id"])
        self.assertEqual(inventory.sellable(self.conn, self.kg), 22 + 48)

    def test_till_scans_a_piece(self):
        self.receive(1)
        self.set([("kg", 24, 200, 150, "4006381333931"), ("half_kg", 48, 110, None)])
        p = pos.lookup(self.conn, "4006381333931")
        self.assertEqual((p["id"], p["available"], p["price_p"]), (self.kg, 24, 200))
        pos.shift_open(self.conn, self.adm, {"opening_float_p": 0}) if hasattr(pos, "shift_open") else pos.open_shift(self.conn, self.adm, {"opening_float_p": 0})
        pos.sale(self.conn, self.adm, {"items": [{"product_id": self.kg, "qty": 3}], "payments": [{"method": "cash", "amount_p": 600}]})
        self.assertEqual((self.row(self.k)["on_hand"], self.row(self.kg)["on_hand"]), (0, 21))
        self.err("insufficient_stock", pos.sale, self.conn, self.adm, {"items": [{"product_id": self.kg, "qty": 22}], "payments": [{"method": "cash", "amount_p": 9000}]})

    def test_old_products_are_untouched(self):
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM products WHERE source_id IS NOT NULL AND root_id IS NULL").fetchone()[0], 0)


class TestTradingInUnits(Trading):
    def test_every_section_agrees(self):
        big = [r[0] for r in self.conn.execute("SELECT p.id FROM products p JOIN inventory_balances b ON b.product_id=p.id WHERE p.root_id IS NULL AND p.sale_unit='carton' ORDER BY b.on_hand DESC, p.id LIMIT 8")]
        self.also = []
        for n, pid in enumerate(big):
            with db.tx(self.conn):
                self.also += catalog.save_units(self.conn, self.adm, pid, [{"sale_unit": "piece", "qty": 7 + n, "price_p": 300, "dist_price_p": 200}, {"sale_unit": "dozen", "qty": 3, "price_p": 900}])
        start = self.differences()
        for s in range(4):
            self.trade(900 + s, 260)
            self.assertEqual({k: v for k, v in self.differences().items() if v}, {k: v for k, v in start.items() if v}, "seed %d" % s)
        self.assertGreater(self.conn.execute("SELECT COUNT(*) FROM stock_movements WHERE type='unpack'").fetchone()[0], 10)

    test_one_price_everywhere = None


class TestForm(Server):
    def test_form_catalogue_and_customer(self):
        cat = self.do("admin", "GET", "/admin/products")
        p = next(x for x in cat if x["sku"] == "EN-002")
        body = dict(p, units=[{"sale_unit": "piece", "qty": 24, "price_p": 77, "dist_price_p": 66, "barcode": "4006381333931"}])
        self.do("admin", "PUT", "/admin/products/%d" % p["id"], body)
        u = next(x for x in self.do("admin", "GET", "/admin/products") if x["root_id"] == p["id"])
        self.assertEqual((u["base_price_p"], u["dist_price_p"], u["barcode"], u["root_qty"]), (77, 66, "4006381333931", 24))
        self.do("admin", "PUT", "/admin/products/%d" % p["id"], dict(p, name="Renamed"))                    # a save that does not mention units keeps them
        seen = {x["id"]: x for x in self.do("customer", "GET", "/products")}
        self.assertEqual((seen[u["id"]]["unit_price_p"], seen[u["id"]]["name"], seen[u["id"]]["root_id"]), (77, "Renamed (piece)", p["id"]))
        self.assertNotIn("dist_price_p", seen[u["id"]])
        page = self.raw("GET", "/api/v1/catalogs/export?format=html&cols=3", None, self.cookie["admin"])[2].decode()
        self.assertIn("<b>£0.77</b> / piece", page)
        self.assertNotIn("Renamed (piece)", page)


del Trading
if __name__ == "__main__":
    unittest.main()
