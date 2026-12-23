from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from typing import Any, Awaitable, Callable, Dict, List, Optional

from apps.reasoner_worker.worker import ReasonerSidecar
from apps.voice_worker.agent import PronttoTalkerPipeline
from packages.ai_providers.llm_reasoner import ReasonerLLMClient
from packages.ai_providers.llm_talker import CABIDE_TOOL_SCHEMAS, TalkerLLMClient
from packages.ai_providers.stt_deepgram import DeepgramSTTClient
from packages.ai_providers.tts_audio import SpeechSynthesizer, transcode_to_whatsapp_ogg_opus
from packages.behavioral import AntiRepetitionEngine, CustomerMicroSignalAnalyzer
from packages.domain_clinic.clinical_screening import ClinicalSafetyScreener, ScreeningAnswers
from packages.domain_clinic.models import AuthorizedQuote, NegotiationLevel, Procedure, ProcedurePackage
from packages.domain_clinic.pricing_engine import (
    DeterministicPricingEngine,
    format_brl,
    validate_outbound_financial_text,
)
from packages.domain_clinic.ptbr_normalizer import normalize_for_ptbr_speech
from packages.domain_clinic.scheduling_engine import MultiResourceSchedulingEngine
from packages.integrations.cabide_livre import CabideLivreClient
from packages.integrations.payments_pix import PixGatewayClient
from packages.integrations.whatsapp_cloud import WhatsAppCloudClient
from packages.memory.patient_graph import BiTemporalKnowledgeStore, PatientDossierStore
from packages.memory.working_memory import BufferedInboundChunk, WorkingMemoryStore
from packages.niches import TenantConfig, get_niche_profile
from packages.owner_voice_admin.command_extractor import OwnerVoiceAdminService
from packages.owner_voice_admin.speaker_verify import VoiceBiometryVerifier

logger = logging.getLogger("prontto_orchestrator")

AudioTranscodeFn = Callable[[bytes], Awaitable[bytes]]
VoiceEmbeddingExtractorFn = Callable[[bytes], Awaitable[List[float]]]


