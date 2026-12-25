"""API keys, read-only reporting datasets (BI), sensor ingest, accounting-package exports and the data-quality report.
Keys are random 256-bit tokens; only their SHA-256 is stored."""
import csv
import hashlib
import io
import secrets
import re
from html import escape as esc

import quality
from db import ApiError, get_setting, log_event, now_iso, one, rows, today, tx

SCOPES = ("bi", "ingest")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ---------------------------------------------------------------- keys
def _hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


def key_list(conn):
    return rows(conn.execute("SELECT id,name,prefix,scopes,created_at,last_used_at,revoked_at FROM api_keys ORDER BY revoked_at IS NOT NULL, id DESC"))


def key_create(conn, actor, name, scopes):
    name = (name or "").strip()
    if len(name) < 2:
        raise ApiError(400, "invalid_name", "Give the key a name")
    scopes = [s for s in (scopes or []) if s in SCOPES]
    if not scopes:
        raise ApiError(400, "invalid_scope", "Pick at least one permission")
    key = "tpk_" + secrets.token_urlsafe(32)
    with tx(conn):
        kid = conn.execute("INSERT INTO api_keys(name,prefix,key_hash,scopes,created_by_id,created_at) VALUES(?,?,?,?,?,?)",
                           (name[:60], key[:8], _hash(key), ",".join(sorted(set(scopes))), actor["id"], now_iso())).lastrowid
        log_event(conn, actor["id"], "apikey.create", "api_key", kid, name=name[:60], scopes=",".join(scopes))
    return {"id": kid, "key": key, "name": name[:60], "scopes": sorted(set(scopes))}


def key_revoke(conn, actor, kid):
    with tx(conn):
        if not conn.execute("UPDATE api_keys SET revoked_at=? WHERE id=? AND revoked_at IS NULL", (now_iso(), kid)).rowcount:
            raise ApiError(404, "key_not_found", "Key not found or already revoked")
        log_event(conn, actor["id"], "apikey.revoke", "api_key", kid)
    return {"ok": True}


def authenticate(conn, header, scope):
    """Checks 'Authorization: Bearer tpk_...' and that the key carries the scope. Returns the key row."""
    if not header or not header.startswith("Bearer "):
        raise ApiError(401, "unauthenticated", "Send an API key as a Bearer token")
    r = one(conn.execute("SELECT * FROM api_keys WHERE key_hash=?", (_hash(header[7:].strip()),)))
    if not r or r["revoked_at"]:
        raise ApiError(401, "unauthenticated", "Invalid or revoked API key")
    if scope not in r["scopes"].split(","):
        raise ApiError(403, "forbidden", "This key cannot do this")
    if not r["last_used_at"] or r["last_used_at"][:16] != now_iso()[:16]:          # at most one write a minute
        conn.execute("UPDATE api_keys SET last_used_at=? WHERE id=?", (now_iso(), r["id"]))
    return r


# ---------------------------------------------------------------- datasets
def _since(v):
    if v in (None, ""):
        return "0000-01-01"
    if not _DATE.match(str(v)):
        raise ApiError(400, "invalid_date", "Date must be YYYY-MM-DD")
    return v


def _limit(v):
    try:
        return max(1, min(int(v or 20000), 50000))
    except ValueError:
        raise ApiError(400, "invalid_amount", "Invalid limit")


def _gbp(p):
    return round((p or 0) / 100.0, 2)


DATASETS = ("sales_lines", "invoices", "payments", "inventory", "customers", "bills")


