# Prontto — Plataforma Multi-Nicho de Atendimento Humanizado (Voz & WhatsApp)

**Prontto** é uma plataforma SaaS multi-tenant com arquitetura **Dual-Brain (Talker-Reasoner) + Núcleo Determinístico** projetada para atendimento omnimodal no **WhatsApp Business Cloud API** (Ligação VoIP em tempo real + Áudios PTT `voice: true` + Texto com Debounce + Fotos + Modo Gestor por voz).

O cliente escolhe seu **nicho de atendimento** no onboarding (10 nichos prontos + modo sob medida) e o Prontto adapta automaticamente persona, vocabulário, pontes conversacionais de latência, playbooks de quebra de objeções, catálogo inicial e guardrails regulatórios (CFM, OAB, CRECI, financeiro):

- `cabide_livre` — Cabide Livre · Brechó & Moda Circular (catálogo ao vivo + cálculo real de frete por CEP)
- `estetica` — Clínicas de Estética & Harmonização
- `odontologia` — Clínicas Odontológicas & Implantes
- `saude_clinicas` — Clínicas Médicas, Psicologia & Fisioterapia
- `beleza_barbearia` — Salões de Beleza, Barbearias & Spas
- `imobiliaria` — Imobiliárias & Corretores de Imóveis
- `automotivo` — Estética Automotiva, Oficinas & Concessionárias
- `juridico_contabil` — Escritórios de Advocacia & Contabilidade
- `fitness_personal` — Academias, Studios de Pilates & Personal
- `servicos_gerais` — Negócio Sob Medida (Qualquer Segmento)

## Endpoints de Onboarding Multi-Nicho & WhatsApp 1-Clique

- `GET /api/v1/niches` — lista todos os nichos prontos do Prontto
- `GET /api/v1/whatsapp/onboarding-config` — configuração pública do fluxo Meta Embedded Signup 1-Clique
- `POST /api/v1/whatsapp/connect-embedded` — conecta número novo via popup oficial da Meta (OAuth + webhook + registro automático)
- `POST /api/v1/whatsapp/connect-number` — conecta e ativa automaticamente digitando apenas o número do WhatsApp
- `POST /api/v1/whatsapp/tenants/{tenant_id}/disconnect` — desconecta número (para respostas imediatamente, cancela webhook na Meta com proteção para WABA compartilhada e oferece desregistro opcional da Cloud API)
- `GET /api/v1/whatsapp/tenants/{tenant_id}/health` — diagnóstico ao vivo de saúde de envio na Meta
- `POST /api/v1/tenants/onboarding` — cadastra um cliente escolhendo `niche_slug`, `business_name`, `whatsapp_phone_number_id`, `persona_name` e `tone_of_voice`
- `PATCH /api/v1/tenants/{tenant_id}/niche` — troca o nicho do atendente ao vivo
- `GET /api/v1/tenants` — lista tenants ativos
- `GET /privacidade` — política de privacidade LGPD

## Documentação Completa
Veja [PROJETO_COMPLETO.md](PROJETO_COMPLETO.md) para o dossiê técnico completo da arquitetura, banco de dados e infraestrutura em produção.

## Estrutura do Projeto

```text
estetica-voice-agent/
├── apps/
│   ├── whatsapp_gateway/     # FastAPI: Webhooks Meta (messages, calls SDP, Pix), Debouncer, Modo Gestor
│   ├── voice_worker/         # LiveKit Agents: Krisp VIVA + Deepgram Flux + Talker + ElevenLabs/Cartesia + Guardrail
│   ├── reasoner_worker/      # Sidecar System 2: perfil comportamental, emoção, FSM negociação (zero bloqueio)
│   └── workflow_worker/      # Workflows assíncronos: Soft-Hold, lista de espera, D-1, retorno 15d, LLM Judge
├── packages/
│   ├── domain_clinic/        # 100% DETERMINÍSTICO (zero LLM em preço, agenda e segurança clínica)
│   ├── memory/               # Working Memory (Redis + fallback local), Debouncer adaptativo, Grafo Bi-Temporal
│   ├── owner_voice_admin/    # Biometria vocal (ECAPA-TDNN) + extração de diff + confirmação read-back
│   └── integrations/         # WhatsApp Cloud API (Calling SDP + PTT voice:true), Pix (Asaas/Pagar.me), ERP Sync
├── db/migrations/            # PostgreSQL 16 + pgvector schema + seed de clínica estética
├── evals/synthetic_patients/ # Bateria adversarial de testes (objeção de preço, medo, contraindicação, prompt injection)
└── tests/                    # Suíte automatizada de testes unitários e de integração
```

## Como Rodar os Testes Agora (Zero Dependências Externas)

```bash
python3 -m unittest discover -s tests -v
```

## Deploy em Nuvem (Opção 1: Fly.io `gru` + Supabase `sa-east-1` + LiveKit Cloud)

Toda a configuração de produção em São Paulo (multi-process `fly.toml`, CI/CD GitHub Actions e scripts de migração Supabase) está pronta em [deploy/DEPLOY_GUIDE.md](deploy/DEPLOY_GUIDE.md).

## Como Subir a Infraestrutura Local (Docker)

```bash
cp .env.example .env
docker compose up -d
```

## Garantias Arquiteturais Implementadas

1. **Zero alucinação financeira (`pricing_engine.py`):** toda oferta passa por FSM determinística com piso inviolável (`max_pix_discount_bps`) e validador pré-TTS/pré-envio (`validate_outbound_financial_text`) executando em `< 3 ms`.
2. **Zero double-booking multi-recurso (`scheduling_engine.py`):** cruza profissional + aparelho compartilhado/alugado ("Laser Day") + sala + tempo de anestésico desacoplado + buffer de limpeza + Soft-Hold + PostgreSQL Advisory Lock.
3. **Segurança clínica (`clinical_screening.py`):** bloqueia procedimentos com contraindicação (gestação, Roacutan, pele bronzeada, janela de evento < 15 dias) e impede diagnóstico médico por foto.
4. **Humanização no WhatsApp (`working_memory.py` + `ptbr_normalizer.py`):** Debouncer adaptativo para mensagens picadas, normalização falada `pt-BR` (moeda, horas, datas, siglas) e espelhamento de áudio PTT (`voice: true`).
5. **Aprendizado seguro por voz da gestora (`owner_voice_admin/`):** Whitelist + biometria vocal >= 0.82 + diff auditável + confirmação explícita antes de ativar.
