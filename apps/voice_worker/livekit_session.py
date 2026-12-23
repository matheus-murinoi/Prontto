from __future__ import annotations

import logging
import os
import re
from datetime import date, datetime, timedelta
from typing import Any, AsyncIterable, AsyncIterator, Dict, List, Optional

from apps.voice_worker.agent import ClinicTalkerPipeline, VoicePipelineConfig
from packages.domain_clinic.clinical_screening import ClinicalSafetyScreener, ScreeningAnswers
from packages.domain_clinic.models import Procedure, ProcedurePackage
from packages.domain_clinic.pricing_engine import DeterministicPricingEngine
from packages.domain_clinic.scheduling_engine import MultiResourceSchedulingEngine
from packages.integrations.payments_pix import PixGatewayClient
from packages.integrations.whatsapp_cloud import WhatsAppCloudClient
from packages.memory.patient_graph import PatientDossierStore
from packages.memory.working_memory import WorkingMemoryStore

logger = logging.getLogger("livekit_session")

_CLAUSE_SPLIT_RE = re.compile(r"(?<=[.!?;])\s+")


async def guard_and_normalize_tts_stream(
    talker_pipeline: ClinicTalkerPipeline,
    conversation_id: str,
    text_stream: AsyncIterable[str],
) -> AsyncIterator[str]:
    """
    Clause-level streaming Pre-TTS interceptor for LiveKit Agents `tts_node`.
    Buffers LLM tokens ONLY up to the first sentence/clause boundary so TTS starts in <150ms,
    validates EVERY clause against `<3ms` financial & CFM guardrails, and converts written text
    to natural spoken pt-BR BEFORE ElevenLabs Flash v2.5 / Cartesia Sonic-3 receives it.
    """
    buffer = ""

    async for token in text_stream:
        buffer += token
        # Flush as soon as we have a complete sentence/clause
        parts = _CLAUSE_SPLIT_RE.split(buffer)
        if len(parts) > 1:
            for complete_clause in parts[:-1]:
                clause = complete_clause.strip()
                if not clause:
                    continue
                safe = await talker_pipeline.prepare_sentence_for_tts(conversation_id, clause)
                yield safe.spoken_text_ptbr + " "
                if safe.was_blocked_and_recovered:
                    # Stop emitting remaining potentially poisoned tokens from this turn
                    return
            buffer = parts[-1]

    remainder = buffer.strip()
    if remainder:
        safe = await talker_pipeline.prepare_sentence_for_tts(conversation_id, remainder)
        yield safe.spoken_text_ptbr


