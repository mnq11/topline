"""Inbound WhatsApp (Meta Cloud API webhook). Messages are stored and parsed with plain rules (no AI service involved);
a person reviews each one and turns it into an order with one click. Nothing is ordered automatically."""
import hashlib
import hmac
import json
import os
import re

import orders
from db import ApiError, admin_ids, log_event, notify_many, now_iso, one, rows, tx

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_UNITS = r"(?:cartons?|ctns?|cases?|boxes|box|sacks?|كرتون(?:ة)?|كراتين|صندوق|علبة)"
_STOP = {"of", "the", "and", "please", "pls", "من", "و", "لو", "سمحت"}


def norm_number(v):
    d = re.sub(r"\D", "", str(v or "").translate(_DIGITS))
    if d.startswith("00"):
        d = d[2:]
    if d.startswith("0") and len(d) == 11:
        d = "44" + d[1:]
    return d


def verify_signature(raw, header):
    secret = os.environ.get("TOPLINE_WHATSAPP_APP_SECRET")
    if not secret:
        return bool(os.environ.get("TOPLINE_DEV"))          # unsigned payloads only on a developer machine
    if not header or not header.startswith("sha256="):
        return False
    calc = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(calc, header[7:])


def verify_challenge(query):
    token = os.environ.get("TOPLINE_WHATSAPP_VERIFY_TOKEN")
    if token and query.get("hub.mode") == "subscribe" and hmac.compare_digest(query.get("hub.verify_token", ""), token):
        return query.get("hub.challenge", "")
    raise ApiError(403, "forbidden", "Verification failed")


# ---------------------------------------------------------------- parsing
def _tok(s):
    s = re.sub(r"[^\w\u0600-\u06FF]+", " ", s.lower().translate(_DIGITS))
    return [w for w in s.split() if len(w) >= 2 and w not in _STOP]


def _catalog(conn):
    return rows(conn.execute("SELECT id, sku, name, name_ar, active FROM products WHERE active=1"))


def resolve_ref(ref, catalog):
    ref = ref.strip()
    if not ref:
        return "unknown", []
    for p in catalog:
        if p["sku"].lower() == ref.lower():
            return "ok", [p]
    toks = _tok(ref)
    if not toks:
        return "unknown", []
    hits = []
    for p in catalog:
        hay = " ".join(_tok(p["name"]) + _tok(p["name_ar"] or "") + [p["sku"].lower()])
        if all(t in hay for t in toks):
            hits.append(p)
    if len(hits) == 1:
        return "ok", hits
    exact = [p for p in hits if " ".join(_tok(p["name"])) == " ".join(toks)]
    if len(exact) == 1:
        return "ok", exact
    return ("ambiguous" if hits else "unknown"), hits[:5]


def parse_line(line, catalog):
    raw = line.strip()
    if not raw:
        return None
    text = raw.translate(_DIGITS).replace("×", "x")
    splits = []
    m = re.match(r"^(\d{1,4})\s*(?:x|\*)?\s*" + _UNITS + r"?\s*(?:of\s+)?(.+)$", text, re.I)
    if m:
        splits.append((m.group(2), int(m.group(1))))
    m = re.match(r"^(.+?)\s*(?:x|\*|:|=|-)\s*(\d{1,4})\s*" + _UNITS + r"?$", text, re.I) or re.match(r"^(.+?)\s+(\d{1,4})\s*" + _UNITS + r"?$", text, re.I)
    if m:
        splits.append((m.group(1), int(m.group(2))))
    splits.append((text, 1))
    best = None
    for ref, qty in splits:
        status, cands = resolve_ref(ref, catalog)
        if status == "ok" or (status == "ambiguous" and not best):
            best = (status, cands, qty, ref)
            if status == "ok":
                break
    if not best:
        return {"raw": raw, "status": "unknown", "qty": splits[0][1], "candidates": []}
    status, cands, qty, ref = best
    if not 1 <= qty <= 10000:
        status = "unknown"
    out = {"raw": raw, "status": status, "qty": qty, "candidates": [{"id": c["id"], "sku": c["sku"], "name": c["name"]} for c in cands]}
    if status == "ok":
        out.update(product_id=cands[0]["id"], sku=cands[0]["sku"], name=cands[0]["name"])
    return out


def parse_text(conn, body):
    cat = _catalog(conn)
    out = []
    for line in re.split(r"[\n;،,]+", body or ""):
        r = parse_line(line, cat)
        if r:
            out.append(r)
    return out


def match_account(conn, number):
    n = norm_number(number)
    if not n:
        return None
    for a in rows(conn.execute("SELECT id, role, status, whatsapp_number, phone FROM accounts WHERE role='customer' AND (whatsapp_number IS NOT NULL OR phone IS NOT NULL)")):
        if n in (norm_number(a["whatsapp_number"]), norm_number(a["phone"])):
            return a["id"]
    return None


