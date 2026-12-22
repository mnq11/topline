-- Phase 3 / step 2: several warehouses. Company-level stock (inventory_balances) stays the single source of truth for
-- reservations; warehouse_stock says where the physical units are (the two always add up, see warehouses.sync).
CREATE TABLE warehouses (
  id         INTEGER PRIMARY KEY,
  code       TEXT UNIQUE,
  name       TEXT NOT NULL,
  address    TEXT,
  city       TEXT,
  postcode   TEXT,
  phone      TEXT,
  is_default INTEGER NOT NULL DEFAULT 0,
  active     INTEGER NOT NULL DEFAULT 1,
  notes      TEXT,
  created_at TEXT NOT NULL
);
INSERT INTO warehouses(id,code,name,address,city,postcode,is_default,created_at)
  VALUES(1,'WH-01','Main warehouse','21 Albion Road','Birmingham','B11 2NR',1,strftime('%Y-%m-%dT%H:%M:%SZ','now'));

CREATE TABLE warehouse_stock (
  warehouse_id INTEGER NOT NULL REFERENCES warehouses(id),
  product_id   INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  qty          INTEGER NOT NULL DEFAULT 0 CHECK (qty >= 0),
  PRIMARY KEY (warehouse_id, product_id)
);
INSERT INTO warehouse_stock(warehouse_id,product_id,qty) SELECT 1, product_id, on_hand FROM inventory_balances WHERE on_hand>0;

ALTER TABLE stock_batches ADD COLUMN warehouse_id INTEGER NOT NULL DEFAULT 1;
ALTER TABLE stock_receipts ADD COLUMN warehouse_id INTEGER NOT NULL DEFAULT 1;
ALTER TABLE invoice_item_batches ADD COLUMN warehouse_id INTEGER REFERENCES warehouses(id);
CREATE INDEX idx_batches_wh ON stock_batches(warehouse_id, product_id);

CREATE TABLE stock_transfers (
  id           INTEGER PRIMARY KEY,
  code         TEXT UNIQUE,
  from_wh_id   INTEGER NOT NULL REFERENCES warehouses(id),
  to_wh_id     INTEGER NOT NULL REFERENCES warehouses(id),
  note         TEXT,
  by_account_id INTEGER REFERENCES accounts(id),
  created_at   TEXT NOT NULL,
  CHECK (from_wh_id <> to_wh_id)
);
CREATE TABLE stock_transfer_items (
  id          INTEGER PRIMARY KEY,
  transfer_id INTEGER NOT NULL REFERENCES stock_transfers(id) ON DELETE CASCADE,
  product_id  INTEGER NOT NULL REFERENCES products(id),
  qty         INTEGER NOT NULL CHECK (qty > 0),
  batch_id    INTEGER REFERENCES stock_batches(id)
);
