"""Offers: a set of products at a special price for some days, with its own catalogue, its own public link, and sending to customers.

An administrator's offer is for every customer; a distributor's offer is for that distributor's customers only.
While an offer is active its price is used automatically whenever it is better than the customer's normal price (see catalog.effective_price)."""
import re
import secrets
import urllib.parse

import outbox
from catalog import active_rules, effective_price, hidden_product_ids
from db import ApiError, get_setting, log_event, now_iso, one, rows, set_code, today, tx, whole
from inventory import parse_date

MAX_ITEMS = 200


def _state(o):
    if o["status"] == "active":
        return "scheduled" if o["valid_from"] > today() else "ended" if o["valid_to"] < today() else "active"
    return o["status"]


def _scope(actor):
    if actor["role"] == "admin":
        return "1=1", []
    if actor["role"] == "distributor":
        return "(o.owner_id=? OR (w.role='admin' AND o.status='active' AND o.valid_from<=? AND o.valid_to>=?))", [actor["id"], today(), today()]
    return "(o.status='active' AND o.valid_from<=? AND o.valid_to>=? AND (w.role='admin' OR o.owner_id=?))", [today(), today(), actor["created_by_id"]]


def _items(conn, oid, viewer=None):
    """viewer: a customer account sees his own normal price as the old price, and nothing that is hidden from him."""
    out = rows(conn.execute(
        """SELECT i.product_id, i.price_p, i.min_qty, p.sku, p.name, p.name_ar, p.image, p.pack_desc, p.sale_unit, p.min_order_qty, p.base_price_p, p.vat_rate, p.active,
                  c.slug AS category, c.name_en AS category_en, c.name_ar AS category_ar FROM offer_items i JOIN products p ON p.id=i.product_id
           JOIN categories c ON c.id=p.category_id WHERE i.offer_id=? ORDER BY c.sort, p.sort, p.name""", (oid,)))
    hidden = hidden_product_ids(conn, viewer) if viewer else set()
    rules = active_rules(conn, viewer, offers=False) if viewer and viewer["role"] == "customer" else {}
    for i in out:
        i["normal_p"] = effective_price(i["base_price_p"], rules.get(i["product_id"], []), i["min_qty"])["unit_price_p"]
        i["off_pct"] = int((i["normal_p"] - i["price_p"]) * 100 / i["normal_p"]) if i["normal_p"] > i["price_p"] else 0
    return [i for i in out if i["product_id"] not in hidden]


def listing(conn, actor):
    where, args = _scope(actor)
    out = rows(conn.execute(
        """SELECT o.*, w.role AS owner_role, COALESCE(w.business_name,w.name) AS owner_name, (SELECT COUNT(*) FROM offer_items WHERE offer_id=o.id) AS n_items,
                  (SELECT COUNT(DISTINCT account_id) FROM offer_sends WHERE offer_id=o.id) AS n_sent
           FROM offers o JOIN accounts w ON w.id=o.owner_id WHERE %s ORDER BY o.id DESC LIMIT 100""" % where, args))
    for o in out:
        o["state"] = _state(o)
        o["thumb_skus"] = [r[0] for r in conn.execute("SELECT p.sku FROM offer_items i JOIN products p ON p.id=i.product_id WHERE i.offer_id=? ORDER BY p.sort LIMIT 6", (o["id"],))]
        _strip(o, actor)
    return out


def _strip(o, actor):
    o["mine"] = actor["role"] == "admin" or o["owner_id"] == actor["id"]
    if actor["role"] == "customer":
        o.pop("n_sent", None)


def get(conn, actor, oid, write=False):
    where, args = _scope(actor)
    o = one(conn.execute("SELECT o.*, w.role AS owner_role, COALESCE(w.business_name,w.name) AS owner_name FROM offers o JOIN accounts w ON w.id=o.owner_id WHERE o.id=? AND " + where, [oid] + args))
    if not o:
        raise ApiError(404, "offer_not_found", "Offer not found")
    _strip(o, actor)
    if write and not o["mine"]:
        raise ApiError(403, "forbidden", "This offer belongs to the company")
    o["state"] = _state(o)
    o["items"] = _items(conn, oid, actor if actor["role"] != "admin" else None)
    if actor["role"] == "distributor":            # so he sees what an offer leaves him
        own = active_rules(conn, actor)
        for i in o["items"]:
            i["own_p"] = effective_price(i["base_price_p"], own.get(i["product_id"], []), i["min_qty"])["unit_price_p"]
    return o


