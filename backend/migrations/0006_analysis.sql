-- T3a: evidence, analysis runs, competitors, personas, reactions, chats, hypotheses, chat quota.
-- Every tenant table: RLS + FORCE, composite FKs keep business/product/version consistent.

ALTER TABLE businesses ADD COLUMN timezone text NOT NULL DEFAULT 'Asia/Jakarta';
ALTER TABLE businesses ADD COLUMN is_demo boolean NOT NULL DEFAULT false;
-- A tenant can never create a demo workspace; that is administrative (sidekick.admin).
DROP POLICY businesses_insert ON businesses;
CREATE POLICY businesses_insert ON businesses FOR INSERT TO sidekick_app
    WITH CHECK (created_by = app_uid() AND is_demo = false);

ALTER TABLE product_versions ADD UNIQUE (id, product_id, business_id);

CREATE FUNCTION is_member(b uuid) RETURNS boolean LANGUAGE sql STABLE AS
$$ SELECT EXISTS (SELECT 1 FROM business_members WHERE business_id = b AND user_id = app_uid()) $$;
GRANT EXECUTE ON FUNCTION is_member(uuid) TO sidekick_app;

-- Origin Data Demo (and fixture runs) only inside a demo workspace.
CREATE FUNCTION demo_only() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE tag text;
BEGIN
    IF TG_TABLE_NAME = 'analysis_runs' THEN tag := NEW.mode; ELSE tag := NEW.origin; END IF;
    IF tag IN ('Data Demo', 'fixture')
       AND NOT EXISTS (SELECT 1 FROM businesses WHERE id = NEW.business_id AND is_demo) THEN
        RAISE EXCEPTION 'Data Demo hanya untuk usaha demo';
    END IF;
    RETURN NEW;
END $$;

-- Marking a version analysed is the only right on product_versions beyond insert.
GRANT UPDATE (analysed_at) ON product_versions TO sidekick_app;
CREATE POLICY versions_mark_analysed ON product_versions FOR UPDATE TO sidekick_app
    USING (is_member(business_id)) WITH CHECK (is_member(business_id));

CREATE TABLE evidence (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    origin      text NOT NULL CHECK (origin IN ('Data Aktual', 'Simulasi AI', 'Data Demo')),
    kind        text NOT NULL CHECK (kind IN ('pesaing')),
    source_ref  text NOT NULL CHECK (length(btrim(source_ref)) > 0),  -- URL or source row
    observed_at timestamptz NOT NULL,                                 -- access / observation date
    period_start date,
    period_end   date,
    snippet     text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    UNIQUE (id, business_id),
    CHECK (period_end IS NULL OR period_start IS NULL OR period_end >= period_start)
);
CREATE INDEX evidence_version_idx ON evidence (version_id);

CREATE TABLE analysis_runs (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id     uuid NOT NULL,
    product_id      uuid NOT NULL,
    version_id      uuid NOT NULL,
    phase           text NOT NULL CHECK (phase IN ('riset_simulasi')),
    idempotency_key text,
    idempotency_hash text,
    cache_key       text NOT NULL,
    status          text NOT NULL DEFAULT 'antre'
                    CHECK (status IN ('antre', 'berjalan', 'sebagian', 'selesai', 'gagal')),
    is_current      boolean NOT NULL DEFAULT true,
    mode            text NOT NULL CHECK (mode IN ('live', 'personal', 'fixture')),
    agent           text NOT NULL DEFAULT 'market_research+customer_simulation',
    provider        text,
    model           text,
    config_rev      text,
    total_steps     int  NOT NULL CHECK (total_steps >= 1),
    steps           jsonb NOT NULL DEFAULT '[]'::jsonb,  -- only steps that really finished or failed
    failure_reason  text,
    usage           jsonb,                               -- NULL unless the provider reported it
    created_by      uuid REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    finished_at     timestamptz,
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    UNIQUE (id, business_id)
);
CREATE UNIQUE INDEX analysis_runs_idem_key ON analysis_runs (business_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE UNIQUE INDEX analysis_runs_current_key ON analysis_runs (version_id, phase) WHERE is_current;
CREATE TRIGGER analysis_runs_demo BEFORE INSERT ON analysis_runs
    FOR EACH ROW EXECUTE FUNCTION demo_only();

CREATE TABLE competitor_offers (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    run_id      uuid NOT NULL,
    evidence_id uuid NOT NULL,
    name        text NOT NULL,
    url         text NOT NULL,
    accessed_at timestamptz NOT NULL,
    price       numeric(14,2) NOT NULL CHECK (price >= 0),
    currency    text NOT NULL DEFAULT 'IDR',
    size        numeric(14,4) CHECK (size > 0),
    unit        text,
    benefit     text,
    position    int NOT NULL,
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    FOREIGN KEY (run_id, business_id) REFERENCES analysis_runs(id, business_id),
    FOREIGN KEY (evidence_id, business_id) REFERENCES evidence(id, business_id)
);
CREATE INDEX competitor_offers_version_idx ON competitor_offers (version_id);

-- One cohort per product; persona IDs are reused by every version of that product.
CREATE TABLE cohorts (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id),
    UNIQUE (product_id),
    UNIQUE (id, business_id)
);

