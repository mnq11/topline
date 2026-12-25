"""Bulk price / pack-size sheet: export a template (blank or with the current values), read it back, preview the changes,
apply them. Blank cell = leave as is; "-" = clear (distributor price, tiers, pack size, pallet size, cost)."""
import base64
import csv
import io
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import catalog
import inventory
from db import ApiError, log_event, now_iso, rows, tx
from xlsxio import HEADER, INPUT, MONEY, NOTE, READONLY, TITLE, read_xlsx, write_xlsx

# key, header text, style, width
COLUMNS = [
    ("sku", "SKU", READONLY, 10), ("name", "Product", READONLY, 38), ("category", "Category", READONLY, 18),
    ("pack", "Pack", READONLY, 16), ("unit", "Sale unit", READONLY, 9),
    ("upc", "Units per carton", INPUT, 11), ("price", "Customer price £ (ex VAT)", MONEY, 14),
    ("dist", "Distributor price £", MONEY, 13),
    ("t1q", "Tier 1 from qty", INPUT, 9), ("t1p", "Tier 1 price £", MONEY, 10),
    ("t2q", "Tier 2 from qty", INPUT, 9), ("t2p", "Tier 2 price £", MONEY, 10),
    ("vat", "VAT %", INPUT, 7), ("moq", "Min order qty", INPUT, 9), ("pallet", "Units per pallet", INPUT, 9),
    ("cost", "Cost £ (landed)", MONEY, 11), ("minlvl", "Min stock level", INPUT, 9), ("active", "Active (1/0)", INPUT, 8),
]
KEYS = [c[0] for c in COLUMNS]


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


HEADER_KEYS = {_norm(c[1]): c[0] for c in COLUMNS}
HEADER_KEYS.update({"customerprice": "price", "pricegbp": "price", "pricegbpexvat": "price", "price": "price",
                    "distributorprice": "dist", "unitspercarton": "upc", "vat": "vat", "vatrate": "vat",
                    "minorderqty": "moq", "unitsperpallet": "pallet", "costlanded": "cost", "cost": "cost",
                    "minstocklevel": "minlvl", "minlevel": "minlvl", "active": "active"})


# ---- current data ----------------------------------------------------------
def _current(conn):
    cur = {}
    for p in rows(conn.execute(
            """SELECT p.*, c.name_en AS category_en, COALESCE(b.min_level,0) AS min_level FROM products p
               JOIN categories c ON c.id=p.category_id LEFT JOIN inventory_balances b ON b.product_id=p.id
               ORDER BY c.sort, p.sort, p.name""")):
        p["dist_p"], p["tiers"] = None, []
        cur[p["sku"]] = p
    by_id = {p["id"]: p for p in cur.values()}
    for r in rows(conn.execute(
            """SELECT * FROM price_rules WHERE account_id IS NULL AND valid_from IS NULL AND valid_to IS NULL
               ORDER BY product_id, min_qty""")):
        p = by_id.get(r["product_id"])
        if not p:
            continue
        if r["role_scope"] == "distributor" and r["min_qty"] == 1:
            p["dist_p"] = r["unit_price_p"]
        elif r["role_scope"] is None and r["min_qty"] > 1:
            p["tiers"].append([r["min_qty"], r["unit_price_p"]])
    return cur


def _pounds(p):
    return None if p is None else round(p / 100.0, 2)


