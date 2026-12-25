"""Products, effective prices, visibility rules and catalog export data."""
from db import ApiError, MAX_LINE_QTY, admin_ids, get_setting, log_event, notify_many, now_iso, rows, today, tx, whole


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
def active_rules(conn, account, day=None, offers=True):
    """All price rules that apply today to this account, grouped by product id. Customers also get the lines of running offers."""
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
    if offers and account["role"] == "customer":
        for r in conn.execute(
                """SELECT i.product_id, i.price_p, i.min_qty, o.title FROM offer_items i JOIN offers o ON o.id=i.offer_id JOIN accounts w ON w.id=o.owner_id
                   WHERE o.status='active' AND o.valid_from<=? AND o.valid_to>=? AND w.status='active'
                     AND (w.role='admin' OR w.id=(SELECT created_by_id FROM accounts WHERE id=?))""", (day, day, account["id"])):
            out.setdefault(r["product_id"], []).append({"id": None, "account_id": None, "min_qty": r["min_qty"], "unit_price_p": r["price_p"], "label": r["title"], "offer": True})
    return out


def effective_price(base_price_p, rules, qty=1):
    """Order of precedence: account-specific rule > role-wide rule > base price.
    Inside the same level the highest quantity threshold that the order reaches wins.
    A running offer replaces the result only when it is cheaper."""
    offers = [r for r in rules if r.get("offer") and r["min_qty"] <= qty]
    if offers:
        normal, best = effective_price(base_price_p, [r for r in rules if not r.get("offer")], qty), min(offers, key=lambda r: r["unit_price_p"])
        return normal if normal["unit_price_p"] <= best["unit_price_p"] else {"unit_price_p": best["unit_price_p"], "source": "offer", "rule_id": None, "label": best["label"]}
    ok = [r for r in rules if r["min_qty"] <= qty and not r.get("offer")]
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
    import inventory
    outside = viewer["role"] == "customer"                                  # staff and distributors always see dates; customers when the administrator allows it
    near = inventory.expiry_map(conn) if not outside or get_setting(conn, "show_expiry_customers", "0") == "1" else {}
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
        exp = near.get(p["id"])
        if exp and not (outside and exp["expiry_state"] == "expired"):
            item.update({"expiry_date": exp["expiry_date"]} if outside else exp)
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
    import inventory
    near = inventory.expiry_map(conn)
    return [dict(p, own_expiry_date=p["expiry_date"], **near.get(p["id"], inventory.NO_EXPIRY)) for p in rows(conn.execute(
        """SELECT p.*, c.slug AS category_slug, c.name_en AS category_en, c.name_ar AS category_ar,
                  b.on_hand, b.reserved, b.backordered,
                  (SELECT COUNT(*) FROM price_rules r WHERE r.product_id=p.id) AS rule_count
           FROM products p JOIN categories c ON c.id=p.category_id
           LEFT JOIN inventory_balances b ON b.product_id=p.id
           ORDER BY c.sort, p.sort, p.name"""))]


# What one "unit" of a product is when it is sold: code -> (English, Arabic). Quantities are whole numbers of this unit.
SALE_UNITS = {"carton": ("carton", "كرتون"), "sack": ("sack", "كيس"), "box": ("box", "علبة"), "piece": ("piece", "قطعة"), "kg": ("kg", "كيلو"),
              "pack": ("pack", "باكت"), "dozen": ("dozen", "درزن"), "bundle": ("bundle", "ربطة"), "tray": ("tray", "صينية"), "bottle": ("bottle", "زجاجة"),
              "jar": ("jar", "برطمان"), "tin": ("tin", "تنكة"), "litre": ("litre", "لتر"), "pallet": ("pallet", "طبلية")}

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
    if vals["sale_unit"] not in SALE_UNITS:
        raise ApiError(400, "invalid_unit", "Unknown sale unit")
    import inventory
    if "expiry_date" in data:
        vals["expiry_date"] = inventory.parse_date(data["expiry_date"])
        if product_id:                                                     # a new date starts its own reminders
            conn.execute("UPDATE products SET expiry_notified_at=NULL, expired_notified_at=NULL WHERE id=? AND expiry_date IS NOT ?", (product_id, vals["expiry_date"]))
    if product_id:
        sets = ",".join("%s=?" % k for k in vals)
        old = conn.execute("SELECT cost_p FROM products WHERE id=?", (product_id,)).fetchone()
        conn.execute("UPDATE products SET %s WHERE id=?" % sets, list(vals.values()) + [product_id])
        if old:
            inventory.revalue_loose(conn, product_id, old[0])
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


# ---- what a distributor may change -----------------------------------------
DESCRIPTIVE = ("name", "name_ar", "pack_desc", "units_per_carton", "min_order_qty")


def _visible_product(conn, actor, product_id):
    p = conn.execute("SELECT * FROM products WHERE id=? AND active=1", (product_id,)).fetchone()
    if not p or (actor["role"] == "distributor" and product_id in hidden_product_ids(conn, actor)):
        raise ApiError(404, "product_not_found", "Product not found")
    return p


