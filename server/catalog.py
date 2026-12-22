"""Products, effective prices, visibility rules and catalog export data."""
from db import ApiError, MAX_LINE_QTY, whole, now_iso, rows, today


# ---- visibility -----------------------------------------------------------
def hidden_product_ids(conn, account):
    """Products hidden for this account. A customer also inherits the hidden list of the
    distributor who created it (so a distributor's catalog rules cascade to their customers)."""
    ids = {r[0] for r in conn.execute(
        "SELECT product_id FROM product_visibility_rules WHERE account_id=? AND is_hidden=1", (account["id"],))}
    parent = account["created_by_id"]
    if account["role"] == "customer" and parent:
        p = conn.execute("SELECT role FROM accounts WHERE id=?", (parent,)).fetchone()
        if p and p["role"] == "distributor":
            ids |= {r[0] for r in conn.execute(
                "SELECT product_id FROM product_visibility_rules WHERE account_id=? AND is_hidden=1", (parent,))}
    return ids


# ---- pricing --------------------------------------------------------------
def active_rules(conn, account, day=None):
    """All price rules that apply today to this account, grouped by product id."""
    day = day or today()
    cur = conn.execute(
        """SELECT * FROM price_rules
           WHERE (valid_from IS NULL OR valid_from<=?) AND (valid_to IS NULL OR valid_to>=?)
             AND (account_id=? OR (account_id IS NULL AND (role_scope IS NULL OR role_scope=?)))""",
        (day, day, account["id"], account["role"]),
    )
    out = {}
    for r in rows(cur):
        out.setdefault(r["product_id"], []).append(r)
    return out


def effective_price(base_price_p, rules, qty=1):
    """Order of precedence: account-specific rule > role-wide rule > base price.
    Inside the same level the highest quantity threshold that the order reaches wins."""
    ok = [r for r in rules if r["min_qty"] <= qty]
    if not ok:
        return {"unit_price_p": base_price_p, "source": "base", "rule_id": None, "label": None}
    ok.sort(key=lambda r: (0 if r["account_id"] else 1, -r["min_qty"], r["unit_price_p"]))
    r = ok[0]
    return {"unit_price_p": r["unit_price_p"], "source": "account" if r["account_id"] else "role",
            "rule_id": r["id"], "label": r["label"]}


def price_tiers(base_price_p, rules):
    """Quantity breaks worth showing: [(min_qty, unit_price_p)] where price improves."""
    qs = sorted({r["min_qty"] for r in rules if r["min_qty"] > 1})
    tiers, last = [], effective_price(base_price_p, rules, 1)["unit_price_p"]
    for q in qs:
        p = effective_price(base_price_p, rules, q)["unit_price_p"]
        if p < last:
            tiers.append({"min_qty": q, "unit_price_p": p})
            last = p
    return tiers


# ---- product views --------------------------------------------------------
def availability(available, min_level=0):
    if available <= 0:
        return "on_request"
    if available <= max(min_level, 0):
        return "low"
    return "in_stock"


def list_products(conn, viewer, target=None, show_stock=False, include_hidden=False):
    """Catalogue as `target` account sees it (defaults to viewer). Hidden and inactive items are removed."""
    target = target or viewer
    hidden = set() if include_hidden else hidden_product_ids(conn, target)
    if viewer["role"] == "distributor" and target["id"] != viewer["id"]:
        hidden |= hidden_product_ids(conn, viewer)
    rules = active_rules(conn, target)
    cur = conn.execute(
        """SELECT p.*, c.slug AS category_slug, c.name_en AS category_en, c.name_ar AS category_ar,
                  c.group_slug, c.sort AS category_sort,
                  b.on_hand, b.reserved, b.backordered, b.min_level
           FROM products p JOIN categories c ON c.id=p.category_id
           LEFT JOIN inventory_balances b ON b.product_id=p.id
           WHERE p.active=1 ORDER BY c.sort, p.sort, p.name""")
    out = []
    for p in rows(cur):
        if p["id"] in hidden:
            continue
        r = rules.get(p["id"], [])
        price = effective_price(p["base_price_p"], r, 1)
        avail = max((p["on_hand"] or 0) - (p["reserved"] or 0), 0)
        item = {
            "id": p["id"], "sku": p["sku"], "name": p["name"], "name_ar": p["name_ar"],
            "category": p["category_slug"], "category_en": p["category_en"], "category_ar": p["category_ar"],
            "group": p["group_slug"], "pack_desc": p["pack_desc"], "units_per_carton": p["units_per_carton"],
            "sale_unit": p["sale_unit"], "min_order_qty": p["min_order_qty"], "image": p["image"],
            "vat_rate": p["vat_rate"], "unit_price_p": price["unit_price_p"], "price_source": price["source"],
            "price_label": price["label"], "tiers": price_tiers(p["base_price_p"], r),
            "availability": availability(avail, p["min_level"] or 0),
        }
        if show_stock:
            item.update(available=avail, on_hand=p["on_hand"] or 0, reserved=p["reserved"] or 0,
                        backordered=p["backordered"] or 0)
        out.append(item)
    return out


def categories(conn):
    return rows(conn.execute("SELECT * FROM categories ORDER BY sort"))


def price_for(conn, account, product_id, qty, rules_cache=None):
    """Effective unit price + vat for one product (used when an order is placed)."""
    p = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    if not p:
        raise ApiError(404, "product_not_found", "Unknown product %s" % product_id)
    rules = (rules_cache if rules_cache is not None else active_rules(conn, account)).get(product_id, [])
    price = effective_price(p["base_price_p"], rules, qty)
    return p, price


