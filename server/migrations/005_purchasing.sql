-- Suppliers, purchase orders, supplier bills and payments (accounts payable).
CREATE TABLE suppliers (
  id            INTEGER PRIMARY KEY,
  code          TEXT UNIQUE,
  name          TEXT NOT NULL,
  contact_name  TEXT,
  email         TEXT,
  phone         TEXT,
  address       TEXT,
  city          TEXT,
  postcode      TEXT,
  country       TEXT NOT NULL DEFAULT 'GB',
  vat_number    TEXT,
  payment_terms_days INTEGER NOT NULL DEFAULT 30 CHECK (payment_terms_days BETWEEN 0 AND 365),
  notes         TEXT,
  active        INTEGER NOT NULL DEFAULT 1,
  created_at    TEXT NOT NULL
);

CREATE TABLE purchase_orders (
  id            INTEGER PRIMARY KEY,
  code          TEXT UNIQUE,
  supplier_id   INTEGER NOT NULL REFERENCES suppliers(id),
  warehouse_id  INTEGER NOT NULL REFERENCES warehouses(id),
  status        TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','ordered','partial','received','cancelled')),
  order_date    TEXT NOT NULL,
  expected_date TEXT,
  supplier_ref  TEXT,
  note          TEXT,
  created_by_id INTEGER REFERENCES accounts(id),
  created_at    TEXT NOT NULL,
  ordered_at    TEXT
);
CREATE INDEX idx_po_supplier ON purchase_orders(supplier_id, status);

CREATE TABLE purchase_order_items (
  id            INTEGER PRIMARY KEY,
  po_id         INTEGER NOT NULL REFERENCES purchase_orders(id) ON DELETE CASCADE,
  product_id    INTEGER NOT NULL REFERENCES products(id),
  qty           INTEGER NOT NULL CHECK (qty > 0),
  unit_cost_p   INTEGER NOT NULL CHECK (unit_cost_p >= 0),
  vat_rate      INTEGER NOT NULL DEFAULT 0,
  qty_received  INTEGER NOT NULL DEFAULT 0 CHECK (qty_received >= 0)
);
CREATE INDEX idx_poi_po ON purchase_order_items(po_id);

CREATE TABLE supplier_bills (
  id            INTEGER PRIMARY KEY,
  code          TEXT UNIQUE,
  supplier_id   INTEGER NOT NULL REFERENCES suppliers(id),
  po_id         INTEGER REFERENCES purchase_orders(id),
  container_id  INTEGER REFERENCES containers(id),
  supplier_invoice_no TEXT,
  bill_date     TEXT NOT NULL,
  due_date      TEXT NOT NULL,
  net_p         INTEGER NOT NULL CHECK (net_p >= 0),
  vat_p         INTEGER NOT NULL DEFAULT 0 CHECK (vat_p >= 0),
  total_p       INTEGER NOT NULL CHECK (total_p >= 0),
  paid_p        INTEGER NOT NULL DEFAULT 0 CHECK (paid_p >= 0),
  status        TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','part_paid','paid','void')),
  note          TEXT,
  created_by_id INTEGER REFERENCES accounts(id),
  created_at    TEXT NOT NULL
);
CREATE INDEX idx_bills_supplier ON supplier_bills(supplier_id, status);

CREATE TABLE supplier_payments (
  id            INTEGER PRIMARY KEY,
  code          TEXT UNIQUE,
  supplier_id   INTEGER NOT NULL REFERENCES suppliers(id),
  bill_id       INTEGER NOT NULL REFERENCES supplier_bills(id),
  amount_p      INTEGER NOT NULL CHECK (amount_p > 0),
  method        TEXT NOT NULL CHECK (method IN ('bank_transfer','cash','card','cheque','other')),
  reference     TEXT,
  paid_at       TEXT NOT NULL,
  by_account_id INTEGER REFERENCES accounts(id),
  created_at    TEXT NOT NULL
);
CREATE INDEX idx_spay_bill ON supplier_payments(bill_id);
