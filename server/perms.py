"""Which roles may do what. Routes name their roles explicitly; this module holds the shared groups."""
STAFF = ("warehouse", "accountant", "driver")
ALL = ("admin", "distributor", "customer") + STAFF

ADMIN = ["admin"]
WAREHOUSE = ["admin", "warehouse"]            # stock, receiving, transfers, deliveries
FINANCE = ["admin", "accountant"]            # invoices, payments, ledger, suppliers' bills
PURCHASE_VIEW = ["admin", "accountant", "warehouse"]       # suppliers and purchase orders
STOCK_VIEW = ["admin", "distributor", "warehouse", "accountant"]

# Routes without an explicit role list are open to every signed-in role, except that staff accounts only get
# read access to these prefixes (everything else needs the route to name their role).
STAFF_OPEN = {
    "warehouse": ("/auth/", "/settings", "/notifications", "/dashboard", "/products", "/categories", "/reservations", "/backorders"),
    "accountant": ("/auth/", "/settings", "/notifications", "/dashboard", "/products", "/categories", "/reservations", "/invoices",
                   "/credit-notes", "/backorders"),
    "driver": ("/auth/", "/settings", "/notifications", "/dashboard"),
}
ALWAYS_WRITE = ("/auth/", "/notifications")


def staff_may(role, method, path):
    """path is relative to /api/v1."""
    if not any(path.startswith(p) for p in STAFF_OPEN.get(role, ())):
        return False
    return method in ("GET", "HEAD") or any(path.startswith(p) for p in ALWAYS_WRITE)
