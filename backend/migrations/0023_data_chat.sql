-- V2: "Tanya Data Usaha", chatbot pascarilis. Terpisah dari `conversations`/`messages` (wawancara persona dan Konsultasi Bisnis).
-- Append-only (hanya SELECT/INSERT, RLS + FORCE). Pertanyaan = kind 'pertanyaan'; jawaban (angka dihitung backend, facts + refs
-- snapshot saat dijawab) = 'jawaban' dengan parent_id = pertanyaan; penjelasan AI yang diulang lewat /explain = baris baru
-- 'penjelasan' dengan parent_id = jawaban (tanpa UPDATE). Aditif; 0001-0022 tetap.
CREATE TABLE data_chat_messages (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    seq         bigint GENERATED ALWAYS AS IDENTITY,
    business_id uuid NOT NULL,
    product_id  uuid NOT NULL,
    created_by  uuid NOT NULL REFERENCES users(id),
    role        text NOT NULL CHECK (role IN ('user', 'assistant')),
    kind        text NOT NULL CHECK (kind IN ('pertanyaan', 'jawaban', 'penjelasan')),
    parent_id   uuid REFERENCES data_chat_messages(id),
    content     text NOT NULL,
    period_from date,
    period_to   date,
    facts       jsonb NOT NULL DEFAULT '{}',
    refs        jsonb NOT NULL DEFAULT '[]',
    ai_status   text CHECK (ai_status IN ('ok', 'gagal', 'tidak_perlu')),
    idempotency_key  text,
    idempotency_hash text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (product_id, business_id) REFERENCES products(id, business_id),
    CHECK ((role = 'user') = (kind = 'pertanyaan')),
    CHECK ((kind = 'pertanyaan') = (parent_id IS NULL))
);
CREATE INDEX data_chat_messages_product_idx ON data_chat_messages (product_id, seq);
CREATE UNIQUE INDEX data_chat_messages_idem_key ON data_chat_messages (business_id, idempotency_key) WHERE idempotency_key IS NOT NULL;
-- satu penjelasan per jawaban: dua percobaan ulang bersamaan tidak menyimpan dua kali
CREATE UNIQUE INDEX data_chat_messages_one_explain ON data_chat_messages (parent_id) WHERE kind = 'penjelasan';
ALTER TABLE data_chat_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE data_chat_messages FORCE ROW LEVEL SECURITY;
CREATE POLICY data_chat_messages_select ON data_chat_messages FOR SELECT TO sidekick_app USING (is_member(business_id));
CREATE POLICY data_chat_messages_insert ON data_chat_messages FOR INSERT TO sidekick_app WITH CHECK (is_member(business_id));
GRANT SELECT, INSERT ON data_chat_messages TO sidekick_app;
