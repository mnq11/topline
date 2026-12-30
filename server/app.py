"""Topline Wholesale – local development server (Python standard library only).

    python server/app.py            -> http://localhost:8080

REST API under /api/v1, static web app from ./web, SQLite file in ./data/topline.db.
"""
import json
import mimetypes
mimetypes.add_type('image/webp', '.webp')
mimetypes.add_type('font/woff2', '.woff2')
import os
import re
import sys
import time
import traceback
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import accounting  # noqa: E402
import accounts  # noqa: E402
import auth  # noqa: E402
import barcodes  # noqa: E402
import backup  # noqa: E402
import billing  # noqa: E402
import catalog  # noqa: E402
import containers  # noqa: E402
import cron  # noqa: E402
import db  # noqa: E402
import deliveries  # noqa: E402
import expenses  # noqa: E402
import exports  # noqa: E402
import fleet  # noqa: E402
import fx  # noqa: E402
import inventory  # noqa: E402
import maintenance  # noqa: E402
import orders  # noqa: E402
import outbox  # noqa: E402
import crm  # noqa: E402
import hr  # noqa: E402
import pos  # noqa: E402
import support  # noqa: E402
import cashflow  # noqa: E402
import whatsapp_in  # noqa: E402
import wa_agent  # noqa: E402
import offers  # noqa: E402
import order_requests  # noqa: E402
import profits  # noqa: E402
import covers  # noqa: E402
import catalogue_html  # noqa: E402
import dist_docs  # noqa: E402
import integrations  # noqa: E402
import importer  # noqa: E402
import production  # noqa: E402
import perms  # noqa: E402
import purchasing  # noqa: E402
import receivables  # noqa: E402
import warehouses  # noqa: E402
import pricing  # noqa: E402
import reports  # noqa: E402
import seed  # noqa: E402
import quality  # noqa: E402
import system  # noqa: E402
import warehouse_ops  # noqa: E402
from db import ApiError, one, rows, tx  # noqa: E402

WEB = os.path.join(db.ROOT, "web")
PRODUCTION = os.environ.get("TOPLINE_PRODUCTION") == "1"
DEV = (not PRODUCTION) and os.environ.get("TOPLINE_DEV", "1") != "0"
# One-click demo logins (login-screen role buttons): only outside production, and only for local dev or a deliberate demo deployment.
DEMO_LOGIN = (not PRODUCTION) and (DEV or os.environ.get("TOPLINE_DEMO") == "1")
DEMO_ACCOUNTS = {"admin": "admin@topline.test", "distributor": "dist1@topline.test", "customer": "cust1@topline.test",
                 "warehouse": "wh1@topline.test", "accountant": "acc1@topline.test", "driver": "drv1@topline.test"}
TRUST_PROXY = os.environ.get("TOPLINE_TRUST_PROXY") == "1"      # only behind a reverse proxy that sets X-Forwarded-*
RATE_PER_MIN = int(os.environ.get("TOPLINE_RATE_PER_MIN", "600"))
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self'; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'")
_HITS = {}                                                          # ip -> [timestamps] (per-process, enough for one node)
START_TIME = time.time()
API = "/api/v1"
ROUTES = []
PUBLIC_SETTINGS = ("currency", "reservation_hold_days", "expiry_warning_hours", "invoice_terms_days", "vat_registered",
                   "company_name", "company_address", "company_phone", "company_vat_no", "expiry_alert_days", "min_margin_pct", "show_expiry_customers")


class Raw:
    def __init__(self, body, ctype="text/html; charset=utf-8", status=200, headers=None):
        self.body = body.encode("utf8") if isinstance(body, str) else body
        self.ctype, self.status, self.headers = ctype, status, headers or {}


class Ctx:
    def __init__(self, conn, account, params, query, body, headers, ip):
        self.conn, self.account, self.params, self.query, self.body, self.headers, self.ip = (
            conn, account, params, query, body, headers, ip)
        self.raw = b""

    def q(self, key, default=None):
        v = self.query.get(key)
        return v[0] if v else default

    def int_param(self, key):
        try:
            n = int(self.params[key])
        except (KeyError, ValueError):
            raise ApiError(400, "invalid_id", "Invalid id")
        if not 0 <= n < 2 ** 62:                       # beyond SQLite's integer range: cannot exist
            raise ApiError(404, "not_found", "No such record")
        return n

    @property
    def idem(self):
        return self.headers.get("Idempotency-Key")


def route(method, pattern, roles=None, public=False):
    rx = re.compile("^" + re.sub(r"<(\w+)>", r"(?P<\1>[^/]+)", API + pattern) + "$")

    def deco(fn):
        ROUTES.append((method, rx, roles, public, fn))
        return fn
    return deco


# ============================ auth / session ============================
def _cookie(value, max_age):
    return "sid=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d%s" % (value, max_age, "; Secure" if PRODUCTION else "")


@route("GET", "/auth/config", public=True)
def r_config(c):
    out = {"dev": DEV, "production": PRODUCTION}
    if DEMO_LOGIN:
        out["demo"] = True
    return out


@route("POST", "/auth/demo-login", public=True)
def r_demo_login(c):
    """Sign in as a seeded demo account by role, without typing a password. Exists only when DEMO_LOGIN is on."""
    if not DEMO_LOGIN:
        raise ApiError(404, "not_found", "Not found")
    role = c.body.get("role")
    email = DEMO_ACCOUNTS.get(role) if isinstance(role, str) else None
    if not email:
        raise ApiError(400, "invalid_role", "Unknown demo role")
    token, acc = auth.demo_login(c.conn, email)
    return Raw(json.dumps({"account": accounts.public(acc), "settings": _settings(c.conn)}), "application/json", 200,
               {"Set-Cookie": _cookie(token, auth.SESSION_DAYS * 86400)})


SHOWCASE = ("EN-001", "SD-001", "GH-001", "TE-001", "OL-001", "BI-001", "RC-001", "SC-001")


@route("GET", "/public/landing", public=True)
def r_landing(c):
    """Everything the public front page shows. No prices, stock or customer data: only what a brochure would say."""
    cats = []
    for cat in rows(c.conn.execute(
            """SELECT c.id, c.slug, c.group_slug, c.name_en, c.name_ar, COUNT(p.id) AS n
               FROM categories c JOIN products p ON p.category_id=c.id AND p.active=1 AND p.root_id IS NULL
               GROUP BY c.id ORDER BY c.sort""")):
        items = rows(c.conn.execute(
            "SELECT sku, name, name_ar, pack_desc, image FROM products WHERE category_id=? AND active=1 AND root_id IS NULL AND image IS NOT NULL ORDER BY sort, name LIMIT 8", (cat["id"],)))
        if items:
            cat.pop("id")
            cat["lead"] = items[0]
            cat["items"] = items
            cats.append(cat)
    marks = ",".join("?" * len(SHOWCASE))
    show = rows(c.conn.execute(
        "SELECT p.sku, p.name, p.name_ar, p.image, c.name_en AS category_en, c.name_ar AS category_ar FROM products p JOIN categories c ON c.id=p.category_id "
        "WHERE p.active=1 AND p.image IS NOT NULL AND p.sku IN (%s)" % marks, SHOWCASE))
    show.sort(key=lambda r: SHOWCASE.index(r["sku"]))
    st = _settings(c.conn)
    return {"company": {"name": st.get("company_name"), "address": st.get("company_address"), "phone": st.get("company_phone"), "vat_no": st.get("company_vat_no")},
            "stats": {"products": sum(x["n"] for x in cats), "categories": len(cats)},
            "categories": cats, "showcase": show}


@route("POST", "/auth/login", public=True)
def r_login(c):
    token, acc = auth.login(c.conn, c.body.get("email"), c.body.get("password"), c.ip)
    return Raw(json.dumps({"account": accounts.public(acc), "settings": _settings(c.conn)}), "application/json", 200,
               {"Set-Cookie": _cookie(token, auth.SESSION_DAYS * 86400)})


@route("POST", "/auth/forgot", public=True)
def r_forgot(c):
    return accounts.forgot_password(c.conn, c.body.get("email"), c.ip)


@route("POST", "/auth/reset", public=True)
def r_reset(c):
    return accounts.reset_password(c.conn, c.body.get("token"), c.body.get("new_password"))


@route("POST", "/auth/logout")
def r_logout(c):
    cookie = SimpleCookie(c.headers.get("Cookie", ""))
    if "sid" in cookie:
        auth.logout(c.conn, cookie["sid"].value)
    return Raw("{}", "application/json", 200, {"Set-Cookie": _cookie("", 0)})


def _settings(conn):
    s = db.get_settings(conn)
    return {k: s.get(k) for k in PUBLIC_SETTINGS}


@route("GET", "/auth/me")
def r_me(c):
    unread = one(c.conn.execute("SELECT COUNT(*) n FROM notifications WHERE account_id=? AND read_at IS NULL",
                                (c.account["id"],)))["n"]
    return {"account": accounts.public(c.account), "settings": _settings(c.conn), "unread": unread, "dev": DEV}


@route("POST", "/auth/change-password")
def r_change_pw(c):
    accounts.change_password(c.conn, c.account, c.body.get("old_password"), c.body.get("new_password"))
    return {"ok": True}


@route("PATCH", "/auth/preferences")
def r_prefs(c):
    return accounts.set_preferences(c.conn, c.account, c.body)


@route("GET", "/admin/outbox", roles=["admin"])
def r_outbox(c):
    return dict(outbox.overview(c.conn), items=outbox.listing(c.conn, c.q("status"), c.q("channel")))


@route("POST", "/admin/outbox/dispatch", roles=["admin"])
def r_outbox_dispatch(c):
    return outbox.dispatch(c.conn)


@route("POST", "/admin/outbox/test", roles=["admin"])
def r_outbox_test(c):
    return outbox.send_test(c.conn, c.account, c.body.get("channel"))


@route("POST", "/admin/outbox/<id>/retry", roles=["admin"])
def r_outbox_retry(c):
    return outbox.retry(c.conn, c.int_param("id"))


@route("GET", "/admin/audit", roles=["admin"])
def r_audit(c):
    items = system.audit(c.conn, c.q("action"), c.q("entity"), c.q("actor_id"), c.q("q"), c.q("before"), c.q("limit", "100"))
    if c.q("format") == "csv":
        return _csv_raw(system.audit_csv(items), "audit-log.csv")
    return {"items": items}


@route("GET", "/admin/system", roles=["admin"])
def r_system(c):
    return system.overview(c.conn, PRODUCTION, DEV, TRUST_PROXY)


@route("POST", "/admin/backups", roles=["admin"])
def r_backup_now(c):
    name = backup.make()
    db.log_event(c.conn, c.account["id"], "backup.create", "backup", None, name=name)
    return {"name": name, "backups": backup.listing()}


@route("GET", "/settings")
def r_settings(c):
    return _settings(c.conn)


INVOICE_SETTINGS = {"inv_show_bank": 1, "inv_bank_name": 80, "inv_account_name": 80, "inv_sort_code": 8, "inv_account_no": 8, "inv_iban": 42, "inv_swift": 11,
                    "inv_terms": 1500, "inv_footer": 600, "inv_pay_method": 120}


def _invoice_setting(k, v):
    """Checked, tidy value for one invoice setting: a mistyped account number on every invoice is an expensive mistake."""
    if k == "inv_show_bank":
        return "0" if v in (False, None, 0, "0", "") else "1"
    v = str(v if v is not None else "").strip()[:INVOICE_SETTINGS[k]] if k not in ("inv_sort_code", "inv_account_no", "inv_iban", "inv_swift") else re.sub(r"[\s-]", "", str(v or "")).upper()
    if not v:
        return ""
    if k == "inv_sort_code":
        if not re.fullmatch(r"\d{6}", v):
            raise ApiError(400, "invalid_sort_code", "A UK sort code has 6 digits")
        return "-".join((v[:2], v[2:4], v[4:]))
    if k == "inv_account_no" and not re.fullmatch(r"\d{8}", v):
        raise ApiError(400, "invalid_account_no", "A UK account number has 8 digits")
    if k == "inv_iban":
        if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", v) or int("".join(str(int(ch, 36)) for ch in v[4:] + v[:4])) % 97 != 1:
            raise ApiError(400, "invalid_iban", "The IBAN is not valid")
        return " ".join(v[i:i + 4] for i in range(0, len(v), 4))
    if k == "inv_swift" and not re.fullmatch(r"[A-Z]{6}[A-Z0-9]{2}([A-Z0-9]{3})?", v):
        raise ApiError(400, "invalid_swift", "A SWIFT / BIC code has 8 or 11 characters")
    return v


@route("GET", "/admin/invoice-settings", roles=["admin"])
def r_invoice_settings(c):
    s = db.get_settings(c.conn)
    return {k: s.get(k, "") for k in INVOICE_SETTINGS}


