-- Stage 9: warehouse operations (barcodes, pick lists, exceptions, stocktakes) and quality / cold chain.
ALTER TABLE products ADD COLUMN barcode TEXT;
ALTER TABLE products ADD COLUMN pick_location TEXT;
CREATE UNIQUE INDEX idx_products_barcode ON products(barcode) WHERE barcode IS NOT NULL;

-- A quarantined batch is skipped by FEFO allocation and is not counted as available stock.
ALTER TABLE stock_batches ADD COLUMN quarantined INTEGER NOT NULL DEFAULT 0;
ALTER TABLE stock_batches ADD COLUMN quarantine_reason TEXT;

CREATE TABLE pick_lists (
  id          INTEGER PRIMARY KEY,
  code        TEXT UNIQUE,
  invoice_id  INTEGER NOT NULL REFERENCES invoices(id),
  status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','picking','picked','packed','cancelled')),
  picker_id   INTEGER REFERENCES accounts(id),
  created_by  INTEGER REFERENCES accounts(id),
  created_at  TEXT NOT NULL,
  started_at  TEXT,
  picked_at   TEXT,
  packed_at   TEXT,
  note        TEXT
);
CREATE INDEX idx_pick_invoice ON pick_lists(invoice_id);
CREATE INDEX idx_pick_status ON pick_lists(status);

CREATE TABLE pick_list_items (
  id              INTEGER PRIMARY KEY,
  pick_list_id    INTEGER NOT NULL REFERENCES pick_lists(id) ON DELETE CASCADE,
  invoice_item_id INTEGER REFERENCES invoice_items(id),
  product_id      INTEGER NOT NULL REFERENCES products(id),
  qty             INTEGER NOT NULL CHECK (qty > 0),
  picked_qty      INTEGER NOT NULL DEFAULT 0 CHECK (picked_qty >= 0),
  short_reason    TEXT
);
CREATE INDEX idx_pli_list ON pick_list_items(pick_list_id);

CREATE TABLE wh_exceptions (
  id           INTEGER PRIMARY KEY,
  code         TEXT UNIQUE,
  kind         TEXT NOT NULL CHECK (kind IN ('wrong_item','short_pick','damaged','count_variance','other')),
  status       TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved')),
  product_id   INTEGER REFERENCES products(id),
  batch_id     INTEGER REFERENCES stock_batches(id),
  pick_list_id INTEGER REFERENCES pick_lists(id),
  qty          INTEGER,
  note         TEXT,
  created_by   INTEGER REFERENCES accounts(id),
  created_at   TEXT NOT NULL,
  resolved_by  INTEGER REFERENCES accounts(id),
  resolved_at  TEXT,
  resolution   TEXT
);
CREATE INDEX idx_whx_status ON wh_exceptions(status, created_at);

CREATE TABLE stocktakes (
  id           INTEGER PRIMARY KEY,
  code         TEXT UNIQUE,
  warehouse_id INTEGER NOT NULL REFERENCES warehouses(id),
  status       TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','posted','cancelled')),
  note         TEXT,
  created_by   INTEGER REFERENCES accounts(id),
  created_at   TEXT NOT NULL,
  posted_at    TEXT
);
CREATE TABLE stocktake_lines (
  id           INTEGER PRIMARY KEY,
  stocktake_id INTEGER NOT NULL REFERENCES stocktakes(id) ON DELETE CASCADE,
  product_id   INTEGER NOT NULL REFERENCES products(id),
  system_qty   INTEGER NOT NULL,
  counted_qty  INTEGER,
  applied      INTEGER NOT NULL DEFAULT 0,
  apply_error  TEXT
);
CREATE INDEX idx_stl_take ON stocktake_lines(stocktake_id);

-- Cold chain / quality
CREATE TABLE storage_zones (
  id           INTEGER PRIMARY KEY,
  name         TEXT NOT NULL,
  warehouse_id INTEGER REFERENCES warehouses(id),
  min_c        REAL NOT NULL,
  max_c        REAL NOT NULL,
  active       INTEGER NOT NULL DEFAULT 1,
  created_at   TEXT NOT NULL,
  CHECK (min_c < max_c)
);
CREATE TABLE temp_logs (
  id        INTEGER PRIMARY KEY,
  zone_id   INTEGER NOT NULL REFERENCES storage_zones(id),
  temp_c    REAL NOT NULL,
  in_range  INTEGER NOT NULL,
  logged_at TEXT NOT NULL,
  logged_by INTEGER REFERENCES accounts(id),
  source    TEXT NOT NULL DEFAULT 'manual',
  note      TEXT
);
CREATE INDEX idx_temp_zone ON temp_logs(zone_id, logged_at);

CREATE TABLE non_conformances (
  id                INTEGER PRIMARY KEY,
  code              TEXT UNIQUE,
  source            TEXT NOT NULL DEFAULT 'other' CHECK (source IN ('temperature','receipt','customer','audit','recall','other')),
  severity          TEXT NOT NULL DEFAULT 'minor' CHECK (severity IN ('minor','major','critical')),
  status            TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed')),
  zone_id           INTEGER REFERENCES storage_zones(id),
  batch_id          INTEGER REFERENCES stock_batches(id),
  product_id        INTEGER REFERENCES products(id),
  description       TEXT NOT NULL,
  corrective_action TEXT,
  created_by        INTEGER REFERENCES accounts(id),
  created_at        TEXT NOT NULL,
  closed_by         INTEGER REFERENCES accounts(id),
  closed_at         TEXT
);
CREATE INDEX idx_nc_status ON non_conformances(status, created_at);

CREATE TABLE recalls (
  id                 INTEGER PRIMARY KEY,
  code               TEXT UNIQUE,
  batch_id           INTEGER NOT NULL REFERENCES stock_batches(id),
  reason             TEXT NOT NULL,
  status             TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','closed')),
  customers_notified INTEGER NOT NULL DEFAULT 0,
  created_by         INTEGER REFERENCES accounts(id),
  created_at         TEXT NOT NULL,
  closed_at          TEXT,
  close_note         TEXT
);
CREATE INDEX idx_recall_batch ON recalls(batch_id, status);
