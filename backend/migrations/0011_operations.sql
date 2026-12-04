-- T6a (F10, F11, F12): usage metrics, sector parameters, stored forecasts, plans, What-If scenarios, typed refs
-- `skenario`, `prakiraan`, `rencana`. 0001-0010 stay as they were. Every table: RLS + FORCE, SELECT/INSERT only
-- (append-only: a correction is a new row, the newest wins, older rows stay readable with their time).

-- ---- imports of SaaS usage ------------------------------------------------------------------
DO $$
DECLARE r record;
BEGIN
    FOR r IN SELECT conname FROM pg_constraint WHERE contype = 'c' AND conrelid = 'data_imports'::regclass
                AND pg_get_constraintdef(oid) LIKE '%transaksi%'
    LOOP
        EXECUTE format('ALTER TABLE data_imports DROP CONSTRAINT %I', r.conname);
    END LOOP;
END $$;
ALTER TABLE data_imports ADD CONSTRAINT data_imports_kind_check
    CHECK (kind IN ('transaksi', 'ulasan', 'stok', 'pasokan', 'pemakaian'));

CREATE TABLE usage_metrics (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    product_variant_id uuid,                  -- the package/plan the metric belongs to
    import_id   uuid NOT NULL,
    measured_on date NOT NULL,
    peak_usage  numeric(18,3) CHECK (peak_usage >= 0),   -- NULL = unknown
    capacity    numeric(18,3) CHECK (capacity >= 0),     -- NULL = unknown
    usage_unit  text NOT NULL CHECK (length(btrim(usage_unit)) > 0),
    capacity_unit text NOT NULL CHECK (length(btrim(capacity_unit)) > 0),
    dedupe_key  text NOT NULL,
    origin      text NOT NULL CHECK (origin IN ('Data Aktual', 'Data Demo')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id),
    FOREIGN KEY (product_variant_id, product_id, business_id) REFERENCES product_variants(id, product_id, business_id),
    FOREIGN KEY (import_id, business_id) REFERENCES data_imports(id, business_id),
    UNIQUE (product_id, dedupe_key),
    CHECK (peak_usage IS NOT NULL OR capacity IS NOT NULL)
);
CREATE TRIGGER usage_metrics_origin BEFORE INSERT ON usage_metrics FOR EACH ROW EXECUTE FUNCTION origin_matches_business();

-- ---- sector parameters (NULL = unknown, 0 = confirmed none), one row per correction ------------
CREATE TABLE sector_params (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    product_variant_id uuid,                  -- NULL = the product-level default
    reserve     numeric(14,3) CHECK (reserve >= 0),
    batch       numeric(14,3) CHECK (batch > 0),
    shelf_life_days int CHECK (shelf_life_days >= 0),
    capacity    numeric(14,3) CHECK (capacity >= 0),
    lead_time_days int CHECK (lead_time_days >= 0),
    cover_days  int CHECK (cover_days >= 0),
    created_by  uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id),
    FOREIGN KEY (product_variant_id, product_id, business_id) REFERENCES product_variants(id, product_id, business_id)
);
CREATE INDEX sector_params_idx ON sector_params (product_id, product_variant_id, created_at);

-- ---- forecasts: stored BEFORE the period they predict, evaluated later against what happened ----
CREATE TABLE sales_forecasts (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    product_variant_id uuid,                  -- NULL = sales without a variant
    cutoff      date NOT NULL,                -- last day of data the model saw
    horizon     int NOT NULL CHECK (horizon BETWEEN 1 AND 90),
    unit        text NOT NULL,
    method      text NOT NULL,
    eligible_days int NOT NULL CHECK (eligible_days >= 30),
    run_start   date NOT NULL,
    series      jsonb NOT NULL,               -- [[date, units], ...]
    data_revision int NOT NULL,               -- rows of transactions + stock snapshots the model used
    sources     jsonb NOT NULL,               -- import ids, date range, quality flags
    origin      text NOT NULL CHECK (origin IN ('Data Aktual', 'Data Demo')),
    created_by  uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id),
    FOREIGN KEY (product_variant_id, product_id, business_id) REFERENCES product_variants(id, product_id, business_id),
    UNIQUE (id, business_id)
);
CREATE UNIQUE INDEX sales_forecasts_same ON sales_forecasts
    (product_id, coalesce(product_variant_id, '00000000-0000-0000-0000-000000000000'::uuid), cutoff, horizon, data_revision);
CREATE TRIGGER sales_forecasts_origin BEFORE INSERT ON sales_forecasts FOR EACH ROW EXECUTE FUNCTION origin_matches_business();