@route("PUT", "/admin/invoice-settings", roles=["admin"])
def r_put_invoice_settings(c):
    vals = {k: _invoice_setting(k, v) for k, v in c.body.items() if k in INVOICE_SETTINGS}
    with tx(c.conn):
        before = db.get_settings(c.conn)
        for k, v in vals.items():
            c.conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
        db.log_event(c.conn, c.account["id"], "settings.invoice", changed=[k for k, v in vals.items() if before.get(k, "") != v])
    return r_invoice_settings(c)


@route("PUT", "/admin/settings", roles=["admin"])
def r_put_settings(c):
    allowed = {"reservation_hold_days": (1, 60), "expiry_warning_hours": (1, 240), "invoice_terms_days": (0, 365),
               "vat_registered": (0, 1), "show_expiry_customers": (0, 1), "expiry_alert_days": (1, 365), "min_margin_pct": (0, 90),
               "sla_urgent_hours": (1, 2160), "sla_high_hours": (1, 2160), "sla_normal_hours": (1, 2160), "sla_low_hours": (1, 2160), "warehouse_labour_rate_p": (0, 100000),
               "ticket_sla_urgent_hours": (1, 2160), "ticket_sla_high_hours": (1, 2160), "ticket_sla_normal_hours": (1, 2160), "ticket_sla_low_hours": (1, 2160), "quiet_customer_days": (7, 365)}
    with tx(c.conn):
        for k, v in c.body.items():
            if k in allowed:
                try:
                    n = int(v)
                except (TypeError, ValueError):
                    raise ApiError(400, "invalid_setting", "%s must be a number" % k)
                lo, hi = allowed[k]
                if not lo <= n <= hi:
                    raise ApiError(400, "invalid_setting", "%s must be between %d and %d" % (k, lo, hi))
                c.conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, str(n)))
            elif k in ("company_name", "company_address", "company_phone", "company_vat_no"):
                c.conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, str(v)))
        db.log_event(c.conn, c.account["id"], "settings.update")
    return _settings(c.conn)


# ============================ catalogue ============================
def _target_account(c, key="for_account_id"):
    """The account whose catalogue/prices we are looking at (admin: anyone, distributor: own customers)."""
    raw = c.q(key)
    if not raw:
        return c.account
    acc = c.conn.execute("SELECT * FROM accounts WHERE id=?", (raw,)).fetchone()
    if not acc or (acc["id"] != c.account["id"] and not accounts.can_manage(c.account, acc)):
        raise ApiError(404, "account_not_found", "Account not found")
    return acc


@route("GET", "/products")
def r_products(c):
    target = _target_account(c)
    show_stock = c.account["role"] in ("admin", "distributor", "warehouse")
    return catalog.list_products(c.conn, c.account, target, show_stock=show_stock)


@route("GET", "/categories")
def r_categories(c):
    return catalog.categories(c.conn)


@route("GET", "/catalogs/export")
def r_catalog_export(c):
    target = _target_account(c)
    fmt = c.q("format", "html")
    products = catalog.list_products(c.conn, c.account, target)
    if c.q("cats"):
        keep = set(c.q("cats").split(","))
        products = [p for p in products if p["category"] in keep]
    # dates in a printed catalogue: a customer gets them when the administrator allows it; staff choose, a distributor only within that rule
    allowed = db.get_setting(c.conn, "show_expiry_customers", "0") == "1"
    if c.account["role"] != "customer" and not (c.q("expiry") == "1" and (c.account["role"] == "admin" or allowed or target["id"] == c.account["id"])):
        for p in products:
            p.pop("expiry_date", None)
    if target["role"] == "customer":
        for p in products:
            if p.get("expiry_state") == "expired":
                p.pop("expiry_date", None)
    standard = None
    if c.q("standard") == "1" and target["role"] == "customer":          # the public standard price only; never a distributor's or another customer's price
        standard = {r[0]: r[1] for r in c.conn.execute("SELECT id, base_price_p FROM products")}
    if fmt == "json":
        return products
    if fmt == "csv":
        return Raw(exports.catalog_csv(products), "text/csv; charset=utf-8", 200,
                   {"Content-Disposition": "attachment; filename=topline-catalogue.csv"})
    return Raw(catalogue_html.catalog_html(products, catalog.categories(c.conn), db.get_settings(c.conn), accounts.public(target),
                                    4 if c.q("cols") == "4" else 3, c.q("breaks", "1") != "0", {x["slug"]: x for x in covers.listing(c.conn)} if c.q("dividers", "1") != "0" else None,
                                    standard))


@route("GET", "/catalogs/covers", roles=["admin"])
def r_covers(c):
    return {"items": covers.listing(c.conn)}


@route("PUT", "/catalogs/covers/<slug>", roles=["admin"])
def r_cover_save(c):
    return covers.save(c.conn, c.account, c.params["slug"], c.body)


@route("DELETE", "/catalogs/covers/<slug>", roles=["admin"])
def r_cover_reset(c):
    return covers.reset(c.conn, c.account, c.params["slug"])


@route("GET", "/catalogs/covers/<slug>/image", roles=["admin", "distributor", "customer"])
def r_cover_image(c):
    mime, data = covers.image(c.conn, c.params["slug"])
    return Raw(data, mime, 200, {"Cache-Control": "private, max-age=86400"})


@route("PATCH", "/products/<id>", roles=["admin", "distributor"])
def r_describe_product(c):
    return catalog.edit_description(c.conn, c.account, c.int_param("id"), c.body)


@route("GET", "/products/<id>/customer-prices", roles=["admin", "distributor"])
def r_customer_prices(c):
    return catalog.customer_prices(c.conn, c.account, c.int_param("id"), c.q("for") == "distributors")


@route("PUT", "/products/<id>/customer-prices", roles=["admin", "distributor"])
def r_put_customer_prices(c):
    return catalog.set_customer_prices(c.conn, c.account, c.int_param("id"), c.body.get("prices"), c.q("for") == "distributors")


@route("GET", "/admin/products", roles=["admin"])
def r_admin_products(c):
    return catalog.admin_products(c.conn)


def _product_barcodes(c, pid):
    """The barcodes typed on the product form; the shelf position stays with the store."""
    if "barcode" in c.body or "carton_barcode" in c.body:
        cur = dict(c.conn.execute("SELECT barcode, carton_barcode, pick_location FROM products WHERE id=?", (pid,)).fetchone())
        warehouse_ops.set_labels(c.conn, c.account, pid, dict(cur, **{k: c.body[k] for k in ("barcode", "carton_barcode") if k in c.body}))


@route("POST", "/admin/products", roles=["admin"])
def r_create_product(c):
    with tx(c.conn):
        pid = catalog.save_product(c.conn, c.body)
        _product_barcodes(c, pid)
        if "units" in c.body:
            catalog.save_units(c.conn, c.account, pid, c.body["units"])
        else:
            catalog.sync_units(c.conn, pid)
        db.log_event(c.conn, c.account["id"], "product.create", "product", pid)
    inventory.check_batches(c.conn)
    return ({"id": pid}, 201)


@route("PUT", "/admin/products/<id>", roles=["admin"])
def r_update_product(c):
    pid = c.int_param("id")
    with tx(c.conn):
        if not c.conn.execute("SELECT 1 FROM products WHERE id=?", (pid,)).fetchone():
            raise ApiError(404, "product_not_found", "Product not found")
        catalog.save_product(c.conn, c.body, pid)
        _product_barcodes(c, pid)
        if "units" in c.body:
            catalog.save_units(c.conn, c.account, pid, c.body["units"])
        else:
            catalog.sync_units(c.conn, pid)
        db.log_event(c.conn, c.account["id"], "product.update", "product", pid)
    inventory.check_batches(c.conn)
    return {"id": pid}


@route("GET", "/admin/products/<id>/price-rules", roles=["admin"])
def r_get_rules(c):
    return catalog.get_rules(c.conn, c.int_param("id"))


@route("PUT", "/admin/products/<id>/price-rules", roles=["admin"])
def r_put_rules(c):
    pid = c.int_param("id")
    with tx(c.conn):
        catalog.replace_rules(c.conn, pid, c.body.get("rules") or [])
        db.log_event(c.conn, c.account["id"], "product.price_rules", "product", pid, count=len(c.body.get("rules") or []))
    return catalog.get_rules(c.conn, pid)


# ============================ inventory ============================
@route("GET", "/inventory", roles=perms.STOCK_VIEW)
def r_inventory(c):
    return inventory.list_inventory(c.conn, c.q("warehouse_id"))


@route("POST", "/admin/inventory/receipts", roles=perms.WAREHOUSE)
def r_receipt(c):
    res = inventory.receive_stock(c.conn, c.account, c.body.get("items"), c.body.get("supplier_ref"), c.body.get("note"), c.body.get("warehouse_id"))
    inventory.check_batches(c.conn)
    return (res, 201)


@route("GET", "/admin/inventory/receipts", roles=perms.WAREHOUSE)
def r_receipts(c):
    return inventory.receipts(c.conn)


@route("POST", "/admin/inventory/adjust", roles=perms.WAREHOUSE)
def r_adjust(c):
    try:
        pid = int(c.body.get("product_id"))
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_id", "product_id is required")
    return inventory.adjust_stock(c.conn, c.account, pid, c.body.get("delta"), c.body.get("note"), c.body.get("batch_id"), c.body.get("warehouse_id"))


@route("PUT", "/admin/inventory/<id>/min-level", roles=perms.WAREHOUSE)
def r_min_level(c):
    with tx(c.conn):
        inventory.set_min_level(c.conn, c.account, c.int_param("id"), c.body.get("min_level"))
    return {"ok": True}


@route("GET", "/admin/inventory/<id>/movements", roles=perms.WAREHOUSE)
def r_movements(c):
    return inventory.movements(c.conn, c.int_param("id"))


@route("GET", "/admin/batches", roles=perms.WAREHOUSE)
def r_batches(c):
    return inventory.list_batches(c.conn, c.q("filter", "active"))


# ============================ price sheet (Excel / CSV) ============================
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@route("GET", "/admin/pricing/template", roles=["admin"])
def r_pricing_template(c):
    blank = c.q("blank", "1") == "1"
    name = "topline-price-template.xlsx" if blank else "topline-prices-current.xlsx"
    return Raw(pricing.build_template(c.conn, blank), XLSX, 200, {"Content-Disposition": "attachment; filename=" + name})


@route("POST", "/admin/pricing/preview", roles=["admin"])
def r_pricing_preview(c):
    return pricing.preview(c.conn, c.body.get("filename"), c.body.get("data"))


@route("POST", "/admin/pricing/import", roles=["admin"])
def r_pricing_import(c):
    return pricing.apply(c.conn, c.account, c.body.get("filename"), c.body.get("data"))


# ============================ warehouses ============================
@route("GET", "/warehouses", roles=perms.STOCK_VIEW)
def r_warehouses(c):
    warehouses.heal(c.conn)
    return warehouses.list_warehouses(c.conn)


@route("POST", "/admin/warehouses", roles=["admin"])
def r_wh_create(c):
    return (warehouses.save(c.conn, c.account, c.body), 201)


@route("PUT", "/admin/warehouses/<id>", roles=["admin"])
def r_wh_update(c):
    return warehouses.save(c.conn, c.account, c.body, c.int_param("id"))


@route("GET", "/warehouses/<id>/stock", roles=perms.WAREHOUSE)
def r_wh_stock(c):
    return warehouses.stock_of(c.conn, c.int_param("id"))


@route("GET", "/warehouses/transfers", roles=perms.WAREHOUSE)
def r_transfers(c):
    return warehouses.list_transfers(c.conn)


@route("GET", "/warehouses/transfers/<id>", roles=perms.WAREHOUSE)
def r_transfer_get(c):
    return warehouses.get_transfer(c.conn, c.int_param("id"))


@route("POST", "/warehouses/transfers", roles=perms.WAREHOUSE)
def r_transfer(c):
    return (warehouses.transfer(c.conn, c.account, c.body.get("from_id"), c.body.get("to_id"), c.body.get("items"), c.body.get("note")), 201)


# ============================ purchasing ============================
@route("GET", "/purchasing/summary", roles=perms.FINANCE)
def r_pu_summary(c):
    return purchasing.summary(c.conn)


@route("GET", "/purchasing/products", roles=perms.PURCHASE_VIEW)
def r_pu_products(c):
    return purchasing.product_picker(c.conn)


@route("GET", "/purchasing/suppliers", roles=perms.PURCHASE_VIEW)
def r_suppliers(c):
    return purchasing.list_suppliers(c.conn, c.q("all") == "1")


@route("POST", "/purchasing/suppliers", roles=perms.FINANCE)
def r_supplier_new(c):
    return (purchasing.save_supplier(c.conn, c.account, c.body), 201)


