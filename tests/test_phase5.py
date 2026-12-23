"""Basket requests, distributor profits, internal invoice, offers, WhatsApp enquiry agent, camera scan lookup."""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server"))
os.environ.setdefault("TOPLINE_DEV", "1")
import db, seed, orders, billing, profits, offers, order_requests, wa_agent, whatsapp_in, outbox, exports, accounting, warehouse_ops, catalog, pos  # noqa: E401,E402
from db import ApiError  # noqa: E402


class FakeWa:
    name = "whatsapp"

    def __init__(self, ok=True):
        self.out, self.ok = [], ok

    def configured(self):
        return True

    def reply(self, to, body):
        if not self.ok:
            raise RuntimeError("down")
        self.out.append((to, body))

    def send(self, to, subject, body):
        self.reply(to, body)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = db.DB_PATH if hasattr(db, "DB_PATH") else None
        db.DB_PATH = os.path.join(self.tmp.name, "t.db")
        self.conn = db.connect()
        db.migrate(self.conn)
        seed.run(self.conn, demo=True)
        self.conn.execute("UPDATE offers SET status='ended'")
        acc = lambda e: dict(self.conn.execute("SELECT * FROM accounts WHERE email=?", (e,)).fetchone())
        self.adm = dict(self.conn.execute("SELECT * FROM accounts WHERE role='admin'").fetchone())
        self.d1, self.d2, self.c1, self.c4 = acc("dist1@topline.test"), acc("dist2@topline.test"), acc("cust1@topline.test"), acc("cust4@topline.test")
        # one product with round numbers: base 10.00, distributor 8.00 (7.00 from 10), cost 5.00, no VAT
        self.p = self.conn.execute("SELECT p.id FROM products p JOIN inventory_balances b ON b.product_id=p.id WHERE b.on_hand-b.reserved>=60 AND p.id NOT IN (SELECT product_id FROM price_rules WHERE account_id IS NOT NULL) LIMIT 1").fetchone()[0]
        self.conn.execute("DELETE FROM price_rules WHERE product_id=?", (self.p,))
        self.conn.execute("UPDATE products SET base_price_p=1000, vat_rate=20, cost_p=500 WHERE id=?", (self.p,))
        self.conn.execute("UPDATE stock_batches SET unit_cost_p=500 WHERE product_id=?", (self.p,))
        for q, v in ((1, 800), (10, 700)):
            self.conn.execute("INSERT INTO price_rules(product_id,role_scope,min_qty,unit_price_p,created_at) VALUES(?,'distributor',?,?,?)", (self.p, q, v, db.now_iso()))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def err(self, code, fn, *a, **k):
        with self.assertRaises(ApiError) as cx:
            fn(*a, **k)
        self.assertEqual(cx.exception.code, code)

    def invoice(self, actor, cust, qty, **line):
        o = orders.create_reservation(self.conn, actor, cust["id"], [dict({"product_id": self.p, "qty": qty}, **line)], charges=line.pop("charges", None))["order"]
        return billing.get_invoice(self.conn, orders.convert_to_invoice(self.conn, actor, o["id"])["invoice_id"])

    def bal(self, code):
        return self.conn.execute("SELECT COALESCE(SUM(l.debit_p-l.credit_p),0) FROM journal_lines l JOIN ledger_accounts a ON a.id=l.account_id WHERE a.code=?", (code,)).fetchone()[0]


