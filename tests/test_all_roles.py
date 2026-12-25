"""Every role over real HTTP: who may do what (every route x every role), each role's own data only, and one trading story in which
every write operation of the system is carried out by the role that does it in real life. At the end the books must agree."""
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from test_production import APP, env, free_port

SRC = open(APP, encoding="utf8").read()
PASS = {"admin": ("admin@topline.test", "Admin123!"), "distributor": ("dist1@topline.test", "Dist123!"), "customer": ("cust1@topline.test", "Cust123!"),
        "warehouse": ("wh1@topline.test", "Wh123!"), "accountant": ("acc1@topline.test", "Acc123!"), "driver": ("drv1@topline.test", "Drv123!"),
        "distributor2": ("dist2@topline.test", "Dist123!"), "customer4": ("cust4@topline.test", "Cust123!")}
ROLES = ("admin", "distributor", "customer", "warehouse", "accountant", "driver")
PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


def rows_of(r):
    """List endpoints answer with a list, or an object that holds one."""
    return r if isinstance(r, list) else r.get("items") or next((v for v in r.values() if isinstance(v, list)), [])


def routes():
    """[(method, pattern, roles or None, public)] from the source, with the names of role lists resolved."""
    sys.path.insert(0, os.path.dirname(APP))
    import perms
    names = {"perms": perms}
    for m in re.finditer(r"^([A-Z_]+) = (\[.*\]|list\(.*)$", SRC, re.M):
        try:
            names[m[1]] = eval(m[2], names)
        except NameError:
            pass
    out = []
    for m in re.finditer(r'^@route\("(\w+)", "([^"]+)"(.*)\)$', SRC, re.M):
        kw = eval("dict(%s)" % m[3].lstrip(", "), names)
        out.append((m[1], m[2], kw.get("roles"), kw.get("public", False)))
    return out


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp, cls.port = tempfile.mkdtemp(), free_port()
        cls.db = os.path.join(cls.tmp, "r.db")
        e = env(TOPLINE_DEV="1", TOPLINE_DEMO="1", TOPLINE_DB=cls.db, PORT=str(cls.port), TOPLINE_RATE_PER_MIN="1000000", TOPLINE_OUTBOX_ALLOW_TEST="1")
        e.pop("TOPLINE_PRODUCTION")
        cls.log = open(os.path.join(cls.tmp, "log"), "w+")
        cls.proc = subprocess.Popen([sys.executable, APP], env=e, stdout=cls.log, stderr=cls.log)
        for _ in range(150):
            try:
                if cls.raw("GET", "/healthz")[0] == 200:
                    break
            except OSError:
                time.sleep(0.1)
        cls.cookie, cls.done = {}, set()
        for who, (email, pw) in PASS.items():
            st, h, _b = cls.raw("POST", "/api/v1/auth/login", {"email": email, "password": pw})
            assert st == 200, (who, _b)
            cls.cookie[who] = h["Set-Cookie"].split(";")[0]
        cls.table = [(m, p, re.compile("^" + re.sub(r"<\w+>", "[^/]+", p) + "$")) for m, p, _r, _p in routes()]

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(5)
        cls.log.close()

    @classmethod
    def raw(cls, method, path, body=None, cookie=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=30)
        c.request(method, path, json.dumps(body) if body is not None else None, dict({"Content-Type": "application/json"}, **({"Cookie": cookie} if cookie else {}), **(headers or {})))
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, r.headers, data

    def ask(self, who, method, path, body=None, headers=None):
        """(status, parsed body)"""
        st, h, data = self.raw(method, "/api/v1" + path, body, self.cookie.get(who), headers)
        try:
            data = json.loads(data)
        except ValueError:
            pass
        return st, data

    def do(self, who, method, path, body=None, headers=None):
        """The operation must succeed; it counts as covered."""
        st, data = self.ask(who, method, path, body, headers)
        self.assertIn(st, (200, 201), "%s %s %s -> %s %s" % (who, method, path, st, str(data)[:300]))
        clean = path.split("?")[0]
        self.done.add(next((m, p) for m, p, rx in self.table if m == method and rx.match(clean)))
        return data

    def refuse(self, who, method, path, body=None, codes=(403, 404)):
        st, data = self.ask(who, method, path, body)
        self.assertIn(st, codes, "%s %s %s -> %s %s" % (who, method, path, st, str(data)[:200]))
        return data


