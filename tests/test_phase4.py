"""Phase 4 tests: line discounts and charges, distributor product edits and customer prices, expense receipts with approval,
container costing in foreign currency with live expenses, invoice settings, catalogue pages."""
import base64
import json
import os
import random
import re
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

TMP = tempfile.mkdtemp()
os.environ.setdefault("TOPLINE_DB", os.path.join(TMP, "phase4.db"))
os.environ["TOPLINE_PBKDF2"] = "1000"
os.environ["TOPLINE_QUIET"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))

import accounting, app, billing, catalog, catalogue_html, containers, db, expenses, exports, fx, integrations, inventory, linecalc, orders, receivables, seed  # noqa: E402,E401
from db import ApiError  # noqa: E402

JPG = b"\xff\xd8\xff\xe0" + b"photo" * 20


def acct(conn, email):
    return conn.execute("SELECT * FROM accounts WHERE email=?", (email,)).fetchone()


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = db.connect()
        db.migrate(cls.conn)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def setUp(self):
        seed.wipe(self.conn)
        c = self.conn
        c.execute("UPDATE settings SET value='1' WHERE key='vat_registered'")
        seed.run(c, demo=True)
        c.execute("UPDATE offers SET status='ended'")      # the demo offers would change the prices these tests count on
        self.admin, self.d1, self.d2, self.c1, self.c4, self.ac = (acct(c, x + "@topline.test") for x in ("admin", "dist1", "dist2", "cust1", "cust4", "acc1"))
        self.p = self.product("SN-001", 1000, 0)
        self.v = self.product("SN-002", 700, 20)

    def product(self, sku, price, vat, stock=100):
        p = self.conn.execute("SELECT id FROM products WHERE sku=?", (sku,)).fetchone()["id"]
        for t in ("price_rules", "stock_batches"):
            self.conn.execute("DELETE FROM %s WHERE product_id=?" % t, (p,))
        self.conn.execute("UPDATE products SET base_price_p=?, vat_rate=?, cost_p=NULL, min_order_qty=1 WHERE id=?", (price, vat, p))
        self.conn.execute("UPDATE inventory_balances SET on_hand=?, reserved=0, backordered=0 WHERE product_id=?", (stock, p))
        self.conn.execute("DELETE FROM warehouse_stock WHERE product_id=?", (p,))
        return p

    def err(self, code, fn, *a, **k):
        with self.assertRaises(ApiError) as cx:
            fn(*a, **k)
        self.assertEqual(cx.exception.code, code)

    def order(self, items, actor=None, **k):
        return orders.create_reservation(self.conn, actor or self.admin, self.c1["id"], items, **k)["order"]

    def bill(self, order):
        return billing.get_invoice(self.conn, orders.convert_to_invoice(self.conn, self.admin, order["id"])["invoice_id"])

    def bal(self, code):
        r = accounting._totals(self.conn).values()
        return next(x["debit_p"] - x["credit_p"] for x in r if x["code"] == code)