class PronttoOmnimodalOrchestrator:
    """
    Prontto Multi-Niche End-to-End WhatsApp Omnimodal Orchestrator:
    - Dynamically adapts persona, terminology, objection playbooks, and compliance guardrails
      to the tenant's chosen niche (`estetica`, `odontologia`, `imobiliaria`, `beleza_barbearia`, etc.).
    - Transcribes incoming WhatsApp PTT voice notes via Deepgram Nova-3.
    - Routes authenticated business owners to Modo Gestor (Voice Biometry -> Claude Diff -> 1-tap button).
    - Runs Dual-Brain customer turn: Talker LLM (Groq/Cerebras) + deterministic tools + async Reasoner.
    - Enforces `<3ms` financial & niche compliance guardrails BEFORE audio synthesis or text send.
    """

    def __init__(
        self,
        memory: WorkingMemoryStore,
        patients: PatientDossierStore,
        knowledge: BiTemporalKnowledgeStore,
        procedures: Dict[str, Procedure],
        packages: Dict[str, ProcedurePackage],
        scheduler: MultiResourceSchedulingEngine,
        wa_client: WhatsAppCloudClient,
        pix_client: PixGatewayClient,
        talker_llm: TalkerLLMClient,
        reasoner_llm: ReasonerLLMClient,
        stt_client: Optional[DeepgramSTTClient] = None,
        tts_client: Optional[SpeechSynthesizer] = None,
        owner_verifier: Optional[VoiceBiometryVerifier] = None,
        owner_admin: Optional[OwnerVoiceAdminService] = None,
        audio_transcoder: Optional[AudioTranscodeFn] = None,
        embedding_extractor: Optional[VoiceEmbeddingExtractorFn] = None,
        bubble_pace_sec: float = 0.0,
        niche_slug: str = "estetica",
        business_name: str = "Prontto",
        tenant: Optional[TenantConfig] = None,
        micro_profiler: Optional[CustomerMicroSignalAnalyzer] = None,
        anti_repetition: Optional[AntiRepetitionEngine] = None,
        cabide_client: Optional[CabideLivreClient] = None,
    ) -> None:
        self.memory = memory
        self.patients = patients
        self.knowledge = knowledge
        self.procedures = procedures
        self.packages = packages
        self.scheduler = scheduler
        self.pricing = DeterministicPricingEngine(procedures, packages)
        self.screener = ClinicalSafetyScreener(procedures)
        self.wa_client = wa_client
        self.pix_client = pix_client
        self.talker_llm = talker_llm
        self.reasoner_llm = reasoner_llm
        self.stt_client = stt_client
        self.tts_client = tts_client
        self.owner_verifier = owner_verifier
        self.owner_admin = owner_admin
        self.default_tenant = tenant
        self.micro_profiler = micro_profiler or CustomerMicroSignalAnalyzer()
        self.anti_repetition = anti_repetition or AntiRepetitionEngine()
        self.cabide_client = cabide_client or CabideLivreClient()
        active_niche_slug = tenant.niche_slug if tenant else niche_slug
        active_business = tenant.business_name if tenant else business_name
        self.talker_pipeline = PronttoTalkerPipeline(
            memory=memory,
            clinic_name=active_business,
            niche_slug=active_niche_slug,
            persona_name=tenant.persona_name if tenant else "Assistente",
            tone_of_voice=tenant.tone_of_voice if tenant else "acolhedor, seguro e natural",
            custom_instructions=tenant.custom_instructions if tenant else "",
        )
        self.reasoner_sidecar = ReasonerSidecar(
            memory=memory, default_niche_slug=active_niche_slug
        )
        self._transcode_ogg = audio_transcoder or transcode_to_whatsapp_ogg_opus
        self._extract_embedding = embedding_extractor
        self.bubble_pace_sec = bubble_pace_sec

    async def handle_flushed_turn(
        self,
        wa_id: str,
        chunks: List[BufferedInboundChunk],
        now: Optional[datetime] = None,
        tenant: Optional[TenantConfig] = None,
        explicit_gap_seconds: Optional[float] = None,
        wa_client_override: Optional[WhatsAppCloudClient] = None,
    ) -> Dict[str, Any]:
        ref_now = now or datetime.now()
        active_tenant = tenant or self.default_tenant
        turn_wa = wa_client_override or self.wa_client
        if active_tenant is not None:
            self.talker_pipeline.set_niche(
                niche_slug=active_tenant.niche_slug,
                business_name=active_tenant.business_name,
                persona_name=active_tenant.persona_name,
                tone_of_voice=active_tenant.tone_of_voice,
                custom_instructions=active_tenant.custom_instructions,
            )
        active_niche = self.talker_pipeline.niche
        has_ptt = any(c.modality == "audio_ptt" for c in chunks)
        has_image = any(c.modality == "image" for c in chunks)

        # 1. Download & transcribe any WhatsApp PTT audio chunks via Deepgram Nova-3
        audio_blobs: List[bytes] = []
        enriched_parts: List[str] = []
        for chunk in chunks:
            if chunk.modality == "audio_ptt" and chunk.media_id and self.stt_client:
                raw_ogg = await turn_wa.download_media(chunk.media_id)
                audio_blobs.append(raw_ogg)
                stt_res = await self.stt_client.transcribe_audio(raw_ogg, content_type="audio/ogg")
                if stt_res.transcript:
                    enriched_parts.append(stt_res.transcript)
            elif chunk.content:
                enriched_parts.append(chunk.content)

        combined_user_text = " ".join(enriched_parts).strip()
        if not combined_user_text:
            return {"status": "empty_turn"}

        # 2. Check Modo Gestor (Owner Voice Command on Whitelist)
        if (
            has_ptt
            and self.owner_verifier is not None
            and self.owner_admin is not None
            and wa_id in self.owner_verifier.whitelist_wa_ids
        ):
            return await self._handle_owner_voice_turn(wa_id, combined_user_text, audio_blobs)

        # 3. Customer Flow — Prefetch dossier, recent turns, micro-behavioral signals & active RAG facts
        patient = self.patients.get_or_create(wa_id)
        history = await self.memory.get_recent_turns(wa_id)
        prev_assistant_turns = [t["text"] for t in history if t.get("role") == "assistant"]
        kb_facts = self.knowledge.query_active(combined_user_text, as_of=ref_now, limit=3)

        # Real-time word-by-word & inter-message timing micro-signal profiling (<2ms)
        behavioral = self.micro_profiler.analyze_message(
            conversation_id=wa_id,
            text=combined_user_text,
            chunks_in_burst=len(chunks),
            now_epoch=ref_now.timestamp() if now is not None else None,
            explicit_gap_seconds=explicit_gap_seconds,
        )
        if behavioral.extracted_customer_name and not patient.full_name:
            patient.full_name = behavioral.extracted_customer_name
            self.patients.save(patient)

        # Trigger System 2 Reasoner update (async Redis queue if Redis store, or local parallel step)
        enqueue_fn = getattr(self.memory, "enqueue_reasoner_turn", None)
        if enqueue_fn is not None:
            await enqueue_fn(wa_id, combined_user_text)
        state = await self.reasoner_sidecar.analyze_turn_and_update_state(
            wa_id, combined_user_text, now=ref_now, niche_slug=active_niche.slug
        )
        # Blend TTS speed from Reasoner emotion & temporal/psycholinguistic profiler
        effective_tts_speed = round(
            (state.tts_speed_multiplier + behavioral.recommended_tts_speed) / 2.0, 2
        )
        state.tts_speed_multiplier = effective_tts_speed
        await self.memory.set_strategic_state(state)

        # 4. Build ultra-human Talker system prompt with mirroring + forbidden openings
        forbidden_openings = self.anti_repetition.extract_forbidden_openings(prev_assistant_turns)
        base_prompt = self.talker_pipeline.build_talker_system_prompt(
            state=state,
            behavioral=behavioral,
            forbidden_openings=forbidden_openings,
            customer_name=patient.full_name,
        )
        async def _authorize_cabide_cents(new_cents: Any) -> None:
            cents_set = {int(c) for c in (new_cents or []) if int(c) >= 0}
            if not cents_set:
                return
            positive_cents = [c for c in cents_set if c > 0]
            existing = await self.memory.get_active_quote(wa_id)
            if existing is None:
                quote = AuthorizedQuote(
                    quote_id=f"cabide_{wa_id[-6:]}",
                    patient_id=patient.id,
                    item_names=["Cabide Livre"],
                    negotiation_level=NegotiationLevel.VALUE_ANCHOR,
                    base_total_cents=min(positive_cents) if positive_cents else 0,
                    deposit_cents=0,
                    offers=[],
                    authorized_brl_cents=set(cents_set),
                    authorized_discount_pcts=set(),
                    valid_until=ref_now + timedelta(hours=24),
                )
            else:
                existing.authorized_brl_cents.update(cents_set)
                quote = existing
            await self.memory.set_active_quote(wa_id, quote)

        is_cabide_store = active_niche.slug == "cabide_livre"
        if is_cabide_store:
            try:
                store_ctx = await self.cabide_client.build_live_store_context(
                    user_text=combined_user_text
                )
                await _authorize_cabide_cents(store_ctx.authorized_cents)
                catalog_line = store_ctx.payload["context_block"]
            except Exception as exc:
                logger.warning("Falha ao pré-carregar catálogo Cabide Livre (%s); usando tools.", exc)
                catalog_line = (
                    "CATÁLOGO AO VIVO CABIDE LIVRE: Consulte SEMPRE as tools reais "
                    "(`search_cabide_catalog`, `get_piece_details`, `calculate_cabide_shipping`, `build_cabide_checkout`, `get_cabide_policy`) "
                    "para ver estoque em tempo real, preços exatos, links das peças e frete pelo CEP em https://nandalin.com/cabide-livre/."
                )
        else:
            catalog_items: List[str] = []
            for p in self.procedures.values():
                extra = (
                    f", retorno revisão {p.followup_days_min}-{p.followup_days_max or p.followup_days_min} dias incluso"
                    if (p.followup_days_min or 0) > 0
                    else ""
                )
                catalog_items.append(f"{p.slug} ({p.name}{extra})")
            catalog_line = f"CATÁLOGO DISPONÍVEL: {'; '.join(catalog_items)}"
        rag_block = (
            "\nCONHECIMENTO ATIVO DO NEGÓCIO:\n"
            + "\n".join(f"- {f.topic}: {f.content}" for f in kb_facts)
            if kb_facts
            else ""
        )
        image_guard = ""
        if has_image:
            image_guard = (
                "\nATENÇÃO: O cliente enviou uma FOTO. Valide com empatia mas NUNCA dê diagnóstico nem prescrição por foto; convide para avaliação presencial."
                if active_niche.requires_clinical_triage
                else "\nATENÇÃO: O cliente enviou uma FOTO (pode ser look, referência ou peça). Acolha com carinho e use para ajudar a encontrar a peça certa, tirar dúvidas de caimento ou acionar a Nanda se for troca/defeito."
            )
        system_prompt = (
            f"{base_prompt}\n"
            f"{catalog_line}\n"
            f"OBJEÇÕES/RECEIOS ANTERIORES: {patient.known_fears}"
            f"{rag_block}{image_guard}"
        )

        # 5. Bind deterministic tools (Cabide Livre live e-commerce OR clinic/niche scheduling)
        tool_side_effects: Dict[str, Any] = {"pix_copy_paste": None, "slots_offered": []}

        async def _execute_tool(tool_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
            if tool_name == "search_cabide_catalog":
                res = await self.cabide_client.search_pieces(
                    query=str(args.get("query") or ""),
                    category=str(args.get("category") or ""),
                    size=str(args.get("size") or ""),
                    max_price_brl=float(args["max_price_brl"]) if args.get("max_price_brl") is not None else None,
                    limit=int(args.get("limit") or 4),
                )
                await _authorize_cabide_cents(res.authorized_cents)
                return res.payload

            if tool_name == "get_piece_details":
                res = await self.cabide_client.get_piece_details(
                    str(args.get("piece_id_or_name") or "")
                )
                await _authorize_cabide_cents(res.authorized_cents)
                return res.payload

            if tool_name == "calculate_cabide_shipping":
                res = await self.cabide_client.quote_shipping(
                    cep=str(args.get("cep") or ""),
                    piece_refs=args.get("piece_ids") or [],
                )
                await _authorize_cabide_cents(res.authorized_cents)
                return res.payload

            if tool_name == "build_cabide_checkout":
                res = await self.cabide_client.build_checkout_plan(
                    piece_refs=args.get("piece_ids") or [],
                    cep=str(args.get("cep") or "") or None,
                    preferred_shipping=str(args.get("preferred_shipping") or "") or None,
                )
                await _authorize_cabide_cents(res.authorized_cents)
                return res.payload

            if tool_name == "get_cabide_policy":
                policy = self.cabide_client.get_policy(str(args.get("topic") or "sobre"))
                if policy.get("topic") == "sobre":
                    await _authorize_cabide_cents({1500})
                return policy

            if tool_name == "screen_clinical_safety":
                intended = (
                    date.fromisoformat(args["intended_date_iso"])
                    if args.get("intended_date_iso")
                    else ref_now.date() + timedelta(days=1)
                )
                event_dt = (
                    date.fromisoformat(args["upcoming_event_date_iso"])
                    if args.get("upcoming_event_date_iso")
                    else None
                )
                res = self.screener.evaluate(
                    procedure_slug=args["procedure_slug"],
                    answers=ScreeningAnswers(
                        pregnant=bool(args.get("pregnant", False)),
                        lactating=bool(args.get("lactating", False)),
                        isotretinoin_last_6m=bool(args.get("isotretinoin_last_6m", False)),
                        recently_tanned=bool(args.get("recently_tanned", False)),
                        active_herpes=bool(args.get("active_herpes", False)),
                        has_pacemaker=bool(args.get("has_pacemaker", False)),
                        has_prior_evaluation=patient.has_prior_evaluation,
                        upcoming_event_date=event_dt,
                        upcoming_event_name=args.get("upcoming_event_name"),
                    ),
                    intended_procedure_date=intended,
                )
                return {
                    "eligible": res.eligible,
                    "blockers": res.blockers,
                    "warnings": res.warnings,
                    "recommended_alternative_slug": res.recommended_alternative_slug,
                }

            if tool_name == "find_available_slots":
                days_ahead = int(args.get("days_ahead", 7))
                slots = self.scheduler.find_available_slots(
                    procedure_slug=args["procedure_slug"],
                    search_start=ref_now,
                    search_end=ref_now + timedelta(days=days_ahead),
                    now=ref_now,
                    period_preference=args.get("period_preference"),
                    max_options=3,
                )
                formatted = [
                    {
                        "slot_token": s.slot_token,
                        "professional": s.professional_name,
                        "arrival_at": s.patient_arrival_at.strftime("%d/%m %H:%M"),
                        "exec_starts_at": s.exec_starts_at.strftime("%d/%m %H:%M"),
                    }
                    for s in slots
                ]
                tool_side_effects["slots_offered"] = formatted
                return {"slots": formatted}

            if tool_name == "get_authorized_quote":
                pkg_slug = args.get("package_slug") or None
                proc_slugs = list(args.get("procedure_slugs") or [])
                # Self-heal when an LLM puts a procedure slug into package_slug (or vice versa)
                if pkg_slug and pkg_slug not in self.packages:
                    if pkg_slug in self.procedures:
                        proc_slugs.append(pkg_slug)
                        pkg_slug = None
                    else:
                        pkg_slug = None
                # Resolve minor slug typos / underscore-vs-hyphen / keyword matches cleanly
                resolved_slugs: List[str] = []
                for raw_s in proc_slugs:
                    if raw_s in self.procedures:
                        resolved_slugs.append(raw_s)
                        continue
                    norm_s = raw_s.strip().lower().replace("_", "-")
                    if norm_s in self.procedures:
                        resolved_slugs.append(norm_s)
                        continue
                    for known_slug, known_proc in self.procedures.items():
                        if norm_s in known_slug or norm_s in known_proc.name.lower():
                            resolved_slugs.append(known_slug)
                            break
                if not resolved_slugs and not pkg_slug and self.procedures:
                    resolved_slugs = [next(iter(self.procedures.keys()))]

                # If customer explicitly asked about installments/card, expose Level 1 (zero margin burn)
                quote_level = state.negotiation_level
                lower_user = combined_user_text.lower()
                if quote_level == NegotiationLevel.VALUE_ANCHOR and any(
                    k in lower_user for k in ("parcela", "parcelar", "parcelamento", "cartão", "cartao", "vezes")
                ):
                    quote_level = NegotiationLevel.INSTALLMENTS

                quote = self.pricing.generate_authorized_quote(
                    patient_id=patient.id,
                    procedure_slugs=resolved_slugs,
                    negotiation_level=quote_level,
                    package_slug=pkg_slug,
                    now=ref_now,
                )
                await self.memory.set_active_quote(wa_id, quote)
                return {
                    "quote_id": quote.quote_id,
                    "items": quote.item_names,
                    "deposit_brl": format_brl(quote.deposit_cents),
                    "offers": [
                        {
                            "code": o.code,
                            "label": o.label,
                            "total_brl": format_brl(o.total_cents),
                            "installments": o.installments,
                            "installment_brl": format_brl(o.installment_cents),
                            "discount_pct": o.discount_pct,
                            "bonus": o.bonus_label,
                        }
                        for o in quote.offers
                    ],
                }

            if tool_name == "hold_and_book_slot":
                appt = self.scheduler.hold_slot(
                    patient_id=patient.id,
                    slot_token=args["slot_token"],
                    now=ref_now,
                    hold_minutes=30,
                    require_deposit=True,
                )
                proc = self.procedures[appt.procedure_slug]
                charge = self.pix_client.create_deposit_charge(
                    appointment_id=appt.id,
                    patient_name=args.get("patient_name") or patient.full_name or "Paciente",
                    amount_cents=proc.deposit_cents,
                    now=ref_now,
                )
                tool_side_effects["pix_copy_paste"] = charge.pix_copy_paste
                return {
                    "appointment_id": appt.id,
                    "status": appt.status.value,
                    "arrival_at": appt.patient_arrival_at.strftime("%d/%m às %H:%M"),
                    "deposit_brl": format_brl(proc.deposit_cents),
                    "pix_sent": True,
                }

            if tool_name == "reschedule_or_cancel":
                appt, matched = self.scheduler.cancel_appointment_and_match_waitlist(
                    args["appointment_id"], args.get("reason", "solicitacao_paciente")
                )
                return {
                    "cancelled_appointment_id": appt.id,
                    "waitlist_matches": len(matched),
                }

            if tool_name == "escalate_to_human":
                state.requires_human_handoff = True
                await self.memory.set_strategic_state(state)
                return {"handoff_queued": True, "summary": args.get("summary_for_human", "")}

            return {"error": f"Tool desconhecida: {tool_name}"}

        # 6. Run Talker LLM (Groq -> Cerebras -> OpenAI failover)
        active_tools = CABIDE_TOOL_SCHEMAS if is_cabide_store else None
        llm_result = await self.talker_llm.generate_with_tools(
            system_prompt=system_prompt,
            history=history,
            user_message=combined_user_text,
            tool_executor=_execute_tool,
            tools=active_tools,
        )
        raw_reply = self.anti_repetition.humanize_spoken_ptbr(llm_result["text"])

        # 6.5 Active Anti-Repetition & Anti-Pushy Booking Filter
        repetition_rewritten = False
        closing_suppressed = False

        if behavioral.closing_window != "gran_finale" and self.anti_repetition.detects_booking_push(raw_reply):
            stripped, was_mod = self.anti_repetition.strip_premature_booking_cta(raw_reply)
            if was_mod and stripped:
                raw_reply = stripped
                closing_suppressed = True
                logger.info(
                    "CTA prematuro de agendamento removido fora do Gran Finale (window=%s).",
                    behavioral.closing_window,
                )
            elif was_mod:
                # Entire reply was a booking push -> rewrite without booking CTA
                rewrite_no_book = (
                    f"{system_prompt}\n"
                    f"CORREÇÃO OBRIGATÓRIA: Sua tentativa anterior ('{raw_reply}') tentou marcar horário/avaliação cedo demais "
                    f"(momento atual: {behavioral.closing_window}). Reescreva respondendo APENAS à dúvida do cliente com calor humano, "
                    "SEM mencionar agendamento, horário, vaga ou avaliação."
                )
                try:
                    regen_nb = await self.talker_llm.generate_with_tools(
                        system_prompt=rewrite_no_book,
                        history=history,
                        user_message=combined_user_text,
                        tool_executor=_execute_tool,
                        max_tool_rounds=0,
                    )
                    if regen_nb.get("text"):
                        cleaned_nb = self.anti_repetition.humanize_spoken_ptbr(regen_nb["text"])
                        stripped_nb, _ = self.anti_repetition.strip_premature_booking_cta(cleaned_nb)
                        raw_reply = stripped_nb or cleaned_nb
                        closing_suppressed = True
                except Exception as exc:
                    logger.warning("Reescrita anti-pressão falhou (%s).", exc)

        is_rep, rep_reason = self.anti_repetition.is_repetitive(raw_reply, prev_assistant_turns)
        if is_rep:
            logger.info("Repetição detectada (%s) — reescrevendo resposta com variação humana.", rep_reason)
            rewrite_prompt = (
                f"{system_prompt}\n"
                f"CORREÇÃO OBRIGATÓRIA: Sua tentativa anterior ('{raw_reply}') ficou parecida demais com algo que você já falou antes ({rep_reason}). "
                "Reescreva em 1 ou 2 frases curtas usando abertura, palavras e estrutura TOTALMENTE diferentes, mantendo os mesmos fatos."
            )
            try:
                regen = await self.talker_llm.generate_with_tools(
                    system_prompt=rewrite_prompt,
                    history=history,
                    user_message=combined_user_text,
                    tool_executor=_execute_tool,
                    max_tool_rounds=0,
                )
                if regen.get("text"):
                    regen_txt = self.anti_repetition.humanize_spoken_ptbr(regen["text"])
                    if behavioral.closing_window != "gran_finale":
                        stripped_r, mod_r = self.anti_repetition.strip_premature_booking_cta(regen_txt)
                        if mod_r and stripped_r:
                            regen_txt = stripped_r
                            closing_suppressed = True
                    raw_reply = regen_txt
                    repetition_rewritten = True
            except Exception as exc:
                logger.warning("Reescrita anti-repetição falhou (%s); mantendo resposta original.", exc)

        # 7. Deterministic <3ms Financial + Niche Compliance Guardrail BEFORE audio/text leaves our server
        active_quote = await self.memory.get_active_quote(wa_id)
        fin_check = validate_outbound_financial_text(raw_reply, active_quote)
        niche_violations = active_niche.validate_niche_compliance(raw_reply)
        guardrail_blocked = (not fin_check.passed) or bool(niche_violations)

        if not raw_reply:
            final_reply = self.anti_repetition.pick_non_repeating_recovery(
                "empty_fallback", prev_assistant_turns, conversation_id=wa_id
            )
        elif not fin_check.passed:
            final_reply = self.anti_repetition.pick_non_repeating_recovery(
                "financial_guardrail", prev_assistant_turns, conversation_id=wa_id
            )
        elif niche_violations:
            final_reply = self.anti_repetition.pick_non_repeating_recovery(
                "compliance_guardrail", prev_assistant_turns, conversation_id=wa_id
            )
        else:
            final_reply = raw_reply

        # Save turns to working memory & record if this turn actually invited booking (for cooldown)
        await self.memory.append_turn(wa_id, "user", combined_user_text)
        await self.memory.append_turn(wa_id, "assistant", final_reply)
        invited_booking_now = self.anti_repetition.detects_booking_push(final_reply) or (
            "find_available_slots" in llm_result["tools_called"]
            or "hold_and_book_slot" in llm_result["tools_called"]
            or "build_cabide_checkout" in llm_result["tools_called"]
        )
        self.micro_profiler.record_assistant_turn(wa_id, invited_booking=invited_booking_now)

        # 8. Dispatch response mirroring customer's modality
        dispatched: Dict[str, Any] = {
            "status": "replied",
            "niche": active_niche.slug,
            "provider_llm": llm_result["provider"],
            "tools_called": llm_result["tools_called"],
            "guardrail_blocked": guardrail_blocked,
            "repetition_rewritten": repetition_rewritten,
            "closing_suppressed": closing_suppressed,
            "final_text": final_reply,
            "modality_sent": "text",
            "behavioral": {
                "turn_count": behavioral.turn_count,
                "last_gap_seconds": behavioral.last_gap_seconds,
                "avg_gap_seconds": behavioral.avg_gap_seconds,
                "pace_label": behavioral.pace_label,
                "formality_score": behavioral.formality_score,
                "hesitation_score": behavioral.hesitation_score,
                "buying_readiness_score": behavioral.buying_readiness_score,
                "trust_momentum": behavioral.trust_momentum,
                "closing_window": behavioral.closing_window,
                "closing_directive": behavioral.closing_directive,
                "closing_suppressed": closing_suppressed,
                "ai_suspicion_detected": behavioral.ai_suspicion_detected,
                "personality_archetype": behavioral.personality_archetype,
                "mirroring_instruction": behavioral.mirroring_instruction,
                "recommended_tts_speed": effective_tts_speed,
            },
        }

        if has_ptt and self.tts_client is not None:
            spoken_ptbr = normalize_for_ptbr_speech(final_reply)
            voice_override = active_tenant.elevenlabs_voice_id if active_tenant else None
            synth = await self.tts_client.synthesize_ptbr(
                spoken_ptbr,
                speed=effective_tts_speed,
                voice_id_override=voice_override or None,
            )
            ogg_bytes = await self._transcode_ogg(synth.audio_bytes)
            await turn_wa.send_ptt_voice_note(wa_id, ogg_bytes)
            dispatched["modality_sent"] = "audio_ptt"
            dispatched["provider_tts"] = synth.provider
            dispatched["spoken_ptbr"] = spoken_ptbr

            # If numbers/prices/links/slots were mentioned in audio, also send 1 short scannable text summary
            if re.search(r"R\$|https?://|\d{2}/\d{2}|\d{2}:\d{2}", final_reply):
                await turn_wa.send_text_bubbles(wa_id, final_reply, pace_delay_sec=0.0)
                dispatched["visual_summary_sent"] = True
        else:
            await turn_wa.send_text_bubbles(
                wa_id, final_reply, pace_delay_sec=self.bubble_pace_sec
            )

        # If a booking generated a Pix deposit, send Pix copia-e-cola immediately in chat
        if tool_side_effects["pix_copy_paste"]:
            await turn_wa.post_json(
                "messages",
                turn_wa.build_text_payload(
                    wa_id,
                    f"Segue o Pix copia-e-cola pra confirmar sua reserva (abatido integralmente do procedimento):\n\n{tool_side_effects['pix_copy_paste']}",
                ),
            )
            dispatched["pix_sent"] = True

        return dispatched

    async def _handle_owner_voice_turn(
        self, owner_wa_id: str, transcript: str, audio_blobs: List[bytes]
    ) -> Dict[str, Any]:
        """Executes biometric gate -> Claude diff extraction -> 1-tap WhatsApp confirmation buttons."""
        assert self.owner_verifier is not None and self.owner_admin is not None

        probe_embedding: List[float] = []
        if audio_blobs and self._extract_embedding is not None:
            probe_embedding = await self._extract_embedding(audio_blobs[0])

        verification = self.owner_verifier.verify(owner_wa_id, probe_embedding)
        if not verification.authorized:
            await self.wa_client.post_json(
                "messages",
                self.wa_client.build_text_payload(
                    owner_wa_id,
                    f"Não consegui confirmar sua autenticação vocal de gestora ({verification.reason}). Nenhuma regra foi alterada.",
                ),
            )
            return {
                "status": "owner_rejected",
                "reason": verification.reason,
                "cosine_score": verification.cosine_score,
            }

        extracted = await self.reasoner_llm.extract_owner_voice_diff(
            transcript=transcript,
            valid_procedure_slugs=list(self.procedures.keys()),
        )
        diff = self.owner_admin.propose_update(
            owner_wa_id=owner_wa_id,
            biometry_score=verification.cosine_score,
            raw_transcript=transcript,
            price_patches=extracted["price_patches"],
            rule_patches=extracted["rule_patches"],
            knowledge_patches=extracted["knowledge_patches"],
        )
        await self.wa_client.send_owner_confirmation(owner_wa_id, diff.diff_id, diff.summary_ptbr)
        return {
            "status": "owner_diff_proposed",
            "diff_id": diff.diff_id,
            "summary_ptbr": diff.summary_ptbr,
        }


# Backwards-compatible alias
ClinicOmnimodalOrchestrator = PronttoOmnimodalOrchestrator
