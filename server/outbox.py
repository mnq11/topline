"""Outbound email and WhatsApp.

Every in-app notification that has a template below is also queued for the recipient's
chosen channels (accounts.notify_email / notify_whatsapp). Queueing happens in the same
transaction as the notification, so a rolled-back order never sends a message. A background
job (cron) sends queued rows; a failure is retried with back-off and finally marked failed.

Secrets come ONLY from environment variables - never from the database or the repo:
  TOPLINE_SMTP_HOST / _PORT / _USER / _PASSWORD / _FROM / _SECURITY (starttls|ssl|none)
  TOPLINE_WHATSAPP_TOKEN / _PHONE_ID / _TEMPLATE / _LANG   (WhatsApp Business Cloud API)
  TOPLINE_BASE_URL   public address used in the links inside messages
Nothing is sent until a channel is configured; queued messages simply wait.
"""
import json
import os
import smtplib
import ssl
import urllib.error
import urllib.request
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

import db
from db import ApiError, now_iso, one, plus, rows, tx

MAX_ATTEMPTS = 5
BACKOFF_MIN = (1, 5, 30, 120, 720)
QUEUE_TTL_DAYS = 7


def money(p):
    return "£%s" % format((p or 0) / 100.0, ",.2f")


# ---- message templates (only these notification types leave the system) -------------------
T = {
    "invoice_issued": ("Invoice {code}", "فاتورة {code}",
                       "Invoice {code} has been issued for {total}.", "صدرت الفاتورة {code} بقيمة {total}."),
    "payment_recorded": ("Payment received", "تم استلام دفعة",
                         "Payment of {amount} was recorded on invoice {code}.", "سُجّلت دفعة {amount} على الفاتورة {code}."),
    "invoice_overdue": ("Invoice {code} is overdue", "الفاتورة {code} متأخرة",
                        "Invoice {code} is overdue. Outstanding: {due}.", "الفاتورة {code} متأخرة السداد. المتبقي: {due}."),
    "credit_note_issued": ("Credit note {code}", "إشعار دائن {code}",
                           "Credit note {code} was issued against {invoice} for {total}.", "صدر إشعار دائن {code} على {invoice} بقيمة {total}."),
    "reservation_created": ("Order {code}", "الطلب {code}",
                            "Order {code} was created. Held: {held}, waiting: {waiting}.", "تم إنشاء الطلب {code}. محجوز: {held}، بالانتظار: {waiting}."),
    "reservation_expiring": ("Reservation {code} expires soon", "الحجز {code} على وشك الانتهاء",
                             "Reservation {code} expires soon. Please confirm it.", "الحجز {code} على وشك الانتهاء. يرجى تأكيده."),
    "reservation_expired": ("Reservation {code} expired", "انتهى الحجز {code}",
                            "Reservation {code} expired and its stock was released.", "انتهى الحجز {code} وأُفرج عن مخزونه."),
    "backorder_fulfilled": ("Backorder filled", "لُبّي الطلب المعلّق",
                            "Backorder filled: {qty} x {product} reserved on {reservation}.", "لُبّي الطلب المعلّق: حُجز {qty} × {product} ضمن {reservation}."),
    "delivery_out": ("Your delivery is on its way", "توصيلتك في الطريق",
                     "Delivery {code} for invoice {invoice} has left our depot.", "التوصيلة {code} للفاتورة {invoice} غادرت المستودع."),
    "delivery_done": ("Delivered", "تم التسليم",
                      "Delivery {code} for invoice {invoice} was delivered.", "تم تسليم التوصيلة {code} للفاتورة {invoice}."),
    "delivery_failed": ("Delivery problem", "مشكلة في التوصيل",
                        "Delivery {code} for invoice {invoice} could not be completed: {reason}.", "تعذّر إتمام التوصيلة {code} للفاتورة {invoice}: {reason}."),
    "product_recall": ("Product recall: {product}", "سحب منتج: {product}",
                       "Please stop selling or using {product} batch {batch} and contact us. Reason: {reason}.",
                       "يرجى التوقف عن بيع أو استعمال {product} الدفعة {batch} والتواصل معنا. السبب: {reason}."),
    "account_approved": ("Your account was approved", "تمت الموافقة على حسابك",
                         "Account {name} was approved. You can sign in now.", "تمت الموافقة على الحساب {name}. يمكنك الدخول الآن."),
}


class _Safe(dict):
    def __missing__(self, k):
        return ""


def _fmt(tpl, payload):
    p = _Safe(payload)
    for k in ("total_p", "amount_p", "due_p"):
        if k in payload:
            p[k[:-2]] = money(payload[k])
    for k in ("held", "waiting"):
        if isinstance(payload.get(k), (list, tuple)):
            p[k] = len(payload[k])
    try:
        return tpl.format_map(p)
    except Exception:
        return tpl


