-- T5a (F08, F09): product-level variant identity, release record, imports, transactions, stock/supply,
-- customer reviews, themes, public review form links, data revision counter, citable `ulasan` refs.
-- 0001-0009 stay as they were. Every tenant table: RLS + FORCE; the API role gets SELECT/INSERT only (append-only)
-- unless a narrower UPDATE is stated.

-- ---- helpers --------------------------------------------------------------------------------
-- Data Demo only inside a demo workspace, and a demo workspace holds nothing else.
CREATE FUNCTION origin_matches_business() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE demo boolean;
BEGIN
    SELECT is_demo INTO demo FROM businesses WHERE id = NEW.business_id;
    IF demo IS NULL THEN RAISE EXCEPTION 'Usaha tidak ditemukan'; END IF;
    IF demo AND NEW.origin <> 'Data Demo' THEN RAISE EXCEPTION 'Data pada usaha demo selalu Data Demo'; END IF;
    IF NOT demo AND NEW.origin = 'Data Demo' THEN RAISE EXCEPTION 'Data Demo hanya untuk usaha demo'; END IF;
    RETURN NEW;
END $$;

-- ---- product-level variant identity ---------------------------------------------------------
-- `variants` rows are per version (new ids on every new version); this table is the identity that survives.
CREATE TABLE product_variants (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    key         text NOT NULL,            -- lower-cased, whitespace-collapsed name
    name        text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id) ON DELETE CASCADE,
    UNIQUE (product_id, key),
    UNIQUE (id, product_id, business_id)
);
ALTER TABLE variants ADD COLUMN product_variant_id uuid REFERENCES product_variants(id);

CREATE FUNCTION variants_identity() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE pid uuid; k text; vid uuid;
BEGIN
    SELECT product_id INTO pid FROM product_versions WHERE id = NEW.version_id AND business_id = NEW.business_id;
    k := lower(regexp_replace(btrim(NEW.name), '\s+', ' ', 'g'));
    INSERT INTO product_variants (business_id, product_id, key, name)
         VALUES (NEW.business_id, pid, k, btrim(NEW.name)) ON CONFLICT (product_id, key) DO NOTHING;
    SELECT id INTO vid FROM product_variants WHERE product_id = pid AND key = k;
    NEW.product_variant_id := vid;
    RETURN NEW;
END $$;
CREATE TRIGGER variants_identity BEFORE INSERT ON variants FOR EACH ROW EXECUTE FUNCTION variants_identity();

INSERT INTO product_variants (business_id, product_id, key, name)
SELECT DISTINCT ON (v.product_id, lower(regexp_replace(btrim(x.name), '\s+', ' ', 'g')))
       x.business_id, v.product_id, lower(regexp_replace(btrim(x.name), '\s+', ' ', 'g')), btrim(x.name)
  FROM variants x JOIN product_versions v ON v.id = x.version_id
 ORDER BY v.product_id, lower(regexp_replace(btrim(x.name), '\s+', ' ', 'g')), v.version_no;
UPDATE variants x SET product_variant_id = pv.id
  FROM product_versions v, product_variants pv
 WHERE v.id = x.version_id AND pv.product_id = v.product_id
   AND pv.key = lower(regexp_replace(btrim(x.name), '\s+', ' ', 'g'));

-- ---- release record -------------------------------------------------------------------------
-- Which version is being sold. The product id, its hypotheses and tests stay untouched: a prerelease product
-- continues with the same ids; marking a release only appends a row here.
CREATE TABLE product_releases (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,
    released_on date NOT NULL,
    how         text NOT NULL CHECK (how IN ('awal', 'ditandai')),  -- created as Sudah dijual / marked later
    created_by  uuid REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id)
);
CREATE INDEX product_releases_idx ON product_releases (product_id, created_at);

-- a product created (or first versioned) as Sudah dijual starts with that version as its release
CREATE FUNCTION release_on_sold_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.stage = 'Sudah dijual'
       AND NOT EXISTS (SELECT 1 FROM product_releases r WHERE r.product_id = NEW.product_id) THEN
        INSERT INTO product_releases (business_id, product_id, version_id, released_on, how, created_by)
             VALUES (NEW.business_id, NEW.product_id, NEW.id, (NEW.created_at AT TIME ZONE 'UTC')::date, 'awal', NEW.created_by);
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER release_on_sold_version AFTER INSERT ON product_versions
    FOR EACH ROW EXECUTE FUNCTION release_on_sold_version();
