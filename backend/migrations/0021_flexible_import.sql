-- S2: flexible CSV. Imports keep the owner's column mapping and the original cell text of the mapped columns;
-- business datasets (price/cost/profit tables with no dates) are stored apart from transactions.
-- 0001-0020 stay as they were. Both new tables: RLS + FORCE, SELECT/INSERT only (append-only).
ALTER TABLE data_imports ADD COLUMN mapping jsonb, ADD COLUMN delimiter text;
ALTER TABLE import_rows ADD COLUMN raw jsonb;   -- original text of the mapped, non-personal columns of that row

CREATE TABLE business_datasets (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL REFERENCES businesses(id),
    file_name   text CHECK (length(file_name) <= 200),
    file_hash   text NOT NULL,
    delimiter   text,
    mapping     jsonb NOT NULL,              -- {original column: role}
    row_count   int NOT NULL CHECK (row_count >= 0),
    rejected    jsonb NOT NULL DEFAULT '[]', -- [{row, reason}] (first 200)
    origin      text NOT NULL CHECK (origin IN ('Data Aktual', 'Data Demo')),
    created_by  uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, business_id),
    UNIQUE (business_id, file_hash)          -- the same file twice is one dataset
);
CREATE TRIGGER business_datasets_origin BEFORE INSERT ON business_datasets FOR EACH ROW EXECUTE FUNCTION origin_matches_business();

CREATE TABLE dataset_rows (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    dataset_id  uuid NOT NULL,
    row_no      int NOT NULL CHECK (row_no >= 1),
    raw         jsonb NOT NULL,              -- {role: original text}
    FOREIGN KEY (dataset_id, business_id) REFERENCES business_datasets(id, business_id),
    UNIQUE (dataset_id, row_no)
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['business_datasets', 'dataset_rows'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY %I ON %I FOR SELECT TO sidekick_app USING (is_member(business_id))', t || '_select', t);
        EXECUTE format('CREATE POLICY %I ON %I FOR INSERT TO sidekick_app WITH CHECK (is_member(business_id))', t || '_insert', t);
        EXECUTE format('GRANT SELECT, INSERT ON %I TO sidekick_app', t);
    END LOOP;
END $$;