@route("PUT", "/purchasing/suppliers/<id>", roles=perms.FINANCE)
def r_supplier_save(c):
    return purchasing.save_supplier(c.conn, c.account, c.body, c.int_param("id"))


@route("GET", "/purchasing/suppliers/<id>/statement", roles=perms.FINANCE)
def r_supplier_stmt(c):
    return purchasing.supplier_statement(c.conn, c.int_param("id"))


@route("GET", "/purchasing/orders", roles=perms.PURCHASE_VIEW)
def r_pos(c):
    return purchasing.list_pos(c.conn, c.q("status"), c.q("supplier_id"))


@route("GET", "/purchasing/orders/<id>", roles=perms.PURCHASE_VIEW)
def r_po(c):
    return purchasing.get_po(c.conn, c.int_param("id"))


@route("POST", "/purchasing/orders", roles=perms.FINANCE)
def r_po_new(c):
    return (purchasing.save_po(c.conn, c.account, c.body), 201)


@route("PUT", "/purchasing/orders/<id>", roles=perms.FINANCE)
def r_po_save(c):
    return purchasing.save_po(c.conn, c.account, c.body, c.int_param("id"))


@route("POST", "/purchasing/orders/<id>/send", roles=perms.FINANCE)
def r_po_send(c):
    return purchasing.set_po_status(c.conn, c.account, c.int_param("id"), "send")


@route("POST", "/purchasing/orders/<id>/cancel", roles=perms.FINANCE)
def r_po_cancel(c):
    return purchasing.set_po_status(c.conn, c.account, c.int_param("id"), "cancel")


@route("POST", "/purchasing/orders/<id>/close", roles=perms.FINANCE)
def r_po_close(c):
    return purchasing.set_po_status(c.conn, c.account, c.int_param("id"), "close")


@route("POST", "/purchasing/orders/<id>/receive", roles=perms.WAREHOUSE)
def r_po_receive(c):
    return (purchasing.receive_po(c.conn, c.account, c.int_param("id"), c.body.get("lines"), c.body.get("note")), 201)


@route("GET", "/purchasing/bills", roles=perms.FINANCE)
def r_bills(c):
    return purchasing.list_bills(c.conn, c.q("status"), c.q("supplier_id"))


@route("POST", "/purchasing/bills", roles=perms.FINANCE)
def r_bill_new(c):
    return (purchasing.create_bill(c.conn, c.account, c.body), 201)


@route("GET", "/purchasing/bills/<id>", roles=perms.FINANCE)
def r_bill(c):
    return purchasing.get_bill(c.conn, c.int_param("id"))


@route("POST", "/purchasing/bills/<id>/payments", roles=perms.FINANCE)
def r_bill_pay(c):
    return (purchasing.pay_bill(c.conn, c.account, c.int_param("id"), c.body.get("amount_p"), c.body.get("method"),
                                c.body.get("reference"), c.body.get("paid_at")), 201)


@route("POST", "/purchasing/bills/<id>/void", roles=perms.FINANCE)
def r_bill_void(c):
    return purchasing.void_bill(c.conn, c.account, c.int_param("id"))


@route("GET", "/purchasing/ageing", roles=perms.FINANCE)
def r_ap_ageing(c):
    return purchasing.payables_ageing(c.conn)


# ============================ accounting (admin + accountant) ============================
def _csv_raw(text, name):
    return Raw(text, "text/csv; charset=utf-8", 200, {"Content-Disposition": "attachment; filename=" + name})


@route("GET", "/accounting/overview", roles=perms.FINANCE)
def r_acc_overview(c):
    on = accounting.enabled(c.conn)
    out = {"enabled": on, "start": db.get_setting(c.conn, "accounting_start"), "locked_until": db.get_setting(c.conn, "books_locked_until", "")}
    if on:
        y = db.today()[:4]
        out["profit_ytd"] = accounting.profit_loss(c.conn, y + "-01-01", db.today())
        out["bank"] = accounting.bank_summary(c.conn)
        out["trial_balanced"] = accounting.trial_balance(c.conn)["balanced"]
    return out


@route("POST", "/accounting/start", roles=["admin"])
def r_acc_start(c):
    accounting.start(c.conn)
    return {"enabled": accounting.enabled(c.conn)}


@route("GET", "/accounting/chart", roles=perms.FINANCE)
def r_acc_chart(c):
    return {"accounts": accounting.chart(c.conn)}


@route("POST", "/accounting/chart", roles=perms.FINANCE)
def r_acc_chart_new(c):
    return accounting.save_account(c.conn, c.account, c.body), 201


@route("PUT", "/accounting/chart/<id>", roles=perms.FINANCE)
def r_acc_chart_edit(c):
    return accounting.save_account(c.conn, c.account, c.body, c.int_param("id"))


@route("GET", "/accounting/trial-balance", roles=perms.FINANCE)
def r_acc_tb(c):
    if c.q("format") == "csv":
        return _csv_raw(accounting.trial_balance_csv(c.conn, c.q("as_of")), "trial-balance.csv")
    return accounting.trial_balance(c.conn, c.q("as_of"))


@route("GET", "/accounting/profit-loss", roles=perms.FINANCE)
def r_acc_pl(c):
    return accounting.profit_loss(c.conn, c.q("from"), c.q("to"))


@route("GET", "/accounting/balance-sheet", roles=perms.FINANCE)
def r_acc_bs(c):
    return accounting.balance_sheet(c.conn, c.q("as_of"))


@route("GET", "/accounting/vat-return", roles=perms.FINANCE)
def r_acc_vat(c):
    a, b = c.q("from"), c.q("to")
    if not a or not b:
        raise ApiError(400, "period_required", "Give the period start and end (from, to)")
    return accounting.vat_return(c.conn, a, b)


@route("GET", "/accounting/ledger/<code>", roles=perms.FINANCE)
def r_acc_gl(c):
    return accounting.general_ledger(c.conn, c.params["code"], c.q("from"), c.q("to"))


@route("GET", "/accounting/journal", roles=perms.FINANCE)
def r_acc_journal(c):
    if c.q("format") == "csv":
        return _csv_raw(accounting.journal_csv(c.conn, c.q("from"), c.q("to")), "journal.csv")
    return {"entries": accounting.list_entries(c.conn, c.q("from"), c.q("to"), c.q("kind"))}


@route("POST", "/accounting/journal", roles=perms.FINANCE)
def r_acc_journal_new(c):
    b = c.body
    return accounting.manual_journal(c.conn, c.account, b.get("entry_date"), b.get("memo"), b.get("lines")), 201


@route("GET", "/accounting/journal/<id>", roles=perms.FINANCE)
def r_acc_journal_get(c):
    return accounting.get_entry(c.conn, c.int_param("id"))


@route("POST", "/accounting/journal/<id>/reverse", roles=perms.FINANCE)
def r_acc_journal_reverse(c):
    return accounting.reverse_entry(c.conn, c.account, c.int_param("id"), c.body.get("entry_date"))


@route("PUT", "/accounting/lock", roles=["admin"])
def r_acc_lock(c):
    return accounting.set_lock(c.conn, c.account, c.body.get("date"))


@route("GET", "/accounting/bank", roles=perms.FINANCE)
def r_acc_bank(c):
    return {"summary": accounting.bank_summary(c.conn), "lines": accounting.bank_lines(c.conn, c.q("status", "unmatched"))}


@route("POST", "/accounting/bank/import", roles=perms.FINANCE)
def r_acc_bank_import(c):
    return accounting.import_bank_csv(c.conn, c.account, c.body.get("csv") or "")


@route("POST", "/accounting/bank/auto-match", roles=perms.FINANCE)
def r_acc_bank_auto(c):
    return accounting.auto_match(c.conn, c.account)


@route("POST", "/accounting/bank/<id>/match", roles=perms.FINANCE)
def r_acc_bank_match(c):
    return accounting.match_line(c.conn, c.account, c.int_param("id"), c.body.get("type"), _need_int(c.body.get("id") or 0))


@route("POST", "/accounting/bank/<id>/unmatch", roles=perms.FINANCE)
def r_acc_bank_unmatch(c):
    return accounting.unmatch_line(c.conn, c.account, c.int_param("id"))


@route("POST", "/accounting/bank/<id>/post", roles=perms.FINANCE)
def r_acc_bank_post(c):
    return accounting.post_bank_line(c.conn, c.account, c.int_param("id"), str(c.body.get("code") or ""))


# ============================ receivables, statements, sales reports ============================
CUSTOMER_VIEW = ["admin", "accountant", "distributor", "customer"]


@route("GET", "/customers/<id>/credit", roles=["admin", "accountant", "distributor"])
def r_credit_status(c):
    return receivables.credit_status(c.conn, c.account, c.int_param("id"))


@route("GET", "/customers/<id>/statement", roles=CUSTOMER_VIEW)
def r_statement(c):
    st = receivables.statement(c.conn, c.account, c.int_param("id"), c.q("from"), c.q("to"))
    if c.q("format") == "csv":
        return _csv_raw(receivables.statement_csv(st), "statement-%s.csv" % st["customer"]["code"])
    if c.q("format") == "html":
        return Raw(exports.statement_html(st, db.get_settings(c.conn)))
    return st


@route("GET", "/receivables/overview", roles=perms.FINANCE)
def r_credit_overview(c):
    return {"customers": receivables.overview(c.conn)}


@route("GET", "/receivables/ageing", roles=perms.FINANCE)
def r_ar_ageing(c):
    return receivables.ageing(c.conn)


@route("GET", "/reports/sales", roles=perms.FINANCE)
def r_sales_report(c):
    rep = receivables.sales(c.conn, c.q("from"), c.q("to"), c.q("group", "product"))
    if c.q("format") == "csv":
        return _csv_raw(receivables.sales_csv(rep), "sales-by-%s.csv" % rep["group"])
    return rep


# ============================ deliveries ============================
DELIVERY_ROLES = ["admin", "warehouse", "accountant", "driver", "distributor", "customer"]
DISPATCH = ["admin", "warehouse"]


@route("GET", "/deliveries", roles=DELIVERY_ROLES)
def r_deliveries(c):
    return deliveries.listing(c.conn, c.account, c.q("from"), c.q("to"), c.q("status"), c.q("driver_id"))


@route("GET", "/deliveries/summary", roles=DELIVERY_ROLES)
def r_deliveries_summary(c):
    return deliveries.summary(c.conn, c.account)


@route("GET", "/deliveries/ready", roles=DISPATCH)
def r_deliveries_ready(c):
    return {"invoices": deliveries.ready_invoices(c.conn), "drivers": deliveries.drivers(c.conn), "vehicles": deliveries.list_vehicles(c.conn)}


@route("GET", "/deliveries/route-sheet", roles=["admin", "warehouse", "driver"])
def r_route_sheet(c):
    day = c.q("date") or db.today()
    items = deliveries.listing(c.conn, c.account, day, day, "open", c.q("driver_id"))
    items.sort(key=lambda d: (d["seq"], d["id"]))
    name = next((d["driver_name"] for d in items if d["driver_name"]), None) if c.q("driver_id") or c.account["role"] == "driver" else None
    return Raw(exports.route_sheet_html(items, day, name, db.get_settings(c.conn)))


@route("POST", "/deliveries", roles=DISPATCH)
def r_delivery_create(c):
    return deliveries.create(c.conn, c.account, c.body), 201


@route("GET", "/deliveries/<id>", roles=DELIVERY_ROLES)
def r_delivery_get(c):
    return deliveries.get(c.conn, c.int_param("id"), c.account)


@route("PUT", "/deliveries/<id>", roles=DISPATCH)
def r_delivery_update(c):
    return deliveries.update(c.conn, c.account, c.int_param("id"), c.body)


@route("POST", "/deliveries/<id>/<action>", roles=["admin", "warehouse", "driver"])
def r_delivery_action(c):
    return deliveries.transition(c.conn, c.account, c.int_param("id"), c.params["action"], c.body)


@route("GET", "/deliveries/<id>/print", roles=["admin", "warehouse", "driver"])
def r_delivery_print(c):
    return Raw(exports.delivery_note_html(deliveries.get(c.conn, c.int_param("id"), c.account), db.get_settings(c.conn)))


@route("GET", "/invoices/<id>/deliveries", roles=DELIVERY_ROLES)
def r_invoice_deliveries(c):
    return deliveries.for_invoice(c.conn, c.account, c.int_param("id"))


# ---- fleet ----
FLEET_VIEW = ["admin", "warehouse", "accountant"]
FLEET_LOG = ["admin", "warehouse", "driver"]


@route("GET", "/fleet/vehicles", roles=FLEET_VIEW)
def r_fleet_list(c):
    return fleet.listing(c.conn, c.q("all") == "1")


@route("POST", "/fleet/vehicles", roles=["admin"])
def r_fleet_create(c):
    return fleet.create(c.conn, c.account, c.body), 201


@route("GET", "/fleet/alerts", roles=FLEET_VIEW)
def r_fleet_alerts(c):
    return {"items": fleet.alerts(c.conn)}