-- ---- plans (F&B production / retail order / SaaS billing and capacity) ----------------------------
CREATE TABLE ops_plans (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    product_variant_id uuid,
    sector      text NOT NULL CHECK (sector IN ('fnb', 'retail', 'saas')),
    forecast_id uuid,                         -- the eligible forecast the demand came from (NULL: owner's assumption / SaaS)
    demand_source text NOT NULL CHECK (demand_source IN ('prakiraan', 'asumsi pemilik', 'tidak ada')),
    inputs      jsonb NOT NULL,
    result      jsonb NOT NULL,
    missing     jsonb NOT NULL DEFAULT '[]'::jsonb,
    data_revision int NOT NULL,
    origin      text NOT NULL CHECK (origin IN ('Data Aktual', 'Data Demo')),
    created_by  uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    FOREIGN KEY (product_variant_id, product_id, business_id) REFERENCES product_variants(id, product_id, business_id),
    FOREIGN KEY (forecast_id, business_id) REFERENCES sales_forecasts(id, business_id),
    UNIQUE (id, business_id),
    CHECK ((demand_source = 'prakiraan') = (forecast_id IS NOT NULL))
);
CREATE TRIGGER ops_plans_origin BEFORE INSERT ON ops_plans FOR EACH ROW EXECUTE FUNCTION origin_matches_business();

-- ---- What-If scenarios -----------------------------------------------------------------------
-- active_price / version_id are the product's at the moment of saving; saving never touches products.
CREATE TABLE whatif_scenarios (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    active_price numeric(14,2) NOT NULL,
    direction   text NOT NULL CHECK (direction IN ('Tetap', 'Naik', 'Turun')),
    inputs      jsonb NOT NULL,
    result      jsonb NOT NULL,
    input_hash  text NOT NULL,
    parent_id   uuid,                         -- the scenario this one recalculates (the parent becomes superseded)
    created_by  uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    FOREIGN KEY (parent_id, business_id) REFERENCES whatif_scenarios(id, business_id),
    UNIQUE (id, business_id),
    UNIQUE (product_id, input_hash)           -- saving the same scenario twice returns the same one
);
CREATE UNIQUE INDEX whatif_one_child ON whatif_scenarios (parent_id) WHERE parent_id IS NOT NULL;

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['usage_metrics', 'sector_params', 'sales_forecasts', 'ops_plans', 'whatif_scenarios']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY %I ON %I FOR SELECT TO sidekick_app USING (is_member(business_id))', t || '_select', t);
        EXECUTE format('CREATE POLICY %I ON %I FOR INSERT TO sidekick_app WITH CHECK (is_member(business_id))', t || '_insert', t);
        EXECUTE format('GRANT SELECT, INSERT ON %I TO sidekick_app', t);
    END LOOP;
END $$;

-- ---- an interpretation chain belongs to one scenario ---------------------------------------------
ALTER TABLE recommendation_runs ADD COLUMN scenario_id uuid;
ALTER TABLE recommendation_runs ADD FOREIGN KEY (scenario_id, business_id) REFERENCES whatif_scenarios(id, business_id);
DROP INDEX rec_runs_one_active;
CREATE UNIQUE INDEX rec_runs_one_active ON recommendation_runs
    (version_id, coalesce(scenario_id, '00000000-0000-0000-0000-000000000000'::uuid))
    WHERE status IN ('berjalan', 'menunggu_pemilik');

-- ---- typed refs: skenario, prakiraan, rencana (product-scoped, like `ulasan`) -------------------------
DO $$
DECLARE r record;
BEGIN
    FOR r IN SELECT conrelid::regclass AS t, conname FROM pg_constraint
              WHERE contype = 'c' AND conrelid IN ('recommendation_refs'::regclass, 'retrieval_chunks'::regclass)
                AND pg_get_constraintdef(oid) LIKE '%ref_type%'
    LOOP
        EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', r.t, r.conname);
    END LOOP;
END $$;
ALTER TABLE recommendation_refs ADD CONSTRAINT recommendation_refs_ref_type_check
    CHECK (ref_type IN ('pesaing', 'reaksi', 'pesan', 'hipotesis', 'uji_nyata', 'kriteria', 'hitungan', 'ulasan',
                        'skenario', 'prakiraan', 'rencana'));
ALTER TABLE retrieval_chunks ADD CONSTRAINT retrieval_chunks_ref_type_check
    CHECK (ref_type IN ('pesaing', 'reaksi', 'pesan', 'hipotesis', 'uji_nyata', 'kriteria', 'hitungan', 'ulasan',
                        'skenario', 'prakiraan', 'rencana'));

CREATE OR REPLACE FUNCTION ref_scope() RETURNS trigger LANGUAGE plpgsql AS $$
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
        SELECT true INTO ok FROM calculations c LEFT JOIN analysis_runs r ON r.id = c.run_id
         WHERE c.id = NEW.ref_id AND c.business_id = NEW.business_id AND c.product_id = NEW.product_id
           AND c.version_id = NEW.version_id AND (c.run_id IS NULL OR r.is_current)
           AND c.id = (SELECT c2.id FROM calculations c2 LEFT JOIN analysis_runs r2 ON r2.id = c2.run_id
                        WHERE c2.version_id = c.version_id AND c2.kind = c.kind AND (c2.run_id IS NULL OR r2.is_current)
                        ORDER BY c2.created_at DESC, c2.id LIMIT 1);
    ELSIF NEW.ref_type = 'pesan' THEN
        SELECT true INTO ok FROM messages m JOIN conversations v ON v.id = m.conversation_id
          LEFT JOIN analysis_runs r ON r.id = m.run_id
         WHERE m.id = NEW.ref_id AND m.business_id = NEW.business_id AND v.product_id = NEW.product_id
           AND v.version_id = NEW.version_id AND (m.run_id IS NULL OR r.is_current);
    ELSIF NEW.ref_type = 'hipotesis' THEN
        SELECT true INTO ok FROM hypotheses h WHERE h.id = NEW.ref_id AND h.business_id = NEW.business_id
           AND h.product_id = NEW.product_id AND h.version_id = NEW.version_id;
    ELSIF NEW.ref_type = 'uji_nyata' THEN
        SELECT true INTO ok FROM real_tests t WHERE t.id = NEW.ref_id AND t.business_id = NEW.business_id
           AND t.product_id = NEW.product_id AND t.version_id = NEW.version_id;
    ELSIF NEW.ref_type = 'kriteria' THEN
        SELECT true INTO ok FROM owner_criteria c WHERE c.id = NEW.ref_id AND c.business_id = NEW.business_id
           AND c.product_id = NEW.product_id AND c.version_id = NEW.version_id
           AND c.id = (SELECT c2.id FROM owner_criteria c2 WHERE c2.version_id = c.version_id
                        ORDER BY c2.recorded_at DESC, c2.id LIMIT 1);
    ELSIF NEW.ref_type = 'ulasan' THEN
        SELECT true INTO ok FROM customer_reviews x WHERE x.id = NEW.ref_id AND x.business_id = NEW.business_id
           AND x.product_id = NEW.product_id;
    ELSIF NEW.ref_type = 'skenario' THEN  -- same business and product; a scenario that was recalculated is superseded
        SELECT true INTO ok FROM whatif_scenarios s WHERE s.id = NEW.ref_id AND s.business_id = NEW.business_id
           AND s.product_id = NEW.product_id
           AND NOT EXISTS (SELECT 1 FROM whatif_scenarios c WHERE c.parent_id = s.id);
    ELSIF NEW.ref_type = 'prakiraan' THEN  -- the newest forecast of its variant and horizon (staleness is checked in Python)
        SELECT true INTO ok FROM sales_forecasts f WHERE f.id = NEW.ref_id AND f.business_id = NEW.business_id
           AND f.product_id = NEW.product_id
           AND f.id = (SELECT f2.id FROM sales_forecasts f2 WHERE f2.product_id = f.product_id
                        AND f2.product_variant_id IS NOT DISTINCT FROM f.product_variant_id AND f2.horizon = f.horizon
                        ORDER BY f2.created_at DESC, f2.id LIMIT 1);
    ELSIF NEW.ref_type = 'rencana' THEN
        SELECT true INTO ok FROM ops_plans q WHERE q.id = NEW.ref_id AND q.business_id = NEW.business_id
           AND q.product_id = NEW.product_id
           AND q.id = (SELECT q2.id FROM ops_plans q2 WHERE q2.product_id = q.product_id
                        AND q2.product_variant_id IS NOT DISTINCT FROM q.product_variant_id AND q2.sector = q.sector
                        ORDER BY q2.created_at DESC, q2.id LIMIT 1);
    END IF;
    IF ok IS NOT TRUE THEN
        RAISE EXCEPTION 'Rujukan % tidak ada pada usaha/produk/versi ini atau sudah digantikan', NEW.ref_type;
    END IF;
    RETURN NEW;
END $$;
