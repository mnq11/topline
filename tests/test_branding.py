"""Brand identity: logo/icon assets exist, are wired into the app shell and printed documents."""
import json
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")


class BrandingTests(unittest.TestCase):
    def test_assets_exist(self):
        for rel in ("media/brand/logo.png", "media/brand/logo-white.png", "media/brand/mark.png", "media/brand/favicon.png",
                    "media/brand/apple-touch-icon.png", "media/brand/shapes.svg", "media/icon-192.png", "media/icon-512.png",
                    "media/icon-maskable-512.png", "fonts/roboto-latin.woff2"):
            self.assertTrue(os.path.getsize(os.path.join(WEB, rel)) > 100, rel)

    def test_manifest_and_index_use_brand(self):
        m = json.load(open(os.path.join(WEB, "manifest.webmanifest"), encoding="utf-8"))
        self.assertEqual(m["theme_color"], "#0c773f")
        for icon in m["icons"]:
            self.assertTrue(os.path.exists(os.path.join(WEB, icon["src"].lstrip("/"))), icon["src"])
        idx = open(os.path.join(WEB, "index.html"), encoding="utf-8").read()
        self.assertIn("#0c773f", idx)
        self.assertIn("/media/brand/favicon", idx)

    def test_print_header_embeds_logo(self):
        import sys
        sys.path.insert(0, os.path.join(ROOT, "server"))
        import exports
        html = exports._head("Test", {"company_name": "Topline Trading & Distribution Ltd"})
        self.assertIn("data:image/png;base64,", html)
        self.assertIn("#0c773f", html)
        self.assertNotIn("#0b7a3e", html)

    def test_shell_uses_logo_image(self):
        for rel in ("js/app.js", "js/pages/login.js", "js/pages/reset.js"):
            self.assertIn("/media/brand/logo", open(os.path.join(WEB, rel), encoding="utf-8").read(), rel)


if __name__ == "__main__":
    unittest.main()
