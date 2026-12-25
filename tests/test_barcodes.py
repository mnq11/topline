"""Barcodes: check digits, GS1-128 parsing, carton codes, labels. Drawn codes are also decoded by an independent
reader when zxing-cpp + cairosvg happen to be installed (optional)."""
import os
import sys
import tempfile
import unittest

TMP = tempfile.mkdtemp()
os.environ["TOPLINE_DB"] = os.path.join(TMP, "barcodes.db")
os.environ["TOPLINE_PBKDF2"] = "1000"
os.environ["TOPLINE_QUIET"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))

import barcodes as bc  # noqa: E402
import db, exports, seed, warehouse_ops as wo  # noqa: E402
from db import ApiError  # noqa: E402


class Pure(unittest.TestCase):
    def test_check_digit(self):
        self.assertEqual(bc.with_check("506012345678"), "5060123456783")
        self.assertEqual(bc.with_check("4006381333931"[:12]), "4006381333931")
        self.assertEqual(bc.with_check("9638507"), "96385074")
        self.assertEqual(bc.with_check("03600029145"), "036000291452")       # UPC-A
        self.assertEqual(bc.with_check("1506012345678"), "15060123456780")   # GTIN-14
        self.assertTrue(bc.is_gs1_number("5060123456783"))
        self.assertFalse(bc.is_gs1_number("5060123456784"))

    def test_storage_rules(self):
        self.assertIsNone(bc.validate_for_storage("5060123456783"))
        self.assertEqual(bc.validate_for_storage("5060123456784"), "invalid_check_digit")
        self.assertIsNone(bc.validate_for_storage("TL-0042"))       # free text codes are fine
        self.assertIsNone(bc.validate_for_storage("123456"))        # internal numeric code, no check
        self.assertEqual(bc.validate_for_storage("ab"), "invalid_barcode")

    def test_gs1_text_and_scanner_forms(self):
        for raw in ("(01)15060123456780(17)271231(10)LOT42(37)24",
                    "]C101150601234567801727123110LOT42\x1d3724"):
            code, aim = bc.normalize(raw)
            g = bc.parse_gs1(code, aim)
            self.assertEqual((g["gtin"], g["batch"], g["expiry"], g["count"]), ("15060123456780", "LOT42", "2027-12-31", 24))
        g = bc.parse_gs1("(01)15060123456780(17)270200")                  # day 00 = end of month
        self.assertEqual(g["expiry"], "2027-02-28")
        self.assertIsNone(bc.parse_gs1("5060123456783"))                  # plain EAN is not GS1 data
        self.assertIsNone(bc.parse_gs1("(01)15060123456781(17)271231"))   # bad GTIN check digit

    def test_gtin_spellings(self):
        self.assertIn("5060123456783", bc.gtin_keys("05060123456783"))
        self.assertIn("05060123456783", bc.gtin_keys("5060123456783"))

    def test_svg(self):
        for code, kind in (("5060123456783", "ean13"), ("96385074", "ean8"), ("036000291452", "upca"), ("15060123456780", "itf14"), ("TL-A1-01", "code128")):
            self.assertEqual(bc.symbology(code), kind)
            self.assertTrue(bc.svg(code).startswith("<svg"))
        self.assertEqual(bc.symbology("5060123456784"), "code128")       # wrong check digit: never drawn as EAN
        with self.assertRaises(ValueError):
            bc.svg("caf\u00e9")

    def test_decoded_by_independent_reader(self):
        try:
            import io
            import cairosvg
            import zxingcpp
            from PIL import Image
        except ImportError:
            self.skipTest("zxing-cpp / cairosvg / pillow not installed")
        for code in ("5060123456783", "96385074", "15060123456780", "TL-A1-01", "ITEM-0042 x", "1234567890", "A12345678901"):
            png = cairosvg.svg2png(bytestring=bc.svg(code).encode(), scale=3, background_color="white")
            got = [r.text for r in zxingcpp.read_barcodes(Image.open(io.BytesIO(png)).convert("L"))]
            self.assertIn(code, got)


