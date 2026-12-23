"""Line discounts and extra charges (delivery, other). Pure arithmetic in whole pence, shared by orders, invoices and credit notes."""
from db import ApiError, whole

CHARGE_KINDS = ("shipping", "other")
CHARGE_LABEL = {"shipping": "Shipping / delivery", "other": "Other charges"}
VAT_RATES = (0, 5, 20)


def share(total, part, whole_qty):
    """`part` out of `whole_qty` units' worth of `total`, rounded half up. share(t, n, n) == t, so cumulative shares never drift."""
    return (2 * total * part + whole_qty) // (2 * whole_qty) if whole_qty else 0


def discount(kind, value, qty, basis_qty, unit_price_p):
    """Discount in pence on `qty` units of a line whose full quantity is `basis_qty`."""
    gross = qty * unit_price_p
    if kind == "pct":
        d = (gross * value + 5000) // 10000
    elif kind == "amount":
        d = share(value, qty, basis_qty)
    else:
        return 0
    return min(max(d, 0), gross)


# The same rule in SQL for list screens; alias = reservation_items.
def sql(alias=""):
    a = alias + "." if alias else ""
    return ("(CASE {a}disc_kind WHEN 'pct' THEN ({a}qty_reserved*{a}unit_price_p*{a}disc_value+5000)/10000 "
            "WHEN 'amount' THEN MIN((2*{a}disc_value*{a}qty_reserved+{a}qty_requested)/(2*{a}qty_requested),{a}qty_reserved*{a}unit_price_p) ELSE 0 END)").format(a=a)


def parse_discount(d, qty, unit_price_p):
    """Validate {disc_kind, disc_value}. Returns (kind|None, value)."""
    kind = d.get("disc_kind") or None
    if kind is None:
        return None, 0
    if kind not in ("pct", "amount"):
        raise ApiError(400, "invalid_discount", "Discount must be a percentage or an amount")
    try:
        v = whole(d.get("disc_value") or 0)
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_discount", "Discount must be a number")
    if v == 0:
        return None, 0
    if v < 0 or (kind == "pct" and v > 10000) or (kind == "amount" and v > qty * unit_price_p):
        raise ApiError(400, "invalid_discount", "The discount cannot be negative or more than the line itself")
    return kind, v


def parse_charges(items):
    out = []
    if items in (None, ""):
        return out
    if not isinstance(items, list) or len(items) > 10:
        raise ApiError(400, "invalid_charge", "Charges must be a list of at most 10 lines")
    for c in items:
        if not isinstance(c, dict):
            raise ApiError(400, "invalid_charge", "Each charge must be an object")
        kind = c.get("kind") or "other"
        if kind not in CHARGE_KINDS:
            raise ApiError(400, "invalid_charge", "Unknown charge type")
        try:
            amount = whole(c.get("amount_p") or 0)
            rate = whole(20 if c.get("vat_rate") in (None, "") else c.get("vat_rate"))
        except (TypeError, ValueError):
            raise ApiError(400, "invalid_charge", "Charge amount must be a number")
        if amount == 0:
            continue
        if not 0 < amount <= 10 ** 8:
            raise ApiError(400, "invalid_charge", "Charge amount is out of range")
        if rate not in VAT_RATES:
            raise ApiError(400, "invalid_vat", "VAT on a charge must be 0, 5 or 20")
        out.append({"kind": kind, "description": (str(c.get("description") or "").strip()[:120] or None), "amount_p": amount, "vat_rate": rate})
    return out