def dataset(conn, name, since=None, limit=None):
    """Flat rows with money in pounds, ready for Power BI / Excel."""
    s, n = _since(since), _limit(limit)
    if name == "sales_lines":
        data = rows(conn.execute(
            """SELECT i.code AS invoice, i.issue_date, i.status, a.code AS customer_code, COALESCE(a.business_name,a.name) AS customer, a.city, p.sku, p.name AS product,
                      c.name_en AS category, ii.qty, ii.unit_price_p, ii.disc_p AS discount_p, ii.line_net_p, ii.line_vat_p
               FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id JOIN accounts a ON a.id=i.customer_account_id
               JOIN products p ON p.id=ii.product_id LEFT JOIN categories c ON c.id=p.category_id
               WHERE i.status<>'void' AND i.status<>'draft' AND i.issue_date>=? ORDER BY i.issue_date, i.id, ii.id LIMIT ?""", (s, n)))
    elif name == "invoices":
        data = rows(conn.execute(
            """SELECT i.code AS invoice, i.issue_date, i.due_date, i.status, a.code AS customer_code, COALESCE(a.business_name,a.name) AS customer,
                      i.subtotal_p, i.vat_p, i.total_p, i.paid_p FROM invoices i JOIN accounts a ON a.id=i.customer_account_id
               WHERE i.status<>'draft' AND i.issue_date>=? ORDER BY i.issue_date, i.id LIMIT ?""", (s, n)))
    elif name == "payments":
        data = rows(conn.execute(
            """SELECT substr(p.received_at,1,10) AS received, i.code AS invoice, COALESCE(a.business_name,a.name) AS customer, p.method, p.amount_p, p.reference
               FROM payments p JOIN invoices i ON i.id=p.invoice_id JOIN accounts a ON a.id=i.customer_account_id
               WHERE substr(p.received_at,1,10)>=? ORDER BY p.received_at LIMIT ?""", (s, n)))
    elif name == "inventory":
        data = rows(conn.execute(
            """SELECT p.sku, p.name AS product, c.name_en AS category, b.on_hand, b.reserved, p.base_price_p, p.cost_p, p.active
               FROM products p JOIN inventory_balances b ON b.product_id=p.id LEFT JOIN categories c ON c.id=p.category_id ORDER BY p.sku LIMIT ?""", (n,)))
    elif name == "customers":
        data = rows(conn.execute(
            """SELECT a.code, COALESCE(a.business_name,a.name) AS customer, a.city, a.postcode, a.status, substr(a.created_at,1,10) AS created,
                      (SELECT COALESCE(SUM(MAX(total_p-credited_p-paid_p,0)),0) FROM invoices WHERE customer_account_id=a.id AND status IN ('issued','partially_paid','overdue')) AS outstanding_p
               FROM accounts a WHERE a.role='customer' AND a.email NOT LIKE 'walkin@%' ORDER BY a.code LIMIT ?""", (n,)))
    elif name == "bills":
        data = rows(conn.execute(
            """SELECT b.code, s.name AS supplier, b.supplier_invoice_no, b.bill_date, b.due_date, b.status, b.net_p, b.vat_p, b.total_p, b.paid_p
               FROM supplier_bills b JOIN suppliers s ON s.id=b.supplier_id WHERE b.bill_date>=? ORDER BY b.bill_date, b.id LIMIT ?""", (s, n)))
    else:
        raise ApiError(404, "not_found", "Unknown dataset. Available: " + ", ".join(DATASETS))
    for r in data:
        for k in [k for k in r if k.endswith("_p")]:
            r[k[:-2]] = _gbp(r.pop(k))
    return data


def to_csv(data):
    out = io.StringIO()
    if data:
        w = csv.DictWriter(out, fieldnames=list(data[0].keys()))
        w.writeheader()
        w.writerows(data)
    return out.getvalue()


# ---------------------------------------------------------------- sensor ingest
def ingest_temperature(conn, readings):
    if not isinstance(readings, list) or not 1 <= len(readings) <= 100:
        raise ApiError(400, "invalid_readings", "Send 1 to 100 readings")
    zones = {z["name"].lower(): z["id"] for z in quality.zones_list(conn)}
    done, errors = [], []
    for i, r in enumerate(readings):
        zid = r.get("zone_id") or zones.get(str(r.get("zone", "")).lower())
        try:
            if not zid:
                raise ApiError(404, "zone_not_found", "Zone not found")
            done.append(quality.log_temp(conn, None, int(zid), r.get("temp_c"), r.get("note"), "sensor"))
        except (ApiError, ValueError, TypeError) as e:
            errors.append({"index": i, "error": getattr(e, "code", "invalid")})
    return {"stored": len(done), "alerts": sum(1 for d in done if not d["in_range"]), "errors": errors}


# ---------------------------------------------------------------- accounting packages
def _invoice_rows(conn, frm, to):
    f, t = _since(frm), (to or "9999-12-31")
    return rows(conn.execute(
        """SELECT i.id, i.code, i.issue_date, i.due_date, COALESCE(a.business_name,a.name) AS customer, a.email, a.address, a.city, a.postcode
           FROM invoices i JOIN accounts a ON a.id=i.customer_account_id WHERE i.status NOT IN ('draft','void') AND i.issue_date BETWEEN ? AND ? ORDER BY i.issue_date, i.id""", (f, t)))


def _lines(conn, iid):
    """Goods lines followed by delivery / other charges (as one-unit lines), so every export adds up to the invoice subtotal."""
    return rows(conn.execute("SELECT description, qty, unit_price_p, vat_rate, line_net_p, line_vat_p, disc_p FROM invoice_items WHERE invoice_id=? ORDER BY id", (iid,))) + \
        rows(conn.execute("SELECT description, 1 AS qty, net_p AS unit_price_p, vat_rate, net_p AS line_net_p, vat_p AS line_vat_p, 0 AS disc_p FROM invoice_charges WHERE invoice_id=? ORDER BY id", (iid,)))


