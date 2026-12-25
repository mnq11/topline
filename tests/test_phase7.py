"""The whole system together: random trading, then every section must agree with every other to the penny. Refunds, stock value, one price everywhere."""
import collections
import random
import unittest

from test_phase5 import ApiError, Base, accounting, billing, catalog, db, orders, pos, profits
import containers, expenses, inventory, purchasing, receivables, reports, seed  # noqa: E401,E402


class Whole(Base):
    also = []                      # more product ids to trade in

    def setUp(self):
        super().setUp()
        for t in ("price", ):                                   # start again from the plain demo data, without the fixture's direct cost edits
            self.conn.close()
            db.DB_PATH = db.DB_PATH + t
            self.conn = db.connect()
            db.migrate(self.conn)
            seed.run(self.conn, demo=True)
        self.conn.execute("UPDATE accounts SET credit_limit_p=NULL, credit_hold=0")

    def q(self, sql, *a):
        return self.conn.execute(sql, a).fetchone()[0] or 0

    def differences(self):
        c, bal, q = self.conn, self.bal, self.q
        ov, split = profits.overview(c), profits.company_split(c).values()
        owed = q("SELECT SUM(total_p-credited_p-paid_p) FROM invoices")
        stock = q("SELECT SUM(qty_remaining*COALESCE(unit_cost_p,0)) FROM stock_batches") + q(
            """SELECT SUM((b.on_hand-COALESCE((SELECT SUM(qty_remaining) FROM stock_batches s WHERE s.product_id=b.product_id),0))*COALESCE(b.loose_cost_p,p.cost_p,0))
               FROM inventory_balances b JOIN products p ON p.id=b.product_id""")
        charges = q("SELECT SUM(net_p) FROM invoice_charges") - q("SELECT SUM(net_p) FROM credit_note_charges")
        customers = [r[0] for r in c.execute("SELECT DISTINCT customer_account_id FROM invoices")]
        st = [receivables.statement(c, self.adm, x) for x in customers]
        return {
            "trial balance": 0 if accounting.trial_balance(c)["balanced"] else 1, "balance sheet": 0 if accounting.balance_sheet(c)["balanced"] else 1,
            "receivables": bal("1100") - owed, "statements": sum(s["closing_p"] for s in st) - owed,
            "statement totals": sum(t["invoices_p"] - t["payments_p"] - t["credits_p"] + t["refunds_p"] for t in (s["totals"] for s in st)) - owed,
            "ageing": receivables.ageing(c)["totals"]["total_p"] - reports.dashboard(c, self.adm)["outstanding_p"],
            "ageing less credits": receivables.ageing(c)["totals"]["total_p"] - sum(s["credit_p"] for s in st) - owed,
            "payments": q("SELECT SUM(paid_p) FROM invoices") - q("SELECT SUM(amount_p) FROM payments"),
            "payables": -bal("2000") - q("SELECT SUM(total_p-paid_p) FROM supplier_bills WHERE status<>'void'"),
            "distributor profit owed": -bal("2350") - sum(o["earned_p"] - o["paid_p"] for o in ov),
            "distributor statements": sum(profits.statement(c, self.adm, o["id"])["closing_p"] - o["earned_p"] + o["paid_p"] for o in ov),
            "distributor profit cost": sum(o["dist_profit_p"] for o in split) - bal("5950"), "cost of sales": sum(o["cost_p"] for o in split) - bal("5000"),
            "sales": sum(o["sales_p"] for o in split) + charges + bal("4000") + bal("4100"),
            "vat out": -bal("2200") - q("SELECT SUM(vat_p) FROM invoices") + q("SELECT SUM(vat_p) FROM credit_notes"),
            "vat in": bal("2210") - q("SELECT SUM(vat_p) FROM supplier_bills WHERE status<>'void'") - q("SELECT SUM(total_p-cost_p) FROM expenses WHERE status='approved'"),
            "stock value": bal("1200") - stock,
            "reserved": q("SELECT SUM(reserved) FROM inventory_balances") - q("SELECT SUM(i.qty_reserved) FROM reservation_items i JOIN reservations r ON r.id=i.reservation_id WHERE r.status='active'"),
            "movements": q("SELECT SUM(on_hand) FROM inventory_balances") - q("SELECT SUM(qty) FROM stock_movements"),
            "links": len(c.execute("PRAGMA foreign_key_check").fetchall())}

    def trade(self, seed_no, steps):
        R, c, adm = random.Random(seed_no), self.conn, self.adm
        prods = [r[0] for r in c.execute("SELECT p.id FROM products p JOIN inventory_balances i ON i.product_id=p.id WHERE p.active=1 ORDER BY on_hand DESC, p.id LIMIT 25")] + self.also
        customers = [dict(r) for r in c.execute("SELECT * FROM accounts WHERE role='customer' AND status='active'")]
        dists = {d["id"]: d for d in (self.d1, self.d2)}
        sup, done = self.q("SELECT MIN(id) FROM suppliers"), collections.Counter()

        def pick(sql, *a):
            r = c.execute(sql + " ORDER BY id", a).fetchall()
            if not r:
                raise ApiError(0, "none", "")
            return R.choice(r)

        def order():
            cu = R.choice(customers)
            act = dists.get(cu["created_by_id"]) if R.random() < .7 else None
            lines = [{"product_id": p, "qty": R.randint(1, 6)} for p in R.sample(prods, R.randint(1, 3))]
            for ln in lines:
                if R.random() < .3:
                    ln.update(disc_kind="pct", disc_value=R.choice([100, 250, 333]))
            orders.create_reservation(c, act or adm, cu["id"], lines, charges=[{"kind": "shipping", "description": "D", "amount_p": R.randint(100, 999)}] if R.random() < .3 else None)

        def invoice():
            orders.convert_to_invoice(c, adm, pick("SELECT id FROM reservations WHERE status='active'")[0])

        def cancel():
            orders.cancel_reservation(c, adm, pick("SELECT id FROM reservations WHERE status='active'")[0])

        def pay():
            i = pick("SELECT id, total_p-credited_p-paid_p AS due FROM invoices WHERE status<>'void' AND total_p-credited_p>paid_p")
            billing.record_payment(c, adm, i["id"], i["due"] if R.random() < .6 else R.randint(1, i["due"]), R.choice(["cash", "card", "bank_transfer"]))

        def credit():
            inv = billing.get_invoice(c, pick("SELECT id FROM invoices WHERE status<>'void'")[0])
            it = R.choice(inv["items"])
            if it["qty"] > it["credited_qty"]:
                billing.create_credit_note(c, adm, inv["id"], [{"invoice_item_id": it["id"], "qty": R.randint(1, it["qty"] - it["credited_qty"])}], "returned", restock=R.random() < .6)

        def refund():
            i = pick("SELECT id, customer_account_id AS cu, paid_p-(total_p-credited_p) AS owed FROM invoices WHERE paid_p>total_p-credited_p")
            other = c.execute("SELECT id, total_p-credited_p-paid_p AS due FROM invoices WHERE customer_account_id=? AND total_p-credited_p>paid_p", (i["cu"],)).fetchone()
            if other and R.random() < .5:
                return billing.refund(c, adm, i["id"], min(i["owed"], other["due"]), to_invoice=other["id"])
            billing.refund(c, adm, i["id"], R.randint(1, i["owed"]), R.choice(["cash", "card"]))

        def purchase():
            po = purchasing.save_po(c, adm, {"supplier_id": sup, "items": [{"product_id": R.choice(prods), "qty": R.randint(5, 30), "unit_cost_p": R.randint(100, 900)}]})
            purchasing.set_po_status(c, adm, po["id"], "send")
            purchasing.receive_po(c, adm, po["id"], [{"item_id": x["id"], "qty": x["qty"]} for x in purchasing.get_po(c, po["id"])["items"]])
            bill = purchasing.create_bill(c, adm, {"po_id": po["id"], "supplier_id": sup})
            purchasing.pay_bill(c, adm, bill["id"], R.randint(1, bill["total_p"]), "bank_transfer")

        def expense(category="fuel", vat=100):
            e = expenses.save(c, adm, {"vendor": "V%06d" % R.randint(0, 999999), "expense_date": db.today(), "category": category, "total_c": R.randint(1000, 9000), "vat_c": vat, "pay_method": "card"})
            expenses.approve(c, adm, e["id"])
            return e["id"]

        def container():
            k = containers.save(c, adm, {"items": [{"product_id": p, "qty": R.randint(5, 40), "unit_cost_p": R.randint(100, 900)} for p in R.sample(prods, 2)], "costs": []})["id"]
            expenses.link(c, adm, expense(R.choice(["loading", "storage", "clearance"])), k)
            containers.receive(c, adm, k)

        def void():
            expenses.void(c, adm, expense())

        def payout():
            d = R.choice(list(dists))
            free = profits.detail(c, adm, d)["summary"]["available_p"]
            if free > 0:
                profits.payout(c, adm, d, {"amount_p": R.randint(1, free)})

        def count():
            inventory.adjust_stock(c, adm, R.choice(prods), R.choice([-2, -1, 1, 3]), "count")

        def receive_without_cost():
            inventory.receive_stock(c, adm, [{"product_id": R.choice(prods), "qty": 4}])

        def new_cost():
            p = dict(c.execute("SELECT * FROM products WHERE id=?", (R.choice(prods),)).fetchone(), cost_p=R.randint(100, 900))
            catalog.save_product(c, p, p["id"])

        ops = [order] * 6 + [invoice] * 6 + [pay] * 4 + [credit] * 3 + [refund] * 2 + [cancel, purchase, expense, container, void, payout, count, receive_without_cost, new_cost]
        for _ in range(steps):
            op = R.choice(ops)
            try:
                op()
                done[op.__name__] += 1
            except ApiError as e:
                self.assertIn(e.code, ("none", "product_unavailable", "discount_too_large", "below_reserved", "sale_below_own", "not_convertible", "nothing_reserved"), "%s: %s" % (op.__name__, e))
        self.assertEqual(len(done), len(set(ops)), done)
        return done

    def test_every_section_agrees(self):
        self.assertEqual({k: v for k, v in self.differences().items() if v}, {})
        for n in (1, 2):
            self.trade(n, 220)
            self.assertEqual({k: v for k, v in self.differences().items() if v}, {}, "seed %d" % n)

    def test_one_price_everywhere(self):
        c, n = self.conn, 0
        for cu in [dict(r) for r in c.execute("SELECT * FROM accounts WHERE role='customer' AND status='active'")]:
            for p in catalog.list_products(c, cu, cu)[::4]:
                q = p["min_order_qty"] or 1
                want = catalog.price_for(c, cu, p["id"], q)[1]["unit_price_p"]
                got = pos.quote(c, [{"product_id": p["id"], "qty": q}], cu["id"])
                self.assertEqual((got.get("items") or got.get("lines"))[0]["unit_price_p"], want, p["sku"])
                n += 1
        self.assertGreater(n, 50)


