-- Stage 11: cash-and-carry point of sale, CRM (leads and customer activity) and support tickets with SLA.
CREATE TABLE pos_shifts (
  id               INTEGER PRIMARY KEY,
  code             TEXT UNIQUE,
  cashier_id       INTEGER NOT NULL REFERENCES accounts(id),
  status           TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed')),
  opening_float_p  INTEGER NOT NULL DEFAULT 0 CHECK (opening_float_p >= 0),
  opened_at        TEXT NOT NULL,
  closed_at        TEXT,
  expected_cash_p  INTEGER,
  counted_cash_p   INTEGER,
  variance_p       INTEGER,
  note             TEXT
);
CREATE UNIQUE INDEX idx_pos_one_open ON pos_shifts(cashier_id) WHERE status='open';
CREATE TABLE pos_sales (
  id          INTEGER PRIMARY KEY,
  code        TEXT UNIQUE,
  shift_id    INTEGER NOT NULL REFERENCES pos_shifts(id),
  invoice_id  INTEGER NOT NULL REFERENCES invoices(id),
  cashier_id  INTEGER NOT NULL REFERENCES accounts(id),
  customer_id INTEGER NOT NULL REFERENCES accounts(id),
  total_p     INTEGER NOT NULL,
  cash_p      INTEGER NOT NULL DEFAULT 0,        -- cash kept in the drawer (change already deducted)
  card_p      INTEGER NOT NULL DEFAULT 0,
  other_p     INTEGER NOT NULL DEFAULT 0,
  tendered_p  INTEGER NOT NULL DEFAULT 0,        -- cash handed over by the customer
  change_p    INTEGER NOT NULL DEFAULT 0,
  created_at  TEXT NOT NULL
);
CREATE INDEX idx_pos_sales_shift ON pos_sales(shift_id);

CREATE TABLE leads (
  id               INTEGER PRIMARY KEY,
  code             TEXT UNIQUE,
  name             TEXT NOT NULL,
  business_name    TEXT,
  phone            TEXT,
  email            TEXT,
  city             TEXT,
  source           TEXT NOT NULL DEFAULT 'other' CHECK (source IN ('walk_in','referral','phone','whatsapp','website','visit','other')),
  status           TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','contacted','qualified','won','lost')),
  owner_id         INTEGER REFERENCES accounts(id),
  est_monthly_p    INTEGER NOT NULL DEFAULT 0,
  next_action_date TEXT,
  lost_reason      TEXT,
  customer_id      INTEGER REFERENCES accounts(id),
  notes            TEXT,
  created_at       TEXT NOT NULL,
  updated_at       TEXT NOT NULL
);
CREATE INDEX idx_leads_status ON leads(status);
CREATE TABLE crm_activities (
  id          INTEGER PRIMARY KEY,
  lead_id     INTEGER REFERENCES leads(id),
  customer_id INTEGER REFERENCES accounts(id),
  kind        TEXT NOT NULL CHECK (kind IN ('call','visit','email','whatsapp','note','task')),
  summary     TEXT NOT NULL,
  due_date    TEXT,
  done        INTEGER NOT NULL DEFAULT 1,
  by_account_id INTEGER REFERENCES accounts(id),
  created_at  TEXT NOT NULL,
  CHECK (lead_id IS NOT NULL OR customer_id IS NOT NULL)
);
CREATE INDEX idx_act_lead ON crm_activities(lead_id);
CREATE INDEX idx_act_cust ON crm_activities(customer_id);

CREATE TABLE tickets (
  id                INTEGER PRIMARY KEY,
  code              TEXT UNIQUE,
  customer_id       INTEGER REFERENCES accounts(id),
  subject           TEXT NOT NULL,
  category          TEXT NOT NULL DEFAULT 'other' CHECK (category IN ('order','delivery','product','invoice','other')),
  priority          TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('low','normal','high','urgent')),
  status            TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','pending','resolved','closed')),
  assigned_to       INTEGER REFERENCES accounts(id),
  invoice_id        INTEGER REFERENCES invoices(id),
  created_by        INTEGER NOT NULL REFERENCES accounts(id),
  sla_due_at        TEXT NOT NULL,
  first_response_at TEXT,
  resolved_at       TEXT,
  sla_alerted       INTEGER NOT NULL DEFAULT 0,
  created_at        TEXT NOT NULL,
  updated_at        TEXT NOT NULL
);
CREATE INDEX idx_tickets_status ON tickets(status, sla_due_at);
CREATE INDEX idx_tickets_cust ON tickets(customer_id);
CREATE TABLE ticket_messages (
  id         INTEGER PRIMARY KEY,
  ticket_id  INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
  author_id  INTEGER NOT NULL REFERENCES accounts(id),
  body       TEXT NOT NULL,
  internal   INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_tmsg_ticket ON ticket_messages(ticket_id);

INSERT OR IGNORE INTO settings(key,value) VALUES ('ticket_sla_urgent_hours','4'), ('ticket_sla_high_hours','8'), ('ticket_sla_normal_hours','24'), ('ticket_sla_low_hours','72'), ('quiet_customer_days','30');