class TestStory(Server):
    def test_one_business_day(self):
        A, D, C, W, F, V = ROLES                                  # admin, distributor, customer, warehouse, accountant (finance), driver
        do, today = self.do, time.strftime("%Y-%m-%d", time.gmtime())
        plus = lambda n: time.strftime("%Y-%m-%d", time.gmtime(time.time() + n * 86400))
        for who in ROLES:                                         # everyone signs in, sees a dashboard and notifications
            me = do(who, "GET", "/auth/me")
            self.assertEqual(me["account"]["role"], who)
            do(who, "GET", "/dashboard")
            n = do(who, "GET", "/notifications")
            n = rows_of(n)
            if n:
                do(who, "PATCH", "/notifications/%d/read" % n[0]["id"])
            do(who, "POST", "/notifications/read-all")
            do(who, "PATCH", "/auth/preferences", {"lang": "ar"})
        self.raw("POST", "/api/v1/auth/demo-login", {"role": "customer"})

        # ---- administrator: settings, products, prices, accounts
        do(A, "PUT", "/admin/settings", {"reservation_hold_days": 7, "min_margin_pct": 5})
        do(A, "PUT", "/admin/invoice-settings", {"inv_bank_name": "Test Bank", "inv_account_name": "Topline", "inv_sort_code": "20-00-00", "inv_account_no": "12345678"})
        cat = do(A, "GET", "/categories")[0]
        mk = lambda sku, price, cost: do(A, "POST", "/admin/products", {"sku": sku, "name": "Item " + sku, "category_id": cat["id"], "base_price_p": price, "vat_rate": 20, "cost_p": cost})["id"]
        p1, p2, p3 = mk("ZZ-001", 2500, 1000), mk("ZZ-002", 5000, 2000), mk("ZZ-003", 900, 300)
        do(A, "PUT", "/admin/products/%d" % p3, {"sku": "ZZ-003", "name": "Item three", "category_id": cat["id"], "base_price_p": 950, "vat_rate": 0, "cost_p": 310})
        do(A, "PUT", "/admin/products/%d/price-rules" % p2, {"rules": [{"role_scope": "customer", "min_qty": 5, "unit_price_p": 4800}, {"role_scope": "distributor", "min_qty": 1, "unit_price_p": 4000}]})
        do(D, "PATCH", "/products/%d" % p1, {"name_ar": "صنف"})
        cv = do(A, "GET", "/catalogs/covers")
        slug = rows_of(cv)[0]["slug"]
        do(A, "PUT", "/catalogs/covers/" + slug, {"tagline_en": "New", "color": "#114422", "layout": "photo", "file": {"data": PNG}})
        do(D, "GET", "/catalogs/covers/%s/image" % slug)
        do(A, "DELETE", "/catalogs/covers/" + slug)
        w2 = do(A, "POST", "/admin/warehouses", {"name": "Leeds", "city": "Leeds"})["id"]
        do(A, "PUT", "/admin/warehouses/%d" % w2, {"name": "Leeds depot"})
        wh = do(W, "GET", "/warehouses")
        w1 = next(x["id"] for x in rows_of(wh) if x["is_default"])
        tpl = self.raw("GET", "/api/v1/admin/pricing/template", None, self.cookie[A])[2]
        import base64
        sheet = {"filename": "p.xlsx", "data": base64.b64encode(tpl).decode()}
        do(A, "POST", "/admin/pricing/preview", sheet)
        do(A, "POST", "/admin/pricing/import", sheet)
        accounts = {a["email"]: a["id"] for a in do(A, "GET", "/accounts")}
        d1, d2, c1, c4 = (accounts[PASS[x][0]] for x in (D, "distributor2", C, "customer4"))
        new = do(D, "POST", "/accounts", {"role": "customer", "name": "New Shop", "business_name": "New Shop", "email": "shop@example.com", "password": "Shop-pass-123", "address": "1 High St", "city": "Leeds", "postcode": "LS1 1AA"})
        nid = new.get("id") or new["account"]["id"]
        self.assertNotEqual(self.raw("POST", "/api/v1/auth/login", {"email": "shop@example.com", "password": "Shop-pass-123"})[0], 200)   # waits for approval
        do(A, "PATCH", "/admin/accounts/%d/approve" % nid)
        st, h, _ = self.raw("POST", "/api/v1/auth/login", {"email": "shop@example.com", "password": "Shop-pass-123"})
        self.assertEqual(st, 200)
        self.cookie["shop"] = h["Set-Cookie"].split(";")[0]
        do("shop", "POST", "/auth/change-password", {"old_password": "Shop-pass-123", "new_password": "Shop-pass-456"})
        do(A, "PATCH", "/accounts/%d" % nid, {"credit_limit_p": 500000, "payment_terms_days": 30})
        do(A, "PATCH", "/admin/accounts/%d/status" % nid, {"status": "suspended"})
        self.assertIn(self.ask("shop", "GET", "/products")[0], (401, 403))                       # suspended: shut out at once
        do(A, "PATCH", "/admin/accounts/%d/status" % nid, {"status": "active"})
        pw = do(A, "POST", "/admin/accounts/%d/reset-password" % nid)["temp_password"]
        self.assertEqual(self.raw("POST", "/api/v1/auth/login", {"email": "shop@example.com", "password": pw})[0], 200)
        do(D, "PUT", "/accounts/%d/hidden-products" % c1, {"product_ids": [p3]})
        self.assertNotIn(p3, [p["id"] for p in do(C, "GET", "/products")])
        do(D, "PUT", "/accounts/%d/hidden-products" % c1, {"product_ids": []})

        # ---- buying: supplier, order, receipt by the storekeeper, bill and payment by the accountant
        sup = do(F, "POST", "/purchasing/suppliers", {"name": "Aden Foods", "payment_terms_days": 30, "country": "Yemen"})["id"]
        do(F, "PUT", "/purchasing/suppliers/%d" % sup, {"name": "Aden Foods Ltd", "payment_terms_days": 14})
        line = lambda p, q, u: {"product_id": p, "qty": q, "unit_cost_p": u, "vat_rate": 0}
        po = do(F, "POST", "/purchasing/orders", {"supplier_id": sup, "warehouse_id": w1, "items": [line(p1, 90, 1000), line(p2, 100, 2000)]})["id"]
        do(F, "PUT", "/purchasing/orders/%d" % po, {"supplier_id": sup, "warehouse_id": w1, "items": [line(p1, 100, 1000), line(p2, 100, 2000)]})
        do(F, "POST", "/purchasing/orders/%d/send" % po)
        its = do(W, "GET", "/purchasing/orders/%d" % po)["items"]
        do(W, "POST", "/purchasing/orders/%d/receive" % po, {"lines": [{"item_id": i["id"], "qty": 80, "batch_no": "B-%d" % i["id"], "expiry_date": plus(300)} for i in its]})
        do(F, "POST", "/purchasing/orders/%d/close" % po)
        x = do(F, "POST", "/purchasing/orders", {"supplier_id": sup, "items": [line(p1, 1, 1)]})["id"]
        do(F, "POST", "/purchasing/orders/%d/cancel" % x)
        bill = do(F, "POST", "/purchasing/bills", {"po_id": po, "supplier_id": sup, "supplier_invoice_no": "AF-1"})
        self.assertEqual(bill["net_p"], 80 * 3000)
        do(F, "POST", "/purchasing/bills/%d/payments" % bill["id"], {"amount_p": 100000, "method": "bank_transfer"})
        b2 = do(F, "POST", "/purchasing/bills", {"supplier_id": sup, "net_p": 5000, "vat_p": 1000})
        do(F, "POST", "/purchasing/bills/%d/void" % b2["id"])

        # ---- expenses: accountant enters, administrator decides; container with a linked expense
        ex = lambda **k: do(F, "POST", "/expenses", dict({"vendor": "Haulier", "expense_date": today, "category": "loading", "total_c": 12000, "vat_c": 2000, "pay_method": "card", "file": None}, **k))["id"]
        do(F, "POST", "/expenses/parse", {"text": "Haulier Ltd\nInvoice 77\nTotal £120.00"})
        e1, e2, e3 = ex(invoice_no="1"), ex(invoice_no="2"), ex(invoice_no="3")
        do(F, "PUT", "/expenses/%d" % e1, {"vendor": "Haulier Ltd", "expense_date": today, "category": "loading", "total_c": 12000, "vat_c": 2000, "pay_method": "card", "invoice_no": "1"})
        self.refuse(F, "POST", "/expenses/%d/approve" % e1)
        do(A, "POST", "/expenses/%d/approve" % e1)
        do(A, "POST", "/expenses/%d/reject" % e2, {"reason": "not ours"})
        do(A, "POST", "/expenses/%d/approve" % e3)
        do(A, "POST", "/expenses/%d/void" % e3)
        box = {"items": [{"product_id": p3, "qty": 200, "unit_cost_p": 300, "sell_price_p": 990}], "costs": [{"kind": "freight", "amount_p": 4000}]}
        do(A, "POST", "/admin/containers/preview", box)
        k = do(A, "POST", "/admin/containers", box)["id"]
        do(A, "PUT", "/admin/containers/%d" % k, dict(box, reference="CONT-9"))
        do(A, "POST", "/expenses/%d/link" % e1, {"container_id": k})
        got = do(A, "POST", "/admin/containers/%d/receive" % k)
        self.assertEqual(got["container"]["landed_p"], 60000 + 4000 + 10000)
        do(A, "POST", "/admin/containers/%d/apply-prices" % k)
        do(A, "DELETE", "/admin/containers/%d" % do(A, "POST", "/admin/containers", box)["id"])
        do(F, "POST", "/expenses/export")

        # ---- the store
        do(W, "POST", "/admin/inventory/receipts", {"items": [{"product_id": p1, "qty": 10, "unit_cost_p": 1000}], "warehouse_id": w1})
        do(W, "POST", "/admin/inventory/adjust", {"product_id": p1, "delta": -2, "note": "broken"})
        do(W, "PUT", "/admin/inventory/%d/min-level" % p1, {"min_level": 5})
        do(W, "POST", "/warehouses/transfers", {"from_id": w1, "to_id": w2, "items": [{"product_id": p2, "qty": 5}]})
        do(W, "PUT", "/warehouse/labels/%d" % p1, {"barcode": "5012345678900", "pick_location": "Z1-01"})
        do(W, "POST", "/scan/link", {"product_id": p2, "code": "4006381333931", "kind": "unit"})
        sc = do(W, "POST", "/warehouse/stocktakes", {"warehouse_id": w2})
        do(W, "POST", "/warehouse/stocktakes/%d/count" % sc["id"], {"code": "4006381333931", "qty": 4})
        ln = next(x for x in do(W, "GET", "/warehouse/stocktakes/%d" % sc["id"])["lines"] if x["product_id"] == p2)
        do(W, "PUT", "/warehouse/stocktakes/%d/lines/%d" % (sc["id"], ln["id"]), {"counted_qty": 4})
        do(W, "POST", "/warehouse/stocktakes/%d/post" % sc["id"])
        do(W, "POST", "/warehouse/stocktakes/%d/cancel" % do(W, "POST", "/warehouse/stocktakes", {"warehouse_id": w2})["id"])
        e = do(W, "POST", "/warehouse/exceptions", {"kind": "damaged", "product_id": p1, "qty": 1, "note": "wet"})
        do(W, "POST", "/warehouse/exceptions/%d/resolve" % e["id"], {"resolution": "thrown away", "write_off": True})

        # ---- quality
        z = do(A, "POST", "/quality/zones", {"name": "Cold room 9", "min_c": 0, "max_c": 5})["id"]
        do(A, "PUT", "/quality/zones/%d" % z, {"name": "Cold room nine", "min_c": 1, "max_c": 5})
        do(W, "POST", "/quality/zones/%d/temps" % z, {"temp_c": 9.5, "note": "door open"})
        nc = do(W, "POST", "/quality/non-conformances", {"source": "receipt", "severity": "minor", "description": "torn box"})["id"]
        do(W, "PUT", "/quality/non-conformances/%d" % nc, {"corrective_action": "told supplier"})
        do(W, "POST", "/quality/non-conformances/%d/close" % nc, {"corrective_action": "told supplier"})
        bs = do(W, "GET", "/quality/batches")
        batch = next(b for b in rows_of(bs) if b["sku"] == "ZZ-002")["id"]
        do(W, "POST", "/quality/batches/%d/quarantine" % batch, {"reason": "check"})
        self.refuse(W, "POST", "/quality/batches/%d/release" % batch)
        do(A, "POST", "/quality/batches/%d/release" % batch)

        # ---- packing
        bom = {"name": "Mix", "output_product_id": p3, "output_qty": 10, "items": [{"product_id": p1, "qty": 1}], "labour_p": 100}
        b = do(W, "POST", "/production/boms", bom)["id"]
        do(W, "PUT", "/production/boms/%d" % b, dict(bom, name="Mix 2"))
        o = do(W, "POST", "/production/orders", {"bom_id": b, "runs": 2, "warehouse_id": w1})["id"]
        do(W, "POST", "/production/orders/%d/complete" % o, {"output_qty": 20})
        do(W, "POST", "/production/orders/%d/cancel" % do(W, "POST", "/production/orders", {"bom_id": b, "runs": 1})["id"])

        # ---- the client's example: company price 20, customer price 22, never below 20
        do(A, "PUT", "/products/%d/customer-prices?for=distributors" % p1, {"prices": [{"account_id": d1, "unit_price_p": 2000}]})
        self.assertEqual(self.ask(D, "PUT", "/products/%d/customer-prices" % p1, {"prices": [{"account_id": c1, "unit_price_p": 1999}]})[1]["error"]["code"], "below_own_price")
        do(D, "PUT", "/products/%d/customer-prices" % p1, {"prices": [{"account_id": c1, "unit_price_p": 2200}]})
        mine = next(p for p in do(C, "GET", "/products") if p["id"] == p1)
        self.assertEqual(mine["unit_price_p"], 2200)
        self.assertNotIn("cost_p", mine)
        rq = do(C, "POST", "/order-requests", {"items": [{"product_id": p1, "qty": 10}], "note": "please"})["id"]
        order = do(D, "POST", "/reservations", {"customer_id": c1, "items": [{"product_id": p1, "qty": 10}], "request_id": rq})["order"]
        do(D, "PUT", "/reservations/%d/pricing" % order["id"], {"items": [{"id": order["items"][0]["id"], "disc_kind": "amount", "disc_value": 500}]})
        inv = do(D, "POST", "/reservations/%d/convert-to-invoice" % order["id"])["invoice_id"]
        full = do(C, "GET", "/invoices/%d" % inv)
        self.assertEqual((full["subtotal_p"], full["vat_p"], full["total_p"]), (21500, 4300, 25800))
        self.assertEqual([k for k in ("dist_unit_p", "dist_profit_p", "unit_cost_p", "cost_total_p") if full["items"][0].get(k) is not None], [])
        self.assertEqual(do(D, "GET", "/invoices/%d" % inv)["items"][0]["dist_profit_p"], 1500)
        do(C, "POST", "/order-requests/%d/close" % do(C, "POST", "/order-requests", {"items": [{"product_id": p1, "qty": 1}]})["id"])
        o2 = do(D, "POST", "/reservations", {"customer_id": c1, "items": [{"product_id": p1, "qty": 1}]})["order"]["id"]
        do(D, "POST", "/reservations/%d/cancel" % o2)
        o3 = do(D, "POST", "/reservations", {"customer_id": c1, "items": [{"product_id": p2, "qty": 500}]})["order"]
        do(D, "POST", "/backorders/%d/cancel" % o3["backorders"][0]["id"])
        do(A, "POST", "/dev/age-reservation", {"id": o3["id"], "hours": 24 * 30})
        do(A, "POST", "/dev/run-cron")
        self.assertEqual(do(D, "GET", "/reservations/%d" % o3["id"])["status"], "expired")

        # ---- picking and delivery
        pl = do(W, "POST", "/warehouse/pick-lists", {"invoice_id": inv})
        do(W, "POST", "/warehouse/pick-lists/%d/start" % pl["id"])
        do(W, "POST", "/warehouse/pick-lists/%d/scan" % pl["id"], {"code": "5012345678900", "qty": 1})
        do(W, "PUT", "/warehouse/pick-lists/%d/items/%d" % (pl["id"], do(W, "GET", "/warehouse/pick-lists/%d" % pl["id"])["items"][0]["id"]), {"picked_qty": 10})
        do(W, "POST", "/warehouse/pick-lists/%d/complete" % pl["id"])
        driver = accounts.get(PASS[V][0]) or do(V, "GET", "/auth/me")["account"]["id"]
        car = do(A, "POST", "/fleet/vehicles", {"plate": "TT26 ZZZ", "name": "Van 9", "kind": "van"})["id"]
        do(A, "PUT", "/fleet/vehicles/%d" % car, {"name": "Van nine"})
        do(V, "POST", "/fleet/vehicles/%d/check" % car, {"passed": True, "odometer_km": 100})
        do(V, "POST", "/fleet/vehicles/%d/fuel" % car, {"litres": 40, "cost_p": 6000, "odometer_km": 120})
        do(W, "POST", "/fleet/vehicles/%d/service" % car, {"kind": "service", "cost_p": 9000, "odometer_km": 130})
        dl = do(W, "POST", "/deliveries", {"invoice_id": inv, "scheduled_date": today, "driver_id": driver, "vehicle_id": car})["id"]
        do(W, "PUT", "/deliveries/%d" % dl, {"note": "ring the bell"})
        self.assertIn(dl, [x["id"] for x in rows_of(do(V, "GET", "/deliveries"))])
        do(V, "POST", "/deliveries/%d/start" % dl)
        do(V, "POST", "/deliveries/%d/deliver" % dl, {"received_by": "Ali"})
        self.assertEqual(do(C, "GET", "/deliveries/%d" % dl)["status"], "delivered")

        # ---- money: payment, return, refund, distributor profit
        do(F, "PATCH", "/invoices/%d" % inv, {"note": "thank you", "due_date": plus(20)})
        do(F, "POST", "/invoices/%d/payments" % inv, {"amount_p": 25800, "method": "bank_transfer"}, {"Idempotency-Key": "pay-1"})
        do(F, "POST", "/invoices/%d/payments" % inv, {"amount_p": 25800, "method": "bank_transfer"}, {"Idempotency-Key": "pay-1"})
        do(F, "POST", "/admin/invoices/%d/credit-notes" % inv, {"items": [{"invoice_item_id": full["items"][0]["id"], "qty": 2}], "reason": "returned", "restock": True})
        due = do(F, "GET", "/invoices/%d" % inv)["refund_due_p"]
        self.assertEqual(due, 25800 // 5)
        do(F, "POST", "/invoices/%d/refunds" % inv, {"amount_p": due, "method": "bank_transfer"})
        pf = do(D, "POST", "/profits/me/invoices", {"invoice_ids": [inv]})
        self.assertEqual(pf["total_p"], 1200)
        do(F, "POST", "/profit-invoices/%d/void" % pf["id"])
        do(F, "POST", "/profits/%d/payouts" % d1, {"amount_p": 1200, "method": "bank_transfer"})
        do(A, "POST", "/dev/age-invoice", {"id": inv, "days": 1})

        # ---- till
        do(W, "POST", "/pos/shift/open", {"opening_float_p": 5000})
        do(W, "POST", "/pos/quote", {"items": [{"product_id": p1, "qty": 2}]})
        sale = do(W, "POST", "/pos/sales", {"items": [{"product_id": p1, "qty": 2}], "payments": [{"method": "cash", "amount_p": 10000}]})
        self.assertEqual(sale["change_p"], 10000 - 6000)
        do(W, "POST", "/pos/shift/close", {"counted_cash_p": 11000})

        # ---- offers, support, CRM, WhatsApp
        off = {"title": "Week offer", "valid_from": today, "valid_to": plus(7), "items": [{"product_id": p2, "price_p": 4500}]}
        of = do(D, "POST", "/offers", off)["id"]
        do(D, "PUT", "/offers/%d" % of, dict(off, note="while stocks last"))
        do(D, "POST", "/offers/%d/status" % of, {"status": "active"})
        self.assertIn(of, [x["id"] for x in rows_of(do(C, "GET", "/offers"))])
        do(D, "POST", "/offers/%d/send" % of, {"channel": "whatsapp", "manual": True, "customer_ids": [c1]})
        do(A, "DELETE", "/offers/%d" % do(A, "POST", "/offers", off)["id"])
        tk = do(C, "POST", "/support/tickets", {"subject": "Late", "body": "Where is it?", "category": "delivery", "priority": "high"})["id"]
        do(F, "POST", "/support/tickets/%d/reply" % tk, {"body": "private", "internal": True})
        do(F, "POST", "/support/tickets/%d/reply" % tk, {"body": "On its way"})
        self.assertNotIn("private", json.dumps(do(C, "GET", "/support/tickets/%d" % tk)))
        do(F, "PUT", "/support/tickets/%d" % tk, {"status": "resolved"})
        ld = do(A, "POST", "/crm/leads", {"name": "Mr Lead", "source": "phone"})["id"]
        do(A, "PUT", "/crm/leads/%d" % ld, {"name": "Mr Lead", "source": "phone", "status": "qualified"})
        do(A, "POST", "/crm/activities", {"lead_id": ld, "kind": "task", "summary": "call", "due_date": today})
        tasks = do(A, "GET", "/crm/tasks")
        do(A, "POST", "/crm/activities/%d/done" % next(t for t in rows_of(tasks) if t.get("lead_id") == ld)["id"])
        for n in range(3):
            self.assertEqual(self.raw("POST", "/api/v1/webhooks/whatsapp", {"entry": [{"changes": [{"value": {"messages": [{"id": "w%d" % n, "from": "447700900%03d" % n, "type": "text", "text": {"body": "ZZ-001 x 2"}}]}}]}]})[0], 200)
        self.done.add(("POST", "/webhooks/whatsapp"))
        ms = do(A, "GET", "/whatsapp/messages")
        m = [x["id"] for x in rows_of(ms)][:3]
        do(A, "PUT", "/whatsapp/messages/%d/customer" % m[0], {"customer_id": c1})
        do(A, "POST", "/whatsapp/messages/%d/convert" % m[0], {"customer_id": c1, "items": [{"product_id": p1, "qty": 2}]})
        do(A, "POST", "/whatsapp/messages/%d/reply" % m[1], {"text": "Hello", "manual": True})
        do(A, "POST", "/whatsapp/messages/%d/reject" % m[2], {"note": "spam"})
        do(A, "POST", "/whatsapp/agent/try", {"text": "Do you have ghee?"})
        do(A, "PUT", "/whatsapp/agent", {"on": True, "prices": False})

        # ---- maintenance and staff
        as_ = do(A, "POST", "/maintenance/assets", {"name": "Chiller 9", "category": "chiller"})["id"]
        do(A, "PUT", "/maintenance/assets/%d" % as_, {"name": "Chiller nine", "category": "chiller"})
        do(A, "POST", "/maintenance/assets/%d/schedules" % as_, {"title": "Clean", "every_days": 30})
        sch = do(W, "GET", "/maintenance/assets/%d" % as_)["schedules"][0]["id"]
        do(A, "PUT", "/maintenance/schedules/%d" % sch, {"every_days": 60})
        wo = do(W, "POST", "/maintenance/work-orders", {"title": "Leak", "asset_id": as_, "priority": "high"})["id"]
        do(W, "PUT", "/maintenance/work-orders/%d" % wo, {"priority": "urgent"})
        do(W, "POST", "/maintenance/work-orders/%d/start" % wo)
        do(W, "POST", "/maintenance/work-orders/%d/complete" % wo, {"resolution": "sealed"})
        emp = lambda who, nm: do(A, "POST", "/hr/employees", {"name": nm, "employment_type": "full_time", "pay_type": "hourly", "pay_rate_p": 1300, "hours_per_week": 40, "leave_days": 28, "start_date": plus(-400), "account_id": who})["id"]
        linked = {x.get("account_id"): x["id"] for x in rows_of(do(A, "GET", "/hr/employees"))}
        e9 = linked.get(driver) or emp(driver, "Driver")
        extra = emp(None, "Temp")
        do(A, "PUT", "/hr/employees/%d" % extra, {"name": "Temp two", "employment_type": "casual", "pay_type": "hourly", "pay_rate_p": 1300, "start_date": plus(-400)})
        cl = do(V, "GET", "/hr/me")
        do(V, "POST", "/hr/me/clock", {"action": "out" if cl.get("clocked_in") or cl.get("open") else "in"})
        def leave(a, b, who=V):
            r = do(who, "POST", "/hr/me/leave", {"kind": "annual", "from_date": plus(a), "to_date": plus(b)})
            return r["id"]
        l1, l2 = leave(40, 47), leave(60, 67)
        self.refuse(F, "POST", "/hr/leave/%d/decide" % l1, {"approve": True})
        do(A, "POST", "/hr/leave/%d/decide" % l1, {"approve": True})
        do(V, "POST", "/hr/leave/%d/cancel" % l2)
        do(A, "POST", "/hr/leave", {"employee_id": extra, "kind": "unpaid", "from_date": plus(20), "to_date": plus(24)})
        do(A, "POST", "/hr/attendance", {"employee_id": extra, "work_date": plus(-3), "from_time": "09:00", "to_time": "17:00"})
        slip = lambda a, b: do(F, "POST", "/hr/payroll", {"employee_id": extra, "period_start": plus(a), "period_end": plus(b), "gross_p": 50000, "tax_p": 5000, "ni_p": 2000})["id"]
        do(F, "POST", "/hr/payroll/%d/pay" % slip(-30, -24))
        do(F, "POST", "/hr/payroll/%d/delete" % slip(-20, -14))

        # ---- accounts office
        do(A, "POST", "/accounting/start")
        ac = do(F, "POST", "/accounting/chart", {"code": "5999", "name_en": "Test costs", "name_ar": "تجربة", "type": "expense"})["id"]
        do(F, "PUT", "/accounting/chart/%d" % ac, {"name_en": "Trial costs", "name_ar": "تجربة"})
        je = do(F, "POST", "/accounting/journal", {"entry_date": today, "memo": "test", "lines": [{"code": "5999", "debit_p": 1000}, {"code": "1000", "credit_p": 1000}]})["id"]
        do(F, "POST", "/accounting/journal/%d/reverse" % je)
        do(F, "POST", "/accounting/bank/import", {"csv": "Date,Description,Amount\n%s,CUSTOMER,258.00\n%s,FEE,-3.50\n%s,SUPPLIER,-1000.00\n" % (today, today, today)})
        bl = do(F, "GET", "/accounting/bank")
        bl = {x["amount_p"]: x for x in rows_of(bl)}
        cd = bl[25800]["candidates"][0]
        do(F, "POST", "/accounting/bank/%d/match" % bl[25800]["id"], {"type": cd["type"], "id": cd["id"]})
        do(F, "POST", "/accounting/bank/%d/unmatch" % bl[25800]["id"])
        do(F, "POST", "/accounting/bank/%d/post" % bl[-350]["id"], {"code": "5600"})
        do(F, "POST", "/accounting/bank/auto-match")
        ci = do(F, "POST", "/cashflow/items", {"label": "Rent", "direction": "out", "amount_p": 90000, "plan_date": plus(5), "repeat": "monthly"})
        ci = ci.get("id") or ci["item"]["id"]
        do(F, "PUT", "/cashflow/items/%d" % ci, {"label": "Rent", "direction": "out", "amount_p": 95000, "plan_date": plus(5), "repeat": "monthly"})
        do(F, "DELETE", "/cashflow/items/%d" % ci)

        # ---- data in and out, messages, backup
        for kind in ("customers", "suppliers", "opening_stock"):
            do(A, "POST", "/import/%s/preview" % kind, {"csv": self.raw("GET", "/api/v1/import/%s/template" % kind, None, self.cookie[A])[2].decode("utf-8-sig")})
        do(A, "POST", "/import/suppliers/apply", {"csv": "name,email\nImported Ltd,im@example.com\n"})
        key = do(A, "POST", "/integrations/keys", {"name": "Sensor", "scopes": ["ingest", "bi"]})
        tok = key.get("key") or key.get("token")
        do(None, "POST", "/ingest/temperature", {"zone": "Cold room nine", "temp_c": 3.0}, {"Authorization": "Bearer " + tok})
        do(None, "GET", "/bi/invoices", None, {"Authorization": "Bearer " + tok})
        do(A, "DELETE", "/integrations/keys/%d" % (key.get("id") or key["item"]["id"]))
        self.assertEqual(self.ask(None, "GET", "/bi/invoices", None, {"Authorization": "Bearer " + tok})[0], 401)
        do(A, "GET", "/admin/outbox")
        do(A, "POST", "/admin/outbox/dispatch")
        self.refuse(A, "POST", "/admin/outbox/test", {"channel": "email"}, (400, 409))            # no mail server in the test
        do(A, "POST", "/admin/backups")

        # ---- recall, last because it freezes a batch
        rc = do(A, "POST", "/quality/batches/%d/recall" % batch, {"reason": "supplier warning"})
        do(A, "POST", "/quality/recalls/%d/close" % (rc.get("id") or rc["recall"]["id"]), {"note": "all back"})
        do(A, "PUT", "/accounting/lock", {"date": plus(-60)})
        do(None, "POST", "/auth/forgot", {"email": "shop@example.com"})

        # ---- every page of data opens for a role that may see it
        left = []
        for method, pat, roles, public in routes():
            if (method, pat) in self.done or public:
                continue
            if method != "GET":
                left.append(pat)
        self.assertEqual(sorted(set(left) - {"/auth/logout", "/dev/reset", "/admin/outbox/<id>/retry", "/admin/outbox/test"}), [], "operations nobody carried out")

        # ---- the books agree after all of it, till and packing included
        import db
        import test_phase7 as p7
        old, w = db.DB_PATH, p7.Whole()
        db.DB_PATH = self.db
        try:
            w.conn = db.connect()
            w.adm = dict(w.conn.execute("SELECT * FROM accounts WHERE role='admin'").fetchone())
            diff = {k: v for k, v in w.differences().items() if v}
            w.conn.close()
        finally:
            db.DB_PATH = old
        self.assertEqual(diff, {})



class TestAccess(Server):
    SKIP = {"/auth/logout", "/dev/reset", "/auth/change-password", "/admin/accounts/<id>/status", "/admin/accounts/<id>/reset-password"}      # would end the test's own sessions
    PRIVATE = {"customer": {"cost_p", "unit_cost_p", "cost_total_p", "dist_unit_p", "dist_profit_p", "margin_p", "margin_pct", "loose_cost_p", "password_hash"},
               "distributor": {"cost_p", "unit_cost_p", "cost_total_p", "margin_p", "margin_pct", "loose_cost_p", "password_hash"}, "driver": {"cost_p", "unit_cost_p", "unit_price_p", "total_p", "password_hash"}}

    def fill(self, pat, n=1):
        return re.sub(r"<(\w+)>", lambda m: {"action": "start", "slug": "tea", "kind": "suppliers", "name": "invoices", "code": "1100"}.get(m[1], str(n)), pat)

    def test_every_route_for_every_role(self):
        import perms
        wrong, n = [], 0
        for method, pat, roles, public in routes():
            if public or pat in self.SKIP:
                continue
            path = self.fill(pat)
            body = None if method == "GET" else {}
            st, _ = self.ask(None, method, path, body)
            if st != 401:
                wrong.append(("signed out", method, pat, st))
            for who in ROLES:
                may = who in roles if roles else (who not in perms.STAFF or perms.staff_may(who, method, path))
                st, data = self.ask(who, method, path, body)
                n += 1
                if (st >= 500 and pat != "/fx/rates") or (not may and st != 403):
                    wrong.append((who, method, pat, st, may))
        self.assertEqual(wrong, [])
        self.assertGreater(n, 1800)

    def test_bad_input_never_crashes(self):
        wrong = []
        for method, pat, roles, public in routes():
            if public or pat in self.SKIP:
                continue
            for n in ("0", "-1", "abc", "99999999999999999999", "1%27%20OR%201=1"):
                if "<" in pat:
                    st, _ = self.ask("admin", method, self.fill(pat, n), None if method == "GET" else {})
                    if st >= 500:
                        wrong.append((method, pat, n, st))
            if method != "GET":
                keys = ("items", "lines", "amount_p", "qty", "product_id", "customer_id", "name", "email", "prices", "rules", "date", "id", "file", "csv", "text", "note", "payments", "reason", "status")
                for bad in ("x", -1, 1.5, [], {}, [1], [{"product_id": "x", "qty": "y"}], None, True):
                    st, _ = self.ask("admin", method, self.fill(pat), dict.fromkeys(keys, bad))
                    if st >= 500:
                        wrong.append((method, pat, repr(bad), st))
        self.assertEqual(wrong, [])

    def keys(self, x):
        if isinstance(x, dict):
            for k, v in x.items():
                if v is not None:
                    yield k
                yield from self.keys(v)
        elif isinstance(x, list):
            for v in x:
                yield from self.keys(v)

    def test_nobody_sees_what_is_not_theirs(self):
        do, D, C = self.do, "distributor", "customer"
        people = {a["email"]: a["id"] for a in do("admin", "GET", "/accounts")}
        c1, d1 = people[PASS[C][0]], people[PASS[D][0]]
        p = do(C, "GET", "/products")[0]["id"]
        do("warehouse", "POST", "/admin/inventory/receipts", {"items": [{"product_id": p, "qty": 50, "unit_cost_p": 100}]})
        o = do(D, "POST", "/reservations", {"customer_id": c1, "items": [{"product_id": p, "qty": 5}]})["order"]["id"]
        inv = do(D, "POST", "/reservations/%d/convert-to-invoice" % o)["invoice_id"]
        item = do("admin", "GET", "/invoices/%d" % inv)["items"][0]["id"]
        cn = do("accountant", "POST", "/admin/invoices/%d/credit-notes" % inv, {"items": [{"invoice_item_id": item, "qty": 1}], "reason": "damaged"})["id"]
        dl = do("warehouse", "POST", "/deliveries", {"invoice_id": inv, "scheduled_date": time.strftime("%Y-%m-%d", time.gmtime())})["id"]
        tk = do(C, "POST", "/support/tickets", {"subject": "Subject", "body": "Message", "category": "other"})["id"]
        rq = do(C, "POST", "/order-requests", {"items": [{"product_id": p, "qty": 1}]})["id"]
        o2 = do(D, "POST", "/reservations", {"customer_id": c1, "items": [{"product_id": p, "qty": 1}]})["order"]["id"]
        pf = self.ask(D, "POST", "/profits/me/invoices", {"invoice_ids": [inv]})[1].get("id")
        reads = ["/invoices/%d" % inv, "/invoices/%d/print" % inv, "/invoices/%d/print?copy=distributor" % inv, "/invoices/%d/deliveries" % inv, "/reservations/%d" % o, "/credit-notes/%d/print" % cn,
                 "/deliveries/%d" % dl, "/support/tickets/%d" % tk, "/customers/%d/statement" % c1, "/customers/%d/credit" % c1, "/profits/%d/statement" % d1, "/profits/%d/invoices" % d1,
                 "/accounts/%d/hidden-products" % c1, "/catalogs/export?format=html&for_account_id=%d" % c1, "/products?for_account_id=%d" % c1] + (["/profit-invoices/%d/print" % pf] if pf else [])
        for who in ("distributor2", "customer4"):
            for path in reads:
                st, data = self.ask(who, "GET", path)
                if st == 200:
                    self.assertNotIn("Al Noor", json.dumps(data, ensure_ascii=False) if not isinstance(data, bytes) else data.decode("utf8", "ignore"), (who, path))
                    self.assertIn(path.split("?")[0].rsplit("/", 1)[-1], ("export", "products", "deliveries"), (who, path))
                else:
                    self.assertIn(st, (400, 403, 404), (who, path))
        for who, m, path, body in [("distributor2", "POST", "/reservations", {"customer_id": c1, "items": [{"product_id": p, "qty": 1}]}), ("distributor2", "POST", "/reservations/%d/cancel" % o2, {}),
                                   ("distributor2", "POST", "/reservations/%d/convert-to-invoice" % o2, {}), ("distributor2", "PUT", "/reservations/%d/pricing" % o2, {"items": []}),
                                   ("distributor2", "PATCH", "/accounts/%d" % c1, {"name": "x"}), ("distributor2", "PUT", "/accounts/%d/hidden-products" % c1, {"product_ids": []}),
                                   ("distributor2", "PUT", "/products/%d/customer-prices" % p, {"prices": [{"account_id": c1, "unit_price_p": 999999}]}), ("distributor2", "POST", "/order-requests/%d/close" % rq, {}),
                                   ("customer4", "POST", "/order-requests/%d/close" % rq, {}), ("customer4", "POST", "/support/tickets/%d/reply" % tk, {"body": "hi"}), ("distributor2", "POST", "/profits/%d/invoices" % d1, {}),
                                   ("driver", "POST", "/deliveries/%d/start" % dl, {}), (D, "PATCH", "/accounts/%d" % people[PASS["distributor2"][0]], {"name": "x"})]:
            self.refuse(who, m, path, body, (400, 403, 404))
        # lists hold only their own rows, and no role receives figures it must not see
        for who, role in (("customer", "customer"), ("customer4", "customer"), ("distributor", "distributor"), ("distributor2", "distributor"), ("driver", "driver")):
            for method, pat, roles, public in routes():
                if method != "GET" or public or (roles and role not in roles) or pat.endswith(("/print", "/image")) or "/catalogs/" in pat:
                    continue
                for n in {1, 2, inv, o, dl}:
                    st, data = self.ask(who, "GET", self.fill(pat, n))
                    if st != 200:
                        continue
                    self.assertEqual(self.PRIVATE[role] & set(self.keys(data)) if isinstance(data, (dict, list)) else set(), set(), (who, pat))
                    if who in ("customer4", "distributor2"):
                        self.assertNotIn("Al Noor", json.dumps(data, ensure_ascii=False) if isinstance(data, (dict, list)) else str(data), (who, pat))

    def test_many_people_at_once(self):
        do, D = self.do, "distributor"
        c1 = {a["email"]: a["id"] for a in do("admin", "GET", "/accounts")}[PASS["customer"][0]]
        cat = do("admin", "GET", "/categories")[0]["id"]
        p = do("admin", "POST", "/admin/products", {"sku": "RACE-1", "name": "Last boxes", "category_id": cat, "base_price_p": 1000, "vat_rate": 20, "cost_p": 100})["id"]
        do("warehouse", "POST", "/admin/inventory/receipts", {"items": [{"product_id": p, "qty": 10, "unit_cost_p": 100}]})

        def together(n, fn):
            out, gate = [], threading.Barrier(n)

            def one(i):
                gate.wait()
                try:
                    out.append(fn(i))
                except Exception as e:  # noqa: BLE001
                    out.append((599, repr(e)))
            ts = [threading.Thread(target=one, args=(i,)) for i in range(n)]
            [t.start() for t in ts]
            [t.join() for t in ts]
            return out
        r = together(24, lambda i: self.ask("admin" if i % 2 else D, "POST", "/reservations", {"customer_id": c1, "items": [{"product_id": p, "qty": 1}], "override_credit": True}))
        self.assertEqual({x[0] for x in r} - {201}, set(), r[:3])
        self.assertEqual(sum(i["qty_reserved"] for x in r for i in x[1]["order"]["items"]), 10)                     # ten boxes, never eleven
        oid = next(x[1]["order"]["id"] for x in r if x[1]["order"]["items"][0]["qty_reserved"])
        r = together(10, lambda i: self.ask("admin", "POST", "/reservations/%d/convert-to-invoice" % oid, {}))
        self.assertEqual(sorted(x[0] for x in r), [200] + [409] * 9)
        inv = next(x[1]["invoice_id"] for x in r if x[0] == 200)
        r = together(10, lambda i: self.ask("accountant", "POST", "/invoices/%d/payments" % inv, {"amount_p": 1200 if i else 1200, "method": "card"}))
        self.assertEqual(sum(x[0] == 201 for x in r), 1, r)
        slow = []

        def browse(i):
            who = ROLES[i % 5]
            for path in ("/dashboard", "/products", "/notifications", "/reservations") * 3:
                t = time.time()
                st, _ = self.ask(who, "GET", path)
                slow.append(time.time() - t)
                if st >= 500:
                    return st, path
            return 200, ""
        r = together(40, browse)
        self.assertEqual({x[0] for x in r}, {200}, r)
        slow.sort()
        print("40 people, %d requests: median %.0f ms, slowest 5%% over %.0f ms" % (len(slow), slow[len(slow) // 2] * 1000, slow[int(len(slow) * .95)] * 1000))


if __name__ == "__main__":
    unittest.main()