def _flat(ln):
    """quantity x unit price must equal the line net in the accounting packages: a discounted line is sent as one unit at its net value."""
    if not ln["disc_p"]:
        return ln
    return dict(ln, description="%s (%d x %.2f less %.2f discount)" % (ln["description"], ln["qty"], ln["unit_price_p"] / 100, ln["disc_p"] / 100), qty=1, unit_price_p=ln["line_net_p"])


def _csv(header, data):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(header)
    w.writerows(data)
    return out.getvalue()


def xero_sales_csv(conn, frm=None, to=None, account="200"):
    data = []
    for inv in _invoice_rows(conn, frm, to):
        for ln in map(_flat, _lines(conn, inv["id"])):
            tax = "20% (VAT on Income)" if ln["vat_rate"] == 20 else ("5% (VAT on Income)" if ln["vat_rate"] == 5 else "No VAT")
            data.append([inv["customer"], inv["email"], inv["code"], inv["issue_date"], inv["due_date"], ln["description"], ln["qty"], "%.2f" % (ln["unit_price_p"] / 100), account, tax])
    return _csv(["*ContactName", "EmailAddress", "*InvoiceNumber", "*InvoiceDate", "*DueDate", "Description", "*Quantity", "*UnitAmount", "*AccountCode", "*TaxType"], data)


def xero_bills_csv(conn, frm=None, to=None, account="300"):
    f, t = _since(frm), (to or "9999-12-31")
    data = []
    for b in rows(conn.execute("""SELECT b.*, s.name AS supplier FROM supplier_bills b JOIN suppliers s ON s.id=b.supplier_id WHERE b.status<>'void' AND b.bill_date BETWEEN ? AND ? ORDER BY b.bill_date""", (f, t))):
        data.append([b["supplier"], b["supplier_invoice_no"] or b["code"], b["bill_date"], b["due_date"], "Goods for resale (%s)" % b["code"], 1, "%.2f" % (b["net_p"] / 100), account,
                     "20% (VAT on Expenses)" if b["vat_p"] else "No VAT"])
    return _csv(["*ContactName", "*InvoiceNumber", "*InvoiceDate", "*DueDate", "Description", "*Quantity", "*UnitAmount", "*AccountCode", "*TaxType"], data)


def quickbooks_sales_csv(conn, frm=None, to=None):
    data = []
    for inv in _invoice_rows(conn, frm, to):
        for ln in map(_flat, _lines(conn, inv["id"])):
            data.append([inv["code"], inv["customer"], inv["issue_date"], inv["due_date"], ln["description"], ln["description"], ln["qty"], "%.2f" % (ln["unit_price_p"] / 100),
                         "%.2f" % (ln["line_net_p"] / 100), "20.0% S" if ln["vat_rate"] == 20 else "Zero Rated" if not ln["vat_rate"] else "%d%% S" % ln["vat_rate"], "%.2f" % (ln["line_vat_p"] / 100), "GBP"])
    return _csv(["InvoiceNo", "Customer", "InvoiceDate", "DueDate", "Item(Product/Service)", "ItemDescription", "ItemQuantity", "ItemRate", "ItemAmount", "ItemTaxCode", "ItemTaxAmount", "Currency"], data)


