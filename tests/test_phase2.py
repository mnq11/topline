"""Phase 2 tests: batches & FEFO, credit notes, container costing, price sheet import.
Run:  python -m unittest discover -s tests -v"""
import base64
import io
import os
import sys
import tempfile
import unittest
import zipfile

TMP = tempfile.mkdtemp()
os.environ["TOPLINE_DB"] = os.path.join(TMP, "phase2.db")
os.environ["TOPLINE_PBKDF2"] = "1000"
os.environ["TOPLINE_QUIET"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))

import billing, containers, cron, db, inventory, orders, pricing, reports, seed, xlsxio  # noqa: E402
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
        self.admin, self.d1 = acct(c, "admin@topline.test"), acct(c, "dist1@topline.test")
        self.c1 = acct(c, "cust1@topline.test")
        self.p = c.execute("SELECT * FROM products WHERE sku='SN-001'").fetchone()       # a food product
        self.clear_stock(self.p["id"])

    def clear_stock(self, pid):
        self.conn.execute("DELETE FROM stock_batches WHERE product_id=?", (pid,))
        self.conn.execute("UPDATE inventory_balances SET on_hand=0, reserved=0, backordered=0 WHERE product_id=?", (pid,))
        self.conn.execute("UPDATE products SET cost_p=NULL WHERE id=?", (pid,))

    def bal(self, pid=None):
        return dict(self.conn.execute("SELECT * FROM inventory_balances WHERE product_id=?", (pid or self.p["id"],)).fetchone())

    def batches(self, pid=None):
        return db.rows(self.conn.execute("SELECT * FROM stock_batches WHERE product_id=? ORDER BY id", (pid or self.p["id"],)))

    def receive(self, qty, batch, expiry, cost=None, pid=None):
        return inventory.receive_stock(self.conn, self.admin, [{"product_id": pid or self.p["id"], "qty": qty, "batch_no": batch,
                                                                "expiry_date": expiry, "unit_cost_p": cost}], "TEST")

    def invoice(self, qty, pid=None):
        pid = pid or self.p["id"]
        o = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": pid, "qty": qty}])["order"]
        return billing.get_invoice(self.conn, orders.convert_to_invoice(self.conn, self.d1, o["id"])["invoice_id"])