class TestProfits(Base):
    def test_profit_is_price_difference_after_discount(self):
        inv = self.invoice(self.d1, self.c1, 5)
        self.assertEqual((inv["items"][0]["dist_unit_p"], inv["items"][0]["dist_profit_p"]), (800, 1000))
        inv = self.invoice(self.d1, self.c1, 5, disc_kind="pct", disc_value=1000)          # 10% off: 45.00 - 40.00
        self.assertEqual(inv["items"][0]["dist_profit_p"], 500)
        self.assertEqual(self.invoice(self.d1, self.c1, 10)["items"][0]["dist_profit_p"], 3000)      # quantity price 7.00

    def test_owner_earns_even_when_admin_types_the_order_and_never_a_loss(self):
        inv = self.invoice(self.adm, self.c1, 2)
        self.assertEqual((inv["distributor_id"], inv["items"][0]["dist_profit_p"]), (self.d1["id"], 400))
        inv = self.invoice(self.adm, self.c1, 2, disc_kind="pct", disc_value=5000)
        self.assertEqual(inv["items"][0]["dist_profit_p"], 0)

    def test_later_price_change_does_not_rewrite(self):
        inv = self.invoice(self.d1, self.c1, 5)
        self.conn.execute("UPDATE price_rules SET unit_price_p=100 WHERE product_id=?", (self.p,))
        self.assertEqual(billing.get_invoice(self.conn, inv["id"])["items"][0]["dist_profit_p"], 1000)

    def test_credit_note_takes_its_share_and_payout_needs_settled_invoice(self):
        before = profits.detail(self.conn, self.adm, self.d1["id"])["summary"]
        inv = self.invoice(self.d1, self.c1, 3)
        for _ in range(3):
            billing.create_credit_note(self.conn, self.adm, inv["id"], [{"invoice_item_id": inv["items"][0]["id"], "qty": 1}], "returned", restock=True) if _ < 1 else None
        s = profits.detail(self.conn, self.d1, self.d1["id"])["summary"]
        self.assertEqual(s["earned_p"] - before["earned_p"], 400)
        self.assertEqual(s["available_p"], before["available_p"])
        self.err("over_payout", profits.payout, self.conn, self.adm, self.d1["id"], {"amount_p": before["available_p"] + 1})
        billing.record_payment(self.conn, self.adm, inv["id"], billing.get_invoice(self.conn, inv["id"])["due_p"], "cash", None)
        s = profits.payout(self.conn, self.adm, self.d1["id"], {"amount_p": before["available_p"] + 400, "method": "cash"})["summary"]
        self.assertEqual(s["available_p"], 0)
        self.err("forbidden", profits.detail, self.conn, self.d2, self.d1["id"])
        for bad in (0, -5, "x", None):
            self.err("invalid_amount", profits.payout, self.conn, self.adm, self.d1["id"], {"amount_p": bad})

    def test_ledger_follows(self):
        accounting.start(self.conn)
        x, y = self.bal("5950"), self.bal("2350")                       # the demo already has invoices
        inv = self.invoice(self.d1, self.c1, 5)
        self.assertEqual((self.bal("5950") - x, self.bal("2350") - y), (1000, -1000))
        billing.create_credit_note(self.conn, self.adm, inv["id"], [{"invoice_item_id": inv["items"][0]["id"], "qty": 2}], "returned", restock=True)
        self.assertEqual((self.bal("5950") - x, self.bal("2350") - y), (600, -600))
        billing.record_payment(self.conn, self.adm, inv["id"], billing.get_invoice(self.conn, inv["id"])["due_p"], "bank_transfer", None)
        profits.payout(self.conn, self.adm, self.d1["id"], {"amount_p": 600})
        self.assertEqual(self.bal("2350"), y)
        d, c = self.conn.execute("SELECT SUM(debit_p), SUM(credit_p) FROM journal_lines").fetchone()
        self.assertEqual(d, c)

    def test_private_figures_do_not_leak(self):
        iid = self.invoice(self.d1, self.c1, 5)["id"]
        mine, theirs = billing.get_invoice(self.conn, iid, self.d1), billing.get_invoice(self.conn, iid, self.c1)
        self.assertIn("dist_profit_p", mine["items"][0])
        for k in ("unit_cost_p",):
            self.assertNotIn(k, mine["items"][0])
        for k in ("unit_cost_p", "dist_unit_p", "dist_profit_p"):
            self.assertNotIn(k, theirs["items"][0])
        self.assertNotIn("distributor_id", theirs)

    def test_internal_copy(self):
        iid = self.invoice(self.d1, self.c1, 5)["id"]
        st = db.get_settings(self.conn)
        html = exports.invoice_internal_html(billing.internal(self.conn, self.adm, iid), st)
        for x in ("INTERNAL COPY", "£8.00", "£25.00", "£10.00", "£15.00", "30.0%"):       # profit 50-25-10 = 15
            self.assertIn(x, html)
        cust = exports.invoice_html(billing.get_invoice(self.conn, iid, self.c1), st)
        for x in ("INTERNAL", "Distributor", "Unit cost"):
            self.assertNotIn(x, cust)


