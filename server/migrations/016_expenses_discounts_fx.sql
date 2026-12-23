-- Line discounts, delivery / other charges, expense receipts with approval, container costing in foreign currency.

-- ---- line discounts ------------------------------------------------------
-- disc_value: 'pct' = hundredths of a percent (1250 = 12.5%); 'amount' = pence off the whole requested quantity of the line.
ALTER TABLE reservation_items ADD COLUMN disc_kind TEXT CHECK (disc_kind IN ('pct','amount'));
ALTER TABLE reservation_items ADD COLUMN disc_value INTEGER NOT NULL DEFAULT 0;
ALTER TABLE backorders ADD COLUMN disc_kind TEXT CHECK (disc_kind IN ('pct','amount'));
ALTER TABLE backorders ADD COLUMN disc_value INTEGER NOT NULL DEFAULT 0;
ALTER TABLE invoice_items ADD COLUMN disc_kind TEXT;
ALTER TABLE invoice_items ADD COLUMN disc_value INTEGER NOT NULL DEFAULT 0;
ALTER TABLE invoice_items ADD COLUMN disc_p INTEGER NOT NULL DEFAULT 0;

-- ---- delivery and other charges --------------------------------------------
CREATE TABLE reservation_charges (
  id             INTEGER PRIMARY KEY,
  reservation_id INTEGER NOT NULL REFERENCES reservations(id) ON DELETE CASCADE,
  kind           TEXT NOT NULL CHECK (kind IN ('shipping','other')),
  description    TEXT,
  amount_p       INTEGER NOT NULL CHECK (amount_p > 0),
  vat_rate       INTEGER NOT NULL DEFAULT 20
);
CREATE INDEX idx_rcharges ON reservation_charges(reservation_id);

CREATE TABLE invoice_charges (
  id          INTEGER PRIMARY KEY,
  invoice_id  INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
  kind        TEXT NOT NULL,
  description TEXT NOT NULL,
  net_p       INTEGER NOT NULL,
  vat_rate    INTEGER NOT NULL DEFAULT 0,
  vat_p       INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_icharges ON invoice_charges(invoice_id);

CREATE TABLE credit_note_charges (
  id                INTEGER PRIMARY KEY,
  credit_note_id    INTEGER NOT NULL REFERENCES credit_notes(id) ON DELETE CASCADE,
  invoice_charge_id INTEGER NOT NULL REFERENCES invoice_charges(id),
  description       TEXT NOT NULL,
  net_p             INTEGER NOT NULL,
  vat_rate          INTEGER NOT NULL DEFAULT 0,
  vat_p             INTEGER NOT NULL DEFAULT 0
);

-- ---- expenses (photographed receipts) ---------------------------------------
CREATE TABLE expense_exports (
  id            INTEGER PRIMARY KEY,
  code          TEXT UNIQUE,
  by_account_id INTEGER REFERENCES accounts(id),
  created_at    TEXT NOT NULL
);

CREATE TABLE expenses (
  id             INTEGER PRIMARY KEY,
  code           TEXT UNIQUE,
  status         TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','void')),
  vendor         TEXT NOT NULL,
  invoice_no     TEXT,
  expense_date   TEXT NOT NULL,
  category       TEXT NOT NULL,
  currency       TEXT NOT NULL DEFAULT 'GBP',
  fx_rate        TEXT,                                 -- GBP for one unit of `currency`; NULL for GBP
  vat_c          INTEGER NOT NULL DEFAULT 0,           -- as printed on the receipt, hundredths of `currency`
  total_c        INTEGER NOT NULL CHECK (total_c > 0),
  net_p          INTEGER NOT NULL,                     -- the same figures in pence
  vat_p          INTEGER NOT NULL DEFAULT 0,
  total_p        INTEGER NOT NULL,
  cost_p         INTEGER NOT NULL,                     -- what it costs the business: net when VAT is reclaimable, otherwise the total
  pay_method     TEXT NOT NULL DEFAULT 'card' CHECK (pay_method IN ('bank_transfer','cash','card','cheque','other')),
  container_id   INTEGER REFERENCES containers(id),
  note           TEXT,
  reject_reason  TEXT,
  created_by_id  INTEGER REFERENCES accounts(id),
  created_at     TEXT NOT NULL,
  decided_by_id  INTEGER REFERENCES accounts(id),
  decided_at     TEXT,
  export_id      INTEGER REFERENCES expense_exports(id)
);
CREATE INDEX idx_expenses_status ON expenses(status, expense_date);
CREATE INDEX idx_expenses_container ON expenses(container_id);

CREATE TABLE expense_files (
  expense_id INTEGER PRIMARY KEY REFERENCES expenses(id) ON DELETE CASCADE,
  mime       TEXT NOT NULL,
  sha256     TEXT NOT NULL,
  data       BLOB NOT NULL
);
CREATE INDEX idx_expense_files_sha ON expense_files(sha256);

-- ---- container costing in the original currency -------------------------------
ALTER TABLE containers ADD COLUMN goods_currency TEXT NOT NULL DEFAULT 'GBP';
ALTER TABLE container_items ADD COLUMN unit_cost_orig_m INTEGER;     -- thousandths of the goods currency, per sale unit
ALTER TABLE container_items ADD COLUMN goods_p INTEGER;              -- line value in pence, converted once (no per-unit rounding)
ALTER TABLE container_items ADD COLUMN sell_price_p INTEGER;         -- planned selling price per sale unit, ex VAT
ALTER TABLE container_costs ADD COLUMN currency TEXT NOT NULL DEFAULT 'GBP';
ALTER TABLE container_costs ADD COLUMN amount_orig_m INTEGER;
ALTER TABLE container_costs ADD COLUMN expense_id INTEGER REFERENCES expenses(id);

CREATE TABLE container_fx (
  container_id INTEGER NOT NULL REFERENCES containers(id) ON DELETE CASCADE,
  currency     TEXT NOT NULL,
  rate         TEXT NOT NULL,                          -- GBP for one unit of the currency
  source       TEXT NOT NULL DEFAULT 'manual' CHECK (source IN ('live','manual')),
  rate_date    TEXT,
  PRIMARY KEY (container_id, currency)
);

CREATE TABLE fx_cache (
  id         INTEGER PRIMARY KEY CHECK (id = 1),
  rates      TEXT NOT NULL,                            -- JSON {currency: GBP per unit}
  rate_date  TEXT,
  fetched_at TEXT NOT NULL
);

-- ---- bank matching may now point at an expense (the CHECK list cannot be altered in place) ----
CREATE TABLE bank_lines_new (
  id           INTEGER PRIMARY KEY,
  line_date    TEXT NOT NULL,
  description  TEXT,
  amount_p     INTEGER NOT NULL CHECK (amount_p <> 0),
  match_type   TEXT CHECK (match_type IN ('payment','supplier_payment','journal','expense')),
  match_id     INTEGER,
  batch        TEXT,
  created_at   TEXT NOT NULL,
  UNIQUE (line_date, description, amount_p, batch)
);
INSERT INTO bank_lines_new SELECT id,line_date,description,amount_p,match_type,match_id,batch,created_at FROM bank_lines;
DROP TABLE bank_lines;
ALTER TABLE bank_lines_new RENAME TO bank_lines;

INSERT OR IGNORE INTO settings(key,value) VALUES
 ('inv_show_bank','1'),('inv_bank_name',''),('inv_account_name',''),('inv_sort_code',''),('inv_account_no',''),
 ('inv_iban',''),('inv_swift',''),('inv_terms',''),('inv_footer','');
