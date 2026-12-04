-- T7c (F15, U13): sumber kasir (adapter lokal), riwayat sinkronisasi. 0001-0015 tetap.
-- Transaksi kasir memakai tabel `transactions` dan jalur impor yang sama; ID eksternal = "<jenis>:<id kasir>" sehingga
-- kunci unik (product_id, dedupe_key) yang sudah ada mencegah duplikat. Kredensial hanya dibaca server (tidak pernah dikirim).
CREATE TABLE pos_sources (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    kind        text NOT NULL CHECK (kind IN ('csv_generik')),
    label       text CHECK (length(label) <= 100),
    credential  text CHECK (length(credential) <= 500),
    payload     text NOT NULL CHECK (length(payload) <= 2000000),   -- ekspor CSV kasir (adapter lokal)
    created_by  uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id),
    UNIQUE (id, business_id)
);
CREATE INDEX pos_sources_idx ON pos_sources (product_id, created_at);

CREATE TABLE pos_syncs (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    source_id   uuid NOT NULL,
    status      text NOT NULL CHECK (status IN ('berhasil', 'gagal', 'sebagian')),
    attempts    int NOT NULL CHECK (attempts >= 1),
    accepted    int NOT NULL DEFAULT 0,
    duplicate   int NOT NULL DEFAULT 0,
    rejected    int NOT NULL DEFAULT 0,
    import_id   uuid,
    error       text CHECK (length(error) <= 500),
    transient   boolean NOT NULL DEFAULT false,
    created_by  uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id),
    FOREIGN KEY (source_id, business_id) REFERENCES pos_sources(id, business_id)
);
CREATE INDEX pos_syncs_idx ON pos_syncs (product_id, created_at);

DO $$ DECLARE t text; BEGIN
    FOREACH t IN ARRAY ARRAY['pos_sources', 'pos_syncs'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY %I ON %I FOR SELECT TO sidekick_app USING (is_member(business_id))', t || '_select', t);
        EXECUTE format('CREATE POLICY %I ON %I FOR INSERT TO sidekick_app WITH CHECK (is_member(business_id))', t || '_insert', t);
        EXECUTE format('GRANT SELECT, INSERT ON %I TO sidekick_app', t);
    END LOOP;
END $$;
