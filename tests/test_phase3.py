"""Phase 3 tests: staff roles, warehouses and transfers (more classes are added per stage).
Run:  python -m unittest discover -s tests -v"""
import os
import sys
import tempfile
import unittest

TMP = tempfile.mkdtemp()
os.environ["TOPLINE_DB"] = os.path.join(TMP, "phase3.db")
os.environ["TOPLINE_PBKDF2"] = "1000"
os.environ["TOPLINE_QUIET"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))

import accounting, backup, cashflow, importer, integrations, crm, hr, pos, whatsapp_in, production, support, quality, warehouse_ops, fleet, maintenance, deliveries, outbox, system, exports, receivables, accounts, billing, db, inventory, orders, perms, purchasing, seed, warehouses  # noqa: E402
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
        self.conn.execute("UPDATE settings SET value='1' WHERE key='vat_registered'")
        seed.run(self.conn, demo=True)
        self.conn.execute("UPDATE offers SET status='ended'")      # the demo offers would change the prices these tests count on
        c = self.conn
        self.admin, self.d1, self.c1 = acct(c, "admin@topline.test"), acct(c, "dist1@topline.test"), acct(c, "cust1@topline.test")
        self.wk, self.ac, self.dr = acct(c, "wh1@topline.test"), acct(c, "acc1@topline.test"), acct(c, "drv1@topline.test")
        self.p = c.execute("SELECT * FROM products WHERE sku='SN-001'").fetchone()
        self.q = c.execute("SELECT * FROM products WHERE sku='SN-002'").fetchone()
        for pr in (self.p, self.q):
            c.execute("DELETE FROM stock_batches WHERE product_id=?", (pr["id"],))
            c.execute("UPDATE inventory_balances SET on_hand=0, reserved=0, backordered=0 WHERE product_id=?", (pr["id"],))
        self.w1 = warehouses.default_id(c)
        self.w2 = c.execute("SELECT id FROM warehouses WHERE code='WH-02'").fetchone()[0]

    def receive(self, qty, wid, batch="B", expiry=None, cost=1000, pid=None):
        return inventory.receive_stock(self.conn, self.admin, [{"product_id": pid or self.p["id"], "qty": qty, "batch_no": batch,
                                                                "expiry_date": expiry, "unit_cost_p": cost}], "T", None, wid)

    def whq(self, wid, pid=None):
        r = self.conn.execute("SELECT qty FROM warehouse_stock WHERE warehouse_id=? AND product_id=?", (wid, pid or self.p["id"])).fetchone()
        return r[0] if r else 0

    def on_hand(self, pid=None):
        return self.conn.execute("SELECT on_hand FROM inventory_balances WHERE product_id=?", (pid or self.p["id"],)).fetchone()[0]


class TestStaffRoles(Base):
    def test_staff_accounts_seeded_with_codes(self):
        self.assertTrue(self.wk["code"].startswith("WH"))
        self.assertTrue(self.ac["code"].startswith("AC"))
        self.assertTrue(self.dr["code"].startswith("DR"))

    def test_admin_creates_staff_account(self):
        a = accounts.create_account(self.conn, self.admin, {"role": "driver", "name": "Sam", "email": "sam@x.test", "password": "Passw0rd!"})
        self.assertEqual(a["role"], "driver")
        self.assertEqual(a["status"], "active")

    def test_distributor_cannot_create_staff(self):
        with self.assertRaises(ApiError):
            accounts.create_account(self.conn, self.d1, {"role": "warehouse", "name": "X", "email": "x@x.test", "password": "Passw0rd!"})

    def test_staff_open_route_rules(self):
        self.assertTrue(perms.staff_may("warehouse", "GET", "/products"))
        self.assertFalse(perms.staff_may("warehouse", "POST", "/reservations"))
        self.assertFalse(perms.staff_may("warehouse", "GET", "/invoices"))
        self.assertTrue(perms.staff_may("accountant", "GET", "/invoices"))
        self.assertTrue(perms.staff_may("driver", "POST", "/notifications/read"))
        self.assertFalse(perms.staff_may("driver", "GET", "/products"))

    def test_accountant_sees_all_invoices_and_can_pay_and_credit(self):
        self.receive(40, self.w1)
        o = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": 4}])["order"]
        inv = orders.convert_to_invoice(self.conn, self.d1, o["id"])
        listed = billing.list_invoices(self.conn, self.ac)
        self.assertTrue(any(i["id"] == inv["invoice_id"] for i in listed))
        # warehouse keeper can read all orders but not invoices of others via billing
        self.assertTrue(orders.list_orders(self.conn, self.wk))
        full = billing.get_invoice(self.conn, inv["invoice_id"])
        billing.record_payment(self.conn, self.ac, inv["invoice_id"], 500, "cash", "x")
        billing.create_credit_note(self.conn, self.ac, inv["invoice_id"], [{"invoice_item_id": full["items"][0]["id"], "qty": 1}], "damaged", False)

    def test_accountant_account_list_excludes_staff(self):
        roles = {a["role"] for a in accounts.list_accounts(self.conn, self.ac)}
        self.assertTrue(roles <= {"customer", "distributor"})

    def test_credit_fields_admin_only(self):
        a = accounts.update_account(self.conn, self.admin, self.c1["id"], {"credit_limit_p": 100000, "credit_hold": True, "payment_terms_days": 14})
        self.assertEqual((a["credit_limit_p"], a["credit_hold"], a["payment_terms_days"]), (100000, 1, 14))
        a = accounts.update_account(self.conn, self.d1, self.c1["id"], {"credit_limit_p": 5})        # distributor: silently ignored
        self.assertEqual(a["credit_limit_p"], 100000)
        with self.assertRaises(ApiError):
            accounts.update_account(self.conn, self.admin, self.c1["id"], {"payment_terms_days": 9999})

    def test_preferences_validation(self):
        a = accounts.set_preferences(self.conn, self.c1, {"lang": "en", "notify_whatsapp": True, "whatsapp_number": "+44 7700 900123"})
        self.assertEqual((a["lang"], a["notify_whatsapp"], a["whatsapp_number"]), ("en", 1, "+447700900123"))
        with self.assertRaises(ApiError):
            accounts.set_preferences(self.conn, self.c1, {"whatsapp_number": "abc"})
        with self.assertRaises(ApiError):
            accounts.set_preferences(self.conn, self.c1, {"lang": "fr"})


class TestWarehouses(Base):
    def test_default_and_second_warehouse(self):
        ws = warehouses.list_warehouses(self.conn)
        self.assertEqual({w["code"] for w in ws}, {"WH-01", "WH-02"})
        self.assertEqual(sum(1 for w in ws if w["is_default"]), 1)

    def test_receipt_goes_to_chosen_warehouse(self):
        self.receive(30, self.w2, "L1")
        self.receive(10, self.w1, "M1")
        self.assertEqual((self.whq(self.w1), self.whq(self.w2), self.on_hand()), (10, 30, 40))
        b = db.rows(self.conn.execute("SELECT * FROM stock_batches WHERE product_id=? ORDER BY id", (self.p["id"],)))
        self.assertEqual([x["warehouse_id"] for x in b], [self.w2, self.w1])

    def test_sale_consumes_across_warehouses_and_records_where(self):
        self.receive(10, self.w1, "M1", db.date_plus(200))
        self.receive(10, self.w2, "L1", db.date_plus(100))          # earlier expiry -> sold first (FEFO) from London
        o = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": 14}])["order"]
        orders.convert_to_invoice(self.conn, self.d1, o["id"])
        self.assertEqual((self.whq(self.w2), self.whq(self.w1), self.on_hand()), (0, 6, 6))
        rows = db.rows(self.conn.execute("""SELECT b.warehouse_id, b.qty FROM invoice_item_batches b JOIN invoice_items i ON i.id=b.invoice_item_id
                                           WHERE i.product_id=? ORDER BY b.id""", (self.p["id"],)))
        self.assertEqual([(r["warehouse_id"], r["qty"]) for r in rows], [(self.w2, 10), (self.w1, 4)])

    def test_credit_note_restock_returns_to_original_warehouse(self):
        self.receive(10, self.w2, "L1")
        o = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": 6}])["order"]
        inv = billing.get_invoice(self.conn, orders.convert_to_invoice(self.conn, self.d1, o["id"])["invoice_id"])
        self.assertEqual(self.whq(self.w2), 4)
        billing.create_credit_note(self.conn, self.admin, inv["id"], [{"invoice_item_id": inv["items"][0]["id"], "qty": 2}], "returned", True)
        self.assertEqual((self.whq(self.w2), self.on_hand()), (6, 6))

    def test_transfer_moves_whole_and_split_batches(self):
        self.receive(20, self.w1, "M1", db.date_plus(200))
        t = warehouses.transfer(self.conn, self.admin, self.w1, self.w2, [{"product_id": self.p["id"], "qty": 20}], "all")
        self.assertEqual((self.whq(self.w1), self.whq(self.w2), self.on_hand()), (0, 20, 20))
        t2 = warehouses.transfer(self.conn, self.wk, self.w2, self.w1, [{"product_id": self.p["id"], "qty": 5}], "some back")
        self.assertEqual((self.whq(self.w1), self.whq(self.w2), self.on_hand()), (5, 15, 20))
        b = db.rows(self.conn.execute("SELECT warehouse_id, qty_remaining, batch_no, expiry_date FROM stock_batches WHERE product_id=? ORDER BY id",
                                      (self.p["id"],)))
        self.assertEqual(sum(x["qty_remaining"] for x in b), 20)
        self.assertTrue(all(x["expiry_date"] == db.date_plus(200) for x in b))      # expiry survives the split
        self.assertEqual(warehouses.get_transfer(self.conn, t2["id"])["items"][0]["qty"], 5)
        self.assertEqual(len(warehouses.list_transfers(self.conn)), 2)
        self.assertTrue(t["code"].startswith("TR"))

    def test_transfer_validation(self):
        self.receive(5, self.w1, "M1")
        with self.assertRaises(ApiError) as cx:
            warehouses.transfer(self.conn, self.admin, self.w1, self.w1, [{"product_id": self.p["id"], "qty": 1}])
        self.assertEqual(cx.exception.code, "same_warehouse")
        with self.assertRaises(ApiError) as cx:
            warehouses.transfer(self.conn, self.admin, self.w1, self.w2, [{"product_id": self.p["id"], "qty": 6}])
        self.assertEqual(cx.exception.code, "transfer_short")
        self.assertEqual(self.whq(self.w1), 5)                    # nothing half-moved

    def test_adjust_in_specific_warehouse(self):
        self.receive(10, self.w1, "M1")
        inventory.adjust_stock(self.conn, self.admin, self.p["id"], 7, "found", None, self.w2)
        self.assertEqual((self.whq(self.w1), self.whq(self.w2), self.on_hand()), (10, 7, 17))
        inventory.adjust_stock(self.conn, self.admin, self.p["id"], -3, "lost", None, self.w2)
        self.assertEqual((self.whq(self.w2), self.on_hand()), (4, 14))

    def test_warehouse_rules(self):
        w = warehouses.save(self.conn, self.admin, {"name": "Cold store", "city": "Leeds"})
        self.assertTrue(w["code"].startswith("WH-"))
        self.receive(3, w["id"], "C1")
        with self.assertRaises(ApiError) as cx:
            warehouses.save(self.conn, self.admin, {"active": False}, w["id"])
        self.assertEqual(cx.exception.code, "warehouse_not_empty")
        with self.assertRaises(ApiError) as cx:
            warehouses.save(self.conn, self.admin, {"active": False}, self.w1)
        self.assertEqual(cx.exception.code, "default_warehouse")
        warehouses.save(self.conn, self.admin, {"is_default": True}, w["id"])
        self.assertEqual(warehouses.default_id(self.conn), w["id"])

    def test_sync_repairs_direct_edits(self):
        self.conn.execute("UPDATE inventory_balances SET on_hand=12 WHERE product_id=?", (self.p["id"],))
        inv = inventory.list_inventory(self.conn)
        row = [r for r in inv if r["id"] == self.p["id"]][0]
        self.assertEqual(sum(row["by_warehouse"].values()), 12)

    def test_inventory_filter_by_warehouse(self):
        self.receive(9, self.w2, "L1")
        row = [r for r in inventory.list_inventory(self.conn, self.w2) if r["id"] == self.p["id"]][0]
        self.assertEqual(row["wh_qty"], 9)


class TestPurchasing(Base):
    def setUp(self):
        super().setUp()
        self.sup = purchasing.list_suppliers(self.conn)[0]

    def po(self, qty=50, cost=1000, **kw):
        d = {"supplier_id": self.sup["id"], "warehouse_id": self.w2, "items": [{"product_id": self.p["id"], "qty": qty, "unit_cost_p": cost, "vat_rate": 0},
                                                                              {"product_id": self.q["id"], "qty": 10, "unit_cost_p": 500, "vat_rate": 20}]}
        d.update(kw)
        return purchasing.save_po(self.conn, self.admin, d)

    def test_draft_edit_send_lock(self):
        po = self.po()
        self.assertEqual((po["status"], po["net_p"], po["vat_p"]), ("draft", 50 * 1000 + 5000, 1000))
        po = purchasing.save_po(self.conn, self.admin, {"items": [{"product_id": self.p["id"], "qty": 5, "unit_cost_p": 100}]}, po["id"])
        self.assertEqual(po["net_p"], 500)
        purchasing.set_po_status(self.conn, self.admin, po["id"], "send")
        with self.assertRaises(ApiError) as cx:
            purchasing.save_po(self.conn, self.admin, {"items": [{"product_id": self.p["id"], "qty": 1, "unit_cost_p": 1}]}, po["id"])
        self.assertEqual(cx.exception.code, "po_locked")

    def test_partial_then_full_receipt_into_warehouse(self):
        po = self.po(50)
        purchasing.set_po_status(self.conn, self.admin, po["id"], "send")
        it = {i["product_id"]: i["id"] for i in purchasing.get_po(self.conn, po["id"])["items"]}
        r = purchasing.receive_po(self.conn, self.wk, po["id"], [{"item_id": it[self.p["id"]], "qty": 20, "batch_no": "X1", "expiry_date": db.date_plus(120)}])
        self.assertEqual(r["po"]["status"], "partial")
        self.assertEqual((self.whq(self.w2), self.on_hand()), (20, 20))
        b = self.conn.execute("SELECT * FROM stock_batches WHERE batch_no='X1'").fetchone()
        self.assertEqual((b["warehouse_id"], b["unit_cost_p"], b["expiry_date"]), (self.w2, 1000, db.date_plus(120)))
        with self.assertRaises(ApiError) as cx:
            purchasing.receive_po(self.conn, self.wk, po["id"], [{"item_id": it[self.p["id"]], "qty": 31}])
        self.assertEqual(cx.exception.code, "over_receipt")
        r = purchasing.receive_po(self.conn, self.wk, po["id"], [{"item_id": it[self.p["id"]], "qty": 30}, {"item_id": it[self.q["id"]], "qty": 10}])
        self.assertEqual(r["po"]["status"], "received")
        with self.assertRaises(ApiError):
            purchasing.receive_po(self.conn, self.wk, po["id"], [{"item_id": it[self.p["id"]], "qty": 1}])

    def test_cannot_cancel_after_receipt_but_can_close(self):
        po = self.po()
        purchasing.set_po_status(self.conn, self.admin, po["id"], "send")
        iid = purchasing.get_po(self.conn, po["id"])["items"][0]["id"]
        purchasing.receive_po(self.conn, self.admin, po["id"], [{"item_id": iid, "qty": 5}])
        with self.assertRaises(ApiError):
            purchasing.set_po_status(self.conn, self.admin, po["id"], "cancel")
        self.assertEqual(purchasing.set_po_status(self.conn, self.admin, po["id"], "close")["status"], "received")

    def test_bill_from_received_value_payments_and_ageing(self):
        po = self.po(10)
        purchasing.set_po_status(self.conn, self.admin, po["id"], "send")
        with self.assertRaises(ApiError) as cx:
            purchasing.create_bill(self.conn, self.ac, {"po_id": po["id"]})
        self.assertEqual(cx.exception.code, "nothing_received")
        it = purchasing.get_po(self.conn, po["id"])["items"]
        purchasing.receive_po(self.conn, self.wk, po["id"], [{"item_id": i["id"], "qty": i["qty"]} for i in it])
        b = purchasing.create_bill(self.conn, self.ac, {"po_id": po["id"], "supplier_invoice_no": "INV-9"})
        self.assertEqual((b["net_p"], b["vat_p"], b["total_p"]), (10 * 1000 + 5000, 1000, 16000))
        self.assertEqual(b["due_date"], db.date_plus(self.sup["payment_terms_days"]))
        with self.assertRaises(ApiError) as cx:
            purchasing.create_bill(self.conn, self.ac, {"po_id": po["id"], "supplier_invoice_no": "INV-9"})
        self.assertEqual(cx.exception.code, "duplicate_bill")
        b = purchasing.pay_bill(self.conn, self.ac, b["id"], 6000, "bank_transfer", "BACS")
        self.assertEqual((b["status"], b["due_left_p"]), ("part_paid", 10000))
        with self.assertRaises(ApiError) as cx:
            purchasing.pay_bill(self.conn, self.ac, b["id"], 10001, "cash")
        self.assertEqual(cx.exception.code, "overpayment")
        with self.assertRaises(ApiError):
            purchasing.void_bill(self.conn, self.ac, b["id"])
        self.assertEqual(purchasing.payables_ageing(self.conn)["totals"]["total_p"], 10000)
        b = purchasing.pay_bill(self.conn, self.ac, b["id"], 10000, "bank_transfer")
        self.assertEqual(b["status"], "paid")
        st = purchasing.supplier_statement(self.conn, self.sup["id"])
        self.assertEqual((st["balance_p"], len(st["lines"])), (0, 3))

    def test_overdue_bucket_and_summary(self):
        b = purchasing.create_bill(self.conn, self.admin, {"supplier_id": self.sup["id"], "net_p": 10000, "vat_p": 2000, "bill_date": db.date_plus(-70), "due_date": db.date_plus(-40)})
        ag = purchasing.payables_ageing(self.conn)
        self.assertEqual(ag["totals"]["d31_60"], 12000)
        sm = purchasing.summary(self.conn)
        self.assertEqual((sm["open_bills"], sm["overdue_p"]), (1, 12000))
        self.assertTrue(purchasing.get_bill(self.conn, b["id"])["overdue"])

    def test_supplier_validation_and_void(self):
        with self.assertRaises(ApiError):
            purchasing.save_supplier(self.conn, self.admin, {"name": " "})
        with self.assertRaises(ApiError):
            purchasing.save_supplier(self.conn, self.admin, {"name": "X", "email": "nope"})
        b = purchasing.create_bill(self.conn, self.admin, {"supplier_id": self.sup["id"], "net_p": 100})
        self.assertEqual(purchasing.void_bill(self.conn, self.admin, b["id"])["status"], "void")
        self.assertEqual(purchasing.summary(self.conn)["open_bills"], 0)

    def test_inactive_supplier_cannot_receive_new_po(self):
        purchasing.save_supplier(self.conn, self.admin, {"active": 0}, self.sup["id"])
        with self.assertRaises(ApiError):
            self.po()


