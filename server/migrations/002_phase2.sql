-- Phase 2: batches & expiry, returns / credit notes, container landed costing, price confirmation.

-- ---- batches -------------------------------------------------------------
-- One row per received line. Stock that has no batch (opening / legacy / plain adjustments) is simply
-- on_hand - SUM(qty_remaining) and is treated as "undated".
CREATE TABLE stock_batches (
  id                  INTEGER PRIMARY KEY,
  product_id          INTEGER NOT NULL REFERENCES products(id),
  receipt_id          INTEGER REFERENCES stock_receipts(id),
  container_id        INTEGER,
  batch_no            TEXT NOT NULL,
  expiry_date         TEXT,                       -- YYYY-MM-DD, NULL = no expiry (household, perfumes ...)
  qty_received        INTEGER NOT NULL CHECK (qty_received > 0),
  qty_remaining       INTEGER NOT NULL CHECK (qty_remaining >= 0),
  unit_cost_p         INTEGER,                    -- landed cost per sale unit when known
  received_at         TEXT NOT NULL,
  expiry_notified_at  TEXT,
  expired_notified_at TEXT
);
CREATE INDEX idx_batches_product ON stock_batches(product_id, expiry_date);
CREATE INDEX idx_batches_expiry ON stock_batches(expiry_date) WHERE qty_remaining > 0;

ALTER TABLE stock_receipt_items ADD COLUMN batch_id INTEGER;

-- Which batches an invoice line was picked from (traceability / recalls, and cost of goods sold).
CREATE TABLE invoice_item_batches (
  id              INTEGER PRIMARY KEY,
  invoice_item_id INTEGER NOT NULL REFERENCES invoice_items(id) ON DELETE CASCADE,
  batch_id        INTEGER REFERENCES stock_batches(id),   -- NULL = stock without a batch
  qty             INTEGER NOT NULL CHECK (qty > 0),
  unit_cost_p     INTEGER,
  returned_qty    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_iib_item ON invoice_item_batches(invoice_item_id);
CREATE INDEX idx_iib_batch ON invoice_item_batches(batch_id);

ALTER TABLE invoice_items ADD COLUMN unit_cost_p INTEGER;     -- cost snapshot at the moment of sale

-- ---- returns / credit notes ----------------------------------------------
ALTER TABLE invoices ADD COLUMN credited_p INTEGER NOT NULL DEFAULT 0;

CREATE TABLE credit_notes (
  id                  INTEGER PRIMARY KEY,
  code                TEXT UNIQUE,
  invoice_id          INTEGER NOT NULL REFERENCES invoices(id),
  customer_account_id INTEGER NOT NULL REFERENCES accounts(id),
  creator_account_id  INTEGER NOT NULL REFERENCES accounts(id),
  reason              TEXT NOT NULL CHECK (reason IN ('returned','damaged','wrong_item','expired','other')),
  restocked           INTEGER NOT NULL DEFAULT 0,
  issue_date          TEXT NOT NULL,
  subtotal_p          INTEGER NOT NULL,
  vat_p               INTEGER NOT NULL DEFAULT 0,
  total_p             INTEGER NOT NULL,
  note                TEXT,
  created_at          TEXT NOT NULL
);
CREATE INDEX idx_credit_notes_invoice ON credit_notes(invoice_id);

CREATE TABLE credit_note_items (
  id              INTEGER PRIMARY KEY,
  credit_note_id  INTEGER NOT NULL REFERENCES credit_notes(id) ON DELETE CASCADE,
  invoice_item_id INTEGER NOT NULL REFERENCES invoice_items(id),
  product_id      INTEGER NOT NULL REFERENCES products(id),
  description     TEXT NOT NULL,
  qty             INTEGER NOT NULL CHECK (qty > 0),
  unit_price_p    INTEGER NOT NULL,
  vat_rate        INTEGER NOT NULL DEFAULT 0,
  line_net_p      INTEGER NOT NULL,
  line_vat_p      INTEGER NOT NULL DEFAULT 0,
  unit_cost_p     INTEGER
);

-- ---- containers & landed cost --------------------------------------------
CREATE TABLE containers (
  id            INTEGER PRIMARY KEY,
  code          TEXT UNIQUE,
  supplier      TEXT,
  reference     TEXT,                              -- container / bill-of-lading number
  arrival_date  TEXT,
  status        TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','received')),
  alloc_basis   TEXT NOT NULL DEFAULT 'value' CHECK (alloc_basis IN ('value','qty')),
  note          TEXT,
  receipt_id    INTEGER REFERENCES stock_receipts(id),
  by_account_id INTEGER REFERENCES accounts(id),
  created_at    TEXT NOT NULL,
  received_at   TEXT
);

CREATE TABLE container_items (
  id              INTEGER PRIMARY KEY,
  container_id    INTEGER NOT NULL REFERENCES containers(id) ON DELETE CASCADE,
  product_id      INTEGER NOT NULL REFERENCES products(id),
  qty             INTEGER NOT NULL CHECK (qty > 0),
  unit_cost_p     INTEGER NOT NULL CHECK (unit_cost_p >= 0),     -- goods only, per sale unit, GBP
  batch_no        TEXT,
  expiry_date     TEXT,
  alloc_p         INTEGER NOT NULL DEFAULT 0,                    -- share of the extra costs
  landed_total_p  INTEGER NOT NULL DEFAULT 0,
  landed_unit_p   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE container_costs (
  id           INTEGER PRIMARY KEY,
  container_id INTEGER NOT NULL REFERENCES containers(id) ON DELETE CASCADE,
  kind         TEXT NOT NULL CHECK (kind IN ('freight','duty','clearance','insurance','port','transport','other')),
  amount_p     INTEGER NOT NULL CHECK (amount_p >= 0),
  note         TEXT
);

-- ---- prices ---------------------------------------------------------------
-- 0 = placeholder price from the seed file, 1 = confirmed by the business (price import / manual edit).
ALTER TABLE products ADD COLUMN price_confirmed INTEGER NOT NULL DEFAULT 0;

INSERT OR IGNORE INTO settings(key,value) VALUES ('expiry_alert_days','60'), ('min_margin_pct','10');