class TestDiscounts(Base):
    def test_percent_and_amount_discount_reach_the_invoice(self):
        o = self.order([{"product_id": self.p, "qty": 10, "disc_kind": "pct", "disc_value": 1250}, {"product_id": self.v, "qty": 3, "disc_kind": "amount", "disc_value": 100}],
                       charges=[{"kind": "shipping", "amount_p": 1500, "vat_rate": 20}, {"kind": "other", "description": "Pallet", "amount_p": 333, "vat_rate": 0}])
        self.assertEqual((o["goods_p"], o["charges_p"], o["discount_p"]), (8750 + 2000, 1833, 1250 + 100))
        self.assertEqual(o["vat_p"], 400 + 300)
        self.assertEqual(next(x for x in orders.list_orders(self.conn, self.admin) if x["id"] == o["id"])["net_p"], o["net_p"])
        ar0, sales0 = self.bal("1100"), self.bal("4000")
        inv = self.bill(o)
        self.assertEqual((inv["subtotal_p"], inv["vat_p"], inv["total_p"]), (12583, 700, 13283))
        self.assertEqual(inv["subtotal_p"], sum(i["line_net_p"] for i in inv["items"]) + sum(c["net_p"] for c in inv["charges"]))
        self.assertEqual((self.bal("1100") - ar0, sales0 - self.bal("4000")), (13283, 12583))
        html = exports.invoice_html(inv, db.get_settings(self.conn))
        for bit in ("-£12.50 (12.5%)", "Shipping / delivery", "Pallet", "£132.83"):
            self.assertIn(bit, html)

    def test_split_amount_discount_never_loses_a_penny(self):
        rnd = random.Random(3)
        for _ in range(60):
            qty, unit = rnd.randint(2, 60), rnd.randint(50, 3000)
            amount = rnd.randint(1, qty * unit)
            stock = rnd.randint(0, qty - 1)
            self.product("SN-001", unit, 0, stock)
            o = self.order([{"product_id": self.p, "qty": qty, "disc_kind": "amount", "disc_value": amount}])
            got, left = o["discount_p"], qty - stock
            while left:
                n = rnd.randint(1, left)
                inventory.receive_stock(self.conn, self.admin, [{"product_id": self.p, "qty": n}], "T")
                left -= n
            for r in self.conn.execute("SELECT r.id FROM reservations r JOIN backorders b ON b.id=r.source_backorder_id WHERE b.origin_reservation_id=?", (o["id"],)).fetchall():
                got += orders.get_order(self.conn, r["id"])["discount_p"]
            self.assertEqual(got, amount)
            self.conn.execute("UPDATE reservations SET status='cancelled' WHERE customer_account_id=?", (self.c1["id"],))

    def test_charge_waits_with_a_fully_backordered_order(self):
        self.product("SN-001", 1000, 0, 0)
        o = self.order([{"product_id": self.p, "qty": 5}], charges=[{"kind": "shipping", "amount_p": 900}])
        self.assertEqual((o["status"], o["net_p"], len(o["charges"])), ("backordered", 0, 1))
        inventory.receive_stock(self.conn, self.admin, [{"product_id": self.p, "qty": 2}], "T")
        inventory.receive_stock(self.conn, self.admin, [{"product_id": self.p, "qty": 3}], "T")
        ids = [r[0] for r in self.conn.execute("SELECT r.id FROM reservations r JOIN backorders b ON b.id=r.source_backorder_id WHERE b.origin_reservation_id=? ORDER BY r.id", (o["id"],))]
        self.assertEqual([orders.get_order(self.conn, i)["charges_p"] for i in ids], [900, 0])

    def test_invalid_input(self):
        bad = lambda **k: self.order([dict({"product_id": self.p, "qty": 2}, **k)])
        self.err("invalid_discount", bad, disc_kind="pct", disc_value=10001)
        self.err("invalid_discount", bad, disc_kind="pct", disc_value=-5)
        self.err("invalid_discount", bad, disc_kind="amount", disc_value=2001)
        self.err("invalid_discount", bad, disc_kind="free", disc_value=1)
        self.err("duplicate_line", self.order, [{"product_id": self.p, "qty": 1, "disc_kind": "pct", "disc_value": 100}, {"product_id": self.p, "qty": 1}])
        for ch in ({"amount_p": -1}, {"amount_p": 5, "kind": "x"}, {"amount_p": "a"}):
            self.err("invalid_charge", self.order, [{"product_id": self.p, "qty": 1}], charges=[ch])
        self.err("invalid_vat", self.order, [{"product_id": self.p, "qty": 1}], charges=[{"amount_p": 5, "vat_rate": 7}])

    def test_distributor_cannot_discount_below_own_price(self):
        self.conn.execute("INSERT INTO price_rules(product_id,role_scope,min_qty,unit_price_p,created_at) VALUES(?,'distributor',1,900,'x')", (self.p,))
        line = lambda v: [{"product_id": self.p, "qty": 4, "disc_kind": "pct", "disc_value": v}]
        self.err("discount_too_large", self.order, line(1100), self.d1)
        o = self.order(line(1000), self.d1)
        it = o["items"][0]["id"]
        self.err("discount_too_large", orders.update_pricing, self.conn, self.d1, o["id"], [{"id": it, "disc_kind": "amount", "disc_value": 401}], [])
        self.assertEqual(orders.update_pricing(self.conn, self.admin, o["id"], [{"id": it, "disc_kind": "amount", "disc_value": 2000}], [])["net_p"], 2000)

    def test_edit_pricing_before_invoice_only(self):
        self.product("SN-001", 1000, 0, 6)
        o = self.order([{"product_id": self.p, "qty": 10}])
        it = o["items"][0]["id"]
        o = orders.update_pricing(self.conn, self.admin, o["id"], [{"id": it, "disc_kind": "amount", "disc_value": 1000}], [{"kind": "shipping", "amount_p": 500, "vat_rate": 0}])
        self.assertEqual((o["net_p"], o["backorders"][0]["disc_value"]), (6000 - 600 + 500, 400))
        self.err("forbidden", orders.update_pricing, self.conn, self.d1, o["id"], [], [])
        self.bill(o)
        self.err("order_closed", orders.update_pricing, self.conn, self.admin, o["id"], [], [])

    def test_credit_limit_counts_charges_and_discounts(self):
        self.conn.execute("UPDATE reservations SET status='cancelled' WHERE customer_account_id=?", (self.c1["id"],))
        used = receivables.exposure(self.conn, self.c1["id"])["total_p"]
        self.conn.execute("UPDATE accounts SET credit_limit_p=? WHERE id=?", (used + 1000, self.c1["id"]))
        self.err("credit_limit_exceeded", self.order, [{"product_id": self.p, "qty": 1}], charges=[{"amount_p": 100, "vat_rate": 0}])
        o = self.order([{"product_id": self.p, "qty": 1, "disc_kind": "amount", "disc_value": 100}], charges=[{"amount_p": 100, "vat_rate": 0}])
        self.assertEqual(receivables.exposure(self.conn, self.c1["id"])["orders_p"], 1000)
        self.err("credit_limit_exceeded", orders.update_pricing, self.conn, self.admin, o["id"], [], [{"amount_p": 101, "vat_rate": 0}])

    def test_credit_notes_return_exactly_what_was_charged(self):
        o = self.order([{"product_id": self.v, "qty": 7, "disc_kind": "amount", "disc_value": 333}], charges=[{"kind": "shipping", "amount_p": 1000, "vat_rate": 20}])
        inv = self.bill(o)
        it, ch = inv["items"][0]["id"], inv["charges"][0]["id"]
        for q in (1, 2, 3):
            billing.create_credit_note(self.conn, self.admin, inv["id"], [{"invoice_item_id": it, "qty": q}], "returned")
        billing.create_credit_note(self.conn, self.admin, inv["id"], [], "other", charge_ids=[ch])
        self.err("over_credit", billing.create_credit_note, self.conn, self.admin, inv["id"], [], "other", charge_ids=[ch])
        inv = billing.create_credit_note(self.conn, self.admin, inv["id"], [{"invoice_item_id": it, "qty": 1}], "returned")["invoice"]
        self.assertEqual((inv["credited_p"], inv["status"]), (inv["total_p"], "void"))
        self.assertEqual(sum(n["subtotal_p"] for n in inv["credit_notes"]), inv["subtotal_p"])
        self.assertTrue(accounting.trial_balance(self.conn)["balanced"])

    def test_exports_add_up(self):
        inv = self.bill(self.order([{"product_id": self.v, "qty": 7, "disc_kind": "pct", "disc_value": 333}], charges=[{"kind": "shipping", "amount_p": 1000}]))
        total = 0
        for r in integrations.xero_sales_csv(self.conn).splitlines()[1:]:
            c = next(__import__("csv").reader([r]))
            if c[2] == inv["code"]:
                total += round(int(c[6]) * float(c[7]) * 100)
        self.assertEqual(total, inv["subtotal_p"])
        xml, _ = integrations.ubl_invoice(self.conn, inv["id"])
        import xml.etree.ElementTree as ET
        ns = {"b": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2", "a": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"}
        root = ET.fromstring(xml)
        lines = root.findall("a:InvoiceLine", ns)
        self.assertEqual(round(sum(float(x.find("b:LineExtensionAmount", ns).text) for x in lines) * 100), inv["subtotal_p"])
        ln = lines[0]
        self.assertEqual(round((int(ln.find("b:InvoicedQuantity", ns).text) * float(ln.find("a:Price/b:PriceAmount", ns).text) - float(ln.find("a:AllowanceCharge/b:Amount", ns).text)) * 100),
                         round(float(ln.find("b:LineExtensionAmount", ns).text) * 100))
        rep = receivables.sales(self.conn, group="customer")
        self.assertEqual(rep["totals"]["net_p"], self.conn.execute("SELECT SUM(subtotal_p) FROM invoices").fetchone()[0])

    def test_invoice_due_date_and_note(self):
        inv = self.bill(self.order([{"product_id": self.p, "qty": 1}]))
        inv = billing.update_invoice(self.conn, self.ac, inv["id"], {"due_date": db.date_plus(45), "note": "PO 77 <b>"})
        self.assertEqual(inv["due_date"], db.date_plus(45))
        self.assertIn("PO 77 &lt;b&gt;", exports.invoice_html(inv, db.get_settings(self.conn)))
        self.err("due_before_issue", billing.update_invoice, self.conn, self.ac, inv["id"], {"due_date": "2020-01-01"})


