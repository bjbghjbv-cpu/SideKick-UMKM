-- T3a-fix: results belong to a run. Reactions are kept per run (old runs stay readable), evidence is scoped
-- to the run that produced it, and the origin label must match the run's mode. 0006 stays as it was.

-- Evidence: which run produced it. Backfill through its competitor offer, else the version's latest run.
ALTER TABLE evidence ADD COLUMN run_id uuid;
UPDATE evidence e SET run_id = o.run_id FROM competitor_offers o WHERE o.evidence_id = e.id;
UPDATE evidence e SET run_id = (SELECT r.id FROM analysis_runs r WHERE r.version_id = e.version_id
                                ORDER BY r.is_current DESC, r.created_at DESC LIMIT 1) WHERE e.run_id IS NULL;
ALTER TABLE evidence ALTER COLUMN run_id SET NOT NULL;
ALTER TABLE evidence ADD FOREIGN KEY (run_id, business_id) REFERENCES analysis_runs(id, business_id);
CREATE INDEX evidence_run_idx ON evidence (run_id);

-- Reactions: one per (run, persona) instead of one per (version, persona); never moved between runs.
ALTER TABLE persona_reactions DROP CONSTRAINT persona_reactions_version_id_persona_id_key;
ALTER TABLE persona_reactions ADD CONSTRAINT persona_reactions_run_persona_key UNIQUE (run_id, persona_id);
CREATE INDEX persona_reactions_version_idx ON persona_reactions (version_id);
REVOKE UPDATE (run_id) ON persona_reactions FROM sidekick_app;

-- Hypotheses remember the run whose reactions were current when they were saved.
ALTER TABLE hypotheses ADD COLUMN run_id uuid;
UPDATE hypotheses h SET run_id = (SELECT r.id FROM analysis_runs r WHERE r.version_id = h.version_id
                                  ORDER BY r.is_current DESC, r.created_at DESC LIMIT 1);
ALTER TABLE hypotheses ALTER COLUMN run_id SET NOT NULL;
ALTER TABLE hypotheses ADD FOREIGN KEY (run_id, business_id) REFERENCES analysis_runs(id, business_id);

-- Backstop: a row belongs to a run of the same version and carries the origin that run's mode implies
-- (fixture = Data Demo; live/personal = Data Aktual evidence and Simulasi AI personas). A reaction must
-- also match its persona's origin, so Simulasi AI and Data Demo never mix inside one run's results.
CREATE FUNCTION run_scope() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r analysis_runs%ROWTYPE; want text; pers text;
BEGIN
    SELECT * INTO r FROM analysis_runs WHERE id = NEW.run_id AND business_id = NEW.business_id;
    IF NOT FOUND OR r.version_id <> NEW.version_id THEN
        RAISE EXCEPTION 'Hasil harus milik run dari versi yang sama';
    END IF;
    IF TG_TABLE_NAME = 'evidence' THEN
        want := CASE r.mode WHEN 'fixture' THEN 'Data Demo' ELSE 'Data Aktual' END;
    ELSE
        want := CASE r.mode WHEN 'fixture' THEN 'Data Demo' ELSE 'Simulasi AI' END;
        SELECT origin INTO pers FROM personas WHERE id = NEW.persona_id;
        IF pers IS DISTINCT FROM want THEN
            RAISE EXCEPTION 'Asal persona (%) tidak sesuai mode run; tidak dicampur', pers;
        END IF;
    END IF;
    IF NEW.origin <> want THEN
        RAISE EXCEPTION 'Asal data % tidak sesuai mode run %', NEW.origin, r.mode;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER evidence_scope BEFORE INSERT ON evidence FOR EACH ROW EXECUTE FUNCTION run_scope();
CREATE TRIGGER reactions_scope BEFORE INSERT ON persona_reactions FOR EACH ROW EXECUTE FUNCTION run_scope();
