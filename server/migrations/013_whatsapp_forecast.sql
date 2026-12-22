-- Stage 12: inbound WhatsApp messages (staff turn them into orders) and manual cash-flow plan items.
CREATE TABLE wa_messages (
  id              INTEGER PRIMARY KEY,
  wa_message_id   TEXT NOT NULL UNIQUE,                 -- Meta's message id, so a retried webhook is stored once
  from_number     TEXT NOT NULL,
  account_id      INTEGER REFERENCES accounts(id),
  msg_type        TEXT NOT NULL DEFAULT 'text',
  body            TEXT NOT NULL DEFAULT '',
  parsed          TEXT,                                 -- JSON: one entry per recognised order line
  status          TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','converted','rejected')),
  reservation_id  INTEGER REFERENCES reservations(id),
  note            TEXT,
  handled_by      INTEGER REFERENCES accounts(id),
  handled_at      TEXT,
  received_at     TEXT NOT NULL
);
CREATE INDEX idx_wa_status ON wa_messages(status, received_at);
CREATE TABLE cash_plan_items (
  id         INTEGER PRIMARY KEY,
  plan_date  TEXT NOT NULL,
  label      TEXT NOT NULL,
  amount_p   INTEGER NOT NULL CHECK (amount_p > 0),
  direction  TEXT NOT NULL CHECK (direction IN ('in','out')),
  repeat     TEXT NOT NULL DEFAULT 'none' CHECK (repeat IN ('none','weekly','monthly')),
  active     INTEGER NOT NULL DEFAULT 1,
  note       TEXT,
  created_at TEXT NOT NULL
);
