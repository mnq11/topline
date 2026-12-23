"""Expenses from photographed receipts: read -> check -> administrator approves -> books and export.

The text on the photo is read in the browser; `parse_text` turns that text into suggested fields and a person confirms them.
Nothing reaches the ledger, a container's cost or an export file until an administrator approves it."""
import base64
import binascii
import datetime as dt
import hashlib
import re

import accounting
import events
import fx
from db import ApiError, admin_ids, get_setting, log_event, notify_many, now_iso, one, rows, set_code, today, tx, whole
from xlsxio import HEADER, write_xlsx

# expense type -> container cost type (the ledger account per type is in accounting.EXPENSE_CODES)
CATEGORIES = {"freight": "freight", "clearance": "clearance", "duty": "duty", "insurance": "insurance", "port": "port", "transport": "transport", "fuel": "transport",
              "rent": "other", "utilities": "other", "office": "other", "packaging": "other", "loading": "loading", "storage": "storage", "purchases": "other", "bank": "other", "travel": "other", "other": "other"}
METHODS = ("bank_transfer", "cash", "card", "cheque", "other")
MAGIC = (("image/jpeg", b"\xff\xd8\xff"), ("image/png", b"\x89PNG\r\n\x1a\n"), ("application/pdf", b"%PDF-"))
MAX_FILE = 1_400_000


# ------------------------------------------------------------------ reading the text of a receipt
_MON = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_AMOUNT = re.compile(r"(?<![\d.,/-])(\d{1,3}(?:[, ]\d{3})+[.,]\d{2}|\d+[.,]\d{2})(?![\d/]|[.,]\d|\s*%)")
_CUR = (("USD", r"\bUSD\b|US\$|\$"), ("EUR", r"\bEUR\b|€"), ("AED", r"\bAED\b"), ("SAR", r"\bSAR\b"), ("CNY", r"\bCNY\b|\bRMB\b"), ("TRY", r"\bTRY\b"))


def _amounts(line):
    out = []
    for m in _AMOUNT.findall(line):
        whole_, dec = re.sub(r"[, ]", "", m[:-3]), m[-2:]
        out.append(int(whole_) * 100 + int(dec))
    return out


def _find_date(text):
    found = []
    for m in re.finditer(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b", text):
        found.append((m.start(), int(m[1]), int(m[2]), int(m[3])))
    for m in re.finditer(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})\b", text):          # UK order: day first
        y = int(m[3])
        found.append((m.start(), y + 2000 if y < 100 else y, int(m[2]), int(m[1])))
    for m in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?[ -]([A-Za-z]{3,9})[a-z]*[ ,.-]+(\d{4}|\d{2})\b", text):
        mon = _MON.get(m[2][:3].lower())
        if mon:
            y = int(m[3])
            found.append((m.start(), y + 2000 if y < 100 else y, mon, int(m[1])))
    limit = (dt.date.today() + dt.timedelta(days=1))
    for _pos, y, mo, d in sorted(found):
        try:
            day = dt.date(y, mo, d)
        except ValueError:
            continue
        if dt.date(2015, 1, 1) <= day <= limit:
            return day.isoformat()
    return None


def _guess_category(low):
    for cat, words in (("freight", ("freight", "shipping line", "bill of lading", "ocean", "sea waybill")), ("clearance", ("customs clearance", "clearance", "customs agent")),
                       ("duty", ("import duty", "hmrc", "c88")), ("port", ("port charges", "terminal handling", "demurrage", "quay")), ("loading", ("loading", "offloading", "forklift", "labour")), ("storage", ("storage", "warehousing")), ("fuel", ("diesel", "unleaded", "petrol", "litres", "pump")),
                       ("utilities", ("electricity", "kwh", "water bill", "broadband")), ("rent", ("rent ", "lease")), ("insurance", ("insurance", "policy no")),
                       ("transport", ("haulage", "courier", "parcel", "delivery service")), ("packaging", ("packaging", "pallet", "carton box")), ("office", ("stationery", "printer", "office"))):
        if any(w in low for w in words):
            return cat
    return "other"


