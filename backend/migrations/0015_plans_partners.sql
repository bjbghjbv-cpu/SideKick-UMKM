-- T7b (F14): the hackathon tester right is separate from the commercial plan; Kemitraan mentor links with the
-- mentee owner's explicit consent. Additive, forward-only.
ALTER TABLE entitlements ADD COLUMN tester boolean NOT NULL DEFAULT false;
-- tester used to overwrite `plan`: move it to its own flag so the commercial plan stays whatever it was (gratis)
UPDATE entitlements SET tester = true, plan = 'gratis' WHERE plan = 'penguji_hackathon';

CREATE TABLE partner_links (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    partner_user_id     uuid NOT NULL REFERENCES users(id),
    partner_business_id uuid NOT NULL REFERENCES businesses(id),
    invited_email       text NOT NULL CHECK (invited_email = lower(invited_email) AND length(invited_email) BETWEEN 3 AND 254),
    mentee_business_id  uuid REFERENCES businesses(id),      -- set when the owner accepts, chosen by the owner
    status              text NOT NULL DEFAULT 'diundang' CHECK (status IN ('diundang', 'aktif', 'dicabut', 'ditolak')),
    created_at          timestamptz NOT NULL DEFAULT now(),
    decided_at          timestamptz,
    CHECK (mentee_business_id IS NULL OR mentee_business_id <> partner_business_id),
    CHECK (status <> 'aktif' OR mentee_business_id IS NOT NULL)
);
CREATE UNIQUE INDEX partner_links_open ON partner_links (partner_user_id, invited_email) WHERE status IN ('diundang', 'aktif');
CREATE INDEX partner_links_mentee ON partner_links (mentee_business_id) WHERE mentee_business_id IS NOT NULL;
CREATE INDEX partner_links_email ON partner_links (invited_email);

CREATE FUNCTION app_email() RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS
$$ SELECT lower(email) FROM users WHERE id = app_uid() $$;
GRANT EXECUTE ON FUNCTION app_email() TO sidekick_app;

ALTER TABLE partner_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE partner_links FORCE ROW LEVEL SECURITY;
GRANT SELECT, INSERT ON partner_links TO sidekick_app;
GRANT UPDATE (status, mentee_business_id, decided_at) ON partner_links TO sidekick_app;

-- visible to the mentor, to the invited owner (by email) and to members of the linked mentee business
CREATE POLICY partner_links_select ON partner_links FOR SELECT TO sidekick_app
    USING (partner_user_id = app_uid() OR invited_email = (SELECT app_email()) OR (mentee_business_id IS NOT NULL AND is_member(mentee_business_id)));
-- only a member of a Kemitraan business may invite, and only as themselves
CREATE POLICY partner_links_insert ON partner_links FOR INSERT TO sidekick_app
    WITH CHECK (partner_user_id = app_uid() AND status = 'diundang' AND mentee_business_id IS NULL AND is_member(partner_business_id)
                AND EXISTS (SELECT 1 FROM entitlements e WHERE e.business_id = partner_business_id AND e.plan = 'kemitraan'));
CREATE POLICY partner_links_update ON partner_links FOR UPDATE TO sidekick_app
    USING (partner_user_id = app_uid() OR invited_email = (SELECT app_email()) OR (mentee_business_id IS NOT NULL AND is_member(mentee_business_id)))
    WITH CHECK (
        (partner_user_id = app_uid() AND status = 'dicabut')                                        -- the mentor ends it
        OR (mentee_business_id IS NOT NULL AND is_member(mentee_business_id) AND status IN ('aktif', 'dicabut'))  -- the owner accepts or revokes
        OR (invited_email = (SELECT app_email()) AND status = 'ditolak'));                          -- the owner declines

-- The mentor's report: counts and states only. No review text, no customer data, no figures of money. It is a
-- SECURITY DEFINER function because the mentor is not a member of the mentee business; it re-checks consent itself.
CREATE FUNCTION partner_report(link uuid) RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public AS $$
DECLARE l partner_links; out jsonb;
BEGIN
    SELECT * INTO l FROM partner_links WHERE id = link AND status = 'aktif' AND partner_user_id = app_uid();
    IF NOT FOUND THEN RETURN NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM entitlements e JOIN business_members m ON m.business_id = e.business_id
                   WHERE m.user_id = app_uid() AND e.plan = 'kemitraan') THEN RETURN NULL; END IF;
    SELECT jsonb_build_object(
        'business_name', (SELECT name FROM businesses WHERE id = l.mentee_business_id),
        'products', COALESCE((SELECT jsonb_agg(jsonb_build_object(
            'name', v.name, 'stage', v.stage, 'version_no', v.version_no,
            'review_count', (SELECT count(*) FROM customer_reviews r WHERE r.product_id = p.id),
            'reviews_unanalysed', (SELECT count(*) FROM customer_reviews r WHERE r.product_id = p.id AND NOT EXISTS
                (SELECT 1 FROM review_analysis_items i WHERE i.review_id = r.id)),
            'sales_days', (SELECT count(DISTINCT sold_on) FROM transactions t WHERE t.product_id = p.id),
            'last_sale_on', (SELECT max(sold_on) FROM transactions t WHERE t.product_id = p.id),
            'persona_analysis_status', (SELECT a.status FROM analysis_runs a WHERE a.product_id = p.id AND a.is_current
                ORDER BY a.created_at DESC LIMIT 1),
            'persona_analysis_at', (SELECT a.created_at FROM analysis_runs a WHERE a.product_id = p.id AND a.is_current
                ORDER BY a.created_at DESC LIMIT 1)
            ) ORDER BY p.created_at)
            FROM products p JOIN LATERAL (SELECT * FROM product_versions x WHERE x.product_id = p.id ORDER BY x.version_no DESC LIMIT 1) v ON true
            WHERE p.business_id = l.mentee_business_id), '[]'::jsonb)) INTO out;
    RETURN out;
END $$;
REVOKE ALL ON FUNCTION partner_report(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION partner_report(uuid) TO sidekick_app;
