-- Products, immutable versions, variants and drafts (PRD F02).
CREATE TABLE products (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id     uuid NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    created_by      uuid NOT NULL REFERENCES users(id),
    idempotency_key text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, business_id)
);
CREATE UNIQUE INDEX products_idem_key ON products (business_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE TABLE product_versions (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    version_no  int  NOT NULL CHECK (version_no >= 1),
    stage       text NOT NULL CHECK (stage IN ('Prarilis', 'Sudah dijual')),
    industry    text NOT NULL CHECK (industry IN ('F&B', 'Ritel/D2C', 'Software/SaaS')),
    name        text NOT NULL CHECK (length(btrim(name)) > 0),
    description text NOT NULL CHECK (length(btrim(description)) > 0),
    price       numeric(14,2) NOT NULL CHECK (price >= 0),
    currency    text NOT NULL DEFAULT 'IDR',
    unit        text NOT NULL CHECK (length(btrim(unit)) > 0),
    target      text NOT NULL CHECK (length(btrim(target)) > 0),
    created_by  uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    analysed_at timestamptz,
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id) ON DELETE CASCADE,
    UNIQUE (product_id, version_no),
    UNIQUE (id, business_id)
);

-- Content never changes in place; once analysed, nothing changes or disappears.
CREATE FUNCTION product_versions_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.analysed_at IS NOT NULL THEN
            RAISE EXCEPTION 'Versi yang sudah dianalisis tidak dapat dihapus';
        END IF;
        RETURN OLD;
    END IF;
    IF OLD.analysed_at IS NOT NULL THEN
        RAISE EXCEPTION 'Versi yang sudah dianalisis tidak dapat diubah';
    END IF;
    IF (NEW.stage, NEW.industry, NEW.name, NEW.description, NEW.price, NEW.currency, NEW.unit,
        NEW.target, NEW.version_no, NEW.product_id, NEW.business_id)
       IS DISTINCT FROM
       (OLD.stage, OLD.industry, OLD.name, OLD.description, OLD.price, OLD.currency, OLD.unit,
        OLD.target, OLD.version_no, OLD.product_id, OLD.business_id) THEN
        RAISE EXCEPTION 'Isi versi tidak dapat diubah; buat versi baru';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER product_versions_guard BEFORE UPDATE OR DELETE ON product_versions
    FOR EACH ROW EXECUTE FUNCTION product_versions_guard();

CREATE TABLE variants (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL,
    version_id  uuid NOT NULL,
    position    int  NOT NULL,
    name        text NOT NULL CHECK (length(btrim(name)) > 0),
    price       numeric(14,2) CHECK (price >= 0),
    unit        text,
    FOREIGN KEY (version_id, business_id) REFERENCES product_versions(id, business_id) ON DELETE CASCADE
);
CREATE INDEX variants_version_idx ON variants (version_id);

-- product_id NULL = draft of a product not yet created. One draft per user and slot.
CREATE TABLE product_drafts (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id uuid NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    product_id  uuid,
    data        jsonb NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX product_drafts_slot_key ON product_drafts
    (business_id, user_id, coalesce(product_id, '00000000-0000-0000-0000-000000000000'::uuid));
