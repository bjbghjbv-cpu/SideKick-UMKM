-- R1: version content can be edited in place (owner decision), every result remembers the content it was made for,
-- and products/versions are deleted softly. Additive; 0001-0017 stay as they were.
--
-- content_hash = sha256 of the material fields (name, description, industry, price, currency, unit, region, target,
-- variants). A result is "current" only while its content_hash equals the version's content_hash.

ALTER TABLE product_versions ADD COLUMN content_hash text;
ALTER TABLE product_versions ADD COLUMN content_rev int NOT NULL DEFAULT 1;
ALTER TABLE product_versions ADD COLUMN updated_at timestamptz;
ALTER TABLE product_versions ADD COLUMN deleted_at timestamptz;
ALTER TABLE products ADD COLUMN deleted_at timestamptz;

CREATE FUNCTION version_content_hash(vid uuid) RETURNS text LANGUAGE sql STABLE AS $$
    SELECT encode(sha256(convert_to(jsonb_build_array(
        v.name, v.description, v.industry, v.price::text, v.currency, v.unit, coalesce(v.region, ''), v.target,
        coalesce((SELECT jsonb_agg(jsonb_build_array(x.name, coalesce(x.price::text, ''), coalesce(x.unit, ''))
                                   ORDER BY x.position) FROM variants x WHERE x.version_id = v.id), '[]'::jsonb)
    )::text, 'UTF8')), 'hex') FROM product_versions v WHERE v.id = vid
$$;
GRANT EXECUTE ON FUNCTION version_content_hash(uuid) TO sidekick_app;

-- What a result was made from: the fields an agent receives, as they were at that moment.
CREATE FUNCTION version_snapshot(vid uuid) RETURNS jsonb LANGUAGE sql STABLE AS $$
    SELECT jsonb_build_object('name', v.name, 'description', v.description, 'industry', v.industry,
                              'price', v.price::text, 'currency', v.currency, 'unit', v.unit, 'target', v.target,
                              'region', v.region, 'content_hash', v.content_hash,
                              'variants', coalesce((SELECT jsonb_agg(jsonb_build_object('name', x.name, 'price', x.price::text,
                                                                                        'unit', x.unit) ORDER BY x.position)
                                                    FROM variants x WHERE x.version_id = v.id), '[]'::jsonb))
    FROM product_versions v WHERE v.id = vid
$$;
GRANT EXECUTE ON FUNCTION version_snapshot(uuid) TO sidekick_app;

-- Guard: identity never changes; an analysed version can never be un-analysed; content changes only together
-- with a +1 content_rev (the edit route), so a stray UPDATE cannot rewrite what results were made from.
CREATE OR REPLACE FUNCTION product_versions_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.analysed_at IS NOT NULL THEN
            RAISE EXCEPTION 'Versi yang sudah dianalisis tidak dapat dihapus';
        END IF;
        RETURN OLD;
    END IF;
    IF OLD.analysed_at IS NOT NULL AND NEW.analysed_at IS DISTINCT FROM OLD.analysed_at THEN
        RAISE EXCEPTION 'Versi yang sudah dianalisis tidak dapat diubah';
    END IF;
    IF (NEW.stage, NEW.version_no, NEW.product_id, NEW.business_id)
       IS DISTINCT FROM (OLD.stage, OLD.version_no, OLD.product_id, OLD.business_id) THEN
        RAISE EXCEPTION 'Identitas versi tidak dapat diubah';
    END IF;
    IF (NEW.industry, NEW.name, NEW.description, NEW.price, NEW.currency, NEW.unit, NEW.target, NEW.region)
       IS DISTINCT FROM (OLD.industry, OLD.name, OLD.description, OLD.price, OLD.currency, OLD.unit, OLD.target, OLD.region)
       AND NEW.content_rev <> OLD.content_rev + 1 THEN
        RAISE EXCEPTION 'Isi versi hanya berubah lewat penyuntingan versi';
    END IF;
    RETURN NEW;
END $$;

UPDATE product_versions SET content_hash = version_content_hash(id);
ALTER TABLE product_versions ALTER COLUMN content_hash SET NOT NULL;