# ---- admin product management ---------------------------------------------
def admin_products(conn):
    return rows(conn.execute(
        """SELECT p.*, c.slug AS category_slug, c.name_en AS category_en, c.name_ar AS category_ar,
                  b.on_hand, b.reserved, b.backordered,
                  (SELECT COUNT(*) FROM price_rules r WHERE r.product_id=p.id) AS rule_count
           FROM products p JOIN categories c ON c.id=p.category_id
           LEFT JOIN inventory_balances b ON b.product_id=p.id
           ORDER BY c.sort, p.sort, p.name"""))


PRODUCT_FIELDS = ("name", "name_ar", "pack_desc", "units_per_carton", "sale_unit", "units_per_pallet",
                  "base_price_p", "vat_rate", "cost_p", "min_order_qty", "notes", "active", "image")


def _int_or_none(v):
    return None if v in (None, "") else whole(v)


def save_product(conn, data, product_id=None):
    try:
        name = data.get("name")
        name = name.strip() if isinstance(name, str) else ""
        if not name:
            raise ApiError(400, "name_required", "Product name is required")
        vals = {
            "name": name, "name_ar": data.get("name_ar") or None, "pack_desc": data.get("pack_desc") or None,
            "units_per_carton": _int_or_none(data.get("units_per_carton")),
            "sale_unit": data.get("sale_unit") or "carton",
            "units_per_pallet": _int_or_none(data.get("units_per_pallet")),
            "base_price_p": whole(data.get("base_price_p")),
            "vat_rate": whole(data.get("vat_rate") or 0), "cost_p": _int_or_none(data.get("cost_p")),
            "min_order_qty": max(whole(data.get("min_order_qty") or 1), 1), "notes": data.get("notes") or None,
            "active": 1 if data.get("active", 1) in (1, True, "1") else 0, "image": data.get("image") or None,
        }
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_number", "Invalid number in product data")
    if not 0 <= vals["base_price_p"] <= 10 ** 9:
        raise ApiError(400, "invalid_price", "Price must be between 0 and 10,000,000.00")
    if not 0 <= vals["vat_rate"] <= 100:
        raise ApiError(400, "invalid_vat", "VAT rate must be between 0 and 100")
    for k in ("units_per_carton", "units_per_pallet", "cost_p"):
        if vals[k] is not None and not 0 <= vals[k] <= 10 ** 9:
            raise ApiError(400, "invalid_number", "%s is out of range" % k)
    if vals["min_order_qty"] > MAX_LINE_QTY:
        raise ApiError(400, "invalid_number", "min_order_qty is out of range")
    if product_id:
        sets = ",".join("%s=?" % k for k in vals)
        conn.execute("UPDATE products SET %s WHERE id=?" % sets, list(vals.values()) + [product_id])
        return product_id
    cat = conn.execute("SELECT id FROM categories WHERE slug=? OR id=?",
                       (data.get("category"), data.get("category_id") or -1)).fetchone()
    if not cat:
        raise ApiError(400, "category_required", "Unknown category")
    sku = (data.get("sku") or "").strip().upper()
    if not sku:
        raise ApiError(400, "sku_required", "SKU is required")
    if conn.execute("SELECT 1 FROM products WHERE sku=?", (sku,)).fetchone():
        raise ApiError(409, "sku_exists", "SKU already exists")
    cols = ["sku", "category_id", "created_at"] + list(vals)
    cur = conn.execute("INSERT INTO products(%s) VALUES(%s)" % (",".join(cols), ",".join("?" * len(cols))),
                       [sku, cat["id"], now_iso()] + list(vals.values()))
    conn.execute("INSERT INTO inventory_balances(product_id) VALUES(?)", (cur.lastrowid,))
    return cur.lastrowid


def get_rules(conn, product_id):
    return rows(conn.execute(
        """SELECT r.*, a.name AS account_name FROM price_rules r LEFT JOIN accounts a ON a.id=r.account_id
           WHERE product_id=? ORDER BY r.account_id IS NULL, r.role_scope, r.min_qty""", (product_id,)))


def replace_rules(conn, product_id, rules):
    out = []
    if not isinstance(rules, list):
        raise ApiError(400, "invalid_rule", "rules must be a list")
    if not conn.execute("SELECT 1 FROM products WHERE id=?", (product_id,)).fetchone():
        raise ApiError(404, "product_not_found", "Product not found")
    for r in rules:
        if not isinstance(r, dict):
            raise ApiError(400, "invalid_rule", "Each price rule must be an object")
        try:
            min_qty = max(whole(r.get("min_qty") or 1), 1)
            price = whole(r["unit_price_p"])
            if not 0 <= price <= 10 ** 9 or min_qty > 10 ** 6:
                raise ValueError("range")
            acc = _int_or_none(r.get("account_id"))
        except (KeyError, TypeError, ValueError):
            raise ApiError(400, "invalid_rule", "Each price rule needs a numeric price")
        scope = r.get("role_scope") or None
        if scope not in (None, "distributor", "customer"):
            raise ApiError(400, "invalid_rule", "Unknown role scope")
        vf, vt = r.get("valid_from") or None, r.get("valid_to") or None
        if vf and vt and vf > vt:
            raise ApiError(400, "invalid_rule", "valid_from is after valid_to")
        out.append((product_id, acc, None if acc else scope, min_qty, price, vf, vt, r.get("label") or None, now_iso()))
    conn.execute("DELETE FROM price_rules WHERE product_id=?", (product_id,))
    conn.executemany(
        """INSERT INTO price_rules(product_id,account_id,role_scope,min_qty,unit_price_p,valid_from,valid_to,label,created_at)
           VALUES(?,?,?,?,?,?,?,?,?)""", out)