def _clean(conn, owner, data):
    title = str(data.get("title") or "").strip()[:100]
    if not title:
        raise ApiError(400, "title_required", "Give the offer a title")
    frm = parse_date(data.get("valid_from"), "valid_from") or today()
    to = parse_date(data.get("valid_to"), "valid_to")
    if not to or to < frm:
        raise ApiError(400, "invalid_dates", "The end date must be after the start date")
    items, own, hidden = {}, active_rules(conn, owner), hidden_product_ids(conn, owner)
    for it in data.get("items") or []:
        try:
            pid, price, mq = whole(it["product_id"]), whole(it["price_p"]), whole(it.get("min_qty") or 1)
        except (KeyError, TypeError, ValueError):
            raise ApiError(400, "invalid_price", "Every product needs an offer price")
        p = conn.execute("SELECT * FROM products WHERE id=? AND active=1", (pid,)).fetchone()
        if not p or pid in hidden:
            raise ApiError(400, "product_unavailable", "Product %s is not available" % pid)
        if price <= 0 or mq < 1 or mq > 10000:
            raise ApiError(400, "invalid_price", "Check the offer price of %s" % p["name"])
        if price >= p["base_price_p"]:
            raise ApiError(400, "offer_not_lower", "The offer price of %s must be below its normal price" % p["name"], product=p["name"])
        if owner["role"] == "distributor" and price < effective_price(p["base_price_p"], own.get(pid, []), mq)["unit_price_p"]:
            raise ApiError(409, "offer_below_own", "The offer price of %s is below your own price" % p["name"], product=p["name"])
        items[pid] = (price, mq)
    if len(items) > MAX_ITEMS:
        raise ApiError(400, "invalid_item", "Too many products")
    return title, str(data.get("note") or "").strip()[:500] or None, frm, to, items


def save(conn, actor, data, oid=None):
    with tx(conn):
        o = get(conn, actor, oid, write=True) if oid else None
        owner = conn.execute("SELECT * FROM accounts WHERE id=?", (o["owner_id"] if o else actor["id"],)).fetchone()
        title, note, frm, to, items = _clean(conn, owner, data)
        if o:
            if o["status"] == "active" and not items:
                raise ApiError(400, "no_items", "Add at least one product")
            conn.execute("UPDATE offers SET title=?, note=?, valid_from=?, valid_to=? WHERE id=?", (title, note, frm, to, oid))
            conn.execute("DELETE FROM offer_items WHERE offer_id=?", (oid,))
        else:
            oid = conn.execute("INSERT INTO offers(owner_id,title,note,valid_from,valid_to,token,created_at) VALUES(?,?,?,?,?,?,?)",
                               (actor["id"], title, note, frm, to, secrets.token_urlsafe(12), now_iso())).lastrowid
            set_code(conn, "offers", oid, "OF")
        conn.executemany("INSERT INTO offer_items(offer_id,product_id,price_p,min_qty) VALUES(?,?,?,?)", [(oid, k, v[0], v[1]) for k, v in items.items()])
        log_event(conn, actor["id"], "offer.save", "offer", oid, items=len(items))
    return get(conn, actor, oid)


def set_status(conn, actor, oid, status):
    if status not in ("draft", "active", "ended"):
        raise ApiError(400, "bad_status", "Unknown status")
    with tx(conn):
        o = get(conn, actor, oid, write=True)
        if status == "active":
            if not o["items"]:
                raise ApiError(400, "no_items", "Add at least one product")
            if o["valid_to"] < today():
                raise ApiError(400, "invalid_dates", "The end date has passed")
        conn.execute("UPDATE offers SET status=? WHERE id=?", (status, oid))
        log_event(conn, actor["id"], "offer.status", "offer", oid, status=status)
    return get(conn, actor, oid)


def delete(conn, actor, oid):
    with tx(conn):
        o = get(conn, actor, oid, write=True)
        if o["status"] != "draft":
            raise ApiError(409, "offer_not_draft", "Only a draft can be deleted; end the offer instead")
        conn.execute("DELETE FROM offers WHERE id=?", (oid,))
    return {"ok": True}


# ------------------------------------------------------------------ catalogue
def catalogue(conn, o, viewer=None):
    """What the printed / public page needs. Public visitors see the standard price as the old price, never anyone's private price."""
    w = conn.execute("SELECT * FROM accounts WHERE id=?", (o["owner_id"],)).fetchone()
    phone = w["whatsapp_number"] or w["phone"] if w["role"] == "distributor" else get_setting(conn, "company_phone", "")
    return {"offer": o, "items": [i for i in _items(conn, o["id"], viewer) if i["active"]], "seller": (w["business_name"] or w["name"]) if w["role"] == "distributor" else None, "phone": phone}


def public(conn, token):
    o = one(conn.execute("SELECT o.* FROM offers o JOIN accounts w ON w.id=o.owner_id WHERE o.token=? AND w.status='active'", (str(token),)))
    if not o or _state(o) != "active":
        return None
    return catalogue(conn, o)


# ------------------------------------------------------------------ sending
def wa_digits(number):
    from whatsapp_in import norm_number
    n = norm_number(number)
    return n if 8 <= len(n) <= 15 else None


def _recipients(conn, actor, o):
    where, args = "a.role='customer' AND a.status='active'", []
    if o["owner_role"] == "distributor":
        where += " AND a.created_by_id=?"
        args.append(o["owner_id"])
    elif actor["role"] == "distributor":
        where += " AND a.created_by_id=?"
        args.append(actor["id"])
    return rows(conn.execute("SELECT a.* FROM accounts a WHERE %s ORDER BY COALESCE(a.business_name,a.name)" % where, args))


