-- A container draft may be saved before it is complete: what was typed is kept as it is until every line can be calculated.
ALTER TABLE containers ADD COLUMN form TEXT;