def render(type_, payload, lang):
    t = T.get(type_)
    if not t:
        return None
    i = 1 if lang == "ar" else 0
    return _fmt(t[i], payload), _fmt(t[2 + i], payload)


def base_url():
    return os.environ.get("TOPLINE_BASE_URL", "http://localhost:%s" % os.environ.get("PORT", "8080")).rstrip("/")


def _company(conn):
    return db.get_setting(conn, "company_name") or "Topline Trading & Distribution Ltd"


# ---- transports ----------------------------------------------------------------------------
class EmailTransport:
    name = "email"

    def configured(self):
        return bool(os.environ.get("TOPLINE_SMTP_HOST") and os.environ.get("TOPLINE_SMTP_FROM"))

    def send(self, to, subject, body):
        host, port = os.environ["TOPLINE_SMTP_HOST"], int(os.environ.get("TOPLINE_SMTP_PORT", "587"))
        sec = os.environ.get("TOPLINE_SMTP_SECURITY", "starttls").lower()
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = os.environ["TOPLINE_SMTP_FROM"], to, subject
        msg["Date"], msg["Message-ID"] = formatdate(localtime=False), make_msgid()
        msg.set_content(body)
        ctx = ssl.create_default_context()
        smtp = smtplib.SMTP_SSL(host, port, timeout=15, context=ctx) if sec == "ssl" else smtplib.SMTP(host, port, timeout=15)
        try:
            if sec == "starttls":
                smtp.starttls(context=ctx)
            user = os.environ.get("TOPLINE_SMTP_USER")
            if user:
                smtp.login(user, os.environ.get("TOPLINE_SMTP_PASSWORD", ""))
            smtp.send_message(msg)
        finally:
            try:
                smtp.quit()
            except Exception:
                pass