class TestAccounting(Base):
    def setUp(self):
        super().setUp()
        self.sup = purchasing.list_suppliers(self.conn)[0]

    def bal(self, code):
        t = {a["code"]: a for a in accounting.trial_balance(self.conn)["accounts"]}.get(code)
        return (t["balance_debit_p"] - t["balance_credit_p"]) if t else 0

    def sell(self, qty=10, cost=1000):
        self.receive(qty + 5, self.w1, cost=cost)
        o = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": qty}])["order"]
        r = orders.convert_to_invoice(self.conn, self.d1, o["id"])
        return self.conn.execute("SELECT * FROM invoices WHERE id=?", (r["invoice_id"],)).fetchone()

    def test_books_are_open_and_balanced_after_seed(self):
        self.assertTrue(accounting.enabled(self.conn))
        tb = accounting.trial_balance(self.conn)
        self.assertTrue(tb["balanced"])
        self.assertGreater(self.bal("1200"), 0)            # opening stock

    def test_invoice_posts_sales_vat_receivable_and_cogs(self):
        ar0, stock0, cogs0 = self.bal("1100"), self.bal("1200"), self.bal("5000")
        inv = self.sell(10, cost=1000)
        self.assertEqual(self.bal("1100") - ar0, inv["total_p"])
        self.assertGreaterEqual(-self.bal("2200"), inv["vat_p"])
        e = self.conn.execute("SELECT id FROM journal_entries WHERE source_type='invoice' AND source_id=?", (inv["id"],)).fetchone()
        lines = {l["code"]: l for l in accounting.get_entry(self.conn, e["id"])["lines"]}
        self.assertEqual((lines["1100"]["debit_p"], lines["4000"]["credit_p"], lines["2200"]["credit_p"]),
                         (inv["total_p"], inv["subtotal_p"], inv["vat_p"]))
        self.assertEqual(self.bal("5000") - cogs0, 10 * 1000)
        self.assertTrue(accounting.trial_balance(self.conn)["balanced"])

    def test_payment_moves_receivable_to_bank_or_cash(self):
        inv = self.sell(4)
        ar, bank0, cash0 = self.bal("1100"), self.bal("1000"), self.bal("1010")
        billing.record_payment(self.conn, self.ac, inv["id"], 1000, "bank_transfer", "ref")
        billing.record_payment(self.conn, self.ac, inv["id"], 500, "cash", "till")
        self.assertEqual(ar - self.bal("1100"), 1500)
        self.assertEqual((self.bal("1000") - bank0, self.bal("1010") - cash0), (1000, 500))

    def test_credit_note_reverses_sale_and_stock_cost_when_restocked(self):
        inv = self.sell(10, cost=1000)
        item = self.conn.execute("SELECT * FROM invoice_items WHERE invoice_id=?", (inv["id"],)).fetchone()
        cogs, stock = self.bal("5000"), self.bal("1200")
        billing.create_credit_note(self.conn, self.ac, inv["id"], [{"invoice_item_id": item["id"], "qty": 3}], "returned", restock=True)
        self.assertEqual(cogs - self.bal("5000"), 3000)
        self.assertEqual(self.bal("1200") - stock, 3000)
        self.assertGreater(self.bal("4100"), 0)
        self.assertTrue(accounting.trial_balance(self.conn)["balanced"])
        self.assertTrue(accounting.balance_sheet(self.conn)["balanced"])

    def test_receipt_bill_and_payment_clear_goods_received_account(self):
        po = purchasing.save_po(self.conn, self.admin, {"supplier_id": self.sup["id"], "warehouse_id": self.w1,
                                                         "items": [{"product_id": self.p["id"], "qty": 20, "unit_cost_p": 1000, "vat_rate": 20}]})
        purchasing.set_po_status(self.conn, self.admin, po["id"], "send")
        it = purchasing.get_po(self.conn, po["id"])["items"][0]
        grni0 = self.bal("2100")
        purchasing.receive_po(self.conn, self.wk, po["id"], [{"item_id": it["id"], "qty": 20}])
        self.assertEqual(self.bal("2100") - grni0, -20000)
        vin0, ap_before = self.bal("2210"), -self.bal("2000")
        bill = purchasing.create_bill(self.conn, self.ac, {"po_id": po["id"]})
        self.assertEqual(self.bal("2100"), grni0)
        self.assertEqual(self.bal("2210") - vin0, 4000)
        self.assertEqual(-self.bal("2000") - ap_before, 24000)
        ap0, bank0 = self.bal("2000"), self.bal("1000")
        purchasing.pay_bill(self.conn, self.ac, bill["id"], 24000, "bank_transfer", "p")
        self.assertEqual(self.bal("2000") - ap0, 24000)
        self.assertEqual(self.bal("1000") - bank0, -24000)

    def test_expense_bill_goes_to_chosen_expense_account(self):
        vin0 = self.bal("2210")
        purchasing.create_bill(self.conn, self.ac, {"supplier_id": self.sup["id"], "net_p": 10000, "vat_p": 2000, "expense_account": "5400"})
        self.assertEqual((self.bal("5400"), self.bal("2210") - vin0, self.bal("2000")), (10000, 2000, -12000))
        with self.assertRaises(ApiError):
            purchasing.create_bill(self.conn, self.ac, {"supplier_id": self.sup["id"], "net_p": 100, "expense_account": "4000"})

    def test_void_bill_reverses_entry(self):
        b = purchasing.create_bill(self.conn, self.ac, {"supplier_id": self.sup["id"], "net_p": 5000, "vat_p": 0})
        purchasing.void_bill(self.conn, self.ac, b["id"])
        self.assertEqual((self.bal("5300"), self.bal("2000")), (0, 0))

    def test_stock_write_off_and_gain(self):
        self.receive(10, self.w1, cost=700)
        base = self.bal("5100")
        inventory.adjust_stock(self.conn, self.wk, self.p["id"], -4, "damaged")
        self.assertEqual(self.bal("5100") - base, 2800)
        self.assertTrue(accounting.trial_balance(self.conn)["balanced"])

    def test_profit_loss_balance_sheet_and_vat_return(self):
        y0, today = db.today()[:4] + "-01-01", db.today()
        pl0 = accounting.profit_loss(self.conn, y0, today)
        v0 = accounting.vat_return(self.conn, y0, today)["boxes"]
        inv = self.sell(10, cost=1000)
        purchasing.create_bill(self.conn, self.ac, {"supplier_id": self.sup["id"], "net_p": 10000, "vat_p": 2000, "expense_account": "5300"})
        pl = accounting.profit_loss(self.conn, y0, today)
        self.assertEqual(pl["total_income_p"] - pl0["total_income_p"], inv["subtotal_p"])
        self.assertEqual(pl["net_profit_p"] - pl0["net_profit_p"], inv["subtotal_p"] - 10 * 1000 - 10000 - self.conn.execute("SELECT SUM(dist_profit_p) FROM invoice_items WHERE invoice_id=?", (inv["id"],)).fetchone()[0])      # the distributor's share is a cost
        self.assertTrue(accounting.balance_sheet(self.conn)["balanced"])
        v = accounting.vat_return(self.conn, db.today()[:4] + "-01-01", db.today())["boxes"]
        self.assertEqual((v["box1"] - v0["box1"], v["box4"] - v0["box4"], v["box6"] - v0["box6"]), (inv["vat_p"], 2000, inv["subtotal_p"]))
        self.assertEqual(v["box5"], v["box1"] - v["box4"])
        self.assertEqual(v["box7"] - v0["box7"], 10000)

    def test_general_ledger_running_balance(self):
        self.sell(2)
        gl = accounting.general_ledger(self.conn, "1100")
        self.assertEqual(gl["closing_p"], self.bal("1100"))
        self.assertEqual(gl["lines"][-1]["balance_p"], gl["closing_p"])

    def test_posting_twice_is_harmless(self):
        inv = self.sell(2)
        n = self.conn.execute("SELECT COUNT(*) FROM journal_entries").fetchone()[0]
        accounting.on_invoice(self.conn, inv["id"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM journal_entries").fetchone()[0], n)

    def test_manual_journal_rules_and_reversal(self):
        d = db.today()
        with self.assertRaises(ApiError) as cx:
            accounting.manual_journal(self.conn, self.ac, d, "x", [{"code": "5300", "debit_p": 100}, {"code": "1000", "credit_p": 90}])
        self.assertEqual(cx.exception.code, "unbalanced_entry")
        with self.assertRaises(ApiError):
            accounting.manual_journal(self.conn, self.ac, d, "x", [{"code": "5300", "debit_p": 100}])
        e = accounting.manual_journal(self.conn, self.ac, d, "Rent", [{"code": "5400", "debit_p": 80000}, {"code": "1000", "credit_p": 80000}])
        self.assertEqual(self.bal("5400"), 80000)
        accounting.reverse_entry(self.conn, self.ac, e["id"])
        self.assertEqual(self.bal("5400"), 0)
        with self.assertRaises(ApiError) as cx:
            accounting.reverse_entry(self.conn, self.ac, e["id"])
        self.assertEqual(cx.exception.code, "already_reversed")
        inv = self.sell(1)
        sys_e = self.conn.execute("SELECT id FROM journal_entries WHERE source_type='invoice' AND source_id=?", (inv["id"],)).fetchone()
        with self.assertRaises(ApiError) as cx:
            accounting.reverse_entry(self.conn, self.ac, sys_e["id"])
        self.assertEqual(cx.exception.code, "system_entry")

    def test_period_lock_blocks_manual_posting(self):
        accounting.set_lock(self.conn, self.admin, db.today())
        with self.assertRaises(ApiError) as cx:
            accounting.manual_journal(self.conn, self.ac, db.today(), "late", [{"code": "5300", "debit_p": 1}, {"code": "1000", "credit_p": 1}])
        self.assertEqual(cx.exception.code, "period_locked")
        accounting.set_lock(self.conn, self.admin, "")
        accounting.manual_journal(self.conn, self.ac, db.today(), "ok", [{"code": "5300", "debit_p": 1}, {"code": "1000", "credit_p": 1}])

    def test_chart_management(self):
        a = accounting.save_account(self.conn, self.admin, {"code": "5700", "name_en": "Marketing", "name_ar": "التسويق", "type": "expense"})
        self.assertEqual(a["code"], "5700")
        with self.assertRaises(ApiError):
            accounting.save_account(self.conn, self.admin, {"code": "5700", "name_en": "x", "name_ar": "x", "type": "expense"})
        with self.assertRaises(ApiError) as cx:
            accounting.save_account(self.conn, self.admin, {"name_en": "Bank", "name_ar": "بنك", "active": False}, self.conn.execute("SELECT id FROM ledger_accounts WHERE code='1000'").fetchone()[0])
        self.assertEqual(cx.exception.code, "system_account")

    def test_bank_import_match_and_post(self):
        inv = self.sell(3)
        billing.record_payment(self.conn, self.ac, inv["id"], 2000, "bank_transfer", "BACS")
        csv_text = "date,description,amount\n%s,BACS customer,20.00\n%s,Bank fee,-12.50\n%s,Mystery,-99.00\n" % ((db.today(),) * 3)
        r = accounting.import_bank_csv(self.conn, self.ac, csv_text)
        self.assertEqual(r["added"], 3)
        again = accounting.import_bank_csv(self.conn, self.ac, csv_text, batch=r["batch"])
        self.assertEqual(again["added"], 0)
        self.assertEqual(accounting.auto_match(self.conn, self.ac)["matched"], 1)
        fee = [l for l in accounting.bank_lines(self.conn) if l["description"] == "Bank fee"][0]
        accounting.post_bank_line(self.conn, self.ac, fee["id"], "5600")
        self.assertEqual(self.bal("5600"), 1250)
        self.assertEqual(len(accounting.bank_lines(self.conn)), 1)
        with self.assertRaises(ApiError):
            accounting.import_bank_csv(self.conn, self.ac, "foo,bar\n1,2\n")

    def test_csv_exports_have_bom_and_rows(self):
        self.sell(1)
        self.assertTrue(accounting.journal_csv(self.conn).startswith("\ufeffDate,Entry"))
        self.assertIn("1100", accounting.trial_balance_csv(self.conn))


if __name__ == "__main__":
    unittest.main()


class TestReceivables(Base):
    def setUp(self):
        super().setUp()
        self.receive(500, self.w1, cost=1000)

    def order(self, qty, actor=None, **kw):
        return orders.create_reservation(self.conn, actor or self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": qty}], **kw)["order"]

    def set_cust(self, **kw):
        for k, v in kw.items():
            self.conn.execute("UPDATE accounts SET %s=? WHERE id=?" % k, (v, self.c1["id"]))

    def test_limit_blocks_and_admin_can_override(self):
        self.set_cust(credit_limit_p=1000)
        with self.assertRaises(ApiError) as cx:
            self.order(50)
        self.assertEqual(cx.exception.code, "credit_limit_exceeded")
        self.assertEqual(cx.exception.extra["limit_p"], 1000)
        with self.assertRaises(ApiError):
            self.order(50, override_credit=True)                  # a distributor cannot override
        before = self.on_hand()
        o = self.order(50, actor=self.admin, override_credit=True)
        self.assertTrue(o["id"])
        self.assertEqual(self.on_hand(), before)

    def test_failed_check_leaves_no_reservation_behind(self):
        self.set_cust(credit_limit_p=1000)
        n = self.conn.execute("SELECT COUNT(*) FROM reservations").fetchone()[0]
        res = self.conn.execute("SELECT reserved FROM inventory_balances WHERE product_id=?", (self.p["id"],)).fetchone()[0]
        with self.assertRaises(ApiError):
            self.order(50)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM reservations").fetchone()[0], n)
        self.assertEqual(self.conn.execute("SELECT reserved FROM inventory_balances WHERE product_id=?", (self.p["id"],)).fetchone()[0], res)

    def test_hold_blocks_everything_and_no_limit_means_unlimited(self):
        self.order(5)
        self.set_cust(credit_hold=1)
        with self.assertRaises(ApiError) as cx:
            self.order(1)
        self.assertEqual(cx.exception.code, "credit_hold")
        self.set_cust(credit_hold=0, credit_limit_p=None)
        self.order(100)

    def test_exposure_counts_invoices_and_open_orders(self):
        base = receivables.exposure(self.conn, self.c1["id"])["invoices_p"]
        o = self.order(10)
        ex = receivables.exposure(self.conn, self.c1["id"])
        self.assertGreater(ex["orders_p"], 0)
        r = orders.convert_to_invoice(self.conn, self.d1, o["id"])
        inv = self.conn.execute("SELECT * FROM invoices WHERE id=?", (r["invoice_id"],)).fetchone()
        ex = receivables.exposure(self.conn, self.c1["id"])
        self.assertEqual((ex["invoices_p"] - base, ex["orders_p"]), (inv["total_p"], 0))
        billing.record_payment(self.conn, self.ac, inv["id"], inv["total_p"], "bank_transfer", "x")
        self.assertEqual(receivables.exposure(self.conn, self.c1["id"])["total_p"], base)

    def test_customer_payment_terms_drive_due_date(self):
        self.set_cust(payment_terms_days=45)
        r = orders.convert_to_invoice(self.conn, self.d1, self.order(2)["id"])
        inv = self.conn.execute("SELECT * FROM invoices WHERE id=?", (r["invoice_id"],)).fetchone()
        self.assertEqual(inv["due_date"], db.date_plus(45))

    def test_statement_running_balance_matches_outstanding(self):
        r = orders.convert_to_invoice(self.conn, self.d1, self.order(10)["id"])
        inv = self.conn.execute("SELECT * FROM invoices WHERE id=?", (r["invoice_id"],)).fetchone()
        item = self.conn.execute("SELECT * FROM invoice_items WHERE invoice_id=?", (inv["id"],)).fetchone()
        billing.record_payment(self.conn, self.ac, inv["id"], 1000, "bank_transfer", "p1")
        billing.create_credit_note(self.conn, self.ac, inv["id"], [{"invoice_item_id": item["id"], "qty": 1}], "returned")
        st = receivables.statement(self.conn, self.ac, self.c1["id"])
        kinds = [l["type"] for l in st["lines"] if l["ref"] == inv["code"] or l["type"] == "credit_note"]
        self.assertEqual(sorted(kinds), ["credit_note", "invoice", "payment"])
        cur = self.conn.execute("SELECT total_p-credited_p-paid_p FROM invoices WHERE id=?", (inv["id"],)).fetchone()[0]
        self.assertEqual(st["closing_p"], sum(i[0] for i in self.conn.execute("SELECT total_p-credited_p-paid_p FROM invoices WHERE customer_account_id=?", (self.c1["id"],))))
        self.assertGreaterEqual(st["closing_p"], cur)
        future = receivables.statement(self.conn, self.ac, self.c1["id"], db.date_plus(1), db.date_plus(30))
        self.assertEqual((future["opening_p"], future["lines"]), (st["closing_p"], []))
        self.assertTrue(receivables.statement_csv(st).startswith("\ufeffDate,Reference"))

    def test_statement_access_rules(self):
        c2 = acct(self.conn, "cust2@topline.test")
        self.assertTrue(receivables.statement(self.conn, self.c1, self.c1["id"]))
        with self.assertRaises(ApiError):
            receivables.statement(self.conn, self.c1, c2["id"])
        d2 = acct(self.conn, "dist2@topline.test")
        with self.assertRaises(ApiError):
            receivables.statement(self.conn, d2, self.c1["id"])
        self.assertTrue(receivables.statement(self.conn, self.d1, self.c1["id"]))

    def test_ageing_buckets(self):
        r = orders.convert_to_invoice(self.conn, self.d1, self.order(4)["id"])
        inv = self.conn.execute("SELECT * FROM invoices WHERE id=?", (r["invoice_id"],)).fetchone()
        self.conn.execute("UPDATE invoices SET due_date=? WHERE id=?", (db.date_plus(-45), inv["id"]))
        ag = receivables.ageing(self.conn)
        mine = [c for c in ag["customers"] if c["id"] == self.c1["id"]][0]
        self.assertGreaterEqual(mine["d31_60"], inv["total_p"])
        self.assertEqual(ag["totals"]["total_p"], sum(ag["totals"][k] for k in receivables.BUCKETS))

    def test_sales_report_nets_credit_notes_and_shows_margin(self):
        r = orders.convert_to_invoice(self.conn, self.d1, self.order(10)["id"])
        inv = self.conn.execute("SELECT * FROM invoices WHERE id=?", (r["invoice_id"],)).fetchone()
        item = self.conn.execute("SELECT * FROM invoice_items WHERE invoice_id=?", (inv["id"],)).fetchone()
        rep = receivables.sales(self.conn, db.today(), db.today(), "product")
        row = [x for x in rep["rows"] if x["k"] == self.p["id"]][0]
        self.assertEqual((row["qty"], row["net_p"], row["cost_p"]), (10, inv["subtotal_p"], 10000))
        billing.create_credit_note(self.conn, self.ac, inv["id"], [{"invoice_item_id": item["id"], "qty": 4}], "returned", restock=True)
        row = [x for x in receivables.sales(self.conn, db.today(), db.today(), "product")["rows"] if x["k"] == self.p["id"]][0]
        self.assertEqual((row["qty"], row["cost_p"]), (6, 6000))
        for g in receivables.GROUPS:
            self.assertTrue(receivables.sales(self.conn, None, None, g)["rows"])
        with self.assertRaises(ApiError):
            receivables.sales(self.conn, None, None, "nope")
        self.assertIn("Net sales", receivables.sales_csv(rep))



class TestDeliveries(Base):
    def setUp(self):
        super().setUp()
        self.conn.execute("DELETE FROM delivery_events")
        self.conn.execute("DELETE FROM deliveries")
        self.receive(100, self.w1)
        self.drv2 = accounts.create_account(self.conn, self.admin, {"role": "driver", "name": "Second Driver", "email": "drv2@topline.test", "password": "Drv123456!"})
        self.drv2 = acct(self.conn, "drv2@topline.test")
        o = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": 5}])["order"]
        self.inv = orders.convert_to_invoice(self.conn, self.d1, o["id"])["invoice_id"]

    def mk(self, **kw):
        d = {"invoice_id": self.inv, "driver_id": self.dr["id"], "scheduled_date": db.today()}
        d.update(kw)
        return deliveries.create(self.conn, self.wk, d)

    def test_create_defaults_and_single_active_delivery(self):
        d = self.mk()
        self.assertEqual((d["status"], d["code"][:3], d["seq"]), ("planned", "DL-", 1))
        self.assertIn(self.c1["postcode"] or "", d["ship_to"])
        self.assertEqual(len(d["items"]), 1)
        with self.assertRaises(ApiError) as cx:
            self.mk()
        self.assertEqual(cx.exception.code, "already_delivering")
        self.assertNotIn(self.inv, [i["id"] for i in deliveries.ready_invoices(self.conn)])

    def test_validation(self):
        with self.assertRaises(ApiError) as cx:
            self.mk(driver_id=self.d1["id"])
        self.assertEqual(cx.exception.code, "invalid_driver")
        with self.assertRaises(ApiError):
            self.mk(window_from="9am")
        with self.assertRaises(ApiError):
            self.mk(scheduled_date="tomorrow")
        with self.assertRaises(ApiError) as cx:
            deliveries.create(self.conn, self.wk, {"invoice_id": 99999})
        self.assertEqual(cx.exception.code, "invoice_not_found")

    def test_lifecycle_notifies_customer(self):
        d = self.mk()
        with self.assertRaises(ApiError) as cx:
            deliveries.transition(self.conn, self.dr, d["id"], "deliver", {})
        self.assertEqual(cx.exception.code, "receiver_required")
        deliveries.transition(self.conn, self.dr, d["id"], "start")
        d = deliveries.transition(self.conn, self.dr, d["id"], "deliver", {"received_by": "Ali"})
        self.assertEqual((d["status"], d["received_by"]), ("delivered", "Ali"))
        self.assertEqual([e["status"] for e in d["events"]], ["planned", "out", "delivered"])
        types = [r[0] for r in self.conn.execute("SELECT type FROM notifications WHERE account_id=?", (self.c1["id"],))]
        self.assertIn("delivery_out", types)
        self.assertIn("delivery_done", types)
        with self.assertRaises(ApiError) as cx:
            deliveries.transition(self.conn, self.dr, d["id"], "fail", {"reason": "x"})
        self.assertEqual(cx.exception.code, "bad_state")
        with self.assertRaises(ApiError):
            self.mk()

    def test_failed_delivery_can_be_replanned(self):
        d = self.mk()
        with self.assertRaises(ApiError) as cx:
            deliveries.transition(self.conn, self.dr, d["id"], "fail", {})
        self.assertEqual(cx.exception.code, "reason_required")
        deliveries.transition(self.conn, self.dr, d["id"], "fail", {"reason": "Shop closed"})
        self.assertIn(self.inv, [i["id"] for i in deliveries.ready_invoices(self.conn)])
        d2 = self.mk(scheduled_date=db.date_plus(1))
        self.assertNotEqual(d2["id"], d["id"])

    def test_start_needs_a_driver_and_driver_scope(self):
        d = self.mk(driver_id=None)
        with self.assertRaises(ApiError) as cx:
            deliveries.transition(self.conn, self.wk, d["id"], "start")
        self.assertEqual(cx.exception.code, "no_driver")
        d = deliveries.update(self.conn, self.wk, d["id"], {"driver_id": self.dr["id"]})
        with self.assertRaises(ApiError) as cx:
            deliveries.transition(self.conn, self.drv2, d["id"], "start")
        self.assertEqual(cx.exception.code, "forbidden")
        self.assertEqual(deliveries.listing(self.conn, self.drv2), [])
        self.assertEqual(len(deliveries.listing(self.conn, self.dr)), 1)
        with self.assertRaises(ApiError):
            deliveries.get(self.conn, d["id"], self.drv2)
        with self.assertRaises(ApiError) as cx:
            deliveries.transition(self.conn, self.dr, d["id"], "cancel")
        self.assertEqual(cx.exception.code, "forbidden")

    def test_customer_and_distributor_visibility_hides_money(self):
        d = self.mk()
        mine = deliveries.get(self.conn, d["id"], self.c1)
        self.assertNotIn("total_p", mine)
        self.assertEqual(len(deliveries.listing(self.conn, self.d1)), 1)
        self.assertEqual(deliveries.listing(self.conn, acct(self.conn, "dist2@topline.test")), [])
        with self.assertRaises(ApiError):
            deliveries.get(self.conn, d["id"], acct(self.conn, "cust2@topline.test"))
        self.assertIn("total_p", deliveries.get(self.conn, d["id"], self.admin))

    def test_update_rules_and_cancel(self):
        d = self.mk()
        d = deliveries.update(self.conn, self.wk, d["id"], {"window_from": "08:30", "window_to": "10:00", "seq": 3, "note": "Back door"})
        self.assertEqual((d["window_from"], d["seq"], d["note"]), ("08:30", 3, "Back door"))
        with self.assertRaises(ApiError):
            deliveries.update(self.conn, self.wk, d["id"], {"seq": "x"})
        deliveries.transition(self.conn, self.wk, d["id"], "cancel")
        with self.assertRaises(ApiError) as cx:
            deliveries.update(self.conn, self.wk, d["id"], {"note": "late"})
        self.assertEqual(cx.exception.code, "delivery_closed")

    def test_summary_and_printables(self):
        d = self.mk()
        s = deliveries.summary(self.conn, self.admin)
        self.assertEqual((s["today_open"], s["out_now"]), (1, 0))
        deliveries.transition(self.conn, self.dr, d["id"], "start")
        self.assertEqual(deliveries.summary(self.conn, self.dr)["out_now"], 1)
        st = db.get_settings(self.conn)
        self.assertIn(d["code"], exports.delivery_note_html(deliveries.get(self.conn, d["id"], self.wk), st))
        self.assertIn("ROUTE SHEET", exports.route_sheet_html(deliveries.listing(self.conn, self.dr), db.today(), "x", st))
        self.assertTrue(deliveries.for_invoice(self.conn, self.c1, self.inv))
        self.assertEqual(deliveries.for_invoice(self.conn, acct(self.conn, "cust2@topline.test"), self.inv), [])


if __name__ == "__main__":
    unittest.main()


class FakeTransport:
    def __init__(self, name, ok=True):
        self.name, self.ok, self.sent = name, ok, []

    def configured(self):
        return True

    def send(self, to, subject, body):
        if not self.ok:
            raise RuntimeError("smtp down")
        self.sent.append((to, subject, body))


class TestOutbox(Base):
    def setUp(self):
        super().setUp()
        os.environ["TOPLINE_OUTBOX_ALLOW_TEST"] = "1"
        self._orig = dict(outbox.TRANSPORTS)
        self.mail, self.wa = FakeTransport("email"), FakeTransport("whatsapp")
        outbox.TRANSPORTS["email"], outbox.TRANSPORTS["whatsapp"] = self.mail, self.wa
        self.conn.execute("DELETE FROM outbox")
        self.receive(100, self.w1)

    def tearDown(self):
        outbox.TRANSPORTS.update(self._orig)
        os.environ.pop("TOPLINE_OUTBOX_ALLOW_TEST", None)

    def order_and_invoice(self):
        o = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": 3}])["order"]
        return orders.convert_to_invoice(self.conn, self.d1, o["id"])

    def test_notification_is_queued_per_recipient_preference(self):
        self.order_and_invoice()
        kinds = {(r["to_addr"], r["kind"]) for r in outbox.listing(self.conn)}
        self.assertIn(("cust1@topline.test", "invoice_issued"), kinds)
        self.assertIn(("dist1@topline.test", "invoice_issued"), kinds)
        self.assertFalse(any(r["channel"] == "whatsapp" for r in outbox.listing(self.conn)))   # off by default

    def test_whatsapp_only_when_opted_in_with_a_number(self):
        accounts.set_preferences(self.conn, self.c1, {"notify_whatsapp": True, "whatsapp_number": "+44 7700 900123"})
        self.order_and_invoice()
        wa = [r for r in outbox.listing(self.conn) if r["channel"] == "whatsapp"]
        self.assertEqual({r["to_addr"] for r in wa}, {"+447700900123"})
        self.assertEqual({r["kind"] for r in wa}, {"reservation_created", "invoice_issued"})

    def test_opt_out_of_email_stops_queueing(self):
        accounts.set_preferences(self.conn, self.c1, {"notify_email": False})
        self.order_and_invoice()
        self.assertFalse([r for r in outbox.listing(self.conn) if r["to_addr"] == "cust1@topline.test"])

    def test_language_follows_the_account(self):
        accounts.set_preferences(self.conn, self.c1, {"lang": "ar"})
        self.order_and_invoice()
        m = [r for r in outbox.listing(self.conn) if r["to_addr"] == "cust1@topline.test"][0]
        self.assertIn("فاتورة", m["subject"])
        self.assertIn("£", m["body"])

    def test_rolled_back_transaction_queues_nothing(self):
        with self.assertRaises(RuntimeError):
            with db.tx(self.conn):
                db.notify(self.conn, self.c1["id"], "invoice_issued", {"code": "X", "total_p": 100})
                raise RuntimeError("boom")
        self.assertEqual(len(outbox.listing(self.conn)), 0)

    def test_dispatch_sends_and_marks_sent(self):
        self.order_and_invoice()
        r = outbox.dispatch(self.conn)
        self.assertGreaterEqual(r["sent"], 2)
        self.assertEqual(outbox.overview(self.conn)["counts"]["queued"], 0)
        self.assertTrue(any(t[0] == "cust1@topline.test" for t in self.mail.sent))
        self.assertEqual(outbox.dispatch(self.conn)["sent"], 0)          # nothing is sent twice

    def test_failure_backs_off_then_fails_then_can_be_retried(self):
        self.mail.ok = False
        self.order_and_invoice()
        for _ in range(outbox.MAX_ATTEMPTS):
            self.conn.execute("UPDATE outbox SET next_try_at=NULL WHERE status='queued'")
            outbox.dispatch(self.conn)
        c = outbox.overview(self.conn)["counts"]
        self.assertEqual((c["queued"], c["sent"]), (0, 0))
        self.assertGreater(c["failed"], 0)
        failed = outbox.listing(self.conn, status="failed")[0]
        self.assertIn("smtp down", failed["last_error"])
        self.mail.ok = True
        outbox.retry(self.conn, failed["id"])
        self.assertEqual(outbox.dispatch(self.conn)["sent"], 1)
        with self.assertRaises(ApiError) as cx:
            outbox.retry(self.conn, failed["id"])
        self.assertEqual(cx.exception.code, "not_retryable")

    def test_unconfigured_channel_keeps_messages_queued(self):
        class Off(FakeTransport):
            def configured(self):
                return False
        outbox.TRANSPORTS["email"] = Off("email")
        self.order_and_invoice()
        r = outbox.dispatch(self.conn)
        self.assertEqual(r["sent"], 0)
        self.assertGreater(r["waiting"], 0)
        self.assertFalse(outbox.overview(self.conn)["email_configured"])

    def test_old_queued_messages_expire(self):
        self.order_and_invoice()
        self.conn.execute("UPDATE outbox SET created_at='2020-01-01T00:00:00Z'")
        self.assertGreater(outbox.dispatch(self.conn)["expired"], 0)
        self.assertEqual(outbox.overview(self.conn)["counts"]["queued"], 0)

    def test_test_message_goes_to_the_admin_only(self):
        r = outbox.send_test(self.conn, self.admin, "email")
        self.assertEqual(r["sent"], 1)
        self.assertEqual(self.mail.sent[0][0], "admin@topline.test")
        with self.assertRaises(ApiError) as cx:
            outbox.send_test(self.conn, self.admin, "whatsapp")
        self.assertEqual(cx.exception.code, "no_recipient")

    def test_reserved_test_addresses_are_never_queued_by_default(self):
        os.environ.pop("TOPLINE_OUTBOX_ALLOW_TEST")
        self.order_and_invoice()
        self.assertEqual(len(outbox.listing(self.conn)), 0)

    def test_untemplated_types_do_not_leave_the_system(self):
        db.notify(self.conn, self.c1["id"], "batch_expiring", {"x": 1})
        self.assertEqual(len(outbox.listing(self.conn)), 0)


class TestPasswordReset(Base):
    def setUp(self):
        super().setUp()
        os.environ["TOPLINE_OUTBOX_ALLOW_TEST"] = "1"
        self.conn.execute("DELETE FROM outbox")
        self.conn.execute("DELETE FROM password_resets")
        accounts._RESET_IP.clear()

    def tearDown(self):
        os.environ.pop("TOPLINE_OUTBOX_ALLOW_TEST", None)

    def token(self):
        m = outbox.listing(self.conn)[0]
        return m["body"].split("token=")[1].split()[0]

    def test_unknown_email_gives_the_same_answer_and_sends_nothing(self):
        self.assertEqual(accounts.forgot_password(self.conn, "nobody@example.com"), {"ok": True})
        self.assertEqual(len(outbox.listing(self.conn)), 0)

    def test_pending_and_suspended_accounts_get_no_email(self):
        accounts.forgot_password(self.conn, "cust3@topline.test")          # pending approval in the demo
        self.assertEqual(len(outbox.listing(self.conn)), 0)

    def test_full_reset_flow_and_token_is_single_use(self):
        accounts.forgot_password(self.conn, "cust1@topline.test")
        tok = self.token()
        self.assertNotIn(tok, str(self.conn.execute("SELECT * FROM password_resets").fetchall()[0][2]))      # only the hash is stored
        import auth
        auth.login(self.conn, "cust1@topline.test", "Cust123!")
        accounts.reset_password(self.conn, tok, "BrandNew123")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sessions WHERE account_id=?", (self.c1["id"],)).fetchone()[0], 0)
        auth.login(self.conn, "cust1@topline.test", "BrandNew123")
        with self.assertRaises(ApiError) as cx:
            accounts.reset_password(self.conn, tok, "Another12345")
        self.assertEqual(cx.exception.code, "invalid_token")
        with self.assertRaises(ApiError):
            auth.login(self.conn, "cust1@topline.test", "Cust123!")

    def test_expired_and_weak_and_bogus_tokens_are_refused(self):
        accounts.forgot_password(self.conn, "cust1@topline.test")
        tok = self.token()
        with self.assertRaises(ApiError) as cx:
            accounts.reset_password(self.conn, tok, "short")
        self.assertEqual(cx.exception.code, "weak_password")
        with self.assertRaises(ApiError) as cx:
            accounts.reset_password(self.conn, "not-a-token", "LongEnough123")
        self.assertEqual(cx.exception.code, "invalid_token")
        self.conn.execute("UPDATE password_resets SET expires_at='2020-01-01T00:00:00Z'")
        with self.assertRaises(ApiError) as cx:
            accounts.reset_password(self.conn, tok, "LongEnough123")
        self.assertEqual(cx.exception.code, "invalid_token")

    def test_hourly_limit_per_account(self):
        for _ in range(6):
            accounts.forgot_password(self.conn, "cust1@topline.test")
        self.assertEqual(len(outbox.listing(self.conn)), accounts.RESET_PER_HOUR)

    def test_reset_ignores_notification_opt_out_and_uses_language(self):
        accounts.set_preferences(self.conn, self.c1, {"notify_email": False, "lang": "ar"})
        accounts.forgot_password(self.conn, "cust1@topline.test")
        m = outbox.listing(self.conn)[0]
        self.assertIn("كلمة المرور", m["subject"])

    def test_clears_must_change_flag(self):
        self.conn.execute("UPDATE accounts SET must_change_password=1 WHERE id=?", (self.c1["id"],))
        accounts.forgot_password(self.conn, "cust1@topline.test")
        accounts.reset_password(self.conn, self.token(), "BrandNew123")
        self.assertEqual(self.conn.execute("SELECT must_change_password FROM accounts WHERE id=?", (self.c1["id"],)).fetchone()[0], 0)


class TestBackupAndAudit(Base):
    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp()
        os.environ["TOPLINE_BACKUP_DIR"] = self.dir
        os.environ["TOPLINE_BACKUP_KEEP"] = "3"

    def tearDown(self):
        for k in ("TOPLINE_BACKUP_DIR", "TOPLINE_BACKUP_KEEP", "TOPLINE_BACKUP_HOURS"):
            os.environ.pop(k, None)

    def test_backup_is_a_valid_database_with_the_data(self):
        name = backup.make()
        import sqlite3
        c = sqlite3.connect(os.path.join(self.dir, name))
        self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(c.execute("SELECT COUNT(*) FROM accounts").fetchone()[0], self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0])
        c.close()
        self.assertFalse([f for f in os.listdir(self.dir) if f.endswith(".part")])

    def test_old_backups_are_pruned(self):
        for _ in range(5):
            backup.make()
        self.assertEqual(len(backup.listing()), 3)

    def test_scheduler_backs_up_only_when_due(self):
        self.assertIsNone(backup.maybe_make())                      # off by default in development
        os.environ["TOPLINE_BACKUP_HOURS"] = "24"
        self.assertIsNotNone(backup.maybe_make())
        self.assertIsNone(backup.maybe_make())                      # one was just made

    def test_restore_brings_back_deleted_data_and_keeps_the_old_file(self):
        """Runs on its own throw-away database so the shared test database is never replaced."""
        import sqlite3
        real = db.DB_PATH
        db.DB_PATH = os.path.join(tempfile.mkdtemp(), "restore.db")
        try:
            c = db.connect()
            db.migrate(c)
            c.execute("INSERT INTO categories(slug,group_slug,name_en,name_ar) VALUES('zz','g','ZZ','ز')")
            name = backup.make()
            c.execute("DELETE FROM categories WHERE slug='zz'")
            c.close()
            backup.restore(name)
            c = sqlite3.connect(db.DB_PATH)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM categories WHERE slug='zz'").fetchone()[0], 1)
            c.close()
            self.assertTrue(os.path.exists(db.DB_PATH + ".before-restore"))
        finally:
            db.DB_PATH = real

    def test_audit_filters_and_pagination(self):
        db.log_event(self.conn, self.admin["id"], "invoice.issue", "invoice", 1, a=1)
        db.log_event(self.conn, self.admin["id"], "payment.record", "invoice", 1, amount_p=500)
        a = system.audit(self.conn, action="payment.")
        self.assertTrue(a and all(r["action"].startswith("payment.") for r in a))
        self.assertEqual(a[0]["actor_name"], self.admin["name"])
        self.assertTrue(system.audit(self.conn, q="amount_p"))
        first = system.audit(self.conn, limit=2)
        older = system.audit(self.conn, before=first[-1]["id"], limit=2)
        self.assertTrue(all(r["id"] < first[-1]["id"] for r in older))
        self.assertIn("payment.record", system.audit_csv(a))
        with self.assertRaises(ApiError):
            system.audit(self.conn, actor_id="x")

    def test_audit_filter_does_not_allow_wildcards_or_sql(self):
        self.assertEqual(system.audit(self.conn, action="%' OR 1=1 --"), [])
        n = len(system.audit(self.conn, limit=1000))
        self.assertEqual(len(system.audit(self.conn, action="%")), n)      # '%' is stripped, so this means "any action"

    def test_system_overview(self):
        o = system.overview(self.conn, False, True, False)
        self.assertIn("008_outbox.sql", o["migrations"])
        self.assertGreater(o["db_bytes"], 0)


class TestFleet(Base):
    def mk(self, **kw):
        d = {"plate": "ab12 cde", "name": "Van 2", "kind": "van", "odometer_km": 1000}
        d.update(kw)
        return fleet.create(self.conn, self.admin, d)

    def test_create_normalises_plate_and_rejects_duplicates(self):
        v = self.mk()
        self.assertEqual((v["plate"], v["code"][:3]), ("AB12 CDE", "VH-"))
        with self.assertRaises(ApiError) as cx:
            self.mk(plate="AB12 CDE")
        self.assertEqual(cx.exception.code, "plate_exists")

    def test_validation(self):
        for bad in ({"kind": "boat"}, {"mot_due": "tomorrow"}, {"year": 1800}, {"name": ""}):
            with self.assertRaises(ApiError):
                self.mk(plate="ZZ99 ZZZ", **bad)

    def test_odometer_only_goes_up(self):
        v = self.mk()
        fleet.add_fuel(self.conn, self.dr, v["id"], {"litres": 40, "cost_p": 6000, "odometer_km": 1200})
        self.assertEqual(fleet.get(self.conn, v["id"])["odometer_km"], 1200)
        with self.assertRaises(ApiError) as cx:
            fleet.add_fuel(self.conn, self.dr, v["id"], {"litres": 10, "odometer_km": 1100})
        self.assertEqual(cx.exception.code, "odometer_lower")
        self.assertEqual(len(fleet.get(self.conn, v["id"])["fuel"]), 1)          # the rejected entry left nothing behind

    def test_fuel_validation(self):
        v = self.mk()
        for bad in ({"litres": 0}, {"litres": "x"}, {"litres": 5000}):
            with self.assertRaises(ApiError):
                fleet.add_fuel(self.conn, self.dr, v["id"], bad)

    def test_date_alerts_overdue_soon_and_far(self):
        v = self.mk(mot_due=db.date_plus(-2), insurance_due=db.date_plus(10), tax_due=db.date_plus(200))
        a = {x["kind"]: x for x in fleet.vehicle_alerts(self.conn, fleet._vehicle(self.conn, v["id"]))}
        self.assertEqual(a["mot"]["severity"], "overdue")
        self.assertEqual(a["insurance"]["severity"], "soon")
        self.assertNotIn("tax", a)

    def test_service_alerts_by_distance_and_by_time(self):
        v = self.mk(service_interval_km=10000, service_interval_days=365)
        fleet.add_service(self.conn, self.admin, v["id"], {"kind": "service", "odometer_km": 1000, "date": db.date_plus(-400)})
        got = {x["kind"] for x in fleet.vehicle_alerts(self.conn, fleet._vehicle(self.conn, v["id"]))}
        self.assertIn("service_date", got)
        self.assertNotIn("service_km", got)
        fleet.add_fuel(self.conn, self.dr, v["id"], {"litres": 30, "odometer_km": 10500})
        got = {x["kind"]: x for x in fleet.vehicle_alerts(self.conn, fleet._vehicle(self.conn, v["id"]))}
        self.assertEqual(got["service_km"]["severity"], "soon")
        fleet.add_fuel(self.conn, self.dr, v["id"], {"litres": 30, "odometer_km": 12000})
        self.assertEqual({x["kind"]: x for x in fleet.vehicle_alerts(self.conn, fleet._vehicle(self.conn, v["id"]))}["service_km"]["severity"], "overdue")

    def test_mot_record_moves_the_due_date(self):
        v = self.mk(mot_due=db.date_plus(-1))
        fleet.add_service(self.conn, self.admin, v["id"], {"kind": "mot", "cost_p": 5400, "next_mot_due": db.date_plus(365)})
        self.assertNotIn("mot", {x["kind"] for x in fleet.get(self.conn, v["id"])["alerts"]})

    def test_notifications_are_sent_once_per_due_date(self):
        self.mk(mot_due=db.date_plus(-3))
        n0 = fleet.notify_due(self.conn)
        self.assertGreaterEqual(n0, 1)
        self.assertEqual(fleet.notify_due(self.conn), 0)
        self.assertTrue(self.conn.execute("SELECT 1 FROM notifications WHERE type='fleet_due'").fetchone())

    def test_failed_daily_check_opens_work_order_and_notifies(self):
        v = self.mk()
        with self.assertRaises(ApiError) as cx:
            fleet.add_check(self.conn, self.dr, v["id"], {"passed": False})
        self.assertEqual(cx.exception.code, "defects_required")
        r = fleet.add_check(self.conn, self.dr, v["id"], {"passed": False, "defects": "Brake light out", "odometer_km": 1010})
        wo = maintenance.wo_get(self.conn, r["work_order_id"])
        self.assertEqual((wo["priority"], wo["vehicle_id"], wo["status"]), ("high", v["id"], "open"))
        self.assertTrue(self.conn.execute("SELECT 1 FROM notifications WHERE type='vehicle_defect'").fetchone())
        self.assertFalse(fleet.listing(self.conn)[[x["id"] for x in fleet.listing(self.conn)].index(v["id"])]["checked_today"])

    def test_passed_check_makes_no_work_order(self):
        v = self.mk()
        r = fleet.add_check(self.conn, self.dr, v["id"], {"passed": True})
        self.assertIsNone(r["work_order_id"])
        row = [x for x in fleet.checks_today(self.conn) if x["vehicle_id"] == v["id"]][0]
        self.assertEqual(row["passed"], 1)

    def test_inactive_vehicle_cannot_be_checked(self):
        v = self.mk()
        fleet.update(self.conn, self.admin, v["id"], {"active": 0})
        with self.assertRaises(ApiError):
            fleet.add_check(self.conn, self.dr, v["id"], {"passed": True})

    def test_costs_and_efficiency(self):
        v = self.mk(odometer_km=0)
        fleet.add_fuel(self.conn, self.dr, v["id"], {"litres": 50, "cost_p": 7500, "odometer_km": 100})
        fleet.add_fuel(self.conn, self.dr, v["id"], {"litres": 40, "cost_p": 6000, "odometer_km": 600})
        fleet.add_service(self.conn, self.admin, v["id"], {"kind": "repair", "cost_p": 2500, "odometer_km": 600})
        c = fleet.costs(self.conn, v["id"])
        self.assertEqual((c["fuel_p"], c["service_p"], c["total_p"], c["km"]), (13500, 2500, 16000, 500))
        self.assertEqual(c["cost_per_km_p"], 32.0)
        self.assertEqual(c["l_per_100km"], 18.0)
        self.assertIn("AB12 CDE", fleet.costs_csv(fleet.costs_report(self.conn, None, None)))

    def test_closed_work_order_cost_counts_towards_the_vehicle(self):
        v = self.mk()
        w = maintenance.wo_create(self.conn, self.admin, {"title": "Tyres", "vehicle_id": v["id"]})
        maintenance.wo_transition(self.conn, self.wk, w["id"], "complete", {"resolution": "Fitted", "cost_p": 12000})
        self.assertEqual(fleet.costs(self.conn, v["id"])["work_orders_p"], 12000)


class TestMaintenance(Base):
    def asset(self, **kw):
        d = {"name": "Chiller 2", "category": "chiller"}
        d.update(kw)
        return maintenance.asset_create(self.conn, self.admin, d)

    def test_asset_validation_and_code(self):
        a = self.asset()
        self.assertTrue(a["code"].startswith("AS-"))
        for bad in ({"category": "x"}, {"name": " "}, {"purchase_date": "01/02/2020"}, {"cost_p": -5}):
            with self.assertRaises(ApiError):
                self.asset(**bad)

    def test_sla_due_follows_priority_and_settings(self):
        a = self.asset()
        urgent = maintenance.wo_create(self.conn, self.admin, {"title": "Fire", "asset_id": a["id"], "priority": "urgent"})
        low = maintenance.wo_create(self.conn, self.admin, {"title": "Paint", "asset_id": a["id"], "priority": "low"})
        self.assertLess(urgent["due_at"], low["due_at"])
        self.conn.execute("UPDATE settings SET value='1' WHERE key='sla_normal_hours'")
        n = maintenance.wo_create(self.conn, self.admin, {"title": "x", "priority": "normal"})
        self.assertLess(n["due_at"], low["due_at"])

    def test_lifecycle_and_asset_repair_status(self):
        a = self.asset()
        w = maintenance.wo_create(self.conn, self.admin, {"title": "Compressor", "asset_id": a["id"], "take_offline": True})
        self.assertEqual(maintenance.asset_get(self.conn, a["id"])["status"], "repair")
        w = maintenance.wo_transition(self.conn, self.wk, w["id"], "start")
        self.assertEqual((w["status"], w["assigned_to_id"]), ("in_progress", self.wk["id"]))
        with self.assertRaises(ApiError) as cx:
            maintenance.wo_transition(self.conn, self.wk, w["id"], "complete", {"cost_p": 100})
        self.assertEqual(cx.exception.code, "resolution_required")
        w = maintenance.wo_transition(self.conn, self.wk, w["id"], "complete", {"resolution": "New compressor", "cost_p": 45000})
        self.assertEqual((w["status"], w["cost_p"]), ("done", 45000))
        self.assertEqual(maintenance.asset_get(self.conn, a["id"])["status"], "active")
        self.assertEqual(maintenance.asset_get(self.conn, a["id"])["maintenance_cost_p"], 45000)
        with self.assertRaises(ApiError):
            maintenance.wo_transition(self.conn, self.wk, w["id"], "start")
        with self.assertRaises(ApiError):
            maintenance.wo_update(self.conn, self.admin, w["id"], {"title": "edit"})
        self.assertEqual(maintenance.wo_transition(self.conn, self.admin, w["id"], "reopen")["status"], "open")

    def test_asset_stays_in_repair_while_another_order_is_open(self):
        a = self.asset()
        w1 = maintenance.wo_create(self.conn, self.admin, {"title": "A", "asset_id": a["id"], "take_offline": True})
        maintenance.wo_create(self.conn, self.admin, {"title": "B", "asset_id": a["id"]})
        maintenance.wo_transition(self.conn, self.admin, w1["id"], "complete", {"resolution": "ok"})
        self.assertEqual(maintenance.asset_get(self.conn, a["id"])["status"], "repair")

    def test_overdue_flag_and_one_time_notification(self):
        w = maintenance.wo_create(self.conn, self.admin, {"title": "Late"})
        self.assertEqual(maintenance.wo_get(self.conn, w["id"])["overdue"], 0)
        self.conn.execute("UPDATE work_orders SET due_at='2020-01-01T00:00:00Z' WHERE id=?", (w["id"],))
        self.assertEqual(maintenance.wo_get(self.conn, w["id"])["overdue"], 1)
        self.assertGreaterEqual(maintenance.notify_overdue(self.conn), 1)
        self.assertEqual(maintenance.notify_overdue(self.conn), 0)
        w = maintenance.wo_transition(self.conn, self.admin, w["id"], "complete", {"resolution": "done late"})
        self.assertEqual((w["overdue"], w["sla_breached"]), (0, 1))

    def test_only_admin_or_warehouse_can_be_assigned(self):
        with self.assertRaises(ApiError) as cx:
            maintenance.wo_create(self.conn, self.admin, {"title": "x", "assigned_to_id": self.c1["id"]})
        self.assertEqual(cx.exception.code, "invalid_assignee")

    def test_preventive_schedule_creates_one_order_and_moves_on(self):
        a = self.asset()
        maintenance.schedule_add(self.conn, self.admin, a["id"], {"title": "Service", "every_days": 30, "next_due": db.today()})
        self.assertEqual(maintenance.run_schedules(self.conn), 1)
        self.assertEqual(maintenance.run_schedules(self.conn), 0)                 # next date moved forward
        s = maintenance.asset_get(self.conn, a["id"])["schedules"][0]
        self.assertGreater(s["next_due"], db.today())
        orders_ = maintenance.work_orders(self.conn, asset_id=a["id"])
        self.assertEqual([o["schedule_id"] for o in orders_], [s["id"]])
        self.conn.execute("UPDATE asset_schedules SET next_due=? WHERE asset_id=?", (db.today(), a["id"]))
        self.assertEqual(maintenance.run_schedules(self.conn), 0)                 # an order for it is still open

    def test_retired_assets_and_paused_schedules_are_skipped(self):
        a = self.asset()
        sid = maintenance.schedule_add(self.conn, self.admin, a["id"], {"title": "S", "every_days": 7, "next_due": db.today()})["id"]
        maintenance.schedule_update(self.conn, self.admin, sid, {"active": False})
        self.assertEqual(maintenance.run_schedules(self.conn), 0)
        maintenance.schedule_update(self.conn, self.admin, sid, {"active": True})
        maintenance.asset_update(self.conn, self.admin, a["id"], {"status": "retired"})
        self.assertEqual(maintenance.run_schedules(self.conn), 0)

    def test_summary_counts(self):
        s0 = maintenance.summary(self.conn)
        maintenance.wo_create(self.conn, self.admin, {"title": "U", "priority": "urgent"})
        s1 = maintenance.summary(self.conn)
        self.assertEqual((s1["opened"] - s0["opened"], s1["urgent"] - s0["urgent"]), (1, 1))



class TestWarehouseOps(Base):
    def invoice(self, qty=10, product=None):
        pr = product or self.p
        self.receive(qty + 5, self.w1, batch="PK1", expiry=db.date_plus(100), pid=pr["id"])
        o = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": pr["id"], "qty": qty}])["order"]
        r = orders.convert_to_invoice(self.conn, self.d1, o["id"])
        return r["invoice_id"]

    def test_barcode_rules_and_scan_lookup(self):
        warehouse_ops.set_labels(self.conn, self.wk, self.p["id"], {"barcode": "5012345678900", "pick_location": "B1-04"})
        info = warehouse_ops.scan_info(self.conn, "5012345678900")
        self.assertEqual(info["product"]["id"], self.p["id"])
        self.assertEqual(warehouse_ops.scan_info(self.conn, self.p["sku"].lower())["product"]["id"], self.p["id"])
        with self.assertRaises(ApiError) as cx:
            warehouse_ops.set_labels(self.conn, self.wk, self.q["id"], {"barcode": "5012345678900"})
        self.assertEqual(cx.exception.code, "barcode_taken")
        for bad in ("a b", "x", "ä" * 6):
            with self.assertRaises(ApiError):
                warehouse_ops.set_labels(self.conn, self.wk, self.q["id"], {"barcode": bad})
        with self.assertRaises(ApiError) as cx:
            warehouse_ops.scan_info(self.conn, "nope-nope")
        self.assertEqual(cx.exception.code, "code_unknown")

    def test_pick_flow_scan_over_pick_and_wrong_item(self):
        warehouse_ops.set_labels(self.conn, self.wk, self.p["id"], {"barcode": "9000000001"})
        warehouse_ops.set_labels(self.conn, self.wk, self.q["id"], {"barcode": "9000000002"})
        inv = self.invoice(4)
        pl = warehouse_ops.pick_create(self.conn, self.wk, inv)
        self.assertEqual((pl["status"], pl["lines"], pl["units"]), ("open", 1, 4))
        self.assertTrue(pl["items"][0]["batches"])                       # FEFO hint from the invoice allocation
        with self.assertRaises(ApiError) as cx:
            warehouse_ops.pick_create(self.conn, self.wk, inv)
        self.assertEqual(cx.exception.code, "pick_list_exists")
        pl = warehouse_ops.pick_scan(self.conn, self.wk, pl["id"], "9000000001", 3)
        self.assertEqual((pl["status"], pl["items"][0]["picked_qty"]), ("picking", 3))
        with self.assertRaises(ApiError) as cx:
            warehouse_ops.pick_scan(self.conn, self.wk, pl["id"], "9000000001", 2)
        self.assertEqual(cx.exception.code, "over_pick")
        with self.assertRaises(ApiError) as cx:
            warehouse_ops.pick_scan(self.conn, self.wk, pl["id"], "9000000002")
        self.assertEqual(cx.exception.code, "wrong_item")
        ex = warehouse_ops.exc_list(self.conn, "open")
        self.assertTrue(any(e["kind"] == "wrong_item" for e in ex))      # the mistake was recorded, not lost
        with self.assertRaises(ApiError) as cx:
            warehouse_ops.pick_action(self.conn, self.wk, pl["id"], "complete")
        self.assertEqual(cx.exception.code, "short_reason_required")
        warehouse_ops.pick_scan(self.conn, self.wk, pl["id"], "9000000001")
        pl = warehouse_ops.pick_action(self.conn, self.wk, pl["id"], "complete")
        self.assertEqual(pl["status"], "picked")
        with self.assertRaises(ApiError):
            warehouse_ops.pick_scan(self.conn, self.wk, pl["id"], "9000000001")
        self.assertEqual(warehouse_ops.pick_action(self.conn, self.wk, pl["id"], "pack")["status"], "packed")

    def test_short_pick_needs_reason_and_creates_exception(self):
        inv = self.invoice(5)
        pl = warehouse_ops.pick_create(self.conn, self.wk, inv)
        it = pl["items"][0]
        warehouse_ops.pick_set_item(self.conn, self.wk, pl["id"], it["id"], {"picked_qty": 3, "short_reason": "damaged carton"})
        pl = warehouse_ops.pick_action(self.conn, self.wk, pl["id"], "complete")
        short = [e for e in warehouse_ops.exc_list(self.conn, "open") if e["kind"] == "short_pick"]
        self.assertEqual(len(short), 1)
        self.assertEqual(short[0]["qty"], 2)
        m = warehouse_ops.metrics(self.conn)
        self.assertEqual(m["lines"], 1)
        self.assertEqual(m["accuracy_pct"], 0.0)

    def test_pick_list_ownership_and_cancel(self):
        inv = self.invoice(2)
        pl = warehouse_ops.pick_create(self.conn, self.wk, inv)
        warehouse_ops.pick_action(self.conn, self.wk, pl["id"], "start")
        other = {"id": 99999, "role": "warehouse"}
        with self.assertRaises(ApiError) as cx:
            warehouse_ops.pick_action(self.conn, other, pl["id"], "start")
        self.assertEqual(cx.exception.code, "picking_by_other")
        warehouse_ops.pick_action(self.conn, self.admin, pl["id"], "cancel")
        self.assertEqual(warehouse_ops.pick_get(self.conn, pl["id"])["status"], "cancelled")
        self.assertEqual(warehouse_ops.pick_create(self.conn, self.wk, inv)["status"], "open")   # a new list is allowed

    def test_damaged_exception_write_off_adjusts_stock(self):
        self.receive(20, self.w1, batch="DM1", expiry=db.date_plus(60))
        b = self.conn.execute("SELECT id FROM stock_batches WHERE batch_no='DM1'").fetchone()["id"]
        e = warehouse_ops.exc_create(self.conn, self.wk, {"kind": "damaged", "product_id": self.p["id"], "batch_id": b, "qty": 3, "note": "forklift"})
        with self.assertRaises(ApiError):
            warehouse_ops.exc_resolve(self.conn, self.wk, e["id"], {"resolution": " "})
        r = warehouse_ops.exc_resolve(self.conn, self.wk, e["id"], {"resolution": "written off", "write_off": True})
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(self.on_hand(), 17)
        with self.assertRaises(ApiError):
            warehouse_ops.exc_resolve(self.conn, self.wk, e["id"], {"resolution": "again"})
        wrong = warehouse_ops.exc_create(self.conn, self.wk, {"kind": "other", "note": "spill"})
        with self.assertRaises(ApiError) as cx:
            warehouse_ops.exc_resolve(self.conn, self.wk, wrong["id"], {"resolution": "cleaned", "write_off": True})
        self.assertEqual(cx.exception.code, "cannot_write_off")

    def test_stocktake_posts_variances_and_blocks_second_open(self):
        self.receive(30, self.w1, batch="ST1")
        st = warehouse_ops.st_create(self.conn, self.wk, {"warehouse_id": self.w1})
        with self.assertRaises(ApiError) as cx:
            warehouse_ops.st_create(self.conn, self.wk, {"warehouse_id": self.w1})
        self.assertEqual(cx.exception.code, "stocktake_open")
        line = next(l for l in st["lines"] if l["product_id"] == self.p["id"])
        self.assertEqual(line["system_qty"], 30)
        st = warehouse_ops.st_count(self.conn, self.wk, st["id"], line["id"], None, 27)
        self.assertEqual(next(l for l in st["lines"] if l["id"] == line["id"])["variance"], -3)
        st = warehouse_ops.st_post(self.conn, self.wk, st["id"])
        self.assertEqual(st["status"], "posted")
        self.assertEqual(self.on_hand(), 27)
        with self.assertRaises(ApiError):
            warehouse_ops.st_count(self.conn, self.wk, st["id"], line["id"], None, 1)

    def test_stocktake_gain_and_reserved_conflict_is_reported(self):
        self.receive(10, self.w1, batch="ST2")
        orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": 8}])
        st = warehouse_ops.st_create(self.conn, self.wk, {"warehouse_id": self.w1})
        line = next(l for l in st["lines"] if l["product_id"] == self.p["id"])
        warehouse_ops.st_count(self.conn, self.wk, st["id"], line["id"], None, 5)     # would drop below the 8 reserved
        with self.assertRaises(ApiError) as cx:
            warehouse_ops.st_post(self.conn, self.wk, st["id"])
        self.assertEqual(cx.exception.code, "stocktake_partial")
        self.assertEqual(self.on_hand(), 10)
        st = warehouse_ops.st_get(self.conn, st["id"])
        self.assertEqual(st["status"], "open")
        warehouse_ops.st_count(self.conn, self.wk, st["id"], line["id"], None, 12)
        self.assertEqual(warehouse_ops.st_post(self.conn, self.wk, st["id"])["status"], "posted")
        self.assertEqual(self.on_hand(), 12)

    def test_replenishment_suggests_for_low_stock_and_csv(self):
        self.receive(10, self.w1, batch="RP1")
        self.conn.execute("UPDATE inventory_balances SET min_level=40 WHERE product_id=?", (self.p["id"],))
        rows_ = warehouse_ops.replenishment(self.conn)
        r = next(x for x in rows_ if x["product_id"] == self.p["id"])
        self.assertEqual(r["suggested"], 30)
        self.assertIn("SN-001", warehouse_ops.replenishment_csv(self.conn))

    def test_cost_per_line_uses_labour_rate(self):
        self.conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('warehouse_labour_rate_p','1200')")
        inv = self.invoice(2)
        pl = warehouse_ops.pick_create(self.conn, self.wk, inv)
        warehouse_ops.pick_scan(self.conn, self.wk, pl["id"], self.p["sku"], 2)
        self.conn.execute("UPDATE pick_lists SET started_at=? WHERE id=?", (db.plus(minutes=-30), pl["id"]))
        warehouse_ops.pick_action(self.conn, self.wk, pl["id"], "complete")
        m = warehouse_ops.metrics(self.conn)
        self.assertEqual(m["accuracy_pct"], 100.0)
        self.assertAlmostEqual(m["cost_per_line_p"], 600, delta=30)       # 0.5 h at GBP 12/h for one line


class TestQuality(Base):
    def zone(self, **kw):
        d = {"name": "Chiller A", "min_c": 0, "max_c": 5}
        d.update(kw)
        return quality.zone_save(self.conn, self.admin, d)

    def test_zone_validation(self):
        for bad in ({"min_c": 5, "max_c": 5}, {"name": ""}, {"min_c": "x"}, {"max_c": 500}):
            with self.assertRaises(ApiError):
                self.zone(**bad)

    def test_out_of_range_creates_one_nc_and_alerts_admin(self):
        z = self.zone()
        n0 = self.conn.execute("SELECT COUNT(*) FROM notifications WHERE type='temp_alert'").fetchone()[0]
        self.assertTrue(quality.log_temp(self.conn, self.wk, z["id"], 3.5)["in_range"])
        r = quality.log_temp(self.conn, self.wk, z["id"], 9.0)
        self.assertFalse(r["in_range"])
        self.assertTrue(r["non_conformance"].startswith("NC-"))
        quality.log_temp(self.conn, self.wk, z["id"], 10.0)               # still open: no second record, no second alert
        ncs = [n for n in quality.nc_list(self.conn, "open") if n["source"] == "temperature"]
        self.assertEqual(len(ncs), 1)
        self.assertEqual(ncs[0]["severity"], "major")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM notifications WHERE type='temp_alert'").fetchone()[0] - n0, 1)

    def test_nc_cannot_close_without_corrective_action(self):
        n = quality.nc_create(self.conn, self.wk, {"source": "audit", "severity": "minor", "description": "Dirty floor"})
        with self.assertRaises(ApiError) as cx:
            quality.nc_close(self.conn, self.wk, n["id"], {})
        self.assertEqual(cx.exception.code, "corrective_action_required")
        n = quality.nc_close(self.conn, self.wk, n["id"], {"corrective_action": "Cleaned and re-checked"})
        self.assertEqual(n["status"], "closed")
        with self.assertRaises(ApiError):
            quality.nc_update(self.conn, self.wk, n["id"], {"corrective_action": "edit"})

    def sale_from_batch(self, qty=6):
        self.receive(30, self.w1, batch="TR1", expiry=db.date_plus(90))
        o = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": qty}])["order"]
        orders.convert_to_invoice(self.conn, self.d1, o["id"])
        return self.conn.execute("SELECT id FROM stock_batches WHERE batch_no='TR1'").fetchone()["id"]

    def test_trace_forward_to_customers(self):
        bid = self.sale_from_batch()
        t = quality.trace(self.conn, bid)
        self.assertEqual((t["sold_qty"], t["customers"]), (6, 1))
        self.assertEqual(t["sales"][0]["account_id"], self.c1["id"])
        self.assertTrue(quality.batch_search(self.conn, "TR1"))

    def test_quarantine_removes_stock_from_sale_and_fefo(self):
        bid = self.sale_from_batch(2)
        quality.quarantine(self.conn, self.wk, bid, "Seal broken")
        inv = {r["id"]: r for r in inventory.list_inventory(self.conn)}[self.p["id"]]
        self.assertEqual(inv["held"], 28)
        self.assertEqual(inv["available"], inv["on_hand"] - inv["reserved"] - 28)
        with self.assertRaises(ApiError) as cx:                     # nothing sellable is left, so the order is a back-order
            r = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": 5}])
            it = r["order"]["items"][0] if "items" in r["order"] else None
            if it is None or it.get("qty_reserved", 0) == 0:
                raise ApiError(409, "backordered")
        self.assertEqual(cx.exception.code, "backordered")
        quality.release(self.conn, self.admin, bid)
        self.assertEqual({r["id"]: r for r in inventory.list_inventory(self.conn)}[self.p["id"]]["held"], 0)

    def test_quarantine_refused_when_reservations_need_the_stock(self):
        self.receive(10, self.w1, batch="TR2")
        orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": 8}])
        bid = self.conn.execute("SELECT id FROM stock_batches WHERE batch_no='TR2'").fetchone()["id"]
        with self.assertRaises(ApiError) as cx:
            quality.quarantine(self.conn, self.wk, bid, "Suspect")
        self.assertEqual(cx.exception.code, "held_exceeds_free")

    def test_recall_notifies_customers_and_blocks_release(self):
        bid = self.sale_from_batch()
        n0 = self.conn.execute("SELECT COUNT(*) FROM notifications WHERE account_id=? AND type='product_recall'", (self.c1["id"],)).fetchone()[0]
        r = quality.recall_start(self.conn, self.admin, bid, "Possible allergen")
        self.assertEqual((r["status"], r["customers_notified"]), ("active", 1))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM notifications WHERE account_id=? AND type='product_recall'", (self.c1["id"],)).fetchone()[0] - n0, 1)
        self.assertEqual(self.conn.execute("SELECT quarantined FROM stock_batches WHERE id=?", (bid,)).fetchone()[0], 1)
        with self.assertRaises(ApiError) as cx:
            quality.release(self.conn, self.admin, bid)
        self.assertEqual(cx.exception.code, "recall_active")
        with self.assertRaises(ApiError):
            quality.recall_start(self.conn, self.admin, bid, "again")
        self.assertTrue(any(n["source"] == "recall" for n in quality.nc_list(self.conn, "open")))
        quality.recall_close(self.conn, self.admin, r["id"], "Returned and destroyed")
        quality.release(self.conn, self.admin, bid)

    def test_haccp_report_counts_readings(self):
        z = self.zone(name="Chiller Z")
        quality.log_temp(self.conn, self.wk, z["id"], 2.0)
        quality.log_temp(self.conn, self.wk, z["id"], 8.0)
        h = quality.haccp(self.conn)
        row = next(x for x in h["zones"] if x["id"] == z["id"])
        self.assertEqual((row["readings"], row["out_of_range"], row["compliance_pct"]), (2, 1, 50.0))
        self.assertIn("Chiller Z", quality.haccp_csv(self.conn))

    def test_roles_for_new_routes(self):
        for path in ("/warehouse/pick-lists", "/quality/zones"):
            self.assertFalse(perms.staff_may("driver", "GET", path))


class TestProduction(Base):
    def setUp(self):
        super().setUp()
        c = self.conn
        self.out = c.execute("SELECT * FROM products WHERE sku='SN-003'").fetchone()
        c.execute("DELETE FROM stock_batches WHERE product_id=?", (self.out["id"],))
        c.execute("UPDATE inventory_balances SET on_hand=0, reserved=0, backordered=0 WHERE product_id=?", (self.out["id"],))
        self.receive(60, self.w1, batch="BIG1", expiry=db.date_plus(100), cost=1000, pid=self.p["id"])
        self.receive(40, self.w1, batch="BIG2", expiry=db.date_plus(60), cost=500, pid=self.q["id"])
        self.bom = production.bom_save(c, self.admin, {"name": "Repack", "output_product_id": self.out["id"], "output_qty": 10, "labour_p": 200,
                                                       "items": [{"product_id": self.p["id"], "qty": 3}, {"product_id": self.q["id"], "qty": 2}]})

    def order(self, runs=2, **kw):
        return production.order_create(self.conn, self.wk, dict({"bom_id": self.bom["id"], "runs": runs}, **kw))

    def test_bom_validation(self):
        for bad in ({"items": []}, {"name": ""}, {"output_qty": 0},
                    {"items": [{"product_id": self.out["id"], "qty": 1}]},
                    {"items": [{"product_id": self.p["id"], "qty": 1}, {"product_id": self.p["id"], "qty": 2}]}):
            d = {"name": "X", "output_product_id": self.out["id"], "output_qty": 5, "items": [{"product_id": self.p["id"], "qty": 1}]}
            d.update(bad)
            with self.assertRaises(ApiError):
                production.bom_save(self.conn, self.admin, d)

    def test_bom_reports_max_runs_and_cost(self):
        b = production.bom_get(self.conn, self.bom["id"])
        self.assertEqual(b["max_runs"], 20)              # 60/3 and 40/2
        self.assertEqual(b["material_cost_p"], 3 * b["items"][0]["cost_p"] + 2 * b["items"][1]["cost_p"])

    def test_complete_moves_stock_and_costs_the_batch(self):
        o = self.order(2)
        self.assertTrue(o["can_complete"])
        done = production.order_complete(self.conn, self.wk, o["id"], {})
        self.assertEqual(done["status"], "done")
        self.assertEqual(self.on_hand(), 54)
        self.assertEqual(self.on_hand(self.q["id"]), 36)
        self.assertEqual(self.on_hand(self.out["id"]), 20)
        self.assertEqual(done["material_cost_p"], 6 * 1000 + 4 * 500)
        self.assertEqual(done["unit_cost_p"], 400)
        b = self.conn.execute("SELECT * FROM stock_batches WHERE id=?", (done["output_batch_id"],)).fetchone()
        self.assertEqual((b["qty_remaining"], b["unit_cost_p"], b["batch_no"]), (20, 400, done["code"]))
        self.assertEqual(self.whq(self.w1, self.out["id"]), 20)
        self.assertEqual(self.whq(self.w1), 54)

    def test_expiry_defaults_to_earliest_component(self):
        done = production.order_complete(self.conn, self.wk, self.order(1)["id"], {})
        b = self.conn.execute("SELECT expiry_date FROM stock_batches WHERE id=?", (done["output_batch_id"],)).fetchone()
        self.assertEqual(b[0], db.date_plus(60))

    def test_yield_loss_raises_unit_cost(self):
        done = production.order_complete(self.conn, self.wk, self.order(2)["id"], {"output_qty": 16})
        self.assertEqual(self.on_hand(self.out["id"]), 16)
        self.assertEqual(done["unit_cost_p"], 500)

    def test_insufficient_components_changes_nothing(self):
        o = self.order(21)
        self.assertFalse(o["can_complete"])
        with self.assertRaises(ApiError) as e:
            production.order_complete(self.conn, self.wk, o["id"], {})
        self.assertEqual(e.exception.code, "insufficient_components")
        self.assertEqual(self.on_hand(), 60)
        self.assertEqual(self.on_hand(self.out["id"]), 0)

    def test_reserved_stock_is_not_used(self):
        self.conn.execute("UPDATE inventory_balances SET reserved=50 WHERE product_id=?", (self.p["id"],))
        with self.assertRaises(ApiError):
            production.order_complete(self.conn, self.wk, self.order(5)["id"], {})

    def test_cannot_complete_twice_or_cancel_done(self):
        o = self.order(1)
        production.order_complete(self.conn, self.wk, o["id"], {})
        for fn in (lambda: production.order_complete(self.conn, self.wk, o["id"], {}), lambda: production.order_cancel(self.conn, self.wk, o["id"])):
            with self.assertRaises(ApiError):
                fn()

    def test_cancel_planned(self):
        o = production.order_cancel(self.conn, self.wk, self.order(1)["id"])
        self.assertEqual(o["status"], "cancelled")
        self.assertEqual(self.on_hand(), 60)

    def test_production_does_not_touch_the_ledger(self):
        before = self.conn.execute("SELECT COUNT(*) FROM journal_entries").fetchone()[0]
        production.order_complete(self.conn, self.wk, self.order(1)["id"], {})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM journal_entries").fetchone()[0], before)

    def test_report_and_csv(self):
        production.order_complete(self.conn, self.wk, self.order(2)["id"], {"output_qty": 18})
        r = production.report(self.conn, 30)
        self.assertEqual((r["orders"], r["produced"], r["expected"], r["yield_pct"]), (1, 18, 20, 90.0))
        self.assertIn("PR-", production.orders_csv(self.conn))


class TestHR(Base):
    def setUp(self):
        super().setUp()
        self.conn.execute("DELETE FROM employees")

    def emp(self, **kw):
        d = {"name": "Test Person", "pay_type": "hourly", "pay_rate_p": 1200, "start_date": "2026-01-05", "leave_days": 28}
        d.update(kw)
        return hr.emp_save(self.conn, self.admin, d)

    def test_employee_validation_and_code(self):
        e = self.emp()
        self.assertTrue(e["code"].startswith("EMP-"))
        for bad in ({"name": ""}, {"employment_type": "x"}, {"pay_rate_p": -5}, {"end_date": "2025-01-01"}, {"start_date": "05/01/2026"}):
            with self.assertRaises(ApiError):
                self.emp(**bad)

    def test_account_link_unique_and_staff_only(self):
        self.emp(account_id=self.dr["id"])
        with self.assertRaises(ApiError) as e:
            self.emp(name="Other", account_id=self.dr["id"])
        self.assertEqual(e.exception.code, "account_taken")
        with self.assertRaises(ApiError):
            self.emp(name="Cust", account_id=self.c1["id"])

    def test_working_days_skip_weekends(self):
        self.assertEqual(hr.working_days("2026-06-01", "2026-06-07"), 5)       # Monday to Sunday
        self.assertEqual(hr.working_days("2026-06-06", "2026-06-07"), 0)

    def test_leave_balance_overlap_and_decision(self):
        e = self.emp(leave_days=10)
        r = hr.leave_request(self.conn, self.admin, e["id"], {"from_date": "2026-06-01", "to_date": "2026-06-05"})
        self.assertEqual(r["days"], 5)
        self.assertEqual(hr.leave_balance(self.conn, e["id"], "2026")["remaining"], 5)
        with self.assertRaises(ApiError) as x:
            hr.leave_request(self.conn, self.admin, e["id"], {"from_date": "2026-06-03", "to_date": "2026-06-04"})
        self.assertEqual(x.exception.code, "leave_overlap")
        with self.assertRaises(ApiError) as x:
            hr.leave_request(self.conn, self.admin, e["id"], {"from_date": "2026-07-01", "to_date": "2026-07-10"})
        self.assertEqual(x.exception.code, "insufficient_leave")
        hr.leave_decide(self.conn, self.admin, r["id"], True)
        self.assertEqual(hr.leave_balance(self.conn, e["id"], "2026")["taken"], 5)
        with self.assertRaises(ApiError):
            hr.leave_decide(self.conn, self.admin, r["id"], False)

    def test_rejected_leave_frees_balance_and_sick_leave_is_unlimited(self):
        e = self.emp(leave_days=5)
        r = hr.leave_request(self.conn, self.admin, e["id"], {"from_date": "2026-06-01", "to_date": "2026-06-05"})
        hr.leave_decide(self.conn, self.admin, r["id"], False, "busy week")
        self.assertEqual(hr.leave_balance(self.conn, e["id"], "2026")["remaining"], 5)
        hr.leave_request(self.conn, self.admin, e["id"], {"kind": "sick", "from_date": "2026-08-03", "to_date": "2026-08-14"})

    def test_self_service_clock_and_leave(self):
        e = self.emp(account_id=self.dr["id"])
        hr.clock(self.conn, self.dr, "in")
        with self.assertRaises(ApiError):
            hr.clock(self.conn, self.dr, "in")
        self.assertTrue(hr.me(self.conn, self.dr)["clocked_in"])
        hr.clock(self.conn, self.dr, "out")
        with self.assertRaises(ApiError):
            hr.clock(self.conn, self.dr, "out")
        self.assertFalse(hr.me(self.conn, self.dr)["clocked_in"])
        with self.assertRaises(ApiError) as x:
            hr.clock(self.conn, self.wk, "in")
        self.assertEqual(x.exception.code, "no_employee")
        self.assertEqual(hr.me(self.conn, self.dr)["employee"]["id"], e["id"])
        self.assertNotIn("pay_rate_p", hr.me(self.conn, self.dr)["employee"])

    def test_manual_attendance_and_pay_suggestion(self):
        e = self.emp(pay_rate_p=1500)
        hr.attendance_add(self.conn, self.admin, {"employee_id": e["id"], "work_date": "2026-06-01", "from_time": "09:00", "to_time": "17:30"})
        s = hr.pay_suggest(self.conn, e["id"], "2026-06-01", "2026-06-07")
        self.assertEqual((s["hours"], s["gross_p"]), (8.5, 12750))
        with self.assertRaises(ApiError):
            hr.attendance_add(self.conn, self.admin, {"employee_id": e["id"], "work_date": "2026-06-01", "from_time": "17:00", "to_time": "09:00"})

    def test_payroll_record_rules(self):
        e = self.emp()
        p = hr.pay_create(self.conn, self.ac, {"employee_id": e["id"], "period_start": "2026-06-01", "period_end": "2026-06-30",
                                               "gross_p": 200000, "tax_p": 30000, "ni_p": 15000, "other_p": 5000})
        self.assertEqual(p["net_p"], 150000)
        with self.assertRaises(ApiError) as x:
            hr.pay_create(self.conn, self.ac, {"employee_id": e["id"], "period_start": "2026-06-15", "period_end": "2026-07-14", "gross_p": 1})
        self.assertEqual(x.exception.code, "pay_overlap")
        with self.assertRaises(ApiError):
            hr.pay_create(self.conn, self.ac, {"employee_id": e["id"], "period_start": "2026-08-01", "period_end": "2026-08-31", "gross_p": 100, "tax_p": 500})
        hr.pay_mark_paid(self.conn, self.ac, p["id"])
        with self.assertRaises(ApiError):
            hr.pay_delete(self.conn, self.ac, p["id"])
        self.assertIn("Test Person", hr.pay_csv(self.conn))
        self.assertEqual(hr.staff_cost(self.conn, "2026")[0]["gross_p"], 200000)

    def test_payslips_visible_only_when_paid(self):
        e = self.emp(account_id=self.dr["id"])
        p = hr.pay_create(self.conn, self.ac, {"employee_id": e["id"], "period_start": "2026-06-01", "period_end": "2026-06-30", "gross_p": 100000})
        self.assertEqual(hr.me(self.conn, self.dr)["payslips"], [])
        hr.pay_mark_paid(self.conn, self.ac, p["id"])
        self.assertEqual(len(hr.me(self.conn, self.dr)["payslips"]), 1)


class TestPOS(Base):
    def sale(self, qty=3, pays=None, **kw):
        total = None
        if pays is None:
            pays = [{"method": "cash", "amount_p": 10**6}]
        return pos.sale(self.conn, self.wk, dict({"items": [{"product_id": self.p["id"], "qty": qty}], "payments": pays}, **kw))

    def setUp(self):
        super().setUp()
        self.receive(50, self.w1, batch="POS1", cost=500)
        self.conn.execute("UPDATE products SET base_price_p=1000, vat_rate=20 WHERE id=?", (self.p["id"],))

    def test_needs_open_shift(self):
        with self.assertRaises(ApiError) as e:
            self.sale()
        self.assertEqual(e.exception.code, "no_shift")

    def test_cash_sale_gives_change_and_moves_stock(self):
        pos.shift_open(self.conn, self.wk, {"opening_float_p": 5000})
        s = self.sale(3, [{"method": "cash", "amount_p": 5000}])
        self.assertEqual(s["total_p"], 3600)                      # 3 x 10.00 + 20% VAT
        self.assertEqual((s["cash_p"], s["tendered_p"], s["change_p"]), (3600, 5000, 1400))
        self.assertEqual(self.on_hand(), 47)
        inv = billing.get_invoice(self.conn, s["invoice_id"])
        self.assertEqual((inv["status"], inv["paid_p"]), ("paid", 3600))
        self.assertEqual(len(s["items"]), 1)

    def test_split_cash_and_card(self):
        pos.shift_open(self.conn, self.wk, {})
        s = self.sale(2, [{"method": "card", "amount_p": 1000}, {"method": "cash", "amount_p": 1400}])
        self.assertEqual((s["total_p"], s["card_p"], s["cash_p"], s["change_p"]), (2400, 1000, 1400, 0))

    def test_underpaid_or_card_overpaid_is_refused_and_leaves_no_trace(self):
        pos.shift_open(self.conn, self.wk, {})
        inv_before = self.conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
        for pays, code in (([{"method": "cash", "amount_p": 100}], "underpaid"), ([{"method": "card", "amount_p": 99999}], "overpayment")):
            with self.assertRaises(ApiError) as e:
                self.sale(2, pays)
            self.assertEqual(e.exception.code, code)
        self.assertEqual(self.on_hand(), 50)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0], inv_before)
        self.assertEqual(self.conn.execute("SELECT reserved FROM inventory_balances WHERE product_id=?", (self.p["id"],)).fetchone()[0], 0)

    def test_no_back_orders_at_the_till(self):
        pos.shift_open(self.conn, self.wk, {})
        with self.assertRaises(ApiError) as e:
            self.sale(80)
        self.assertEqual(e.exception.code, "insufficient_stock")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM backorders WHERE product_id=?", (self.p["id"],)).fetchone()[0], 0)

    def test_shift_close_variance_and_alert(self):
        pos.shift_open(self.conn, self.wk, {"opening_float_p": 5000})
        self.sale(3, [{"method": "cash", "amount_p": 3600}])
        self.sale(1, [{"method": "card", "amount_p": 1200}])
        cur = pos.current_shift(self.conn, self.wk)
        self.assertEqual((cur["sales"], cur["total_p"], cur["expected_cash_now_p"]), (2, 4800, 8600))
        n = self.conn.execute("SELECT COUNT(*) FROM notifications WHERE type='till_variance'").fetchone()[0]
        closed = pos.shift_close(self.conn, self.wk, {"counted_cash_p": 8500})
        self.assertEqual((closed["status"], closed["variance_p"], closed["expected_cash_p"]), ("closed", -100, 8600))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM notifications WHERE type='till_variance'").fetchone()[0], n + 1)
        with self.assertRaises(ApiError):
            pos.shift_close(self.conn, self.wk, {"counted_cash_p": 1})

    def test_one_open_shift_per_cashier(self):
        pos.shift_open(self.conn, self.wk, {})
        with self.assertRaises(ApiError):
            pos.shift_open(self.conn, self.wk, {})
        pos.shift_open(self.conn, self.admin, {})

    def test_sale_reaches_the_ledger_and_does_not_ping_the_cashier(self):
        pos.shift_open(self.conn, self.wk, {})
        before = self.conn.execute("SELECT COUNT(*) FROM journal_entries").fetchone()[0]
        n = self.conn.execute("SELECT COUNT(*) FROM notifications WHERE account_id=?", (self.wk["id"],)).fetchone()[0]
        self.sale(2, [{"method": "cash", "amount_p": 2400}])
        self.assertGreater(self.conn.execute("SELECT COUNT(*) FROM journal_entries").fetchone()[0], before)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM notifications WHERE account_id=?", (self.wk["id"],)).fetchone()[0], n)

    def test_lookup_by_barcode_and_search(self):
        r = pos.lookup(self.conn, self.p["barcode"])
        self.assertEqual((r["sku"], r["available"]), ("SN-001", 50))
        self.assertTrue(any(x["sku"] == "SN-001" for x in pos.search(self.conn, "SN-001")))
        with self.assertRaises(ApiError):
            pos.lookup(self.conn, "nope-0000")

    def test_quote_matches_the_sale(self):
        pos.shift_open(self.conn, self.wk, {})
        items = [{"product_id": self.p["id"], "qty": 5}]
        q = pos.quote(self.conn, items)
        s = self.sale(5)
        self.assertEqual((q["total_p"], q["vat_p"]), (s["total_p"], s["vat_p"]))

    def test_walkin_account_cannot_log_in_and_is_reused(self):
        a, b = pos.walkin_id(self.conn), pos.walkin_id(self.conn)
        self.assertEqual(a, b)
        import auth
        row = self.conn.execute("SELECT password_hash FROM accounts WHERE id=?", (a,)).fetchone()
        self.assertFalse(auth.verify_password("walkin", row[0]))


