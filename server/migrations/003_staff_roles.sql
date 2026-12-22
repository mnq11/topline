-- Phase 3 / step 1: staff roles (warehouse, accountant, driver) + per-account credit, terms and messaging preferences.
-- SQLite cannot alter a CHECK constraint, so the accounts table is rebuilt (rows and ids are preserved).
PRAGMA foreign_keys=OFF;

CREATE TABLE accounts_new (
  id            INTEGER PRIMARY KEY,
  code          TEXT UNIQUE,
  role          TEXT NOT NULL CHECK (role IN ('admin','distributor','customer','warehouse','accountant','driver')),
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
  notes         TEXT,
  credit_limit_p INTEGER CHECK (credit_limit_p IS NULL OR credit_limit_p >= 0),   -- NULL = no limit
  credit_hold   INTEGER NOT NULL DEFAULT 0,
  payment_terms_days INTEGER,                                                        -- NULL = company default
  lang          TEXT NOT NULL DEFAULT 'ar' CHECK (lang IN ('ar','en')),
  notify_email  INTEGER NOT NULL DEFAULT 1,
  notify_whatsapp INTEGER NOT NULL DEFAULT 0,
  whatsapp_number TEXT
);
INSERT INTO accounts_new(id,code,role,status,name,business_name,email,phone,address,city,postcode,password_hash,
                         must_change_password,created_by_id,created_at,approved_by_id,approved_at,notes)
  SELECT id,code,role,status,name,business_name,email,phone,address,city,postcode,password_hash,
         must_change_password,created_by_id,created_at,approved_by_id,approved_at,notes FROM accounts;
DROP TABLE accounts;
ALTER TABLE accounts_new RENAME TO accounts;
CREATE INDEX idx_accounts_created_by ON accounts(created_by_id);

PRAGMA foreign_keys=ON;
