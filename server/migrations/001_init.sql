-- Topline Wholesale – schema v1
-- Money is stored as integer pence (GBP). Quantities are integers in sale units (carton / sack).
-- Every table that later phases extend (batches, returns, ledger, suppliers) hangs off these keys.

CREATE TABLE settings (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE accounts (
  id            INTEGER PRIMARY KEY,
  code          TEXT UNIQUE,
  role          TEXT NOT NULL CHECK (role IN ('admin','distributor','customer')),
  status        TEXT NOT NULL DEFAULT 'pending_approval'
                CHECK (status IN ('pending_approval','active','suspended')),
  name          TEXT NOT NULL,
  business_name TEXT,
  email         TEXT NOT NULL UNIQUE,
  phone         TEXT,
  address       TEXT,
  city          TEXT,
  postcode      TEXT,
  password_hash TEXT NOT NULL,
  must_change_password INTEGER NOT NULL DEFAULT 0,
  created_by_id INTEGER REFERENCES accounts(id),
  created_at    TEXT NOT NULL,
  approved_by_id INTEGER REFERENCES accounts(id),
  approved_at   TEXT,
  notes         TEXT
);
CREATE INDEX idx_accounts_created_by ON accounts(created_by_id);

CREATE TABLE sessions (
  token      TEXT PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

CREATE TABLE categories (
  id         INTEGER PRIMARY KEY,
  slug       TEXT NOT NULL UNIQUE,
  group_slug TEXT NOT NULL,
  name_en    TEXT NOT NULL,
  name_ar    TEXT NOT NULL,
  sort       INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE products (
  id               INTEGER PRIMARY KEY,
  sku              TEXT NOT NULL UNIQUE,
  name             TEXT NOT NULL,
  name_ar          TEXT,
  category_id      INTEGER NOT NULL REFERENCES categories(id),
  pack_desc        TEXT,                       -- e.g. "250ml x 24 pcs"
  units_per_carton INTEGER,                    -- NULL = not stated in catalogue
  sale_unit        TEXT NOT NULL DEFAULT 'carton',   -- carton | sack | box
  units_per_pallet INTEGER,                    -- sale units per pallet (for pallet tiers)
  base_price_p     INTEGER NOT NULL CHECK (base_price_p >= 0),   -- per sale unit, ex VAT
  vat_rate         INTEGER NOT NULL DEFAULT 0, -- percent; only applied when settings.vat_registered = 1
  cost_p           INTEGER,                    -- landed cost per sale unit (phase 3: container costing)
  min_order_qty    INTEGER NOT NULL DEFAULT 1,
  image            TEXT,
  notes            TEXT,
  active           INTEGER NOT NULL DEFAULT 1,
  sort             INTEGER NOT NULL DEFAULT 0,
  created_at       TEXT NOT NULL
);
CREATE INDEX idx_products_category ON products(category_id);

-- Price rules: account-specific, role-wide, quantity tiers and validity windows in one table.
CREATE TABLE price_rules (
  id           INTEGER PRIMARY KEY,
  product_id   INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  account_id   INTEGER REFERENCES accounts(id) ON DELETE CASCADE,   -- NULL = not account specific
  role_scope   TEXT CHECK (role_scope IN ('distributor','customer')), -- NULL = every role
  min_qty      INTEGER NOT NULL DEFAULT 1 CHECK (min_qty >= 1),
  unit_price_p INTEGER NOT NULL CHECK (unit_price_p >= 0),
  valid_from   TEXT,           -- YYYY-MM-DD, inclusive
  valid_to     TEXT,           -- YYYY-MM-DD, inclusive
  label        TEXT,
  created_at   TEXT NOT NULL
);
CREATE INDEX idx_price_rules_product ON price_rules(product_id);

CREATE TABLE product_visibility_rules (
  account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  is_hidden  INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (account_id, product_id)
);

-- Single source of truth for stock.  available = on_hand - reserved.
CREATE TABLE inventory_balances (
  product_id  INTEGER PRIMARY KEY REFERENCES products(id) ON DELETE CASCADE,
  on_hand     INTEGER NOT NULL DEFAULT 0,
  reserved    INTEGER NOT NULL DEFAULT 0,
  backordered INTEGER NOT NULL DEFAULT 0,
  min_level   INTEGER NOT NULL DEFAULT 0,
  CHECK (reserved >= 0),
  CHECK (on_hand >= reserved),
  CHECK (backordered >= 0)
);

-- Append-only movement ledger (audit trail now, valuation later).
CREATE TABLE stock_movements (
  id             INTEGER PRIMARY KEY,
  product_id     INTEGER NOT NULL REFERENCES products(id),
  type           TEXT NOT NULL,       -- receipt | adjust | reserve | release | sale
  qty            INTEGER NOT NULL DEFAULT 0,       -- change in on_hand
  reserved_delta INTEGER NOT NULL DEFAULT 0,       -- change in reserved
  ref_type       TEXT,
  ref_id         INTEGER,
  note           TEXT,
  by_account_id  INTEGER REFERENCES accounts(id),
  created_at     TEXT NOT NULL
);
CREATE INDEX idx_movements_product ON stock_movements(product_id, id);

CREATE TABLE stock_receipts (
  id            INTEGER PRIMARY KEY,
  code          TEXT UNIQUE,
  supplier_ref  TEXT,
  note          TEXT,
  by_account_id INTEGER REFERENCES accounts(id),
  created_at    TEXT NOT NULL
);
CREATE TABLE stock_receipt_items (
  id         INTEGER PRIMARY KEY,
  receipt_id INTEGER NOT NULL REFERENCES stock_receipts(id) ON DELETE CASCADE,
  product_id INTEGER NOT NULL REFERENCES products(id),
  qty        INTEGER NOT NULL CHECK (qty > 0),
  unit_cost_p INTEGER
);

CREATE TABLE reservations (
  id                  INTEGER PRIMARY KEY,
  code                TEXT UNIQUE,
  creator_account_id  INTEGER NOT NULL REFERENCES accounts(id),
  customer_account_id INTEGER NOT NULL REFERENCES accounts(id),
  status              TEXT NOT NULL
                      CHECK (status IN ('active','backordered','converted','expired','cancelled')),
  source              TEXT NOT NULL DEFAULT 'order' CHECK (source IN ('order','backorder')),
  source_backorder_id INTEGER,
  note                TEXT,
  created_at          TEXT NOT NULL,
  expires_at          TEXT,                       -- NULL when nothing is held
  expiring_notified_at TEXT,
  closed_at           TEXT,
  invoice_id          INTEGER,
  idempotency_key     TEXT UNIQUE
);
CREATE INDEX idx_reservations_status ON reservations(status, expires_at);

CREATE TABLE reservation_items (
  id             INTEGER PRIMARY KEY,
  reservation_id INTEGER NOT NULL REFERENCES reservations(id) ON DELETE CASCADE,
  product_id     INTEGER NOT NULL REFERENCES products(id),
  qty_requested  INTEGER NOT NULL CHECK (qty_requested > 0),
  qty_reserved   INTEGER NOT NULL DEFAULT 0 CHECK (qty_reserved >= 0),
  unit_price_p   INTEGER NOT NULL,
  vat_rate       INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE backorders (
  id                  INTEGER PRIMARY KEY,
  code                TEXT UNIQUE,
  product_id          INTEGER NOT NULL REFERENCES products(id),
  creator_account_id  INTEGER NOT NULL REFERENCES accounts(id),
  customer_account_id INTEGER NOT NULL REFERENCES accounts(id),
  origin_reservation_id INTEGER REFERENCES reservations(id),
  qty_needed          INTEGER NOT NULL CHECK (qty_needed > 0),
  qty_allocated       INTEGER NOT NULL DEFAULT 0,
  unit_price_p        INTEGER NOT NULL,
  vat_rate            INTEGER NOT NULL DEFAULT 0,
  status              TEXT NOT NULL DEFAULT 'queued'
                      CHECK (status IN ('queued','partially_allocated','allocated','cancelled')),
  created_at          TEXT NOT NULL,
  updated_at          TEXT NOT NULL
);
CREATE INDEX idx_backorders_queue ON backorders(product_id, status, created_at, id);

CREATE TABLE invoices (
  id                  INTEGER PRIMARY KEY,
  code                TEXT UNIQUE,
  reservation_id      INTEGER REFERENCES reservations(id),
  customer_account_id INTEGER NOT NULL REFERENCES accounts(id),
  creator_account_id  INTEGER NOT NULL REFERENCES accounts(id),
  status              TEXT NOT NULL DEFAULT 'issued'
                      CHECK (status IN ('draft','issued','partially_paid','paid','overdue','void')),
  issue_date          TEXT NOT NULL,
  due_date            TEXT NOT NULL,
  subtotal_p          INTEGER NOT NULL,
  vat_p               INTEGER NOT NULL DEFAULT 0,
  total_p             INTEGER NOT NULL,
  paid_p              INTEGER NOT NULL DEFAULT 0,
  note                TEXT,
  overdue_notified_at TEXT,
  created_at          TEXT NOT NULL
);
CREATE TABLE invoice_items (
  id           INTEGER PRIMARY KEY,
  invoice_id   INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
  product_id   INTEGER NOT NULL REFERENCES products(id),
  description  TEXT NOT NULL,
  qty          INTEGER NOT NULL,
  unit_price_p INTEGER NOT NULL,
  vat_rate     INTEGER NOT NULL DEFAULT 0,
  line_net_p   INTEGER NOT NULL,
  line_vat_p   INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE payments (
  id              INTEGER PRIMARY KEY,
  invoice_id      INTEGER NOT NULL REFERENCES invoices(id),
  amount_p        INTEGER NOT NULL CHECK (amount_p > 0),
  method          TEXT NOT NULL DEFAULT 'bank_transfer',
  reference       TEXT,
  note            TEXT,
  received_at     TEXT NOT NULL,
  by_account_id   INTEGER REFERENCES accounts(id),
  idempotency_key TEXT UNIQUE
);

CREATE TABLE notifications (
  id         INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  type       TEXT NOT NULL,
  payload    TEXT NOT NULL DEFAULT '{}',
  link       TEXT,
  created_at TEXT NOT NULL,
  read_at    TEXT
);
CREATE INDEX idx_notifications_account ON notifications(account_id, read_at, id);

-- Business event log (who did what). Phase 1 keeps it light; later phases extend it.
CREATE TABLE event_log (
  id        INTEGER PRIMARY KEY,
  at        TEXT NOT NULL,
  actor_id  INTEGER,
  action    TEXT NOT NULL,
  entity    TEXT,
  entity_id INTEGER,
  detail    TEXT
);

INSERT INTO settings(key,value) VALUES
  ('currency','GBP'),
  ('reservation_hold_days','7'),
  ('expiry_warning_hours','24'),
  ('invoice_terms_days','14'),
  ('vat_registered','1'),
  ('company_name','Topline Trading & Distribution Ltd'),
  ('company_address','21 Albion Road, Birmingham B11 2NR, United Kingdom'),
  ('company_phone','+44 7881 484 338 / +44 7752 133 299'),
  ('company_vat_no','');