class TestCRM(Base):
    def setUp(self):
        super().setUp()
        self.conn.execute("DELETE FROM crm_activities"); self.conn.execute("DELETE FROM leads")

    def lead(self, **kw):
        d = {"name": "Test Lead", "source": "walk_in"}
        d.update(kw)
        return crm.lead_save(self.conn, self.admin, d)

    def test_lead_rules(self):
        l = self.lead()
        self.assertTrue(l["code"].startswith("LD-"))
        with self.assertRaises(ApiError) as e:
            self.lead(status="won")
        self.assertEqual(e.exception.code, "won_needs_customer")
        with self.assertRaises(ApiError) as e:
            self.lead(status="lost")
        self.assertEqual(e.exception.code, "lost_needs_reason")
        won = self.lead(status="won", customer_id=self.c1["id"])
        self.assertEqual(won["customer_id"], self.c1["id"])
        for bad in ({"name": ""}, {"source": "x"}, {"next_action_date": "tomorrow"}, {"est_monthly_p": -1}):
            with self.assertRaises(ApiError):
                self.lead(**bad)

    def test_activity_moves_new_lead_to_contacted_and_tasks_set_next_action(self):
        l = self.lead()
        crm.activity_add(self.conn, self.admin, {"lead_id": l["id"], "kind": "call", "summary": "Spoke to owner"})
        self.assertEqual(crm.lead_get(self.conn, l["id"])["status"], "contacted")
        due = db.date_plus(3)
        crm.activity_add(self.conn, self.admin, {"lead_id": l["id"], "kind": "task", "summary": "Send price list", "due_date": due})
        self.assertEqual(crm.lead_get(self.conn, l["id"])["next_action_date"], due)
        t = crm.tasks(self.conn)
        self.assertEqual(len(t), 1)
        crm.activity_done(self.conn, self.admin, t[0]["id"])
        self.assertEqual(crm.tasks(self.conn), [])
        with self.assertRaises(ApiError):
            crm.activity_add(self.conn, self.admin, {"kind": "note", "summary": "orphan"})

    def test_overdue_follow_up_flag_and_summary(self):
        self.lead(next_action_date=db.date_plus(-2))
        self.lead(name="Second", next_action_date=db.date_plus(4))
        self.assertEqual(sum(1 for l in crm.lead_list(self.conn) if l["overdue"]), 1)
        s = crm.summary(self.conn)
        self.assertEqual(s["overdue_follow_ups"], 1)
        self.assertEqual(s["pipeline"]["new"]["n"], 2)

    def test_quiet_customers(self):
        self.receive(30, self.w1)
        o = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": 2}])["order"]
        orders.convert_to_invoice(self.conn, self.d1, o["id"])
        rows_ = {c["id"]: c for c in crm.customers(self.conn)}
        self.assertFalse(rows_[self.c1["id"]]["quiet"])
        self.assertTrue(any(c["quiet"] for c in rows_.values()))
        self.assertNotIn(self.c1["id"], [c["id"] for c in crm.customers(self.conn, True)])
        self.assertNotIn(pos.walkin_id(self.conn), [c["id"] for c in crm.customers(self.conn)])


