-- T4a: owner criteria, real-world tests, recommendations + reviews (Reporting/Critic), typed claim refs,
-- calculations, decisions, readiness history, retrieval chunks (pgvector). 0001-0007 stay as they were.
-- Every tenant table: RLS + FORCE; the API role gets SELECT/INSERT only (append-only) unless noted.
CREATE EXTENSION IF NOT EXISTS vector;

ALTER TABLE messages ADD COLUMN refs jsonb NOT NULL DEFAULT '[]'::jsonb;  -- typed refs of a consultation answer

-- Server clock only: nobody can back-date a criterion, a test or a review.
CREATE FUNCTION stamp_recorded() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'reviews' THEN
        NEW.completed_at := CASE WHEN NEW.status = 'selesai' THEN clock_timestamp() END;
    ELSE
        NEW.recorded_at := clock_timestamp();
    END IF;
    RETURN NEW;
END $$;

-- fixture runs only inside a demo workspace
CREATE FUNCTION demo_only_mode() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.mode = 'fixture'
       AND NOT EXISTS (SELECT 1 FROM businesses WHERE id = NEW.business_id AND is_demo) THEN
        RAISE EXCEPTION 'Data Demo hanya untuk usaha demo';
    END IF;
    RETURN NEW;
END $$;

CREATE TABLE owner_criteria (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    min_participants     int NOT NULL CHECK (min_participants >= 1),
    min_interested_share numeric(4,3) NOT NULL CHECK (min_interested_share BETWEEN 0 AND 1),
    note        text,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    created_by  uuid NOT NULL REFERENCES users(id),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    UNIQUE (id, business_id)
);
CREATE TRIGGER owner_criteria_stamp BEFORE INSERT ON owner_criteria FOR EACH ROW EXECUTE FUNCTION stamp_recorded();

CREATE TABLE real_tests (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    origin      text NOT NULL CHECK (origin IN ('Data Aktual', 'Simulasi AI', 'Data Demo')),
    observed_on date NOT NULL,
    participants int NOT NULL CHECK (participants >= 1),
    interested  int NOT NULL CHECK (interested >= 0),
    notes       text,
    hypothesis_id uuid,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    created_by  uuid NOT NULL REFERENCES users(id),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    FOREIGN KEY (hypothesis_id, business_id) REFERENCES hypotheses(id, business_id),
    UNIQUE (id, business_id),
    CHECK (interested <= participants)
);
CREATE FUNCTION real_tests_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE b businesses%ROWTYPE;
BEGIN
    SELECT * INTO b FROM businesses WHERE id = NEW.business_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'Usaha tidak ditemukan'; END IF;
    NEW.recorded_at := clock_timestamp();
    -- backstop only: the embedded Postgres has no tz database, so the exact local-day check is the API's;
    -- no local calendar day is ever more than one day ahead of the UTC date.
    IF NEW.observed_on > (now() AT TIME ZONE 'UTC')::date + 1 THEN
        RAISE EXCEPTION 'Tanggal pengamatan tidak boleh di masa depan';
    END IF;
    IF NEW.hypothesis_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM hypotheses h WHERE h.id = NEW.hypothesis_id AND h.business_id = NEW.business_id
           AND h.product_id = NEW.product_id AND h.version_id = NEW.version_id) THEN
        RAISE EXCEPTION 'Hipotesis milik versi lain';
    END IF;
    IF b.is_demo AND NEW.origin <> 'Data Demo' THEN
        RAISE EXCEPTION 'Uji pada usaha demo selalu Data Demo';
    END IF;
    IF NEW.origin = 'Data Demo' AND NOT b.is_demo THEN
        RAISE EXCEPTION 'Data Demo hanya untuk usaha demo';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER real_tests_guard BEFORE INSERT ON real_tests FOR EACH ROW EXECUTE FUNCTION real_tests_guard();

-- Deterministic results the Reporting/Critic roles may cite; bound to the analysis run they came from.
CREATE TABLE calculations (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    run_id      uuid NOT NULL,
    kind        text NOT NULL CHECK (kind IN ('persona_ringkasan', 'banding_harga', 'uji_nyata', 'tema')),
    origin      text NOT NULL CHECK (origin IN ('Data Aktual', 'Simulasi AI', 'Data Demo')),
    result      jsonb NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    FOREIGN KEY (run_id, business_id) REFERENCES analysis_runs(id, business_id),
    UNIQUE (id, business_id)
);
CREATE TRIGGER calculations_demo BEFORE INSERT ON calculations FOR EACH ROW EXECUTE FUNCTION demo_only();