@route("GET", "/fleet/summary", roles=FLEET_VIEW)
def r_fleet_summary(c):
    return fleet.summary(c.conn)


@route("GET", "/fleet/checks", roles=FLEET_LOG)
def r_fleet_checks(c):
    return {"items": fleet.checks_today(c.conn)}


@route("GET", "/fleet/costs", roles=["admin", "accountant"])
def r_fleet_costs(c):
    items = fleet.costs_report(c.conn, c.q("from"), c.q("to"))
    if c.q("format") == "csv":
        return _csv_raw(fleet.costs_csv(items), "fleet-costs.csv")
    return {"items": items}


@route("GET", "/fleet/vehicles/<id>", roles=FLEET_VIEW)
def r_fleet_get(c):
    return fleet.get(c.conn, c.int_param("id"))


@route("PUT", "/fleet/vehicles/<id>", roles=["admin"])
def r_fleet_update(c):
    return fleet.update(c.conn, c.account, c.int_param("id"), c.body)


@route("POST", "/fleet/vehicles/<id>/fuel", roles=FLEET_LOG)
def r_fleet_fuel(c):
    return fleet.add_fuel(c.conn, c.account, c.int_param("id"), c.body), 201


@route("POST", "/fleet/vehicles/<id>/service", roles=["admin", "warehouse"])
def r_fleet_service(c):
    return fleet.add_service(c.conn, c.account, c.int_param("id"), c.body), 201


@route("POST", "/fleet/vehicles/<id>/check", roles=FLEET_LOG)
def r_fleet_check(c):
    return fleet.add_check(c.conn, c.account, c.int_param("id"), c.body), 201


# ---- assets and work orders ----
MAINT_VIEW = ["admin", "warehouse", "accountant"]
MAINT = ["admin", "warehouse"]


@route("GET", "/maintenance/summary", roles=MAINT_VIEW)
def r_maint_summary(c):
    return maintenance.summary(c.conn)


@route("GET", "/maintenance/assets", roles=MAINT_VIEW)
def r_assets(c):
    return maintenance.asset_list(c.conn, c.q("status"))


@route("POST", "/maintenance/assets", roles=["admin"])
def r_asset_create(c):
    return maintenance.asset_create(c.conn, c.account, c.body), 201


@route("GET", "/maintenance/assets/<id>", roles=MAINT_VIEW)
def r_asset_get(c):
    return maintenance.asset_get(c.conn, c.int_param("id"))


@route("PUT", "/maintenance/assets/<id>", roles=["admin"])
def r_asset_update(c):
    return maintenance.asset_update(c.conn, c.account, c.int_param("id"), c.body)


@route("POST", "/maintenance/assets/<id>/schedules", roles=["admin"])
def r_schedule_add(c):
    return maintenance.schedule_add(c.conn, c.account, c.int_param("id"), c.body), 201


@route("PUT", "/maintenance/schedules/<id>", roles=["admin"])
def r_schedule_update(c):
    return maintenance.schedule_update(c.conn, c.account, c.int_param("id"), c.body)


@route("GET", "/maintenance/work-orders", roles=MAINT_VIEW)
def r_wo_list(c):
    return maintenance.work_orders(c.conn, c.q("status"), c.q("asset_id"), c.q("vehicle_id"), c.q("open") == "1")


@route("POST", "/maintenance/work-orders", roles=MAINT)
def r_wo_create(c):
    return maintenance.wo_create(c.conn, c.account, c.body), 201


@route("GET", "/maintenance/work-orders/<id>", roles=MAINT_VIEW)
def r_wo_get(c):
    return maintenance.wo_get(c.conn, c.int_param("id"))


@route("PUT", "/maintenance/work-orders/<id>", roles=MAINT)
def r_wo_update(c):
    return maintenance.wo_update(c.conn, c.account, c.int_param("id"), c.body)


@route("POST", "/maintenance/work-orders/<id>/<action>", roles=MAINT)
def r_wo_action(c):
    return maintenance.wo_transition(c.conn, c.account, c.int_param("id"), c.params["action"], c.body)


# ---------------------------------------------------------------- warehouse operations
WHOPS = ["admin", "warehouse"]


def _need_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_id", "Invalid id")


WHOPS_VIEW = ["admin", "warehouse", "accountant"]


@route("GET", "/warehouse/summary", roles=WHOPS_VIEW)
def r_wo_summary(c):
    return warehouse_ops.summary(c.conn)


@route("GET", "/warehouse/scan", roles=WHOPS)
def r_wo_scan(c):
    return warehouse_ops.scan_info(c.conn, c.q("code"))


@route("GET", "/warehouse/labels", roles=WHOPS)
def r_wo_labels(c):
    return {"items": warehouse_ops.labels_list(c.conn, c.q("missing"))}


@route("GET", "/warehouse/labels/print", roles=WHOPS)
def r_wo_labels_print(c):
    ids = [i for i in (c.q("ids") or "").split(",") if i.strip()]
    items = warehouse_ops.labels_for(c.conn, ids)
    if not items:
        raise ApiError(400, "no_labels", "Pick at least one product")
    return Raw(exports.labels_html(items, c.q("kind") or "unit", c.q("layout") or "sheet", max(1, min(int(c.q("copies") or 1), 20)) if (c.q("copies") or "1").isdigit() else 1,
                                   db.get_settings(c.conn)))


@route("GET", "/barcode/resolve", roles=WHOPS)
def r_barcode_resolve(c):
    return warehouse_ops.resolve_light(c.conn, c.q("code"))


@route("GET", "/barcode/svg", roles=WHOPS_VIEW)
def r_barcode_svg(c):
    code, _ = barcodes.normalize(c.q("code"))
    try:
        return Raw(barcodes.svg(code, c.q("kind") or None, text=c.q("text") != "0"), ctype="image/svg+xml; charset=utf-8")
    except ValueError as err:
        raise ApiError(400, "invalid_barcode", str(err))


@route("PUT", "/warehouse/labels/<id>", roles=WHOPS)
def r_wo_labels_set(c):
    return warehouse_ops.set_labels(c.conn, c.account, c.int_param("id"), c.body)


@route("GET", "/warehouse/unpicked", roles=WHOPS)
def r_unpicked(c):
    return {"items": warehouse_ops.unpicked_invoices(c.conn)}


@route("GET", "/warehouse/pick-lists", roles=WHOPS_VIEW)
def r_pick_list(c):
    return {"items": warehouse_ops.pick_list(c.conn, c.q("status"), c.q("active") == "1")}


@route("POST", "/warehouse/pick-lists", roles=WHOPS)
def r_pick_create(c):
    return warehouse_ops.pick_create(c.conn, c.account, _need_int(c.body.get("invoice_id"))), 201


@route("GET", "/warehouse/pick-lists/<id>", roles=WHOPS_VIEW)
def r_pick_get(c):
    return warehouse_ops.pick_get(c.conn, c.int_param("id"))


@route("POST", "/warehouse/pick-lists/<id>/scan", roles=WHOPS)
def r_pick_scan(c):
    return warehouse_ops.pick_scan(c.conn, c.account, c.int_param("id"), c.body.get("code"), c.body.get("qty", 1))


@route("PUT", "/warehouse/pick-lists/<id>/items/<item>", roles=WHOPS)
def r_pick_item(c):
    return warehouse_ops.pick_set_item(c.conn, c.account, c.int_param("id"), c.int_param("item"), c.body)


@route("POST", "/warehouse/pick-lists/<id>/<action>", roles=WHOPS)
def r_pick_action(c):
    return warehouse_ops.pick_action(c.conn, c.account, c.int_param("id"), c.params["action"])


@route("GET", "/warehouse/exceptions", roles=WHOPS_VIEW)
def r_exc_list(c):
    return {"items": warehouse_ops.exc_list(c.conn, c.q("status"))}


@route("POST", "/warehouse/exceptions", roles=WHOPS)
def r_exc_create(c):
    return warehouse_ops.exc_create(c.conn, c.account, c.body), 201


@route("POST", "/warehouse/exceptions/<id>/resolve", roles=WHOPS)
def r_exc_resolve(c):
    return warehouse_ops.exc_resolve(c.conn, c.account, c.int_param("id"), c.body)


@route("GET", "/warehouse/stocktakes", roles=WHOPS_VIEW)
def r_st_list(c):
    return {"items": warehouse_ops.st_list(c.conn)}


@route("POST", "/warehouse/stocktakes", roles=WHOPS)
def r_st_create(c):
    return warehouse_ops.st_create(c.conn, c.account, c.body), 201


@route("GET", "/warehouse/stocktakes/<id>", roles=WHOPS_VIEW)
def r_st_get(c):
    return warehouse_ops.st_get(c.conn, c.int_param("id"))


@route("POST", "/warehouse/stocktakes/<id>/count", roles=WHOPS)
def r_st_count_scan(c):
    return warehouse_ops.st_count(c.conn, c.account, c.int_param("id"), None, c.body.get("code"), c.body.get("qty", 1), add=True)


@route("PUT", "/warehouse/stocktakes/<id>/lines/<line>", roles=WHOPS)
def r_st_count_line(c):
    return warehouse_ops.st_count(c.conn, c.account, c.int_param("id"), c.int_param("line"), None, c.body.get("counted_qty"))


@route("POST", "/warehouse/stocktakes/<id>/post", roles=WHOPS)
def r_st_post(c):
    return warehouse_ops.st_post(c.conn, c.account, c.int_param("id"))


@route("POST", "/warehouse/stocktakes/<id>/cancel", roles=WHOPS)
def r_st_cancel(c):
    return warehouse_ops.st_cancel(c.conn, c.account, c.int_param("id"))


@route("GET", "/warehouse/replenishment", roles=WHOPS_VIEW)
def r_replen(c):
    if c.q("format") == "csv":
        return _csv_raw(warehouse_ops.replenishment_csv(c.conn, c.q("days"), c.q("cover")), "replenishment.csv")
    return {"items": warehouse_ops.replenishment(c.conn, c.q("days"), c.q("cover"))}


@route("GET", "/warehouse/metrics", roles=WHOPS_VIEW)
def r_wh_metrics(c):
    return warehouse_ops.metrics(c.conn, c.q("days"))


# ---------------------------------------------------------------- quality and cold chain
QA = ["admin", "warehouse"]
QA_VIEW = ["admin", "warehouse", "accountant"]


@route("GET", "/quality/summary", roles=QA_VIEW)
def r_q_summary(c):
    return quality.summary(c.conn)


@route("GET", "/quality/zones", roles=QA_VIEW)
def r_q_zones(c):
    return {"items": quality.zones_list(c.conn, c.q("all") == "1")}


@route("POST", "/quality/zones", roles=["admin"])
def r_q_zone_create(c):
    return quality.zone_save(c.conn, c.account, c.body), 201


@route("PUT", "/quality/zones/<id>", roles=["admin"])
def r_q_zone_save(c):
    return quality.zone_save(c.conn, c.account, c.body, c.int_param("id"))


@route("GET", "/quality/zones/<id>/temps", roles=QA_VIEW)
def r_q_temps(c):
    return quality.temp_history(c.conn, c.int_param("id"), c.q("days"))


@route("POST", "/quality/zones/<id>/temps", roles=QA)
def r_q_log(c):
    return quality.log_temp(c.conn, c.account, c.int_param("id"), c.body.get("temp_c"), c.body.get("note")), 201


@route("GET", "/quality/non-conformances", roles=QA_VIEW)
def r_nc_list(c):
    return {"items": quality.nc_list(c.conn, c.q("status"))}


@route("POST", "/quality/non-conformances", roles=QA)
def r_nc_create(c):
    return quality.nc_create(c.conn, c.account, c.body), 201


@route("PUT", "/quality/non-conformances/<id>", roles=QA)
def r_nc_update(c):
    return quality.nc_update(c.conn, c.account, c.int_param("id"), c.body)


@route("POST", "/quality/non-conformances/<id>/close", roles=QA)
def r_nc_close(c):
    return quality.nc_close(c.conn, c.account, c.int_param("id"), c.body)


@route("GET", "/quality/batches", roles=QA_VIEW)
def r_q_batches(c):
    return {"items": quality.batch_search(c.conn, c.q("q"))}


@route("GET", "/quality/batches/<id>/trace", roles=QA_VIEW)
def r_q_trace(c):
    return quality.trace(c.conn, c.int_param("id"))


@route("POST", "/quality/batches/<id>/quarantine", roles=QA)
def r_q_quarantine(c):
    return quality.quarantine(c.conn, c.account, c.int_param("id"), c.body.get("reason"))


@route("POST", "/quality/batches/<id>/release", roles=["admin"])
def r_q_release(c):
    return quality.release(c.conn, c.account, c.int_param("id"))