def ubl_invoice(conn, iid):
    """UBL 2.1 invoice (Peppol BIS Billing 3.0 layout). A file for your accountant or access point; nothing is sent anywhere."""
    inv = one(conn.execute("""SELECT i.*, COALESCE(a.business_name,a.name) AS customer, a.address, a.city, a.postcode FROM invoices i JOIN accounts a ON a.id=i.customer_account_id WHERE i.id=?""", (iid,)))
    if not inv or inv["status"] in ("draft", "void"):
        raise ApiError(404, "invoice_not_found", "Invoice not found")
    st = {k: get_setting(conn, k, "") for k in ("company_name", "company_address", "company_vat_no")}
    lines = _lines(conn, iid)
    rate_groups = {}
    for ln in lines:
        g = rate_groups.setdefault(ln["vat_rate"], [0, 0])
        g[0] += ln["line_net_p"]
        g[1] += ln["line_vat_p"]
    m = lambda p: "%.2f" % (p / 100)
    x = ['<?xml version="1.0" encoding="UTF-8"?>',
         '<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">',
         '<cbc:CustomizationID>urn:cen.eu:en16931:2017#compliant#urn:fdc:peppol.eu:2017:poacc:billing:3.0</cbc:CustomizationID>',
         '<cbc:ProfileID>urn:fdc:peppol.eu:2017:poacc:billing:01:1.0</cbc:ProfileID>',
         "<cbc:ID>%s</cbc:ID><cbc:IssueDate>%s</cbc:IssueDate><cbc:DueDate>%s</cbc:DueDate><cbc:InvoiceTypeCode>380</cbc:InvoiceTypeCode>" % (esc(inv["code"]), inv["issue_date"], inv["due_date"]),
         "<cbc:DocumentCurrencyCode>GBP</cbc:DocumentCurrencyCode>",
         "<cac:AccountingSupplierParty><cac:Party><cac:PartyName><cbc:Name>%s</cbc:Name></cac:PartyName><cac:PostalAddress><cbc:StreetName>%s</cbc:StreetName><cac:Country><cbc:IdentificationCode>GB</cbc:IdentificationCode></cac:Country></cac:PostalAddress>%s<cac:PartyLegalEntity><cbc:RegistrationName>%s</cbc:RegistrationName></cac:PartyLegalEntity></cac:Party></cac:AccountingSupplierParty>"
         % (esc(st["company_name"]), esc(st["company_address"]), ("<cac:PartyTaxScheme><cbc:CompanyID>%s</cbc:CompanyID><cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:PartyTaxScheme>" % esc(st["company_vat_no"])) if st["company_vat_no"] else "", esc(st["company_name"])),
         "<cac:AccountingCustomerParty><cac:Party><cac:PartyName><cbc:Name>%s</cbc:Name></cac:PartyName><cac:PostalAddress><cbc:StreetName>%s</cbc:StreetName><cbc:CityName>%s</cbc:CityName><cbc:PostalZone>%s</cbc:PostalZone><cac:Country><cbc:IdentificationCode>GB</cbc:IdentificationCode></cac:Country></cac:PostalAddress><cac:PartyLegalEntity><cbc:RegistrationName>%s</cbc:RegistrationName></cac:PartyLegalEntity></cac:Party></cac:AccountingCustomerParty>"
         % (esc(inv["customer"]), esc(inv["address"] or ""), esc(inv["city"] or ""), esc(inv["postcode"] or ""), esc(inv["customer"])),
         '<cac:TaxTotal><cbc:TaxAmount currencyID="GBP">%s</cbc:TaxAmount>' % m(inv["vat_p"])]
    for rate, (net, vat) in sorted(rate_groups.items()):
        x.append('<cac:TaxSubtotal><cbc:TaxableAmount currencyID="GBP">%s</cbc:TaxableAmount><cbc:TaxAmount currencyID="GBP">%s</cbc:TaxAmount><cac:TaxCategory><cbc:ID>%s</cbc:ID><cbc:Percent>%d</cbc:Percent><cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:TaxCategory></cac:TaxSubtotal>'
                 % (m(net), m(vat), "S" if rate else "Z", rate))
    x.append("</cac:TaxTotal>")
    x.append('<cac:LegalMonetaryTotal><cbc:LineExtensionAmount currencyID="GBP">%s</cbc:LineExtensionAmount><cbc:TaxExclusiveAmount currencyID="GBP">%s</cbc:TaxExclusiveAmount><cbc:TaxInclusiveAmount currencyID="GBP">%s</cbc:TaxInclusiveAmount><cbc:PayableAmount currencyID="GBP">%s</cbc:PayableAmount></cac:LegalMonetaryTotal>'
             % (m(inv["subtotal_p"]), m(inv["subtotal_p"]), m(inv["total_p"]), m(inv["total_p"])))
    for n, ln in enumerate(lines, 1):
        x.append('<cac:InvoiceLine><cbc:ID>%d</cbc:ID><cbc:InvoicedQuantity unitCode="C62">%d</cbc:InvoicedQuantity><cbc:LineExtensionAmount currencyID="GBP">%s</cbc:LineExtensionAmount>%s<cac:Item><cbc:Name>%s</cbc:Name><cac:ClassifiedTaxCategory><cbc:ID>%s</cbc:ID><cbc:Percent>%d</cbc:Percent><cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:ClassifiedTaxCategory></cac:Item><cac:Price><cbc:PriceAmount currencyID="GBP">%s</cbc:PriceAmount></cac:Price></cac:InvoiceLine>'
                 % (n, ln["qty"], m(ln["line_net_p"]),
                    '<cac:AllowanceCharge><cbc:ChargeIndicator>false</cbc:ChargeIndicator><cbc:AllowanceChargeReason>Discount</cbc:AllowanceChargeReason><cbc:Amount currencyID="GBP">%s</cbc:Amount></cac:AllowanceCharge>' % m(ln["disc_p"]) if ln["disc_p"] else "",
                    esc(ln["description"]), "S" if ln["vat_rate"] else "Z", ln["vat_rate"], m(ln["unit_price_p"])))
    x.append("</Invoice>")
    return "".join(x), inv["code"]