class WhatsAppTransport:
    """WhatsApp Business Cloud API. Outside the 24-hour customer-service window WhatsApp only
    accepts pre-approved templates: set TOPLINE_WHATSAPP_TEMPLATE to a template with ONE body variable."""
    name = "whatsapp"

    def configured(self):
        return bool(os.environ.get("TOPLINE_WHATSAPP_TOKEN") and os.environ.get("TOPLINE_WHATSAPP_PHONE_ID"))

    def send(self, to, subject, body):
        self._post(to, body, os.environ.get("TOPLINE_WHATSAPP_TEMPLATE"))

    def reply(self, to, body):
        """Plain text answer to a customer who wrote in the last 24 hours: allowed without a template."""
        self._post(to, body, None, timeout=8)

    def _post(self, to, body, tpl, timeout=15):
        number = to.lstrip("+")
        if tpl:
            payload = {"messaging_product": "whatsapp", "to": number, "type": "template",
                       "template": {"name": tpl, "language": {"code": os.environ.get("TOPLINE_WHATSAPP_LANG", "en_GB")},
                                    "components": [{"type": "body", "parameters": [{"type": "text", "text": body[:1000]}]}]}}
        else:
            payload = {"messaging_product": "whatsapp", "to": number, "type": "text", "text": {"body": body[:4000]}}
        req = urllib.request.Request(
            "https://graph.facebook.com/v19.0/%s/messages" % os.environ["TOPLINE_WHATSAPP_PHONE_ID"],
            data=json.dumps(payload).encode("utf8"), method="POST",
            headers={"Authorization": "Bearer " + os.environ["TOPLINE_WHATSAPP_TOKEN"], "Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=timeout).read()
        except urllib.error.HTTPError as e:
            raise RuntimeError("WhatsApp API %s: %s" % (e.code, e.read()[:200].decode("utf8", "replace")))


TRANSPORTS = {"email": EmailTransport(), "whatsapp": WhatsAppTransport()}


def configured(channel):
    return bool(TRANSPORTS[channel].configured())


# ---- queueing ------------------------------------------------------------------------------
def _insert(conn, acc_id, channel, to, subject, body, kind):
    # The demo accounts use reserved .test addresses: never hand those to a real mail server.
    if channel == "email" and to.lower().endswith(".test") and not os.environ.get("TOPLINE_OUTBOX_ALLOW_TEST"):
        return
    conn.execute("INSERT INTO outbox(account_id,channel,to_addr,subject,body,kind,created_at) VALUES(?,?,?,?,?,?,?)",
                 (acc_id, channel, to, subject, body, kind, now_iso()))


def on_notify(conn, account_id, type_, payload, link):
    """db.notify hook: queue the notification on the recipient's channels."""
    if type_ not in T:
        return
    acc = conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
    if not acc or acc["status"] != "active":
        return
    subject, text = render(type_, payload, acc["lang"])
    footer = "\n\n" + _company(conn)
    if link and link.startswith("#"):
        footer = "\n" + base_url() + "/" + link + footer
    if acc["notify_email"] and acc["email"]:
        _insert(conn, account_id, "email", acc["email"], subject, text + footer, type_)
    if acc["notify_whatsapp"] and acc["whatsapp_number"]:
        _insert(conn, account_id, "whatsapp", acc["whatsapp_number"], subject, "%s\n%s" % (subject, text), type_)


def queue_email(conn, account_id, to, subject, body, kind):
    """Direct email that ignores notification preferences (password reset, test message)."""
    _insert(conn, account_id, "email", to, subject, body, kind)


def register():
    if on_notify not in db.NOTIFY_HOOKS:
        db.NOTIFY_HOOKS.append(on_notify)


# ---- sending -------------------------------------------------------------------------------
def dispatch(conn, limit=50):
    """Send what is due. Never raises; one bad message cannot block the others."""
    out = {"sent": 0, "failed": 0, "retry": 0, "expired": 0, "waiting": 0}
    cutoff = plus(days=-QUEUE_TTL_DAYS)
    out["expired"] = conn.execute("UPDATE outbox SET status='expired', last_error='not sent within %d days' "
                                  "WHERE status='queued' AND created_at<?" % QUEUE_TTL_DAYS, (cutoff,)).rowcount
    for ch in ("email", "whatsapp"):
        tr = TRANSPORTS[ch]
        if not tr.configured():
            out["waiting"] += one(conn.execute("SELECT COUNT(*) n FROM outbox WHERE status='queued' AND channel=?", (ch,)))["n"]
            continue
        due = rows(conn.execute("SELECT * FROM outbox WHERE status='queued' AND channel=? AND (next_try_at IS NULL OR next_try_at<=?) "
                                "ORDER BY id LIMIT ?", (ch, now_iso(), limit)))
        for m in due:
            try:
                tr.send(m["to_addr"], m["subject"] or "", m["body"])
            except Exception as e:                                   # noqa: BLE001 - any transport failure is retried
                n = m["attempts"] + 1
                err = str(e)[:300]
                if n >= MAX_ATTEMPTS:
                    conn.execute("UPDATE outbox SET status='failed', attempts=?, last_error=? WHERE id=?", (n, err, m["id"]))
                    out["failed"] += 1
                else:
                    conn.execute("UPDATE outbox SET attempts=?, last_error=?, next_try_at=? WHERE id=?",
                                 (n, err, plus(minutes=BACKOFF_MIN[min(n - 1, len(BACKOFF_MIN) - 1)]), m["id"]))
                    out["retry"] += 1
            else:
                conn.execute("UPDATE outbox SET status='sent', attempts=attempts+1, last_error=NULL, sent_at=? WHERE id=?",
                             (now_iso(), m["id"]))
                out["sent"] += 1
    return out


def overview(conn):
    counts = {r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) n FROM outbox GROUP BY status")}
    return {"email_configured": configured("email"), "whatsapp_configured": configured("whatsapp"),
            "counts": {k: counts.get(k, 0) for k in ("queued", "sent", "failed", "expired")}}


def listing(conn, status=None, channel=None, limit=200):
    where, args = ["1=1"], []
    if status:
        where.append("o.status=?"); args.append(status)
    if channel:
        where.append("o.channel=?"); args.append(channel)
    args.append(min(int(limit), 500))
    return rows(conn.execute(
        "SELECT o.id,o.channel,o.to_addr,o.subject,o.body,o.kind,o.status,o.attempts,o.last_error,o.created_at,o.sent_at,"
        "a.name account_name FROM outbox o LEFT JOIN accounts a ON a.id=o.account_id WHERE %s ORDER BY o.id DESC LIMIT ?"
        % " AND ".join(where), args))


def retry(conn, oid):
    with tx(conn):
        m = conn.execute("SELECT * FROM outbox WHERE id=?", (oid,)).fetchone()
        if not m:
            raise ApiError(404, "not_found", "Message not found")
        if m["status"] not in ("failed", "expired"):
            raise ApiError(409, "not_retryable", "Only failed or expired messages can be retried")
        conn.execute("UPDATE outbox SET status='queued', attempts=0, next_try_at=NULL, last_error=NULL WHERE id=?", (oid,))
    return {"ok": True}


def send_test(conn, actor, channel):
    if channel not in ("email", "whatsapp"):
        raise ApiError(400, "invalid_channel", "Channel must be email or whatsapp")
    if not configured(channel):
        raise ApiError(409, "channel_not_configured", "This channel is not configured on the server")
    to = actor["email"] if channel == "email" else actor["whatsapp_number"]
    if not to:
        raise ApiError(400, "no_recipient", "Set your WhatsApp number in your notification settings first")
    with tx(conn):
        _insert(conn, actor["id"], channel, to, "Topline test message", "This is a test message from Topline. If you can read it, %s works." % channel, "test")
    return dispatch(conn)


register()