class TestOffers(Base):
    def make(self, actor=None, price=900, **k):
        o = offers.save(self.conn, actor or self.adm, dict({"title": "Deal", "valid_to": db.date_plus(5), "items": [{"product_id": self.p, "price_p": price}]}, **k))
        return offers.set_status(self.conn, actor or self.adm, o["id"], "active")

    def price(self, who, qty=1):
        return catalog.effective_price(1000, catalog.active_rules(self.conn, who).get(self.p, []), qty)

    def test_offer_price_applies_only_while_running_and_only_when_better(self):
        o = self.make()
        self.assertEqual((self.price(self.c1)["unit_price_p"], self.price(self.c1)["source"]), (900, "offer"))
        self.assertEqual(self.price(self.d1)["unit_price_p"], 800)                                   # a distributor keeps his own price
        self.conn.execute("INSERT INTO price_rules(product_id,account_id,min_qty,unit_price_p,created_at) VALUES(?,?,1,850,?)", (self.p, self.c1["id"], db.now_iso()))
        self.assertEqual(self.price(self.c1)["unit_price_p"], 850)
        self.assertEqual(self.price(self.c4)["unit_price_p"], 900)
        inv = self.invoice(self.adm, self.c4, 2)
        self.assertEqual(inv["items"][0]["unit_price_p"], 900)
        offers.set_status(self.conn, self.adm, o["id"], "ended")
        self.assertEqual(self.price(self.c4)["unit_price_p"], 1000)
        self.conn.execute("UPDATE offers SET status='active', valid_from=?, valid_to=? WHERE id=?", (db.date_plus(2), db.date_plus(5), o["id"]))
        self.assertEqual(self.price(self.c4)["unit_price_p"], 1000)

    def test_quantity_offer(self):
        self.make(items=[{"product_id": self.p, "price_p": 700, "min_qty": 5}])
        self.assertEqual((self.price(self.c4, 4)["unit_price_p"], self.price(self.c4, 5)["unit_price_p"]), (1000, 700))
        p = next(x for x in catalog.list_products(self.conn, self.c4) if x["id"] == self.p)
        self.assertEqual(p["tiers"], [{"min_qty": 5, "unit_price_p": 700}])

    def test_distributor_offer_scope_and_floor(self):
        self.err("offer_below_own", self.make, self.d1, 790)
        self.err("offer_not_lower", self.make, self.d1, 1000)
        o = self.make(self.d1, 850)
        self.assertEqual((self.price(self.c1)["unit_price_p"], self.price(self.c4)["unit_price_p"]), (850, 1000))
        self.err("offer_not_found", offers.get, self.conn, self.c4, o["id"])
        self.err("offer_not_found", offers.get, self.conn, self.d2, o["id"])
        co = self.make()
        self.err("forbidden", offers.save, self.conn, self.d1, {"title": "x"}, co["id"])

    def test_validation(self):
        for bad, code in (({"title": ""}, "title_required"), ({"valid_to": None}, "invalid_dates"), ({"valid_to": "2020-01-01"}, "invalid_dates"),
                          ({"items": [{"product_id": self.p}]}, "invalid_price"), ({"items": [{"product_id": 99999, "price_p": 5}]}, "product_unavailable")):
            self.err(code, self.make, **bad)
        self.err("no_items", self.make, items=[])

    def test_public_page_and_opt_out(self):
        o = self.make(title="<b>Deal</b>")
        html = exports.offer_html(offers.public(self.conn, o["token"]), db.get_settings(self.conn))
        self.assertIn("&lt;b&gt;Deal", html)
        self.assertIn("£9.00", html)
        self.assertNotIn("£8.00", html)                                                              # the distributor's price stays private
        self.assertIn("wa.me/447881484338", html)
        a = offers.audience(self.conn, self.adm, o["id"], "https://x.test")
        self.assertIn("https://x.test/o/" + o["token"], a["text"])
        self.assertNotIn(self.c4["id"], [c["id"] for c in offers.audience(self.conn, self.d1, o["id"], "")["customers"]])
        self.err("channel_not_configured", offers.send, self.conn, self.adm, o["id"], {"channel": "whatsapp", "customer_ids": [self.c1["id"]]}, "")
        old = outbox.TRANSPORTS["whatsapp"]
        outbox.TRANSPORTS["whatsapp"] = FakeWa()
        try:
            self.conn.execute("UPDATE accounts SET offers_opt_out=1 WHERE id=?", (self.c4["id"],))
            self.conn.execute("UPDATE accounts SET whatsapp_number='+447700900444' WHERE id=?", (self.c4["id"],))
            r = offers.send(self.conn, self.adm, o["id"], {"channel": "whatsapp", "customer_ids": [self.c1["id"], self.c4["id"]]}, "")
            self.assertEqual((r["queued"], len(r["skipped"])), (1, 1))
        finally:
            outbox.TRANSPORTS["whatsapp"] = old
        offers.set_status(self.conn, self.adm, o["id"], "ended")
        self.assertIsNone(offers.public(self.conn, o["token"]))
        self.assertIsNone(offers.public(self.conn, "nope"))