class TestDistributorProducts(Base):
    def test_description_only(self):
        r = catalog.edit_description(self.conn, self.d1, self.p, {"name": "New name", "name_ar": "اسم", "base_price_p": 1, "vat_rate": 5, "active": 0, "cost_p": 1})
        p = self.conn.execute("SELECT * FROM products WHERE id=?", (self.p,)).fetchone()
        self.assertEqual((r["changed"], p["name"], p["base_price_p"], p["vat_rate"], p["active"]), (["name", "name_ar"], "New name", 1000, 0, 1))
        self.assertTrue(self.conn.execute("SELECT 1 FROM notifications WHERE account_id=? AND type='product_edited'", (self.admin["id"],)).fetchone())
        self.err("name_required", catalog.edit_description, self.conn, self.d1, self.p, {"name": " "})
        self.conn.execute("INSERT INTO product_visibility_rules(account_id,product_id) VALUES(?,?)", (self.d1["id"], self.p))
        self.err("product_not_found", catalog.edit_description, self.conn, self.d1, self.p, {"name": "x"})

    def test_customer_prices(self):
        self.conn.execute("INSERT INTO price_rules(product_id,role_scope,min_qty,unit_price_p,created_at) VALUES(?,'distributor',1,900,'x')", (self.p,))
        self.conn.execute("INSERT INTO price_rules(product_id,account_id,min_qty,unit_price_p,created_at) VALUES(?,?,50,850,'x')", (self.p, self.c1["id"]))
        cp = catalog.customer_prices(self.conn, self.d1, self.p)
        self.assertNotIn("cost_p", json.dumps(cp))
        self.assertNotIn(self.c4["id"], [c["id"] for c in cp["customers"]])
        put = lambda a, cid, v: catalog.set_customer_prices(self.conn, a, self.p, [{"account_id": cid, "unit_price_p": v}])
        self.err("forbidden", put, self.d1, self.c4["id"], 950)
        self.err("below_own_price", put, self.d1, self.c1["id"], 899)
        self.assertEqual(put(self.d1, self.c1["id"], 950)["updated"], 1)
        self.assertEqual(self.order([{"product_id": self.p, "qty": 2}], self.d1)["items"][0]["unit_price_p"], 950)
        self.assertEqual(self.order([{"product_id": self.p, "qty": 50}])["items"][0]["unit_price_p"], 850)       # the admin's quantity price survived
        self.err("sale_below_own", self.order, [{"product_id": self.p, "qty": 50}], self.d1)                      # but a distributor who pays 900 cannot sell at it
        put(self.d1, self.c1["id"], None)
        self.assertEqual(self.order([{"product_id": self.p, "qty": 2}], self.d1)["items"][0]["unit_price_p"], 1000)