def parse_text(text):
    """Best-effort suggestions from the text of a UK receipt or invoice. Missing values come back as None, never as a guess of zero."""
    text = str(text or "")[:20000]
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    total, vat, best = None, None, -1
    for i, ln in enumerate(lines):
        low = ln.lower()
        am = _amounts(ln) or (_amounts(lines[i + 1]) if i + 1 < len(lines) and re.search(r"total|amount due|balance due|vat|tax", low) and not _amounts(ln) and len(re.sub(r"[^a-z]", "", lines[i + 1].lower())) < 4 else [])
        if not am:
            continue
        is_vat = re.search(r"\bvat\b|\btax\b", low)
        if is_vat and not re.search(r"\b(reg|no|number)\b", low) and not re.search(r"\b(inc|incl|including|ex|excl|excluding|before)\b|total due|grand total|sub", low):
            vat = am[-1]
            continue
        if re.search(r"sub\s*-?total|total (ex|excl|before|net)|net total|savings|items total|total items", low):
            continue
        score = 4 if re.search(r"grand total|total (due|to pay|payable)|amount (due|payable)|balance due", low) else 3 if re.search(r"total.*(inc|vat)", low) else 2 if re.search(r"\btotal\b", low) else -1
        if score > best or (score == best and score > 0 and am[-1] > (total or 0)):
            best, total = score, am[-1]
    if best < 0:
        total = None
    if vat is not None and total is not None and vat >= total:
        vat = None
    inv = None
    for ln in lines:
        m = re.search(r"\b(?:invoice|receipt|inv|bill|document)\b\s*(?:no|number|num|#|ref)?\s*[.:#]*\s*([A-Z0-9][A-Z0-9/_-]{2,24})\b", ln, re.I)
        if m and re.search(r"\d", m[1]) and not re.fullmatch(r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}", m[1]):
            inv = m[1]
            break
    vendor = None
    for ln in lines[:8]:
        letters = re.sub(r"[^A-Za-z]", "", ln)
        if len(letters) >= 3 and len(letters) >= len(re.sub(r"\s", "", ln)) * 0.6 and not re.fullmatch(r"(tax |vat |sales )?(invoice|receipt)|(invoice|receipt) (no|number|date).*|date.*|tel.*|page.*|bill to.*|copy", ln, re.I):
            vendor = ln[:80].strip(" .,-|*")
            break
    cur = "GBP"
    if not re.search(r"£|\bGBP\b", text):
        for code, rx in _CUR:
            if re.search(rx, text):
                cur = code
                break
    return {"vendor": vendor, "invoice_no": inv, "expense_date": _find_date(text), "total_c": total, "vat_c": vat, "currency": cur,
            "category": _guess_category(text.lower())}


# ------------------------------------------------------------------ create / edit
def _file(data):
    f = data.get("file")
    if not f:
        return None
    raw = f.get("data") if isinstance(f, dict) else None
    if not isinstance(raw, str):
        raise ApiError(400, "bad_file", "Could not read the attached file")
    try:
        blob = base64.b64decode(raw.split(",", 1)[-1], validate=True)
    except (binascii.Error, ValueError):
        raise ApiError(400, "bad_file", "Could not read the attached file")
    mime = next((m for m, sig in MAGIC if blob.startswith(sig)), None)
    if not mime:
        raise ApiError(400, "bad_file", "Attach a JPEG or PNG photo, or a PDF")
    if len(blob) > MAX_FILE:
        raise ApiError(413, "file_too_large", "The attachment is larger than 1.4 MB")
    return mime, hashlib.sha256(blob).hexdigest(), blob


def _clean(conn, d):
    vendor = str(d.get("vendor") or "").strip()[:120]
    if not vendor:
        raise ApiError(400, "vendor_required", "Supplier name is required")
    try:
        day = dt.datetime.strptime(str(d.get("expense_date") or ""), "%Y-%m-%d").date()
    except ValueError:
        raise ApiError(400, "invalid_date", "Date must be YYYY-MM-DD")
    if day > dt.date.today() + dt.timedelta(days=1) or day.year < 2000:
        raise ApiError(400, "invalid_date", "The receipt date is in the future or too old")
    if d.get("category") not in CATEGORIES:
        raise ApiError(400, "invalid_category", "Choose an expense type")
    method = d.get("pay_method") or "card"
    if method not in METHODS:
        raise ApiError(400, "invalid_method", "Unknown payment method")
    try:
        total, vat = whole(d.get("total_c")), whole(d.get("vat_c") or 0)
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_amount", "Enter the total and VAT as numbers")
    if not 0 < total <= 10 ** 10 or not 0 <= vat < total:
        raise ApiError(400, "invalid_amount", "The total must be positive and larger than the VAT")
    cur, rate = fx.currency(d.get("currency")), None
    if cur != "GBP":
        if d.get("fx_rate") in (None, ""):
            raise ApiError(400, "fx_rate_required", "Enter the exchange rate for %s" % cur, currency=cur)
        rate = fx.parse_rate(d["fx_rate"])
    total_p = total if rate is None else fx.to_pence(total * 10, rate)
    vat_p = vat if rate is None else fx.to_pence(vat * 10, rate)
    if total_p <= 0:
        raise ApiError(400, "invalid_amount", "The converted total is zero")
    cid = d.get("container_id") or None
    if cid is not None and not conn.execute("SELECT 1 FROM containers WHERE id=?", (cid,)).fetchone():
        raise ApiError(404, "container_not_found", "Container not found")
    reclaim = get_setting(conn, "vat_registered", "1") == "1"
    return {"vendor": vendor, "invoice_no": str(d.get("invoice_no") or "").strip()[:60] or None, "expense_date": day.isoformat(), "category": d["category"],
            "currency": cur, "fx_rate": fx.text(rate) if rate is not None else None, "vat_c": vat, "total_c": total, "net_p": total_p - vat_p, "vat_p": vat_p,
            "total_p": total_p, "cost_p": total_p - vat_p if reclaim else total_p, "pay_method": method, "container_id": cid, "note": str(d.get("note") or "").strip()[:500] or None}