@route("POST", "/quality/batches/<id>/recall", roles=["admin"])
def r_q_recall(c):
    return quality.recall_start(c.conn, c.account, c.int_param("id"), c.body.get("reason")), 201


@route("GET", "/quality/recalls", roles=QA_VIEW)
def r_q_recalls(c):
    return {"items": quality.recall_list(c.conn)}


@route("GET", "/quality/recalls/<id>", roles=QA_VIEW)
def r_q_recall_get(c):
    return quality.recall_get(c.conn, c.int_param("id"))


@route("POST", "/quality/recalls/<id>/close", roles=["admin"])
def r_q_recall_close(c):
    return quality.recall_close(c.conn, c.account, c.int_param("id"), c.body.get("note"))


@route("GET", "/quality/haccp", roles=QA_VIEW)
def r_q_haccp(c):
    if c.q("format") == "csv":
        return _csv_raw(quality.haccp_csv(c.conn, c.q("from"), c.q("to")), "haccp-report.csv")
    return quality.haccp(c.conn, c.q("from"), c.q("to"))


# ---------------------------------------------------------------- production (repacking / BOM)
PROD = ["admin", "warehouse"]
PROD_VIEW = ["admin", "warehouse", "accountant"]


@route("GET", "/production/boms", roles=PROD_VIEW)
def r_boms(c):
    return {"items": production.bom_list(c.conn, c.q("all") == "1")}


@route("POST", "/production/boms", roles=PROD)
def r_bom_create(c):
    return production.bom_save(c.conn, c.account, c.body), 201


@route("GET", "/production/boms/<id>", roles=PROD_VIEW)
def r_bom_get(c):
    return production.bom_get(c.conn, c.int_param("id"))


@route("PUT", "/production/boms/<id>", roles=PROD)
def r_bom_save(c):
    return production.bom_save(c.conn, c.account, c.body, c.int_param("id"))


@route("GET", "/production/report", roles=PROD_VIEW)
def r_prod_report(c):
    if c.q("format") == "csv":
        return _csv_raw(production.orders_csv(c.conn), "production.csv")
    return production.report(c.conn, c.q("days"))


@route("GET", "/production/orders", roles=PROD_VIEW)
def r_prod_orders(c):
    return {"items": production.order_list(c.conn, c.q("status"))}


@route("POST", "/production/orders", roles=PROD)
def r_prod_create(c):
    return production.order_create(c.conn, c.account, c.body), 201


@route("GET", "/production/orders/<id>", roles=PROD_VIEW)
def r_prod_get(c):
    return production.order_get(c.conn, c.int_param("id"))


@route("POST", "/production/orders/<id>/complete", roles=PROD)
def r_prod_complete(c):
    return production.order_complete(c.conn, c.account, c.int_param("id"), c.body)


@route("POST", "/production/orders/<id>/cancel", roles=PROD)
def r_prod_cancel(c):
    return production.order_cancel(c.conn, c.account, c.int_param("id"))


# ---------------------------------------------------------------- HR
HR_VIEW = ["admin", "accountant"]
FINANCE_ROLES = ["admin", "accountant"]
HR_SELF = ["admin", "warehouse", "accountant", "driver"]


@route("GET", "/hr/me", roles=HR_SELF)
def r_hr_me(c):
    return hr.me(c.conn, c.account)


@route("POST", "/hr/me/clock", roles=HR_SELF)
def r_hr_clock(c):
    return hr.clock(c.conn, c.account, c.body.get("action"))


@route("POST", "/hr/me/leave", roles=HR_SELF)
def r_hr_my_leave(c):
    e = hr.employee_of(c.conn, c.account["id"])
    if not e:
        raise ApiError(409, "no_employee", "Your login is not linked to an employee record")
    return hr.leave_request(c.conn, c.account, e["id"], c.body), 201


@route("POST", "/hr/leave/<id>/cancel", roles=HR_SELF)
def r_hr_leave_cancel(c):
    return hr.leave_cancel(c.conn, c.account, c.int_param("id"))


@route("GET", "/hr/payslips/<id>", roles=HR_SELF)
def r_hr_payslip(c):
    r = hr.pay_get(c.conn, c.int_param("id"))
    if c.account["role"] not in HR_VIEW and not (r["employee_account_id"] == c.account["id"] and r["status"] == "paid"):
        raise ApiError(403, "forbidden", "Not allowed")
    return r


@route("GET", "/hr/summary", roles=HR_VIEW)
def r_hr_summary(c):
    return hr.summary(c.conn)


@route("GET", "/hr/employees", roles=HR_VIEW)
def r_hr_emps(c):
    return {"items": hr.emp_list(c.conn, c.q("status"))}


@route("POST", "/hr/employees", roles=["admin"])
def r_hr_emp_create(c):
    return hr.emp_save(c.conn, c.account, c.body), 201


@route("GET", "/hr/employees/<id>", roles=HR_VIEW)
def r_hr_emp_get(c):
    e = hr.emp_get(c.conn, c.int_param("id"))
    e["balance"] = hr.leave_balance(c.conn, e["id"], db.today()[:4])
    return e


@route("PUT", "/hr/employees/<id>", roles=["admin"])
def r_hr_emp_save(c):
    return hr.emp_save(c.conn, c.account, c.body, c.int_param("id"))


@route("GET", "/hr/leave", roles=HR_VIEW)
def r_hr_leave(c):
    return {"items": hr.leave_list(c.conn, c.q("status"), c.q("employee_id"))}


@route("POST", "/hr/leave", roles=["admin"])
def r_hr_leave_for(c):
    return hr.leave_request(c.conn, c.account, c.body.get("employee_id"), c.body), 201


@route("POST", "/hr/leave/<id>/decide", roles=["admin"])
def r_hr_leave_decide(c):
    return hr.leave_decide(c.conn, c.account, c.int_param("id"), bool(c.body.get("approve")), c.body.get("note"))


@route("GET", "/hr/attendance", roles=HR_VIEW)
def r_hr_att(c):
    return hr.attendance_list(c.conn, c.q("employee_id"), c.q("from"), c.q("to"))


@route("POST", "/hr/attendance", roles=["admin"])
def r_hr_att_add(c):
    return hr.attendance_add(c.conn, c.account, c.body), 201


@route("GET", "/hr/payroll", roles=HR_VIEW)
def r_hr_pay(c):
    if c.q("format") == "csv":
        return _csv_raw(hr.pay_csv(c.conn, c.q("from"), c.q("to")), "payroll.csv")
    return {"items": hr.pay_list(c.conn, c.q("employee_id"), c.q("from"), c.q("to")), "cost": hr.staff_cost(c.conn, c.q("year"))}


@route("GET", "/hr/payroll/suggest", roles=HR_VIEW)
def r_hr_pay_suggest(c):
    return hr.pay_suggest(c.conn, c.q("employee_id"), c.q("from"), c.q("to"))


@route("POST", "/hr/payroll", roles=HR_VIEW)
def r_hr_pay_create(c):
    return hr.pay_create(c.conn, c.account, c.body), 201


@route("POST", "/hr/payroll/<id>/pay", roles=HR_VIEW)
def r_hr_pay_paid(c):
    return hr.pay_mark_paid(c.conn, c.account, c.int_param("id"))


@route("POST", "/hr/payroll/<id>/delete", roles=HR_VIEW)
def r_hr_pay_delete(c):
    return hr.pay_delete(c.conn, c.account, c.int_param("id"))


# ---------------------------------------------------------------- point of sale
POS_ROLES = ["admin", "warehouse"]


@route("GET", "/pos/shift", roles=POS_ROLES)
def r_pos_shift(c):
    return {"shift": pos.current_shift(c.conn, c.account)}


@route("POST", "/pos/shift/open", roles=POS_ROLES)
def r_pos_open(c):
    return pos.shift_open(c.conn, c.account, c.body), 201


@route("POST", "/pos/shift/close", roles=POS_ROLES)
def r_pos_close(c):
    return pos.shift_close(c.conn, c.account, c.body)


@route("GET", "/pos/shifts", roles=POS_ROLES)
def r_pos_shifts(c):
    return {"items": pos.shift_list(c.conn, c.account)}


@route("GET", "/pos/shifts/<id>", roles=POS_ROLES)
def r_pos_shift_get(c):
    s = pos.shift_get(c.conn, c.int_param("id"))
    if c.account["role"] != "admin" and s["cashier_id"] != c.account["id"]:
        raise ApiError(403, "forbidden", "Not allowed")
    return s


@route("GET", "/pos/lookup", roles=POS_ROLES)
def r_pos_lookup(c):
    return pos.lookup(c.conn, c.q("code"))


@route("GET", "/pos/search", roles=POS_ROLES)
def r_pos_search(c):
    return {"items": pos.search(c.conn, c.q("q"))}


@route("POST", "/pos/quote", roles=POS_ROLES)
def r_pos_quote(c):
    return pos.quote(c.conn, c.body.get("items") or [], c.body.get("customer_id"))


@route("POST", "/pos/sales", roles=POS_ROLES)
def r_pos_sale(c):
    return pos.sale(c.conn, c.account, c.body), 201


@route("GET", "/pos/sales/<id>", roles=POS_ROLES)
def r_pos_sale_get(c):
    return pos.sale_get(c.conn, c.int_param("id"))


# ---------------------------------------------------------------- CRM
@route("GET", "/crm/summary", roles=["admin"])
def r_crm_summary(c):
    return crm.summary(c.conn)


@route("GET", "/crm/leads", roles=["admin"])
def r_crm_leads(c):
    return {"items": crm.lead_list(c.conn, c.q("status"), c.q("owner_id"), c.q("q"))}


@route("POST", "/crm/leads", roles=["admin"])
def r_crm_lead_create(c):
    return crm.lead_save(c.conn, c.account, c.body), 201


@route("GET", "/crm/leads/<id>", roles=["admin"])
def r_crm_lead_get(c):
    return crm.lead_get(c.conn, c.int_param("id"))


@route("PUT", "/crm/leads/<id>", roles=["admin"])
def r_crm_lead_save(c):
    return crm.lead_save(c.conn, c.account, c.body, c.int_param("id"))


@route("POST", "/crm/activities", roles=["admin"])
def r_crm_act(c):
    return crm.activity_add(c.conn, c.account, c.body), 201


@route("POST", "/crm/activities/<id>/done", roles=["admin"])
def r_crm_act_done(c):
    return crm.activity_done(c.conn, c.account, c.int_param("id"))


@route("GET", "/crm/tasks", roles=["admin"])
def r_crm_tasks(c):
    return {"items": crm.tasks(c.conn)}


@route("GET", "/crm/customers", roles=["admin"])
def r_crm_customers(c):
    return {"items": crm.customers(c.conn, c.q("quiet") == "1")}


@route("GET", "/crm/customers/<id>/activities", roles=["admin"])
def r_crm_cust_acts(c):
    return {"items": crm.customer_activities(c.conn, c.int_param("id"))}


# ---------------------------------------------------------------- support tickets
SUPPORT_ROLES = ["admin", "accountant", "customer", "distributor"]


@route("GET", "/support/summary", roles=SUPPORT_ROLES)
def r_sup_summary(c):
    return support.summary(c.conn, c.account)


@route("GET", "/support/handlers", roles=["admin", "accountant"])
def r_sup_handlers(c):
    return {"items": support.handlers(c.conn)}


@route("GET", "/support/tickets", roles=SUPPORT_ROLES)
def r_sup_list(c):
    return {"items": support.list_(c.conn, c.account, c.q("status"), c.q("q"), c.q("mine") == "1")}


@route("POST", "/support/tickets", roles=SUPPORT_ROLES)
def r_sup_create(c):
    return support.create(c.conn, c.account, c.body), 201


@route("GET", "/support/tickets/<id>", roles=SUPPORT_ROLES)
def r_sup_get(c):
    return support.get(c.conn, c.account, c.int_param("id"))


@route("POST", "/support/tickets/<id>/reply", roles=SUPPORT_ROLES)
def r_sup_reply(c):
    return support.reply(c.conn, c.account, c.int_param("id"), c.body)


@route("PUT", "/support/tickets/<id>", roles=["admin", "accountant"])
def r_sup_update(c):
    return support.update(c.conn, c.account, c.int_param("id"), c.body)


# ---------------------------------------------------------------- WhatsApp inbound
@route("GET", "/webhooks/whatsapp", public=True)
def r_wa_verify(c):
    return Raw(whatsapp_in.verify_challenge({k: v[0] for k, v in c.query.items()}), "text/plain; charset=utf-8")


@route("POST", "/webhooks/whatsapp", public=True)
def r_wa_hook(c):
    if not whatsapp_in.verify_signature(c.raw, c.headers.get("X-Hub-Signature-256")):
        raise ApiError(403, "forbidden", "Bad signature")
    return whatsapp_in.handle_payload(c.conn, c.body)


