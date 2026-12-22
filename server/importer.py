"""CSV import wizards for moving data in from another system: customers, suppliers and opening stock.
Every file is checked row by row first (preview); nothing is written until the whole file is clean."""
import csv
import io
import re

import accounts
import auth
import inventory
import purchasing
import warehouses
from db import ApiError, log_event, one, rows, today

MAX_ROWS = 5000
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

SPEC = {
    "customers": {"cols": ["business_name", "name", "email", "phone", "address", "city", "postcode", "notes"],
                  "required": ["name", "email"], "example": ["Al Noor Grocery", "Ahmed Noor", "ahmed@example.co.uk", "0121 000 0000", "12 High St", "Birmingham", "B1 1AA", ""]},
    "suppliers": {"cols": ["name", "contact_name", "email", "phone", "address", "city", "postcode", "vat_number", "payment_terms_days", "country"],
                  "required": ["name"], "example": ["Gulf Foods LLC", "Sami", "sales@example.com", "", "Jebel Ali", "Dubai", "", "", "30", "AE"]},
    "opening_stock": {"cols": ["sku", "qty", "batch_no", "expiry_date", "unit_cost", "warehouse"],
                      "required": ["sku", "qty"], "example": ["EN-001", "40", "OPEN-2026", "2027-06-30", "8.50", "WH-01"]},
}


def template(kind):
    s = _spec(kind)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(s["cols"])
    w.writerow(s["example"])
    return out.getvalue()


def _spec(kind):
    if kind not in SPEC:
        raise ApiError(404, "not_found", "Unknown import. Available: " + ", ".join(SPEC))
    return SPEC[kind]


def _parse(kind, text):
    s = _spec(kind)
    text = (text or "").lstrip("\ufeff")
    if not text.strip():
        raise ApiError(400, "empty_file", "The file is empty")
    sample = text[:2000]
    delim = ";" if sample.count(";") > sample.count(",") else ","
    rd = csv.DictReader(io.StringIO(text), delimiter=delim)
    if not rd.fieldnames:
        raise ApiError(400, "empty_file", "The file is empty")
    head = {(f or "").strip().lower().replace(" ", "_"): f for f in rd.fieldnames}
    missing = [c for c in s["required"] if c not in head]
    if missing:
        raise ApiError(400, "missing_columns", "Missing column(s): " + ", ".join(missing), columns=missing)
    out = []
    for i, r in enumerate(rd, start=2):
        if i - 1 > MAX_ROWS:
            raise ApiError(400, "too_many_rows", "At most %d rows per file" % MAX_ROWS)
        rec = {c: (r.get(head[c]) or "").strip() for c in s["cols"] if c in head}
        if any(rec.values()):
            out.append((i, rec))
    if not out:
        raise ApiError(400, "empty_file", "No data rows found")
    return out


def _check(conn, kind, recs):
    seen, res = set(), []
    if kind == "opening_stock":
        skus = {r["sku"].lower(): r["id"] for r in rows(conn.execute("SELECT id, sku FROM products"))}
        whs = {r["code"].lower(): r["id"] for r in rows(conn.execute("SELECT id, code FROM warehouses"))}
    for line, d in recs:
        err = []
        if kind == "customers":
            if not d.get("name"):
                err.append("name_required")
            em = d.get("email", "").lower()
            if not EMAIL.match(em):
                err.append("invalid_email")
            elif em in seen:
                err.append("duplicate_in_file")
            elif conn.execute("SELECT 1 FROM accounts WHERE lower(email)=?", (em,)).fetchone():
                err.append("email_exists")
            seen.add(em)
        elif kind == "suppliers":
            nm = d.get("name", "").lower()
            if not nm:
                err.append("name_required")
            elif nm in seen:
                err.append("duplicate_in_file")
            elif conn.execute("SELECT 1 FROM suppliers WHERE lower(name)=?", (nm,)).fetchone():
                err.append("supplier_exists")
            seen.add(nm)
            if d.get("email") and not EMAIL.match(d["email"]):
                err.append("invalid_email")
            if d.get("payment_terms_days"):
                try:
                    if not 0 <= int(d["payment_terms_days"]) <= 365:
                        raise ValueError
                except ValueError:
                    err.append("invalid_number")
        else:
            pid = skus.get(d.get("sku", "").lower())
            if not pid:
                err.append("unknown_sku")
            d["_pid"] = pid
            try:
                if int(d.get("qty", "")) <= 0:
                    raise ValueError
            except ValueError:
                err.append("invalid_qty")
            if d.get("unit_cost"):
                try:
                    if float(d["unit_cost"]) < 0:
                        raise ValueError
                except ValueError:
                    err.append("invalid_cost")
            if d.get("expiry_date"):
                try:
                    if inventory.parse_date(d["expiry_date"]) < today():
                        err.append("expired_batch")
                except ApiError:
                    err.append("invalid_date")
            if d.get("warehouse"):
                d["_wid"] = whs.get(d["warehouse"].lower())
                if not d["_wid"]:
                    err.append("unknown_warehouse")
        res.append({"line": line, "data": {k: v for k, v in d.items() if not k.startswith("_")}, "errors": err, "_d": d})
    return res


def preview(conn, kind, text):
    res = _check(conn, kind, _parse(kind, text))
    bad = sum(1 for r in res if r["errors"])
    return {"kind": kind, "columns": SPEC[kind]["cols"], "rows": [{k: v for k, v in r.items() if k != "_d"} for r in res[:300]], "total": len(res), "errors": bad, "ok": len(res) - bad,
            "truncated": len(res) > 300}


def apply(conn, actor, kind, text):
    res = _check(conn, kind, _parse(kind, text))
    if any(r["errors"] for r in res):
        raise ApiError(409, "import_has_errors", "Fix the rows with errors first", errors=sum(1 for r in res if r["errors"]))
    done = 0
    try:
        if kind == "customers":
            for r in res:
                d = dict(r["_d"], role="customer", password="")
                accounts.create_account(conn, actor, d)          # random password the owner never sees; they use "Forgot password"
                done += 1
        elif kind == "suppliers":
            for r in res:
                d = dict(r["_d"])
                d["payment_terms_days"] = int(d["payment_terms_days"]) if d.get("payment_terms_days") else 30
                purchasing.save_supplier(conn, actor, d)
                done += 1
        else:
            by_wh = {}
            for r in res:
                d = r["_d"]
                by_wh.setdefault(d.get("_wid") or warehouses.default_id(conn), []).append({
                    "product_id": d["_pid"], "qty": int(d["qty"]), "batch_no": d.get("batch_no") or "OPENING", "expiry_date": d.get("expiry_date") or None,
                    "unit_cost_p": int(round(float(d["unit_cost"]) * 100)) if d.get("unit_cost") else None})
            for wid, lines in by_wh.items():
                inventory.receive_stock(conn, actor, lines, "Opening stock import", "Opening stock import", wid)
                done += len(lines)
    except ApiError as e:
        raise ApiError(e.status, e.code, "%s (after %d rows were imported; run the preview again for the rest)" % (e.message, done), imported=done)
    log_event(conn, actor["id"], "import." + kind, "import", 0, rows=done)
    return {"imported": done}
