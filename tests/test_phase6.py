"""Distributor price floor, landed cost split, linked expenses, distributor documents and statements, divider pages, payment method."""
import base64
import unittest

import test_phase5 as p5
from test_phase5 import Base, accounting, billing, catalog, db, exports, orders, profits
import catalogue_html, containers, covers, dist_docs, expenses, receivables  # noqa: E401,E402

PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 50).decode()


class TestExample(Base):
    """The client's own example: company price 20, customer price 22, profit 2."""

    def setUp(self):
        super().setUp()
        self.conn.execute("UPDATE products SET base_price_p=2500 WHERE id=?", (self.p,))
        self.conn.execute("DELETE FROM price_rules WHERE product_id=?", (self.p,))
        catalog.set_customer_prices(self.conn, self.adm, self.p, [{"account_id": self.d1["id"], "unit_price_p": 2000}], distributors=True)

    def cust(self, v):
        return catalog.set_customer_prices(self.conn, self.d1, self.p, [{"account_id": self.c1["id"], "unit_price_p": v}])

    def test_floor(self):
        self.err("below_own_price", self.cust, 1999)
        self.cust(2000)
        self.assertEqual(self.invoice(self.d1, self.c1, 1)["items"][0]["dist_profit_p"], 0)
        self.cust(2200)
        inv = self.invoice(self.d1, self.c1, 1)
        self.assertEqual((inv["items"][0]["dist_unit_p"], inv["items"][0]["line_net_p"], inv["items"][0]["dist_profit_p"]), (2000, 2200, 200))
        order = lambda **k: orders.create_reservation(self.conn, self.d1, self.c1["id"], [dict({"product_id": self.p, "qty": 1}, **k)])
        self.err("discount_too_large", order, disc_kind="amount", disc_value=201)
        order(disc_kind="amount", disc_value=200)

    def test_raising_the_distributor_price_blocks_old_customer_prices(self):
        self.cust(2200)
        r = catalog.set_customer_prices(self.conn, self.adm, self.p, [{"account_id": self.d1["id"], "unit_price_p": 2300}], distributors=True)
        self.assertEqual(r["below"], [self.c1["business_name"]])
        self.err("sale_below_own", orders.create_reservation, self.conn, self.d1, self.c1["id"], [{"product_id": self.p, "qty": 1}])
        self.err("forbidden", catalog.set_customer_prices, self.conn, self.d1, self.p, [], distributors=True)

    def test_documents_never_count_twice(self):
        profits.invoice_profit(self.conn, self.d1, self.d1["id"])                              # the demo's own profit
        self.cust(2200)
        inv = self.invoice(self.d1, self.c1, 3)
        led = self.conn.execute("SELECT COUNT(*) FROM journal_entries").fetchone()[0]
        d = profits.invoice_profit(self.conn, self.d1, self.d1["id"], [inv["id"]])
        self.assertEqual(d["total_p"], 600)
        self.err("nothing_to_invoice", profits.invoice_profit, self.conn, self.d1, self.d1["id"], [inv["id"]])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM journal_entries").fetchone()[0], led)
        self.err("invoice_not_found", profits.document, self.conn, self.d2, d["id"])
        self.err("forbidden", profits.invoice_profit, self.conn, self.d2, self.d1["id"])
        doc = profits.document(self.conn, self.adm, d["id"])
        self.assertEqual((doc["state"], doc["items"][0]["sales_p"], doc["items"][0]["dist_value_p"]), ("unpaid", 6600, 6000))
        self.assertIn("£66.00", dist_docs.profit_invoice(doc, db.get_settings(self.conn)))
        # one returned: the next document carries the correction
        billing.create_credit_note(self.conn, self.adm, inv["id"], [{"invoice_item_id": inv["items"][0]["id"], "qty": 1}], "returned", restock=True)
        self.err("nothing_to_invoice", profits.invoice_profit, self.conn, self.d1, self.d1["id"])
        self.invoice(self.d1, self.c1, 2)
        self.assertEqual(profits.invoice_profit(self.conn, self.d1, self.d1["id"])["total_p"], 200)
        profits.void_document(self.conn, self.adm, d["id"])
        self.assertEqual(profits.documents(self.conn, self.adm, self.d1["id"])["uninvoiced_p"], 600)

    def test_distributor_copy(self):
        self.cust(2200)
        inv = billing.get_invoice(self.conn, self.invoice(self.d1, self.c1, 3)["id"], self.d1)
        billing.after_credits(self.conn, inv)
        html = dist_docs.distributor_invoice(inv, self.d1, db.get_settings(self.conn))
        for x in ("£20.00", "£60.00", "£66.00", "£6.00", "not a VAT invoice"):
            self.assertIn(x, html)
        self.assertNotIn("£5.00", html)                                                          # purchase cost

    def test_statement(self):
        before = profits.statement(self.conn, self.d1, self.d1["id"])
        self.cust(2200)
        inv = self.invoice(self.d1, self.c1, 3, disc_kind="amount", disc_value=300)
        s = profits.statement(self.conn, self.d1, self.d1["id"])
        diff = lambda k: s["totals"][k] - before["totals"][k]
        self.assertEqual([diff(k) for k in ("gross_p", "discount_p", "sales_p", "dist_value_p", "profit_p")], [6600, 300, 6300, 6000, 300])
        self.assertEqual(s["closing_p"], s["now"]["remaining_p"])
        self.assertEqual(s["closing_p"], s["lines"][-1]["balance_p"])
        billing.record_payment(self.conn, self.adm, inv["id"], inv["due_p"], "cash", None)
        profits.payout(self.conn, self.adm, self.d1["id"], {"amount_p": 300})
        s = profits.statement(self.conn, self.adm, self.d1["id"])
        self.assertEqual((s["now"]["settled_p"], s["totals"]["settled_p"], s["now"]["due_p"]), (300, 300, before["now"]["due_p"]))
        later = profits.statement(self.conn, self.adm, self.d1["id"], db.date_plus(1), db.date_plus(9))
        self.assertEqual((later["opening_p"], later["closing_p"], later["lines"], later["totals"]["sales_p"]), (s["closing_p"], s["closing_p"], [], 0))
        self.err("forbidden", profits.statement, self.conn, self.d2, self.d1["id"])
        self.assertIn("DISTRIBUTOR STATEMENT", dist_docs.statement(s, db.get_settings(self.conn)))
        self.assertIn("Distributor profit", profits.statement_csv(s))

    def test_company_and_distributor_profit_are_apart(self):
        a = profits.company_split(self.conn).get(self.d1["id"], {"company_p": 0, "dist_profit_p": 0})
        self.cust(2200)
        self.invoice(self.d1, self.c1, 2)                                                        # 44 - cost 10 - distributor 4
        b = profits.company_split(self.conn)[self.d1["id"]]
        self.assertEqual((b["company_p"] - a["company_p"], b["dist_profit_p"] - a["dist_profit_p"]), (3000, 400))

    def test_customer_statement_links_payments_to_invoices(self):
        inv = self.invoice(self.adm, self.c1, 2)
        billing.record_payment(self.conn, self.adm, inv["id"], 100, "cash", None)
        st = receivables.statement(self.conn, self.adm, self.c1["id"])
        pay = [l for l in st["lines"] if l["type"] == "payment" and l["invoice"] == inv["code"]]
        self.assertEqual((len(pay), pay[0]["credit_p"], pay[0]["ref"][:4]), (1, 100, "PAY-"))
        self.assertEqual(st["totals"]["invoices_p"] - st["totals"]["payments_p"] - st["totals"]["credits_p"], st["closing_p"] - st["opening_p"])
        self.assertIn(inv["code"], exports.statement_html(st, db.get_settings(self.conn)))