def _no_duplicate(conn, v, sha, eid):
    if v["invoice_no"]:
        r = conn.execute("""SELECT code FROM expenses WHERE lower(vendor)=lower(?) AND lower(invoice_no)=lower(?) AND status IN ('pending','approved') AND id<>?""",
                         (v["vendor"], v["invoice_no"], eid or 0)).fetchone()
        if r:
            raise ApiError(409, "duplicate_expense", "This invoice is already recorded as %s" % r["code"], ref=r["code"])
    if sha:
        r = conn.execute("""SELECT e.code FROM expense_files f JOIN expenses e ON e.id=f.expense_id WHERE f.sha256=? AND e.status IN ('pending','approved') AND e.id<>?""",
                         (sha, eid or 0)).fetchone()
        if r:
            raise ApiError(409, "duplicate_expense", "This photo is already attached to %s" % r["code"], ref=r["code"])


def save(conn, actor, d, eid=None):
    f, v = _file(d), _clean(conn, d)
    with tx(conn):
        if eid:
            cur = conn.execute("SELECT * FROM expenses WHERE id=?", (eid,)).fetchone()
            if not cur:
                raise ApiError(404, "expense_not_found", "Expense not found")
            if cur["status"] not in ("pending", "rejected"):
                raise ApiError(409, "expense_locked", "An approved expense can no longer be edited")
        _no_duplicate(conn, v, f and f[1], eid)
        if eid:         # a corrected rejection goes back to the queue
            conn.execute("UPDATE expenses SET %s, status='pending', reject_reason=NULL, decided_by_id=NULL, decided_at=NULL WHERE id=?" % ",".join("%s=?" % k for k in v), list(v.values()) + [eid])
        else:
            eid = conn.execute("INSERT INTO expenses(%s,created_by_id,created_at) VALUES(%s,?,?)" % (",".join(v), ",".join("?" * len(v))),
                               list(v.values()) + [actor["id"], now_iso()]).lastrowid
            set_code(conn, "expenses", eid, "EX")
        if f:
            conn.execute("INSERT INTO expense_files(expense_id,mime,sha256,data) VALUES(?,?,?,?) ON CONFLICT(expense_id) DO UPDATE SET mime=excluded.mime, sha256=excluded.sha256, data=excluded.data",
                         (eid,) + f)
        code = conn.execute("SELECT code FROM expenses WHERE id=?", (eid,)).fetchone()[0]
        notify_many(conn, [a for a in admin_ids(conn) if a != actor["id"]], "expense_pending", {"code": code, "vendor": v["vendor"], "total_p": v["total_p"]}, "#/expenses/%d" % eid)
        log_event(conn, actor["id"], "expense.save", "expense", eid, total_p=v["total_p"])
    return get(conn, eid)


# ------------------------------------------------------------------ decisions (administrator only)
def _row(conn, eid):
    e = one(conn.execute("SELECT * FROM expenses WHERE id=?", (eid,)))
    if not e:
        raise ApiError(404, "expense_not_found", "Expense not found")
    return e


def approve(conn, actor, eid):
    with tx(conn):
        e = _row(conn, eid)
        if e["status"] != "pending":
            raise ApiError(409, "not_pending", "This expense is not waiting for approval")
        accounting._check_open_period(conn, e["expense_date"])
        conn.execute("UPDATE expenses SET status='approved', decided_by_id=?, decided_at=? WHERE id=?", (actor["id"], now_iso(), eid))
        events.emit("expense_approved", conn, eid)
        if e["created_by_id"] != actor["id"]:
            notify_many(conn, [e["created_by_id"]], "expense_approved", {"code": e["code"], "vendor": e["vendor"], "total_p": e["total_p"]}, "#/expenses/%d" % eid)
        log_event(conn, actor["id"], "expense.approve", "expense", eid, total_p=e["total_p"])
    return get(conn, eid)