class TestBasketRequests(Base):
    def test_request_becomes_order(self):
        r = order_requests.create(self.conn, self.c1, [{"product_id": self.p, "qty": 2}], "hi")
        self.assertIn(r["id"], [x["id"] for x in order_requests.listing(self.conn, self.d1, "new")])
        self.assertNotIn(r["id"], [x["id"] for x in order_requests.listing(self.conn, self.d2)])
        o = orders.create_reservation(self.conn, self.d1, self.c1["id"], [{"product_id": self.p, "qty": 2}], request_id=r["id"])["order"]
        row = self.conn.execute("SELECT status, reservation_id FROM order_requests WHERE id=?", (r["id"],)).fetchone()
        self.assertEqual(tuple(row), ("converted", o["id"]))
        self.err("bad_status", order_requests.close, self.conn, self.d1, r["id"])

    def test_limits(self):
        self.err("product_unavailable", order_requests.create, self.conn, self.c1, [{"product_id": 99999, "qty": 1}])
        r = order_requests.create(self.conn, self.c1, [{"product_id": self.p, "qty": 2}])
        self.err("not_found", order_requests.close, self.conn, self.c4, r["id"])
        order_requests.close(self.conn, self.c1, r["id"])


class TestAgent(Base):
    def ask(self, text, cust=None):
        return wa_agent.answer(self.conn, text, cust, whatsapp_in.parse_text(self.conn, text), "https://x.test")

    def test_understands_arabic_and_english(self):
        for q, name in (("هل عصير راني مانجو متوفر؟", "Rani Mango Juice"), ("Do you have Rani mango juice?", "Rani Mango Juice"), ("عندكم سمن الكماريا", "Kamaria Ghee"),
                        ("كم سعر شاي الكبوس الأخضر؟", "Al Kbous Green Tea"), ("is Mawada apple cider vinegar in stock", "Mawada Apple Cider Vinegar"), ("بكم التمر العجوة", "Arab Badya Dates Ajwa"),
                        ("متوفر شارك؟", "Shark Energy Drink"), ("هل يوجد زيت شعر فاتيكا باللوز", "Vatika Almond Hair Oil")):
            a = self.ask(q)
            self.assertEqual(a["intent"], "enquiry", q)
            self.assertIn(name, a["reply"], q)
            self.assertTrue(a["sure"], q)
            self.assertEqual("متوفر" in a["reply"], wa_agent.lang_of(q) == "ar", q)

    def test_unknown_product_is_not_claimed(self):
        a = self.ask("do you have red bull?")
        self.assertFalse(a["sure"])
        self.assertTrue(a["reply"].startswith("I could not find"))
        a = self.ask("هل عندكم سيارات؟")
        self.assertFalse(a["sure"])
        self.assertIn("لم أجد", a["reply"])

    def test_prices_only_for_known_customers_and_no_stock_figures(self):
        self.assertNotIn("£", self.ask("do you have rani mango juice?")["reply"])
        r = self.ask("do you have rani mango juice?", self.c1["id"])["reply"]
        self.assertIn("£", r)
        self.conn.execute("UPDATE inventory_balances SET on_hand=137, reserved=0 WHERE product_id=(SELECT id FROM products WHERE name='Rani Mango Juice')")
        r = self.ask("do you have 20 cartons of rani mango juice?", self.c1["id"])["reply"]
        self.assertIn("20 available", r)
        self.assertNotIn("137", r)
        self.assertIn("not all 500", self.ask("do you have 500 cartons of rani mango juice?")["reply"])

    def test_orders_are_not_answered_and_offers_are(self):
        self.assertEqual(self.ask("Rani Mango Juice x 5")["intent"], "order")
        self.assertIsNone(self.ask("Rani Mango Juice x 5")["reply"])
        o = offers.save(self.conn, self.adm, {"title": "Deal", "valid_to": db.date_plus(5), "items": [{"product_id": self.p, "price_p": 900}]})
        self.assertIn("لا توجد", self.ask("ما هي العروض؟")["reply"])
        offers.set_status(self.conn, self.adm, o["id"], "active")
        self.assertIn("https://x.test/o/", self.ask("هل عندكم عروض؟")["reply"])
        self.assertEqual(self.ask("السلام عليكم")["intent"], "hello")

    def payload(self, body, mid):
        return {"entry": [{"changes": [{"value": {"messages": [{"id": mid, "from": "447700900101", "type": "text", "text": {"body": body}}]}}]}]}

    def test_webhook_sends_once_and_closes(self):
        old, fake = outbox.TRANSPORTS["whatsapp"], FakeWa()
        outbox.TRANSPORTS["whatsapp"] = fake
        try:
            for _ in range(2):
                whatsapp_in.handle_payload(self.conn, self.payload("do you have rani mango juice?", "w1"))
            self.assertEqual(len(fake.out), 1)
            get = lambda m: dict(self.conn.execute("SELECT * FROM wa_messages WHERE wa_message_id=?", (m,)).fetchone())
            self.assertEqual(get("w1")["status"], "answered")
            whatsapp_in.handle_payload(self.conn, self.payload("do you have red bull?", "w2"))
            self.assertEqual((get("w2")["status"], len(fake.out)), ("new", 2))                         # answered politely, still waits for a person
            fake.ok = False
            whatsapp_in.handle_payload(self.conn, self.payload("do you have rani mango juice?", "w3"))
            self.assertEqual(get("w3")["status"], "new")
            fake.ok = True
            db_set = "UPDATE settings SET value='0' WHERE key='wa_agent_on'"
            self.conn.execute(db_set)
            whatsapp_in.handle_payload(self.conn, self.payload("do you have rani mango juice?", "w4"))
            self.assertEqual((get("w4")["status"], len(fake.out)), ("new", 2))
            self.assertTrue(get("w4")["reply"])                                                       # kept as a suggestion
            self.assertEqual(whatsapp_in.reply(self.conn, self.adm, get("w4")["id"], "Yes")["status"], "answered")
            self.conn.execute("UPDATE settings SET value='1' WHERE key='wa_agent_on'")
            for i in range(30):
                whatsapp_in.handle_payload(self.conn, self.payload("do you have rani mango juice?", "loop%d" % i))
            self.assertLessEqual(len(fake.out), 3 + whatsapp_in.MAX_REPLIES_PER_HOUR)
        finally:
            outbox.TRANSPORTS["whatsapp"] = old


class TestScan(Base):
    def test_link_keeps_other_labels(self):
        before = dict(self.conn.execute("SELECT * FROM products WHERE id=?", (self.p,)).fetchone())
        import barcodes
        code = barcodes.with_check("629110000001")
        self.err("code_unknown", warehouse_ops.resolve_light, self.conn, code)
        warehouse_ops.link_code(self.conn, self.adm, self.p, code, "unit")
        self.assertEqual(warehouse_ops.resolve_light(self.conn, code)["product"]["id"], self.p)
        after = dict(self.conn.execute("SELECT * FROM products WHERE id=?", (self.p,)).fetchone())
        self.assertEqual((before["carton_barcode"], before["pick_location"]), (after["carton_barcode"], after["pick_location"]))


if __name__ == "__main__":
    unittest.main()