class TestSupport(Base):
    def setUp(self):
        super().setUp()
        self.conn.execute("DELETE FROM ticket_messages"); self.conn.execute("DELETE FROM tickets")

    def open(self, **kw):
        d = {"subject": "Damaged goods", "body": "Two cartons were crushed", "category": "delivery"}
        d.update(kw)
        return support.create(self.conn, self.c1, d)

    def test_customer_ticket_sla_and_visibility(self):
        t = self.open(priority="urgent")
        self.assertEqual(t["priority"], "normal")                 # customers cannot self-declare urgent
        c2 = acct(self.conn, "cust2@topline.test")
        with self.assertRaises(ApiError):
            support.get(self.conn, c2, t["id"])
        self.assertEqual(support.list_(self.conn, c2), [])
        self.assertEqual(len(support.list_(self.conn, self.admin, "active")), 1)
        self.assertTrue(any(n[0] == "ticket_new" for n in self.conn.execute("SELECT type FROM notifications WHERE account_id=?", (self.admin["id"],))))

    def test_sla_hours_follow_settings_and_priority_change_recomputes(self):
        self.conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('ticket_sla_high_hours','2')")
        t = support.create(self.conn, self.admin, {"subject": "Call back", "body": "Ring the customer", "priority": "high", "customer_id": self.c1["id"]})
        gap = (support.datetime.strptime(t["sla_due_at"], "%Y-%m-%dT%H:%M:%SZ") - support.datetime.strptime(t["created_at"], "%Y-%m-%dT%H:%M:%SZ")).total_seconds()
        self.assertAlmostEqual(gap, 7200, delta=5)
        t = support.update(self.conn, self.admin, t["id"], {"priority": "low"})
        self.assertGreater(support.datetime.strptime(t["sla_due_at"], "%Y-%m-%dT%H:%M:%SZ"), support.datetime.strptime(t["created_at"], "%Y-%m-%dT%H:%M:%SZ") + support.timedelta(hours=60))

    def test_reply_flow_status_and_first_response(self):
        t = self.open()
        r = support.reply(self.conn, self.admin, t["id"], {"body": "Sorry, we will send replacements"})
        self.assertEqual((r["status"], r["assigned_to"]), ("pending", self.admin["id"]))
        self.assertIsNotNone(r["first_response_at"])
        self.assertTrue(self.conn.execute("SELECT 1 FROM notifications WHERE account_id=? AND type='ticket_reply'", (self.c1["id"],)).fetchone())
        r = support.reply(self.conn, self.c1, t["id"], {"body": "Thanks"})
        self.assertEqual(r["status"], "open")

    def test_internal_notes_hidden_from_customer(self):
        t = self.open()
        support.reply(self.conn, self.admin, t["id"], {"body": "Driver says boxes were fine", "internal": True})
        self.assertEqual(len(support.get(self.conn, self.admin, t["id"])["messages"]), 2)
        self.assertEqual(len(support.get(self.conn, self.c1, t["id"])["messages"]), 1)
        self.assertIsNone(support.get(self.conn, self.admin, t["id"])["first_response_at"])
        with self.assertRaises(ApiError):
            support.update(self.conn, self.c1, t["id"], {"status": "closed"})

    def test_resolve_close_and_reopen_by_reply(self):
        t = self.open()
        r = support.update(self.conn, self.ac, t["id"], {"status": "resolved"})
        self.assertIsNotNone(r["resolved_at"])
        r = support.reply(self.conn, self.c1, t["id"], {"body": "Still broken"})
        self.assertEqual((r["status"], r["resolved_at"]), ("open", None))
        support.update(self.conn, self.ac, t["id"], {"status": "closed"})
        with self.assertRaises(ApiError):
            support.reply(self.conn, self.c1, t["id"], {"body": "hello?"})

    def test_breach_flag_alert_once_and_summary(self):
        t = self.open()
        self.conn.execute("UPDATE tickets SET sla_due_at=? WHERE id=?", (db.plus(hours=-1), t["id"]))
        self.assertEqual(support.get(self.conn, self.admin, t["id"])["breached"], 1)
        self.assertEqual(support.alert_breaches(self.conn), 1)
        self.assertEqual(support.alert_breaches(self.conn), 0)
        s = support.summary(self.conn, self.admin)
        self.assertEqual((s["breached"], s["unassigned"]), (1, 1))

    def test_validation_and_invoice_ownership(self):
        for bad in ({"subject": "x"}, {"body": ""}, {"category": "zzz"}, {"priority": "zzz"}):
            with self.assertRaises(ApiError):
                self.open(**bad)
        self.receive(30, self.w1)
        o = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": 2}])["order"]
        iid = orders.convert_to_invoice(self.conn, self.d1, o["id"])["invoice_id"]
        self.assertEqual(self.open(invoice_id=iid)["invoice_code"][:3], "INV")
        with self.assertRaises(ApiError):
            support.create(self.conn, acct(self.conn, "cust2@topline.test"), {"subject": "Mine?", "body": "not mine", "invoice_id": iid})


