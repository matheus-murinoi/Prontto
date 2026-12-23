# Guia de Deploy em Nuvem — Opção 1 (Fly.io `iad` + Supabase `us-east-1` + LiveKit Cloud Edge SP)

> **Nota sobre regiões (Fly.io):** O Fly.io consolidou seus data centers em 6 regiões globais (`iad`, `sjc`, `lhr`, `fra`, `sin`, `nrt`). A melhor região para o Brasil no Fly.io é **`iad` (Ashburn, Virginia — US-East)** — que traz um benefício direto para Voice AI: **colocaliza o gateway, os workers, o Redis e o Postgres a < 10 ms de Deepgram, Groq, ElevenLabs, Cartesia e Anthropic**, enquanto o **LiveKit Cloud Edge** capta o áudio da paciente em São Paulo (~20 ms).
> *(Importante: no Supabase, escolha **`us-east-1`** para evitar o efeito Split-Stack entre app e banco! Se precisar de residência física de dados no Brasil para LGPD estrita, use GCP `southamerica-east1` ou AWS `sa-east-1`.)*

---

## 1. Banco de Dados: Supabase (`us-east-1` — colocalizado com Fly `iad`)

1. Crie um projeto no **Supabase** na região **East US (North Virginia) — `us-east-1`** (mesmo corredor de rede do Fly.io `iad` para queries `< 10 ms`).
2. Em **Storage**, crie um bucket **privado** chamado `clinic-assets` (para PDFs de orçamento e gravações sob política de retenção LGPD).
3. Rode as migrações usando a **Direct Connection (porta 5432)**:
   ```bash
   export SUPABASE_DIRECT_DATABASE_URL='postgresql://postgres:<SENHA>@db.<REF>.supabase.co:5432/postgres?sslmode=require'
   SEED_CLINIC=true bash scripts/run_migrations.sh
   ```
4. No app em produção (`DATABASE_URL` no Fly.io), use a **Transaction Pooler URL (porta `6543`)**:
   * *Nota de engenharia:* o nosso `pg_advisory_xact_lock` foi projetado com escopo de **transação** (`xact`), portanto funciona perfeitamente com o Transaction Pooler do Supabase sem esgotar conexões.

---

## 2. Redis em São Paulo (Working Memory, Debouncer, Call Locks e Soft-Hold)

Crie um banco **Upstash Redis** diretamente pela CLI do Fly.io na região `gru` (São Paulo):

```bash
flyctl redis create --name estetica-redis --region gru --no-replicas
```

Copie a URL `rediss://...` gerada para a variável `REDIS_URL`.

---

## 3. WebRTC / Chamadas WhatsApp: LiveKit Cloud

1. Crie um projeto no **LiveKit Cloud** (o edge global roteia automaticamente o áudio das pacientes brasileiras pelo PoP da América do Sul/São Paulo com TURN gerenciado).
2. Copie `LIVEKIT_URL`, `LIVEKIT_API_KEY` e `LIVEKIT_API_SECRET`.
3. Habilite a **WhatsApp Business Calling API** na sua WABA oficial da Meta e conecte o LiveKit Connector (ou bridge WebRTC do `whatsapp_gateway`).

---

## 4. Provisionar o App Multi-Process no Fly.io (`gru` — São Paulo)

1. Crie o app (sem fazer deploy ainda):
   ```bash
   flyctl apps create estetica-voice-agent
   ```
   *(Se o nome já estiver em uso no Fly.io, troque `app = "..."` no `fly.toml` pelo nome escolhido.)*
2. Configure todos os secrets:
   ```bash
   cp scripts/set_fly_secrets.sh.example scripts/set_fly_secrets.sh
   # preencha suas chaves reais em scripts/set_fly_secrets.sh
   bash scripts/set_fly_secrets.sh
   ```
3. Faça o primeiro deploy remoto (a imagem é construída nos builders da nuvem da Fly):
   ```bash
   flyctl deploy --remote-only
   ```
4. Garanta **1 máquina quente em São Paulo** para cada grupo de processo (zero *cold start*):
   ```bash
   flyctl scale count gateway=1 voice_worker=1 reasoner_worker=1 workflow_worker=1 --region gru
   ```
5. Valide o healthcheck público HTTPS:
   ```bash
   curl https://estetica-voice-agent.fly.dev/health
   # Esperado: {"status":"ok","service":"whatsapp-gateway"}
   ```

---

## 5. Configurar Webhooks na Meta (WhatsApp Cloud API) e Pix (Asaas)

* **Meta Developers → WhatsApp → Configuration → Webhook:**
  * Callback URL: `https://<SEU_APP>.fly.dev/webhook/whatsapp`
  * Verify Token: mesmo valor de `WHATSAPP_WEBHOOK_VERIFY_TOKEN`
  * Campos assinados: `messages`, `calls`
* **Asaas / Gateway Pix → Webhooks:**
  * URL: `https://<SEU_APP>.fly.dev/webhooks/pix`
  * Token: mesmo valor de `ASAAS_WEBHOOK_TOKEN`

---

## 6. Deploy Contínuo via GitHub Actions

O workflow `.github/workflows/ci-cd-fly.yml` já está pronto:
1. Gere um token de deploy no Fly.io:
   ```bash
   flyctl tokens create deploy -x 999999h
   ```
2. No GitHub do repositório, vá em **Settings → Secrets and variables → Actions** e adicione `FLY_API_TOKEN`.
3. A partir daí, todo `git push origin main` executa os testes automatizados (`unittest`) e, só se **100% passarem**, faz *rolling deploy* sem downtime em São Paulo (`gru`).