class TestCosting(Base):
    def test_split_markup_and_discount(self):
        r = containers.compute([{"qty": 100, "unit_cost_p": 1000, "sell_price_p": 2000, "sell_disc_bp": 1000}, {"qty": 100, "unit_cost_p": 3000, "sell_price_p": 4000}],
                               [{"amount_p": 40000, "kind": "freight"}, {"amount_p": 10001, "kind": "clearance"}])
        a, b = r["lines"]
        self.assertEqual((a["ship_p"], b["ship_p"], a["ship_unit_p"]), (10000, 30000, 100))                     # by value 1:3
        self.assertEqual(a["other_p"] + b["other_p"], 10001)
        self.assertEqual((r["ship_p"], r["other_p"], r["extra_p"], r["landed_p"]), (40000, 10001, 50001, 450001))
        self.assertEqual((a["sell_net_p"], a["revenue_p"]), (1800, 180000))
        self.assertEqual(a["profit_p"], 180000 - a["landed_total_p"])
        self.assertEqual((a["markup_pct"], a["margin_pct"]), (60.0, 37.5))
        self.assertEqual(sum(x["landed_total_p"] for x in r["lines"]), r["landed_p"])

    def exp(self, **k):
        d = dict({"vendor": "Forklift Co", "expense_date": db.today(), "category": "loading", "total_c": 12000, "vat_c": 2000, "pay_method": "card"}, **k)
        return expenses.approve(self.conn, self.adm, expenses.save(self.conn, self.adm, d)["id"])

    def bal(self, code):
        return super().bal(code)

    def test_link_moves_the_cost_once(self):
        c = containers.save(self.conn, self.adm, {"items": [{"product_id": self.p, "qty": 10, "unit_cost_p": 1000}], "costs": []})
        a5200, a2100, a2210 = self.bal("5200"), self.bal("2100"), self.bal("2210")
        x = self.exp()
        self.assertEqual(self.bal("5200") - a5200, 10000)
        expenses.link(self.conn, self.adm, x["id"], c["id"])
        self.assertEqual((self.bal("5200") - a5200, self.bal("2100") - a2100, self.bal("2210") - a2210), (0, 10000, 2000))
        got = containers.get(self.conn, c["id"])
        self.assertEqual((got["other_p"], got["landed_p"], got["expenses"][0]["kind"]), (10000, 20000, "loading"))
        c2 = containers.save(self.conn, self.adm, {"items": [{"product_id": self.p, "qty": 1, "unit_cost_p": 1}], "costs": []})
        self.err("expense_linked", expenses.link, self.conn, self.adm, x["id"], c2["id"])
        expenses.link(self.conn, self.adm, x["id"], None)
        self.assertEqual((self.bal("5200") - a5200, self.bal("2100") - a2100), (10000, 0))
        expenses.link(self.conn, self.adm, x["id"], c["id"])
        expenses.void(self.conn, self.adm, x["id"])                                              # cancelled while linked: every account is back where it was
        self.assertEqual((self.bal("5200") - a5200, self.bal("2100") - a2100, self.bal("2210") - a2210), (0, 0, 0))
        y = self.exp(invoice_no="Z1")
        expenses.link(self.conn, self.adm, y["id"], c["id"])
        containers.receive(self.conn, self.adm, c["id"])
        self.err("container_received", expenses.link, self.conn, self.adm, y["id"], None)
        self.assertEqual(containers.get(self.conn, c["id"])["landed_p"], 20000)

    def test_only_approved(self):
        c = containers.save(self.conn, self.adm, {"items": [{"product_id": self.p, "qty": 10, "unit_cost_p": 1000}], "costs": [{"kind": "storage", "amount_p": 50}]})
        d = expenses.save(self.conn, self.adm, {"vendor": "V", "expense_date": db.today(), "category": "purchases", "total_c": 100})
        self.err("not_approved", expenses.link, self.conn, self.adm, d["id"], c["id"])