@route("GET", "/whatsapp/summary", roles=["admin"])
def r_wa_summary(c):
    return whatsapp_in.summary(c.conn)


@route("GET", "/whatsapp/messages", roles=["admin"])
def r_wa_list(c):
    return {"items": whatsapp_in.list_(c.conn, c.q("status"))}


@route("GET", "/whatsapp/messages/<id>", roles=["admin"])
def r_wa_get(c):
    return whatsapp_in.get(c.conn, c.int_param("id"))


@route("POST", "/whatsapp/messages/<id>/convert", roles=["admin"])
def r_wa_convert(c):
    return whatsapp_in.convert(c.conn, c.account, c.int_param("id"), c.body), 201


@route("POST", "/whatsapp/messages/<id>/reject", roles=["admin"])
def r_wa_reject(c):
    return whatsapp_in.reject(c.conn, c.account, c.int_param("id"), c.body.get("note"))


@route("PUT", "/whatsapp/messages/<id>/customer", roles=["admin"])
def r_wa_customer(c):
    return whatsapp_in.link_customer(c.conn, c.account, c.int_param("id"), _need_int(c.body.get("customer_id")))


@route("POST", "/whatsapp/messages/<id>/reply", roles=["admin"])
def r_wa_reply(c):
    return whatsapp_in.reply(c.conn, c.account, c.int_param("id"), c.body.get("text"), bool(c.body.get("manual")))


@route("PUT", "/whatsapp/agent", roles=["admin"])
def r_wa_agent(c):
    with tx(c.conn):
        for k, key in (("on", "wa_agent_on"), ("prices", "wa_agent_prices")):
            if k in c.body:
                c.conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, "1" if c.body[k] else "0"))
        db.log_event(c.conn, c.account["id"], "wa.agent", "settings", None, **{k: bool(c.body[k]) for k in ("on", "prices") if k in c.body})
    return whatsapp_in.summary(c.conn)


@route("POST", "/whatsapp/agent/try", roles=["admin"])
def r_wa_try(c):
    """What the agent would answer. Nothing is stored or sent."""
    text = str(c.body.get("text") or "").strip()[:1000]
    if not text:
        raise ApiError(400, "empty_message", "Write a question first")
    return wa_agent.answer(c.conn, text, _need_int(c.body["customer_id"]) if c.body.get("customer_id") else None, whatsapp_in.parse_text(c.conn, text), _base(c))


# ---------------------------------------------------------------- offers
SELLERS = ["admin", "distributor"]


def _base(c):
    """Public address for links: the configured one, otherwise the address this request came to."""
    if os.environ.get("TOPLINE_BASE_URL"):
        return outbox.base_url()
    host = c.headers.get("Host") or ""
    if not re.fullmatch(r"[A-Za-z0-9.\-]+(:\d+)?|\[[0-9a-f:]+\](:\d+)?", host):
        return outbox.base_url()
    return "%s://%s" % ("https" if PRODUCTION or c.headers.get("X-Forwarded-Proto") == "https" else "http", host)


@route("GET", "/offers", roles=SELLERS + ["customer"])
def r_offers(c):
    return {"items": offers.listing(c.conn, c.account)}


@route("POST", "/offers", roles=SELLERS)
def r_offer_new(c):
    return offers.save(c.conn, c.account, c.body), 201


@route("GET", "/offers/<id>", roles=SELLERS + ["customer"])
def r_offer(c):
    return offers.get(c.conn, c.account, c.int_param("id"))


@route("PUT", "/offers/<id>", roles=SELLERS)
def r_offer_save(c):
    return offers.save(c.conn, c.account, c.body, c.int_param("id"))


@route("DELETE", "/offers/<id>", roles=SELLERS)
def r_offer_delete(c):
    return offers.delete(c.conn, c.account, c.int_param("id"))


@route("POST", "/offers/<id>/status", roles=SELLERS)
def r_offer_status(c):
    return offers.set_status(c.conn, c.account, c.int_param("id"), c.body.get("status"))


@route("GET", "/offers/<id>/catalogue", roles=SELLERS + ["customer"])
def r_offer_catalogue(c):
    o = offers.get(c.conn, c.account, c.int_param("id"))
    return Raw(exports.offer_html(offers.catalogue(c.conn, o, c.account if c.account["role"] == "customer" else None), db.get_settings(c.conn)))


@route("GET", "/offers/<id>/audience", roles=SELLERS)
def r_offer_audience(c):
    return offers.audience(c.conn, c.account, c.int_param("id"), _base(c))


@route("POST", "/offers/<id>/send", roles=SELLERS)
def r_offer_send(c):
    return offers.send(c.conn, c.account, c.int_param("id"), c.body, _base(c))


@route("GET", "/public/offers/<token>", public=True)
def r_offer_public(c):
    d = offers.public(c.conn, c.params["token"])
    return Raw(exports.offer_html(d, db.get_settings(c.conn))) if d else Raw(exports.OFFER_OVER, "text/html; charset=utf-8", 404)


# ---------------------------------------------------------------- basket requests, camera scan, distributor profits
@route("GET", "/order-requests", roles=SELLERS + ["customer"])
def r_requests(c):
    return {"items": order_requests.listing(c.conn, c.account, c.q("status"))}


@route("POST", "/order-requests", roles=["customer"])
def r_request_new(c):
    return order_requests.create(c.conn, c.account, c.body.get("items"), c.body.get("note")), 201


@route("POST", "/order-requests/<id>/close", roles=SELLERS + ["customer"])
def r_request_close(c):
    return order_requests.close(c.conn, c.account, c.int_param("id"))


@route("GET", "/scan", roles=SELLERS + ["customer", "warehouse"])
def r_scan(c):
    r = warehouse_ops.resolve_light(c.conn, c.q("code"))
    if c.account["role"] in ("distributor", "customer"):
        p = c.conn.execute("SELECT active FROM products WHERE id=?", (r["product"]["id"],)).fetchone()
        if not p["active"] or r["product"]["id"] in catalog.hidden_product_ids(c.conn, c.account):
            raise ApiError(404, "code_unknown", "No product has this barcode or SKU")
    return r


@route("POST", "/scan/link", roles=WHOPS)
def r_scan_link(c):
    return warehouse_ops.link_code(c.conn, c.account, _need_int(c.body.get("product_id")), c.body.get("code"), c.body.get("kind") or "unit")


@route("GET", "/profits", roles=perms.FINANCE)
def r_profits(c):
    split = profits.company_split(c.conn)
    items = profits.overview(c.conn)
    for i in items:
        i["company_p"] = split.get(i["id"], {}).get("company_p", 0)
    return {"items": items, "direct": split.get(0), "total": {k: sum(o[k] for o in split.values()) for k in ("sales_p", "cost_p", "dist_profit_p", "company_p", "uncosted")}}


def _dist_id(c):
    """'me' for the signed-in distributor; the office names the distributor. profits.detail refuses a distributor asking for someone else."""
    if c.params["id"] == "me":
        if c.account["role"] != "distributor":
            raise ApiError(400, "invalid_id", "Name the distributor")
        return c.account["id"]
    return c.int_param("id")


DIST_VIEW = list(perms.FINANCE) + ["distributor"]


@route("GET", "/profits/<id>/statement", roles=DIST_VIEW)
def r_dist_statement(c):
    s = profits.statement(c.conn, c.account, _dist_id(c), c.q("from"), c.q("to"))
    if c.q("format") == "csv":
        return _csv_raw(profits.statement_csv(s), "distributor-statement-%s.csv" % s["distributor"]["code"])
    if c.q("format") == "html":
        return Raw(dist_docs.statement(s, db.get_settings(c.conn)))
    return s


@route("GET", "/profits/<id>/invoices", roles=DIST_VIEW)
def r_profit_invoices(c):
    return profits.documents(c.conn, c.account, _dist_id(c))


@route("POST", "/profits/<id>/invoices", roles=DIST_VIEW)
def r_profit_invoice_new(c):
    return profits.invoice_profit(c.conn, c.account, _dist_id(c), c.body.get("invoice_ids")), 201


@route("GET", "/profit-invoices/<id>/print", roles=DIST_VIEW)
def r_profit_invoice_print(c):
    return Raw(dist_docs.profit_invoice(profits.document(c.conn, c.account, c.int_param("id")), db.get_settings(c.conn)))


@route("POST", "/profit-invoices/<id>/void", roles=perms.FINANCE)
def r_profit_invoice_void(c):
    return profits.void_document(c.conn, c.account, c.int_param("id"))


@route("POST", "/expenses/<id>/link", roles=["admin"])
def r_expense_link(c):
    cid = c.body.get("container_id")
    return expenses.link(c.conn, c.account, c.int_param("id"), _need_int(cid) if cid is not None else None)


@route("GET", "/profits/me", roles=["distributor"])
def r_profits_me(c):
    return profits.detail(c.conn, c.account, c.account["id"])


@route("GET", "/profits/<id>", roles=perms.FINANCE)
def r_profit(c):
    return profits.detail(c.conn, c.account, c.int_param("id"))


@route("POST", "/profits/<id>/payouts", roles=perms.FINANCE)
def r_payout(c):
    return profits.payout(c.conn, c.account, c.int_param("id"), c.body), 201


# ---------------------------------------------------------------- cash-flow forecast
@route("GET", "/cashflow", roles=FINANCE_ROLES)
def r_cashflow(c):
    return cashflow.forecast(c.conn, c.q("weeks", 13), c.q("opening"), c.q("start"))


@route("GET", "/cashflow/csv", roles=FINANCE_ROLES)
def r_cashflow_csv(c):
    return _csv_raw(cashflow.forecast_csv(cashflow.forecast(c.conn, c.q("weeks", 13), c.q("opening"), c.q("start"))), "cashflow.csv")


@route("GET", "/cashflow/items", roles=FINANCE_ROLES)
def r_cf_items(c):
    return {"items": cashflow.items(c.conn)}


@route("POST", "/cashflow/items", roles=FINANCE_ROLES)
def r_cf_item_new(c):
    return cashflow.save_item(c.conn, c.account, c.body), 201


@route("PUT", "/cashflow/items/<id>", roles=FINANCE_ROLES)
def r_cf_item_save(c):
    return cashflow.save_item(c.conn, c.account, c.body, c.int_param("id"))


@route("DELETE", "/cashflow/items/<id>", roles=FINANCE_ROLES)
def r_cf_item_del(c):
    return cashflow.delete_item(c.conn, c.account, c.int_param("id"))


# ---------------------------------------------------------------- integrations: API keys, BI datasets, sensors, accounting exports
@route("GET", "/bi/<name>", public=True)
def r_bi(c):
    integrations.authenticate(c.conn, c.headers.get("Authorization"), "bi")
    data = integrations.dataset(c.conn, c.params["name"], c.q("since"), c.q("limit"))
    if c.q("format") == "csv":
        return Raw(integrations.to_csv(data), "text/csv; charset=utf-8")
    return {"dataset": c.params["name"], "count": len(data), "items": data}


@route("POST", "/ingest/temperature", public=True)
def r_ingest_temp(c):
    integrations.authenticate(c.conn, c.headers.get("Authorization"), "ingest")
    readings = c.body.get("readings")
    if readings is None and c.body.get("temp_c") is not None:
        readings = [c.body]
    return integrations.ingest_temperature(c.conn, readings), 201


@route("GET", "/integrations/keys", roles=["admin"])
def r_keys(c):
    return {"items": integrations.key_list(c.conn), "datasets": list(integrations.DATASETS)}


@route("POST", "/integrations/keys", roles=["admin"])
def r_key_new(c):
    return integrations.key_create(c.conn, c.account, c.body.get("name"), c.body.get("scopes")), 201


@route("DELETE", "/integrations/keys/<id>", roles=["admin"])
def r_key_del(c):
    return integrations.key_revoke(c.conn, c.account, c.int_param("id"))


@route("GET", "/integrations/data-quality", roles=FINANCE_ROLES)
def r_dq(c):
    return integrations.data_quality(c.conn)


@route("GET", "/integrations/export/<kind>", roles=FINANCE_ROLES)
def r_acc_export(c):
    kind, frm, to = c.params["kind"], c.q("from"), c.q("to")
    if kind == "xero-sales":
        return _csv_raw(integrations.xero_sales_csv(c.conn, frm, to, c.q("account", "200")), "xero-sales-invoices.csv")
    if kind == "xero-bills":
        return _csv_raw(integrations.xero_bills_csv(c.conn, frm, to, c.q("account", "300")), "xero-bills.csv")
    if kind == "quickbooks-sales":
        return _csv_raw(integrations.quickbooks_sales_csv(c.conn, frm, to), "quickbooks-invoices.csv")
    raise ApiError(404, "not_found", "Unknown export")


@route("GET", "/integrations/ubl/<id>", roles=FINANCE_ROLES)
def r_ubl(c):
    xml, code = integrations.ubl_invoice(c.conn, c.int_param("id"))
    return Raw(xml, "application/xml; charset=utf-8", 200, {"Content-Disposition": "attachment; filename=%s.xml" % code})