def link(o, base):
    return "%s/o/%s" % (base, o["token"])


def message(conn, o, lang, base, email=False):
    """(subject, text) in the customer's language."""
    items = [i for i in _items(conn, o["id"]) if i["active"]]
    ar = lang == "ar"
    who = get_setting(conn, "company_name") or "Topline"
    if o["owner_role"] == "distributor":
        who = o["owner_name"]
    lines = ["• %s — £%.2f" % ((ar and i["name_ar"]) or i["name"], i["price_p"] / 100) + ((" (من %d)" if ar else " (from %d)") % i["min_qty"] if i["min_qty"] > 1 else "") for i in items[:5]]
    if len(items) > 5:
        lines.append(("و%d أصناف أخرى" if ar else "and %d more") % (len(items) - 5))
    if ar:
        text = "%s\n%sساري حتى %s\n\n%s\n\nكتالوج العرض:\n%s\n\n%s" % (o["title"], (o["note"] + "\n") if o["note"] else "", o["valid_to"], "\n".join(lines), link(o, base), who)
        stop = "\n\nلإيقاف رسائل العروض: ادخل إلى حسابك ← الإشعارات، أو رد علينا بكلمة إيقاف."
    else:
        text = "%s\n%sValid until %s\n\n%s\n\nOffer catalogue:\n%s\n\n%s" % (o["title"], (o["note"] + "\n") if o["note"] else "", o["valid_to"], "\n".join(lines), link(o, base), who)
        stop = "\n\nTo stop offer messages: sign in and open Notification settings, or reply STOP."
    return "%s — %s" % (o["title"], who), text + stop


def audience(conn, actor, oid, base):
    """Who can get it, on which channel, and ready-made links that open the user's own mail / WhatsApp app (these work without any server set-up)."""
    o = get(conn, actor, oid)
    sent = {}
    for r in conn.execute("SELECT * FROM offer_sends WHERE offer_id=?", (oid,)):
        sent.setdefault(r["account_id"], {})[r["channel"]] = r["sent_at"]
    out = []
    for a in _recipients(conn, actor, o):
        subj, text = message(conn, o, a["lang"], base)
        wa, q = wa_digits(a["whatsapp_number"] or a["phone"]), urllib.parse.quote
        out.append({"id": a["id"], "name": a["business_name"] or a["name"], "email": a["email"], "whatsapp": ("+" + wa) if wa else None, "opted_out": bool(a["offers_opt_out"]), "sent": sent.get(a["id"], {}),
                    "wa_link": "https://wa.me/%s?text=%s" % (wa, q(text)) if wa else None, "mail_link": "mailto:%s?subject=%s&body=%s" % (q(a["email"]), q(subj), q(text))})
    subj, text = message(conn, o, actor["lang"], base)
    return {"state": o["state"], "link": link(o, base), "subject": subj, "text": text, "customers": out, "email_configured": outbox.configured("email"), "whatsapp_configured": outbox.configured("whatsapp")}


def _mark(conn, oid, aid, channel, auto):
    conn.execute("""INSERT INTO offer_sends(offer_id,account_id,channel,auto,sent_at) VALUES(?,?,?,?,?)
                    ON CONFLICT(offer_id,account_id,channel) DO UPDATE SET auto=excluded.auto, sent_at=excluded.sent_at""", (oid, aid, channel, auto, now_iso()))


def send(conn, actor, oid, data, base):
    """auto: queue on the server's own email / WhatsApp. manual: only note that the user opened the message in his own app."""
    channel, manual = data.get("channel"), bool(data.get("manual"))
    if channel not in ("email", "whatsapp"):
        raise ApiError(400, "invalid_channel", "Channel must be email or whatsapp")
    try:
        ids = {whole(x) for x in data.get("customer_ids") or []}
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_item", "customer_ids must be a list of ids")
    if not ids:
        raise ApiError(400, "no_customers", "Choose at least one customer")
    if not manual and not outbox.configured(channel):
        raise ApiError(409, "channel_not_configured", "This channel is not configured on the server")
    done, skipped = 0, []
    with tx(conn):
        o = get(conn, actor, oid)
        if o["state"] != "active":
            raise ApiError(409, "offer_not_active", "Publish the offer first")
        for a in _recipients(conn, actor, o):
            if a["id"] not in ids:
                continue
            to = a["email"] if channel == "email" else wa_digits(a["whatsapp_number"] or a["phone"])
            if a["offers_opt_out"] or not to or (not manual and channel == "email" and to.lower().endswith(".test")):
                skipped.append(a["business_name"] or a["name"])
                continue
            if not manual:
                subj, text = message(conn, o, a["lang"], base)
                outbox._insert(conn, a["id"], channel, to if channel == "email" else "+" + to, subj, text, "offer")
            _mark(conn, oid, a["id"], channel, 0 if manual else 1)
            done += 1
        log_event(conn, actor["id"], "offer.send", "offer", oid, channel=channel, sent=done, manual=manual)
    return {"queued": done, "skipped": skipped}
