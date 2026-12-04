-- Tenant isolation in Postgres. The API role is non-owner and non-superuser, and sets
-- app.user_id per transaction (set_config(..., true)). The role itself is created by the
-- runner (it carries a secret); everything else is here.
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sidekick_app') THEN
        RAISE EXCEPTION 'role sidekick_app must exist before migrations';
    END IF;
END $$;

GRANT USAGE ON SCHEMA public TO sidekick_app;
GRANT EXECUTE ON FUNCTION app_uid() TO sidekick_app;

GRANT SELECT, INSERT ON users TO sidekick_app;
GRANT UPDATE (password_hash) ON users TO sidekick_app;
GRANT SELECT, INSERT, DELETE ON sessions TO sidekick_app;
GRANT SELECT, INSERT, UPDATE ON password_resets TO sidekick_app;
GRANT SELECT, INSERT ON businesses, business_members, entitlements,
                        products, product_versions, variants TO sidekick_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON product_drafts TO sidekick_app;

ALTER TABLE businesses        ENABLE ROW LEVEL SECURITY;
ALTER TABLE business_members  ENABLE ROW LEVEL SECURITY;
ALTER TABLE entitlements      ENABLE ROW LEVEL SECURITY;
ALTER TABLE products          ENABLE ROW LEVEL SECURITY;
ALTER TABLE product_versions  ENABLE ROW LEVEL SECURITY;
ALTER TABLE variants          ENABLE ROW LEVEL SECURITY;
ALTER TABLE product_drafts    ENABLE ROW LEVEL SECURITY;
ALTER TABLE businesses        FORCE ROW LEVEL SECURITY;
ALTER TABLE business_members  FORCE ROW LEVEL SECURITY;
ALTER TABLE entitlements      FORCE ROW LEVEL SECURITY;
ALTER TABLE products          FORCE ROW LEVEL SECURITY;
ALTER TABLE product_versions  FORCE ROW LEVEL SECURITY;
ALTER TABLE variants          FORCE ROW LEVEL SECURITY;
ALTER TABLE product_drafts    FORCE ROW LEVEL SECURITY;

CREATE POLICY members_select ON business_members FOR SELECT TO sidekick_app
    USING (user_id = app_uid());
CREATE POLICY members_insert ON business_members FOR INSERT TO sidekick_app
    WITH CHECK (user_id = app_uid()
                AND business_id IN (SELECT id FROM businesses WHERE created_by = app_uid()));

CREATE POLICY businesses_select ON businesses FOR SELECT TO sidekick_app
    USING (created_by = app_uid()
           OR id IN (SELECT business_id FROM business_members WHERE user_id = app_uid()));
CREATE POLICY businesses_insert ON businesses FOR INSERT TO sidekick_app
    WITH CHECK (created_by = app_uid());

CREATE POLICY entitlements_select ON entitlements FOR SELECT TO sidekick_app
    USING (business_id IN (SELECT business_id FROM business_members WHERE user_id = app_uid()));
-- A tenant can only start on Gratis; plan changes are administrative.
CREATE POLICY entitlements_insert ON entitlements FOR INSERT TO sidekick_app
    WITH CHECK (plan = 'gratis'
                AND business_id IN (SELECT id FROM businesses WHERE created_by = app_uid()));

CREATE POLICY products_select ON products FOR SELECT TO sidekick_app
    USING (business_id IN (SELECT business_id FROM business_members WHERE user_id = app_uid()));
CREATE POLICY products_insert ON products FOR INSERT TO sidekick_app
    WITH CHECK (created_by = app_uid()
                AND business_id IN (SELECT business_id FROM business_members WHERE user_id = app_uid()));

CREATE POLICY versions_select ON product_versions FOR SELECT TO sidekick_app
    USING (business_id IN (SELECT business_id FROM business_members WHERE user_id = app_uid()));
CREATE POLICY versions_insert ON product_versions FOR INSERT TO sidekick_app
    WITH CHECK (created_by = app_uid()
                AND business_id IN (SELECT business_id FROM business_members WHERE user_id = app_uid()));

CREATE POLICY variants_select ON variants FOR SELECT TO sidekick_app
    USING (business_id IN (SELECT business_id FROM business_members WHERE user_id = app_uid()));
CREATE POLICY variants_insert ON variants FOR INSERT TO sidekick_app
    WITH CHECK (business_id IN (SELECT business_id FROM business_members WHERE user_id = app_uid()));

CREATE POLICY drafts_all ON product_drafts FOR ALL TO sidekick_app
    USING (user_id = app_uid()
           AND business_id IN (SELECT business_id FROM business_members WHERE user_id = app_uid()))
    WITH CHECK (user_id = app_uid()
           AND business_id IN (SELECT business_id FROM business_members WHERE user_id = app_uid()));