INSERT INTO product_releases (business_id, product_id, version_id, released_on, how, created_by)
SELECT DISTINCT ON (v.product_id) v.business_id, v.product_id, v.id, (v.created_at AT TIME ZONE 'UTC')::date, 'awal', v.created_by
  FROM product_versions v WHERE v.stage = 'Sudah dijual' ORDER BY v.product_id, v.version_no;

-- ---- data revision counter ------------------------------------------------------------------
CREATE TABLE product_data_revisions (
    product_id  uuid PRIMARY KEY,
    business_id uuid NOT NULL,
    revision    int NOT NULL DEFAULT 0,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id) ON DELETE CASCADE
);
CREATE FUNCTION bump_data_revision(p uuid, b uuid) RETURNS int LANGUAGE sql AS $$
    INSERT INTO product_data_revisions (product_id, business_id, revision) VALUES (p, b, 1)
    ON CONFLICT (product_id) DO UPDATE SET revision = product_data_revisions.revision + 1, updated_at = now()
    RETURNING revision $$;

-- ---- imports --------------------------------------------------------------------------------
CREATE TABLE data_imports (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    kind        text NOT NULL CHECK (kind IN ('transaksi', 'ulasan', 'stok', 'pasokan')),
    source      text NOT NULL CHECK (source IN ('manual', 'csv', 'xlsx')),
    file_name   text CHECK (length(file_name) <= 200),
    file_hash   text NOT NULL,
    origin      text NOT NULL CHECK (origin IN ('Data Aktual', 'Data Demo')),
    accepted    int NOT NULL CHECK (accepted >= 0),
    duplicate   int NOT NULL CHECK (duplicate >= 0),
    rejected    int NOT NULL CHECK (rejected >= 0),
    data_revision int,
    created_by  uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id),
    UNIQUE (id, business_id)
);
CREATE TRIGGER data_imports_origin BEFORE INSERT ON data_imports FOR EACH ROW EXECUTE FUNCTION origin_matches_business();

CREATE TABLE import_rows (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    import_id   uuid NOT NULL,
    row_no      int NOT NULL CHECK (row_no >= 1),
    status      text NOT NULL CHECK (status IN ('diterima', 'duplikat', 'ditolak')),
    reason      text,
    FOREIGN KEY (import_id, business_id) REFERENCES data_imports(id, business_id),
    UNIQUE (import_id, row_no)
);

-- ---- transactions, stock, supply ------------------------------------------------------------
CREATE TABLE transactions (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    product_variant_id uuid,
    import_id   uuid NOT NULL,
    row_no      int NOT NULL,
    sold_on     date NOT NULL,
    units       numeric(14,3) NOT NULL CHECK (units >= 0),
    unit        text NOT NULL,
    unit_price  numeric(14,2) CHECK (unit_price >= 0),
    external_id text,
    dedupe_key  text NOT NULL,
    stockout    boolean NOT NULL DEFAULT false,       -- demand limited by supply that day
    zero_confirmed boolean NOT NULL DEFAULT false,    -- a zero that is an observation, not a gap
    origin      text NOT NULL CHECK (origin IN ('Data Aktual', 'Data Demo')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id),
    FOREIGN KEY (product_variant_id, product_id, business_id) REFERENCES product_variants(id, product_id, business_id),
    FOREIGN KEY (import_id, business_id) REFERENCES data_imports(id, business_id),
    UNIQUE (product_id, dedupe_key)
);
CREATE INDEX transactions_day_idx ON transactions (product_id, sold_on);
CREATE TRIGGER transactions_origin BEFORE INSERT ON transactions FOR EACH ROW EXECUTE FUNCTION origin_matches_business();

CREATE TABLE stock_snapshots (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    product_variant_id uuid,
    import_id   uuid NOT NULL,
    measured_at timestamptz NOT NULL,
    quantity    numeric(14,3) NOT NULL CHECK (quantity >= 0),
    unit        text NOT NULL,
    stockout    boolean NOT NULL DEFAULT false,
    dedupe_key  text NOT NULL,
    origin      text NOT NULL CHECK (origin IN ('Data Aktual', 'Data Demo')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id),
    FOREIGN KEY (product_variant_id, product_id, business_id) REFERENCES product_variants(id, product_id, business_id),
    FOREIGN KEY (import_id, business_id) REFERENCES data_imports(id, business_id),
    UNIQUE (product_id, dedupe_key)
);
CREATE TRIGGER stock_snapshots_origin BEFORE INSERT ON stock_snapshots FOR EACH ROW EXECUTE FUNCTION origin_matches_business();

