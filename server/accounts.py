"""Accounts: admin, distributors, customers (+ approval flow and per-account hidden products)."""
import hashlib
import re
import secrets
import time

import auth
import outbox
from db import ApiError, admin_ids, log_event, notify_many, now_iso, one, rows, set_code, tx
from db import plus as db_plus

PUBLIC = ("id", "code", "role", "status", "name", "business_name", "email", "phone", "address", "city",
          "postcode", "created_by_id", "created_at", "approved_at", "notes", "must_change_password", "credit_limit_p",
          "credit_hold", "payment_terms_days", "lang", "notify_email", "notify_whatsapp", "whatsapp_number", "offers_opt_out")
STAFF_ROLES = ("warehouse", "accountant", "driver")
PREFIX = {"distributor": "DS", "customer": "CU", "warehouse": "WH", "accountant": "AC", "driver": "DR"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def public(acc):
    return {k: acc[k] for k in PUBLIC}


def can_manage(actor, target):
    if actor["role"] == "admin":
        return True
    return actor["role"] == "distributor" and target["role"] == "customer" and target["created_by_id"] == actor["id"]


def get_managed(conn, actor, aid):
    acc = conn.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone()
    if not acc or not can_manage(actor, acc):
        raise ApiError(404, "account_not_found", "Account not found")
    return acc


def list_accounts(conn, actor, role=None, status=None, q=None):
    where, args = "1=1", []
    if actor["role"] == "distributor":
        where, args = "a.role='customer' AND a.created_by_id=?", [actor["id"]]
    elif actor["role"] == "accountant":
        where = "a.role IN ('customer','distributor')"
    elif actor["role"] not in ("admin",):
        raise ApiError(403, "forbidden", "Not allowed")
    if role:
        where += " AND a.role=?"
        args.append(role)
    if status:
        where += " AND a.status=?"
        args.append(status)
    if q:
        where += " AND (a.name LIKE ? OR a.business_name LIKE ? OR a.email LIKE ? OR a.code LIKE ?)"
        args += ["%" + q + "%"] * 4
    out = rows(conn.execute(
        """SELECT a.*, o.name AS owner_name,
             (SELECT COALESCE(SUM(MAX(total_p-credited_p-paid_p,0)),0) FROM invoices i WHERE i.customer_account_id=a.id
                AND i.status IN ('issued','partially_paid','overdue')) AS outstanding_p,
             (SELECT COUNT(*) FROM reservations r WHERE r.customer_account_id=a.id AND r.status='active') AS active_orders,
             (SELECT COUNT(*) FROM accounts c WHERE c.created_by_id=a.id AND c.role='customer') AS customer_count
           FROM accounts a LEFT JOIN accounts o ON o.id=a.created_by_id
           WHERE %s ORDER BY (a.status='pending_approval') DESC, a.role, a.name LIMIT 500""" % where, args))
    return [dict(public(a), owner_name=a["owner_name"], outstanding_p=a["outstanding_p"], active_orders=a["active_orders"],
                 customer_count=a["customer_count"]) for a in out]


def create_account(conn, actor, data):
    if actor["role"] not in ("admin", "distributor"):
        raise ApiError(403, "forbidden", "Not allowed")
    role = data.get("role") or "customer"
    if actor["role"] == "distributor" and role != "customer":
        raise ApiError(403, "forbidden", "Distributors can only create customers")
    if role not in ("distributor", "customer") + STAFF_ROLES:
        raise ApiError(400, "invalid_role", "Role must be distributor, customer, warehouse, accountant or driver")
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    if not name:
        raise ApiError(400, "name_required", "Name is required")
    if not EMAIL_RE.match(email):
        raise ApiError(400, "invalid_email", "Enter a valid email address")
    owner = actor["id"]
    if actor["role"] == "admin" and role == "customer" and data.get("owner_id"):
        o = conn.execute("SELECT id FROM accounts WHERE id=? AND role IN ('admin','distributor')", (data.get("owner_id"),)).fetchone()
        if not o:
            raise ApiError(400, "invalid_owner", "Unknown distributor")
        owner = o["id"]
    status = "pending_approval" if actor["role"] == "distributor" else "active"
    if role in STAFF_ROLES:
        owner = actor["id"]
    pw = data.get("password") or ""
    generated = None
    if not pw:
        pw = generated = auth.temp_password()
    elif len(pw) < 8:
        raise ApiError(400, "weak_password", "Password must be at least 8 characters")
    with tx(conn):
        if conn.execute("SELECT 1 FROM accounts WHERE lower(email)=?", (email,)).fetchone():
            raise ApiError(409, "email_exists", "This email is already registered")
        cur = conn.execute(
            """INSERT INTO accounts(role,status,name,business_name,email,phone,address,city,postcode,password_hash,
                                    must_change_password,created_by_id,created_at,approved_by_id,approved_at,notes)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (role, status, name, data.get("business_name") or None, email, data.get("phone") or None,
             data.get("address") or None, data.get("city") or None, data.get("postcode") or None,
             auth.hash_password(pw), 1 if generated else 0, owner, now_iso(),
             actor["id"] if status == "active" else None, now_iso() if status == "active" else None,
             data.get("notes") or None))
        aid = cur.lastrowid
        set_code(conn, "accounts", aid, PREFIX[role], 4)
        if status == "pending_approval":
            notify_many(conn, admin_ids(conn), "account_pending", {"name": name, "by": actor["name"]}, "#/accounts")
        log_event(conn, actor["id"], "account.create", "account", aid, role=role, status=status)
    acc = conn.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone()
    out = public(acc)
    if generated:
        out["temp_password"] = generated
    return out


def approve(conn, actor, aid):
    with tx(conn):
        acc = conn.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone()
        if not acc:
            raise ApiError(404, "account_not_found", "Account not found")
        if acc["status"] != "pending_approval":
            raise ApiError(409, "not_pending", "This account is not waiting for approval")
        conn.execute("UPDATE accounts SET status='active', approved_by_id=?, approved_at=? WHERE id=?",
                     (actor["id"], now_iso(), aid))
        notify_many(conn, [acc["created_by_id"]], "account_approved", {"name": acc["name"]}, "#/accounts")
        log_event(conn, actor["id"], "account.approve", "account", aid)
    return public(conn.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone())


def set_status(conn, actor, aid, status):
    if status not in ("active", "suspended"):
        raise ApiError(400, "invalid_status", "Status must be active or suspended")
    acc = conn.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone()
    if not acc:
        raise ApiError(404, "account_not_found", "Account not found")
    if acc["id"] == actor["id"]:
        raise ApiError(409, "self_change", "You cannot suspend your own account")
    with tx(conn):
        conn.execute("UPDATE accounts SET status=? WHERE id=?", (status, aid))
        if status == "suspended":
            conn.execute("DELETE FROM sessions WHERE account_id=?", (aid,))
        log_event(conn, actor["id"], "account.status", "account", aid, status=status)
    return public(conn.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone())


def admin_reset_password(conn, actor, aid):
    acc = conn.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone()
    if not acc:
        raise ApiError(404, "account_not_found", "Account not found")
    pw = auth.temp_password()
    with tx(conn):
        conn.execute("UPDATE accounts SET password_hash=?, must_change_password=1 WHERE id=?", (auth.hash_password(pw), aid))
        conn.execute("DELETE FROM sessions WHERE account_id=?", (aid,))
        log_event(conn, actor["id"], "account.reset_password", "account", aid)
    return {"temp_password": pw}


def update_account(conn, actor, aid, data):
    acc = get_managed(conn, actor, aid)
    fields = ("name", "business_name", "phone", "address", "city", "postcode", "notes")
    vals = {k: (data.get(k) or None) for k in fields if k in data}
    if "name" in vals and not vals["name"]:
        raise ApiError(400, "name_required", "Name is required")
    if any(v is not None and not isinstance(v, (str, int, float)) for v in vals.values()):
        raise ApiError(400, "invalid_text", "Write plain text")
    if actor["role"] == "admin":                       # credit control and terms are the administrator's call
        if "credit_limit_p" in data:
            v = data["credit_limit_p"]
            if v in (None, ""):
                vals["credit_limit_p"] = None
            else:
                try:
                    vals["credit_limit_p"] = int(v)
                except (TypeError, ValueError):
                    raise ApiError(400, "invalid_amount", "Credit limit must be a number of pence")
                if vals["credit_limit_p"] < 0:
                    raise ApiError(400, "invalid_amount", "Credit limit cannot be negative")
        if "credit_hold" in data:
            vals["credit_hold"] = 1 if data["credit_hold"] else 0
        if "payment_terms_days" in data:
            v = data["payment_terms_days"]
            if v in (None, ""):
                vals["payment_terms_days"] = None
            else:
                try:
                    vals["payment_terms_days"] = int(v)
                except (TypeError, ValueError):
                    raise ApiError(400, "invalid_number", "Terms must be a number of days")
                if not 0 <= vals["payment_terms_days"] <= 365:
                    raise ApiError(400, "invalid_number", "Terms must be between 0 and 365 days")
    if vals:
        conn.execute("UPDATE accounts SET %s WHERE id=?" % ",".join("%s=?" % k for k in vals), list(vals.values()) + [aid])
        log_event(conn, actor["id"], "account.update", "account", aid, fields=sorted(vals))
    return public(conn.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone())


def change_password(conn, acc, old, new):
    if not auth.verify_password(old or "", acc["password_hash"]):
        raise ApiError(400, "wrong_password", "Current password is wrong")
    if len(new or "") < 8:
        raise ApiError(400, "weak_password", "Password must be at least 8 characters")
    conn.execute("UPDATE accounts SET password_hash=?, must_change_password=0 WHERE id=?", (auth.hash_password(new), acc["id"]))


def hidden_products(conn, actor, aid):
    get_managed(conn, actor, aid)
    return [r[0] for r in conn.execute(
        "SELECT product_id FROM product_visibility_rules WHERE account_id=? AND is_hidden=1", (aid,))]


def set_hidden_products(conn, actor, aid, product_ids):
    get_managed(conn, actor, aid)
    try:
        ids = sorted({int(i) for i in product_ids})
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_ids", "product_ids must be a list of numbers")
    with tx(conn):
        conn.execute("DELETE FROM product_visibility_rules WHERE account_id=?", (aid,))
        for pid in ids:
            if conn.execute("SELECT 1 FROM products WHERE id=?", (pid,)).fetchone():
                conn.execute("INSERT INTO product_visibility_rules(account_id,product_id,is_hidden) VALUES(?,?,1)", (aid, pid))
        log_event(conn, actor["id"], "account.hidden_products", "account", aid, count=len(ids))
    return ids


def set_preferences(conn, acc, data):
    """Every user's own notification settings."""
    sets = {}
    if "lang" in data:
        if data["lang"] not in ("ar", "en"):
            raise ApiError(400, "invalid_setting", "Language must be ar or en")
        sets["lang"] = data["lang"]
    for k in ("notify_email", "notify_whatsapp", "offers_opt_out"):
        if k in data:
            sets[k] = 1 if data[k] else 0
    if "whatsapp_number" in data:
        num = re.sub(r"[\s\-()]", "", str(data["whatsapp_number"] or ""))
        if num and not re.match(r"^\+?[0-9]{7,15}$", num):
            raise ApiError(400, "invalid_phone", "Enter the number with its country code, e.g. +447700900123")
        sets["whatsapp_number"] = num or None
    if sets:
        conn.execute("UPDATE accounts SET %s WHERE id=?" % ",".join("%s=?" % k for k in sets), list(sets.values()) + [acc["id"]])
    return public(conn.execute("SELECT * FROM accounts WHERE id=?", (acc["id"],)).fetchone())


# ---- forgotten password ---------------------------------------------------------------------
RESET_MINUTES = 60
RESET_PER_HOUR = 3
_RESET_IP = {}


def forgot_password(conn, email, ip="-"):
    """Always answers the same way, so nobody can use it to find out which emails have accounts."""
    email = (email or "").strip().lower()
    if not EMAIL_RE.match(email):
        raise ApiError(400, "invalid_email", "Enter a valid email address")
    recent = [t for t in _RESET_IP.get(ip, []) if t > time.time() - 3600]
    _RESET_IP[ip] = recent
    if len(recent) >= 10:
        raise ApiError(429, "too_many_attempts", "Too many failed attempts, try again in a few minutes")
    recent.append(time.time())
    acc = conn.execute("SELECT * FROM accounts WHERE lower(email)=? AND status='active'", (email,)).fetchone()
    if not acc:
        return {"ok": True}
    since = db_plus(hours=-1)
    if one(conn.execute("SELECT COUNT(*) n FROM password_resets WHERE account_id=? AND created_at>?", (acc["id"], since)))["n"] >= RESET_PER_HOUR:
        return {"ok": True}
    token = secrets.token_urlsafe(32)
    with tx(conn):
        conn.execute("INSERT INTO password_resets(account_id,token_hash,created_at,expires_at) VALUES(?,?,?,?)",
                     (acc["id"], hashlib.sha256(token.encode()).hexdigest(), now_iso(), db_plus(minutes=RESET_MINUTES)))
        link = "%s/#/reset?token=%s" % (outbox.base_url(), token)
        if acc["lang"] == "ar":
            subj, body = "إعادة تعيين كلمة المرور", "طلبتَ إعادة تعيين كلمة المرور.\nافتح الرابط التالي خلال %d دقيقة:\n%s\n\nإن لم تطلب ذلك فتجاهل هذه الرسالة." % (RESET_MINUTES, link)
        else:
            subj, body = "Reset your password", "You asked to reset your password.\nOpen this link within %d minutes:\n%s\n\nIf you did not ask for this, ignore this message." % (RESET_MINUTES, link)
        outbox.queue_email(conn, acc["id"], acc["email"], subj, body, "password_reset")
        log_event(conn, acc["id"], "auth.forgot", "account", acc["id"])
    return {"ok": True}


def reset_password(conn, token, new):
    if len(new or "") < 8:
        raise ApiError(400, "weak_password", "Password must be at least 8 characters")
    h = hashlib.sha256((token or "").encode()).hexdigest()
    with tx(conn):
        r = conn.execute("SELECT * FROM password_resets WHERE token_hash=?", (h,)).fetchone()
        if not r or r["used_at"] or r["expires_at"] < now_iso():
            raise ApiError(400, "invalid_token", "This reset link is invalid or has expired")
        acc = conn.execute("SELECT * FROM accounts WHERE id=? AND status='active'", (r["account_id"],)).fetchone()
        if not acc:
            raise ApiError(400, "invalid_token", "This reset link is invalid or has expired")
        conn.execute("UPDATE accounts SET password_hash=?, must_change_password=0 WHERE id=?", (auth.hash_password(new), acc["id"]))
        conn.execute("UPDATE password_resets SET used_at=? WHERE account_id=? AND used_at IS NULL", (now_iso(), acc["id"]))
        conn.execute("DELETE FROM sessions WHERE account_id=?", (acc["id"],))       # sign out everywhere
        log_event(conn, acc["id"], "auth.reset", "account", acc["id"])
    return {"ok": True}
