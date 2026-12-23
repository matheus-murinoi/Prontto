-- =============================================================================
-- 004_cabide_livre_ecommerce.sql
-- Registra o nicho oficial de Moda Circular / Brechó (`cabide_livre`)
-- e vincula o número WhatsApp +1 555-933-7518 (Phone Number ID 1579252921932760)
-- ao tenant dedicado do Cabide Livre · Nanda Lin.
-- =============================================================================

INSERT INTO niche_templates (
    slug, display_name, category, description_ptbr,
    customer_term, specialist_term, service_term, requires_clinical_triage
) VALUES (
    'cabide_livre',
    'Cabide Livre · Brechó & Moda Circular',
    'ecommerce_moda',
    'Atendimento humanizado para moda circular, curadoria de peças únicas, busca ao vivo no catálogo, cálculo real de frete por CEP e fechamento de vendas.',
    'cliente',
    'Nanda',
    'peça',
    FALSE
)
ON CONFLICT (slug) DO UPDATE SET
    display_name = EXCLUDED.display_name,
    description_ptbr = EXCLUDED.description_ptbr;

INSERT INTO tenants (
    id, business_name, niche_slug, whatsapp_phone_number_id,
    persona_name, tone_of_voice, elevenlabs_voice_id, custom_instructions, is_active
) VALUES (
    'ten_cabide_livre',
    'Cabide Livre',
    'cabide_livre',
    '1579252921932760',
    'Bruna',
    'caloroso, estiloso, acolhedor e consultivo de amiga com bom gosto',
    'AKXBn24T1f9tvTDnWzWT',
    'Loja online Cabide Livre da Nanda Lin (https://nandalin.com/cabide-livre/) em São Lourenço - MG. Cada peça é única. Sempre consulte catálogo e frete reais pelas tools antes de informar preço, disponibilidade ou envio.',
    TRUE
)
ON CONFLICT (id) DO UPDATE SET
    business_name = EXCLUDED.business_name,
    niche_slug = EXCLUDED.niche_slug,
    whatsapp_phone_number_id = EXCLUDED.whatsapp_phone_number_id,
    persona_name = EXCLUDED.persona_name,
    elevenlabs_voice_id = EXCLUDED.elevenlabs_voice_id,
    custom_instructions = EXCLUDED.custom_instructions,
    is_active = TRUE,
    updated_at = NOW();
