-- F03-a: verified competitor cards (business + product + public evidence), service region, research status.
-- Forward-only, additive: every new column is nullable or defaulted, so rows of older runs stay readable.

ALTER TABLE product_versions ADD COLUMN region text CHECK (region IS NULL OR length(btrim(region)) > 0);

-- Same guard as 0003, now also covering `region` (content never changes once written).
CREATE OR REPLACE FUNCTION product_versions_guard() RETURNS trigger LANGUAGE plpgsql AS $$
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
        NEW.target, NEW.region, NEW.version_no, NEW.product_id, NEW.business_id)
       IS DISTINCT FROM
       (OLD.stage, OLD.industry, OLD.name, OLD.description, OLD.price, OLD.currency, OLD.unit,
        OLD.target, OLD.region, OLD.version_no, OLD.product_id, OLD.business_id) THEN
        RAISE EXCEPTION 'Isi versi tidak dapat diubah; buat versi baru';
    END IF;
    RETURN NEW;
END $$;

-- A price that was not proven on the page is NULL ("Harga belum ditemukan"), never guessed.
ALTER TABLE competitor_offers ALTER COLUMN price DROP NOT NULL;
ALTER TABLE competitor_offers
    ADD COLUMN business_name    text,
    ADD COLUMN product_name     text,
    ADD COLUMN kind             text CHECK (kind IN ('langsung', 'pengganti')),
    ADD COLUMN relevance_reason text,
    ADD COLUMN location         text,
    ADD COLUMN region_match     boolean,
    ADD COLUMN note             text,
    ADD COLUMN urls             jsonb NOT NULL DEFAULT '[]'::jsonb,   -- every page merged into this card
    ADD COLUMN claims           jsonb NOT NULL DEFAULT '[]'::jsonb;   -- [{field,text,quote,url,status,reason}]

-- Honest research status per run: found | none_verified | search_failed | fetch_failed | extract_failed.
ALTER TABLE analysis_runs ADD COLUMN research jsonb;
GRANT UPDATE (research) ON analysis_runs TO sidekick_app;