CREATE TABLE confirmed_supply (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    product_variant_id uuid,
    import_id   uuid NOT NULL,
    arrives_at  timestamptz NOT NULL,
    quantity    numeric(14,3) NOT NULL CHECK (quantity >= 0),
    unit        text NOT NULL,
    zero_confirmed boolean NOT NULL DEFAULT false,
    dedupe_key  text NOT NULL,
    origin      text NOT NULL CHECK (origin IN ('Data Aktual', 'Data Demo')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id),
    FOREIGN KEY (product_variant_id, product_id, business_id) REFERENCES product_variants(id, product_id, business_id),
    FOREIGN KEY (import_id, business_id) REFERENCES data_imports(id, business_id),
    UNIQUE (product_id, dedupe_key),
    CHECK (quantity > 0 OR zero_confirmed)
);
CREATE TRIGGER confirmed_supply_origin BEFORE INSERT ON confirmed_supply FOR EACH ROW EXECUTE FUNCTION origin_matches_business();

-- ---- public review form links ---------------------------------------------------------------
CREATE TABLE review_form_links (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    token_hash  text NOT NULL UNIQUE,        -- sha256 of the token; the token itself is shown once
    label       text CHECK (length(label) <= 100),
    created_by  uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    revoked_at  timestamptz,
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id),
    UNIQUE (id, business_id)
);
CREATE FUNCTION form_link_revoke_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.revoked_at IS NOT NULL THEN RAISE EXCEPTION 'Tautan yang dicabut tidak dapat dipulihkan'; END IF;
    NEW.revoked_at := now();
    RETURN NEW;
END $$;
CREATE TRIGGER form_link_revoke_guard BEFORE UPDATE ON review_form_links
    FOR EACH ROW EXECUTE FUNCTION form_link_revoke_guard();

-- ---- customer reviews -----------------------------------------------------------------------
-- (named customer_reviews: `reviews` already holds the Critic Agent's checks)
CREATE TABLE customer_reviews (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid,                                    -- version if known
    source      text NOT NULL CHECK (length(btrim(source)) BETWEEN 1 AND 60),
    source_id   text CHECK (length(source_id) <= 200),
    import_ref  text CHECK (length(import_ref) <= 200),
    role        text NOT NULL CHECK (role IN ('pelanggan', 'calon pembeli')),
    reviewed_on date NOT NULL,
    body        text NOT NULL CHECK (length(body) <= 2000),   -- masked before it is stored
    reason_not_buying text CHECK (length(reason_not_buying) <= 500),
    origin      text NOT NULL CHECK (origin IN ('Data Aktual', 'Data Demo')),
    import_id   uuid,
    form_link_id uuid,
    row_ref     text NOT NULL CHECK (length(row_ref) <= 200),  -- original row: "<import_id>#<row_no>" or "formulir:<link_id>"
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    FOREIGN KEY (import_id, business_id) REFERENCES data_imports(id, business_id),
    FOREIGN KEY (form_link_id, business_id) REFERENCES review_form_links(id, business_id),
    UNIQUE (id, business_id),
    CHECK (source_id IS NOT NULL OR import_ref IS NOT NULL),
    CHECK (length(btrim(body)) > 0 OR length(btrim(coalesce(reason_not_buying, ''))) > 0)
);
-- dedupe: (source, source_id) or the same import reference; similar text under other ids stays separate
CREATE UNIQUE INDEX customer_reviews_src_key ON customer_reviews (product_id, source, source_id) WHERE source_id IS NOT NULL;
CREATE UNIQUE INDEX customer_reviews_ref_key ON customer_reviews (product_id, import_ref) WHERE import_ref IS NOT NULL;
CREATE INDEX customer_reviews_day_idx ON customer_reviews (product_id, reviewed_on);
CREATE TRIGGER customer_reviews_origin BEFORE INSERT ON customer_reviews FOR EACH ROW EXECUTE FUNCTION origin_matches_business();

-- ---- themes and Customer Feedback Agent results ---------------------------------------------
CREATE TABLE review_themes (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    name        text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 80),
    cost        numeric(14,2) CHECK (cost >= 0),         -- owner's cost to fix, when known
    cost_currency text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id),
    UNIQUE (product_id, name),
    UNIQUE (id, business_id)
);

