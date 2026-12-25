-- One product sold in several units (carton, piece, half a kilo ...). Each further unit is a product row of its own, with its own price, rules,
-- barcode and stock. root_id = the product it belongs to; source_id / source_qty = what is opened to make it, and how many come out.
ALTER TABLE products ADD COLUMN root_id INTEGER REFERENCES products(id);
ALTER TABLE products ADD COLUMN root_qty INTEGER;
ALTER TABLE products ADD COLUMN source_id INTEGER REFERENCES products(id);
ALTER TABLE products ADD COLUMN source_qty INTEGER;
CREATE INDEX idx_products_root ON products(root_id) WHERE root_id IS NOT NULL;
-- the batch an opened batch came from, so that a recall reaches the pieces too
ALTER TABLE stock_batches ADD COLUMN source_batch_id INTEGER REFERENCES stock_batches(id);
CREATE INDEX idx_batches_source ON stock_batches(source_batch_id) WHERE source_batch_id IS NOT NULL;
-- what the goods of a line cost altogether: a unit cost in whole pence cannot carry a line picked from batches of different cost
ALTER TABLE invoice_items ADD COLUMN cost_total_p INTEGER NOT NULL DEFAULT 0;
ALTER TABLE credit_note_items ADD COLUMN cost_total_p INTEGER NOT NULL DEFAULT 0;
UPDATE invoice_items SET cost_total_p=qty*COALESCE(unit_cost_p,0);
UPDATE credit_note_items SET cost_total_p=qty*COALESCE(unit_cost_p,0);