class TestBatches(Base):
    def test_receipt_creates_batch_and_weighted_cost(self):
        self.receive(10, "B1", db.date_plus(200), 1000)
        self.receive(30, "B2", db.date_plus(300), 1200)
        self.assertEqual(len(self.batches()), 2)
        self.assertEqual(self.bal()["on_hand"], 40)
        self.assertEqual(self.conn.execute("SELECT cost_p FROM products WHERE id=?", (self.p["id"],)).fetchone()[0], 1150)

    def test_expired_batch_rejected_on_receipt(self):
        with self.assertRaises(ApiError) as cx:
            self.receive(5, "OLD", "2020-01-01")
        self.assertEqual(cx.exception.code, "expired_batch")

    def test_fefo_sells_earliest_expiry_first_and_records_picks(self):
        self.receive(10, "LATE", db.date_plus(300), 1000)
        self.receive(10, "SOON", db.date_plus(40), 900)
        inv = self.invoice(14)
        left = {b["batch_no"]: b["qty_remaining"] for b in self.batches()}
        self.assertEqual(left, {"SOON": 0, "LATE": 6})
        picks = db.rows(self.conn.execute("SELECT * FROM invoice_item_batches WHERE invoice_item_id=?", (inv["items"][0]["id"],)))
        self.assertEqual(sorted(p["qty"] for p in picks), [4, 10])
        self.assertEqual(inv["items"][0]["unit_cost_p"], (2 * (10 * 900 + 4 * 1000) + 14) // 28)    # cost snapshot = weighted pick cost
        self.assertEqual(self.bal()["on_hand"], 6)

    def test_expired_stock_is_last_resort(self):
        self.receive(10, "FRESH", db.date_plus(100), 1000)
        self.conn.execute("INSERT INTO stock_batches(product_id,batch_no,expiry_date,qty_received,qty_remaining,received_at) VALUES(?,?,?,?,?,?)",
                          (self.p["id"], "STALE", "2020-01-01", 5, 5, db.now_iso()))
        self.conn.execute("UPDATE inventory_balances SET on_hand=15 WHERE product_id=?", (self.p["id"],))
        self.invoice(8)
        left = {b["batch_no"]: b["qty_remaining"] for b in self.batches()}
        self.assertEqual(left, {"FRESH": 2, "STALE": 5})

    def test_writeoff_batch_and_guards(self):
        self.receive(10, "B1", db.date_plus(100))
        bid = self.batches()[0]["id"]
        with self.assertRaises(ApiError):
            inventory.adjust_stock(self.conn, self.admin, self.p["id"], -11, "x", bid)
        with self.assertRaises(ApiError):
            inventory.adjust_stock(self.conn, self.admin, self.p["id"], 3, "x", bid)
        inventory.adjust_stock(self.conn, self.admin, self.p["id"], -4, "expired", bid)
        self.assertEqual(self.batches()[0]["qty_remaining"], 6)
        self.assertEqual(self.bal()["on_hand"], 6)

    def test_expiry_alerts_once(self):
        self.receive(5, "SOON", db.date_plus(30))
        self.receive(5, "FAR", db.date_plus(300))
        mine = lambda msgs: [m for m in msgs if m.startswith("SN-001/")]
        self.assertEqual(mine(inventory.check_batches(self.conn)), ["SN-001/SOON expiring"])
        self.assertEqual(inventory.check_batches(self.conn), [])          # idempotent (demo batches were alerted in the first run too)
        self.conn.execute("UPDATE stock_batches SET expiry_date='2020-01-01' WHERE batch_no='SOON'")
        self.assertEqual(mine(inventory.check_batches(self.conn)), ["SN-001/SOON expired"])      # second alert: now expired
        self.assertIn("batch_alerts", cron.run_once(self.conn))
        d = reports.dashboard(self.conn, self.admin)
        self.assertEqual(d["batches_expired"], 1)

    def test_list_batches_states(self):
        self.receive(5, "SOON", db.date_plus(30))
        self.receive(5, "FAR", db.date_plus(300))
        st = {b["batch_no"]: b["state"] for b in inventory.list_batches(self.conn, "active") if b["product_id"] == self.p["id"]}
        self.assertEqual(st, {"SOON": "expiring", "FAR": "ok"})
        self.assertEqual(len([b for b in inventory.list_batches(self.conn, "expiring") if b["product_id"] == self.p["id"]]), 1)


class TestCreditNotes(Base):
    def setUp(self):
        super().setUp()
        self.conn.execute("UPDATE products SET vat_rate=20, base_price_p=1000 WHERE id=?", (self.p["id"],))
        self.conn.execute("DELETE FROM price_rules WHERE product_id=?", (self.p["id"],))
        self.receive(20, "B1", db.date_plus(200), 600)
        self.inv = self.invoice(10)            # 10 x £10.00 = £100 net, £20 VAT
        self.item = self.inv["items"][0]

    def credit(self, qty, reason="returned", restock=True, actor=None):
        return billing.create_credit_note(self.conn, actor or self.admin, self.inv["id"], [{"invoice_item_id": self.item["id"], "qty": qty}],
                                          reason, restock)

    def test_partial_credit_reverses_vat_and_restocks_to_same_batch(self):
        self.assertEqual((self.inv["subtotal_p"], self.inv["vat_p"], self.inv["total_p"]), (10000, 2000, 12000))
        r = self.credit(3)
        inv = r["invoice"]
        self.assertEqual(inv["credited_p"], 3 * 1200)
        self.assertEqual(inv["due_p"], 12000 - 3600)
        self.assertEqual(self.bal()["on_hand"], 10 + 3)
        self.assertEqual(self.batches()[0]["qty_remaining"], 13)
        cn = billing.get_credit_note(self.conn, r["id"], self.admin)
        self.assertEqual((cn["subtotal_p"], cn["vat_p"], cn["total_p"]), (3000, 600, 3600))

    def test_damaged_goods_do_not_restock(self):
        self.credit(2, "damaged", restock=False)
        self.assertEqual(self.bal()["on_hand"], 10)

    def test_cannot_credit_more_than_invoiced_and_vat_never_drifts(self):
        self.credit(4)
        self.credit(3)
        with self.assertRaises(ApiError) as cx:
            self.credit(4)
        self.assertEqual(cx.exception.code, "over_credit")
        r = self.credit(3)             # the last 3: remainder, exact
        inv = r["invoice"]
        self.assertEqual(inv["credited_p"], 12000)
        self.assertEqual(inv["status"], "void")
        self.assertEqual(inv["due_p"], 0)
        total_vat = self.conn.execute("SELECT SUM(vat_p) FROM credit_notes WHERE invoice_id=?", (inv["id"],)).fetchone()[0]
        self.assertEqual(total_vat, 2000)

    def test_credit_after_payment_creates_refund_due(self):
        billing.record_payment(self.conn, self.admin, self.inv["id"], 12000, "bank_transfer", "ref")
        inv = self.credit(5)["invoice"]
        self.assertEqual(inv["status"], "paid")
        self.assertEqual(inv["due_p"], 0)
        self.assertEqual(inv["refund_due_p"], 6000)

    def test_payment_limited_by_credit(self):
        self.credit(5)
        with self.assertRaises(ApiError) as cx:
            billing.record_payment(self.conn, self.admin, self.inv["id"], 12000, "cash")
        self.assertEqual(cx.exception.code, "overpayment")
        billing.record_payment(self.conn, self.admin, self.inv["id"], 6000, "cash")
        self.assertEqual(billing.get_invoice(self.conn, self.inv["id"])["status"], "paid")

    def test_only_admin_and_access_rules(self):
        with self.assertRaises(ApiError) as cx:
            self.credit(1, actor=self.d1)
        self.assertEqual(cx.exception.status, 403)
        r = self.credit(1)
        self.assertTrue(billing.get_credit_note(self.conn, r["id"], self.c1))                      # the customer can see it
        with self.assertRaises(ApiError):
            billing.get_credit_note(self.conn, r["id"], acct(self.conn, "cust4@topline.test"))     # another customer cannot

    def test_restock_feeds_waiting_backorder(self):
        o = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": 14}])["order"]
        self.assertEqual(self.bal()["backordered"], 4)
        self.credit(4)
        self.assertEqual(self.bal()["backordered"], 0)

    def test_margin_report_counts_credits(self):
        r = reports.margins(self.conn, 30)["summary"]
        self.assertEqual(r["revenue_p"] >= 10000, True)
        before = r["gross_profit_p"]
        self.credit(10, restock=True)
        after = reports.margins(self.conn, 30)["summary"]["gross_profit_p"]
        self.assertEqual(after, before - 10000 + 10 * 600)


class TestContainers(Base):
    def test_allocation_is_exact(self):
        for amount, weights in [(1000, [1, 1, 1]), (7, [5, 3]), (0, [4, 4]), (999, [0, 0, 0]), (12345, [3333, 7777, 1])]:
            self.assertEqual(sum(containers.allocate(amount, weights)), amount)

    def test_compute_by_value_and_by_qty(self):
        items = [{"qty": 100, "unit_cost_p": 500}, {"qty": 50, "unit_cost_p": 1000}]      # £500 + £500 goods
        costs = [{"amount_p": 20000}]
        by_value = containers.compute(items, costs, "value")
        self.assertEqual([l["alloc_p"] for l in by_value["lines"]], [10000, 10000])
        self.assertEqual([l["landed_unit_p"] for l in by_value["lines"]], [600, 1200])
        by_qty = containers.compute(items, costs, "qty")
        self.assertEqual([l["alloc_p"] for l in by_qty["lines"]], [13333, 6667])
        self.assertEqual(by_qty["landed_p"], 100000 + 20000)

    def test_receive_posts_stock_at_landed_cost_and_locks(self):
        p2 = self.conn.execute("SELECT * FROM products WHERE sku='SN-002'").fetchone()
        self.clear_stock(p2["id"])
        c = containers.save(self.conn, self.admin, {
            "supplier": "Yemen Foods LLC", "reference": "MSKU1234567", "alloc_basis": "value",
            "items": [{"product_id": self.p["id"], "qty": 100, "unit_cost_p": 500, "batch_no": "L1", "expiry_date": db.date_plus(365)},
                      {"product_id": p2["id"], "qty": 50, "unit_cost_p": 1000}],
            "costs": [{"kind": "freight", "amount_p": 15000}, {"kind": "duty", "amount_p": 5000, "note": "tariff"}]})
        self.assertEqual((c["goods_p"], c["extra_p"], c["landed_p"]), (100000, 20000, 120000))
        res = containers.receive(self.conn, self.admin, c["id"])
        self.assertEqual(self.bal()["on_hand"], 100)
        self.assertEqual(self.conn.execute("SELECT cost_p FROM products WHERE id=?", (self.p["id"],)).fetchone()[0], 600)
        b = self.batches()[0]
        self.assertEqual((b["batch_no"], b["unit_cost_p"], b["container_id"]), ("L1", 600, c["id"]))
        self.assertEqual(self.batches(p2["id"])[0]["batch_no"], c["code"])         # default batch no = container code
        self.assertEqual(res["container"]["status"], "received")
        with self.assertRaises(ApiError):
            containers.save(self.conn, self.admin, {"items": [{"product_id": self.p["id"], "qty": 1, "unit_cost_p": 1}]}, c["id"])
        with self.assertRaises(ApiError):
            containers.receive(self.conn, self.admin, c["id"])

    def test_receive_fills_backorders(self):
        o = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": 8}])["order"]
        c = containers.save(self.conn, self.admin, {"items": [{"product_id": self.p["id"], "qty": 20, "unit_cost_p": 100}]})
        containers.receive(self.conn, self.admin, c["id"])
        self.assertEqual(self.bal()["backordered"], 0)
        self.assertEqual(self.bal()["reserved"], 8)

    def test_margin_flags(self):
        self.conn.execute("UPDATE products SET cost_p=2000, base_price_p=1500 WHERE id=?", (self.p["id"],))
        row = next(x for x in reports.margins(self.conn)["products"] if x["id"] == self.p["id"])
        self.assertEqual(row["flag"], "below_cost")
        self.assertLess(row["margin_p"], 0)


class TestPricingSheet(Base):
    def upload(self, rows, name="prices.csv"):
        import csv
        buf = io.StringIO()
        csv.writer(buf).writerows(rows)
        return name, base64.b64encode(buf.getvalue().encode()).decode()

    HEAD = ["SKU", "Customer price £ (ex VAT)", "Distributor price £", "Tier 1 from qty", "Tier 1 price £", "Tier 2 from qty", "Tier 2 price £",
            "Units per carton", "VAT %"]

    def test_xlsx_roundtrip_and_template_is_blank(self):
        data = pricing.build_template(self.conn, blank=True)
        self.assertTrue(zipfile.ZipFile(io.BytesIO(data)).testzip() is None)
        grid = xlsxio.read_xlsx(data, "Products")
        self.assertEqual(len(grid) - 1, self.conn.execute("SELECT COUNT(*) FROM products").fetchone()[0])
        idx = grid[0].index("Customer price £ (ex VAT)")
        self.assertTrue(all(r[idx] in (None, "") for r in grid[1:]))        # nothing prefilled that could be imported by accident
        # the template itself re-imports as "nothing to change"
        res = pricing.preview(self.conn, "t.xlsx", base64.b64encode(data).decode())
        self.assertEqual((res["errors"], res["changed"]), ([], 0))

    def test_preview_then_apply(self):
        name, data = self.upload([self.HEAD, ["SN-001", "12,50", "11.40", "10", "11.9", "40", "11.2", "24", "20"],
                                  ["SN-002", "9.99", "-", "", "", "", "", "", ""]])
        pv = pricing.preview(self.conn, name, data)
        self.assertEqual((pv["rows"], pv["changed"], pv["errors"]), (2, 2, []))
        self.assertEqual(self.conn.execute("SELECT base_price_p FROM products WHERE sku='SN-001'").fetchone()[0] != 1250, True)   # preview wrote nothing
        res = pricing.apply(self.conn, self.admin, name, data)
        self.assertEqual(res["applied"], 2)
        p = dict(self.conn.execute("SELECT * FROM products WHERE sku='SN-001'").fetchone())
        self.assertEqual((p["base_price_p"], p["units_per_carton"], p["vat_rate"], p["price_confirmed"]), (1250, 24, 20, 1))
        rules = db.rows(self.conn.execute("SELECT * FROM price_rules WHERE product_id=? AND account_id IS NULL ORDER BY role_scope, min_qty", (p["id"],)))
        self.assertEqual([(r["role_scope"], r["min_qty"], r["unit_price_p"]) for r in rules],
                         [(None, 10, 1190), (None, 40, 1120), ("distributor", 1, 1140)])
        p2 = self.conn.execute("SELECT id FROM products WHERE sku='SN-002'").fetchone()[0]
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM price_rules WHERE product_id=? AND role_scope='distributor'", (p2,)).fetchone()[0], 0)
        # a second identical import changes nothing
        self.assertEqual(pricing.preview(self.conn, name, data)["changed"], 0)

    def test_errors_block_apply_and_warnings_reported(self):
        name, data = self.upload([self.HEAD, ["NOPE-1", "5", "", "", "", "", "", "", ""], ["SN-001", "abc", "", "", "", "", "", "", ""],
                                  ["SN-002", "5", "6", "", "", "", "", "", "7"], ["SN-001", "1", "", "", "", "", "", "", ""]])
        pv = pricing.preview(self.conn, name, data)
        msgs = " | ".join(e["message"] for e in pv["errors"])
        self.assertIn("Unknown SKU", msgs)
        self.assertIn("not a valid amount", msgs)
        self.assertIn("not a UK rate", msgs)
        self.assertIn("Duplicate SKU", msgs)
        with self.assertRaises(ApiError) as cx:
            pricing.apply(self.conn, self.admin, name, data)
        self.assertEqual(cx.exception.code, "import_has_errors")
        w = pricing.preview(self.conn, *self.upload([self.HEAD, ["SN-003", "5", "6", "", "", "", "", "", ""]]))
        self.assertTrue(any("distributor price is higher" in x["message"] for x in w["warnings"]))

    def test_rejects_bad_files(self):
        for payload in (base64.b64encode(b"not a zip").decode(), ""):
            with self.assertRaises(ApiError):
                pricing.preview(self.conn, "x.xlsx", payload)
        evil = io.BytesIO()
        with zipfile.ZipFile(evil, "w") as z:
            z.writestr("xl/workbook.xml", '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaa">]><workbook/>')
        with self.assertRaises(ApiError):
            pricing.preview(self.conn, "x.xlsx", base64.b64encode(evil.getvalue()).decode())


if __name__ == "__main__":
    unittest.main()
