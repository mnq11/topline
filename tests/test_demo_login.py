"""One-click demo logins: present only for dev/demo deployments, never in production."""
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import subprocess  # noqa: E402
from test_production import APP, free_port, env  # noqa: E402


def start(**kw):
    tmp, port = tempfile.mkdtemp(), free_port()
    proc = subprocess.Popen([sys.executable, APP], env=env(TOPLINE_DB=os.path.join(tmp, "d.db"), PORT=str(port), **kw),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    for _ in range(200):
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/healthz" % port, timeout=1)
            break
        except Exception:
            time.sleep(0.1)
    return proc, port


def call(port, path, method="GET", body=None, cookie=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api/v1%s" % (port, path), method=method,
                               data=json.dumps(body).encode() if body is not None else None,
                               headers={"Content-Type": "application/json", **({"Cookie": cookie} if cookie else {})})
    try:
        resp = urllib.request.urlopen(r, timeout=10)
    except urllib.error.HTTPError as e:
        resp = e
    return resp.status, resp.headers, json.loads(resp.read() or b"{}")


class TestDemoLogin(unittest.TestCase):
    def test_every_role_signs_in_without_a_password_in_demo_mode(self):
        proc, port = start(TOPLINE_PRODUCTION="", TOPLINE_DEV="0", TOPLINE_DEMO="1")
        try:
            self.assertTrue(call(port, "/auth/config")[2].get("demo"))
            for role in ("admin", "distributor", "customer", "warehouse", "accountant", "driver"):
                st, h, b = call(port, "/auth/demo-login", "POST", {"role": role})
                self.assertEqual(st, 200, role)
                self.assertEqual(b["account"]["role"], role)
                me = call(port, "/auth/me", cookie=h["Set-Cookie"].split(";")[0])
                self.assertEqual((me[0], me[2]["account"]["role"]), (200, role))
            self.assertEqual(call(port, "/auth/demo-login", "POST", {"role": "root"})[0], 400)
            self.assertEqual(call(port, "/auth/demo-login", "POST", {"role": ["admin"]})[0], 400)
            self.assertEqual(call(port, "/auth/demo-login", "POST", {})[0], 400)
        finally:
            proc.terminate(); proc.wait(5)

    def test_signed_sessions_work_across_independent_instances(self):
        """Serverless demo: each instance has its own DB, so a cookie minted by one must be accepted by another."""
        a, pa = start(TOPLINE_PRODUCTION="", TOPLINE_DEV="0", TOPLINE_DEMO="1", TOPLINE_STATELESS_SESSIONS="1")
        b, pb = start(TOPLINE_PRODUCTION="", TOPLINE_DEV="0", TOPLINE_DEMO="1", TOPLINE_STATELESS_SESSIONS="1")
        try:
            for role in ("admin", "customer", "driver"):
                ck = call(pa, "/auth/demo-login", "POST", {"role": role})[1]["Set-Cookie"].split(";")[0]
                st, _, me = call(pb, "/auth/me", cookie=ck)
                self.assertEqual((st, me["account"]["role"]), (200, role))
                self.assertEqual(call(pb, "/auth/me", cookie=ck[:-3] + "aaa")[0], 401)     # tampered signature
        finally:
            for p in (a, b):
                p.terminate(); p.wait(5)

    def test_not_available_in_production(self):
        proc, port = start(TOPLINE_ADMIN_EMAIL="boss@example.com", TOPLINE_ADMIN_PASSWORD="A-long-password-1")
        try:
            self.assertNotIn("demo", call(port, "/auth/config")[2])
            self.assertEqual(call(port, "/auth/demo-login", "POST", {"role": "admin"})[0], 404)
        finally:
            proc.terminate(); proc.wait(5)


if __name__ == "__main__":
    unittest.main()
