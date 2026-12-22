-- Fleet (extends vehicles), assets and maintenance work orders.
ALTER TABLE vehicles ADD COLUMN make TEXT;
ALTER TABLE vehicles ADD COLUMN model TEXT;
ALTER TABLE vehicles ADD COLUMN year INTEGER;
ALTER TABLE vehicles ADD COLUMN vin TEXT;
ALTER TABLE vehicles ADD COLUMN fuel_type TEXT;
ALTER TABLE vehicles ADD COLUMN mot_due TEXT;
ALTER TABLE vehicles ADD COLUMN insurance_due TEXT;
ALTER TABLE vehicles ADD COLUMN tax_due TEXT;
ALTER TABLE vehicles ADD COLUMN service_interval_km INTEGER;
ALTER TABLE vehicles ADD COLUMN service_interval_days INTEGER;
ALTER TABLE vehicles ADD COLUMN odometer_km INTEGER NOT NULL DEFAULT 0;
ALTER TABLE vehicles ADD COLUMN notes TEXT;

CREATE TABLE fuel_logs (
  id          INTEGER PRIMARY KEY,
  vehicle_id  INTEGER NOT NULL REFERENCES vehicles(id),
  date        TEXT NOT NULL,
  litres      REAL NOT NULL CHECK (litres > 0),
  cost_p      INTEGER NOT NULL DEFAULT 0 CHECK (cost_p >= 0),
  odometer_km INTEGER,
  driver_id   INTEGER REFERENCES accounts(id),
  note        TEXT,
  created_at  TEXT NOT NULL
);
CREATE INDEX idx_fuel_vehicle ON fuel_logs(vehicle_id, date);

CREATE TABLE vehicle_services (
  id            INTEGER PRIMARY KEY,
  vehicle_id    INTEGER NOT NULL REFERENCES vehicles(id),
  date          TEXT NOT NULL,
  kind          TEXT NOT NULL CHECK (kind IN ('service','mot','repair','tyres','other')),
  odometer_km   INTEGER,
  cost_p        INTEGER NOT NULL DEFAULT 0 CHECK (cost_p >= 0),
  supplier      TEXT,
  note          TEXT,
  created_by_id INTEGER REFERENCES accounts(id),
  created_at    TEXT NOT NULL
);
CREATE INDEX idx_vservice_vehicle ON vehicle_services(vehicle_id, date);

CREATE TABLE vehicle_checks (
  id          INTEGER PRIMARY KEY,
  vehicle_id  INTEGER NOT NULL REFERENCES vehicles(id),
  driver_id   INTEGER NOT NULL REFERENCES accounts(id),
  date        TEXT NOT NULL,
  odometer_km INTEGER,
  passed      INTEGER NOT NULL CHECK (passed IN (0,1)),
  defects     TEXT,
  work_order_id INTEGER,
  created_at  TEXT NOT NULL
);
CREATE INDEX idx_vcheck_vehicle ON vehicle_checks(vehicle_id, date);

CREATE TABLE fleet_alert_log (
  vehicle_id  INTEGER NOT NULL,
  kind        TEXT NOT NULL,
  due         TEXT NOT NULL,
  notified_at TEXT NOT NULL,
  PRIMARY KEY (vehicle_id, kind, due)
);

CREATE TABLE assets (
  id             INTEGER PRIMARY KEY,
  code           TEXT UNIQUE,
  name           TEXT NOT NULL,
  category       TEXT NOT NULL DEFAULT 'other' CHECK (category IN ('chiller','forklift','racking','scales','vehicle_equipment','it','building','other')),
  warehouse_id   INTEGER REFERENCES warehouses(id),
  serial_no      TEXT,
  supplier       TEXT,
  purchase_date  TEXT,
  cost_p         INTEGER CHECK (cost_p IS NULL OR cost_p >= 0),
  warranty_until TEXT,
  status         TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','repair','retired')),
  notes          TEXT,
  created_at     TEXT NOT NULL
);

CREATE TABLE asset_schedules (
  id         INTEGER PRIMARY KEY,
  asset_id   INTEGER NOT NULL REFERENCES assets(id),
  title      TEXT NOT NULL,
  every_days INTEGER NOT NULL CHECK (every_days > 0),
  next_due   TEXT NOT NULL,
  priority   TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('low','normal','high','urgent')),
  active     INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE work_orders (
  id            INTEGER PRIMARY KEY,
  code          TEXT UNIQUE,
  asset_id      INTEGER REFERENCES assets(id),
  vehicle_id    INTEGER REFERENCES vehicles(id),
  schedule_id   INTEGER REFERENCES asset_schedules(id),
  title         TEXT NOT NULL,
  description   TEXT,
  priority      TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('low','normal','high','urgent')),
  status        TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','in_progress','done','cancelled')),
  assigned_to_id INTEGER REFERENCES accounts(id),
  requested_by_id INTEGER REFERENCES accounts(id),
  due_at        TEXT NOT NULL,
  created_at    TEXT NOT NULL,
  started_at    TEXT,
  completed_at  TEXT,
  cost_p        INTEGER NOT NULL DEFAULT 0 CHECK (cost_p >= 0),
  resolution    TEXT,
  overdue_notified INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_wo_status ON work_orders(status, due_at);
CREATE INDEX idx_wo_asset ON work_orders(asset_id);
CREATE INDEX idx_wo_vehicle ON work_orders(vehicle_id);

INSERT OR IGNORE INTO settings(key,value) VALUES
  ('sla_urgent_hours','4'),('sla_high_hours','24'),('sla_normal_hours','72'),('sla_low_hours','168');