def build_template(conn, blank=True):
    """blank=True: prices left empty (nothing to overwrite by accident); False: current values (to review / edit)."""
    cur = _current(conn)
    head = [(c[1], HEADER) for c in COLUMNS]
    body = []
    for p in cur.values():
        t = p["tiers"] + [[None, None]] * 2
        vals = {"sku": p["sku"], "name": p["name"], "category": p["category_en"], "pack": p["pack_desc"], "unit": p["sale_unit"],
                "upc": p["units_per_carton"], "vat": p["vat_rate"], "moq": p["min_order_qty"], "pallet": p["units_per_pallet"],
                "minlvl": p["min_level"], "active": p["active"], "cost": _pounds(p["cost_p"]) if not blank else None,
                "price": None if blank else _pounds(p["base_price_p"]), "dist": None if blank else _pounds(p["dist_p"]),
                "t1q": None if blank else t[0][0], "t1p": None if blank else _pounds(t[0][1]),
                "t2q": None if blank else t[1][0], "t2p": None if blank else _pounds(t[1][1])}
        if blank:      # keep stock/pack info that is not a price; drop the demo prices
            vals["active"] = p["active"]
        body.append([(vals[c[0]], c[2]) for c in COLUMNS])
    help_rows = [
        [("Topline — price & pack-size sheet", TITLE)], [],
        [("How to fill it in", HEADER)],
        [("Grey columns are for information only and are ignored on import. Yellow columns are yours to fill.", NOTE)],
        [("Prices are in pounds (GBP) per sale unit (carton / sack / box), excluding VAT. Write 12.50 or 12,50 — no currency symbol needed.", NOTE)],
        [("Customer price = the standard price. Distributor price = price for distributor accounts (optional).", NOTE)],
        [("Tier 1 / Tier 2 = quantity breaks for everyone, e.g. 10 cartons → £12.80 and 40 cartons → £12.15. If you fill any tier cell for a product, "
          "its tiers are replaced by the ones in that row.", NOTE)],
        [("VAT % must be 0, 5 or 20. Units per carton is the number of pieces inside one carton. Min stock level triggers the low-stock warning.", NOTE)],
        [("A blank cell means 'leave as it is'. Type - (a dash) to clear a distributor price, tiers, pack size, pallet size or cost.", NOTE)],
        [("Never change the SKU. Rows with an unknown SKU are rejected. Upload the file under Pricing → Import; you will see every change "
          "before anything is saved.", NOTE)],
    ]
    return write_xlsx([
        {"name": "Products", "rows": [head] + body, "widths": [c[3] for c in COLUMNS], "header": True},
        {"name": "Instructions", "rows": help_rows, "widths": [120]},
    ])