class TestRefund(Base):
    def test_refund_and_move(self):
        a, b = self.invoice(self.adm, self.c1, 4), self.invoice(self.adm, self.c1, 2)
        billing.record_payment(self.conn, self.adm, a["id"], a["total_p"], "card")
        self.err("over_refund", billing.refund, self.conn, self.adm, a["id"], 1)
        billing.create_credit_note(self.conn, self.adm, a["id"], [{"invoice_item_id": a["items"][0]["id"], "qty": 4}], "returned", restock=True)
        due = billing.get_invoice(self.conn, a["id"])["refund_due_p"]
        self.assertEqual(due, a["total_p"])
        self.err("overpayment", billing.refund, self.conn, self.adm, a["id"], due, to_invoice=b["id"])
        other = self.invoice(self.adm, self.c4, 1)
        self.err("invoice_mismatch", billing.refund, self.conn, self.adm, a["id"], 1, to_invoice=other["id"])
        bank, ar = self.bal("1000"), self.bal("1100")
        billing.refund(self.conn, self.adm, a["id"], b["total_p"], to_invoice=b["id"], idem="k")
        self.assertTrue(billing.refund(self.conn, self.adm, a["id"], b["total_p"], to_invoice=b["id"], idem="k")["replayed"])
        self.assertEqual((billing.get_invoice(self.conn, b["id"])["status"], self.bal("1000"), self.bal("1100")), ("paid", bank, ar))
        rest = due - b["total_p"]
        inv = billing.refund(self.conn, self.adm, a["id"], rest, "bank_transfer", "BACS")["invoice"]
        self.assertEqual((inv["refund_due_p"], inv["paid_p"], inv["status"], self.bal("1000") - bank), (0, 0, "void", -rest))

    def test_full_return_corrects_the_profit_invoice(self):
        inv = self.invoice(self.d1, self.c1, 2)
        profits.invoice_profit(self.conn, self.d1, self.d1["id"])
        billing.create_credit_note(self.conn, self.adm, inv["id"], [{"invoice_item_id": inv["items"][0]["id"], "qty": 2}], "damaged")
        self.assertEqual(profits.documents(self.conn, self.adm, self.d1["id"])["uninvoiced_p"], -inv["items"][0]["dist_profit_p"])


if __name__ == "__main__":
    unittest.main()
