-- Second barcode per product: the carton / case code (e.g. ITF-14 / GTIN-14). `barcode` stays the unit (piece) code.
ALTER TABLE products ADD COLUMN carton_barcode TEXT;
CREATE UNIQUE INDEX idx_products_carton_barcode ON products(carton_barcode) WHERE carton_barcode IS NOT NULL;
