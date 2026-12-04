-- T4a-fix: actions/assumptions of a recommendation, the analysis run an interview message belongs to,
-- and a ref scope that accepts only the latest calculation per kind, the current criteria and messages of
-- the current analysis run. 0008 stays as it was.
ALTER TABLE recommendations ADD COLUMN actions     jsonb NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE recommendations ADD COLUMN assumptions jsonb NOT NULL DEFAULT '[]'::jsonb;

-- Interview messages carry the run whose reaction/evidence the persona spoke from. Consultation messages stay NULL.
ALTER TABLE messages ADD COLUMN run_id uuid;
ALTER TABLE messages ADD FOREIGN KEY (run_id, business_id) REFERENCES analysis_runs(id, business_id);
-- best effort for rows written before this column: the newest run of the version that existed at that time
UPDATE messages m SET run_id = (
    SELECT r.id FROM conversations cv JOIN analysis_runs r ON r.version_id = cv.version_id
     WHERE cv.id = m.conversation_id AND r.created_at <= m.created_at ORDER BY r.created_at DESC, r.id LIMIT 1)
 WHERE m.conversation_id IN (SELECT id FROM conversations WHERE mode = 'persona');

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
    ELSIF NEW.ref_type = 'hitungan' THEN  -- current run AND the latest calculation of its kind
        SELECT true INTO ok FROM calculations c JOIN analysis_runs r ON r.id = c.run_id
         WHERE c.id = NEW.ref_id AND c.business_id = NEW.business_id AND c.product_id = NEW.product_id
           AND c.version_id = NEW.version_id AND r.is_current
           AND c.id = (SELECT c2.id FROM calculations c2 WHERE c2.run_id = c.run_id AND c2.kind = c.kind
                        ORDER BY c2.created_at DESC, c2.id LIMIT 1);
    ELSIF NEW.ref_type = 'pesan' THEN  -- a message of a superseded run stays readable but is not citable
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
    ELSIF NEW.ref_type = 'kriteria' THEN  -- only the current (newest) criteria of the version
        SELECT true INTO ok FROM owner_criteria c WHERE c.id = NEW.ref_id AND c.business_id = NEW.business_id
           AND c.product_id = NEW.product_id AND c.version_id = NEW.version_id
           AND c.id = (SELECT c2.id FROM owner_criteria c2 WHERE c2.version_id = c.version_id
                        ORDER BY c2.recorded_at DESC, c2.id LIMIT 1);
    END IF;
    IF ok IS NOT TRUE THEN
        RAISE EXCEPTION 'Rujukan % tidak ada pada usaha/produk/versi ini atau sudah digantikan', NEW.ref_type;
    END IF;
    RETURN NEW;
END $$;
