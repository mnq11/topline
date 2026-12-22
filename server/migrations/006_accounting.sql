-- Double-entry ledger. Money is integer pence. A journal entry must balance; entries are never edited, only reversed.
CREATE TABLE ledger_accounts (
  id       INTEGER PRIMARY KEY,
  code     TEXT NOT NULL UNIQUE,
  name_en  TEXT NOT NULL,
  name_ar  TEXT NOT NULL,
  type     TEXT NOT NULL CHECK (type IN ('asset','liability','equity','income','expense')),
  system   INTEGER NOT NULL DEFAULT 0,
  active   INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE journal_entries (
  id          INTEGER PRIMARY KEY,
  code        TEXT UNIQUE,
  entry_date  TEXT NOT NULL,
  memo        TEXT,
  source_type TEXT,
  source_id   INTEGER,
  kind        TEXT NOT NULL DEFAULT 'auto' CHECK (kind IN ('auto','opening','manual','reversal')),
  reverses_id INTEGER REFERENCES journal_entries(id),
  created_by_id INTEGER REFERENCES accounts(id),
  created_at  TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_je_source ON journal_entries(source_type, source_id) WHERE source_type IS NOT NULL;
CREATE INDEX idx_je_date ON journal_entries(entry_date);

CREATE TABLE journal_lines (
  id          INTEGER PRIMARY KEY,
  entry_id    INTEGER NOT NULL REFERENCES journal_entries(id) ON DELETE CASCADE,
  account_id  INTEGER NOT NULL REFERENCES ledger_accounts(id),
  debit_p     INTEGER NOT NULL DEFAULT 0 CHECK (debit_p >= 0),
  credit_p    INTEGER NOT NULL DEFAULT 0 CHECK (credit_p >= 0),
  memo        TEXT,
  CHECK (NOT (debit_p > 0 AND credit_p > 0))
);
CREATE INDEX idx_jl_entry ON journal_lines(entry_id);
CREATE INDEX idx_jl_account ON journal_lines(account_id);

-- bank statement lines for reconciliation
CREATE TABLE bank_lines (
  id           INTEGER PRIMARY KEY,
  line_date    TEXT NOT NULL,
  description  TEXT,
  amount_p     INTEGER NOT NULL CHECK (amount_p <> 0),     -- + money in, - money out
  match_type   TEXT CHECK (match_type IN ('payment','supplier_payment','journal')),
  match_id     INTEGER,
  batch        TEXT,
  created_at   TEXT NOT NULL,
  UNIQUE (line_date, description, amount_p, batch)
);

ALTER TABLE supplier_bills ADD COLUMN expense_account TEXT;

INSERT INTO ledger_accounts(code,name_en,name_ar,type,system) VALUES
 ('1000','Bank account','الحساب البنكي','asset',1),
 ('1010','Cash in hand','النقدية','asset',1),
 ('1100','Trade receivables','ذمم العملاء المدينة','asset',1),
 ('1200','Inventory','المخزون','asset',1),
 ('2000','Trade payables','ذمم الموردين الدائنة','liability',1),
 ('2100','Goods received not invoiced','بضاعة مستلمة لم تُفوتر','liability',1),
 ('2200','VAT on sales (output)','ضريبة المبيعات المستحقة','liability',1),
 ('2210','VAT on purchases (input)','ضريبة المشتريات القابلة للاسترداد','asset',1),
 ('3000','Owner equity / opening balances','حقوق الملكية والأرصدة الافتتاحية','equity',1),
 ('3100','Retained earnings','الأرباح المحتجزة','equity',1),
 ('4000','Sales','المبيعات','income',1),
 ('4100','Sales returns and credit notes','مرتجعات المبيعات','income',1),
 ('4900','Other income','إيرادات أخرى','income',0),
 ('5000','Cost of goods sold','تكلفة البضاعة المباعة','expense',1),
 ('5100','Stock adjustments and write-offs','تسويات وإتلاف المخزون','expense',1),
 ('5200','Delivery and transport','التوصيل والنقل','expense',0),
 ('5300','General expenses','مصروفات عامة','expense',0),
 ('5400','Rent and utilities','الإيجار والمرافق','expense',0),
 ('5500','Wages and salaries','الرواتب والأجور','expense',0),
 ('5600','Bank charges','رسوم بنكية','expense',0);