def link(conn, actor, eid, cid):
    """Attach an approved expense to a container that is still open (cid=None detaches it). One expense belongs to one container, so it is never counted twice;
    in the books its cost moves to the account of the goods on the way instead of being entered again."""
    with tx(conn):
        e = _row(conn, eid)
        if e["status"] != "approved":
            raise ApiError(409, "not_approved", "Only an approved expense can be linked")
        if e["export_id"]:
            raise ApiError(409, "expense_exported", "This expense was already exported")
        if cid is not None and e["container_id"]:
            raise ApiError(409, "expense_linked", "This expense already belongs to a container")
        for c in filter(None, (cid, e["container_id"])):
            r = conn.execute("SELECT status FROM containers WHERE id=?", (c,)).fetchone()
            if not r:
                raise ApiError(404, "container_not_found", "Container not found")
            if r["status"] != "draft":
                raise ApiError(409, "container_received", "This container is already received")
        conn.execute("UPDATE expenses SET container_id=? WHERE id=?", (cid, eid))
        events.emit("expense_moved", conn, eid)
        log_event(conn, actor["id"], "expense.link", "expense", eid, container=cid, before=e["container_id"])
    return get(conn, eid)


def reject(conn, actor, eid, reason):
    reason = str(reason or "").strip()[:300]
    if not reason:
        raise ApiError(400, "reason_required", "Write the reason so it can be corrected")
    with tx(conn):
        e = _row(conn, eid)
        if e["status"] != "pending":
            raise ApiError(409, "not_pending", "This expense is not waiting for approval")
        conn.execute("UPDATE expenses SET status='rejected', reject_reason=?, decided_by_id=?, decided_at=? WHERE id=?", (reason, actor["id"], now_iso(), eid))
        if e["created_by_id"] != actor["id"]:
            notify_many(conn, [e["created_by_id"]], "expense_rejected", {"code": e["code"], "vendor": e["vendor"], "reason": reason}, "#/expenses/%d" % eid)
        log_event(conn, actor["id"], "expense.reject", "expense", eid, reason=reason)
    return get(conn, eid)


def void(conn, actor, eid):
    """Undo an approval by mistake: the ledger entry is reversed. Not possible once exported or built into a received container."""
    with tx(conn):
        e = _row(conn, eid)
        if e["status"] != "approved":
            raise ApiError(409, "not_approved", "Only an approved expense can be cancelled")
        if e["export_id"]:
            raise ApiError(409, "expense_exported", "This expense was already exported")
        if conn.execute("SELECT 1 FROM container_costs WHERE expense_id=?", (eid,)).fetchone():
            raise ApiError(409, "expense_in_container", "This expense is part of the cost of a received container")
        if conn.execute("SELECT 1 FROM bank_lines WHERE match_type='expense' AND match_id=?", (eid,)).fetchone():
            raise ApiError(409, "expense_matched", "This expense is matched to a bank line; unmatch it first")
        conn.execute("UPDATE expenses SET status='void' WHERE id=?", (eid,))
        events.emit("expense_voided", conn, eid)
        log_event(conn, actor["id"], "expense.void", "expense", eid)
    return get(conn, eid)


# ------------------------------------------------------------------ reading
_SELECT = """SELECT e.*, cb.name AS created_by, db.name AS decided_by, c.code AS container_code, x.code AS export_code,
                    f.mime AS file_mime FROM expenses e LEFT JOIN accounts cb ON cb.id=e.created_by_id LEFT JOIN accounts db ON db.id=e.decided_by_id
             LEFT JOIN containers c ON c.id=e.container_id LEFT JOIN expense_exports x ON x.id=e.export_id LEFT JOIN expense_files f ON f.expense_id=e.id"""


def get(conn, eid):
    e = one(conn.execute(_SELECT + " WHERE e.id=?", (eid,)))
    if not e:
        raise ApiError(404, "expense_not_found", "Expense not found")
    return e