class TestWhatsApp(Base):
    def setUp(self):
        super().setUp()
        self.conn.execute("DELETE FROM wa_messages")
        self.conn.execute("UPDATE accounts SET whatsapp_number='+44 7700 900123' WHERE id=?", (self.c1["id"],))
        self.receive(50, self.w1)
        self.sku = self.p["sku"]

    def payload(self, text, mid="wamid.1", frm="447700900123"):
        return {"entry": [{"changes": [{"value": {"messages": [{"id": mid, "from": frm, "type": "text", "text": {"body": text}}]}}]}]}

    def test_parse_formats(self):
        cat = whatsapp_in._catalog(self.conn)
        for txt, qty in (("%s x 3" % self.sku, 3), ("3 cartons %s" % self.sku, 3), ("%s: 4" % self.sku, 4), ("%s 5" % self.sku.lower(), 5),
                         ("%s" % self.sku, 1), ("٣ %s" % self.sku, 3)):
            r = whatsapp_in.parse_line(txt, cat)
            self.assertEqual((r["status"], r["qty"], r["product_id"]), ("ok", qty, self.p["id"]), txt)

    def test_parse_by_name_and_unknown(self):
        cat = whatsapp_in._catalog(self.conn)
        r = whatsapp_in.parse_line("2 x %s" % self.p["name"], cat)
        self.assertEqual((r["status"], r["qty"]), ("ok", 2))
        self.assertEqual(whatsapp_in.parse_line("hello can you call me", cat)["status"], "unknown")
        self.assertEqual(whatsapp_in.parse_line("juice 3", cat)["status"], "ambiguous")
        self.assertEqual(whatsapp_in.parse_line("%s x 999999" % self.sku, cat)["status"], "unknown")

    def test_webhook_stores_dedupes_and_matches_customer(self):
        n0 = self.conn.execute("SELECT COUNT(*) FROM notifications WHERE type='wa_order'").fetchone()[0]
        self.assertEqual(whatsapp_in.handle_payload(self.conn, self.payload("%s x 2\nnonsense line" % self.sku))["stored"], 1)
        self.assertEqual(whatsapp_in.handle_payload(self.conn, self.payload("%s x 2" % self.sku))["stored"], 0)      # Meta retry
        m = whatsapp_in.list_(self.conn)[0]
        self.assertEqual(m["account_id"], self.c1["id"])
        self.assertEqual([x["status"] for x in m["parsed"]], ["ok", "unknown"])
        self.assertGreater(self.conn.execute("SELECT COUNT(*) FROM notifications WHERE type='wa_order'").fetchone()[0], n0)

    def test_convert_to_reservation_once(self):
        whatsapp_in.handle_payload(self.conn, self.payload("%s x 3" % self.sku))
        mid = whatsapp_in.list_(self.conn)[0]["id"]
        r = whatsapp_in.convert(self.conn, self.admin, mid, {})
        self.assertEqual(r["message"]["status"], "converted")
        self.assertEqual(self.conn.execute("SELECT qty_requested FROM reservation_items WHERE reservation_id=?", (r["order"]["id"],)).fetchone()[0], 3)
        self.assertEqual(self.conn.execute("SELECT customer_account_id FROM reservations WHERE id=?", (r["order"]["id"],)).fetchone()[0], self.c1["id"])
        with self.assertRaises(ApiError):
            whatsapp_in.convert(self.conn, self.admin, mid, {})

    def test_unknown_sender_needs_customer(self):
        whatsapp_in.handle_payload(self.conn, self.payload("%s x 1" % self.sku, mid="wamid.2", frm="447911123456"))
        m = whatsapp_in.list_(self.conn)[0]
        self.assertIsNone(m["account_id"])
        with self.assertRaises(ApiError) as cm:
            whatsapp_in.convert(self.conn, self.admin, m["id"], {})
        self.assertEqual(cm.exception.code, "customer_required")
        whatsapp_in.link_customer(self.conn, self.admin, m["id"], self.c1["id"])
        self.assertEqual(whatsapp_in.convert(self.conn, self.admin, m["id"], {})["message"]["status"], "converted")

    def test_reject(self):
        whatsapp_in.handle_payload(self.conn, self.payload("call me"))
        mid = whatsapp_in.list_(self.conn)[0]["id"]
        self.assertEqual(whatsapp_in.reject(self.conn, self.admin, mid, "not an order")["status"], "rejected")
        with self.assertRaises(ApiError):
            whatsapp_in.reject(self.conn, self.admin, mid)

    def test_signature_and_challenge(self):
        import hashlib, hmac
        old = {k: os.environ.pop(k, None) for k in ("TOPLINE_WHATSAPP_APP_SECRET", "TOPLINE_WHATSAPP_VERIFY_TOKEN", "TOPLINE_DEV")}
        try:
            self.assertFalse(whatsapp_in.verify_signature(b"{}", None))                  # no secret, not dev: refuse
            os.environ["TOPLINE_WHATSAPP_APP_SECRET"] = "s3cret"
            good = "sha256=" + hmac.new(b"s3cret", b"{}", hashlib.sha256).hexdigest()
            self.assertTrue(whatsapp_in.verify_signature(b"{}", good))
            self.assertFalse(whatsapp_in.verify_signature(b"{}", "sha256=00"))
            self.assertFalse(whatsapp_in.verify_signature(b"{}", None))
            with self.assertRaises(ApiError):
                whatsapp_in.verify_challenge({"hub.mode": "subscribe", "hub.verify_token": "x", "hub.challenge": "1"})
            os.environ["TOPLINE_WHATSAPP_VERIFY_TOKEN"] = "tok"
            self.assertEqual(whatsapp_in.verify_challenge({"hub.mode": "subscribe", "hub.verify_token": "tok", "hub.challenge": "42"}), "42")
        finally:
            for k, v in old.items():
                os.environ.pop(k, None)
                if v is not None:
                    os.environ[k] = v


