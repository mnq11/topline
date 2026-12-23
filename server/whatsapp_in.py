"""Inbound WhatsApp (Meta Cloud API webhook). Messages are stored and parsed with plain rules (no AI service involved);
a person reviews each one and turns it into an order with one click. Nothing is ordered automatically.
Questions about availability are answered by wa_agent when it is switched on and the WhatsApp API is configured."""
import hashlib
import hmac
import json
import os
import re

import orders
import outbox
import wa_agent
from db import ApiError, admin_ids, get_setting, log_event, notify_many, now_iso, one, plus, rows, tx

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


# ---------------------------------------------------------------- answering
MAX_REPLIES_PER_HOUR = 20


def _may_reply(conn, number):
    """Switched on, configured, and not in a loop with another machine."""
    return (get_setting(conn, "wa_agent_on", "1") == "1" and outbox.configured("whatsapp") and
            conn.execute("SELECT COUNT(*) FROM wa_messages WHERE from_number=? AND replied_at>?", (number, plus(hours=-1))).fetchone()[0] < MAX_REPLIES_PER_HOUR)


def _send_reply(conn, mid, number, text, close):
    try:
        outbox.TRANSPORTS["whatsapp"].reply(number, text)
    except Exception as e:                                        # noqa: BLE001 - the message stays in the inbox for a person
        conn.execute("UPDATE wa_messages SET note=? WHERE id=?", (("Reply failed: %s" % e)[:200], mid))
        return False
    conn.execute("UPDATE wa_messages SET reply=?, replied_at=?, status=CASE WHEN ? AND status='new' THEN 'answered' ELSE status END, handled_at=CASE WHEN ? THEN ? ELSE handled_at END WHERE id=?",
                 (text, now_iso(), 1 if close else 0, 1 if close else 0, now_iso(), mid))
    return True


def reply(conn, actor, mid, text, manual=False):
    """A person sends (or edits and sends) the answer. manual: it was sent from the user's own WhatsApp, only record it."""
    m = get(conn, mid)
    text = str(text or "").strip()[:4000]
    if not text:
        raise ApiError(400, "empty_message", "Write the answer first")
    if m["status"] not in ("new", "answered"):
        raise ApiError(409, "bad_status", "This message was already handled")
    if manual:
        conn.execute("UPDATE wa_messages SET reply=?, replied_at=? WHERE id=?", (text, now_iso(), mid))
    else:
        if not outbox.configured("whatsapp"):
            raise ApiError(409, "channel_not_configured", "This channel is not configured on the server")
        if m["received_at"] < plus(hours=-24):
            raise ApiError(409, "wa_window_closed", "WhatsApp only allows a free reply within 24 hours of the customer's message")
        if not _send_reply(conn, mid, m["from_number"], text, close=False):
            raise ApiError(502, "send_failed", "WhatsApp did not accept the message")
    with tx(conn):
        conn.execute("UPDATE wa_messages SET status='answered', handled_by=?, handled_at=? WHERE id=?", (actor["id"], now_iso(), mid))
        log_event(conn, actor["id"], "wa.reply", "wa_message", mid, manual=bool(manual))
    return get(conn, mid)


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
                ans = wa_agent.answer(conn, body, acct, parsed) if typ == "text" else {"intent": "other", "reply": None, "sure": False}
                may_send = ans["reply"] and _may_reply(conn, "+" + norm_number(frm))
                handled = may_send and ans["sure"]                # answered in full: no person needed
                with tx(conn):
                    if conn.execute("SELECT 1 FROM wa_messages WHERE wa_message_id=?", (mid,)).fetchone():
                        continue
                    cur = conn.execute("INSERT INTO wa_messages(wa_message_id,from_number,account_id,msg_type,body,parsed,received_at,intent,reply) VALUES(?,?,?,?,?,?,?,?,?)",
                                       (mid, "+" + norm_number(frm), acct, typ, body, json.dumps(parsed, ensure_ascii=False), now_iso(), ans["intent"], ans["reply"]))
                    row_id = cur.lastrowid
                    who = conn.execute("SELECT COALESCE(business_name,name) FROM accounts WHERE id=?", (acct,)).fetchone() if acct else None
                    who = who[0] if who else "+" + norm_number(frm)
                    if not handled:
                        notify_many(conn, admin_ids(conn), "wa_order", {"from": who}, "#/whatsapp")
                    stored += 1
                if may_send:                                      # outside the transaction: a slow network must not hold the write lock
                    ok = _send_reply(conn, row_id, "+" + norm_number(frm), ans["reply"], close=handled)
                    if handled and not ok:
                        with tx(conn):
                            notify_many(conn, admin_ids(conn), "wa_order", {"from": who}, "#/whatsapp")
    return {"stored": stored}


# ---------------------------------------------------------------- staff side
def _view(r):
    r["parsed"] = json.loads(r["parsed"] or "[]")
    return r


def list_(conn, status=None):
    where, args = ("1=1", [])
    if status in ("new", "converted", "rejected", "answered"):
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
    return {"agent_on": get_setting(conn, "wa_agent_on", "1") == "1", "agent_prices": get_setting(conn, "wa_agent_prices", "1") == "1",
            "answered": conn.execute("SELECT COUNT(*) FROM wa_messages WHERE status='answered'").fetchone()[0],
            "new": conn.execute("SELECT COUNT(*) FROM wa_messages WHERE status='new'").fetchone()[0],
            "configured": bool(os.environ.get("TOPLINE_WHATSAPP_VERIFY_TOKEN") and os.environ.get("TOPLINE_WHATSAPP_APP_SECRET")),
            "sending_configured": bool(os.environ.get("TOPLINE_WHATSAPP_TOKEN") and os.environ.get("TOPLINE_WHATSAPP_PHONE_ID"))}
