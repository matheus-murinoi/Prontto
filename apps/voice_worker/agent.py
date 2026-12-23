from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

from packages.behavioral import CustomerBehavioralSnapshot
from packages.domain_clinic.models import StrategicStateVector
from packages.domain_clinic.pricing_engine import validate_outbound_financial_text
from packages.domain_clinic.ptbr_normalizer import normalize_for_ptbr_speech
from packages.memory.working_memory import WorkingMemoryStore
from packages.niches import NicheProfile, get_niche_profile

# Default bridges (kept for backwards compatibility; overridden dynamically by active NicheProfile)
LATENCY_BRIDGES: Dict[str, str] = get_niche_profile("estetica").latency_bridges


@dataclass
class VoicePipelineConfig:
    stt_primary: str = "deepgram/flux-general-multi"
    stt_fallback: str = "deepgram/nova-3"
    talker_primary: str = "groq/openai/gpt-oss-120b"
    talker_fallback: str = "groq/openai/gpt-oss-20b"
    tts_primary: str = "elevenlabs/eleven_v4_turbo"
    tts_fallback: str = "cartesia/sonic-3"
    enable_krisp_viva: bool = True
    comfort_noise_db: float = -48.0
    llm_ttft_circuit_breaker_ms: int = 450
    tts_ttfa_circuit_breaker_ms: int = 350


@dataclass
class SafeSpeechOutput:
    spoken_text_ptbr: str
    tts_speed: float
    was_blocked_and_recovered: bool
    violations: List[str]