CREATE TABLE personas (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    cohort_id   uuid NOT NULL,
    position    int  NOT NULL,
    origin      text NOT NULL CHECK (origin IN ('Simulasi AI', 'Data Demo')),
    profile     jsonb NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (cohort_id, business_id) REFERENCES cohorts(id, business_id),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id),
    UNIQUE (cohort_id, position),
    UNIQUE (id, product_id, business_id)
);
CREATE TRIGGER personas_demo BEFORE INSERT ON personas FOR EACH ROW EXECUTE FUNCTION demo_only();

CREATE TABLE persona_reactions (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    persona_id  uuid NOT NULL,
    run_id      uuid NOT NULL,
    status      text NOT NULL CHECK (status IN ('ok', 'gagal')),
    attitude    text CHECK (attitude IN ('Tertarik', 'Ragu', 'Menolak')),
    reason      text,
    quote       text,
    assumption  text,
    evidence_ids uuid[] NOT NULL DEFAULT '{}',
    origin      text NOT NULL CHECK (origin IN ('Simulasi AI', 'Data Demo')),
    failure_reason text,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    FOREIGN KEY (persona_id, product_id, business_id) REFERENCES personas(id, product_id, business_id),
    FOREIGN KEY (run_id, business_id) REFERENCES analysis_runs(id, business_id),
    UNIQUE (version_id, persona_id),
    CHECK (status <> 'ok' OR (attitude IS NOT NULL AND length(btrim(reason)) > 0)),
    CHECK (status <> 'gagal' OR failure_reason IS NOT NULL)
);
CREATE TRIGGER reactions_demo BEFORE INSERT ON persona_reactions FOR EACH ROW EXECUTE FUNCTION demo_only();

CREATE TABLE conversations (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    mode        text NOT NULL CHECK (mode IN ('persona', 'konsultasi')),
    persona_id  uuid,
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    FOREIGN KEY (persona_id, product_id, business_id) REFERENCES personas(id, product_id, business_id),
    CHECK ((mode = 'persona') = (persona_id IS NOT NULL)),
    UNIQUE NULLS NOT DISTINCT (product_id, version_id, mode, persona_id),
    UNIQUE (id, business_id)
);

CREATE TABLE messages (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id     uuid NOT NULL,
    conversation_id uuid NOT NULL,
    seq             int  NOT NULL,
    role            text NOT NULL CHECK (role IN ('owner', 'persona', 'konsultan')),
    content         text NOT NULL CHECK (length(btrim(content)) > 0),
    evidence_ids    uuid[] NOT NULL DEFAULT '{}',
    origin          text CHECK (origin IN ('Simulasi AI', 'Data Demo')),
    usage           jsonb,
    created_at      timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (conversation_id, business_id) REFERENCES conversations(id, business_id),
    UNIQUE (conversation_id, seq),
    UNIQUE (id, business_id)
);

CREATE TABLE hypotheses (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    persona_id  uuid,
    statement   text NOT NULL CHECK (length(btrim(statement)) > 0),
    created_by  uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    UNIQUE (id, business_id)
);

CREATE TABLE hypothesis_messages (
    hypothesis_id uuid NOT NULL,
    message_id    uuid NOT NULL,
    business_id   uuid NOT NULL,
    PRIMARY KEY (hypothesis_id, message_id),
    FOREIGN KEY (hypothesis_id, business_id) REFERENCES hypotheses(id, business_id),
    FOREIGN KEY (message_id, business_id) REFERENCES messages(id, business_id)
);

-- Local-day counter; `used` is only decreased when a provider call failed (compensation).
CREATE TABLE chat_usage (
    business_id uuid NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    usage_date  date NOT NULL,
    used        int  NOT NULL DEFAULT 0 CHECK (used >= 0),
    PRIMARY KEY (business_id, usage_date)
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['evidence', 'analysis_runs', 'competitor_offers', 'cohorts', 'personas',
        'persona_reactions', 'conversations', 'messages', 'hypotheses', 'hypothesis_messages', 'chat_usage']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY %I ON %I FOR SELECT TO sidekick_app USING (is_member(business_id))',
                       t || '_select', t);
        EXECUTE format('CREATE POLICY %I ON %I FOR INSERT TO sidekick_app WITH CHECK (is_member(business_id))',
                       t || '_insert', t);
        EXECUTE format('GRANT SELECT, INSERT ON %I TO sidekick_app', t);
    END LOOP;
END $$;

-- Updates: column-limited grants plus policies, only where the flow needs them.
GRANT UPDATE (status, is_current, steps, failure_reason, usage, finished_at, updated_at, provider, model,
              total_steps) ON analysis_runs TO sidekick_app;
CREATE POLICY analysis_runs_update ON analysis_runs FOR UPDATE TO sidekick_app
    USING (is_member(business_id)) WITH CHECK (is_member(business_id));

GRANT UPDATE (run_id, status, attitude, reason, quote, assumption, evidence_ids, failure_reason, updated_at)
    ON persona_reactions TO sidekick_app;
CREATE POLICY persona_reactions_update ON persona_reactions FOR UPDATE TO sidekick_app
    USING (is_member(business_id)) WITH CHECK (is_member(business_id));

GRANT UPDATE (used) ON chat_usage TO sidekick_app;
CREATE POLICY chat_usage_update ON chat_usage FOR UPDATE TO sidekick_app
    USING (is_member(business_id)) WITH CHECK (is_member(business_id));

-- evidence, offers, personas, messages are append-only for the API role (no UPDATE/DELETE grants).
CREATE TRIGGER evidence_demo BEFORE INSERT ON evidence FOR EACH ROW EXECUTE FUNCTION demo_only();
