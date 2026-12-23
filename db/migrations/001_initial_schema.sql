-- =============================================================================
-- 001_initial_schema.sql
-- Clínica Estética Omnimodal (WhatsApp Calling + PTT + Chat)
-- PostgreSQL 16 + pgvector
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS "pgcrypto";
CREATE EXTENSION IF NOT EXISTS "vector";

-- 1. Catálogo de Procedimentos e Regras Clínicas / Financeiras
CREATE TABLE IF NOT EXISTS procedures (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    slug TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN ('injetavel', 'laser', 'corporal', 'facial', 'avaliacao')),
    -- Tempos desacoplados: pomada anestésica não trava a agenda da profissional
    anesthetic_prep_min INT NOT NULL DEFAULT 0 CHECK (anesthetic_prep_min >= 0),
    active_exec_min INT NOT NULL CHECK (active_exec_min > 0),
    cleanup_buffer_min INT NOT NULL DEFAULT 10 CHECK (cleanup_buffer_min >= 0),
    -- Recursos necessários
    required_device_type TEXT,
    required_room_type TEXT NOT NULL,
    requires_prior_eval BOOLEAN NOT NULL DEFAULT FALSE,
    -- Retorno clínico e segurança pré-evento
    followup_days_min INT,
    followup_days_max INT,
    min_days_before_event INT NOT NULL DEFAULT 0,
    contraindications JSONB NOT NULL DEFAULT '[]'::jsonb,
    pre_care_instructions JSONB NOT NULL DEFAULT '[]'::jsonb,
    -- Regras financeiras determinísticas (nunca calculadas pelo LLM)
    base_price_cents INT NOT NULL CHECK (base_price_cents >= 0),
    deposit_cents INT NOT NULL DEFAULT 0 CHECK (deposit_cents >= 0),
    max_installments INT NOT NULL DEFAULT 6 CHECK (max_installments >= 1),
    max_pix_discount_bps INT NOT NULL DEFAULT 500 CHECK (max_pix_discount_bps BETWEEN 0 AND 5000),
    bonus_options JSONB NOT NULL DEFAULT '[]'::jsonb,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    effective_from TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    version INT NOT NULL DEFAULT 1,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Protocolos e Pacotes Combinados
CREATE TABLE IF NOT EXISTS procedure_packages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    slug TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    items JSONB NOT NULL, -- [{"procedure_slug":"laser-lavieen","sessions":3,"interval_days":30}]
    package_price_cents INT NOT NULL CHECK (package_price_cents > 0),
    max_pix_discount_bps INT NOT NULL DEFAULT 500,
    max_installments INT NOT NULL DEFAULT 10,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 3. Profissionais e Habilitações
