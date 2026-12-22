"""Public front page (/), the system at /app, the public landing data, and the product cut-outs."""
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
APP = os.path.join(ROOT, "server", "app.py")
WEB = os.path.join(ROOT, "web")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def start(**kw):
    e = {k: v for k, v in os.environ.items() if not k.startswith("TOPLINE_")}
    e.update({"TOPLINE_QUIET": "1", "TOPLINE_PBKDF2": "1000", "PYTHONDONTWRITEBYTECODE": "1"})
    e.update(kw)
    port = free_port()
    e["PORT"] = str(port)
    proc = subprocess.Popen([sys.executable, APP], env=e, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    for _ in range(150):
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/healthz" % port, timeout=1)
            return proc, port
        except Exception:
            time.sleep(0.2)
    proc.kill()
    raise RuntimeError("server did not start")


def get(port, path):
    try:
        r = urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path), timeout=10)
    except urllib.error.HTTPError as e:
        r = e
    return r.status, r.headers, r.read()


class Demo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.proc, cls.port = start(TOPLINE_DB=os.path.join(cls.tmp, "l.db"), TOPLINE_DEV="1", TOPLINE_DEMO="1")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(5)

    def test_root_is_the_landing_page_and_app_is_the_system(self):
        st, h, b = get(self.port, "/")
        self.assertEqual(st, 200)
        self.assertIn("text/html", h["Content-Type"])
        self.assertIn(b"/js/landing.js", b)
        self.assertNotIn(b'id="app"', b)
        for p in ("/app", "/app/", "/app?x=1"):
            st, _, b = get(self.port, p)
            self.assertEqual(st, 200, p)
            self.assertIn(b'id="app"', b, p)
            self.assertIn(b"/js/app.js", b)

    def test_public_landing_data_has_no_prices_or_stock(self):
        st, _, b = get(self.port, "/api/v1/public/landing")          # no login
        self.assertEqual(st, 200)
        d = json.loads(b)
        txt = b.decode("utf8").lower()
        for banned in ("price", "on_hand", "reserved", "cost", "email", "balance"):
            self.assertNotIn(banned, txt)
        self.assertGreater(d["stats"]["products"], 100)
        self.assertEqual(d["stats"]["categories"], len(d["categories"]))
        self.assertGreaterEqual(len(d["showcase"]), 6)
        self.assertIn("Topline", d["company"]["name"])
        for c in d["categories"]:
            self.assertTrue(os.path.exists(os.path.join(WEB, c["lead"]["image"].lstrip("/"))), c["lead"]["image"])
            self.assertTrue(c["name_en"] and c["name_ar"] and c["n"] > 0)
        for s in d["showcase"]:
            self.assertTrue(os.path.exists(os.path.join(WEB, s["image"].lstrip("/"))), s["image"])

    def test_categories_carry_a_row_of_products(self):
        st, h, b = get(self.port, "/api/v1/public/landing")
        d = json.loads(b)
        for c in d["categories"]:
            self.assertTrue(1 <= len(c["items"]) <= 8)
            self.assertEqual(c["items"][0]["sku"], c["lead"]["sku"])

    def test_assets_are_served_with_the_right_types(self):
        for path, ctype in (("/css/landing.css", "text/css"), ("/js/landing.js", "javascript"), ("/media/cutouts/EN-001.webp", "image/webp"),
                            ("/media/brand/pattern.svg", "svg"), ("/media/brand/logo-white-wordmark.png", "image/png")):
            st, h, b = get(self.port, path)
            self.assertEqual(st, 200, path)
            self.assertIn(ctype, h["Content-Type"], path)
            self.assertGreater(len(b), 200, path)

    def test_old_hash_links_and_manifest(self):
        st, _, b = get(self.port, "/manifest.webmanifest")
        self.assertEqual(json.loads(b)["start_url"], "/app")
        self.assertIn(b"/#/", open(os.path.join(WEB, "js", "landing.js"), "rb").read().replace(b"^#\\/.", b"/#/"))   # redirect rule exists