def listing(conn, status=None, q=None, container_id=None, limit=300):
    where, args = "1=1", []
    if status:
        where += " AND e.status=?"
        args.append(status)
    if container_id:
        where += " AND e.container_id=?"
        args.append(container_id)
    if q:
        where += " AND (e.vendor LIKE ? OR e.invoice_no LIKE ? OR e.code LIKE ?)"
        args += ["%" + q + "%"] * 3
    s = one(conn.execute("""SELECT COALESCE(SUM(status='pending'),0) AS pending, COALESCE(SUM(CASE WHEN status='pending' THEN total_p ELSE 0 END),0) AS pending_p,
                                   COALESCE(SUM(status='approved' AND export_id IS NULL),0) AS ready, COALESCE(SUM(CASE WHEN status='approved' AND export_id IS NULL THEN total_p ELSE 0 END),0) AS ready_p,
                                   COALESCE(SUM(CASE WHEN status='approved' AND substr(expense_date,1,7)=? THEN total_p ELSE 0 END),0) AS month_p FROM expenses""", (today()[:7],)))
    return {"items": rows(conn.execute(_SELECT + " WHERE %s ORDER BY e.id DESC LIMIT ?" % where, args + [limit])), "summary": s,
            "exports": rows(conn.execute("""SELECT x.id, x.code, x.created_at, a.name AS by_name, COUNT(e.id) AS n, COALESCE(SUM(e.total_p),0) AS total_p FROM expense_exports x
                                            LEFT JOIN expenses e ON e.export_id=x.id LEFT JOIN accounts a ON a.id=x.by_account_id GROUP BY x.id ORDER BY x.id DESC LIMIT 20"""))}


def meta(conn):
    return {"categories": list(CATEGORIES), "currencies": list(fx.CURRENCIES),
            "containers": rows(conn.execute("SELECT id, code, supplier, status FROM containers ORDER BY id DESC LIMIT 100"))}


def file_of(conn, eid):
    r = conn.execute("SELECT mime, data FROM expense_files WHERE expense_id=?", (eid,)).fetchone()
    if not r:
        raise ApiError(404, "not_found", "No attachment")
    return r["mime"], bytes(r["data"])


# ------------------------------------------------------------------ export (approved only)
def export_create(conn, actor):
    """Put every approved expense that was not exported before into one numbered file, so nothing is handed over twice."""
    with tx(conn):
        ids = [r[0] for r in conn.execute("SELECT id FROM expenses WHERE status='approved' AND export_id IS NULL ORDER BY expense_date, id")]
        if not ids:
            raise ApiError(409, "nothing_to_export", "There are no approved expenses waiting for export")
        xid = conn.execute("INSERT INTO expense_exports(by_account_id,created_at) VALUES(?,?)", (actor["id"], now_iso())).lastrowid
        code = set_code(conn, "expense_exports", xid, "XP", 4)
        conn.executemany("UPDATE expenses SET export_id=? WHERE id=?", [(xid, i) for i in ids])
        log_event(conn, actor["id"], "expense.export", "expense_export", xid, count=len(ids))
    return {"id": xid, "code": code, "count": len(ids)}


def export_file(conn, xid, fmt="csv"):
    x = one(conn.execute("SELECT * FROM expense_exports WHERE id=?", (xid,)))
    if not x:
        raise ApiError(404, "not_found", "Export not found")
    names = {r["code"]: r["name_en"] for r in conn.execute("SELECT code, name_en FROM ledger_accounts")}
    head = ["Reference", "Date", "Supplier", "Invoice no", "Type", "Ledger account", "Account name", "Currency", "Exchange rate", "Original total", "Net GBP", "VAT GBP", "Total GBP", "Paid by", "Container", "Approved by", "Approved at", "Note"]
    data = []
    for e in rows(conn.execute(_SELECT + " WHERE e.export_id=? ORDER BY e.expense_date, e.id", (xid,))):
        acct = accounting.expense_account(conn, e)
        data.append([e["code"], e["expense_date"], e["vendor"], e["invoice_no"] or "", e["category"], acct, names.get(acct, ""), e["currency"], e["fx_rate"] or "1", e["total_c"] / 100, e["net_p"] / 100,
                     e["vat_p"] / 100, e["total_p"] / 100, e["pay_method"].replace("_", " "), e["container_code"] or "", e["decided_by"] or "", (e["decided_at"] or "")[:10], e["note"] or ""])
    if fmt == "xlsx":
        return x["code"], write_xlsx([{"name": "Expenses", "rows": [[(c, HEADER) for c in head]] + data, "widths": [11, 11, 28, 16, 12, 9, 22, 9, 11, 12, 11, 11, 11, 13, 11, 18, 12, 30], "header": True}])
    safe = lambda v: "'" + v if isinstance(v, str) and v[:1] in "=+-@\t" and v else ("%.2f" % v if isinstance(v, float) else v)      # a supplier name must never run as a formula
    return x["code"], accounting._csv(head, [[safe(v) for v in r] for r in data])