class TestCatalogue(Base):
    def html(self, target, **k):
        st = db.get_settings(self.conn)
        return catalogue_html.catalog_html(catalog.list_products(self.conn, self.adm, target), catalog.categories(self.conn), st, target, **k)

    def test_dividers(self):
        cov = {x["slug"]: x for x in covers.listing(self.conn)}
        plain, full = self.html(self.c1), self.html(self.c1, dividers=cov)
        used = len({p["category"] for p in catalog.list_products(self.conn, self.adm, self.c1)})
        self.assertEqual(full.count("<section"), plain.count("<section") + used)
        self.assertTrue(all(x["tagline_ar"] and x["color"] for x in cov.values()))
        self.assertIn("/media/cutouts/EN-001.webp", full)

    def test_prices_are_this_customers_only(self):
        self.conn.execute("INSERT INTO price_rules(product_id,account_id,min_qty,unit_price_p,created_at) VALUES(?,?,1,977,?)", (self.p, self.c1["id"], db.now_iso()))
        self.conn.execute("INSERT INTO price_rules(product_id,account_id,min_qty,unit_price_p,created_at) VALUES(?,?,1,955,?)", (self.p, self.c4["id"], db.now_iso()))
        h = self.html(self.c1, standard={self.p: 1000})
        self.assertIn("£9.77 <small>", h)
        self.assertIn("<s>£10.00</s>", h)
        for x in ("£9.55", "£8.00 <small>"):
            self.assertNotIn(x, h.split("Ghee")[0] if x.startswith("£8") else h)

    def test_edit_cover(self):
        d = {"title_en": "Hot <drinks>", "title_ar": "شاي", "tagline_en": "", "tagline_ar": "", "color": "#112233", "layout": "photo", "file": {"data": PNG}}
        c = covers.save(self.conn, self.adm, "tea", d)
        self.assertEqual((c["layout"], c["tagline_en"], c["custom"]), ("photo", "", True))
        self.assertEqual(covers.image(self.conn, "tea")[0], "image/png")
        h = self.html(self.c1, dividers={"tea": c})
        self.assertIn("Hot &lt;drinks&gt;", h)
        self.assertIn("/api/v1/catalogs/covers/tea/image", h)
        for bad, code in ((dict(d, color="red;"), "invalid_color"), (dict(d, layout="x"), "invalid_layout"), (dict(d, file={"data": "AAAA"}), "bad_file")):
            self.err(code, covers.save, self.conn, self.adm, "tea", bad)
        self.assertEqual(covers.reset(self.conn, self.adm, "tea")["title_en"], "Tea")

    def test_payment_method_on_invoice(self):
        inv = self.invoice(self.adm, self.c1, 1)
        st = dict(db.get_settings(self.conn), inv_pay_method="Bank transfer <only>")
        self.assertIn("Bank transfer &lt;only&gt;", exports.invoice_html(inv, st))


del Base, p5
if __name__ == "__main__":
    unittest.main()
