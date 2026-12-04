-- R4: POST decisions accepts Idempotency-Key (same pattern as analysis_runs / recommendation_runs)
ALTER TABLE decisions ADD COLUMN idempotency_key text, ADD COLUMN idempotency_hash text;
CREATE UNIQUE INDEX decisions_idem_key ON decisions (business_id, idempotency_key) WHERE idempotency_key IS NOT NULL;