GRANT UPDATE (industry, name, description, price, unit, target, region, content_hash, content_rev, updated_at,
              deleted_at) ON product_versions TO sidekick_app;
GRANT UPDATE (deleted_at) ON products TO sidekick_app;
CREATE POLICY products_update ON products FOR UPDATE TO sidekick_app
    USING (is_member(business_id)) WITH CHECK (is_member(business_id));
CREATE INDEX products_business_alive_idx ON products (business_id) WHERE deleted_at IS NULL;

-- ---- results remember the content they were made for ---------------------------------------------
ALTER TABLE analysis_runs ADD COLUMN content_hash text;
ALTER TABLE analysis_runs ADD COLUMN input_snapshot jsonb;
ALTER TABLE persona_reactions ADD COLUMN content_hash text;
ALTER TABLE messages ADD COLUMN content_hash text;
ALTER TABLE real_tests ADD COLUMN content_hash text;
ALTER TABLE recommendation_runs ADD COLUMN content_hash text;

-- Until now content was immutable, so the version's current content is exactly what each old row was made from.
UPDATE analysis_runs r SET content_hash = v.content_hash, input_snapshot = version_snapshot(v.id)
    FROM product_versions v WHERE v.id = r.version_id;
UPDATE persona_reactions x SET content_hash = r.content_hash FROM analysis_runs r WHERE r.id = x.run_id;
UPDATE messages m SET content_hash = v.content_hash FROM conversations c JOIN product_versions v ON v.id = c.version_id
    WHERE c.id = m.conversation_id;
UPDATE real_tests t SET content_hash = v.content_hash FROM product_versions v WHERE v.id = t.version_id;
UPDATE recommendation_runs r SET content_hash = v.content_hash FROM product_versions v WHERE v.id = r.version_id;
ALTER TABLE analysis_runs ALTER COLUMN content_hash SET NOT NULL;
ALTER TABLE analysis_runs ALTER COLUMN input_snapshot SET NOT NULL;
ALTER TABLE persona_reactions ALTER COLUMN content_hash SET NOT NULL;
ALTER TABLE messages ALTER COLUMN content_hash SET NOT NULL;
ALTER TABLE real_tests ALTER COLUMN content_hash SET NOT NULL;
ALTER TABLE recommendation_runs ALTER COLUMN content_hash SET NOT NULL;

-- Stamped by the database at insert time, so no write path can forget it or claim another content.
CREATE FUNCTION stamp_content_hash() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE h text;
BEGIN
    IF TG_TABLE_NAME = 'persona_reactions' THEN
        SELECT content_hash INTO h FROM analysis_runs WHERE id = NEW.run_id;
    ELSIF TG_TABLE_NAME = 'messages' THEN
        SELECT v.content_hash INTO h FROM conversations c JOIN product_versions v ON v.id = c.version_id
            WHERE c.id = NEW.conversation_id;
    ELSE
        SELECT content_hash INTO h FROM product_versions WHERE id = NEW.version_id;
        IF TG_TABLE_NAME = 'analysis_runs' THEN NEW.input_snapshot := version_snapshot(NEW.version_id); END IF;
    END IF;
    IF h IS NULL THEN RAISE EXCEPTION 'Isi versi tidak ditemukan untuk menandai hasil'; END IF;
    NEW.content_hash := h;
    RETURN NEW;
END $$;
CREATE TRIGGER analysis_runs_content BEFORE INSERT ON analysis_runs FOR EACH ROW EXECUTE FUNCTION stamp_content_hash();
CREATE TRIGGER persona_reactions_content BEFORE INSERT ON persona_reactions FOR EACH ROW EXECUTE FUNCTION stamp_content_hash();
CREATE TRIGGER messages_content BEFORE INSERT ON messages FOR EACH ROW EXECUTE FUNCTION stamp_content_hash();
CREATE TRIGGER real_tests_content BEFORE INSERT ON real_tests FOR EACH ROW EXECUTE FUNCTION stamp_content_hash();
CREATE TRIGGER recommendation_runs_content BEFORE INSERT ON recommendation_runs FOR EACH ROW EXECUTE FUNCTION stamp_content_hash();