CREATE TABLE IF NOT EXISTS professionals (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    title TEXT NOT NULL,               -- ex: 'Dra. Ana Paula (CRM-SP 123456)'
    council_register TEXT,
    specialties TEXT[] NOT NULL DEFAULT '{}',
    working_hours JSONB NOT NULL,      -- {"mon":[["09:00","18:00"]], ...}
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS professional_procedures (
    professional_id UUID NOT NULL REFERENCES professionals(id) ON DELETE CASCADE,
    procedure_id UUID NOT NULL REFERENCES procedures(id) ON DELETE CASCADE,
    custom_exec_min INT,
    PRIMARY KEY (professional_id, procedure_id)
);

-- 4. Aparelhos (suporta máquina própria e alugada por dia — "Laser Day")
CREATE TABLE IF NOT EXISTS devices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    device_type TEXT NOT NULL,
    ownership TEXT NOT NULL CHECK (ownership IN ('OWNED', 'RENTED_DAY')),
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS device_availability_windows (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    device_id UUID NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    starts_at TIMESTAMPTZ NOT NULL,
    ends_at TIMESTAMPTZ NOT NULL,
    CHECK (ends_at > starts_at)
);
CREATE INDEX IF NOT EXISTS idx_device_windows_range
    ON device_availability_windows (device_id, starts_at, ends_at);

-- 5. Salas
CREATE TABLE IF NOT EXISTS rooms (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    room_type TEXT NOT NULL CHECK (room_type IN ('injetaveis', 'laser', 'corporal', 'avaliacao', 'preparo')),
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

-- 6. Pacientes + Perfil Comportamental & Clínico
CREATE TABLE IF NOT EXISTS patients (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    wa_id TEXT UNIQUE NOT NULL,
    full_name TEXT,
    cpf_encrypted TEXT,
    birth_date DATE,
    buyer_profile TEXT DEFAULT 'indefinido',
    known_fears JSONB NOT NULL DEFAULT '[]'::jsonb,
    preferred_times JSONB NOT NULL DEFAULT '{}'::jsonb,
    clinical_flags JSONB NOT NULL DEFAULT '{}'::jsonb,
    upcoming_life_events JSONB NOT NULL DEFAULT '[]'::jsonb,
    no_show_count INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 7. Agendamentos (Multi-Recurso + Soft-Hold + Sinal Pix)
CREATE TABLE IF NOT EXISTS appointments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    patient_id UUID NOT NULL REFERENCES patients(id),
    procedure_id UUID NOT NULL REFERENCES procedures(id),
    professional_id UUID NOT NULL REFERENCES professionals(id),
    room_id UUID NOT NULL REFERENCES rooms(id),
    device_id UUID REFERENCES devices(id),
    patient_arrival_at TIMESTAMPTZ NOT NULL,
    exec_starts_at TIMESTAMPTZ NOT NULL,
    exec_ends_at TIMESTAMPTZ NOT NULL,
    room_free_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('SOFT_HOLD', 'AWAITING_DEPOSIT', 'CONFIRMED', 'COMPLETED', 'CANCELLED', 'NO_SHOW')
    ),
    soft_hold_expires_at TIMESTAMPTZ,
    deposit_payment_id TEXT,
    parent_appointment_id UUID REFERENCES appointments(id),
    external_erp_id TEXT,
    cancellation_reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (exec_starts_at >= patient_arrival_at),
    CHECK (exec_ends_at > exec_starts_at),
    CHECK (room_free_at >= exec_ends_at)
);

CREATE INDEX IF NOT EXISTS idx_appointments_prof_time
    ON appointments (professional_id, exec_starts_at, exec_ends_at)
    WHERE status IN ('SOFT_HOLD', 'AWAITING_DEPOSIT', 'CONFIRMED');

CREATE INDEX IF NOT EXISTS idx_appointments_device_time
    ON appointments (device_id, exec_starts_at, exec_ends_at)
    WHERE device_id IS NOT NULL AND status IN ('SOFT_HOLD', 'AWAITING_DEPOSIT', 'CONFIRMED');

CREATE INDEX IF NOT EXISTS idx_appointments_room_time
    ON appointments (room_id, exec_starts_at, room_free_at)
    WHERE status IN ('SOFT_HOLD', 'AWAITING_DEPOSIT', 'CONFIRMED');

-- 8. Orçamentos Assinados & Trilha de Negociação
CREATE TABLE IF NOT EXISTS quotes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    patient_id UUID NOT NULL REFERENCES patients(id),
    conversation_id TEXT NOT NULL,
    items JSONB NOT NULL,
    negotiation_level_reached INT NOT NULL DEFAULT 0 CHECK (negotiation_level_reached BETWEEN 0 AND 3),
    authorized_offers JSONB NOT NULL,
    pdf_url TEXT,
    status TEXT NOT NULL DEFAULT 'SENT' CHECK (status IN ('SENT', 'ACCEPTED', 'EXPIRED', 'LOST')),
    lost_reason TEXT,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 9. Lista de Espera Automática
CREATE TABLE IF NOT EXISTS waitlist (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    patient_id UUID NOT NULL REFERENCES patients(id),
    procedure_id UUID NOT NULL REFERENCES procedures(id),
    preferred_professional_id UUID REFERENCES professionals(id),
    preferred_window JSONB NOT NULL DEFAULT '{}'::jsonb,
    status TEXT NOT NULL DEFAULT 'WAITING' CHECK (status IN ('WAITING', 'OFFERED', 'BOOKED', 'EXPIRED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 10. Conhecimento Semântico Bi-Temporal (RAG com Expiração de Fatos Antigos)
CREATE TABLE IF NOT EXISTS clinic_knowledge_chunks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    topic TEXT NOT NULL,
    content TEXT NOT NULL,
    embedding vector(1536),
    valid_from TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    valid_until TIMESTAMPTZ,           -- preenchido quando o Modo Gestor substitui a regra
    source_update_id UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 11. Auditoria do Modo Gestor por Comando de Voz
CREATE TABLE IF NOT EXISTS owner_voice_updates (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_wa_id TEXT NOT NULL,
    voice_biometry_score DOUBLE PRECISION NOT NULL,
    raw_transcript TEXT NOT NULL,
    extracted_diff JSONB NOT NULL,
    summary_ptbr TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('PENDING_CONFIRMATION', 'APPLIED', 'REJECTED', 'ROLLED_BACK')),
    applied_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 12. Avaliações Pós-Chamada (Loop de Evolução Comercial)
CREATE TABLE IF NOT EXISTS conversion_audits (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id TEXT NOT NULL,
    patient_id UUID REFERENCES patients(id),
    outcome TEXT NOT NULL CHECK (outcome IN ('BOOKED', 'QUOTE_SENT', 'LOST', 'HANDOFF_HUMAN')),
    detected_objections JSONB NOT NULL DEFAULT '[]'::jsonb,
    winning_arguments JSONB NOT NULL DEFAULT '[]'::jsonb,
    trust_score DOUBLE PRECISION,
    judge_notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
