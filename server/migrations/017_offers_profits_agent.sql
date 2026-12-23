-- Distributor profits, offers with their own catalogue, WhatsApp enquiry agent, order requests sent from a customer's basket.

-- ---- distributor profit: (price registered for the distributor) vs (price charged to the customer), frozen on the invoice line ----
ALTER TABLE invoices ADD COLUMN distributor_id INTEGER REFERENCES accounts(id);
ALTER TABLE invoice_items ADD COLUMN dist_unit_p INTEGER;                       -- distributor's own unit price at the time; NULL = no distributor
ALTER TABLE invoice_items ADD COLUMN dist_profit_p INTEGER NOT NULL DEFAULT 0;
ALTER TABLE credit_note_items ADD COLUMN dist_profit_p INTEGER NOT NULL DEFAULT 0;
CREATE INDEX idx_invoices_distributor ON invoices(distributor_id);

CREATE TABLE distributor_payouts (
  id             INTEGER PRIMARY KEY,
  code           TEXT UNIQUE,
  distributor_id INTEGER NOT NULL REFERENCES accounts(id),
  amount_p       INTEGER NOT NULL CHECK (amount_p > 0),
  method         TEXT NOT NULL,
  reference      TEXT,
  paid_on        TEXT NOT NULL,
  by_account_id  INTEGER REFERENCES accounts(id),
  created_at     TEXT NOT NULL
);
CREATE INDEX idx_payouts_distributor ON distributor_payouts(distributor_id);

INSERT OR IGNORE INTO ledger_accounts(code,name_en,name_ar,type,system) VALUES
 ('2350','Distributor profits payable','أرباح الموزّعين المستحقة','liability',1),
 ('5950','Distributor profit share','حصة أرباح الموزّعين','expense',1);

-- ---- offers ----
CREATE TABLE offers (
  id         INTEGER PRIMARY KEY,
  code       TEXT UNIQUE,
  owner_id   INTEGER NOT NULL REFERENCES accounts(id),        -- administrator: every customer; distributor: that distributor's customers
  title      TEXT NOT NULL,
  note       TEXT,
  valid_from TEXT NOT NULL,
  valid_to   TEXT NOT NULL,
  status     TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','active','ended')),
  token      TEXT NOT NULL UNIQUE,                            -- public catalogue link
  created_at TEXT NOT NULL
);
CREATE TABLE offer_items (
  offer_id   INTEGER NOT NULL REFERENCES offers(id) ON DELETE CASCADE,
  product_id INTEGER NOT NULL REFERENCES products(id),
  price_p    INTEGER NOT NULL CHECK (price_p > 0),
  min_qty    INTEGER NOT NULL DEFAULT 1 CHECK (min_qty >= 1),
  PRIMARY KEY (offer_id, product_id)
);
CREATE TABLE offer_sends (
  offer_id   INTEGER NOT NULL REFERENCES offers(id) ON DELETE CASCADE,
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  channel    TEXT NOT NULL CHECK (channel IN ('email','whatsapp')),
  auto       INTEGER NOT NULL DEFAULT 0,                      -- 1 = queued by the system, 0 = opened by hand in the user's own app
  sent_at    TEXT NOT NULL,
  PRIMARY KEY (offer_id, account_id, channel)
);
ALTER TABLE accounts ADD COLUMN offers_opt_out INTEGER NOT NULL DEFAULT 0;

-- ---- basket sent by a customer to the distributor / company ----
CREATE TABLE order_requests (
  id             INTEGER PRIMARY KEY,
  code           TEXT UNIQUE,
  customer_id    INTEGER NOT NULL REFERENCES accounts(id),
  items          TEXT NOT NULL,                               -- JSON [{product_id, qty}]
  note           TEXT,
  status         TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','converted','rejected','cancelled')),
  reservation_id INTEGER REFERENCES reservations(id),
  created_at     TEXT NOT NULL,
  handled_by     INTEGER REFERENCES accounts(id),
  handled_at     TEXT
);
CREATE INDEX idx_order_requests ON order_requests(status, customer_id);

-- ---- WhatsApp agent: 'answered' joins the status list (a CHECK cannot be altered in place) ----
CREATE TABLE wa_messages_new (
  id              INTEGER PRIMARY KEY,
  wa_message_id   TEXT NOT NULL UNIQUE,
  from_number     TEXT NOT NULL,
  account_id      INTEGER REFERENCES accounts(id),
  msg_type        TEXT NOT NULL DEFAULT 'text',
  body            TEXT NOT NULL DEFAULT '',
  parsed          TEXT,
  status          TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','converted','rejected','answered')),
  reservation_id  INTEGER REFERENCES reservations(id),
  note            TEXT,
  handled_by      INTEGER REFERENCES accounts(id),
  handled_at      TEXT,
  received_at     TEXT NOT NULL,
  intent          TEXT,
  reply           TEXT,                                       -- what the agent answered (or suggests, when it could not send)
  replied_at      TEXT
);
INSERT INTO wa_messages_new(id,wa_message_id,from_number,account_id,msg_type,body,parsed,status,reservation_id,note,handled_by,handled_at,received_at)
  SELECT id,wa_message_id,from_number,account_id,msg_type,body,parsed,status,reservation_id,note,handled_by,handled_at,received_at FROM wa_messages;
DROP TABLE wa_messages;
ALTER TABLE wa_messages_new RENAME TO wa_messages;
CREATE INDEX idx_wa_status ON wa_messages(status, received_at);
CREATE INDEX idx_wa_from ON wa_messages(from_number, replied_at);

INSERT OR IGNORE INTO settings(key,value) VALUES ('wa_agent_on','1'),('wa_agent_prices','1');
