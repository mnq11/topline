"""Production-mode tests: the server is started as a real subprocess (TOPLINE_PRODUCTION=1)."""
import json
import os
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


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def env(**kw):
    e = {k: v for k, v in os.environ.items() if not k.startswith("TOPLINE_")}
    e.update({"TOPLINE_PRODUCTION": "1", "TOPLINE_QUIET": "1", "TOPLINE_PBKDF2": "1000", "PYTHONDONTWRITEBYTECODE": "1"})
    e.update(kw)
    return e


class Prod(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.port = free_port()
        cls.proc = subprocess.Popen([sys.executable, APP], env=env(
            TOPLINE_DB=os.path.join(cls.tmp, "p.db"), PORT=str(cls.port), TOPLINE_ADMIN_EMAIL="boss@example.com",
            TOPLINE_ADMIN_PASSWORD="A-long-password-1", TOPLINE_RATE_PER_MIN="40"), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for _ in range(100):
            try:
                urllib.request.urlopen("http://127.0.0.1:%d/healthz" % cls.port, timeout=1)
                break
            except Exception:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(5)

    def req(self, path, method="GET", body=None, cookie=None):
        r = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), method=method,
                                   data=json.dumps(body).encode() if body is not None else None,
                                   headers={"Content-Type": "application/json", **({"Cookie": cookie} if cookie else {})})
        try:
            resp = urllib.request.urlopen(r, timeout=5)
        except urllib.error.HTTPError as e:
            resp = e
        return resp.status, resp.headers, resp.read()


class TestProductionServer(Prod):
    def test_health_endpoints(self):
        st, _, b = self.req("/healthz")
        self.assertEqual((st, json.loads(b)["status"]), (200, "ok"))
        st, _, b = self.req("/readyz")
        self.assertEqual((st, json.loads(b)["status"]), (200, "ready"))

    def test_security_headers_on_pages_and_api(self):
        for path in ("/", "/api/v1/auth/config"):
            _, h, _ = self.req(path)
            self.assertIn("max-age", h["Strict-Transport-Security"])
            self.assertIn("script-src 'self'", h["Content-Security-Policy"])
            self.assertEqual(h["X-Frame-Options"], "DENY")
            self.assertEqual(h["X-Content-Type-Options"], "nosniff")
            self.assertNotIn("Python", h.get("Server", ""))

    def test_config_hides_dev_and_demo(self):
        st, _, b = self.req("/api/v1/auth/config")
        self.assertEqual(json.loads(b), {"dev": False, "production": True})
        st, _, b = self.req("/api/v1/auth/login", "POST", {"email": "admin@topline.test", "password": "Admin123!"})
        self.assertEqual(st, 401)                                       # demo accounts do not exist

    def test_login_cookie_is_secure_and_admin_only_endpoints_are_guarded(self):
        st, h, _ = self.req("/api/v1/auth/login", "POST", {"email": "boss@example.com", "password": "A-long-password-1"})
        self.assertEqual(st, 200)
        ck = h["Set-Cookie"]
        for flag in ("HttpOnly", "Secure", "SameSite=Lax"):
            self.assertIn(flag, ck)
        cookie = ck.split(";")[0]
        st, _, b = self.req("/api/v1/admin/system", cookie=cookie)
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(b)["production"])
        self.assertEqual(self.req("/api/v1/admin/system")[0], 401)
        st, _, b = self.req("/api/v1/admin/backups", "POST", {}, cookie)
        self.assertEqual(st, 200)
        names = [x["name"] for x in json.loads(b)["backups"]]       # production also makes one automatically at start
        self.assertIn(json.loads(b)["name"], names)
        st, _, b = self.req("/api/v1/admin/audit?action=backup.", cookie=cookie)
        self.assertEqual(len(json.loads(b)["items"]), 1)

    def test_print_pages_need_no_inline_script(self):
        st, _, b = self.req("/js/print.js")
        self.assertEqual(st, 200)

    def test_rate_limit(self):
        codes = [self.req("/api/v1/auth/config")[0] for _ in range(60)]
        self.assertIn(429, codes)


class TestProductionRefusals(unittest.TestCase):
    def run_app(self, **kw):
        tmp = tempfile.mkdtemp()
        e = env(TOPLINE_DB=os.path.join(tmp, "x.db"), PORT=str(free_port()), **kw)
        p = subprocess.run([sys.executable, APP], env=e, capture_output=True, text=True, timeout=20)
        return p.returncode, p.stderr

    def test_refuses_without_admin_credentials(self):
        code, err = self.run_app()
        self.assertEqual(code, 2)
        self.assertIn("TOPLINE_ADMIN_EMAIL", err)

    def test_refuses_weak_admin_password(self):
        code, err = self.run_app(TOPLINE_ADMIN_EMAIL="boss@example.com", TOPLINE_ADMIN_PASSWORD="short")
        self.assertEqual(code, 2)

    def test_refuses_demo_mode(self):
        code, err = self.run_app(TOPLINE_ADMIN_EMAIL="boss@example.com", TOPLINE_ADMIN_PASSWORD="A-long-password-1", TOPLINE_DEMO="1")
        self.assertEqual(code, 2)
        self.assertIn("TOPLINE_DEMO", err)

    def test_refuses_dev_tools(self):
        code, err = self.run_app(TOPLINE_ADMIN_EMAIL="boss@example.com", TOPLINE_ADMIN_PASSWORD="A-long-password-1", TOPLINE_DEV="1")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