class TestExpenses(Base):
    def data(self, **k):
        return dict({"vendor": "ACME Ltd", "invoice_no": "A-1", "expense_date": db.today(), "category": "office", "total_c": 12000, "vat_c": 2000, "pay_method": "card",
                     "file": {"data": base64.b64encode(JPG).decode()}}, **k)

    def test_nothing_moves_before_approval(self):
        bank, vat, exp = self.bal("1000"), self.bal("2210"), self.bal("5300")
        e = expenses.save(self.conn, self.ac, self.data())
        self.assertEqual((e["status"], self.bal("1000")), ("pending", bank))
        self.conn.execute("UPDATE expenses SET export_id=NULL")
        ready = expenses.listing(self.conn)["summary"]["ready"]
        x = expenses.export_create(self.conn, self.ac)
        self.assertEqual(x["count"], ready)
        self.assertNotIn(e["code"], expenses.export_file(self.conn, x["id"])[1])
        self.err("nothing_to_export", expenses.export_create, self.conn, self.ac)
        expenses.approve(self.conn, self.admin, e["id"])
        self.assertEqual((self.bal("1000") - bank, self.bal("2210") - vat, self.bal("5300") - exp), (-12000, 2000, 10000))
        x = expenses.export_create(self.conn, self.ac)
        self.assertIn(e["code"], expenses.export_file(self.conn, x["id"])[1])
        self.assertTrue(expenses.export_file(self.conn, x["id"], "xlsx")[1].startswith(b"PK"))
        self.err("expense_exported", expenses.void, self.conn, self.admin, e["id"])
        self.err("expense_locked", expenses.save, self.conn, self.ac, self.data(), e["id"])
        self.err("not_pending", expenses.approve, self.conn, self.admin, e["id"])

    def test_reject_correct_and_void(self):
        e = expenses.save(self.conn, self.ac, self.data())
        self.err("reason_required", expenses.reject, self.conn, self.admin, e["id"], " ")
        self.assertEqual(expenses.reject(self.conn, self.admin, e["id"], "VAT wrong")["status"], "rejected")
        e = expenses.save(self.conn, self.ac, self.data(vat_c=0), e["id"])
        self.assertEqual((e["status"], e["reject_reason"], e["file_mime"]), ("pending", None, "image/jpeg"))
        bank = self.bal("1000")
        expenses.approve(self.conn, self.admin, e["id"])
        expenses.void(self.conn, self.admin, e["id"])
        self.assertEqual(self.bal("1000"), bank)
        self.assertTrue(accounting.trial_balance(self.conn)["balanced"])

    def test_validation_and_duplicates(self):
        for code, k in (("vendor_required", {"vendor": ""}), ("invalid_amount", {"total_c": 0}), ("invalid_amount", {"vat_c": 12000}), ("invalid_amount", {"total_c": "abc"}), ("invalid_date", {"expense_date": "2031-01-01"}),
                        ("invalid_category", {"category": "x"}), ("fx_rate_required", {"currency": "USD"}), ("invalid_currency", {"currency": "XXX"}), ("bad_file", {"file": {"data": base64.b64encode(b"<html>").decode()}}),
                        ("bad_file", {"file": {"data": "%%%"}}), ("file_too_large", {"file": {"data": base64.b64encode(JPG + b"0" * 1_400_000).decode()}})):
            self.err(code, expenses.save, self.conn, self.ac, self.data(**k))
        expenses.save(self.conn, self.ac, self.data())
        self.err("duplicate_expense", expenses.save, self.conn, self.ac, self.data(vendor="acme ltd", invoice_no="a-1", file=None))
        self.err("duplicate_expense", expenses.save, self.conn, self.ac, self.data(vendor="Other", invoice_no="Z"))

    def test_foreign_currency_vat_and_bank_match(self):
        e = expenses.save(self.conn, self.ac, self.data(currency="USD", fx_rate="0.75", vat_c=0, total_c=20000))
        self.assertEqual((e["total_p"], e["net_p"]), (15000, 15000))
        expenses.approve(self.conn, self.admin, e["id"])
        accounting.import_bank_csv(self.conn, self.ac, "date,description,amount\n%s,ACME,-150.00\n" % db.today())
        ln = accounting.bank_lines(self.conn)[0]
        self.assertIn(("expense", e["id"]), [(c["type"], c["id"]) for c in ln["candidates"]])
        accounting.match_line(self.conn, self.ac, ln["id"], "expense", e["id"])
        self.err("expense_matched", expenses.void, self.conn, self.admin, e["id"])
        self.conn.execute("UPDATE settings SET value='0' WHERE key='vat_registered'")
        e = expenses.save(self.conn, self.ac, self.data(invoice_no="N", file=None))
        self.assertEqual(e["cost_p"], 12000)               # VAT is a real cost when it cannot be reclaimed

    def test_vat_return_and_lock(self):
        before = accounting.vat_return(self.conn, db.today(), db.today())["boxes"]
        e = expenses.save(self.conn, self.ac, self.data())
        accounting.set_lock(self.conn, self.admin, db.today())
        self.err("period_locked", expenses.approve, self.conn, self.admin, e["id"])
        accounting.set_lock(self.conn, self.admin, "")
        expenses.approve(self.conn, self.admin, e["id"])
        after = accounting.vat_return(self.conn, db.today(), db.today())["boxes"]
        self.assertEqual((after["box4"] - before["box4"], after["box7"] - before["box7"]), (2000, 10000))

    def test_formula_injection_is_neutralised(self):
        e = expenses.save(self.conn, self.ac, self.data(vendor="=HYPERLINK(1)"))
        expenses.approve(self.conn, self.admin, e["id"])
        self.assertIn("'=HYPERLINK", expenses.export_file(self.conn, expenses.export_create(self.conn, self.ac)["id"])[1])

    def test_reading_receipts(self):
        r = expenses.parse_text("""TESCO STORES LTD
            VAT Reg No: 220 4302 31
            Date: 14/03/2026  10:22
            Receipt No: 88-1023
            Milk 1.20
            Subtotal 100.00
            VAT @ 20% 20.00
            TOTAL £120.00
            Card 120.00""")
        self.assertEqual(r, {"vendor": "TESCO STORES LTD", "invoice_no": "88-1023", "expense_date": "2026-03-14", "total_c": 12000, "vat_c": 2000, "currency": "GBP", "category": "other"})
        r = expenses.parse_text("INVOICE\nOcean Freight Services\nInvoice No. OFS/2231\nInvoice Date 3 Feb 2026\nFreight Jeddah - Felixstowe\nTotal excl. VAT USD 1,850.00\nAmount Due USD 1,850.00")
        self.assertEqual((r["vendor"], r["invoice_no"], r["expense_date"], r["total_c"], r["vat_c"], r["currency"], r["category"]), ("Ocean Freight Services", "OFS/2231", "2026-02-03", 185000, None, "USD", "freight"))
        self.assertEqual(expenses.parse_text("")["total_c"], None)
        self.assertEqual(expenses.parse_text("garbage \x00 ~~ 99/99/2026 total")["expense_date"], None)


