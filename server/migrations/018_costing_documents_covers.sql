-- Costing (shipping apart from other costs, planned discount), distributor documents, catalogue divider pages, payment method on invoices.

-- ---- two more cost types; the CHECK list cannot be altered in place ----
CREATE TABLE container_costs_new (
  id            INTEGER PRIMARY KEY,
  container_id  INTEGER NOT NULL REFERENCES containers(id) ON DELETE CASCADE,
  kind          TEXT NOT NULL CHECK (kind IN ('freight','duty','clearance','insurance','port','transport','loading','storage','other')),
  amount_p      INTEGER NOT NULL CHECK (amount_p >= 0),
  note          TEXT,
  currency      TEXT NOT NULL DEFAULT 'GBP',
  amount_orig_m INTEGER,
  expense_id    INTEGER REFERENCES expenses(id)
);
INSERT INTO container_costs_new SELECT id,container_id,kind,amount_p,note,currency,amount_orig_m,expense_id FROM container_costs;
DROP TABLE container_costs;
ALTER TABLE container_costs_new RENAME TO container_costs;
CREATE UNIQUE INDEX idx_container_cost_expense ON container_costs(expense_id) WHERE expense_id IS NOT NULL;     -- one expense, one container, once

ALTER TABLE container_items ADD COLUMN sell_disc_bp INTEGER NOT NULL DEFAULT 0;   -- planned discount on the selling price, hundredths of a percent
ALTER TABLE expenses ADD COLUMN ledger_moved TEXT;                                -- account that now carries the cost, when it was linked to a container after approval

-- ---- the distributor's own invoice for the price difference (a document: the profit itself is already in the books) ----
CREATE TABLE profit_invoices (
  id             INTEGER PRIMARY KEY,
  code           TEXT UNIQUE,
  distributor_id INTEGER NOT NULL REFERENCES accounts(id),
  issue_date     TEXT NOT NULL,
  total_p        INTEGER NOT NULL CHECK (total_p > 0),
  status         TEXT NOT NULL DEFAULT 'issued' CHECK (status IN ('issued','void')),
  by_account_id  INTEGER REFERENCES accounts(id),
  created_at     TEXT NOT NULL
);
CREATE TABLE profit_invoice_items (
  profit_invoice_id INTEGER NOT NULL REFERENCES profit_invoices(id) ON DELETE CASCADE,
  invoice_id        INTEGER NOT NULL REFERENCES invoices(id),
  sales_p           INTEGER NOT NULL,
  dist_value_p      INTEGER NOT NULL,
  amount_p          INTEGER NOT NULL,                         -- negative when a credit note came after the first profit invoice
  PRIMARY KEY (profit_invoice_id, invoice_id)
);
CREATE INDEX idx_profit_invoices ON profit_invoices(distributor_id, status);

-- ---- divider pages of the catalogue ----
CREATE TABLE category_covers (
  category_id INTEGER PRIMARY KEY REFERENCES categories(id) ON DELETE CASCADE,
  title_en    TEXT,
  title_ar    TEXT,
  tagline_en  TEXT,
  tagline_ar  TEXT,
  color       TEXT,
  layout      TEXT NOT NULL DEFAULT 'products' CHECK (layout IN ('products','photo')),
  image_mime  TEXT,
  image       BLOB,
  updated_at  TEXT NOT NULL
);

INSERT OR IGNORE INTO settings(key,value) VALUES ('inv_pay_method','');