# ---------------------------------------------------------------- webhook
def handle_payload(conn, payload):
    stored = 0
    for entry in payload.get("entry") or []:
        for ch in entry.get("changes") or []:
            for m in (ch.get("value") or {}).get("messages") or []:
                mid, frm, typ = str(m.get("id") or ""), str(m.get("from") or ""), m.get("type") or "text"
                if not mid or not frm:
                    continue
                body = ((m.get("text") or {}).get("body") or "") if typ == "text" else "[%s]" % typ
                body = body[:4000]
                parsed = parse_text(conn, body) if typ == "text" else []
                acct = match_account(conn, frm)
                with tx(conn):
                    if conn.execute("SELECT 1 FROM wa_messages WHERE wa_message_id=?", (mid,)).fetchone():
                        continue
                    cur = conn.execute("INSERT INTO wa_messages(wa_message_id,from_number,account_id,msg_type,body,parsed,received_at) VALUES(?,?,?,?,?,?,?)",
                                       (mid, "+" + norm_number(frm), acct, typ, body, json.dumps(parsed, ensure_ascii=False), now_iso()))
                    who = conn.execute("SELECT COALESCE(business_name,name) FROM accounts WHERE id=?", (acct,)).fetchone() if acct else None
                    notify_many(conn, admin_ids(conn), "wa_order", {"from": who[0] if who else "+" + norm_number(frm)}, "#/whatsapp")
                    stored += 1
    return {"stored": stored}


# ---------------------------------------------------------------- staff side
def _view(r):
    r["parsed"] = json.loads(r["parsed"] or "[]")
    return r


def list_(conn, status=None):
    where, args = ("1=1", [])
    if status in ("new", "converted", "rejected"):
        where, args = "m.status=?", [status]
    return [_view(r) for r in rows(conn.execute(
        """SELECT m.*, COALESCE(a.business_name,a.name) AS customer_name, o.code AS reservation_code FROM wa_messages m LEFT JOIN accounts a ON a.id=m.account_id
           LEFT JOIN reservations o ON o.id=m.reservation_id WHERE %s ORDER BY m.status='new' DESC, m.id DESC LIMIT 200""" % where, args))]


def get(conn, mid):
    r = one(conn.execute("SELECT m.*, COALESCE(a.business_name,a.name) AS customer_name FROM wa_messages m LEFT JOIN accounts a ON a.id=m.account_id WHERE m.id=?", (mid,)))
    if not r:
        raise ApiError(404, "message_not_found", "Message not found")
    return _view(r)


def convert(conn, actor, mid, d):
    m = get(conn, mid)
    if m["status"] != "new":
        raise ApiError(409, "bad_status", "This message was already handled")
    cust = d.get("customer_id") or m["account_id"]
    if not cust:
        raise ApiError(400, "customer_required", "Pick the customer this order is for")
    lines = d.get("items")
    if lines is None:
        lines = [{"product_id": p["product_id"], "qty": p["qty"]} for p in m["parsed"] if p["status"] == "ok"]
    if not lines:
        raise ApiError(400, "no_items", "Add at least one product")
    order = orders.create_reservation(conn, dict(actor, role="admin"), cust, lines, "WhatsApp order", None)["order"]
    with tx(conn):
        conn.execute("UPDATE wa_messages SET status='converted', reservation_id=?, account_id=?, handled_by=?, handled_at=? WHERE id=?", (order["id"], int(cust), actor["id"], now_iso(), mid))
        log_event(conn, actor["id"], "wa.convert", "wa_message", mid, reservation=order["code"])
    return {"message": get(conn, mid), "order": order}


def reject(conn, actor, mid, note=None):
    m = get(conn, mid)
    if m["status"] != "new":
        raise ApiError(409, "bad_status", "This message was already handled")
    with tx(conn):
        conn.execute("UPDATE wa_messages SET status='rejected', note=?, handled_by=?, handled_at=? WHERE id=?", ((note or "").strip()[:200] or None, actor["id"], now_iso(), mid))
    return get(conn, mid)


def link_customer(conn, actor, mid, customer_id):
    get(conn, mid)
    if not conn.execute("SELECT 1 FROM accounts WHERE id=? AND role='customer'", (customer_id,)).fetchone():
        raise ApiError(404, "customer_not_found", "Customer not found")
    with tx(conn):
        conn.execute("UPDATE wa_messages SET account_id=? WHERE id=? AND status='new'", (customer_id, mid))
    return get(conn, mid)


def summary(conn):
    return {"new": conn.execute("SELECT COUNT(*) FROM wa_messages WHERE status='new'").fetchone()[0],
            "configured": bool(os.environ.get("TOPLINE_WHATSAPP_VERIFY_TOKEN") and os.environ.get("TOPLINE_WHATSAPP_APP_SECRET")),
            "sending_configured": bool(os.environ.get("TOPLINE_WHATSAPP_TOKEN") and os.environ.get("TOPLINE_WHATSAPP_PHONE_ID"))}