def edit_description(conn, actor, product_id, data):
    """Name, Arabic name, pack, pieces per carton, minimum order. Price, VAT, cost and visibility stay with the administrator
    because they apply to every distributor. Administrators are told what changed."""
    with tx(conn):
        p = _visible_product(conn, actor, product_id)
        vals = {}
        for k in ("name", "name_ar", "pack_desc"):
            if k in data:
                vals[k] = str(data[k] or "").strip()[:200] or None
        if "name" in vals and not vals["name"]:
            raise ApiError(400, "name_required", "Product name is required")
        try:
            if "units_per_carton" in data:
                vals["units_per_carton"] = _int_or_none(data["units_per_carton"])
            if "min_order_qty" in data:
                vals["min_order_qty"] = whole(data["min_order_qty"] or 1)
        except (TypeError, ValueError):
            raise ApiError(400, "invalid_number", "Invalid number in product data")
        for k in ("units_per_carton", "min_order_qty"):
            if vals.get(k) is not None and not 1 <= vals[k] <= MAX_LINE_QTY:
                raise ApiError(400, "invalid_number", "%s is out of range" % k)
        changed = {k: [p[k], v] for k, v in vals.items() if v != p[k]}
        if changed:
            conn.execute("UPDATE products SET %s WHERE id=?" % ",".join("%s=?" % k for k in changed), [v[1] for v in changed.values()] + [product_id])
            log_event(conn, actor["id"], "product.describe", "product", product_id, changes=changed)
            notify_many(conn, [a for a in admin_ids(conn) if a != actor["id"]], "product_edited", {"product": p["name"], "by": actor["business_name"] or actor["name"]}, "#/catalog")
    return {"id": product_id, "changed": sorted(changed)}


def _own_customers(conn, actor, distributors=False):
    if distributors:
        if actor["role"] != "admin":
            raise ApiError(403, "forbidden", "Only the administrator sets distributor prices")
        return rows(conn.execute("SELECT * FROM accounts WHERE role='distributor' AND status<>'suspended' ORDER BY COALESCE(business_name,name)"))
    where, args = ("", []) if actor["role"] == "admin" else (" AND created_by_id=?", [actor["id"]])
    return rows(conn.execute("SELECT * FROM accounts WHERE role='customer' AND status<>'suspended' AND email NOT LIKE 'walkin@%'" + where + " ORDER BY COALESCE(business_name,name)", args))


def customer_prices(conn, actor, product_id, distributors=False):
    """The price each of the actor's customers pays for one product, and the special price set for them (if any)."""
    p = _visible_product(conn, actor, product_id)
    out = []
    for cu in _own_customers(conn, actor, distributors):
        rules = active_rules(conn, cu).get(product_id, [])
        own = [r for r in rules if r["account_id"]]
        plain = [r for r in own if r["min_qty"] == 1 and not r["valid_from"] and not r["valid_to"]]
        out.append({"id": cu["id"], "code": cu["code"], "name": cu["business_name"] or cu["name"], "price_p": min(r["unit_price_p"] for r in plain) if plain else None,
                    "normal_p": effective_price(p["base_price_p"], [r for r in rules if not r["account_id"]], 1)["unit_price_p"],
                    "effective_p": effective_price(p["base_price_p"], rules, 1)["unit_price_p"], "other_rules": len(own) - len(plain)})
    floor = effective_price(p["base_price_p"], active_rules(conn, actor).get(product_id, []), 1)["unit_price_p"] if actor["role"] == "distributor" else 0
    return {"product": {k: p[k] for k in ("id", "sku", "sale_unit") + DESCRIPTIVE}, "floor_p": floor, "customers": out}


def set_customer_prices(conn, actor, product_id, prices, distributors=False):
    """prices: [{account_id, unit_price_p | null}]. Only the simple standing price of each listed customer is replaced; dated offers and
    quantity prices set by the administrator stay. A distributor cannot price below what the distributor pays."""
    if not isinstance(prices, list) or not all(isinstance(x, dict) for x in prices):
        raise ApiError(400, "invalid_rule", "prices must be a list")
    with tx(conn):
        cur = customer_prices(conn, actor, product_id, distributors)
        mine = {c["id"]: c for c in cur["customers"]}
        n = 0
        for x in prices:
            c = mine.get(x.get("account_id"))
            if not c:
                raise ApiError(403, "forbidden", "This customer does not belong to you")
            try:
                v = _int_or_none(x.get("unit_price_p"))
            except (TypeError, ValueError):
                raise ApiError(400, "invalid_price", "Invalid price")
            if v == c["price_p"]:
                continue
            if v is not None and not 0 < v <= 10 ** 9:
                raise ApiError(400, "invalid_price", "Invalid price")
            if v is not None and v < cur["floor_p"]:
                raise ApiError(409, "below_own_price", "The price for %s is below your own price" % c["name"], customer=c["name"])
            conn.execute("DELETE FROM price_rules WHERE product_id=? AND account_id=? AND min_qty=1 AND valid_from IS NULL AND valid_to IS NULL", (product_id, c["id"]))
            if v is not None:
                conn.execute("INSERT INTO price_rules(product_id,account_id,min_qty,unit_price_p,created_at) VALUES(?,?,1,?,?)", (product_id, c["id"], v, now_iso()))
            log_event(conn, actor["id"], "product.customer_price", "product", product_id, customer=c["id"], before_p=c["price_p"], after_p=v)
            n += 1
    out = dict(customer_prices(conn, actor, product_id, distributors), updated=n)
    if distributors and n:                 # customers who now pay less than their distributor does: the distributor cannot invoice them until this is corrected
        base = conn.execute("SELECT base_price_p FROM products WHERE id=?", (product_id,)).fetchone()[0]
        low = []
        for d in out["customers"]:
            for cu in rows(conn.execute("SELECT * FROM accounts WHERE role='customer' AND status='active' AND created_by_id=?", (d["id"],))):
                if effective_price(base, active_rules(conn, cu, offers=False).get(product_id, []), 1)["unit_price_p"] < d["effective_p"]:
                    low.append(cu["business_name"] or cu["name"])
        out["below"] = low
    return out
