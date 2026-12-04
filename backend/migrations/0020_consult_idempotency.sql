-- S1: consultation messages accept Idempotency-Key (stored on the owner message: replay = same reply, no model call, no quota);
-- `meta` keeps what the backend added to a reply (numbers from structured data, corrections, dropped refs).
ALTER TABLE messages ADD COLUMN idempotency_key text, ADD COLUMN idempotency_hash text, ADD COLUMN meta jsonb;
CREATE UNIQUE INDEX messages_idem_key ON messages (business_id, idempotency_key) WHERE idempotency_key IS NOT NULL;