class Static(unittest.TestCase):
    html = open(os.path.join(WEB, "landing.html"), encoding="utf8").read()
    js = open(os.path.join(WEB, "js", "landing.js"), encoding="utf8").read()

    def test_every_translated_key_has_english(self):
        keys = set(re.findall(r'data-i18n="([^"]+)"', self.html))
        keys |= {m.split(":")[1] for m in re.findall(r'data-i18n-attr="([^"]+)"', self.html)}
        have = set(re.findall(r"'([\w.]+)':", self.js)) | set(re.findall(r"^\s+([\w]+):", self.js, re.M))
        missing = sorted(k for k in keys if k not in have and ("'%s'" % k) not in self.js)
        self.assertEqual(missing, [])
        self.assertGreater(len(keys), 60)

    def test_page_basics(self):
        self.assertIn('<html lang="ar" dir="rtl">', self.html)
        self.assertEqual(self.html.count("<h1"), 1)
        self.assertIn('class="skip"', self.html)
        self.assertIn('name="viewport"', self.html)
        self.assertIn('name="description"', self.html)
        for img in re.findall(r"<img\b[^>]*>", self.html):
            self.assertIn("alt=", img)
        ids = set(re.findall(r'\bid="([^"]+)"', self.html))
        for href in re.findall(r'href="#([^"]+)"', self.html):
            self.assertIn(href, ids, "anchor #%s has no target" % href)
        self.assertEqual(len(re.findall(r"\bid=\"", self.html)), len(ids), "duplicate ids")
        for sym in re.findall(r'<use href="#([^"]+)"', self.html):
            self.assertIn(sym, ids, "icon %s missing" % sym)

    def test_no_inline_script_and_no_external_hosts(self):
        for m in re.finditer(r"<script\b([^>]*)>", self.html):
            self.assertTrue("src=" in m.group(1) or "application/ld+json" in m.group(1), m.group(0))
        self.assertNotRegex(self.html + self.js, r"https?://(?!wa\.me|schema\.org)[a-z0-9.-]+\.[a-z]{2,}")

    def test_reduced_motion_and_rtl_rules_exist(self):
        css = open(os.path.join(WEB, "css", "landing.css"), encoding="utf8").read()
        self.assertIn("prefers-reduced-motion", css)
        self.assertNotRegex(css, r"(?<![-\w])(margin|padding)-(left|right)\s*:")     # logical properties only, so Arabic mirrors correctly

    def test_every_product_has_a_transparent_cutout(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest('Pillow is only needed to check the cut-out format')
        names = {f[:-5] for f in os.listdir(os.path.join(WEB, "media", "products")) if f.endswith(".webp")}
        have = {f[:-5] for f in os.listdir(os.path.join(WEB, "media", "cutouts")) if f.endswith(".webp")}
        self.assertFalse(names - have, sorted(names - have)[:5])
        im = Image.open(os.path.join(WEB, "media", "cutouts", "EN-001.webp"))
        self.assertEqual(im.mode, "RGBA")
        self.assertLess(im.getchannel("A").getpixel((0, 0)), 10)          # the corner is background

    def test_no_3d_leftovers(self):
        for rel in (("vendor", "topline3d.js"), ("js", "view3d.js")):
            self.assertFalse(os.path.exists(os.path.join(WEB, *rel)), rel)


class Production(unittest.TestCase):
    def test_landing_in_production_mode(self):
        tmp = tempfile.mkdtemp()
        proc, port = start(TOPLINE_DB=os.path.join(tmp, "e.db"), TOPLINE_PRODUCTION="1", TOPLINE_ADMIN_EMAIL="boss@example.com", TOPLINE_ADMIN_PASSWORD="A-long-password-1")
        try:
            st, h, b = get(port, "/api/v1/public/landing")
            self.assertEqual(st, 200)
            d = json.loads(b)
            self.assertGreater(len(d["categories"]), 10)                  # the real catalogue ships with the product, demo accounts do not
            self.assertNotIn(b"price", b)
            st, h, _ = get(port, "/")
            self.assertIn("script-src 'self'", h["Content-Security-Policy"])
            self.assertIn("max-age", h["Strict-Transport-Security"])
        finally:
            proc.terminate()
            proc.wait(5)


if __name__ == "__main__":
    unittest.main()
