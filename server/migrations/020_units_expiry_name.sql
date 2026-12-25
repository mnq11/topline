-- Expiry date typed on the product itself (for stock that is not in a dated batch), with its own reminders; customers see dates only when the administrator allows it.
ALTER TABLE products ADD COLUMN expiry_date TEXT;
ALTER TABLE products ADD COLUMN expiry_notified_at TEXT;
ALTER TABLE products ADD COLUMN expired_notified_at TEXT;
INSERT OR IGNORE INTO settings(key,value) VALUES('show_expiry_customers','0');
-- The company's name. A name the administrator has typed in the settings is left alone.
UPDATE settings SET value='Topline Wholesale Group Ltd' WHERE key='company_name' AND value='Topline Trading & Distribution Ltd';
UPDATE accounts SET business_name='Topline Wholesale Group Ltd' WHERE business_name='Topline Trading & Distribution Ltd' AND role NOT IN ('customer','distributor');
