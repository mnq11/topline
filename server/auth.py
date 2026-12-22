"""Passwords, sessions, login throttling."""
import hashlib
import hmac
import os
import secrets
import time

from db import ApiError, now_iso, plus

ITERATIONS = int(os.environ.get("TOPLINE_PBKDF2", "150000"))
SESSION_DAYS = 7
_FAILS = {}          # key -> [timestamps]


def hash_password(pw, iterations=None):
    iterations = iterations or ITERATIONS
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf8"), salt, iterations)
    return "pbkdf2$%d$%s$%s" % (iterations, salt.hex(), dk.hex())


def verify_password(pw, stored):
    try:
        _, it, salt, dk = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", pw.encode("utf8"), bytes.fromhex(salt), int(it))
        return hmac.compare_digest(calc.hex(), dk)
    except Exception:
        return False


def temp_password():
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(10))


def _throttle_key(email, ip):
    return "%s|%s" % (email.lower(), ip)


def check_throttle(email, ip):
    key = _throttle_key(email, ip)
    recent = [t for t in _FAILS.get(key, []) if t > time.time() - 600]
    _FAILS[key] = recent
    if len(recent) >= 8:
        raise ApiError(429, "too_many_attempts", "Too many failed attempts, try again in a few minutes")


def login(conn, email, password, ip="-"):
    if not isinstance(email, str) or not isinstance(password or "", str):
        raise ApiError(400, "invalid_credentials_format", "Email and password must be text")
    email = (email or "").strip().lower()
    check_throttle(email, ip)
    acc = conn.execute("SELECT * FROM accounts WHERE lower(email)=?", (email,)).fetchone()
    if not acc or not verify_password(password or "", acc["password_hash"]):
        _FAILS.setdefault(_throttle_key(email, ip), []).append(time.time())
        raise ApiError(401, "invalid_credentials", "Wrong email or password")
    if acc["status"] == "pending_approval":
        raise ApiError(403, "account_pending", "Your account is waiting for approval")
    if acc["status"] != "active":
        raise ApiError(403, "account_suspended", "This account is suspended")
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions(token,account_id,created_at,expires_at) VALUES(?,?,?,?)",
                 (token, acc["id"], now_iso(), plus(days=SESSION_DAYS)))
    return token, acc


def demo_login(conn, email):
    """Session for a seeded demo account (callers gate this on the demo flag). Never works for non-.test addresses."""
    acc = conn.execute("SELECT * FROM accounts WHERE lower(email)=?", (email,)).fetchone()
    if not email.endswith("@topline.test") or not acc or acc["status"] != "active":
        raise ApiError(404, "demo_account_missing", "Demo account not available")
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions(token,account_id,created_at,expires_at) VALUES(?,?,?,?)",
                 (token, acc["id"], now_iso(), plus(days=SESSION_DAYS)))
    return token, acc


def account_for_token(conn, token):
    if not token:
        return None
    return conn.execute(
        """SELECT a.* FROM sessions s JOIN accounts a ON a.id=s.account_id
           WHERE s.token=? AND s.expires_at>? AND a.status='active'""",
        (token, now_iso()),
    ).fetchone()


def logout(conn, token):
    conn.execute("DELETE FROM sessions WHERE token=?", (token,))
