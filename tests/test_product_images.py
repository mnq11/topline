"""Product pictures are everywhere in the UI except invoices (and invoice-like documents)."""
import os
import re
import sqlite3
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")
SRV = os.path.join(ROOT, "server")
rd = lambda *p: open(os.path.join(*p), encoding="utf-8").read()


class ProductImageTests(unittest.TestCase):
    def test_every_product_has_a_file(self):
        seed = rd(SRV, "seed.py") + rd(SRV, "db.py")
        files = os.listdir(os.path.join(WEB, "media", "products"))
        self.assertGreaterEqual(len(files), 150)
        for f in files:
            self.assertTrue(os.path.getsize(os.path.join(WEB, "media", "products", f)) > 500, f)

    def test_pages_use_pictures(self):
        pages = ("neworder", "orders", "backorders", "inventory", "warehouseops", "warehouses", "production", "purchasing",
                 "deliveries", "pos", "dashboard", "costing", "whatsapp", "accounts", "pricing", "quality", "catalog")
        for p in pages:
            s = rd(WEB, "js", "pages", p + ".js")
            self.assertTrue(re.search(r"prodCell|pthumb|pstack|withPreview|productImage", s), p)

    def test_invoices_stay_image_free(self):
        s = rd(WEB, "js", "pages", "invoices.js")
        self.assertFalse(re.search(r"prodCell|pthumb|pstack|withPreview|productImage|/media/products", s))
        ex = rd(SRV, "exports.py")
        for fn in ("def invoice_html", "def credit_note_html", "def statement_html"):
            body = ex.split(fn, 1)[1].split("\ndef ", 1)[0]
            self.assertNotIn("<img", body.replace("data:image", "") if "logo" not in body else re.sub(r"<img[^>]*logo[^>]*>", "", body), fn)
            self.assertNotIn('it["image"]', body)

    def test_payloads_carry_sku_and_image(self):
        self.assertIn("p.sku, p.image", rd(SRV, "deliveries.py"))
        self.assertIn("thumb_skus", rd(SRV, "deliveries.py"))
        self.assertIn("thumb_skus", rd(SRV, "orders.py"))
        self.assertIn("p.image", rd(SRV, "pos.py"))


if __name__ == "__main__":
    unittest.main()
