-- Outbound messages (email / WhatsApp) and password-reset tokens.
CREATE TABLE outbox (
  id          INTEGER PRIMARY KEY,
  account_id  INTEGER REFERENCES accounts(id),
  channel     TEXT NOT NULL CHECK (channel IN ('email','whatsapp')),
  to_addr     TEXT NOT NULL,
  subject     TEXT,
  body        TEXT NOT NULL,
  kind        TEXT,
  status      TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','sent','failed','expired')),
  attempts    INTEGER NOT NULL DEFAULT 0,
  last_error  TEXT,
  next_try_at TEXT,
  created_at  TEXT NOT NULL,
  sent_at     TEXT
);
CREATE INDEX idx_outbox_status ON outbox(status, next_try_at);
CREATE INDEX idx_outbox_account ON outbox(account_id);

CREATE TABLE password_resets (
  id          INTEGER PRIMARY KEY,
  account_id  INTEGER NOT NULL REFERENCES accounts(id),
  token_hash  TEXT NOT NULL UNIQUE,
  created_at  TEXT NOT NULL,
  expires_at  TEXT NOT NULL,
  used_at     TEXT
);
CREATE INDEX idx_pwreset_account ON password_resets(account_id, created_at);
