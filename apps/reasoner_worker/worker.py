from __future__ import annotations

from datetime import datetime
from typing import Optional

from packages.domain_clinic.models import (
    BuyerProfile,
    NegotiationLevel,
    StrategicStateVector,
)
from packages.domain_clinic.pricing_engine import DeterministicPricingEngine
from packages.memory.working_memory import WorkingMemoryStore
from packages.niches import get_niche_profile


class ReasonerSidecar:
    """
    Prontto Asynchronous System 2 worker (production LLM: Claude Sonnet 4.x / Gemini Pro).
    Adapts objection detection, buyer profiling, and negotiation directives to ANY active niche
    while running in parallel (0 ms added to the voice Hot Path).
    """

    def __init__(self, memory: WorkingMemoryStore, default_niche_slug: str = "estetica") -> None:
        self.memory = memory
        self.default_niche_slug = default_niche_slug

    async def analyze_turn_and_update_state(
        self,
        conversation_id: str,
        patient_utterance: str,
        acoustic_emotion: str = "neutro",
        now: Optional[datetime] = None,
        niche_slug: Optional[str] = None,
    ) -> StrategicStateVector:
        state = await self.memory.get_strategic_state(conversation_id)
        niche = get_niche_profile(niche_slug or self.default_niche_slug)
        lower = patient_utterance.lower()

        # 1. Universal crisis / legal / severe anger -> invisible warm handoff to human supervisor
        if any(
            kw in lower
            for kw in ("procon", "advogado", "processar", "absurdo", "reclame aqui", "gerente agora")
        ):
            state.requires_human_handoff = True
            state.acoustic_emotion = "irritado"
            state.talker_directive = (
                "Acolher com máxima calma e transferir imediatamente para a supervisão já passando resumo de 3 linhas do caso."
            )
            state.updated_at = now or datetime.now()
            await self.memory.set_strategic_state(state)
            return state

        # 2. Niche-specific objection playbooks (non-price objections checked BEFORE discount ladder)
        objection: Optional[str] = None
        matched_playbook = None
        for pb in niche.objection_playbooks:
            if not pb.triggers_discount_ladder and any(kw in lower for kw in pb.keywords):
                matched_playbook = pb
                break
        if matched_playbook is None:
            for pb in niche.objection_playbooks:
                if pb.triggers_discount_ladder and any(kw in lower for kw in pb.keywords):
                    matched_playbook = pb
                    break

        if matched_playbook is not None:
            objection = matched_playbook.tag
            state.tts_speed_multiplier = matched_playbook.tts_speed
            if not matched_playbook.triggers_discount_ladder:
                state.buyer_profile = BuyerProfile.NATURAL_AESTHETIC
                state.acoustic_emotion = acoustic_emotion if acoustic_emotion != "neutro" else "receoso"
                state.funnel_stage = "quebra_objecao_seguranca"
                state.talker_directive = matched_playbook.directive_ptbr
            else:
                state.buyer_profile = BuyerProfile.PRICE_SENSITIVE
                state.funnel_stage = "negociacao"
                state.negotiation_level = DeterministicPricingEngine.resolve_next_negotiation_level(
                    state.negotiation_level, "preco_alto"
                )
                if state.negotiation_level == NegotiationLevel.INSTALLMENTS:
                    state.talker_directive = (
                        f"{matched_playbook.directive_ptbr} Apresentar parcelamento sem juros (Nível 1)."
                    )
                elif state.negotiation_level == NegotiationLevel.VALUE_BONUS:
                    state.talker_directive = (
                        "Manter o valor tabela e agregar a cortesia/bônus autorizado no orçamento (Nível 2) em vez de dar desconto."
                    )
                else:
                    state.talker_directive = (
                        "Apresentar a condição especial à vista no Pix autorizada no orçamento (Nível 3) sob contrapartida de reserva hoje."
                    )
        elif any(
            kw in lower
            for kw in ("agendar", "marcar", "horário", "horario", "visita", "quinta", "sexta", "sábado", "sabado")
        ):
            state.funnel_stage = "fechamento_agenda"
            state.trust_score = min(1.0, state.trust_score + 0.2)
            triage_hint = (
                "Confirmar triagem rápida de segurança e " if niche.requires_clinical_triage else ""
            )
            state.talker_directive = (
                f"{triage_hint}chamar `find_available_slots` para oferecer 2 opções objetivas de {niche.service_term}."
            )
        elif any(kw in lower for kw in ("rápido", "rapido", "correria", "direto ao ponto")):
            state.buyer_profile = BuyerProfile.FAST_DECIDER
            state.tts_speed_multiplier = 1.06
            state.talker_directive = "Ser ainda mais objetiva e direta (máximo 1 frase), respondendo exatamente o que o cliente perguntou sem enrolar."

        state.detected_objection = objection
        state.updated_at = now or datetime.now()
        await self.memory.set_strategic_state(state)
        return state
