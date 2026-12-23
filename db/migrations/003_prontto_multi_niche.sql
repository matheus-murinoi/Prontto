-- =============================================================================
-- 003_prontto_multi_niche.sql
-- Evolução do Prontto para plataforma SaaS Multi-Tenant e Multi-Nicho
-- Mantém 100% de compatibilidade com os dados já existentes no Supabase.
-- =============================================================================

-- 1. Catálogo oficial de nichos suportados pelo Prontto
CREATE TABLE IF NOT EXISTS niche_templates (
    slug TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    category TEXT NOT NULL,
    description_ptbr TEXT NOT NULL,
    customer_term TEXT NOT NULL,
    specialist_term TEXT NOT NULL,
    service_term TEXT NOT NULL,
    requires_clinical_triage BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO niche_templates (
    slug, display_name, category, description_ptbr,
    customer_term, specialist_term, service_term, requires_clinical_triage
) VALUES
('estetica', 'Clínica de Estética & Harmonização', 'saude_beleza', 'Injetáveis, lasers, protocolos faciais/corporais, triagem clínica e sinal Pix.', 'paciente', 'doutora', 'procedimento', TRUE),
('odontologia', 'Clínica Odontológica & Implantes', 'saude_beleza', 'Avaliação, clareamento, lentes, ortodontia e implantes com foco em conforto.', 'paciente', 'doutor(a)', 'tratamento', TRUE),
('saude_clinicas', 'Clínicas Médicas, Psicologia & Fisioterapia', 'saude_beleza', 'Consultas presenciais/telemedicina, preparo de exames e reembolso de convênio.', 'paciente', 'especialista', 'consulta', TRUE),
('beleza_barbearia', 'Salão de Beleza, Barbearia & Spa', 'saude_beleza', 'Cortes, coloração, mechas, barba, manicure e clubes de assinatura.', 'cliente', 'profissional', 'serviço', FALSE),
('imobiliaria', 'Imobiliária & Corretores de Imóveis', 'vendas_alto_ticket', 'Qualificação de leads, entrada/FGTS, agendamento de visitas e propostas.', 'cliente', 'corretor', 'visita', FALSE),
('automotivo', 'Estética Automotiva, Oficinas & Concessionárias', 'servicos_tecnicos', 'Vitrificação, PPF, revisão, controle de boxes/elevadores e orçamento por porte.', 'cliente', 'consultor técnico', 'serviço', FALSE),
('juridico_contabil', 'Escritório de Advocacia & Contabilidade', 'servicos_profissionais', 'Triagem de áreas, reunião diagnóstica e compliance ético OAB/CRC.', 'cliente', 'advogado(a) / contador(a)', 'reunião diagnóstica', FALSE),
('fitness_personal', 'Academias, Studios de Pilates & Personal', 'saude_beleza', 'Aula experimental, controle de aparelhos/turmas e planos recorrentes.', 'aluno(a)', 'instrutor(a)', 'aula / plano', FALSE),
('servicos_gerais', 'Negócio Sob Medida (Qualquer Segmento)', 'universal', 'Template universal Prontto configurável por voz para qualquer negócio.', 'cliente', 'especialista', 'atendimento', FALSE)
ON CONFLICT (slug) DO UPDATE SET
    display_name = EXCLUDED.display_name,
    description_ptbr = EXCLUDED.description_ptbr;

-- 2. Tabela de Clientes SaaS (Tenants) — cada cliente escolhe seu nicho e persona
CREATE TABLE IF NOT EXISTS tenants (
    id TEXT PRIMARY KEY,
    business_name TEXT NOT NULL,
    niche_slug TEXT NOT NULL REFERENCES niche_templates(slug),
    whatsapp_phone_number_id TEXT UNIQUE,
    persona_name TEXT NOT NULL DEFAULT 'Assistente',
    tone_of_voice TEXT NOT NULL DEFAULT 'acolhedor, seguro e natural',
    owner_whitelist_wa_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    elevenlabs_voice_id TEXT DEFAULT '',
    erp_provider TEXT NOT NULL DEFAULT 'noop',
    custom_instructions TEXT NOT NULL DEFAULT '',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Tenant inicial padrão (backfill seguro para o número já conectado)
INSERT INTO tenants (
    id, business_name, niche_slug, whatsapp_phone_number_id, persona_name
) VALUES (
    'ten_default_prontto',
    'Prontto — Clínica Demonstração',
    'estetica',
    '1515382551654189',
    'Bruna'
)
ON CONFLICT (id) DO NOTHING;

-- 3. Flexibilizar constraints de categoria e tipo de recurso para suportar todos os 9 nichos
ALTER TABLE procedures DROP CONSTRAINT IF EXISTS procedures_category_check;
ALTER TABLE rooms DROP CONSTRAINT IF EXISTS rooms_room_type_check;

-- 4. Adicionar coluna `tenant_id` em todas as tabelas operacionais (multi-tenancy limpo)
ALTER TABLE procedures ADD COLUMN IF NOT EXISTS tenant_id TEXT REFERENCES tenants(id) DEFAULT 'ten_default_prontto';
ALTER TABLE procedure_packages ADD COLUMN IF NOT EXISTS tenant_id TEXT REFERENCES tenants(id) DEFAULT 'ten_default_prontto';
ALTER TABLE professionals ADD COLUMN IF NOT EXISTS tenant_id TEXT REFERENCES tenants(id) DEFAULT 'ten_default_prontto';
ALTER TABLE devices ADD COLUMN IF NOT EXISTS tenant_id TEXT REFERENCES tenants(id) DEFAULT 'ten_default_prontto';
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS tenant_id TEXT REFERENCES tenants(id) DEFAULT 'ten_default_prontto';
ALTER TABLE patients ADD COLUMN IF NOT EXISTS tenant_id TEXT REFERENCES tenants(id) DEFAULT 'ten_default_prontto';
ALTER TABLE appointments ADD COLUMN IF NOT EXISTS tenant_id TEXT REFERENCES tenants(id) DEFAULT 'ten_default_prontto';
ALTER TABLE quotes ADD COLUMN IF NOT EXISTS tenant_id TEXT REFERENCES tenants(id) DEFAULT 'ten_default_prontto';
ALTER TABLE waitlist ADD COLUMN IF NOT EXISTS tenant_id TEXT REFERENCES tenants(id) DEFAULT 'ten_default_prontto';
ALTER TABLE clinic_knowledge_chunks ADD COLUMN IF NOT EXISTS tenant_id TEXT REFERENCES tenants(id) DEFAULT 'ten_default_prontto';
ALTER TABLE owner_voice_updates ADD COLUMN IF NOT EXISTS tenant_id TEXT REFERENCES tenants(id) DEFAULT 'ten_default_prontto';
ALTER TABLE conversion_audits ADD COLUMN IF NOT EXISTS tenant_id TEXT REFERENCES tenants(id) DEFAULT 'ten_default_prontto';

CREATE INDEX IF NOT EXISTS idx_tenants_phone_id ON tenants (whatsapp_phone_number_id);
CREATE INDEX IF NOT EXISTS idx_procedures_tenant ON procedures (tenant_id) WHERE is_active = TRUE;
CREATE INDEX IF NOT EXISTS idx_appointments_tenant ON appointments (tenant_id, exec_starts_at);
