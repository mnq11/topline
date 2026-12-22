-- Vehicles (extended by the fleet module) and deliveries with a status history.
CREATE TABLE vehicles (
  id          INTEGER PRIMARY KEY,
  code        TEXT UNIQUE,
  plate       TEXT NOT NULL UNIQUE,
  name        TEXT NOT NULL,
  kind        TEXT NOT NULL DEFAULT 'van',
  capacity_kg INTEGER,
  active      INTEGER NOT NULL DEFAULT 1,
  created_at  TEXT NOT NULL
);

CREATE TABLE deliveries (
  id              INTEGER PRIMARY KEY,
  code            TEXT UNIQUE,
  invoice_id      INTEGER NOT NULL REFERENCES invoices(id),
  customer_account_id INTEGER NOT NULL REFERENCES accounts(id),
  warehouse_id    INTEGER REFERENCES warehouses(id),
  driver_id       INTEGER REFERENCES accounts(id),
  vehicle_id      INTEGER REFERENCES vehicles(id),
  status          TEXT NOT NULL DEFAULT 'planned' CHECK (status IN ('planned','out','delivered','failed','cancelled')),
  scheduled_date  TEXT NOT NULL,
  window_from     TEXT,
  window_to       TEXT,
  seq             INTEGER NOT NULL DEFAULT 0,
  ship_to         TEXT NOT NULL,
  contact_phone   TEXT,
  note            TEXT,
  received_by     TEXT,
  failure_reason  TEXT,
  out_at          TEXT,
  done_at         TEXT,
  created_by_id   INTEGER REFERENCES accounts(id),
  created_at      TEXT NOT NULL
);
CREATE INDEX idx_deliv_date ON deliveries(scheduled_date, status);
CREATE INDEX idx_deliv_driver ON deliveries(driver_id, scheduled_date);
CREATE UNIQUE INDEX idx_deliv_one_active ON deliveries(invoice_id) WHERE status IN ('planned','out');

CREATE TABLE delivery_events (
  id          INTEGER PRIMARY KEY,
  delivery_id INTEGER NOT NULL REFERENCES deliveries(id) ON DELETE CASCADE,
  status      TEXT NOT NULL,
  note        TEXT,
  by_account_id INTEGER REFERENCES accounts(id),
  at          TEXT NOT NULL
);
CREATE INDEX idx_dev_delivery ON delivery_events(delivery_id);
