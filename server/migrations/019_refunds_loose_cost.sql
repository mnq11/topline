-- Money handed back after a return (negative payment rows), and the cost of stock that is not in a batch.
CREATE TABLE payments_new (
  id              INTEGER PRIMARY KEY,
  invoice_id      INTEGER NOT NULL REFERENCES invoices(id),
  amount_p        INTEGER NOT NULL CHECK (amount_p <> 0),          -- below zero: refunded, or moved to another invoice (method 'credit')
  method          TEXT NOT NULL DEFAULT 'bank_transfer',
  reference       TEXT,
  note            TEXT,
  received_at     TEXT NOT NULL,
  by_account_id   INTEGER REFERENCES accounts(id),
  idempotency_key TEXT UNIQUE
);
INSERT INTO payments_new SELECT id,invoice_id,amount_p,method,reference,note,received_at,by_account_id,idempotency_key FROM payments;
DROP TABLE payments;
ALTER TABLE payments_new RENAME TO payments;

-- products.cost_p is a moving average and changes with every receipt; stock outside batches must leave at the value it entered with.
ALTER TABLE inventory_balances ADD COLUMN loose_cost_p INTEGER;
CREATE TRIGGER keep_loose_cost AFTER UPDATE OF cost_p ON products
WHEN OLD.cost_p IS NOT NULL AND OLD.cost_p IS NOT NEW.cost_p
BEGIN
  UPDATE inventory_balances SET loose_cost_p=COALESCE(loose_cost_p, OLD.cost_p) WHERE product_id=NEW.id;
END;