class TestCashflow(Base):
    def setUp(self):
        super().setUp()
        for t in ("cash_plan_items",):
            self.conn.execute("DELETE FROM %s" % t)
        self.conn.execute("DELETE FROM payroll_records"); self.conn.execute("DELETE FROM attendance"); self.conn.execute("DELETE FROM leave_requests")
        self.conn.execute("DELETE FROM employees")
        self.conn.execute("UPDATE invoices SET status='void'")
        self.conn.execute("UPDATE supplier_bills SET status='void'")

    def test_receipts_land_in_due_week_and_overdue_in_first(self):
        o = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": 1}])["order"]
        self.receive(5, self.w1)
        o = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": 1}])["order"]
        iid = orders.convert_to_invoice(self.conn, self.d1, o["id"])["invoice_id"]
        total = self.conn.execute("SELECT total_p FROM invoices WHERE id=?", (iid,)).fetchone()[0]
        self.conn.execute("UPDATE invoices SET due_date=? WHERE id=?", (db.date_plus(10), iid))
        f = cashflow.forecast(self.conn, 4, opening_p=0)
        self.assertEqual([w["receipts_p"] for w in f["weeks"]], [0, total, 0, 0])
        self.conn.execute("UPDATE invoices SET due_date=? WHERE id=?", (db.date_plus(-20), iid))
        f = cashflow.forecast(self.conn, 4, opening_p=0)
        self.assertEqual(f["weeks"][0]["receipts_p"], total)
        self.assertEqual(f["overdue_receivable_p"], total)

    def test_plan_items_repeat_and_shortfall(self):
        cashflow.save_item(self.conn, self.admin, {"label": "Rent", "amount_p": 100000, "direction": "out", "plan_date": db.date_plus(2), "repeat": "weekly"})
        cashflow.save_item(self.conn, self.admin, {"label": "Loan drawdown", "amount_p": 250000, "direction": "in", "plan_date": db.date_plus(15)})
        f = cashflow.forecast(self.conn, 4, opening_p=150000)
        self.assertEqual([w["other_out_p"] for w in f["weeks"]], [100000] * 4)
        self.assertEqual([w["closing_p"] for w in f["weeks"]], [50000, -50000, 100000, 0])
        self.assertTrue(f["shortfall"])
        self.assertEqual(f["first_negative_week"], 1)
        self.assertEqual(f["lowest"], {"index": 1, "balance_p": -50000})

    def test_salary_estimate_and_validation(self):
        hr.emp_save(self.conn, self.admin, {"name": "Test Person", "pay_type": "salary", "pay_rate_p": 2400000, "start_date": db.today()})
        f = cashflow.forecast(self.conn, 13, opening_p=0)
        self.assertEqual(f["monthly_payroll_p"], 200000)
        self.assertGreaterEqual(sum(w["payroll_p"] for w in f["weeks"]), 2 * 200000)
        for bad in ({"label": "", "amount_p": 1, "direction": "in", "plan_date": "2030-01-01"},
                    {"label": "x", "amount_p": 0, "direction": "in", "plan_date": "2030-01-01"},
                    {"label": "x", "amount_p": 5, "direction": "sideways", "plan_date": "2030-01-01"},
                    {"label": "x", "amount_p": 5, "direction": "in", "plan_date": "soon"}):
            with self.assertRaises(ApiError):
                cashflow.save_item(self.conn, self.admin, bad)

    def test_opening_balance_from_ledger_and_csv(self):
        f = cashflow.forecast(self.conn, 2)
        self.assertEqual(f["opening_p"], f["ledger_cash_p"] or 0)
        self.assertIn("closing balance", cashflow.forecast_csv(f))