CREATE TABLE recommendation_runs (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    question    text,
    idempotency_key  text,
    idempotency_hash text,
    mode        text NOT NULL CHECK (mode IN ('live', 'personal', 'fixture')),
    provider    text,
    model       text,
    status      text NOT NULL DEFAULT 'berjalan'
                CHECK (status IN ('berjalan', 'menunggu_pemilik', 'diterbitkan', 'ditahan', 'perlu_data', 'gagal')),
    hold_reason text,       -- why nothing was published / what is missing
    data_question text,     -- the ONE specific question when evidence stays insufficient
    usage       jsonb,
    created_by  uuid REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    UNIQUE (id, business_id)
);
CREATE UNIQUE INDEX rec_runs_idem_key ON recommendation_runs (business_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
-- One active chain per version. A worker that died in 'berjalan' is closed by the API once updated_at is
-- older than the stale window (status -> 'gagal'); the owner then simply starts a new run (the retry).
CREATE UNIQUE INDEX rec_runs_one_active ON recommendation_runs (version_id)
    WHERE status IN ('berjalan', 'menunggu_pemilik');
CREATE TRIGGER rec_runs_demo BEFORE INSERT ON recommendation_runs FOR EACH ROW EXECUTE FUNCTION demo_only_mode();

-- draft, revision and the published version of one chain (seq order); never edited
CREATE TABLE recommendations (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    rec_run_id  uuid NOT NULL,
    seq         int  NOT NULL,
    stage       text NOT NULL CHECK (stage IN ('draf', 'revisi', 'diterbitkan')),
    summary     text NOT NULL,
    claims      jsonb NOT NULL,
    model_status text CHECK (model_status IN ('Revisi Dulu', 'Siap Uji Pasar Terbatas', 'Siap Diluncurkan')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    FOREIGN KEY (rec_run_id, business_id) REFERENCES recommendation_runs(id, business_id),
    UNIQUE (rec_run_id, seq),
    UNIQUE (id, business_id)
);
-- DB backstop for "at most one revision, one publication per chain"
CREATE UNIQUE INDEX recommendations_one_revision ON recommendations (rec_run_id) WHERE stage = 'revisi';
CREATE UNIQUE INDEX recommendations_one_published ON recommendations (rec_run_id) WHERE stage = 'diterbitkan';

CREATE TABLE recommendation_refs (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    recommendation_id uuid NOT NULL,
    claim_id    text NOT NULL,
    ref_type    text NOT NULL CHECK (ref_type IN ('pesaing', 'reaksi', 'pesan', 'hipotesis', 'uji_nyata', 'kriteria', 'hitungan')),
    ref_id      uuid NOT NULL,
    quote       text,
    FOREIGN KEY (recommendation_id, business_id) REFERENCES recommendations(id, business_id)
);

-- Backstop for the API's own check: the target must exist in the SAME business, product and version and,
-- for run-bound records, belong to the CURRENT run. Runs as the API role, so other tenants are invisible too.
CREATE FUNCTION ref_scope() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE ok boolean := false;
BEGIN
    IF NEW.ref_type = 'pesaing' THEN
        SELECT true INTO ok FROM evidence e JOIN analysis_runs r ON r.id = e.run_id
         WHERE e.id = NEW.ref_id AND e.business_id = NEW.business_id AND e.product_id = NEW.product_id
           AND e.version_id = NEW.version_id AND r.is_current;
    ELSIF NEW.ref_type = 'reaksi' THEN
        SELECT true INTO ok FROM persona_reactions x JOIN analysis_runs r ON r.id = x.run_id
         WHERE x.id = NEW.ref_id AND x.business_id = NEW.business_id AND x.product_id = NEW.product_id
           AND x.version_id = NEW.version_id AND x.status = 'ok' AND r.is_current;
    ELSIF NEW.ref_type = 'hitungan' THEN
        SELECT true INTO ok FROM calculations c JOIN analysis_runs r ON r.id = c.run_id
         WHERE c.id = NEW.ref_id AND c.business_id = NEW.business_id AND c.product_id = NEW.product_id
           AND c.version_id = NEW.version_id AND r.is_current;
    ELSIF NEW.ref_type = 'pesan' THEN
        SELECT true INTO ok FROM messages m JOIN conversations v ON v.id = m.conversation_id
         WHERE m.id = NEW.ref_id AND m.business_id = NEW.business_id AND v.product_id = NEW.product_id
           AND v.version_id = NEW.version_id;
    ELSIF NEW.ref_type = 'hipotesis' THEN
        SELECT true INTO ok FROM hypotheses h WHERE h.id = NEW.ref_id AND h.business_id = NEW.business_id
           AND h.product_id = NEW.product_id AND h.version_id = NEW.version_id;
    ELSIF NEW.ref_type = 'uji_nyata' THEN
        SELECT true INTO ok FROM real_tests t WHERE t.id = NEW.ref_id AND t.business_id = NEW.business_id
           AND t.product_id = NEW.product_id AND t.version_id = NEW.version_id;
    ELSIF NEW.ref_type = 'kriteria' THEN
        SELECT true INTO ok FROM owner_criteria c WHERE c.id = NEW.ref_id AND c.business_id = NEW.business_id
           AND c.product_id = NEW.product_id AND c.version_id = NEW.version_id;
    END IF;
    IF ok IS NOT TRUE THEN
        RAISE EXCEPTION 'Rujukan % tidak ada pada usaha/produk/versi ini atau berasal dari run yang sudah digantikan', NEW.ref_type;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER recommendation_refs_scope BEFORE INSERT ON recommendation_refs
    FOR EACH ROW EXECUTE FUNCTION ref_scope();

CREATE TABLE reviews (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    rec_run_id  uuid NOT NULL,
    recommendation_id uuid NOT NULL,
    attempt     int NOT NULL CHECK (attempt IN (1, 2)),
    status      text NOT NULL CHECK (status IN ('selesai', 'gagal')),
    verdict     text CHECK (verdict IN ('Terkonfirmasi', 'Turunkan keyakinan', 'Perlu data tambahan')),
    model_verdict text,                      -- what the model said before deterministic checks tightened it
    reasons     jsonb NOT NULL DEFAULT '[]'::jsonb,
    findings    jsonb NOT NULL DEFAULT '[]'::jsonb,   -- model findings per claim
    deterministic jsonb NOT NULL DEFAULT '[]'::jsonb, -- Python checks (can only tighten)
    corrected_claims jsonb NOT NULL DEFAULT '[]'::jsonb,
    objections  jsonb NOT NULL DEFAULT '[]'::jsonb,
    evidence_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
    data_question text,
    model_status text CHECK (model_status IN ('Revisi Dulu', 'Siap Uji Pasar Terbatas', 'Siap Diluncurkan')),
    failure_reason text,
    usage       jsonb,
    completed_at timestamptz,
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    FOREIGN KEY (rec_run_id, business_id) REFERENCES recommendation_runs(id, business_id),
    FOREIGN KEY (recommendation_id, business_id) REFERENCES recommendations(id, business_id),
    UNIQUE (rec_run_id, attempt),
    CHECK (status <> 'selesai' OR verdict IS NOT NULL),
    CHECK (status <> 'gagal' OR failure_reason IS NOT NULL)
);
CREATE TRIGGER reviews_stamp BEFORE INSERT ON reviews FOR EACH ROW EXECUTE FUNCTION stamp_recorded();

-- The owner's chosen action. Never changes readiness status, price or the version.
CREATE TABLE decisions (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    rec_run_id  uuid,
    action      text NOT NULL CHECK (length(btrim(action)) BETWEEN 1 AND 200),
    note        text,
    decided_by  uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    FOREIGN KEY (rec_run_id, business_id) REFERENCES recommendation_runs(id, business_id),
    UNIQUE (id, business_id)
);

CREATE TABLE readiness_assessments (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    status      text NOT NULL CHECK (status IN ('Revisi Dulu', 'Siap Uji Pasar Terbatas', 'Siap Diluncurkan')),
    computed_status text NOT NULL,           -- readiness.assess, before any lowering by a model opinion
    model_opinion text,
    reasons     jsonb NOT NULL DEFAULT '[]'::jsonb,
    missing     jsonb NOT NULL DEFAULT '[]'::jsonb,
    trigger     text NOT NULL,
    previous_status text,
    downgrade_reason text,
    assessed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id)
);

-- Retrieval for the consultation chat. Deterministic feature-hash vectors (see retrieval.py).
CREATE TABLE retrieval_chunks (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    run_id      uuid,
    ref_type    text NOT NULL CHECK (ref_type IN ('pesaing', 'reaksi', 'pesan', 'hipotesis', 'uji_nyata', 'kriteria', 'hitungan')),
    ref_id      uuid NOT NULL,
    polarity    text NOT NULL CHECK (polarity IN ('mendukung', 'negatif', 'netral')),
    origin      text CHECK (origin IN ('Data Aktual', 'Simulasi AI', 'Data Demo')),
    content     text NOT NULL,
    embedding   vector(128) NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    FOREIGN KEY (run_id, business_id) REFERENCES analysis_runs(id, business_id),
    UNIQUE (ref_type, ref_id)
);
-- No ANN index on purpose: an HNSW/IVF scan is applied BEFORE the WHERE and would drop rows of the right
-- business/version from top-k. Exact search over the already-filtered rows is correct and fast enough per version.
CREATE INDEX retrieval_scope_idx ON retrieval_chunks (business_id, product_id, version_id);
CREATE TRIGGER retrieval_demo BEFORE INSERT ON retrieval_chunks FOR EACH ROW EXECUTE FUNCTION demo_only();

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['owner_criteria', 'real_tests', 'calculations', 'recommendation_runs', 'recommendations',
        'recommendation_refs', 'reviews', 'decisions', 'readiness_assessments', 'retrieval_chunks']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY %I ON %I FOR SELECT TO sidekick_app USING (is_member(business_id))', t || '_select', t);
        EXECUTE format('CREATE POLICY %I ON %I FOR INSERT TO sidekick_app WITH CHECK (is_member(business_id))', t || '_insert', t);
        EXECUTE format('GRANT SELECT, INSERT ON %I TO sidekick_app', t);
    END LOOP;
END $$;

-- The only mutable table: the chain's status. Content columns are never granted.
GRANT UPDATE (status, hold_reason, data_question, usage, provider, model, updated_at, finished_at)
    ON recommendation_runs TO sidekick_app;
CREATE POLICY recommendation_runs_update ON recommendation_runs FOR UPDATE TO sidekick_app
    USING (is_member(business_id)) WITH CHECK (is_member(business_id));
