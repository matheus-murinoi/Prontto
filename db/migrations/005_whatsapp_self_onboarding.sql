-- =============================================================================
-- 005_whatsapp_self_onboarding.sql
-- Suporte completo a autoatendimento multi-tenant de conexão WhatsApp (1-clique):
-- guarda número formatado, WABA ID, token criptografado em repouso (encv1:...)
-- e URL opcional da loja/site do cliente.
-- =============================================================================

ALTER TABLE tenants ADD COLUMN IF NOT EXISTS whatsapp_display_number TEXT DEFAULT '';
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS whatsapp_waba_id TEXT DEFAULT '';
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS whatsapp_access_token_enc TEXT DEFAULT '';
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS store_url TEXT DEFAULT '';

UPDATE tenants
SET whatsapp_display_number = '+1 555-933-7518',
    whatsapp_waba_id = '1479839804346773',
    store_url = 'https://nandalin.com/cabide-livre/',
    updated_at = NOW()
WHERE id = 'ten_cabide_livre';