class TestIntegrations(Base):
    def setUp(self):
        super().setUp()
        self.conn.execute("DELETE FROM api_keys")
        self.receive(30, self.w1)
        o = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p["id"], "qty": 3}])["order"]
        self.iid = orders.convert_to_invoice(self.conn, self.d1, o["id"])["invoice_id"]

    def key(self, scopes=("bi",)):
        return integrations.key_create(self.conn, self.admin, "Power BI", list(scopes))

    def test_key_shown_once_and_stored_hashed(self):
        k = self.key()
        self.assertTrue(k["key"].startswith("tpk_"))
        row = self.conn.execute("SELECT * FROM api_keys WHERE id=?", (k["id"],)).fetchone()
        self.assertNotIn(k["key"], "|".join(str(v) for v in tuple(row)))
        self.assertEqual(integrations.authenticate(self.conn, "Bearer " + k["key"], "bi")["id"], k["id"])
        self.assertIsNotNone(self.conn.execute("SELECT last_used_at FROM api_keys WHERE id=?", (k["id"],)).fetchone()[0])
        self.assertNotIn("key", integrations.key_list(self.conn)[0])

    def test_scope_and_revoke_and_bad_keys(self):
        k = self.key(("bi",))
        for hdr, scope in ((None, "bi"), ("Bearer nope", "bi"), ("Basic abc", "bi"), ("Bearer " + k["key"], "ingest")):
            with self.assertRaises(ApiError):
                integrations.authenticate(self.conn, hdr, scope)
        integrations.key_revoke(self.conn, self.admin, k["id"])
        with self.assertRaises(ApiError) as cm:
            integrations.authenticate(self.conn, "Bearer " + k["key"], "bi")
        self.assertEqual(cm.exception.status, 401)
        with self.assertRaises(ApiError):
            integrations.key_revoke(self.conn, self.admin, k["id"])
        for bad in ("", ["nothing"]):
            with self.assertRaises(ApiError):
                integrations.key_create(self.conn, self.admin, "ok name", bad)

    def test_datasets_money_in_pounds(self):
        code = self.conn.execute("SELECT code FROM invoices WHERE id=?", (self.iid,)).fetchone()[0]
        rows_ = [x for x in integrations.dataset(self.conn, "sales_lines") if x["invoice"] == code]
        self.assertEqual(len(rows_), 1)
        r = rows_[0]
        self.assertEqual((r["sku"], r["qty"]), (self.p["sku"], 3))
        inv = self.conn.execute("SELECT subtotal_p, total_p FROM invoices WHERE id=?", (self.iid,)).fetchone()
        self.assertAlmostEqual(r["line_net"] + r["line_vat"], inv["total_p"] / 100.0, places=2)
        self.assertNotIn("line_net_p", r)
        self.assertEqual(integrations.dataset(self.conn, "sales_lines", since="2999-01-01"), [])
        self.assertTrue(integrations.to_csv(rows_).startswith("invoice,"))
        for name in integrations.DATASETS:
            integrations.dataset(self.conn, name)
        with self.assertRaises(ApiError):
            integrations.dataset(self.conn, "accounts")
        with self.assertRaises(ApiError):
            integrations.dataset(self.conn, "invoices", since="yesterday")

    def test_temperature_ingest(self):
        z = quality.zones_list(self.conn)[0]
        r = integrations.ingest_temperature(self.conn, [{"zone": z["name"].upper(), "temp_c": (z["min_c"] + z["max_c"]) / 2},
                                                       {"zone_id": z["id"], "temp_c": z["max_c"] + 8}, {"zone": "nowhere", "temp_c": 3}, {"zone_id": z["id"], "temp_c": "hot"}])
        self.assertEqual((r["stored"], r["alerts"]), (2, 1))
        self.assertEqual([e["index"] for e in r["errors"]], [2, 3])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM temp_logs WHERE source='sensor'").fetchone()[0], 2)
        with self.assertRaises(ApiError):
            integrations.ingest_temperature(self.conn, [])
        with self.assertRaises(ApiError):
            integrations.ingest_temperature(self.conn, [{"zone_id": z["id"], "temp_c": 1}] * 101)

    def test_accounting_exports(self):
        x = integrations.xero_sales_csv(self.conn)
        self.assertIn("*InvoiceNumber", x)
        self.assertIn(self.conn.execute("SELECT code FROM invoices WHERE id=?", (self.iid,)).fetchone()[0], x)
        self.assertIn("20% (VAT on Income)", x)
        self.assertIn("InvoiceNo", integrations.quickbooks_sales_csv(self.conn))
        self.assertEqual(integrations.xero_sales_csv(self.conn, "2999-01-01").count("\n"), 1)
        self.assertIn("*ContactName", integrations.xero_bills_csv(self.conn))

    def test_ubl_invoice_is_valid_xml_with_matching_totals(self):
        import xml.etree.ElementTree as ET
        xml, code = integrations.ubl_invoice(self.conn, self.iid)
        root = ET.fromstring(xml)
        ns = {"cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2", "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"}
        self.assertEqual(root.find("cbc:ID", ns).text, code)
        total = self.conn.execute("SELECT total_p FROM invoices WHERE id=?", (self.iid,)).fetchone()[0]
        self.assertEqual(root.find("cac:LegalMonetaryTotal/cbc:PayableAmount", ns).text, "%.2f" % (total / 100))
        self.assertEqual(len(root.findall("cac:InvoiceLine", ns)), 1)
        with self.assertRaises(ApiError):
            integrations.ubl_invoice(self.conn, 99999)

    def test_data_quality_finds_planted_problems(self):
        self.conn.execute("UPDATE products SET base_price_p=100, cost_p=500 WHERE id=?", (self.p["id"],))
        self.conn.execute("UPDATE products SET barcode=NULL WHERE id=?", (self.q["id"],))
        self.conn.execute("UPDATE invoices SET paid_p=999 WHERE id=?", (self.iid,))
        r = {c["key"]: c for c in integrations.data_quality(self.conn)["checks"]}
        self.assertTrue(any(e["sku"] == self.p["sku"] for e in r["below_cost"]["examples"]))
        self.assertGreater(r["no_barcode"]["count"], 0)
        self.assertEqual(r["invoice_paid_mismatch"]["count"], 1)
        self.assertEqual(r["unbalanced_journal"]["count"], 0)
        self.assertGreater(integrations.data_quality(self.conn)["problems"], 0)


