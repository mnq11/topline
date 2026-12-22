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

# Stateless (signed) sessions: for the serverless demo, where every function instance has its own throw-away database.
# A session stored in one instance's SQLite is unknown to the next one, so the cookie itself carries the proof instead.
STATELESS = os.environ.get("TOPLINE_STATELESS_SESSIONS") == "1"
_SECRET = hashlib.sha256(("topline-demo-sessions|" + os.environ.get("TOPLINE_SESSION_SECRET", "")).encode()).digest()


def _sign(payload):
    return hmac.new(_SECRET, payload.encode(), hashlib.sha256).hexdigest()[:40]


def _issue(conn, acc):
    """New session token; in stateless mode a signed 's1.<id>.<expiry>.<email>.<sig>' string, otherwise a random token stored in the DB."""
    if STATELESS:
        exp = int(time.time()) + SESSION_DAYS * 86400
        payload = "%d.%d.%s" % (acc["id"], exp, hashlib.sha256(acc["email"].lower().encode()).hexdigest()[:16])
        return "s1." + payload + "." + _sign(payload)
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions(token,account_id,created_at,expires_at) VALUES(?,?,?,?)",
                 (token, acc["id"], now_iso(), plus(days=SESSION_DAYS)))
    return token


def _stateless_account(conn, token):
    try:
        _, aid, exp, tag, sig = token.split(".")
        if not hmac.compare_digest(sig, _sign("%s.%s.%s" % (aid, exp, tag))) or int(exp) < time.time():
            return None
        acc = conn.execute("SELECT * FROM accounts WHERE id=? AND status='active'", (int(aid),)).fetchone()
        if acc and hashlib.sha256(acc["email"].lower().encode()).hexdigest()[:16] == tag:
            return acc
    except Exception:
        pass
    return None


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
    return _issue(conn, acc), acc


def demo_login(conn, email):
    """Session for a seeded demo account (callers gate this on the demo flag). Never works for non-.test addresses."""
    acc = conn.execute("SELECT * FROM accounts WHERE lower(email)=?", (email,)).fetchone()
    if not email.endswith("@topline.test") or not acc or acc["status"] != "active":
        raise ApiError(404, "demo_account_missing", "Demo account not available")
    return _issue(conn, acc), acc


def account_for_token(conn, token):
    if not token:
        return None
    if STATELESS and token.startswith("s1."):
        return _stateless_account(conn, token)
    return conn.execute(
        """SELECT a.* FROM sessions s JOIN accounts a ON a.id=s.account_id
           WHERE s.token=? AND s.expires_at>? AND a.status='active'""",
        (token, now_iso()),
    ).fetchone()


def logout(conn, token):
    conn.execute("DELETE FROM sessions WHERE token=?", (token,))