CREATE TABLE review_analyses (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_id  uuid NOT NULL,           -- the version whose hypotheses were matched and which cites the result
    mode        text NOT NULL CHECK (mode IN ('live', 'personal', 'fixture')),
    provider    text,
    model       text,
    status      text NOT NULL CHECK (status IN ('selesai', 'gagal')),
    failure_reason text,
    context_request text,
    data_revision int,
    usage       jsonb,
    created_by  uuid REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (version_id, product_id, business_id) REFERENCES product_versions(id, product_id, business_id),
    UNIQUE (id, business_id),
    CHECK (status <> 'gagal' OR failure_reason IS NOT NULL)
);
CREATE TRIGGER review_analyses_demo BEFORE INSERT ON review_analyses FOR EACH ROW EXECUTE FUNCTION demo_only_mode();

-- which reviews an analysis covered (a review with no theme is still covered)
CREATE TABLE review_analysis_items (
    analysis_id uuid NOT NULL,
    review_id   uuid NOT NULL,
    business_id uuid NOT NULL,
    PRIMARY KEY (analysis_id, review_id),
    FOREIGN KEY (analysis_id, business_id) REFERENCES review_analyses(id, business_id),
    FOREIGN KEY (review_id, business_id) REFERENCES customer_reviews(id, business_id)
);

CREATE TABLE review_theme_assignments (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    analysis_id uuid NOT NULL,
    review_id   uuid NOT NULL,
    theme_id    uuid NOT NULL,
    impact      text NOT NULL CHECK (impact IN ('tinggi', 'sedang', 'rendah', 'tidak diketahui')),
    reason      text NOT NULL,
    FOREIGN KEY (analysis_id, review_id) REFERENCES review_analysis_items(analysis_id, review_id),
    FOREIGN KEY (theme_id, business_id) REFERENCES review_themes(id, business_id),
    UNIQUE (analysis_id, review_id, theme_id)            -- once per theme per review
);

CREATE TABLE hypothesis_matches (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    analysis_id uuid NOT NULL,
    hypothesis_id uuid NOT NULL,
    verdict     text NOT NULL CHECK (verdict IN ('Didukung', 'Dipertanyakan', 'Bukti Belum Cukup')),
    supporting  uuid[] NOT NULL DEFAULT '{}',
    contradicting uuid[] NOT NULL DEFAULT '{}',
    note        text,
    data_revision int,
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (analysis_id, business_id) REFERENCES review_analyses(id, business_id),
    FOREIGN KEY (hypothesis_id, business_id) REFERENCES hypotheses(id, business_id),
    UNIQUE (analysis_id, hypothesis_id)
);

-- ---- RLS + FORCE, least privilege -----------------------------------------------------------
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['product_variants', 'product_releases', 'product_data_revisions', 'data_imports',
        'import_rows', 'transactions', 'stock_snapshots', 'confirmed_supply', 'review_form_links', 'customer_reviews',
        'review_themes', 'review_analyses', 'review_analysis_items', 'review_theme_assignments', 'hypothesis_matches']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY %I ON %I FOR SELECT TO sidekick_app USING (is_member(business_id))', t || '_select', t);
        EXECUTE format('CREATE POLICY %I ON %I FOR INSERT TO sidekick_app WITH CHECK (is_member(business_id))', t || '_insert', t);
        EXECUTE format('GRANT SELECT, INSERT ON %I TO sidekick_app', t);
    END LOOP;
END $$;

GRANT UPDATE (revision, updated_at) ON product_data_revisions TO sidekick_app;
CREATE POLICY product_data_revisions_update ON product_data_revisions FOR UPDATE TO sidekick_app
    USING (is_member(business_id)) WITH CHECK (is_member(business_id));
GRANT UPDATE (revoked_at) ON review_form_links TO sidekick_app;
CREATE POLICY review_form_links_update ON review_form_links FOR UPDATE TO sidekick_app
    USING (is_member(business_id)) WITH CHECK (is_member(business_id));
