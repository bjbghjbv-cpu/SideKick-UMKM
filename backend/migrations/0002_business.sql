-- Businesses, membership and plan entitlements (PRD F01, F14, section 7).
CREATE TABLE businesses (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name       text NOT NULL CHECK (length(btrim(name)) > 0),
    created_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE business_members (
    business_id uuid NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role        text NOT NULL DEFAULT 'owner' CHECK (role IN ('owner')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (business_id, user_id)
);
CREATE INDEX business_members_user_idx ON business_members (user_id);

-- NULL limit = unlimited. The hackathon tester entitlement is separate from Gratis (3 personas).
CREATE TABLE entitlements (
    business_id      uuid PRIMARY KEY REFERENCES businesses(id) ON DELETE CASCADE,
    plan             text NOT NULL DEFAULT 'gratis'
                     CHECK (plan IN ('gratis', 'pro', 'kemitraan', 'penguji_hackathon')),
    persona_limit    int  NOT NULL,
    product_limit    int,
    chat_daily_limit int,
    updated_at       timestamptz NOT NULL DEFAULT now()
);