class LiveVoiceToolRuntime:
    """
    Deterministic tools bound to a live WhatsApp WebRTC voice session in LiveKit.
    Can also dispatch rich WhatsApp assets (Quote summary + Pix copia-e-cola) into the
    patient's chat WHILE she is still talking on the phone!
    """

    def __init__(
        self,
        conversation_id: str,
        memory: WorkingMemoryStore,
        patients: PatientDossierStore,
        procedures: Dict[str, Procedure],
        packages: Dict[str, ProcedurePackage],
        scheduler: MultiResourceSchedulingEngine,
        wa_client: WhatsAppCloudClient,
        pix_client: PixGatewayClient,
    ) -> None:
        self.conversation_id = conversation_id
        self.memory = memory
        self.patients = patients
        self.procedures = procedures
        self.pricing = DeterministicPricingEngine(procedures, packages)
        self.screener = ClinicalSafetyScreener(procedures)
        self.scheduler = scheduler
        self.wa_client = wa_client
        self.pix_client = pix_client

    async def screen_clinical_safety(
        self,
        procedure_slug: str,
        pregnant: bool = False,
        lactating: bool = False,
        isotretinoin_last_6m: bool = False,
        recently_tanned: bool = False,
        upcoming_event_date_iso: Optional[str] = None,
        upcoming_event_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        patient = self.patients.get_or_create(self.conversation_id)
        event_dt = date.fromisoformat(upcoming_event_date_iso) if upcoming_event_date_iso else None
        res = self.screener.evaluate(
            procedure_slug=procedure_slug,
            answers=ScreeningAnswers(
                pregnant=pregnant,
                lactating=lactating,
                isotretinoin_last_6m=isotretinoin_last_6m,
                recently_tanned=recently_tanned,
                has_prior_evaluation=patient.has_prior_evaluation,
                upcoming_event_date=event_dt,
                upcoming_event_name=upcoming_event_name,
            ),
            intended_procedure_date=date.today() + timedelta(days=1),
        )
        return {
            "eligible": res.eligible,
            "blockers": res.blockers,
            "warnings": res.warnings,
            "recommended_alternative_slug": res.recommended_alternative_slug,
        }

    async def get_authorized_quote_and_send_chat(
        self, procedure_slugs: List[str], send_to_whatsapp_now: bool = True
    ) -> Dict[str, Any]:
        patient = self.patients.get_or_create(self.conversation_id)
        state = await self.memory.get_strategic_state(self.conversation_id)
        quote = self.pricing.generate_authorized_quote(
            patient_id=patient.id,
            procedure_slugs=procedure_slugs,
            negotiation_level=state.negotiation_level,
        )
        await self.memory.set_active_quote(self.conversation_id, quote)

        if send_to_whatsapp_now:
            lines = [f"Resumo do seu protocolo ({', '.join(quote.item_names)}):"]
            for offer in quote.offers:
                line = f"• {offer.label}: R$ {offer.total_cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                if offer.installments > 1:
                    inst = f"R$ {offer.installment_cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                    line += f" ({offer.installments}x de {inst})"
                if offer.bonus_label:
                    line += f" + {offer.bonus_label}"
                lines.append(line)
            await self.wa_client.post_json(
                "messages",
                self.wa_client.build_text_payload(self.conversation_id, "\n".join(lines)),
            )

        return {
            "quote_id": quote.quote_id,
            "sent_to_whatsapp": send_to_whatsapp_now,
            "offers": [
                {
                    "label": o.label,
                    "total_brl": f"R$ {o.total_cents / 100:.2f}",
                    "installments": o.installments,
                    "installment_brl": f"R$ {o.installment_cents / 100:.2f}",
                    "discount_pct": o.discount_pct,
                }
                for o in quote.offers
            ],
        }

    async def book_slot_and_send_pix_live(
        self, slot_token: str, patient_name: str, now: Optional[datetime] = None
    ) -> Dict[str, Any]:
        ref_now = now or datetime.now()
        patient = self.patients.get_or_create(self.conversation_id)
        appt = self.scheduler.hold_slot(
            patient_id=patient.id,
            slot_token=slot_token,
            now=ref_now,
            hold_minutes=30,
            require_deposit=True,
        )
        proc = self.procedures[appt.procedure_slug]
        charge = self.pix_client.create_deposit_charge(
            appointment_id=appt.id,
            patient_name=patient_name or patient.full_name or "Paciente",
            amount_cents=proc.deposit_cents,
            now=ref_now,
        )
        await self.wa_client.post_json(
            "messages",
            self.wa_client.build_text_payload(
                self.conversation_id,
                f"Horário pré-reservado para {appt.patient_arrival_at.strftime('%d/%m às %H:%M')}! "
                f"Pix copia-e-cola do sinal (R$ {proc.deposit_cents / 100:.2f}, abatido do valor total):\n\n{charge.pix_copy_paste}",
            ),
        )
        return {
            "appointment_id": appt.id,
            "arrival_at": appt.patient_arrival_at.strftime("%d/%m às %H:%M"),
            "pix_sent_in_whatsapp": True,
        }


def build_livekit_agent_entrypoint(
    memory: WorkingMemoryStore,
    patients: PatientDossierStore,
    procedures: Dict[str, Procedure],
    packages: Dict[str, ProcedurePackage],
    scheduler: MultiResourceSchedulingEngine,
    wa_client: WhatsAppCloudClient,
    pix_client: PixGatewayClient,
    config: Optional[VoicePipelineConfig] = None,
):
    """
    Constructs the production `livekit-agents` v1.x JobContext entrypoint.
    Uses:
    - Deepgram Nova-3 / Flux streaming STT (pt-BR)
    - Groq LPU Talker LLM (OpenAI-compatible)
    - ElevenLabs Flash v2.5 TTS (with Cartesia Sonic-3 fallback)
    - LiveKit Turn Detector + Silero VAD + BVC/Krisp noise cancellation
    - Overridden `tts_node` running `guard_and_normalize_tts_stream` (<3ms guardrail)
    """
    cfg = config or VoicePipelineConfig()
    talker_pipeline = ClinicTalkerPipeline(memory=memory, config=cfg)

    async def entrypoint(ctx: Any) -> None:
        import json

        from livekit.agents import Agent, AgentSession, TurnHandlingOptions, function_tool, inference  # type: ignore
        from livekit.plugins import deepgram, elevenlabs, openai as lk_openai, silero  # type: ignore

        await ctx.connect()
        meta = json.loads(ctx.room.metadata or "{}")
        caller_wa_id = meta.get("caller_wa_id") or ctx.room.name

        state = await memory.get_strategic_state(caller_wa_id)
        tool_runtime = LiveVoiceToolRuntime(
            conversation_id=caller_wa_id,
            memory=memory,
            patients=patients,
            procedures=procedures,
            packages=packages,
            scheduler=scheduler,
            wa_client=wa_client,
            pix_client=pix_client,
        )

        class EsteticaLiveAgent(Agent):
            def __init__(self) -> None:
                super().__init__(instructions=talker_pipeline.build_talker_system_prompt(state))

            @function_tool
            async def screen_clinical_safety(
                self,
                procedure_slug: str,
                pregnant: bool = False,
                lactating: bool = False,
                recently_tanned: bool = False,
                upcoming_event_date_iso: str = "",
            ) -> str:
                res = await tool_runtime.screen_clinical_safety(
                    procedure_slug=procedure_slug,
                    pregnant=pregnant,
                    lactating=lactating,
                    recently_tanned=recently_tanned,
                    upcoming_event_date_iso=upcoming_event_date_iso or None,
                )
                return json.dumps(res, ensure_ascii=False)

            @function_tool
            async def get_authorized_quote(self, procedure_slugs: List[str]) -> str:
                await session.say(talker_pipeline.get_latency_bridge("get_authorized_quote"))
                res = await tool_runtime.get_authorized_quote_and_send_chat(procedure_slugs)
                return json.dumps(res, ensure_ascii=False)

            @function_tool
            async def book_slot_and_send_pix(self, slot_token: str, patient_name: str) -> str:
                await session.say(talker_pipeline.get_latency_bridge("hold_and_book_slot"))
                res = await tool_runtime.book_slot_and_send_pix_live(slot_token, patient_name)
                return json.dumps(res, ensure_ascii=False)

            async def tts_node(self, text_stream: AsyncIterable[str], model_settings: Any = None):
                guarded = guard_and_normalize_tts_stream(talker_pipeline, caller_wa_id, text_stream)
                async for audio_frame in Agent.default.tts_node(self, guarded, model_settings):
                    yield audio_frame

        session = AgentSession(
            vad=silero.VAD.load(),
            stt=deepgram.STT(model="nova-3", language="pt-BR"),
            llm=lk_openai.LLM(
                model=os.getenv("TALKER_PRIMARY_MODEL", "llama-3.3-70b-versatile"),
                base_url="https://api.groq.com/openai/v1",
                api_key=os.getenv("GROQ_API_KEY", ""),
            ),
            tts=elevenlabs.TTS(
                model="eleven_flash_v2_5",
                voice_id=os.getenv("ELEVENLABS_VOICE_ID", ""),
                language="pt",
            ),
            turn_handling=TurnHandlingOptions(turn_detection=inference.TurnDetector()),
        )

        # Push user turns asynchronously to System 2 Reasoner Redis queue (0 ms added to Hot Path)
        @session.on("user_input_transcribed")
        def _on_user_speech(ev: Any) -> None:
            if getattr(ev, "is_final", False) and getattr(ev, "transcript", ""):
                enqueue = getattr(memory, "enqueue_reasoner_turn", None)
                if enqueue is not None:
                    import asyncio

                    asyncio.create_task(enqueue(caller_wa_id, ev.transcript))

        await session.start(room=ctx.room, agent=EsteticaLiveAgent())
        await session.generate_reply(
            instructions="Cumprimente de forma calorosa, curta e natural em português brasileiro como consultora da clínica."
        )

    return entrypoint