# ---- reading an upload -------------------------------------------------------
def parse_upload(filename, b64):
    try:
        data = base64.b64decode(b64 or "", validate=False)
    except (ValueError, TypeError):
        raise ApiError(400, "bad_file", "Could not read the uploaded file")
    if not data:
        raise ApiError(400, "bad_file", "The file is empty")
    if (filename or "").lower().endswith((".csv", ".txt")):
        text = data.decode("utf-8-sig", errors="replace")
        try:
            dialect = csv.Sniffer().sniff(text[:2000], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        grid = [r for r in csv.reader(io.StringIO(text), dialect)]
    else:
        grid = read_xlsx(data, "Products")
    if not grid:
        raise ApiError(400, "bad_file", "The file has no rows")
    header = grid[0]
    idx = {}
    for i, h in enumerate(header):
        k = HEADER_KEYS.get(_norm(h))
        if k and k not in idx:
            idx[k] = i
    if "sku" not in idx:
        raise ApiError(400, "no_sku_column", "Could not find the SKU column in the first row")
    out = []
    for n, row in enumerate(grid[1:], start=2):
        rec = {k: (row[i] if i < len(row) else None) for k, i in idx.items()}
        if all(v in (None, "") for v in rec.values()):
            continue
        rec["_row"] = n
        out.append(rec)
    return out, sorted(idx)


# ---- validation -> plan --------------------------------------------------------
class RowError(Exception):
    pass


def _blank(v):
    return v is None or (isinstance(v, str) and v.strip() == "")


def _clear(v):
    return isinstance(v, str) and v.strip() in ("-", "—", "–")


def _money(v, label):
    s = str(v).strip().replace("£", "").replace(" ", "")
    if "," in s and "." not in s:
        s = s.replace(",", ".")
    else:
        s = s.replace(",", "")
    try:
        d = Decimal(s)
    except InvalidOperation:
        raise RowError("%s: '%s' is not a valid amount" % (label, v))
    if d < 0 or d > Decimal("100000"):
        raise RowError("%s: %s is out of range" % (label, v))
    return int((d * 100).to_integral_value(ROUND_HALF_UP))


def _int(v, label, lo=0, hi=1000000):
    try:
        f = float(str(v).strip().replace(",", ""))
    except ValueError:
        raise RowError("%s: '%s' is not a whole number" % (label, v))
    if f != int(f) or not lo <= f <= hi:
        raise RowError("%s: %s must be a whole number between %d and %d" % (label, v, lo, hi))
    return int(f)


def analyse(conn, recs):
    cur = _current(conn)
    seen, plan, errors, warnings, unchanged = {}, [], [], [], 0
    for rec in recs:
        n = rec["_row"]
        sku = str(rec.get("sku") or "").strip().upper()
        if not sku:
            errors.append({"row": n, "sku": "", "message": "Missing SKU"})
            continue
        if sku not in cur:
            errors.append({"row": n, "sku": sku, "message": "Unknown SKU"})
            continue
        if sku in seen:
            errors.append({"row": n, "sku": sku, "message": "Duplicate SKU (first seen on row %d)" % seen[sku]})
            continue
        seen[sku] = n
        p = cur[sku]
        diff, ops, msgs = {}, {}, []
        try:
            def field(key, label, conv, db_key, clearable=False):
                v = rec.get(key)
                if _blank(v):
                    return
                if _clear(v):
                    if not clearable:
                        raise RowError("%s cannot be cleared" % label)
                    new = None
                else:
                    new = conv(v, label)
                if new != p[db_key]:
                    diff[key] = [p[db_key], new]
                ops[db_key] = new
            field("price", "Customer price", _money, "base_price_p")
            field("cost", "Cost", _money, "cost_p", True)
            field("upc", "Units per carton", lambda v, l: _int(v, l, 1, 100000), "units_per_carton", True)
            field("pallet", "Units per pallet", lambda v, l: _int(v, l, 1, 100000), "units_per_pallet", True)
            field("moq", "Min order qty", lambda v, l: _int(v, l, 1, 100000), "min_order_qty")
            field("active", "Active", lambda v, l: _int(v, l, 0, 1), "active")
            if not _blank(rec.get("vat")):
                vat = _int(rec["vat"], "VAT %", 0, 100)
                if vat not in (0, 5, 20):
                    raise RowError("VAT %%: %d is not a UK rate (0, 5 or 20)" % vat)
                if vat != p["vat_rate"]:
                    diff["vat"] = [p["vat_rate"], vat]
                ops["vat_rate"] = vat
            if not _blank(rec.get("minlvl")):
                m = _int(rec["minlvl"], "Min stock level", 0, 1000000)
                if m != p["min_level"]:
                    diff["minlvl"] = [p["min_level"], m]
                ops["min_level"] = m
            # distributor price
            dist_set = None
            if not _blank(rec.get("dist")):
                dist_set = ("clear",) if _clear(rec["dist"]) else ("set", _money(rec["dist"], "Distributor price"))
                new = None if dist_set[0] == "clear" else dist_set[1]
                if new != p["dist_p"]:
                    diff["dist"] = [p["dist_p"], new]
            # tiers
            tiers = None
            if any(not _blank(rec.get(k)) for k in ("t1q", "t1p", "t2q", "t2p")):
                tiers = []
                for qk, pk, lab in (("t1q", "t1p", "Tier 1"), ("t2q", "t2p", "Tier 2")):
                    q, pr = rec.get(qk), rec.get(pk)
                    if (_blank(q) and _blank(pr)) or (_clear(q) and (_blank(pr) or _clear(pr))) or (_blank(q) and _clear(pr)):
                        continue
                    if _blank(q) or _blank(pr) or _clear(q) or _clear(pr):
                        raise RowError("%s needs both a quantity and a price" % lab)
                    tiers.append([_int(q, lab + " quantity", 2, 100000), _money(pr, lab + " price")])
                if len(tiers) == 2 and tiers[1][0] <= tiers[0][0]:
                    raise RowError("Tier 2 quantity must be higher than Tier 1")
                if tiers != p["tiers"]:
                    diff["tiers"] = [p["tiers"], tiers]
            price = ops.get("base_price_p", p["base_price_p"])
            cost = ops["cost_p"] if "cost_p" in ops else p["cost_p"]
            if price == 0 and "base_price_p" in ops:
                msgs.append("customer price is £0.00")
            if dist_set and dist_set[0] == "set" and dist_set[1] > price:
                msgs.append("distributor price is higher than the customer price")
            for q, tp in (tiers or []):
                if tp >= price:
                    msgs.append("tier %d+ is not cheaper than the base price" % q)
            low = min([price] + ([dist_set[1]] if dist_set and dist_set[0] == "set" else []) + [x[1] for x in (tiers or [])])
            if cost is not None and low < cost:
                msgs.append("lowest price is below the cost")
        except RowError as e:
            errors.append({"row": n, "sku": sku, "message": str(e)})
            continue
        if "price" in rec and not _blank(rec.get("price")) and not p["price_confirmed"]:
            diff.setdefault("confirmed", [0, 1])
        for m in msgs:
            warnings.append({"row": n, "sku": sku, "message": m})
        if not diff and not ops and dist_set is None and tiers is None:
            unchanged += 1
            continue
        if not diff:
            unchanged += 1
            continue
        plan.append({"row": n, "sku": sku, "name": p["name"], "product_id": p["id"], "diff": diff, "ops": ops,
                     "dist": dist_set, "tiers": tiers, "confirm": not _blank(rec.get("price"))})
    return {"plan": plan, "errors": errors, "warnings": warnings, "unchanged": unchanged, "rows": len(recs)}


def preview(conn, filename, b64):
    recs, cols = parse_upload(filename, b64)
    res = analyse(conn, recs)
    return {"rows": res["rows"], "changed": len(res["plan"]), "unchanged": res["unchanged"], "errors": res["errors"],
            "warnings": res["warnings"], "columns": cols,
            "changes": [{"row": c["row"], "sku": c["sku"], "name": c["name"], "diff": c["diff"]} for c in res["plan"]]}


def apply(conn, actor, filename, b64):
    recs, _ = parse_upload(filename, b64)
    res = analyse(conn, recs)
    if res["errors"]:
        raise ApiError(409, "import_has_errors", "Fix the errors first (%d)" % len(res["errors"]), errors=len(res["errors"]))
    now = now_iso()
    with tx(conn):
        for c in res["plan"]:
            pid, ops = c["product_id"], dict(c["ops"])
            min_level = ops.pop("min_level", None)
            if c["confirm"]:
                ops["price_confirmed"] = 1
            if ops:
                old = conn.execute("SELECT cost_p FROM products WHERE id=?", (pid,)).fetchone()[0]
                conn.execute("UPDATE products SET %s WHERE id=?" % ",".join("%s=?" % k for k in ops), list(ops.values()) + [pid])
                inventory.revalue_loose(conn, pid, old)
                catalog.sync_units(conn, pid)
            if min_level is not None:
                conn.execute("INSERT INTO inventory_balances(product_id,min_level) VALUES(?,?) "
                             "ON CONFLICT(product_id) DO UPDATE SET min_level=excluded.min_level", (pid, min_level))
            if c["dist"]:
                conn.execute("""DELETE FROM price_rules WHERE product_id=? AND account_id IS NULL AND role_scope='distributor'
                                AND min_qty=1 AND valid_from IS NULL AND valid_to IS NULL""", (pid,))
                if c["dist"][0] == "set":
                    conn.execute("INSERT INTO price_rules(product_id,role_scope,min_qty,unit_price_p,label,created_at) VALUES(?,?,?,?,?,?)",
                                 (pid, "distributor", 1, c["dist"][1], "Distributor price", now))
            if c["tiers"] is not None:
                conn.execute("""DELETE FROM price_rules WHERE product_id=? AND account_id IS NULL AND role_scope IS NULL
                                AND min_qty>1 AND valid_from IS NULL AND valid_to IS NULL""", (pid,))
                for q, pr in c["tiers"]:
                    conn.execute("INSERT INTO price_rules(product_id,min_qty,unit_price_p,label,created_at) VALUES(?,?,?,?,?)",
                                 (pid, q, pr, "Volume price", now))
        log_event(conn, actor["id"], "pricing.import", None, None, file=filename, products=len(res["plan"]))
    return {"applied": len(res["plan"]), "unchanged": res["unchanged"], "warnings": len(res["warnings"])}