GRANT UPDATE (cost, cost_currency) ON review_themes TO sidekick_app;
CREATE POLICY review_themes_update ON review_themes FOR UPDATE TO sidekick_app
    USING (is_member(business_id)) WITH CHECK (is_member(business_id));
GRANT EXECUTE ON FUNCTION bump_data_revision(uuid, uuid) TO sidekick_app;

-- ---- the public form: token in, one review out, nothing readable ----------------------------
-- The API role has no policy that lets an anonymous request read or write any tenant table. These two
-- SECURITY DEFINER functions are the only door: a valid, unrevoked token can read the product NAME and add one
-- review to that one product. Spam backstop here too: at most 30 submissions per link per 10 minutes.
CREATE FUNCTION form_link_info(p_hash text) RETURNS TABLE (product_name text, tz text) LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = public, pg_temp AS $$
    SELECT (SELECT v.name FROM product_versions v WHERE v.product_id = l.product_id ORDER BY v.version_no DESC LIMIT 1),
           (SELECT b.timezone FROM businesses b WHERE b.id = l.business_id)
      FROM review_form_links l WHERE l.token_hash = p_hash AND l.revoked_at IS NULL $$;

CREATE FUNCTION submit_review_form(p_hash text, p_role text, p_body text, p_reason text, p_day date)
    RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE l review_form_links%ROWTYPE; demo boolean; n int;
BEGIN
    SELECT * INTO l FROM review_form_links WHERE token_hash = p_hash AND revoked_at IS NULL;
    IF NOT FOUND THEN RETURN 'tidak_ada'; END IF;
    SELECT count(*) INTO n FROM customer_reviews WHERE form_link_id = l.id AND created_at > now() - interval '10 minutes';
    IF n >= 30 THEN RETURN 'terlalu_banyak'; END IF;
    SELECT is_demo INTO demo FROM businesses WHERE id = l.business_id;
    INSERT INTO customer_reviews (business_id, product_id, source, source_id, role, reviewed_on, body, reason_not_buying,
                                  origin, form_link_id, row_ref)
         VALUES (l.business_id, l.product_id, 'formulir', gen_random_uuid()::text, p_role, p_day, coalesce(p_body, ''),
                 nullif(btrim(coalesce(p_reason, '')), ''), CASE WHEN demo THEN 'Data Demo' ELSE 'Data Aktual' END,
                 l.id, 'formulir:' || l.id);
    PERFORM bump_data_revision(l.product_id, l.business_id);
    RETURN 'ok';
END $$;
REVOKE ALL ON FUNCTION form_link_info(text), submit_review_form(text, text, text, text, date) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION form_link_info(text), submit_review_form(text, text, text, text, date) TO sidekick_app;

-- ---- citable reviews (`ulasan`), tema calculations without an analysis run ------------------
ALTER TABLE calculations ALTER COLUMN run_id DROP NOT NULL;   -- tema is bound to the review data revision, not to a persona run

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
    CHECK (ref_type IN ('pesaing', 'reaksi', 'pesan', 'hipotesis', 'uji_nyata', 'kriteria', 'hitungan', 'ulasan'));
ALTER TABLE retrieval_chunks ADD CONSTRAINT retrieval_chunks_ref_type_check
    CHECK (ref_type IN ('pesaing', 'reaksi', 'pesan', 'hipotesis', 'uji_nyata', 'kriteria', 'hitungan', 'ulasan'));
-- reviews belong to the product, so one review is retrievable for every version
ALTER TABLE retrieval_chunks DROP CONSTRAINT retrieval_chunks_ref_type_ref_id_key;
ALTER TABLE retrieval_chunks ADD CONSTRAINT retrieval_chunks_ref_version_key UNIQUE (ref_type, ref_id, version_id);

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
    ELSIF NEW.ref_type = 'hitungan' THEN  -- the latest calculation of its kind: of the current run, or run-less (tema)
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
    ELSIF NEW.ref_type = 'ulasan' THEN  -- a review of the same business and PRODUCT (reviews are not version-bound)
        SELECT true INTO ok FROM customer_reviews x WHERE x.id = NEW.ref_id AND x.business_id = NEW.business_id
           AND x.product_id = NEW.product_id;
    END IF;
    IF ok IS NOT TRUE THEN
        RAISE EXCEPTION 'Rujukan % tidak ada pada usaha/produk/versi ini atau sudah digantikan', NEW.ref_type;
    END IF;
    RETURN NEW;
END $$;
