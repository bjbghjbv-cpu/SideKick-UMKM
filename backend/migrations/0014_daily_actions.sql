-- T7a (F13): owner decisions on Ringkasan Harian actions + the per-user notification preference. Additive, forward-only.
ALTER TABLE users ADD COLUMN notifications_enabled boolean NOT NULL DEFAULT false;   -- off until the owner turns it on
GRANT UPDATE (notifications_enabled) ON users TO sidekick_app;

-- Append-only: the newest row of an action_key is the owner's current decision. The product comes from the stored
-- subject (the API resolves it), never from the client; the FK keeps it inside the same business.
CREATE TABLE daily_action_decisions (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid,
    action_key  text NOT NULL CHECK (length(action_key) BETWEEN 3 AND 80),
    kind        text NOT NULL CHECK (kind IN ('rekomendasi', 'ulasan', 'rencana', 'prakiraan', 'skenario')),
    subject_id  uuid NOT NULL,
    decision    text NOT NULL CHECK (decision IN ('diterima', 'ditunda', 'ditolak')),
    note        text CHECK (note IS NULL OR length(note) <= 500),
    idempotency_key  text,
    idempotency_hash text,
    decided_by  uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    UNIQUE (id, business_id)
);
CREATE UNIQUE INDEX daily_decisions_idem ON daily_action_decisions (business_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE INDEX daily_decisions_key ON daily_action_decisions (business_id, action_key, created_at DESC);

ALTER TABLE daily_action_decisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE daily_action_decisions FORCE ROW LEVEL SECURITY;
CREATE POLICY daily_decisions_select ON daily_action_decisions FOR SELECT TO sidekick_app USING (is_member(business_id));
CREATE POLICY daily_decisions_insert ON daily_action_decisions FOR INSERT TO sidekick_app
    WITH CHECK (is_member(business_id) AND decided_by = app_uid());
GRANT SELECT, INSERT ON daily_action_decisions TO sidekick_app;
