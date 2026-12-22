-- Stage 10: repacking / bill of materials, and HR records (employees, leave, attendance, payroll records).
CREATE TABLE boms (
  id                INTEGER PRIMARY KEY,
  code              TEXT UNIQUE,
  name              TEXT NOT NULL,
  output_product_id INTEGER NOT NULL REFERENCES products(id),
  output_qty        INTEGER NOT NULL CHECK (output_qty > 0),     -- sale units produced by one run
  labour_p          INTEGER NOT NULL DEFAULT 0 CHECK (labour_p >= 0),   -- labour cost of one run, information only
  shelf_life_days   INTEGER,
  notes             TEXT,
  active            INTEGER NOT NULL DEFAULT 1,
  created_at        TEXT NOT NULL
);
CREATE TABLE bom_items (
  id         INTEGER PRIMARY KEY,
  bom_id     INTEGER NOT NULL REFERENCES boms(id) ON DELETE CASCADE,
  product_id INTEGER NOT NULL REFERENCES products(id),
  qty        INTEGER NOT NULL CHECK (qty > 0)                    -- sale units of the component per run
);
CREATE INDEX idx_bomi_bom ON bom_items(bom_id);

CREATE TABLE production_orders (
  id              INTEGER PRIMARY KEY,
  code            TEXT UNIQUE,
  bom_id          INTEGER NOT NULL REFERENCES boms(id),
  runs            INTEGER NOT NULL CHECK (runs > 0),
  status          TEXT NOT NULL DEFAULT 'planned' CHECK (status IN ('planned','done','cancelled')),
  warehouse_id    INTEGER REFERENCES warehouses(id),
  planned_date    TEXT,
  note            TEXT,
  created_by      INTEGER REFERENCES accounts(id),
  created_at      TEXT NOT NULL,
  completed_by    INTEGER REFERENCES accounts(id),
  completed_at    TEXT,
  output_batch_id INTEGER REFERENCES stock_batches(id),
  expected_qty    INTEGER,
  output_qty      INTEGER,
  material_cost_p INTEGER,
  labour_p        INTEGER,
  unit_cost_p     INTEGER
);
CREATE INDEX idx_prod_status ON production_orders(status);

-- HR. National Insurance numbers and bank details are deliberately not stored.
CREATE TABLE employees (
  id               INTEGER PRIMARY KEY,
  code             TEXT UNIQUE,
  account_id       INTEGER UNIQUE REFERENCES accounts(id),      -- optional login for self-service (leave, clock in)
  name             TEXT NOT NULL,
  job_title        TEXT,
  department       TEXT,
  email            TEXT,
  phone            TEXT,
  employment_type  TEXT NOT NULL DEFAULT 'full_time' CHECK (employment_type IN ('full_time','part_time','casual','contractor')),
  pay_type         TEXT NOT NULL DEFAULT 'salary' CHECK (pay_type IN ('salary','hourly')),
  pay_rate_p       INTEGER NOT NULL DEFAULT 0 CHECK (pay_rate_p >= 0),   -- yearly salary, or hourly rate, in pence
  hours_per_week   REAL NOT NULL DEFAULT 40,
  leave_days       REAL NOT NULL DEFAULT 28,                    -- yearly entitlement, bank holidays included
  start_date       TEXT,
  end_date         TEXT,
  status           TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','left')),
  notes            TEXT,
  created_at       TEXT NOT NULL
);
CREATE TABLE leave_requests (
  id          INTEGER PRIMARY KEY,
  employee_id INTEGER NOT NULL REFERENCES employees(id),
  kind        TEXT NOT NULL CHECK (kind IN ('annual','sick','unpaid','other')),
  from_date   TEXT NOT NULL,
  to_date     TEXT NOT NULL,
  days        REAL NOT NULL,
  status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','cancelled')),
  note        TEXT,
  decided_by  INTEGER REFERENCES accounts(id),
  decided_at  TEXT,
  decision_note TEXT,
  created_at  TEXT NOT NULL
);
CREATE INDEX idx_leave_emp ON leave_requests(employee_id, from_date);
CREATE TABLE attendance (
  id          INTEGER PRIMARY KEY,
  employee_id INTEGER NOT NULL REFERENCES employees(id),
  work_date   TEXT NOT NULL,
  clock_in    TEXT NOT NULL,
  clock_out   TEXT,
  minutes     INTEGER,
  source      TEXT NOT NULL DEFAULT 'clock' CHECK (source IN ('clock','manual')),
  note        TEXT
);
CREATE INDEX idx_att_emp ON attendance(employee_id, work_date);
CREATE TABLE payroll_records (
  id           INTEGER PRIMARY KEY,
  employee_id  INTEGER NOT NULL REFERENCES employees(id),
  period_start TEXT NOT NULL,
  period_end   TEXT NOT NULL,
  gross_p      INTEGER NOT NULL CHECK (gross_p >= 0),
  tax_p        INTEGER NOT NULL DEFAULT 0 CHECK (tax_p >= 0),
  ni_p         INTEGER NOT NULL DEFAULT 0 CHECK (ni_p >= 0),
  other_p      INTEGER NOT NULL DEFAULT 0 CHECK (other_p >= 0),
  net_p        INTEGER NOT NULL,
  status       TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','paid')),
  paid_at      TEXT,
  note         TEXT,
  created_by   INTEGER REFERENCES accounts(id),
  created_at   TEXT NOT NULL
);
CREATE INDEX idx_pay_emp ON payroll_records(employee_id, period_start);