# ---------------------------------------------------------------- data quality
def data_quality(conn):
    """Things that quietly break pricing, stock or collections. Each check lists up to 10 examples."""
    def check(key, severity, sql, args=()):
        r = rows(conn.execute(sql, args))
        return {"key": key, "severity": severity, "count": len(r), "examples": r[:10]}
    t = today()
    checks = [
        check("price_unconfirmed", "warn", "SELECT sku, name FROM products WHERE active=1 AND price_confirmed=0 ORDER BY sku"),
        check("no_barcode", "info", "SELECT sku, name FROM products WHERE active=1 AND root_id IS NULL AND (barcode IS NULL OR barcode='') ORDER BY sku"),
        check("no_image", "info", "SELECT sku, name FROM products WHERE active=1 AND root_id IS NULL AND (image IS NULL OR image='') ORDER BY sku"),
        check("no_cost", "warn", "SELECT sku, name FROM products WHERE active=1 AND (cost_p IS NULL OR cost_p=0) ORDER BY sku"),
        check("below_cost", "bad", "SELECT sku, name, base_price_p, cost_p FROM products WHERE active=1 AND cost_p>0 AND base_price_p<cost_p ORDER BY sku"),
        check("no_carton_units", "info", "SELECT sku, name FROM products WHERE active=1 AND root_id IS NULL AND units_per_carton IS NULL ORDER BY sku"),
        check("expired_in_stock", "bad", "SELECT p.sku, p.name, sb.batch_no, sb.expiry_date, sb.qty_remaining FROM stock_batches sb JOIN products p ON p.id=sb.product_id WHERE sb.qty_remaining>0 AND sb.expiry_date<?", (t,)),
        check("batches_vs_balance", "warn", """SELECT p.sku, p.name, b.on_hand, (SELECT COALESCE(SUM(qty_remaining),0) FROM stock_batches WHERE product_id=p.id) AS batches
                                              FROM inventory_balances b JOIN products p ON p.id=b.product_id WHERE (SELECT COUNT(*) FROM stock_batches WHERE product_id=p.id)>0
                                              AND b.on_hand<>(SELECT COALESCE(SUM(qty_remaining),0) FROM stock_batches WHERE product_id=p.id)"""),
        check("customer_no_contact", "warn", "SELECT code, COALESCE(business_name,name) AS customer FROM accounts WHERE role='customer' AND status='active' AND email NOT LIKE 'walkin@%' AND (phone IS NULL OR phone='') AND (postcode IS NULL OR postcode='')"),
        check("duplicate_customers", "warn", """SELECT COALESCE(business_name,name) AS customer, COUNT(*) AS n FROM accounts WHERE role='customer' AND email NOT LIKE 'walkin@%'
                                                GROUP BY lower(trim(COALESCE(business_name,name))) HAVING n>1"""),
        check("supplier_no_contact", "info", "SELECT code, name FROM suppliers WHERE active=1 AND (email IS NULL OR email='') AND (phone IS NULL OR phone='')"),
        check("overdue_status_stale", "warn", "SELECT code, due_date, status FROM invoices WHERE status IN ('issued','partially_paid') AND due_date<? ORDER BY due_date", (t,)),
        check("invoice_paid_mismatch", "bad", """SELECT i.code, i.paid_p, (SELECT COALESCE(SUM(amount_p),0) FROM payments WHERE invoice_id=i.id) AS payments FROM invoices i
                                                 WHERE i.paid_p<>(SELECT COALESCE(SUM(amount_p),0) FROM payments WHERE invoice_id=i.id)"""),
        check("unbalanced_journal", "bad", """SELECT e.id, e.entry_date, SUM(l.debit_p) AS debit, SUM(l.credit_p) AS credit FROM journal_entries e JOIN journal_lines l ON l.entry_id=e.id
                                              GROUP BY e.id HAVING SUM(l.debit_p)<>SUM(l.credit_p)"""),
    ]
    sev = {"bad": 0, "warn": 1, "info": 2}
    checks.sort(key=lambda c: (c["count"] == 0, sev[c["severity"]]))
    return {"checks": checks, "problems": sum(1 for c in checks if c["count"] and c["severity"] != "info"), "notes": sum(1 for c in checks if c["count"] and c["severity"] == "info"),
            "checked_at": now_iso()}