class TestContainers(Base):
    def body(self, **k):
        return dict({"goods_currency": "USD", "fx": {"USD": {"rate": "0.7512345", "source": "live", "rate_date": db.today()}, "AED": {"rate": "0.2"}}, "alloc_basis": "value",
                     "items": [{"product_id": self.p, "qty": 333, "unit_cost_orig_m": 1235, "sell_price_p": 200}, {"product_id": self.v, "qty": 10, "unit_cost_orig_m": 50000, "sell_price_p": 9000}],
                     "costs": [{"kind": "freight", "currency": "USD", "amount_orig_m": 1000000}, {"kind": "clearance", "amount_p": 5000}, {"kind": "port", "currency": "AED", "amount_orig_m": 100000}]}, **k)

    def expense(self, cid, net=10000, **k):
        d = dict({"vendor": "Broker", "expense_date": db.today(), "category": "clearance", "total_c": net * 6 // 5, "vat_c": net // 5, "pay_method": "bank_transfer", "container_id": cid}, **k)
        return expenses.save(self.conn, self.ac, d)

    def test_conversion_and_profit(self):
        c = containers.save(self.conn, self.admin, self.body())
        g1, g2 = round(333 * 1.235 * 0.7512345 * 100), round(10 * 50 * 0.7512345 * 100)
        self.assertEqual([i["goods_p"] for i in c["items"]], [g1, g2])
        self.assertEqual([x["amount_p"] for x in c["costs"]], [75123, 5000, 2000])
        self.assertEqual(sum(i["landed_total_p"] for i in c["items"]), c["landed_p"])
        self.assertEqual(c["landed_p"], g1 + g2 + 82123)
        self.assertEqual(c["profit_p"], 333 * 200 + 10 * 9000 - c["landed_p"])
        self.assertEqual(c["fx"]["USD"]["rate"], "0.7512345")
        self.assertTrue(containers.sheet(self.conn, c["id"])[1].startswith(b"PK"))
        self.err("fx_rate_required", containers.save, self.conn, self.admin, self.body(fx={}))
        self.err("invalid_rate", containers.save, self.conn, self.admin, self.body(fx={"USD": "0", "AED": "1"}))

    def test_expenses_update_the_draft_and_freeze_on_receipt(self):
        c = containers.save(self.conn, self.admin, self.body())
        base, grni0 = c["extra_p"], self.bal("2100")
        e = self.expense(c["id"])
        c = containers.get(self.conn, c["id"])
        self.assertEqual((c["extra_p"], c["pending_expenses_p"]), (base, 10000))
        expenses.approve(self.conn, self.admin, e["id"])
        c = containers.get(self.conn, c["id"])
        self.assertEqual((c["extra_p"], len(c["expenses"])), (base + 10000, 1))
        self.assertEqual(next(x for x in containers.list_all(self.conn) if x["id"] == c["id"])["extra_p"], base + 10000)
        self.assertEqual(containers.preview(self.conn, self.body(id=c["id"]))["landed_p"], c["landed_p"])
        self.assertEqual(self.bal("2100") - grni0, 10000)
        self.err("container_has_expenses", containers.delete, self.conn, self.admin, c["id"])
        landed = [i["landed_unit_p"] for i in c["items"]]
        containers.receive(self.conn, self.admin, c["id"])
        self.assertEqual([r[0] for r in self.conn.execute("SELECT unit_cost_p FROM stock_batches WHERE container_id=? ORDER BY id", (c["id"],))], landed)
        self.err("expense_in_container", expenses.void, self.conn, self.admin, e["id"])
        profit, cogs = c["profit_p"], self.bal("5000")
        expenses.approve(self.conn, self.admin, self.expense(c["id"], 3000)["id"])
        c = containers.get(self.conn, c["id"])
        self.assertEqual((c["late_p"], c["profit_p"], [i["landed_unit_p"] for i in c["items"]]), (3000, profit - 3000, landed))
        self.assertEqual(self.bal("5000") - cogs, 3000)
        self.assertTrue(accounting.trial_balance(self.conn)["balanced"])

    def test_apply_prices(self):
        c = containers.save(self.conn, self.admin, self.body())
        self.assertEqual(containers.apply_prices(self.conn, self.admin, c["id"])["updated"], 2)
        self.assertEqual(tuple(self.conn.execute("SELECT base_price_p, price_confirmed FROM products WHERE id=?", (self.p,)).fetchone()), (200, 1))

    def test_rates_cache_and_offline(self):
        real, calls = fx._download, []
        def ok():
            calls.append(1)
            return {"result": "success", "base_code": "GBP", "time_last_update_unix": 1766448000, "rates": {"GBP": 1, "USD": 1.25, "YER": 320.5}}
        def down():
            raise OSError("no network")
        try:
            fx._download = down
            self.err("fx_unavailable", fx.rates, self.conn)
            fx._download = ok
            r = fx.rates(self.conn)
            self.assertEqual((r["rates"]["USD"], r["rates"]["YER"], r["stale"]), ("0.8", "0.0031201248", False))
            fx.rates(self.conn)
            self.assertEqual(len(calls), 1)
            self.conn.execute("UPDATE fx_cache SET fetched_at='2020-01-01T00:00:00Z'")
            fx._download = down
            self.assertTrue(fx.rates(self.conn)["stale"])
        finally:
            fx._download = real


class TestCatalogue(Base):
    def test_pages(self):
        prods, cats, st = catalog.list_products(self.conn, self.admin), catalog.categories(self.conn), db.get_settings(self.conn)
        for cols in (3, 4):
            for breaks in (True, False):
                html = catalogue_html.catalog_html(prods, cats, st, {"name": "X"}, cols, breaks)
                self.assertEqual(html.count("<div class='sq'>"), len([p for p in prods if not p["root_id"]]))
                sheets = html.split("<section class='sheet'>")[1:]
                self.assertTrue(all(s.count("<div class='sq'>") <= cols * (3 if cols == 3 else 4) for s in sheets))
                self.assertEqual(max(s.count("<div class='sq'>") for s in sheets), 9 if cols == 3 else 16)
                if breaks:
                    self.assertTrue(all(s.count("<div class='sec'>") == 1 for s in sheets))
        self.assertLess(catalogue_html.catalog_html(prods, cats, st, {"name": "X"}, 3, False).count("<section"), catalogue_html.catalog_html(prods, cats, st, {"name": "X"}, 3, True).count("<section"))
        self.assertNotIn(prods[0]["sku"] + "<", html)


class TestHttp(Base):
    def setUp(self):
        super().setUp()
        self.srv = app.make_server("127.0.0.1", 18450)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def req(self, method, path, body=None, cookie=None, raw=False):
        r = urllib.request.Request(self.base + ("" if raw else "/api/v1") + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                   headers={"Content-Type": "application/json", **({"Cookie": cookie} if cookie else {})})
        try:
            x = urllib.request.urlopen(r)
        except urllib.error.HTTPError as e:
            x = e
        data = x.read()
        return x.status, x.headers, data

    def login(self, who, pw):
        return self.req("POST", "/auth/login", {"email": who + "@topline.test", "password": pw})[1]["Set-Cookie"].split(";")[0]

    def test_roles(self):
        ck = {r: self.login(u, p) for r, u, p in (("admin", "admin", "Admin123!"), ("acc", "acc1", "Acc123!"), ("dist", "dist1", "Dist123!"), ("cust", "cust1", "Cust123!"), ("wh", "wh1", "Wh123!"))}
        e = json.loads(self.req("POST", "/expenses", {"vendor": "V", "expense_date": db.today(), "category": "other", "total_c": 100, "file": {"data": base64.b64encode(JPG).decode()}}, ck["acc"])[2])
        for who in ("acc", "dist", "cust", "wh"):
            self.assertEqual(self.req("POST", "/expenses/%d/approve" % e["id"], {}, ck[who])[0], 403)
        for who in ("dist", "cust", "wh"):
            for path in ("/expenses", "/expenses/%d/file" % e["id"], "/fx/rates", "/admin/containers", "/admin/invoice-settings"):
                self.assertEqual(self.req("GET", path, None, ck[who])[0], 403, (who, path))
        st, hd, data = self.req("GET", "/expenses/%d/file" % e["id"], None, ck["acc"])
        self.assertEqual((st, hd["Content-Type"], data), (200, "image/jpeg", JPG))
        self.assertEqual(self.req("POST", "/expenses/%d/approve" % e["id"], {}, ck["admin"])[0], 200)
        self.assertEqual(self.req("PATCH", "/products/%d" % self.p, {"name": "x"}, ck["cust"])[0], 403)
        self.assertEqual(self.req("PATCH", "/products/%d" % self.p, {"name": "x"}, ck["dist"])[0], 200)
        self.assertNotIn(b"inv_account_no", self.req("GET", "/settings", None, ck["cust"])[2])

    def test_invoice_settings(self):
        a = self.login("admin", "Admin123!")
        put = lambda **k: self.req("PUT", "/admin/invoice-settings", k, a)
        for bad in ({"inv_sort_code": "1234"}, {"inv_account_no": "123"}, {"inv_iban": "GB00BARC20201530093459"}, {"inv_swift": "AB"}):
            self.assertEqual(put(**bad)[0], 400, bad)
        st, _, data = put(inv_bank_name="Demo Bank", inv_account_name="Topline", inv_sort_code="201530", inv_account_no="93459 000", inv_iban="gb33bukb20201555555555", inv_footer="Bye <script>", inv_terms="A\nB")
        self.assertEqual((st, json.loads(data)["inv_sort_code"], json.loads(data)["inv_iban"]), (200, "20-15-30", "GB33 BUKB 2020 1555 5555 55"))
        iid = self.conn.execute("SELECT id FROM invoices WHERE paid_p<total_p LIMIT 1").fetchone()[0]
        html = self.req("GET", "/invoices/%d/print" % iid, None, a)[2].decode()
        self.assertTrue("20-15-30" in html and "93459000" in html and "Bye &lt;script&gt;" in html and "A<br>B" in html)
        put(inv_show_bank=False)
        self.assertNotIn("20-15-30", self.req("GET", "/invoices/%d/print" % iid, None, a)[2].decode())
        self.conn.execute("UPDATE settings SET value='' WHERE substr(key,1,4)='inv_'")
        self.conn.execute("UPDATE settings SET value='1' WHERE key='inv_show_bank'")

    def test_vendor_files(self):
        st, hd, data = self.req("GET", "/vendor/tesseract-7.0.0/tesseract-core-simd-lstm.wasm.js", raw=True)
        self.assertEqual((st, hd["Content-Encoding"], data[:2]), (200, "gzip", b"\x1f\x8b"))
        self.assertIn("immutable", hd["Cache-Control"])
        self.assertEqual(self.req("GET", "/js/app.js", raw=True)[1]["Cache-Control"], "no-store")


if __name__ == "__main__":
    unittest.main()