@route("GET", "/import/<kind>/template", roles=["admin"])
def r_import_template(c):
    return _csv_raw(importer.template(c.params["kind"]), "import-%s-template.csv" % c.params["kind"])


@route("POST", "/import/<kind>/preview", roles=["admin"])
def r_import_preview(c):
    return importer.preview(c.conn, c.params["kind"], c.body.get("csv"))


@route("POST", "/import/<kind>/apply", roles=["admin"])
def r_import_apply(c):
    return importer.apply(c.conn, c.account, c.params["kind"], c.body.get("csv")), 201


@route("GET", "/vehicles", roles=["admin", "warehouse", "driver"])
def r_vehicles(c):
    return deliveries.list_vehicles(c.conn, c.q("all") == "1")


# ============================ containers & costing ============================
@route("GET", "/admin/containers", roles=["admin"])
def r_containers(c):
    return containers.list_all(c.conn)


@route("POST", "/admin/containers/preview", roles=["admin"])
def r_container_preview(c):
    return containers.preview(c.conn, c.body)


@route("POST", "/admin/containers", roles=["admin"])
def r_container_create(c):
    return (containers.save(c.conn, c.account, c.body), 201)


@route("GET", "/admin/containers/<id>", roles=["admin"])
def r_container_get(c):
    return containers.get(c.conn, c.int_param("id"))


@route("PUT", "/admin/containers/<id>", roles=["admin"])
def r_container_update(c):
    return containers.save(c.conn, c.account, c.body, c.int_param("id"))


@route("DELETE", "/admin/containers/<id>", roles=["admin"])
def r_container_delete(c):
    return containers.delete(c.conn, c.account, c.int_param("id"))


@route("POST", "/admin/containers/<id>/receive", roles=["admin"])
def r_container_receive(c):
    return containers.receive(c.conn, c.account, c.int_param("id"))


@route("POST", "/admin/containers/<id>/apply-prices", roles=["admin"])
def r_container_prices(c):
    return containers.apply_prices(c.conn, c.account, c.int_param("id"))


@route("GET", "/admin/containers/<id>/sheet", roles=["admin"])
def r_container_sheet(c):
    code, data = containers.sheet(c.conn, c.int_param("id"))
    return Raw(data, XLSX, 200, {"Content-Disposition": "attachment; filename=%s.xlsx" % code})


@route("GET", "/fx/rates", roles=perms.FINANCE)
def r_fx(c):
    return dict(fx.rates(c.conn), currencies=list(fx.CURRENCIES))


# ============================ expenses (photographed receipts) ============================
@route("GET", "/expenses", roles=perms.FINANCE)
def r_expenses(c):
    return expenses.listing(c.conn, c.q("status"), c.q("q"), c.q("container_id"))


@route("GET", "/expenses/meta", roles=perms.FINANCE)
def r_expense_meta(c):
    return expenses.meta(c.conn)


@route("POST", "/expenses/parse", roles=perms.FINANCE)
def r_expense_parse(c):
    return expenses.parse_text(c.body.get("text"))


@route("POST", "/expenses", roles=perms.FINANCE)
def r_expense_new(c):
    return expenses.save(c.conn, c.account, c.body), 201


@route("POST", "/expenses/export", roles=perms.FINANCE)
def r_expense_export(c):
    return expenses.export_create(c.conn, c.account), 201


@route("GET", "/expenses/export/<id>", roles=perms.FINANCE)
def r_expense_export_file(c):
    xlsx = c.q("format") == "xlsx"
    code, data = expenses.export_file(c.conn, c.int_param("id"), "xlsx" if xlsx else "csv")
    return Raw(data, XLSX if xlsx else "text/csv; charset=utf-8", 200, {"Content-Disposition": "attachment; filename=expenses-%s.%s" % (code, "xlsx" if xlsx else "csv")})


@route("GET", "/expenses/<id>", roles=perms.FINANCE)
def r_expense(c):
    return expenses.get(c.conn, c.int_param("id"))


@route("PUT", "/expenses/<id>", roles=perms.FINANCE)
def r_expense_save(c):
    return expenses.save(c.conn, c.account, c.body, c.int_param("id"))


@route("GET", "/expenses/<id>/file", roles=perms.FINANCE)
def r_expense_file(c):
    mime, data = expenses.file_of(c.conn, c.int_param("id"))
    return Raw(data, mime, 200, {"Content-Disposition": "inline"})


@route("POST", "/expenses/<id>/approve", roles=["admin"])
def r_expense_approve(c):
    return expenses.approve(c.conn, c.account, c.int_param("id"))


@route("POST", "/expenses/<id>/reject", roles=["admin"])
def r_expense_reject(c):
    return expenses.reject(c.conn, c.account, c.int_param("id"), c.body.get("reason"))


@route("POST", "/expenses/<id>/void", roles=["admin"])
def r_expense_void(c):
    return expenses.void(c.conn, c.account, c.int_param("id"))


@route("GET", "/admin/costing", roles=perms.FINANCE)
def r_costing(c):
    try:
        days = min(max(int(c.q("days", "30")), 1), 730)
    except ValueError:
        days = 30
    return reports.margins(c.conn, days)


# ============================ orders ============================
@route("POST", "/reservations", roles=["admin", "distributor"])
def r_create_reservation(c):
    res = orders.create_reservation(c.conn, c.account, c.body.get("customer_id"), c.body.get("items"),
                                    c.body.get("note"), c.idem, bool(c.body.get("override_credit")), c.body.get("charges"), c.body.get("request_id"))
    return (res, 200 if res["replayed"] else 201)


@route("GET", "/reservations")
def r_list_reservations(c):
    return orders.list_orders(c.conn, c.account, c.q("status"), c.q("q"))


@route("GET", "/reservations/<id>")
def r_get_reservation(c):
    return orders.get_order(c.conn, c.int_param("id"), c.account)


@route("PUT", "/reservations/<id>/pricing", roles=["admin", "distributor"])
def r_order_pricing(c):
    return orders.update_pricing(c.conn, c.account, c.int_param("id"), c.body.get("items") or [], c.body.get("charges"), bool(c.body.get("override_credit")))


@route("POST", "/reservations/<id>/convert-to-invoice", roles=["admin", "distributor"])
def r_convert(c):
    return orders.convert_to_invoice(c.conn, c.account, c.int_param("id"))


@route("POST", "/reservations/<id>/cancel", roles=["admin", "distributor"])
def r_cancel(c):
    return orders.cancel_reservation(c.conn, c.account, c.int_param("id"))


@route("GET", "/backorders")
def r_backorders(c):
    return orders.list_backorders(c.conn, c.account, c.q("status"))


@route("POST", "/backorders/<id>/cancel", roles=["admin", "distributor"])
def r_cancel_backorder(c):
    return orders.cancel_backorder(c.conn, c.account, c.int_param("id"))


# ============================ invoices ============================
@route("GET", "/invoices")
def r_invoices(c):
    return billing.list_invoices(c.conn, c.account, c.q("status"), c.q("q"))


@route("GET", "/invoices/<id>")
def r_invoice(c):
    return billing.get_invoice(c.conn, c.int_param("id"), c.account)


@route("PATCH", "/invoices/<id>", roles=perms.FINANCE)
def r_invoice_edit(c):
    return billing.update_invoice(c.conn, c.account, c.int_param("id"), c.body)


@route("GET", "/invoices/<id>/print")
def r_invoice_print(c):
    if c.q("copy") == "internal":
        if c.account["role"] not in perms.FINANCE:
            raise ApiError(403, "forbidden", "The internal copy is for the office only")
        return Raw(exports.invoice_internal_html(billing.internal(c.conn, c.account, c.int_param("id")), db.get_settings(c.conn)))
    inv = billing.get_invoice(c.conn, c.int_param("id"), c.account)
    did = c.conn.execute("SELECT distributor_id FROM invoices WHERE id=?", (inv["id"],)).fetchone()[0]
    dist = db.one(c.conn.execute("SELECT * FROM accounts WHERE id=?", (did,))) if did else None
    if c.q("copy") == "distributor":
        if not dist or not (c.account["role"] in perms.FINANCE or c.account["id"] == did):
            raise ApiError(403, "forbidden", "This copy is for the office and the distributor")
        billing.after_credits(c.conn, inv)
        return Raw(dist_docs.distributor_invoice(inv, dist, db.get_settings(c.conn)))
    inv["distributor_name"] = (dist["business_name"] or dist["name"]) if dist else None
    return Raw(exports.invoice_html(inv, db.get_settings(c.conn)))


@route("POST", "/admin/invoices/<id>/credit-notes", roles=perms.FINANCE)
def r_credit_note(c):
    return (billing.create_credit_note(c.conn, c.account, c.int_param("id"), c.body.get("items"), c.body.get("reason"),
                                       bool(c.body.get("restock")), c.body.get("note"), c.body.get("charge_ids")), 201)


@route("GET", "/credit-notes")
def r_credit_notes(c):
    return billing.list_credit_notes(c.conn, c.account)


@route("GET", "/credit-notes/<id>/print")
def r_credit_note_print(c):
    return Raw(exports.credit_note_html(billing.get_credit_note(c.conn, c.int_param("id"), c.account), db.get_settings(c.conn)))


@route("POST", "/invoices/<id>/payments", roles=perms.FINANCE)
def r_payment(c):
    res = billing.record_payment(c.conn, c.account, c.int_param("id"), c.body.get("amount_p"), c.body.get("method") or "bank_transfer",
                                 c.body.get("reference"), c.body.get("note"), c.idem)
    return (res, 200 if res["replayed"] else 201)


@route("POST", "/invoices/<id>/refunds", roles=perms.FINANCE)
def r_refund(c):
    res = billing.refund(c.conn, c.account, c.int_param("id"), c.body.get("amount_p"), c.body.get("method") or "bank_transfer", c.body.get("reference"), c.body.get("to_invoice"), c.idem)
    return (res, 200 if res["replayed"] else 201)


# ============================ accounts ============================
@route("GET", "/accounts", roles=["admin", "distributor", "accountant"])
def r_accounts(c):
    return accounts.list_accounts(c.conn, c.account, c.q("role"), c.q("status"), c.q("q"))


@route("POST", "/accounts", roles=["admin", "distributor"])
def r_create_account(c):
    return (accounts.create_account(c.conn, c.account, c.body), 201)


@route("PATCH", "/accounts/<id>", roles=["admin", "distributor"])
def r_update_account(c):
    return accounts.update_account(c.conn, c.account, c.int_param("id"), c.body)


@route("PATCH", "/admin/accounts/<id>/approve", roles=["admin"])
def r_approve(c):
    return accounts.approve(c.conn, c.account, c.int_param("id"))


@route("PATCH", "/admin/accounts/<id>/status", roles=["admin"])
def r_status(c):
    return accounts.set_status(c.conn, c.account, c.int_param("id"), c.body.get("status"))


@route("POST", "/admin/accounts/<id>/reset-password", roles=["admin"])
def r_reset_pw(c):
    return accounts.admin_reset_password(c.conn, c.account, c.int_param("id"))


@route("GET", "/accounts/<id>/hidden-products", roles=["admin", "distributor"])
def r_get_hidden(c):
    return accounts.hidden_products(c.conn, c.account, c.int_param("id"))


@route("GET", "/accounts/<id>/visibility", roles=["admin", "distributor"])
def r_visibility(c):
    """Everything the viewer may hide for this account + what is hidden now (drives the 'hidden products' dialog)."""
    aid = c.int_param("id")
    hidden = accounts.hidden_products(c.conn, c.account, aid)
    own_hidden = catalog.hidden_product_ids(c.conn, c.account) if c.account["role"] == "distributor" else set()
    prods = [p for p in rows(c.conn.execute(
        """SELECT p.id, p.sku, p.name, cat.slug AS category, cat.name_en AS category_en, cat.name_ar AS category_ar
           FROM products p JOIN categories cat ON cat.id=p.category_id WHERE p.active=1 AND p.root_id IS NULL ORDER BY cat.sort, p.sort, p.name"""))
        if p["id"] not in own_hidden]
    return {"hidden": hidden, "products": prods}


@route("PUT", "/accounts/<id>/hidden-products", roles=["admin", "distributor"])
def r_put_hidden(c):
    return accounts.set_hidden_products(c.conn, c.account, c.int_param("id"), c.body.get("product_ids") or [])


# ============================ notifications / dashboard ============================
@route("GET", "/notifications")
def r_notifications(c):
    where = "account_id=?" + (" AND read_at IS NULL" if c.q("unread") else "")
    items = rows(c.conn.execute("SELECT * FROM notifications WHERE %s ORDER BY id DESC LIMIT 100" % where, (c.account["id"],)))
    for n in items:
        n["payload"] = json.loads(n["payload"] or "{}")
    unread = one(c.conn.execute("SELECT COUNT(*) n FROM notifications WHERE account_id=? AND read_at IS NULL", (c.account["id"],)))["n"]
    return {"items": items, "unread": unread}


