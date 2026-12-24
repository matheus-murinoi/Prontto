from __future__ import annotations

import os
from typing import Any, Awaitable, Callable, Dict, List, Optional

try:
    from fastapi import FastAPI, Header, HTTPException, Query, Request
    from fastapi.responses import HTMLResponse, JSONResponse
except ImportError:
    FastAPI = Any  # type: ignore
    HTMLResponse = None  # type: ignore
    JSONResponse = None  # type: ignore
    Header = None  # type: ignore
    HTTPException = Exception  # type: ignore
    Query = None  # type: ignore
    Request = Any  # type: ignore

from apps.whatsapp_gateway.admin_access import check_access
from apps.whatsapp_gateway.privacy import render_privacy_page
from packages.domain_clinic.clinical_screening import ClinicalSafetyScreener
from packages.domain_clinic.pricing_engine import validate_outbound_financial_text
from packages.integrations.payments_pix import PixGatewayClient
from packages.integrations.whatsapp_cloud import (
    WhatsAppCloudClient,
    WhatsAppConfig,
    split_into_natural_bubbles,
    verify_meta_webhook_signature,
)
from packages.memory.redis_store import create_working_memory_store
from packages.memory.working_memory import (
    AdaptiveWhatsAppDebouncer,
    BufferedInboundChunk,
    WorkingMemoryStore,
)
from packages.owner_voice_admin.command_extractor import OwnerVoiceAdminService