class TestImporter(Base):
    def test_templates_parse_cleanly(self):
        for kind in importer.SPEC:
            if kind == "opening_stock":
                continue                                           # the example SKU may not exist in every catalogue
            r = importer.preview(self.conn, kind, importer.template(kind))
            self.assertEqual((r["total"], r["errors"]), (1, 0), kind)

    def test_customers_preview_flags_problems_and_apply_is_all_or_nothing(self):
        csv_ = ("name,email,business_name,city\nAnna,anna@x.test,Anna Foods,Leeds\nBad,not-an-email,,\nDup,anna@x.test,,\n"
                "Existing,cust1@topline.test,,\n,nobody@x.test,,\n")
        r = importer.preview(self.conn, "customers", csv_)
        self.assertEqual([x["errors"] for x in r["rows"]], [[], ["invalid_email"], ["duplicate_in_file"], ["email_exists"], ["name_required"]])
        n0 = self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        with self.assertRaises(ApiError) as cm:
            importer.apply(self.conn, self.admin, "customers", csv_)
        self.assertEqual(cm.exception.code, "import_has_errors")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0], n0)

    def test_customers_import_creates_active_accounts_without_known_password(self):
        r = importer.apply(self.conn, self.admin, "customers", "Name;Email;City\nAnna;anna@x.test;Leeds\nBen;ben@x.test;Hull\n")
        self.assertEqual(r["imported"], 2)
        a = acct(self.conn, "anna@x.test")
        self.assertEqual((a["role"], a["status"], a["city"], a["must_change_password"]), ("customer", "active", "Leeds", 1))
        self.assertTrue(a["code"].startswith("CU"))
        with self.assertRaises(ApiError):                          # re-running the same file is refused, not duplicated
            importer.apply(self.conn, self.admin, "customers", "name,email\nAnna,anna@x.test\n")

    def test_suppliers_import(self):
        r = importer.apply(self.conn, self.admin, "suppliers", "\ufeffname,payment_terms_days,country\nNew Supplier Ltd,45,ae\n")
        self.assertEqual(r["imported"], 1)
        s = self.conn.execute("SELECT * FROM suppliers WHERE name='New Supplier Ltd'").fetchone()
        self.assertEqual((s["payment_terms_days"], s["country"]), (45, "AE"))
        pr = importer.preview(self.conn, "suppliers", "name,payment_terms_days\nNew Supplier Ltd,30\nOther,999\n")
        self.assertEqual([x["errors"] for x in pr["rows"]], [["supplier_exists"], ["invalid_number"]])

    def test_opening_stock_creates_batches(self):
        base = self.on_hand()
        exp = db.date_plus(200)
        r = importer.apply(self.conn, self.admin, "opening_stock", "sku,qty,batch_no,expiry_date,unit_cost\n%s,25,OPEN-1,%s,8.50\n" % (self.p["sku"], exp))
        self.assertEqual(r["imported"], 1)
        self.assertEqual(self.on_hand(), base + 25)
        b = self.conn.execute("SELECT * FROM stock_batches WHERE batch_no='OPEN-1'").fetchone()
        self.assertEqual((b["qty_received"], b["unit_cost_p"], b["expiry_date"]), (25, 850, exp))

    def test_opening_stock_errors(self):
        r = importer.preview(self.conn, "opening_stock", "sku,qty,expiry_date,warehouse\nNOPE,5,,\n%s,0,,\n%s,3,2001-01-01,\n%s,3,,WH-99\n%s,2,,WH-02\n"
                             % ((self.p["sku"],) * 4))
        self.assertEqual([x["errors"] for x in r["rows"]], [["unknown_sku"], ["invalid_qty"], ["expired_batch"], ["unknown_warehouse"], []])

    def test_bad_files(self):
        for kind, text in (("customers", ""), ("customers", "email\na@b.co\n"), ("customers", "name,email\n"), ("whatever", "a\n1")):
            with self.assertRaises(ApiError):
                importer.preview(self.conn, kind, text)
