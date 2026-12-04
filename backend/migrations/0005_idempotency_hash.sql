-- Same Idempotency-Key with a different body must not silently return the old product.
-- NULL = row created before this migration (key alone decides, as before).
ALTER TABLE products ADD COLUMN idempotency_hash text;