class WhatsAppGatewayService:
    """
    Core framework-agnostic router for WhatsApp Business Cloud API events:
    1. Incoming `calls` webhook (SDP Offer -> atomic Redis lock -> LiveKit WebRTC -> pre_accept + accept).
    2. Incoming `messages` webhook (text, audio PTT, image, interactive Modo Gestor buttons).
    3. Incoming Pix deposit confirmation webhook (idempotent status transition to CONFIRMED).
    """

    def __init__(
        self,
        memory: WorkingMemoryStore,
        wa_client: WhatsAppCloudClient,
        pix_client: PixGatewayClient,
        owner_admin: Optional[OwnerVoiceAdminService] = None,
        on_patient_turn_ready: Optional[
            Callable[[str, List[BufferedInboundChunk]], Awaitable[None]]
        ] = None,
        on_bridge_webrtc_call: Optional[Callable[[str, str, str], Awaitable[str]]] = None,
        on_deposit_confirmed: Optional[Callable[[str, str], Awaitable[None]]] = None,
        debounce_short_sec: float = 5.0,
        debounce_normal_sec: float = 3.5,
    ) -> None:
        self.memory = memory
        self.wa_client = wa_client
        self.pix_client = pix_client
        self.owner_admin = owner_admin
        self.on_bridge_webrtc_call = on_bridge_webrtc_call
        self.on_deposit_confirmed = on_deposit_confirmed

        async def _default_flush(wa_id: str, chunks: List[BufferedInboundChunk]) -> None:
            combined = " ".join(c.content for c in chunks if c.content).strip()
            await self.memory.append_turn(wa_id, "user", combined)

        self.debouncer = AdaptiveWhatsAppDebouncer(
            on_flush=on_patient_turn_ready or _default_flush,
            short_msg_delay_sec=debounce_short_sec,
            normal_msg_delay_sec=debounce_normal_sec,
        )

    async def handle_whatsapp_webhook(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Processes Meta Cloud API webhook payload for both `calls` and `messages`."""
        actions_taken: List[Dict[str, Any]] = []

        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})

                # 1. Real-time WhatsApp Calling API (`calls`)
                for call_obj in value.get("calls", []):
                    call_id = call_obj.get("id", "")
                    caller_wa_id = call_obj.get("from", "")
                    sdp_offer = call_obj.get("session", {}).get("sdp", "")

                    locked = await self.memory.acquire_call_lock(call_id, ttl_seconds=60.0)
                    if not locked:
                        actions_taken.append({"type": "call_duplicate_ignored", "call_id": call_id})
                        continue

                    if self.on_bridge_webrtc_call is not None:
                        sdp_answer = await self.on_bridge_webrtc_call(
                            call_id, caller_wa_id, sdp_offer
                        )
                    else:
                        sdp_answer = "v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=livekit-bridge\r\n"

                    pre_accept = self.wa_client.build_call_pre_accept_payload(call_id, sdp_answer)
                    accept = self.wa_client.build_call_accept_payload(call_id)
                    actions_taken.append(
                        {
                            "type": "call_bridged",
                            "call_id": call_id,
                            "caller_wa_id": caller_wa_id,
                            "pre_accept_payload": pre_accept,
                            "accept_payload": accept,
                        }
                    )

                # 2. WhatsApp Messages (text, PTT voice notes, images, interactive buttons)
                phone_number_id = value.get("metadata", {}).get("phone_number_id", "")
                for msg in value.get("messages", []):
                    wa_id = msg.get("from", "")
                    msg_id = msg.get("id", "")
                    msg_type = msg.get("type", "")

                    # Interactive button callback from Modo Gestor confirmation
                    if msg_type == "interactive":
                        btn_id = (
                            msg.get("interactive", {})
                            .get("button_reply", {})
                            .get("id", "")
                        )
                        if btn_id.startswith("owner_confirm:") and self.owner_admin:
                            diff_id = btn_id.split(":", 1)[1]
                            applied = self.owner_admin.commit_update(diff_id)
                            actions_taken.append(
                                {"type": "owner_update_applied", "diff_id": applied.diff_id}
                            )
                            continue
                        if btn_id.startswith("owner_reject:") and self.owner_admin:
                            diff_id = btn_id.split(":", 1)[1]
                            if diff_id in self.owner_admin.pending_diffs:
                                self.owner_admin.pending_diffs[diff_id].status = "REJECTED"
                            actions_taken.append(
                                {"type": "owner_update_rejected", "diff_id": diff_id}
                            )
                            continue

                    if msg_type == "text":
                        chunk = BufferedInboundChunk(
                            wa_id=wa_id,
                            message_id=msg_id,
                            modality="text",
                            content=msg.get("text", {}).get("body", ""),
                            phone_number_id=phone_number_id or None,
                        )
                    elif msg_type == "audio":
                        chunk = BufferedInboundChunk(
                            wa_id=wa_id,
                            message_id=msg_id,
                            modality="audio_ptt",
                            content=msg.get("transcript", "[audio_ptt_pendente_stt]"),
                            media_id=msg.get("audio", {}).get("id"),
                            phone_number_id=phone_number_id or None,
                        )
                    elif msg_type == "image":
                        chunk = BufferedInboundChunk(
                            wa_id=wa_id,
                            message_id=msg_id,
                            modality="image",
                            content=msg.get("image", {}).get("caption", "[foto_enviada_cliente]"),
                            media_id=msg.get("image", {}).get("id"),
                            phone_number_id=phone_number_id or None,
                        )
                    else:
                        continue

                    await self.debouncer.push(chunk)
                    actions_taken.append(
                        {"type": "message_buffered", "wa_id": wa_id, "modality": chunk.modality}
                    )

        return {"status": "ok", "actions": actions_taken}

    async def prepare_safe_outbound_reply(
        self,
        wa_id: str,
        raw_reply_text: str,
        prefer_voice_note: bool = False,
    ) -> Dict[str, Any]:
        """
        Enforces both deterministic financial guardrail AND clinical/CFM guardrail
        before ANY reply is dispatched on WhatsApp (text bubbles or PTT voice note).
        """
        active_quote = await self.memory.get_active_quote(wa_id)
        fin_check = validate_outbound_financial_text(raw_reply_text, active_quote)
        clinical_violations = ClinicalSafetyScreener.validate_photo_or_clinical_reply(
            raw_reply_text
        )

        if not fin_check.passed or clinical_violations:
            return {
                "blocked": True,
                "financial_violations": fin_check.violations,
                "clinical_violations": clinical_violations,
                "fallback_text": (
                    "Deixa eu confirmar certinho essa condição aqui no sistema da clínica pra não te passar nenhuma informação errada, já te respondo em um segundinho."
                ),
            }

        return {
            "blocked": False,
            "modality": "audio_ptt" if prefer_voice_note else "text",
            "bubbles": split_into_natural_bubbles(raw_reply_text),
        }

    async def handle_pix_webhook(
        self, raw_body: bytes, signature: str, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        if not self.pix_client.verify_webhook_signature(raw_body, signature):
            return {"status": "invalid_signature"}
        event = payload.get("event", "")
        payment = payload.get("payment", {})
        if event in {"PAYMENT_RECEIVED", "PAYMENT_CONFIRMED"}:
            appt_id = payment.get("externalReference", "")
            payment_id = payment.get("id", "")
            if self.on_deposit_confirmed and appt_id:
                await self.on_deposit_confirmed(appt_id, payment_id)
            return {"status": "confirmed", "appointment_id": appt_id, "payment_id": payment_id}
        return {"status": "ignored", "event": event}


def create_fastapi_app() -> Any:
    """Factory that constructs the production FastAPI app wired with Supabase, Redis, Orchestrator, LiveKit Bridge & ERP."""
    import logging
    from contextlib import asynccontextmanager
    from datetime import datetime, timedelta

    if Header is None:
        raise ImportError("fastapi is required to create the ASGI app")

    from apps.voice_worker.whatsapp_bridge import WhatsAppLiveKitBridge
    from apps.whatsapp_gateway.orchestrator import PronttoOmnimodalOrchestrator
    from apps.whatsapp_gateway.sales_agent import ProntoSalesOrchestrator
    from packages.ai_providers import (
        DeepgramSTTClient,
        ReasonerLLMClient,
        SpeechSynthesizer,
        TalkerLLMClient,
    )
    from packages.behavioral import AntiRepetitionEngine, CustomerMicroSignalAnalyzer
    from packages.domain_clinic.scheduling_engine import MultiResourceSchedulingEngine
    from packages.integrations.cabide_livre import CabideLivreClient
    from packages.integrations.erp_sync import create_erp_adapter
    from packages.integrations.whatsapp_onboarding import WhatsAppAutoProvisioner
    from packages.memory.patient_graph import BiTemporalKnowledgeStore, PatientDossierStore
    from packages.niches import (
        NICHE_REGISTRY,
        TenantConfig,
        TenantRegistryStore,
        get_niche_profile,
        list_niche_summaries,
    )
    from packages.owner_voice_admin import OwnerVoiceAdminService, VoiceBiometryVerifier
    from packages.persistence.postgres_repo import (
        PostgresClinicRepository,
        create_postgres_pool_kwargs,
    )

    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s [prontto-gateway] %(levelname)s %(message)s",
    )
    logger = logging.getLogger("prontto_gateway")
    verify_token = os.getenv("WHATSAPP_WEBHOOK_VERIFY_TOKEN", "dev-verify-token")
    app_secret = os.getenv("WHATSAPP_APP_SECRET", "")
    database_url = os.getenv("DATABASE_URL", "").strip()
    default_niche = os.getenv("PRONTTO_DEFAULT_NICHE", "cabide_livre").strip().lower()
    default_business = (
        os.getenv("BUSINESS_NAME") or os.getenv("CLINIC_NAME") or "Cabide Livre"
    ).strip()

    default_tenant = TenantConfig(
        tenant_id="ten_default_prontto",
        business_name=default_business,
        niche_slug=default_niche if default_niche in NICHE_REGISTRY else "servicos_gerais",
        whatsapp_phone_number_id=os.getenv("WHATSAPP_PHONE_NUMBER_ID", ""),
        persona_name=os.getenv("PRONTTO_PERSONA_NAME", "Bruna"),
        elevenlabs_voice_id=os.getenv("ELEVENLABS_VOICE_ID", ""),
        erp_provider=os.getenv("ERP_PROVIDER", "noop"),
    )
    tenant_store = TenantRegistryStore(default_tenant=default_tenant)

    memory = create_working_memory_store(os.getenv("REDIS_URL"))
    patients = PatientDossierStore()
    knowledge = BiTemporalKnowledgeStore()
    micro_profiler = CustomerMicroSignalAnalyzer()
    anti_repetition = AntiRepetitionEngine()
    cabide_client = CabideLivreClient()

    wa_client = WhatsAppCloudClient(
        WhatsAppConfig(
            phone_number_id=os.getenv("WHATSAPP_PHONE_NUMBER_ID", ""),
            access_token=os.getenv("WHATSAPP_ACCESS_TOKEN", ""),
            api_version=os.getenv("WHATSAPP_API_VERSION", "v21.0"),
            app_secret=app_secret,
        )
    )
    meta_app_id = os.getenv("META_APP_ID", "4604994273152013").strip()
    meta_embedded_config_id = os.getenv("META_EMBEDDED_SIGNUP_CONFIG_ID", "").strip()
    public_base_url = os.getenv("PRONTTO_PUBLIC_URL", "https://estetica-voice-agent.fly.dev").rstrip("/")
    wa_provisioner = WhatsAppAutoProvisioner(
        meta_app_id=meta_app_id,
        meta_app_secret=app_secret,
        default_access_token=os.getenv("WHATSAPP_ACCESS_TOKEN", ""),
    )

    def _wa_client_for_tenant(active_tenant: Optional[TenantConfig]) -> WhatsAppCloudClient:
        """Builds a tenant-scoped WhatsAppCloudClient so N customers share 1 Prontto gateway cleanly."""
        if active_tenant is None or not active_tenant.whatsapp_phone_number_id:
            return wa_client
        tok = active_tenant.whatsapp_access_token or os.getenv("WHATSAPP_ACCESS_TOKEN", "")
        if (
            active_tenant.whatsapp_phone_number_id == wa_client.config.phone_number_id
            and tok == wa_client.config.access_token
        ):
            return wa_client
        return WhatsAppCloudClient(
            WhatsAppConfig(
                phone_number_id=active_tenant.whatsapp_phone_number_id,
                access_token=tok,
                api_version=os.getenv("WHATSAPP_API_VERSION", "v21.0"),
                app_secret=app_secret,
            )
        )
    pix_client = PixGatewayClient(
        webhook_secret=os.getenv("ASAAS_WEBHOOK_TOKEN", ""),
        provider=os.getenv("PIX_PROVIDER", "asaas"),
        api_key=os.getenv("ASAAS_API_KEY", ""),
        base_url=os.getenv("ASAAS_BASE_URL", "https://sandbox.asaas.com/api/v3"),
    )
    livekit_bridge = WhatsAppLiveKitBridge(
        memory=memory,
        wa_client=wa_client,
        livekit_url=os.getenv("LIVEKIT_URL", ""),
        livekit_api_key=os.getenv("LIVEKIT_API_KEY", ""),
        livekit_api_secret=os.getenv("LIVEKIT_API_SECRET", ""),
        human_supervisor_sip_uri=os.getenv("HUMAN_SUPERVISOR_SIP_URI", ""),
    )
    erp_adapter = create_erp_adapter()

    talker_llm = TalkerLLMClient.from_keys(
        groq_api_key=os.getenv("GROQ_API_KEY", ""),
        cerebras_api_key=os.getenv("CEREBRAS_API_KEY", ""),
        openai_api_key=os.getenv("OPENAI_API_KEY", ""),
        groq_model=os.getenv("TALKER_PRIMARY_MODEL", "openai/gpt-oss-120b"),
    )
    reasoner_llm = ReasonerLLMClient(
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        anthropic_model=os.getenv("REASONER_PRIMARY_MODEL", "claude-sonnet-4-20250514"),
    )
    stt_key = os.getenv("DEEPGRAM_API_KEY", "").strip()
    stt_client = DeepgramSTTClient(api_key=stt_key) if stt_key else None
    tts_client = (
        SpeechSynthesizer(
            elevenlabs_api_key=os.getenv("ELEVENLABS_API_KEY", ""),
            elevenlabs_voice_id=os.getenv("ELEVENLABS_VOICE_ID", ""),
            elevenlabs_model_id=os.getenv("ELEVENLABS_MODEL_ID", "eleven_v4_turbo"),
            cartesia_api_key=os.getenv("CARTESIA_API_KEY", ""),
            cartesia_voice_id=os.getenv("CARTESIA_VOICE_ID", ""),
        )
        if (os.getenv("ELEVENLABS_API_KEY") or os.getenv("CARTESIA_API_KEY"))
        else None
    )

    owner_whitelist = {
        x.strip()
        for x in os.getenv("OWNER_WHITELIST_WA_IDS", "").split(",")
        if x.strip()
    }
    owner_verifier = (
        VoiceBiometryVerifier(
            whitelist_wa_ids=owner_whitelist,
            threshold=float(os.getenv("OWNER_VOICE_BIOMETRY_THRESHOLD", "0.82")),
        )
        if owner_whitelist
        else None
    )

    sales_mode = os.getenv("AGENT_PROFILE", "clinic").strip() == "prontto_sales"

    runtime_refs: Dict[str, Any] = {
        "pool": None,
        "repo": None,
        "orchestrator": None,
    }

    async def _on_patient_turn_ready(
        wa_id: str, chunks: List[BufferedInboundChunk]
    ) -> None:
        orch: Any = runtime_refs.get("orchestrator")
        if orch is None:
            logger.warning("Orquestrador ainda não inicializado para turno de %s.", wa_id)
            return
        if not talker_llm.endpoints:
            logger.warning(
                "Mensagem recebida de %s, mas nenhuma chave LLM Talker (GROQ_API_KEY / CEREBRAS_API_KEY / OPENAI_API_KEY) configurada.",
                wa_id,
            )
            return
        try:
            incoming_phone_id = next((c.phone_number_id for c in chunks if c.phone_number_id), None)
            active_tenant = tenant_store.resolve_for_phone_number_id(
                incoming_phone_id,
                allow_default_fallback=not bool(incoming_phone_id),
            )
            if incoming_phone_id and active_tenant is None:
                logger.info(
                    "Ignorando mensagem recebida para phone_number_id=%s (número desconectado ou não vinculado no Prontto).",
                    incoming_phone_id,
                )
                return

            # Refresh live scheduling window for the active tenant's niche before answering
            repo = runtime_refs.get("repo")
            if not sales_mode:
                active_niche_slug = active_tenant.niche_slug if active_tenant else default_niche
                if repo is not None and active_niche_slug == "estetica":
                    now = datetime.now()
                    sched, procs, pkgs = await repo.load_scheduling_engine(
                        now - timedelta(hours=2), now + timedelta(days=30)
                    )
                else:
                    sched, procs = get_niche_profile(active_niche_slug).build_starter_scheduling_engine()
                    pkgs = {}
                orch.scheduler = sched
                orch.procedures = procs
                orch.packages = pkgs
                orch.pricing.procedures = procs
                orch.pricing.packages = pkgs
                orch.screener.procedures = procs
            if sales_mode:
                res = await orch.handle_flushed_turn(wa_id, chunks)
            else:
                tenant_wa = _wa_client_for_tenant(active_tenant)
                res = await orch.handle_flushed_turn(
                    wa_id, chunks, tenant=active_tenant, wa_client_override=tenant_wa
                )
            logger.info(
                "Turno WhatsApp processado (%s | nicho=%s): %s",
                wa_id,
                res.get("niche", "prontto_sales"),
                res.get("status"),
            )
        except Exception as exc:
            logger.exception("Erro ao processar turno WhatsApp de %s: %s", wa_id, exc)

    async def _on_deposit_confirmed(appointment_id: str, payment_id: str) -> None:
        repo = runtime_refs.get("repo")
        if repo is not None:
            await repo.confirm_deposit_payment(appointment_id, payment_id)
            logger.info("Sinal Pix confirmado no Supabase: appt=%s payment=%s", appointment_id, payment_id)

    async def _bridge_call(call_id: str, caller_wa_id: str, sdp_offer: str) -> str:
        return await livekit_bridge._default_allocate_livekit_room(
            f"wa_call_{caller_wa_id}_{call_id[:8]}", caller_wa_id, sdp_offer
        )

    gateway = WhatsAppGatewayService(
        memory=memory,
        wa_client=wa_client,
        pix_client=pix_client,
        on_patient_turn_ready=_on_patient_turn_ready,
        on_bridge_webrtc_call=_bridge_call,
        on_deposit_confirmed=_on_deposit_confirmed,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if sales_mode:
            runtime_refs["orchestrator"] = ProntoSalesOrchestrator(
                memory=memory,
                wa_client=wa_client,
                talker_llm=talker_llm,
                stt_client=stt_client,
                tts_client=tts_client,
                lead_notify_wa_id=os.getenv("LEAD_NOTIFY_WA_ID", "").strip(),
                bubble_pace_sec=1.1,
            )
            logger.info("Gateway em modo comercial do Prontto.")
            yield
            return

        procedures: Dict[str, Any] = {}
        packages: Dict[str, Any] = {}
        scheduler = MultiResourceSchedulingEngine({}, [], [], [], [])

        if database_url:
            try:
                from psycopg_pool import AsyncConnectionPool

                pool_kwargs = create_postgres_pool_kwargs(database_url)
                pool = AsyncConnectionPool(**pool_kwargs, open=False)
                await pool.open()
                repo = PostgresClinicRepository(pool)
                now = datetime.now()
                scheduler, procedures, packages = await repo.load_scheduling_engine(
                    now - timedelta(hours=2), now + timedelta(days=30)
                )
                runtime_refs["pool"] = pool
                runtime_refs["repo"] = repo
                try:
                    loaded_tenants = await repo.load_active_tenants()
                    if loaded_tenants or await repo.has_any_tenants():
                        tenant_store.replace_with_persisted(loaded_tenants)
                except Exception as t_exc:
                    logger.info("Tabela tenants ainda não migrada (%s); usando tenant padrão.", t_exc)
                logger.info(
                    "Prontto Gateway conectado ao Supabase (%d serviços, %d pacotes, %d tenants ativos).",
                    len(procedures),
                    len(packages),
                    len(tenant_store.list_tenants()),
                )
            except Exception as exc:
                logger.warning("Falha ao carregar catálogo do Supabase no startup: %s", exc)

        owner_admin = OwnerVoiceAdminService(procedures, knowledge)
        gateway.owner_admin = owner_admin
        runtime_refs["orchestrator"] = PronttoOmnimodalOrchestrator(
            memory=memory,
            patients=patients,
            knowledge=knowledge,
            procedures=procedures,
            packages=packages,
            scheduler=scheduler,
            wa_client=wa_client,
            pix_client=pix_client,
            talker_llm=talker_llm,
            reasoner_llm=reasoner_llm,
            stt_client=stt_client,
            tts_client=tts_client,
            owner_verifier=owner_verifier,
            owner_admin=owner_admin,
            bubble_pace_sec=1.1,
            tenant=default_tenant,
            micro_profiler=micro_profiler,
            anti_repetition=anti_repetition,
            cabide_client=cabide_client,
        )
        yield
        if runtime_refs["pool"] is not None:
            await runtime_refs["pool"].close()

    app = FastAPI(
        title="Prontto — Plataforma Multi-Nicho de Atendimento Humanizado (Voz & WhatsApp)",
        version="0.4.0",
        lifespan=lifespan,
    )
    app.state.gateway = gateway
    app.state.livekit_bridge = livekit_bridge
    app.state.erp_adapter = erp_adapter
    app.state.tenant_store = tenant_store

    @app.middleware("http")
    async def require_panel_login(request: Request, call_next: Any) -> Any:
        denied = check_access(request.method, request.scope["path"], request.headers)
        if denied is not None:
            status, detail = denied
            headers = {"Cache-Control": "no-store"}
            if status == 401:
                headers["WWW-Authenticate"] = 'Basic realm="Prontto", charset="UTF-8"'
            return JSONResponse({"detail": detail}, status_code=status, headers=headers)
        return await call_next(request)

    @app.get("/health")
    async def health() -> Dict[str, Any]:
        return {
            "status": "ok",
            "app": "Prontto",
            "service": "whatsapp-gateway",
            "supported_niches": len(NICHE_REGISTRY),
            "active_tenants": len(tenant_store.list_tenants()),
        }

    @app.get("/api/v1/niches")
    async def list_supported_niches() -> Dict[str, Any]:
        """Lista todos os nichos prontos do Prontto para o cliente escolher no onboarding."""
        return {"app": "Prontto", "niches": list_niche_summaries()}

    @app.get("/api/v1/tenants")
    async def list_tenants() -> Dict[str, Any]:
        return {
            "tenants": [
                {
                    "tenant_id": t.tenant_id,
                    "business_name": t.business_name,
                    "niche_slug": t.niche_slug,
                    "whatsapp_phone_number_id": t.whatsapp_phone_number_id,
                    "whatsapp_display_number": t.whatsapp_display_number,
                    "whatsapp_waba_id": t.whatsapp_waba_id,
                    "store_url": t.store_url,
                    "persona_name": t.persona_name,
                    "elevenlabs_voice_id": t.elevenlabs_voice_id,
                    "has_custom_token": bool(t.whatsapp_access_token),
                    "is_active": t.is_active,
                }
                for t in tenant_store.list_tenants()
            ]
        }

    async def _upsert_connected_tenant(
        *,
        business_name: str,
        niche_slug: str,
        persona_name: str,
        elevenlabs_voice_id: str,
        custom_instructions: str,
        store_url: str,
        phone_number_id: str,
        display_phone_number: str,
        waba_id: str,
        access_token: str,
    ) -> TenantConfig:
        existing = next(
            (t for t in tenant_store.list_tenants() if t.whatsapp_phone_number_id == phone_number_id),
            None,
        )
        if existing is None and business_name:
            existing = next(
                (
                    t
                    for t in tenant_store.list_tenants()
                    if not t.whatsapp_phone_number_id
                    and t.business_name.strip().lower() == business_name.strip().lower()
                ),
                None,
            )
        if existing is not None:
            existing.business_name = business_name
            existing.niche_slug = niche_slug
            existing.whatsapp_phone_number_id = phone_number_id
            existing.persona_name = persona_name or existing.persona_name
            if elevenlabs_voice_id:
                existing.elevenlabs_voice_id = elevenlabs_voice_id
            if custom_instructions:
                existing.custom_instructions = custom_instructions
            if display_phone_number:
                existing.whatsapp_display_number = display_phone_number
            if waba_id:
                existing.whatsapp_waba_id = waba_id
            if access_token:
                existing.whatsapp_access_token = access_token
            if store_url:
                existing.store_url = store_url
            tenant = tenant_store.register(existing)
        else:
            tenant = tenant_store.create_tenant(
                business_name=business_name,
                niche_slug=niche_slug,
                whatsapp_phone_number_id=phone_number_id,
                persona_name=persona_name or "Bruna",
                elevenlabs_voice_id=elevenlabs_voice_id,
                custom_instructions=custom_instructions,
            )
            tenant.whatsapp_display_number = display_phone_number
            tenant.whatsapp_waba_id = waba_id
            tenant.whatsapp_access_token = access_token
            tenant.store_url = store_url
            tenant_store.register(tenant)

        repo = runtime_refs.get("repo")
        if repo is not None:
            try:
                await repo.upsert_tenant(tenant)
            except Exception as exc:
                logger.warning("Não foi possível persistir tenant conectado no Supabase: %s", exc)
        return tenant

    @app.get("/api/v1/whatsapp/onboarding-config")
    async def whatsapp_onboarding_config() -> Dict[str, Any]:
        """Public config for the 1-click 'Conectar meu WhatsApp' wizard (never exposes secrets)."""
        return {
            "embedded_signup_ready": bool(meta_app_id and app_secret and meta_embedded_config_id),
            "meta_app_id": meta_app_id,
            "embedded_signup_config_id": meta_embedded_config_id,
            "webhook_url": f"{public_base_url}/webhook/whatsapp",
            "connected_count": sum(1 for t in tenant_store.list_tenants() if t.whatsapp_phone_number_id),
        }

    @app.post("/api/v1/whatsapp/connect-embedded")
    async def connect_whatsapp_embedded(request: Request) -> Dict[str, Any]:
        """1-click Meta Embedded Signup callback: exchanges OAuth code, subscribes webhook, registers & activates tenant."""
        body = await request.json()
        code = str(body.get("code") or "").strip()
        if not code:
            raise HTTPException(status_code=400, detail="Código de autorização da Meta ('code') é obrigatório.")
        niche_slug = str(body.get("niche_slug") or default_niche).strip().lower()
        business_name = str(body.get("business_name") or "Meu Negócio").strip()[:80]
        try:
            niche = get_niche_profile(niche_slug)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        prov = await wa_provisioner.provision_via_embedded_signup(
            code=code,
            waba_id=str(body.get("waba_id") or ""),
            phone_number_id=str(body.get("phone_number_id") or ""),
            pin=str(body.get("pin") or "123456"),
        )
        if not prov.ok:
            return {
                "ok": False,
                "error": prov.error_ptbr,
                "steps": [{"step": s.step, "ok": s.ok, "detail": s.detail} for s in prov.steps],
            }

        tenant = await _upsert_connected_tenant(
            business_name=business_name or prov.verified_name or "Meu Negócio",
            niche_slug=niche.slug,
            persona_name=str(body.get("persona_name") or "Bruna").strip()[:40],
            elevenlabs_voice_id=str(body.get("elevenlabs_voice_id") or "").strip()[:60],
            custom_instructions=str(body.get("custom_instructions") or "").strip()[:800],
            store_url=str(body.get("store_url") or "").strip()[:240],
            phone_number_id=prov.phone_number_id,
            display_phone_number=prov.display_phone_number,
            waba_id=prov.waba_id,
            access_token=prov.access_token,
        )
        return {
            "ok": True,
            "tenant_id": tenant.tenant_id,
            "business_name": tenant.business_name,
            "niche_slug": tenant.niche_slug,
            "niche_display_name": niche.display_name,
            "display_phone_number": tenant.whatsapp_display_number,
            "phone_number_id": tenant.whatsapp_phone_number_id,
            "waba_id": tenant.whatsapp_waba_id,
            "ready_to_reply": bool(prov.health and prov.health.ready_to_reply),
            "warnings": prov.health.warnings_ptbr if prov.health else [],
            "steps": [{"step": s.step, "ok": s.ok, "detail": s.detail} for s in prov.steps],
        }

    @app.post("/api/v1/whatsapp/connect-number")
    async def connect_whatsapp_by_number(request: Request) -> Dict[str, Any]:
        """Zero-difficulty provisioning: user enters their WhatsApp number -> Prontto discovers IDs, subscribes webhook & activates."""
        body = await request.json()
        phone_number = str(body.get("phone_number") or "").strip()
        phone_number_id = str(body.get("phone_number_id") or "").strip()
        if not phone_number and not phone_number_id:
            raise HTTPException(status_code=400, detail="Informe o número do WhatsApp (com DDD).")
        niche_slug = str(body.get("niche_slug") or default_niche).strip().lower()
        business_name = str(body.get("business_name") or "Meu Negócio").strip()[:80]
        try:
            niche = get_niche_profile(niche_slug)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        prov = await wa_provisioner.provision_by_phone_number(
            phone_number=phone_number,
            access_token=str(body.get("access_token") or ""),
            phone_number_id=phone_number_id,
            waba_id=str(body.get("waba_id") or ""),
            pin=str(body.get("pin") or "123456"),
        )
        if not prov.ok:
            return {
                "ok": False,
                "error": prov.error_ptbr,
                "steps": [{"step": s.step, "ok": s.ok, "detail": s.detail} for s in prov.steps],
            }

        tenant = await _upsert_connected_tenant(
            business_name=business_name or prov.verified_name or "Meu Negócio",
            niche_slug=niche.slug,
            persona_name=str(body.get("persona_name") or "Bruna").strip()[:40],
            elevenlabs_voice_id=str(body.get("elevenlabs_voice_id") or "").strip()[:60],
            custom_instructions=str(body.get("custom_instructions") or "").strip()[:800],
            store_url=str(body.get("store_url") or "").strip()[:240],
            phone_number_id=prov.phone_number_id,
            display_phone_number=prov.display_phone_number or phone_number,
            waba_id=prov.waba_id,
            access_token=prov.access_token,
        )
        return {
            "ok": True,
            "tenant_id": tenant.tenant_id,
            "business_name": tenant.business_name,
            "niche_slug": tenant.niche_slug,
            "niche_display_name": niche.display_name,
            "display_phone_number": tenant.whatsapp_display_number,
            "phone_number_id": tenant.whatsapp_phone_number_id,
            "waba_id": tenant.whatsapp_waba_id,
            "ready_to_reply": bool(prov.health and prov.health.ready_to_reply),
            "warnings": prov.health.warnings_ptbr if prov.health else [],
            "steps": [{"step": s.step, "ok": s.ok, "detail": s.detail} for s in prov.steps],
        }

    @app.get("/api/v1/whatsapp/tenants/{tenant_id}/health")
    async def check_tenant_whatsapp_health(tenant_id: str) -> Dict[str, Any]:
        """Checks live Meta delivery health for any connected Prontto tenant."""
        tenant = tenant_store.get_by_id(tenant_id)
        if tenant is None:
            raise HTTPException(status_code=404, detail=f"Tenant não encontrado: {tenant_id}")
        if not tenant.whatsapp_phone_number_id:
            return {
                "ok": False,
                "ready_to_reply": False,
                "warnings": ["Nenhum número do WhatsApp vinculado a este negócio ainda."],
            }
        tok = tenant.whatsapp_access_token or os.getenv("WHATSAPP_ACCESS_TOKEN", "")
        health = await wa_provisioner.inspect_phone_health(tenant.whatsapp_phone_number_id, tok)
        return {
            "ok": True,
            "tenant_id": tenant.tenant_id,
            "display_phone_number": health.display_phone_number or tenant.whatsapp_display_number,
            "verified_name": health.verified_name,
            "phone_status": health.phone_status,
            "name_status": health.name_status,
            "can_send_message": health.can_send_message,
            "ready_to_reply": health.ready_to_reply,
            "warnings": health.warnings_ptbr,
        }

    async def _perform_tenant_disconnect(
        tenant_id: str,
        *,
        unsubscribe_webhook: bool = True,
        deregister_cloud_api: bool = False,
        remove_tenant: bool = False,
    ) -> Dict[str, Any]:
        tenant = tenant_store.get_by_id(tenant_id)
        if tenant is None:
            raise HTTPException(status_code=404, detail=f"Tenant não encontrado: {tenant_id}")

        old_phone_id = tenant.whatsapp_phone_number_id
        old_waba_id = tenant.whatsapp_waba_id
        old_display = tenant.whatsapp_display_number or old_phone_id
        tok = tenant.whatsapp_access_token or os.getenv("WHATSAPP_ACCESS_TOKEN", "")
        business_name = tenant.business_name

        steps_out: List[Dict[str, Any]] = []
        webhook_unsubscribed = False
        cloud_deregistered = False

        if old_phone_id or old_waba_id:
            shared_waba = tenant_store.has_other_active_tenant_on_waba(
                old_waba_id, exclude_tenant_id=tenant_id
            )
            meta_res = await wa_provisioner.disconnect_number(
                phone_number_id=old_phone_id,
                waba_id=old_waba_id,
                access_token=tok,
                unsubscribe_webhook=unsubscribe_webhook,
                deregister_cloud_api=deregister_cloud_api,
                shared_waba_in_use=shared_waba,
            )
            webhook_unsubscribed = meta_res.webhook_unsubscribed
            cloud_deregistered = meta_res.cloud_deregistered
            steps_out.extend({"step": s.step, "ok": s.ok, "detail": s.detail} for s in meta_res.steps)

        tenant_store.disconnect_tenant_whatsapp(tenant_id, remove_tenant=remove_tenant)
        steps_out.append(
            {
                "step": "local_unlink",
                "ok": True,
                "detail": (
                    f"Número {old_display} desconectado do Prontto — a IA parou imediatamente de responder este número."
                    if old_display
                    else f"Cadastro de {business_name} atualizado no Prontto."
                ),
            }
        )

        repo = runtime_refs.get("repo")
        if repo is not None:
            try:
                await repo.disconnect_tenant_whatsapp(tenant_id, deactivate=remove_tenant)
                steps_out.append(
                    {
                        "step": "supabase_sync",
                        "ok": True,
                        "detail": (
                            "Desconexão e remoção salvas permanentemente no banco."
                            if remove_tenant
                            else "Desconexão salva permanentemente no banco (você pode reconectar quando quiser)."
                        ),
                    }
                )
            except Exception as exc:
                logger.warning("Erro ao persistir desconexão no Supabase: %s", exc)
                steps_out.append(
                    {
                        "step": "supabase_sync",
                        "ok": False,
                        "detail": f"Desconectado em memória, mas houve aviso ao salvar no banco: {exc}",
                    }
                )

        return {
            "ok": True,
            "tenant_id": tenant_id,
            "business_name": business_name,
            "disconnected_phone": old_display,
            "disconnected_phone_number_id": old_phone_id,
            "webhook_unsubscribed": webhook_unsubscribed,
            "cloud_deregistered": cloud_deregistered,
            "tenant_removed": remove_tenant,
            "steps": steps_out,
        }

    @app.post("/api/v1/whatsapp/tenants/{tenant_id}/disconnect")
    async def disconnect_tenant_whatsapp_endpoint(tenant_id: str, request: Request) -> Dict[str, Any]:
        """Disconnects a WhatsApp number from Prontto (and optionally unsubscribes webhook / deregisters Cloud API)."""
        try:
            body = await request.json()
            if not isinstance(body, dict):
                body = {}
        except Exception:
            body = {}
        return await _perform_tenant_disconnect(
            tenant_id,
            unsubscribe_webhook=bool(body.get("unsubscribe_webhook", True)),
            deregister_cloud_api=bool(body.get("deregister_cloud_api", False)),
            remove_tenant=bool(body.get("remove_tenant", False)),
        )

    @app.post("/api/v1/whatsapp/disconnect-number")
    async def disconnect_whatsapp_by_number(request: Request) -> Dict[str, Any]:
        """Convenience endpoint to disconnect by phone number or phone_number_id."""
        from packages.integrations.whatsapp_onboarding import phones_match

        body = await request.json()
        phone_number = str(body.get("phone_number") or "").strip()
        phone_number_id = str(body.get("phone_number_id") or "").strip()
        if not phone_number and not phone_number_id:
            raise HTTPException(status_code=400, detail="Informe phone_number ou phone_number_id.")

        target = next(
            (
                t
                for t in tenant_store.list_tenants()
                if (phone_number_id and t.whatsapp_phone_number_id == phone_number_id)
                or (phone_number and t.whatsapp_display_number and phones_match(phone_number, t.whatsapp_display_number))
            ),
            None,
        )
        if target is None:
            raise HTTPException(
                status_code=404,
                detail=f"Nenhum negócio conectado encontrado com o número {phone_number or phone_number_id}.",
            )
        return await _perform_tenant_disconnect(
            target.tenant_id,
            unsubscribe_webhook=bool(body.get("unsubscribe_webhook", True)),
            deregister_cloud_api=bool(body.get("deregister_cloud_api", False)),
            remove_tenant=bool(body.get("remove_tenant", False)),
        )

    @app.post("/api/v1/tenants/onboarding")
    async def onboard_tenant(request: Request) -> Dict[str, Any]:
        """
        Permite cadastrar um novo cliente Prontto escolhendo seu nicho de atendimento.
        Body JSON: {"business_name", "niche_slug", "whatsapp_phone_number_id"?, "persona_name"?,
                    "tone_of_voice"?, "owner_whitelist_wa_ids"?, "elevenlabs_voice_id"?,
                    "erp_provider"?, "custom_instructions"?}
        """
        body = await request.json()
        business_name = str(body.get("business_name", "")).strip()
        niche_slug = str(body.get("niche_slug", "")).strip().lower()
        if not business_name or not niche_slug:
            raise HTTPException(
                status_code=400, detail="Campos obrigatórios: business_name e niche_slug."
            )
        try:
            niche = get_niche_profile(niche_slug)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        tenant = tenant_store.create_tenant(
            business_name=business_name,
            niche_slug=niche.slug,
            whatsapp_phone_number_id=str(body.get("whatsapp_phone_number_id", "")),
            persona_name=str(body.get("persona_name", "Assistente")),
            tone_of_voice=str(body.get("tone_of_voice", "acolhedor, seguro e natural")),
            owner_whitelist_wa_ids=list(body.get("owner_whitelist_wa_ids") or []),
            elevenlabs_voice_id=str(body.get("elevenlabs_voice_id", "")),
            erp_provider=str(body.get("erp_provider", "noop")),
            custom_instructions=str(body.get("custom_instructions", "")),
        )
        repo = runtime_refs.get("repo")
        if repo is not None:
            try:
                await repo.upsert_tenant(tenant)
            except Exception as exc:
                logger.warning("Não foi possível persistir tenant no Supabase: %s", exc)

        return {
            "status": "onboarded",
            "tenant_id": tenant.tenant_id,
            "business_name": tenant.business_name,
            "niche": {
                "slug": niche.slug,
                "display_name": niche.display_name,
                "customer_term": niche.customer_term,
                "specialist_term": niche.specialist_term,
                "service_term": niche.service_term,
            },
            "starter_catalog": [s["name"] for s in niche.default_services_seed],
        }

    @app.patch("/api/v1/tenants/{tenant_id}/niche")
    async def switch_tenant_niche(tenant_id: str, request: Request) -> Dict[str, Any]:
        """Permite ao cliente trocar o nicho, empresa e persona do seu atendente Prontto em 1 chamada."""
        body = await request.json()
        niche_slug = str(body.get("niche_slug", "")).strip().lower()
        custom_instructions = body.get("custom_instructions")
        business_name = body.get("business_name")
        persona_name = body.get("persona_name")
        voice_id = body.get("elevenlabs_voice_id")
        target_id = tenant_id
        if tenant_id == "active_whatsapp":
            active = tenant_store.resolve_for_phone_number_id(
                os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
            )
            target_id = active.tenant_id if active else "ten_default_prontto"
        try:
            updated = tenant_store.update_niche(
                tenant_id=target_id,
                new_niche_slug=niche_slug,
                custom_instructions=str(custom_instructions) if custom_instructions is not None else None,
                business_name=str(business_name) if business_name is not None else None,
                persona_name=str(persona_name) if persona_name is not None else None,
            )
            if voice_id:
                updated.elevenlabs_voice_id = str(voice_id).strip()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        repo = runtime_refs.get("repo")
        if repo is not None:
            try:
                await repo.upsert_tenant(updated)
            except Exception as exc:
                logger.warning("Não foi possível atualizar tenant no Supabase: %s", exc)

        niche = get_niche_profile(updated.niche_slug)
        return {
            "status": "niche_updated",
            "tenant_id": updated.tenant_id,
            "business_name": updated.business_name,
            "persona_name": updated.persona_name,
            "niche_slug": niche.slug,
            "niche_display_name": niche.display_name,
        }

    async def _run_sandbox_turn(
        session_id: str,
        user_text: str,
        niche_slug: str,
        business_name: str,
        persona_name: str,
        custom_instructions: str,
        want_audio: bool,
        voice_id: str = "",
        client_gap_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        import base64
        import time

        from packages.domain_clinic.ptbr_normalizer import normalize_for_ptbr_speech

        t0 = time.perf_counter()
        if not talker_llm.endpoints:
            raise HTTPException(status_code=503, detail="Nenhum provedor LLM configurado.")

        try:
            niche = get_niche_profile(niche_slug)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        conv_id = f"sandbox_{session_id[:32]}"
        repo = runtime_refs.get("repo")
        if repo is not None and niche.slug == "estetica":
            now = datetime.now()
            sched, procs, pkgs = await repo.load_scheduling_engine(
                now - timedelta(hours=2), now + timedelta(days=30)
            )
        else:
            sched, procs = niche.build_starter_scheduling_engine()
            pkgs = {}

        async def _noop_post(_ep: str, _pl: Dict[str, Any]) -> Dict[str, Any]:
            return {"ok": True}

        sandbox_wa = WhatsAppCloudClient(
            WhatsAppConfig("sandbox", "sandbox"), on_post_json=_noop_post
        )
        sandbox_tenant = TenantConfig(
            tenant_id=f"sandbox_{niche.slug}",
            business_name=(business_name or "Prontto").strip()[:80],
            niche_slug=niche.slug,
            persona_name=(persona_name or "Bruna").strip()[:40],
            elevenlabs_voice_id=voice_id.strip()[:60],
            custom_instructions=(custom_instructions or "").strip()[:600],
        )
        sandbox_orch = PronttoOmnimodalOrchestrator(
            memory=memory,
            patients=patients,
            knowledge=knowledge,
            procedures=procs,
            packages=pkgs,
            scheduler=sched,
            wa_client=sandbox_wa,
            pix_client=pix_client,
            talker_llm=talker_llm,
            reasoner_llm=reasoner_llm,
            stt_client=None,
            tts_client=None,
            tenant=sandbox_tenant,
            micro_profiler=micro_profiler,
            anti_repetition=anti_repetition,
            cabide_client=cabide_client,
        )
        res = await sandbox_orch.handle_flushed_turn(
            conv_id,
            [BufferedInboundChunk(conv_id, "web_msg", "text", user_text[:1000])],
            tenant=sandbox_tenant,
            explicit_gap_seconds=client_gap_seconds,
        )
        reply_text = res.get("final_text", "")
        state = await memory.get_strategic_state(conv_id)

        audio_b64 = None
        audio_mime = None
        provider_tts = None
        if want_audio and tts_client is not None and reply_text:
            try:
                spoken = normalize_for_ptbr_speech(reply_text)
                synth = await tts_client.synthesize_ptbr(
                    spoken,
                    speed=state.tts_speed_multiplier,
                    voice_id_override=voice_id.strip() or None,
                )
                audio_b64 = base64.b64encode(synth.audio_bytes).decode("ascii")
                audio_mime = synth.mime_type
                provider_tts = synth.provider
            except Exception as exc:
                logger.warning("TTS sandbox falhou (%s); retornando texto.", exc)

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "reply_text": reply_text,
            "niche": niche.slug,
            "latency_ms": elapsed_ms,
            "provider_llm": res.get("provider_llm"),
            "provider_tts": provider_tts,
            "tools_called": res.get("tools_called", []),
            "guardrail_blocked": bool(res.get("guardrail_blocked")),
            "repetition_rewritten": bool(res.get("repetition_rewritten")),
            "audio_base64": audio_b64,
            "audio_mime": audio_mime,
            "behavioral": res.get("behavioral", {}),
            "state": {
                "buyer_profile": state.buyer_profile.value,
                "acoustic_emotion": state.acoustic_emotion,
                "funnel_stage": state.funnel_stage,
                "detected_objection": state.detected_objection,
                "negotiation_level": int(state.negotiation_level),
                "talker_directive": state.talker_directive,
                "requires_human_handoff": state.requires_human_handoff,
            },
        }

    @app.get("/painel", include_in_schema=False)
    @app.get("/", include_in_schema=False)
    async def web_simulator() -> Any:
        from apps.whatsapp_gateway.web_app import PRONTTO_WEB_HTML

        return HTMLResponse(PRONTTO_WEB_HTML)

    @app.post("/api/v1/sandbox/chat")
    async def sandbox_chat(request: Request) -> Dict[str, Any]:
        body = await request.json()
        message = str(body.get("message", "")).strip()
        if not message:
            raise HTTPException(status_code=400, detail="Campo 'message' obrigatório.")
        raw_gap = body.get("client_gap_seconds")
        return await _run_sandbox_turn(
            session_id=str(body.get("session_id", "default")),
            user_text=message,
            niche_slug=str(body.get("niche_slug", default_niche)),
            business_name=str(body.get("business_name", default_business)),
            persona_name=str(body.get("persona_name", "Bruna")),
            custom_instructions=str(body.get("custom_instructions", "")),
            want_audio=bool(body.get("want_audio", False)),
            voice_id=str(body.get("voice_id", "")),
            client_gap_seconds=float(raw_gap) if raw_gap is not None else None,
        )

    @app.post("/api/v1/sandbox/audio")
    async def sandbox_audio(request: Request) -> Dict[str, Any]:
        import base64

        if stt_client is None:
            raise HTTPException(status_code=503, detail="DEEPGRAM_API_KEY não configurada.")
        body = await request.json()
        raw_b64 = str(body.get("audio_base64", "")).strip()
        if not raw_b64:
            raise HTTPException(status_code=400, detail="Campo 'audio_base64' obrigatório.")
        audio_bytes = base64.b64decode(raw_b64)
        if len(audio_bytes) > 5 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Áudio excede o limite de 5 MB.")
        mime_type = str(body.get("mime_type", "audio/webm")).split(";")[0]
        stt_res = await stt_client.transcribe_audio(audio_bytes, content_type=mime_type)
        if not stt_res.transcript:
            raise HTTPException(status_code=422, detail="Não foi possível transcrever o áudio.")
        raw_gap = body.get("client_gap_seconds")
        turn = await _run_sandbox_turn(
            session_id=str(body.get("session_id", "default")),
            user_text=stt_res.transcript,
            niche_slug=str(body.get("niche_slug", default_niche)),
            business_name=str(body.get("business_name", default_business)),
            persona_name=str(body.get("persona_name", "Bruna")),
            custom_instructions=str(body.get("custom_instructions", "")),
            want_audio=bool(body.get("want_audio", True)),
            voice_id=str(body.get("voice_id", "")),
            client_gap_seconds=float(raw_gap) if raw_gap is not None else None,
        )
        turn["transcript"] = stt_res.transcript
        return turn

    @app.get("/privacidade", include_in_schema=False)
    async def privacy_policy() -> Any:
        page = render_privacy_page()
        if page is None:
            raise HTTPException(status_code=503, detail="Privacy policy not configured")
        return HTMLResponse(page)

    @app.get("/webhook/whatsapp")
    async def verify_whatsapp_webhook(
        hub_mode: str = Query(default="", alias="hub.mode"),
        hub_verify_token: str = Query(default="", alias="hub.verify_token"),
        hub_challenge: str = Query(default="", alias="hub.challenge"),
    ) -> Any:
        if hub_mode == "subscribe" and hub_verify_token == verify_token:
            return int(hub_challenge) if hub_challenge.isdigit() else hub_challenge
        raise HTTPException(status_code=403, detail="Invalid verify token")

    @app.post("/webhook/whatsapp")
    async def receive_whatsapp_webhook(
        request: Request,
        x_hub_signature: str = Header(default="", alias="X-Hub-Signature-256"),
    ) -> Dict[str, Any]:
        raw_body = await request.body()
        if not verify_meta_webhook_signature(raw_body, x_hub_signature, app_secret):
            raise HTTPException(status_code=401, detail="Invalid Meta webhook signature")
        payload = await request.json()
        res = await gateway.handle_whatsapp_webhook(payload)
        logger.info("Webhook Meta processado: %s", res.get("actions"))
        return res

    @app.post("/webhooks/pix")
    async def receive_pix_webhook(
        request: Request,
        x_signature: str = Header(default="", alias="asaas-access-token"),
    ) -> Dict[str, Any]:
        raw_body = await request.body()
        payload = await request.json()
        return await gateway.handle_pix_webhook(raw_body, x_signature, payload)

    return app


try:
    app = create_fastapi_app()
except ImportError:
    app = None