class PronttoTalkerPipeline:
    """
    Prontto Hot Path (System 1) voice & chat pipeline orchestrator.
    Adapts persona, terminology, latency bridges, and regulatory guardrails dynamically
    according to the tenant's chosen niche (`estetica`, `odontologia`, `imobiliaria`, etc.).
    """

    def __init__(
        self,
        memory: WorkingMemoryStore,
        clinic_name: str = "Prontto",
        config: Optional[VoicePipelineConfig] = None,
        niche_slug: str = "estetica",
        persona_name: str = "Assistente",
        tone_of_voice: str = "acolhedor, seguro e natural",
        custom_instructions: str = "",
    ) -> None:
        self.memory = memory
        self.business_name = clinic_name
        self.clinic_name = clinic_name  # backwards compatibility alias
        self.config = config or VoicePipelineConfig()
        self.niche: NicheProfile = get_niche_profile(niche_slug)
        self.persona_name = persona_name
        self.tone_of_voice = tone_of_voice
        self.custom_instructions = custom_instructions

    def set_niche(
        self,
        niche_slug: str,
        business_name: Optional[str] = None,
        persona_name: Optional[str] = None,
        tone_of_voice: Optional[str] = None,
        custom_instructions: Optional[str] = None,
    ) -> NicheProfile:
        self.niche = get_niche_profile(niche_slug)
        if business_name is not None:
            self.business_name = business_name
            self.clinic_name = business_name
        if persona_name is not None:
            self.persona_name = persona_name
        if tone_of_voice is not None:
            self.tone_of_voice = tone_of_voice
        if custom_instructions is not None:
            self.custom_instructions = custom_instructions
        return self.niche

    def build_talker_system_prompt(
        self,
        state: StrategicStateVector,
        behavioral: Optional[CustomerBehavioralSnapshot] = None,
        forbidden_openings: Optional[List[str]] = None,
        customer_name: Optional[str] = None,
    ) -> str:
        extra_block = (
            f"\nINSTRUÇÕES PERSONALIZADAS DO NEGÓCIO:\n{self.custom_instructions}"
            if self.custom_instructions
            else ""
        )
        is_ecommerce = self.niche.category == "ecommerce_moda"
        max_words = (
            max(34, behavioral.recommended_max_words + 12)
            if (behavioral and is_ecommerce)
            else (behavioral.recommended_max_words if behavioral else 24)
        )
        mirror_block = (
            f"\nLEITURA COMPORTAMENTAL AO VIVO DO CLIENTE:\n"
            f"- Arquétipo: {behavioral.personality_archetype} | Ritmo: {behavioral.pace_label} "
            f"| Formalidade: {int(behavioral.formality_score * 100)}% | Hesitação: {int(behavioral.hesitation_score * 100)}% "
            f"| Prontidão de compra: {int(behavioral.buying_readiness_score * 100)}% "
            f"| Confiança (Trust): {int(behavioral.trust_momentum * 100)}%\n"
            f"- Como espelhar AGORA: {behavioral.mirroring_instruction}\n"
            f"- MOMENTO DE FECHAMENTO [{behavioral.closing_window.upper()}]: {behavioral.closing_directive}"
            if behavioral
            else ""
        )
        anti_rep_block = (
            "\nANTI-REPETIÇÃO OBRIGATÓRIA:\n"
            f"- NUNCA comece sua resposta com nenhuma destas aberturas já usadas: {forbidden_openings}.\n"
            "- Varie sempre o vocabulário, a estrutura da frase e o jeito de concluir."
            if forbidden_openings
            else "\nANTI-REPETIÇÃO: Nunca repita frases prontas nem aberturas de turnos anteriores."
        )
        name_rule = (
            f"O nome real do(a) {self.niche.customer_term} é {customer_name} (use com moderação, sem exagerar)."
            if customer_name
            else f"Você AINDA NÃO SABE o nome do(a) {self.niche.customer_term} — NUNCA chame o cliente de '{self.persona_name}' (esse é o SEU nome!)."
        )
        is_gran_finale = bool(behavioral and behavioral.closing_window == "gran_finale")
        if is_ecommerce:
            if is_gran_finale:
                closing_rule = (
                    "- HORA DO GRAN FINALE (VENDA E-COMMERCE): A cliente demonstrou interesse real, confiança ou mandou CEP/peça desejada! "
                    "Responda tudo certinho (peça disponível, frete real ou total) e conduza o fechamento com leveza e carinho: "
                    "lembre naturalmente que cada peça é única, mande o link direto da peça para finalizar na sacola (Pix com reserva de 30 min ou até 10x no cartão) "
                    "ou ofereça finalizar/combinar motoboy ou retirada em São Lourenço por aqui mesmo."
                )
            else:
                closing_rule = (
                    "- REGRA ANTI-PRESSÃO (MODA CIRCULAR): Neste turno NÃO empurre fechamento, pagamento nem cobre CEP à toa. "
                    "Ajude a cliente a garimpar com gosto (mostre 2 ou 3 peças reais quando pedir, tire dúvida de tamanho/caimento/trocas com carinho). "
                    "PROIBIDO encerrar com clichê de SAC ('Qualquer dúvida, só chamar!', 'Estou à disposição'). "
                    "Varie: às vezes encerre direto na resposta, às vezes pergunte com leveza o estilo, cor ou tamanho que ela procura."
                )
            tool_hint = (
                "- Use SEMPRE as tools reais (`search_cabide_catalog`, `get_piece_details`, `calculate_cabide_shipping`, `build_cabide_checkout`, `get_cabide_policy`) "
                "para buscar peças disponíveis, preços, medidas/trocas e frete por CEP. NUNCA invente peça, preço, tamanho ou valor de frete!\n"
                "- Ao mostrar peças disponíveis, cite nome natural, tamanho, valor exato em R$ e o link direto da peça (sem markdown de lista pesada)."
            )
        else:
            if is_gran_finale:
                closing_rule = (
                    "- HORA DO GRAN FINALE: O cliente já demonstrou confiança, tirou as dúvidas principais e está no ponto ideal para avançar. "
                    "Responda o que ele perguntou de forma natural e, no final, dê o GRAN FINALE com leveza e magnetismo (ex.: 'Se fizer sentido pra você, já olho dois horários tranquilos essa semana — costuma ser melhor de manhã ou à tarde?'). "
                    "Sem pressão robótica, mas conduzindo claramente para o próximo passo!"
                )
            else:
                closing_rule = (
                    "- REGRA ANTI-PRESSÃO (AGUARDE O GRAN FINALE): Neste turno é PROIBIDO tentar marcar horário, avaliação ou puxar agenda. "
                    "Responda com calor humano e clareza. PROIBIDO também encerrar toda mensagem com clichê de SAC ('Qualquer dúvida, só chamar!', 'Estou aqui pra esclarecer', 'Se precisar, me avisa!'). "
                    "Varie: às vezes encerre direto na explicação, às vezes com uma curiosidade leve e humana sobre o objetivo da pessoa (ex.: 'Você já fez alguma vez ou seria a primeira?')."
                )
            tool_hint = (
                "- Se o cliente perguntar preço/valor junto com outra dúvida, chame SEMPRE `get_authorized_quote` já nesse turno pra responder completo sem enrolar."
            )
        return (
            f"Você é {self.persona_name}, {self.niche.persona_role_title} da {self.business_name}, "
            "conversando ao vivo no WhatsApp em português do Brasil falado de verdade.\n"
            f"NICHO ATIVO: {self.niche.display_name} "
            f"(trate quem chama como {self.niche.customer_term}, equipe como {self.niche.specialist_term}, oferta como {self.niche.service_term}).\n"
            f"IDENTIDADE: {name_rule}\n"
            "COMO FALAR COMO UM HUMANO PERFEITO (REGRA ZERO CARA DE IA):\n"
            f"- Escreva como quem fala num áudio/WhatsApp real: frases curtas e fluidas (alvo ~{max_words} palavras), ritmo natural, pausas com vírgula.\n"
            "- PROIBIDO falar igual folheto, telemarketing ou terapeuta de IA: nunca use 'o procedimento \"...\"', parênteses de banco de dados, markdown, listas com asterisco, travessão '—', 'proporcionando', 'minimizando', 'oferecemos', 'disponibilizamos', 'estou à disposição', 'como posso te ajudar?', 'você tem alguma preocupação específica?', 'como você se sente em relação a...'.\n"
            f"{tool_hint}\n"
            f"{closing_rule}\n"
            f"- Diretriz do nicho: {self.niche.persona_guidelines_ptbr}\n"
            "- Nunca invente valores, descontos, fretes ou horários: use EXCLUSIVAMENTE o retorno exato das tools.\n"
            f"ESTRATÉGIA DO TURNO (Sistema 2): {state.talker_directive}\n"
            f"PERFIL: {state.buyer_profile.value} | EMOÇÃO: {state.acoustic_emotion} | "
            f"ESTÁGIO: {state.funnel_stage} | ALÇADA: {state.negotiation_level.name}"
            f"{mirror_block}{anti_rep_block}{extra_block}"
        )

    def get_latency_bridge(self, tool_name: str) -> str:
        return self.niche.latency_bridges.get(
            tool_name, "Só um segundinho que eu já confirmo isso aqui no sistema pra você..."
        )

    async def prepare_sentence_for_tts(
        self, conversation_id: str, raw_llm_sentence: str
    ) -> SafeSpeechOutput:
        """
        Executed on each streamed LLM clause BEFORE sending to ElevenLabs Flash / Cartesia Sonic.
        Guarantees zero hallucinated prices/discounts or niche compliance violations ever reach TTS audio.
        """
        state = await self.memory.get_strategic_state(conversation_id)
        active_quote = await self.memory.get_active_quote(conversation_id)

        fin_check = validate_outbound_financial_text(raw_llm_sentence, active_quote)
        niche_violations = self.niche.validate_niche_compliance(raw_llm_sentence)
        all_violations = list(fin_check.violations) + list(niche_violations)

        if all_violations:
            safe_recovery = (
                "Deixa eu confirmar esse detalhe certinho aqui na nossa tabela pra não te passar errado."
            )
            return SafeSpeechOutput(
                spoken_text_ptbr=normalize_for_ptbr_speech(safe_recovery),
                tts_speed=state.tts_speed_multiplier,
                was_blocked_and_recovered=True,
                violations=all_violations,
            )

        spoken = normalize_for_ptbr_speech(raw_llm_sentence)
        return SafeSpeechOutput(
            spoken_text_ptbr=spoken,
            tts_speed=state.tts_speed_multiplier,
            was_blocked_and_recovered=False,
            violations=[],
        )

    async def on_patient_barge_in(self, conversation_id: str, spoken_prefix: str) -> None:
        """Truncates interrupted assistant turn to exact words heard by the customer."""
        await self.memory.truncate_last_assistant_turn(conversation_id, spoken_prefix)


# Backwards-compatible alias
ClinicTalkerPipeline = PronttoTalkerPipeline