class WithDb(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = db.connect()
        db.migrate(cls.conn)
        seed.wipe(cls.conn)
        seed.run(cls.conn, demo=True)
        cls.admin = dict(cls.conn.execute("SELECT * FROM accounts WHERE email='admin@topline.test'").fetchone())

    def test_seed_codes_are_valid_and_distinct(self):
        r = self.conn.execute("SELECT barcode, carton_barcode FROM products WHERE sku<>'SN-003' AND root_id IS NULL").fetchall()
        self.assertEqual(len({x[0] for x in r}), len(r))
        for u, c in r:
            self.assertTrue(bc.is_gs1_number(u) and len(u) == 13)
            self.assertTrue(bc.is_gs1_number(c) and len(c) == 14)

    def test_unit_carton_sku_and_gs1_resolve_to_same_product(self):
        p = dict(self.conn.execute("SELECT * FROM products WHERE sku='SN-001'").fetchone())
        for code, how in ((p["barcode"], "unit"), (p["carton_barcode"], "carton"), ("sn-001", "sku"), ("0" + p["barcode"], "unit")):
            r = wo.resolve(self.conn, code)
            self.assertEqual((r["product"]["id"], r["scanned_as"]), (p["id"], how), code)
        g = "(01)%s(17)281130(10)B-9(37)6" % p["carton_barcode"]
        r = wo.resolve(self.conn, g)
        self.assertEqual((r["product"]["id"], r["batch_no"], r["expiry_date"], r["qty"]), (p["id"], "B-9", "2028-11-30", 6))
        self.assertEqual(wo.product_by_code(self.conn, "]C1" + g.replace("(", "").replace(")", "")[:0] + p["barcode"])["id"], p["id"])
        with self.assertRaises(ApiError) as cm:
            wo.resolve(self.conn, "9999999999994")
        self.assertEqual(cm.exception.code, "code_unknown")

    def test_set_labels_validates(self):
        p = dict(self.conn.execute("SELECT * FROM products WHERE sku='SN-002'").fetchone())
        other = dict(self.conn.execute("SELECT * FROM products WHERE sku='SN-001'").fetchone())
        with self.assertRaises(ApiError) as cm:
            wo.set_labels(self.conn, self.admin, p["id"], {"barcode": "5060123456784"})
        self.assertEqual(cm.exception.code, "invalid_check_digit")
        with self.assertRaises(ApiError) as cm:
            wo.set_labels(self.conn, self.admin, p["id"], {"barcode": other["carton_barcode"]})
        self.assertEqual(cm.exception.code, "barcode_taken")
        with self.assertRaises(ApiError) as cm:
            wo.set_labels(self.conn, self.admin, p["id"], {"barcode": "5060123456783", "carton_barcode": "5060123456783"})
        self.assertEqual(cm.exception.code, "barcode_same")
        ok = wo.set_labels(self.conn, self.admin, p["id"], {"barcode": "5060123456783", "pick_location": "Z9-01"})
        self.assertEqual(ok["barcode"], "5060123456783")
        self.assertEqual(ok["carton_barcode"], p["carton_barcode"])      # untouched when not sent
        self.assertEqual(wo.scan_info(self.conn, "Z9-01")["location"], "Z9-01")

    def test_legacy_invalid_code_does_not_block_other_edits(self):
        p = dict(self.conn.execute("SELECT * FROM products WHERE sku='SN-003'").fetchone())
        self.conn.execute("UPDATE products SET barcode='506000000099' WHERE id=?", (p["id"],))   # old demo-style 12 digits, wrong check
        wo.set_labels(self.conn, self.admin, p["id"], {"barcode": "506000000099", "pick_location": "Z9-02"})
        row = [r for r in wo.labels_list(self.conn) if r["id"] == p["id"]][0]
        self.assertFalse(row["barcode_ok"])

    def test_label_html(self):
        items = wo.labels_for(self.conn, [1, 2, 3])
        for kind in ("unit", "carton", "location"):
            for layout in ("sheet", "small", "large"):
                html = exports.labels_html(items, kind, layout, 2, {"company_name": "Topline"})
                self.assertIn("<svg", html)
                self.assertNotIn("Skipped", html)
        self.assertIn("Skipped", exports.labels_html([{"sku": "X-1", "name": "X", "barcode": None, "carton_barcode": None, "pick_location": None}], "unit", "sheet", 1, {}))


if __name__ == "__main__":
    unittest.main()
