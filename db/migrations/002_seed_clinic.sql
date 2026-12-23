-- =============================================================================
-- 002_seed_clinic.sql
-- Dados iniciais realistas para Clínica Estética (pt-BR)
-- =============================================================================

INSERT INTO procedures (
    slug, name, category,
    anesthetic_prep_min, active_exec_min, cleanup_buffer_min,
    required_device_type, required_room_type, requires_prior_eval,
    followup_days_min, followup_days_max, min_days_before_event,
    contraindications, pre_care_instructions,
    base_price_cents, deposit_cents, max_installments, max_pix_discount_bps, bonus_options
) VALUES
(
    'avaliacao-estrategica', 'Avaliação Facial Estratégica 3D', 'avaliacao',
    0, 30, 5,
    NULL, 'avaliacao', FALSE,
    NULL, NULL, 0,
    '[]'::jsonb,
    '["Vir preferencialmente sem maquiagem pesada"]'::jsonb,
    25000, 10000, 2, 0,
    '[{"id":"credito_procedimento","label":"Valor 100% revertido em crédito no procedimento fechado em até 15 dias","cost_tier":1}]'::jsonb
),
(
    'toxina-botulinica', 'Toxina Botulínica (Terço Superior Completo)', 'injetavel',
    20, 25, 10,
    NULL, 'injetaveis', FALSE,
    15, 21, 14,
    '["gestante","lactante","doenca_neuromuscular","alergia_albumina"]'::jsonb,
    '["Evitar anti-inflamatórios 48h antes","Não praticar atividade física intensa nas 24h após"]'::jsonb,
    165000, 15000, 6, 500,
    '[{"id":"retorno_incluso","label":"Retorno de revisão e retoque em 15 dias já incluso","cost_tier":1}]'::jsonb
),
(
    'preenchimento-labial', 'Preenchimento Labial com Ácido Hialurônico (1 ml)', 'injetavel',
    30, 35, 10,
    NULL, 'injetaveis', FALSE,
    15, 30, 15,
    '["gestante","lactante","herpes_ativo","alergia_lidocaina"]'::jsonb,
    '["Avisar se tem histórico de herpes labial para profilaxia","Evitar álcool 24h antes"]'::jsonb,
    195000, 20000, 6, 500,
    '[{"id":"balm_pos","label":"Balm cicatrizante pós-procedimento de cortesia","cost_tier":1}]'::jsonb
),
(
    'laser-lavieen', 'Laser Lavieen (Efeito BB Glow)', 'laser',
    30, 25, 10,
    'LAVIEEN', 'laser', FALSE,
    NULL, NULL, 7,
    '["gestante","roacutan_6m","pele_bronzeada","infeccao_pele_ativa"]'::jsonb,
    '["Suspender ácidos faciais 5 dias antes","Não se expor ao sol intenso 15 dias antes"]'::jsonb,
    90000, 15000, 6, 600,
    '[{"id":"mascara_calmante","label":"Máscara LED calmante imediatamente após a sessão","cost_tier":1}]'::jsonb
),
(
    'ultraformer-fullface', 'Ultraformer MPT Full Face (Lifting Não Cirúrgico)', 'laser',
    30, 50, 10,
    'ULTRAFORMER_MPT', 'laser', FALSE,
    NULL, NULL, 5,
    '["gestante","marcapasso","implante_metalico_facial"]'::jsonb,
    '["Hidratar bem a pele nos dias anteriores","Pode retornar às atividades no mesmo dia"]'::jsonb,
    380000, 30000, 10, 800,
    '[{"id":"drenagem_led","label":"Sessão de LED regenerativo + avaliação facial 3D inclusa","cost_tier":1}]'::jsonb
),
(
    'bioestimulador-colageno', 'Bioestimulador de Colágeno (Sculptra / Radiesse)', 'injetavel',
    30, 40, 10,
    NULL, 'injetaveis', TRUE,
    30, 45, 15,
    '["gestante","lactante","doenca_autoimune_ativa"]'::jsonb,
    '["Evitar AAS e anti-inflamatórios 3 dias antes"]'::jsonb,
    290000, 25000, 10, 600,
    '[{"id":"acompanhamento_30d","label":"Revisão fotográfica 3D em 30 dias inclusa","cost_tier":1}]'::jsonb
)
ON CONFLICT (slug) DO NOTHING;

INSERT INTO procedure_packages (slug, name, items, package_price_cents, max_pix_discount_bps, max_installments)
VALUES (
    'protocolo-lavieen-3x',
    'Protocolo 3 Sessões Laser Lavieen',
    '[{"procedure_slug":"laser-lavieen","sessions":3,"interval_days":30}]'::jsonb,
    240000, 500, 8
)
ON CONFLICT (slug) DO NOTHING;

INSERT INTO rooms (name, room_type) VALUES
('Sala 01 - Injetáveis', 'injetaveis'),
('Sala 02 - Laser & Tecnologias', 'laser'),
('Sala 03 - Avaliação 3D', 'avaliacao'),
('Lounge Anestésico', 'preparo');

INSERT INTO devices (name, device_type, ownership) VALUES
('Lavieen Próprio #01', 'LAVIEEN', 'OWNED'),
('Ultraformer MPT (Dia da Tecnologia)', 'ULTRAFORMER_MPT', 'RENTED_DAY');

INSERT INTO professionals (name, title, council_register, specialties, working_hours) VALUES
(
    'Dra. Ana Paula Mendes',
    'Dra. Ana Paula Mendes — Dermatologista',
    'CRM-SP 184920',
    ARRAY['injetavel', 'laser', 'avaliacao'],
    '{"mon":[["09:00","19:00"]],"tue":[["09:00","19:00"]],"wed":[["09:00","19:00"]],"thu":[["09:00","20:00"]],"fri":[["09:00","18:00"]]}'::jsonb
),
(
    'Dra. Camila Rocha',
    'Dra. Camila Rocha — Biomédica Esteta',
    'CRBM-SP 41209',
    ARRAY['injetavel', 'laser', 'avaliacao'],
    '{"tue":[["10:00","20:00"]],"wed":[["10:00","20:00"]],"thu":[["09:00","19:00"]],"fri":[["09:00","19:00"]],"sat":[["09:00","14:00"]]}'::jsonb
);
