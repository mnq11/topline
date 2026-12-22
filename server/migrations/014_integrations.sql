-- Stage 13: API keys for reporting tools (Power BI, Excel, an accountant's scripts) and sensor feeds.
-- Only a SHA-256 of the key is stored; the key itself is shown once when it is created.
CREATE TABLE api_keys (
  id            INTEGER PRIMARY KEY,
  name          TEXT NOT NULL,
  prefix        TEXT NOT NULL,
  key_hash      TEXT NOT NULL UNIQUE,
  scopes        TEXT NOT NULL,                  -- comma list: bi, ingest
  created_by_id INTEGER REFERENCES accounts(id),
  created_at    TEXT NOT NULL,
  last_used_at  TEXT,
  revoked_at    TEXT
);