@route("PATCH", "/notifications/<id>/read")
def r_read(c):
    c.conn.execute("UPDATE notifications SET read_at=? WHERE id=? AND account_id=? AND read_at IS NULL",
                   (db.now_iso(), c.int_param("id"), c.account["id"]))
    return {"ok": True}


@route("POST", "/notifications/read-all")
def r_read_all(c):
    c.conn.execute("UPDATE notifications SET read_at=? WHERE account_id=? AND read_at IS NULL", (db.now_iso(), c.account["id"]))
    return {"ok": True}


@route("GET", "/dashboard")
def r_dashboard(c):
    return reports.dashboard(c.conn, c.account)


# ============================ dev tools ============================
def _dev_only(c):
    if not DEV:
        raise ApiError(404, "not_found", "Not found")


@route("POST", "/dev/run-cron", roles=["admin"])
def r_dev_cron(c):
    _dev_only(c)
    return cron.run_once(c.conn)


@route("POST", "/dev/age-reservation", roles=["admin"])
def r_dev_age(c):
    _dev_only(c)
    rid, hours = _need_int(c.body.get("id")), _need_int(c.body.get("hours") or 24)
    with tx(c.conn):
        c.conn.execute(
            "UPDATE reservations SET expires_at=strftime('%Y-%m-%dT%H:%M:%SZ', datetime(expires_at, ?)) "
            "WHERE id=? AND expires_at IS NOT NULL", ("-%d seconds" % int(hours * 3600), rid))
    return orders.get_order(c.conn, rid)


@route("POST", "/dev/age-invoice", roles=["admin"])
def r_dev_age_inv(c):
    _dev_only(c)
    iid, days = _need_int(c.body.get("id")), _need_int(c.body.get("days") or 30)
    with tx(c.conn):
        c.conn.execute("UPDATE invoices SET due_date=date(due_date, ?) WHERE id=?", ("-%d days" % days, iid))
    return billing.get_invoice(c.conn, iid)


@route("POST", "/dev/reset", roles=["admin"])
def r_dev_reset(c):
    _dev_only(c)
    seed.wipe(c.conn)
    seed.run(c.conn, demo=True)
    return Raw(json.dumps({"ok": True}), "application/json", 200, {"Set-Cookie": _cookie("", 0)})


# ============================ HTTP plumbing ============================
class Handler(BaseHTTPRequestHandler):
    server_version = "Topline"
    sys_version = ""

    def log_message(self, fmt, *args):
        if os.environ.get("TOPLINE_QUIET") != "1":
            sys.stderr.write("%s %s\n" % (self.command, self.path))

    def _send(self, status, body, ctype, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", (extra or {}).get("Cache-Control", "no-store"))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(self), microphone=(), geolocation=()")
        self.send_header("Content-Security-Policy", CSP)
        if PRODUCTION:
            self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        for k, v in (extra or {}).items():
            if k != "Cache-Control":
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status, data, extra=None):
        self._send(status, json.dumps(data, ensure_ascii=False).encode("utf8"), "application/json; charset=utf-8", extra)

    def _static(self, path):
        rel = "landing.html" if path in ("/", "") else path.lstrip("/")      # "/" is the public front page; the system itself lives at /app
        full = os.path.normpath(os.path.join(WEB, rel))
        if full.startswith(WEB) and rel.startswith("vendor/") and full.endswith(".js") and not os.path.isfile(full) and os.path.isfile(full + ".gz"):
            with open(full + ".gz", "rb") as f:              # big library files are stored compressed; every browser accepts gzip
                return self._send(200, f.read(), "text/javascript", {"Content-Encoding": "gzip", "Cache-Control": "public, max-age=31536000, immutable"})
        if not full.startswith(WEB) or not os.path.isfile(full):
            if "." in os.path.basename(rel):
                return self._json(404, {"error": {"code": "not_found", "message": "Not found"}})
            full = os.path.join(WEB, "index.html")        # /app, /app/ and any other page-like path: the single-page app
        with open(full, "rb") as f:
            data = f.read()
        ctype = "application/manifest+json" if full.endswith(".webmanifest") else (mimetypes.guess_type(full)[0] or "application/octet-stream")
        # versioned third-party files (receipt reader) never change under the same path, so the browser may keep them
        extra = {"Cache-Control": "public, max-age=31536000, immutable"} if rel.startswith("vendor/") else {"X-Robots-Tag": "noindex, nofollow"} if rel.rstrip("/") == "staff" else None      # the employees' door stays out of search engines
        self._send(200, data, ctype, extra)

    def _ip(self):
        if TRUST_PROXY:
            fwd = (self.headers.get("X-Forwarded-For") or "").split(",")[-1].strip()      # the entry our own proxy appended
            if fwd:
                return fwd
        return self.client_address[0]

    def _handle(self):
        url = urlparse(self.path)
        if url.path in ("/healthz", "/readyz"):
            return self._health(url.path)
        if PRODUCTION and TRUST_PROXY and self.headers.get("X-Forwarded-Proto") == "http":
            host = self.headers.get("Host", "")
            return self._send(308, b"", "text/plain", {"Location": "https://%s%s" % (host, self.path)})
        if re.fullmatch(r"/o/[A-Za-z0-9_-]{6,40}", url.path):      # short public link of an offer catalogue
            url = url._replace(path=API + "/public/offers/" + url.path[3:])
        if not url.path.startswith(API):
            if self.command not in ("GET", "HEAD"):
                return self._json(405, {"error": {"code": "method_not_allowed", "message": "Method not allowed"}})
            return self._static(url.path)
        conn = None
        try:
            ip = self._ip()
            now = time.time()
            hits = [t for t in _HITS.get(ip, []) if t > now - 60]
            if len(hits) >= RATE_PER_MIN:
                _HITS[ip] = hits
                raise ApiError(429, "rate_limited", "Too many requests, slow down")
            hits.append(now)
            _HITS[ip] = hits
            if len(_HITS) > 5000:
                for k in [k for k, v in _HITS.items() if not v or v[-1] < now - 60]:
                    _HITS.pop(k, None)
            length = int(self.headers.get("Content-Length") or 0)
            if length > 2_000_000:
                raise ApiError(413, "too_large", "Request too large")
            raw = self.rfile.read(length) if length else b""
            body = {}
            if raw:
                if "application/json" not in (self.headers.get("Content-Type") or ""):
                    raise ApiError(415, "json_required", "Send JSON")
                try:
                    body = json.loads(raw.decode("utf8"))
                except ValueError:
                    raise ApiError(400, "invalid_json", "Invalid JSON")
                if not isinstance(body, dict):
                    raise ApiError(400, "invalid_json", "JSON object expected")
            matched = path_known = None
            for method, rx, roles, public, fn in ROUTES:
                m = rx.match(url.path)
                if m:
                    path_known = True
                    if method == self.command:
                        matched = (rx, roles, public, fn, m.groupdict())
                        break
            if not matched:
                raise ApiError(405 if path_known else 404, "not_found", "No such endpoint")
            _, roles, public, fn, params = matched
            conn = db.connect()
            account = None
            if not public:
                cookie = SimpleCookie(self.headers.get("Cookie", ""))
                account = auth.account_for_token(conn, cookie["sid"].value if "sid" in cookie else None)
                if not account:
                    raise ApiError(401, "unauthenticated", "Please sign in")
                if roles and account["role"] not in roles:
                    raise ApiError(403, "forbidden", "Your role cannot do this")
                if not roles and account["role"] in perms.STAFF and not perms.staff_may(account["role"], self.command, url.path[len(API):]):
                    raise ApiError(403, "forbidden", "Your role cannot do this")
            ctx = Ctx(conn, account, params, parse_qs(url.query), body, self.headers, ip)
            ctx.raw = raw
            result = fn(ctx)
            if isinstance(result, Raw):
                return self._send(result.status, result.body, result.ctype, result.headers)
            status = 200
            if isinstance(result, tuple):
                result, status = result
            self._json(status, result)
        except ApiError as err:
            self._json(err.status, {"error": dict({"code": err.code, "message": err.message}, **err.extra)})
        except (AttributeError, TypeError, KeyError) as err:    # wrongly-typed values in a request body, not a server fault
            if not locals().get("body"):
                traceback.print_exc()
                return self._json(500, {"error": {"code": "server_error", "message": "Unexpected server error"}})
            traceback.print_exc()
            self._json(400, {"error": {"code": "invalid_input", "message": "A value in the request has the wrong type"}})
        except OverflowError:                              # a number too large for SQLite anywhere in the body
            self._json(400, {"error": {"code": "number_too_large", "message": "A number in the request is too large"}})
        except Exception:
            traceback.print_exc()
            self._json(500, {"error": {"code": "server_error", "message": "Unexpected server error"}})
        finally:
            if conn:
                conn.close()

    def _health(self, path):
        """/healthz: the process is up. /readyz: the database answers and migrations are applied."""
        if path == "/healthz":
            return self._json(200, {"status": "ok", "uptime_s": int(time.time() - START_TIME)})
        try:
            conn = db.connect()
            try:
                conn.execute("SELECT 1").fetchone()
                v = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
            finally:
                conn.close()
            return self._json(200, {"status": "ready", "schema": v})
        except Exception:
            return self._json(503, {"status": "unavailable"})

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = _handle


class _Server(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR lets a second process share a busy port, so keep it off there.
    allow_reuse_address = os.name != "nt"
    request_queue_size = 128                      # the default of 5 turns people away when many connect in the same moment

    def handle_error(self, request, client_address):
        """A browser that navigates away or goes offline mid-download is normal; do not print a traceback for it."""
        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def make_server(host="127.0.0.1", port=8080, tries=50):
    """Bind to `port`, or to the nearest free port above it (busy, or blocked/reserved by the OS)."""
    srv, last = None, None
    for p in range(port, port + max(1, tries)):
        if p > 65535:
            break
        try:
            srv = _Server((host, p), Handler)
            if p != port:
                print("Port %d is not available - using %d instead." % (port, p))
            break
        except OSError as ex:  # EADDRINUSE / WinError 10048 / WinError 10013 (access forbidden or reserved range)
            last = ex
    if srv is None:
        raise last or OSError("no free port found from %d" % port)
    cert, key = os.environ.get("TOPLINE_TLS_CERT"), os.environ.get("TOPLINE_TLS_KEY")
    if cert and key:
        import ssl
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(cert, key)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    return srv


def production_checks(conn=None):
    """Refuse to run in production with anything that is only meant for development. Returns a list of problems."""
    bad = []
    if os.environ.get("TOPLINE_DEMO") == "1":
        bad.append("TOPLINE_DEMO=1 loads demo accounts with published passwords")
    if os.environ.get("TOPLINE_DEV") == "1":
        bad.append("TOPLINE_DEV=1 enables development tools")
    if conn is not None:
        if conn.execute("SELECT 1 FROM accounts WHERE lower(email) LIKE '%@topline.test'").fetchone():
            bad.append("the database still holds demo accounts (@topline.test) - start from an empty database")
    return bad


def init_db():
    conn = db.connect()
    db.migrate(conn)
    if PRODUCTION:
        bad = production_checks(conn)
        email, pw = os.environ.get("TOPLINE_ADMIN_EMAIL", ""), os.environ.get("TOPLINE_ADMIN_PASSWORD", "")
        has_admin = conn.execute("SELECT 1 FROM accounts WHERE role='admin'").fetchone()
        if not has_admin:
            if not email or "@" not in email or len(pw) < 12:
                bad.append("first start needs TOPLINE_ADMIN_EMAIL and TOPLINE_ADMIN_PASSWORD (12+ characters)")
            elif not bad:
                seed.ensure_admin(conn, email, pw)
        if bad:
            sys.stderr.write("Refusing to start in production mode:\n  - " + "\n  - ".join(bad) + "\n")
            sys.exit(2)
        seed.run(conn, demo=False)
    else:
        seed.run(conn, demo=os.environ.get("TOPLINE_DEMO", "1") != "0")
    conn.close()


def main():
    port = int(os.environ.get("PORT", "8080"))
    init_db()
    cron.start(60)
    srv = make_server(os.environ.get("HOST", "127.0.0.1"), port)
    port = srv.server_address[1]
    if PRODUCTION:
        print("Topline (production) listening on %s:%d" % (os.environ.get("HOST", "127.0.0.1"), port))
    else:
        print("Topline Wholesale dev server: http://localhost:%d  (Ctrl+C to stop)" % port)
        print("Demo logins:  admin@topline.test / Admin123!   dist1@topline.test / Dist123!   cust1@topline.test / Cust123!")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")


if __name__ == "__main__":
    main()
