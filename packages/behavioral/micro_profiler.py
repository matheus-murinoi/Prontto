from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

_INFORMAL_MARKERS = {
    "vc", "vcs", "tb", "tbm", "td", "qto", "qt", "pq", "blz", "obg", "obgd", "vlw",
    "pra", "pro", "ta", "tá", "to", "tô", "ne", "né", "eh", "q", "msg", "zap",
    "amiga", "amigo", "cara", "mano", "show", "top", "massa", "salgado", "rs", "kkk", "haha",
}
_FORMAL_MARKERS = {
    "senhor", "senhora", "prezado", "prezada", "gostaria", "poderia", "informações",
    "informacoes", "orçamento", "orcamento", "atenciosamente", "cordialmente",
    "disponibilidade", "procedimento", "agendamento", "gentileza", "por obséquio",
}
_HESITATION_MARKERS = (
    "...", "será", "sera", "acho que", "sei lá", "sei la", "não sei", "nao sei",
    "talvez", "tenho medo", "medo", "receio", "fica estranho", "fica artificial",
    "dói", "doi", "doer", "agulha", "insegura", "inseguro", "preocupada", "preocupado",
    "vou pensar", "depois vejo", "estou na dúvida", "estou na duvida",
)
_BUYING_WORDS = {
    "hoje", "hj", "amanhã", "amanha", "horário", "horario", "vaga", "vagas",
    "agendar", "marcar", "reservar", "fechado", "fechar", "pix", "cartão", "cartao",
    "endereço", "endereco", "qto", "quanto", "valor", "valores", "preço", "preco",
    "custa", "parcela", "parcelar", "parcelamento",
    # E-commerce / Cabide Livre buying cues
    "cep", "frete", "envio", "sacola", "comprar", "levar", "pagar", "link", "motoboy", "retirar", "retirada",
}
_BUYING_PHRASES = (
    "essa semana", "próxima semana", "proxima semana",
    "como pago", "como compro", "onde fica", "quero fazer", "quero essa", "quero esse",
    "vou levar", "quero levar", "tem vaga", "posso ir", "manda o link", "fechar pedido",
)
_EXPLICIT_BOOKING_PHRASES = (
    "agendar", "marcar", "horário", "horario", "horários", "horarios",
    "tem vaga", "vagas", "reservar", "quero fechar", "bora fechar", "vamos fechar",
    "fechado", "posso ir", "como faço pra agendar", "como faco pra agendar",
    "agenda livre", "atende amanhã", "atende amanha", "marcar avaliação", "marcar avaliacao",
    # Explicit e-commerce purchase / checkout / shipping triggers
    "quero essa", "quero esse", "vou levar", "quero levar", "quero comprar",
    "como faço pra comprar", "como faco pra comprar", "finalizar pedido", "fechar pedido",
    "pode reservar", "manda o pix", "manda o link", "pagar agora", "meu cep",
)
_POSITIVE_RAPPORT_MARKERS = (
    "gostei", "adorei", "legal", "interessante", "entendi", "faz sentido",
    "perfeito", "ótimo", "otimo", "maravilha", "show", "que bom", "tranquilo",
    "confiança", "confianca", "aliviada", "aliviado", "alívio", "alivio",
    "curti", "combinado", "beleza", "blz", "massa", "top", "amei", "excelente",
)
_AI_SUSPICION_MARKERS = (
    "é robô", "e robo", "é um robô", "e um robo", "é ia", "e ia",
    "inteligência artificial", "inteligencia artificial", "você é bot", "voce e bot",
    "atendimento automático", "atendimento automatico", "parece robô", "parece robo",
    "falar com humano", "pessoa real", "atendente humano",
)
_NAME_PATTERNS = [
    re.compile(r"\b(?:meu nome é|meu nome e|me chamo|aqui é a|aqui é o|aqui e a|aqui e o|sou a|sou o)\s+([A-ZÀ-Úa-zà-ú]{2,20})\b", re.IGNORECASE),
]
_STOP_NAMES = {
    "clinica", "clínica", "empresa", "cliente", "paciente", "novo", "nova", "muito",
    "interessado", "interessada", "aqui", "agora", "hoje", "dono", "dona",
}


@dataclass
class CustomerBehavioralSnapshot:
    conversation_id: str
    turn_count: int = 0
    last_user_msg_epoch: Optional[float] = None
    last_gap_seconds: Optional[float] = None
    avg_gap_seconds: Optional[float] = None
    gap_history: List[float] = field(default_factory=list)
    pace_label: str = "equilibrado"  # impulsivo_urgente | engajado_fluido | reflexivo_comparando | retorno_tardio
    avg_words_per_turn: float = 0.0
    burst_count_last_turn: int = 1
    formality_score: float = 0.45    # 0.0 super informal .. 1.0 executivo/formal
    hesitation_score: float = 0.0    # 0.0 .. 1.0
    buying_readiness_score: float = 0.2  # 0.0 .. 1.0
    uses_emojis: bool = False
    ai_suspicion_detected: bool = False
    extracted_customer_name: Optional[str] = None
    personality_archetype: str = "Explorando com calma"
    mirroring_instruction: str = ""
    recommended_tts_speed: float = 1.0
    recommended_max_words: int = 24
    # Closing timing & "Gran Finale" state
    trust_momentum: float = 0.35          # 0.0 .. 1.0 built organically across turns
    explicit_scheduling_asked: bool = False
    last_booking_invite_turn: Optional[int] = None
    booking_invites_sent: int = 0
    closing_window: str = "escuta_e_rapport"  # escuta_e_rapport | quebra_objecao_sem_pressao | resfriamento_pos_convite | gran_finale
    closing_directive: str = ""


class CustomerMicroSignalAnalyzer:
    """
    Real-time psycholinguistic + temporal analyzer (<2ms per turn).
    Tracks every lexical clue, punctuation cue, message fragmentation, and EXACT time gap
    between messages so the agent adapts tone, vocabulary, pace, and persuasion live.
    """

    def __init__(self) -> None:
        self._profiles: Dict[str, CustomerBehavioralSnapshot] = {}

    def get_snapshot(self, conversation_id: str) -> CustomerBehavioralSnapshot:
        if conversation_id not in self._profiles:
            self._profiles[conversation_id] = CustomerBehavioralSnapshot(
                conversation_id=conversation_id
            )
        return self._profiles[conversation_id]

    def analyze_message(
        self,
        conversation_id: str,
        text: str,
        chunks_in_burst: int = 1,
        now_epoch: Optional[float] = None,
        explicit_gap_seconds: Optional[float] = None,
    ) -> CustomerBehavioralSnapshot:
        snap = self.get_snapshot(conversation_id)
        ts = now_epoch if now_epoch is not None else time.time()

        # 1. Exact inter-message temporal gap analysis
        gap: Optional[float] = None
        if explicit_gap_seconds is not None and explicit_gap_seconds >= 0:
            gap = round(float(explicit_gap_seconds), 2)
        elif snap.last_user_msg_epoch is not None:
            gap = round(max(0.0, ts - snap.last_user_msg_epoch), 2)

        snap.last_user_msg_epoch = ts
        snap.turn_count += 1
        snap.burst_count_last_turn = max(1, chunks_in_burst)

        if gap is not None:
            snap.last_gap_seconds = gap
            snap.gap_history.append(gap)
            if len(snap.gap_history) > 10:
                snap.gap_history = snap.gap_history[-10:]
            snap.avg_gap_seconds = round(sum(snap.gap_history) / len(snap.gap_history), 2)

        # 2. Lexical, punctuation & formality signals
        raw = text.strip()
        lower = raw.lower()
        words = re.findall(r"[a-zà-ú0-9]+", lower)
        word_count = len(words)
        snap.avg_words_per_turn = round(
            ((snap.avg_words_per_turn * (snap.turn_count - 1)) + word_count) / snap.turn_count, 1
        )

        informal_hits = sum(1 for w in words if w in _INFORMAL_MARKERS)
        formal_hits = sum(1 for w in words if w in _FORMAL_MARKERS)
        has_emoji = bool(re.search(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", raw))
        if has_emoji:
            snap.uses_emojis = True

        turn_formality = 0.45
        turn_formality -= min(0.35, informal_hits * 0.12)
        turn_formality += min(0.35, formal_hits * 0.14)
        if word_count >= 25 and any(p in raw for p in (",", ".", ";")):
            turn_formality += 0.12
        if chunks_in_burst >= 3 or (word_count <= 5 and raw == lower):
            turn_formality -= 0.10
        if has_emoji:
            turn_formality -= 0.08
        turn_formality = max(0.05, min(0.95, turn_formality))
        # Adapt immediately on turn 1, then smooth running average on subsequent turns
        if snap.turn_count == 1:
            snap.formality_score = round(turn_formality, 2)
        else:
            snap.formality_score = round(0.4 * snap.formality_score + 0.6 * turn_formality, 2)

        # 3. Hesitation, buying readiness & AI suspicion detection
        hes_hits = sum(1 for m in _HESITATION_MARKERS if m in lower)
        positive_hits = sum(1 for m in _POSITIVE_RAPPORT_MARKERS if m in lower)
        unique_words = set(words)
        buy_hits = sum(1 for w in unique_words if w in _BUYING_WORDS) + sum(
            1 for p in _BUYING_PHRASES if p in lower
        )
        if raw.count("?") >= 2:
            hes_hits += 1

        turn_hes = min(1.0, hes_hits * 0.32 + (0.18 if (gap is not None and 25 <= gap <= 180) else 0.0))
        hes_decay = 0.30 if (positive_hits > 0 and hes_hits == 0) else 0.65
        snap.hesitation_score = round(max(turn_hes, snap.hesitation_score * hes_decay), 2)

        urgency_boost = 0.12 if ((gap is not None and gap < 6) or chunks_in_burst >= 3) else 0.0
        rapport_buy_boost = 0.14 if (positive_hits > 0 and snap.turn_count >= 2) else 0.0
        turn_buy = min(1.0, 0.15 + buy_hits * 0.24 + urgency_boost + rapport_buy_boost)
        snap.buying_readiness_score = round(min(1.0, max(turn_buy, snap.buying_readiness_score * 0.85)), 2)

        snap.ai_suspicion_detected = any(m in lower for m in _AI_SUSPICION_MARKERS)
        has_cep = bool(re.search(r"\b\d{5}-?\d{3}\b", raw))
        snap.explicit_scheduling_asked = has_cep or any(m in lower for m in _EXPLICIT_BOOKING_PHRASES)

        # 3.5 Track organic trust momentum across turns
        trust_delta = 0.0
        if positive_hits > 0:
            trust_delta += min(0.34, positive_hits * 0.17)
        if snap.turn_count >= 2 and gap is not None and 1.5 <= gap <= 30.0:
            trust_delta += 0.10
        if snap.explicit_scheduling_asked:
            trust_delta += 0.25
        if hes_hits > 0:
            trust_delta -= min(0.06, hes_hits * 0.02)
        if snap.ai_suspicion_detected:
            trust_delta -= 0.25
        snap.trust_momentum = round(max(0.15, min(1.0, snap.trust_momentum + trust_delta)), 2)

        # 4. Customer name extraction (never confuses with attendant persona name)
        if not snap.extracted_customer_name:
            for pat in _NAME_PATTERNS:
                m = pat.search(raw)
                if m:
                    candidate = m.group(1).strip()
                    if candidate.lower() not in _STOP_NAMES:
                        snap.extracted_customer_name = candidate.capitalize()
                        break

        # 5. Classify temporal pace
        if gap is None:
            snap.pace_label = "impulsivo_urgente" if chunks_in_burst >= 3 else "engajado_fluido"
        elif gap < 5.0 or chunks_in_burst >= 3:
            snap.pace_label = "impulsivo_urgente"
        elif gap <= 25.0:
            snap.pace_label = "engajado_fluido"
        elif gap <= 180.0:
            snap.pace_label = "reflexivo_comparando"
        else:
            snap.pace_label = "retorno_tardio"

        # 6. Synthesize archetype + live linguistic mirroring & TTS pacing directives
        if snap.hesitation_score >= 0.55:
            snap.personality_archetype = "Cauteloso & Emocional"
            snap.recommended_tts_speed = 0.94
            snap.recommended_max_words = 26
        elif snap.buying_readiness_score >= 0.70 and snap.pace_label == "impulsivo_urgente":
            snap.personality_archetype = "Pronto para Fechar (Rápido)"
            snap.recommended_tts_speed = 1.05
            snap.recommended_max_words = 18
        elif snap.formality_score >= 0.68:
            snap.personality_archetype = "Analítico & Exigente"
            snap.recommended_tts_speed = 0.99
            snap.recommended_max_words = 28
        elif snap.pace_label == "impulsivo_urgente":
            snap.personality_archetype = "Prático & Apressado"
            snap.recommended_tts_speed = 1.05
            snap.recommended_max_words = 16
        elif snap.formality_score <= 0.34:
            snap.personality_archetype = "Descontraído & Comunicativo"
            snap.recommended_tts_speed = 1.02
            snap.recommended_max_words = 22
        else:
            snap.personality_archetype = "Equilibrado & Curioso"
            snap.recommended_tts_speed = 1.0
            snap.recommended_max_words = 22

        # Build crisp mirroring instruction injected straight into System 1 Talker
        tone_parts: List[str] = []
        if snap.formality_score <= 0.36:
            tone_parts.append(
                "Espelhe o estilo bem à vontade do cliente: fale com naturalidade de WhatsApp brasileiro ('pra', 'tá', 'olha', 'certinho'), sem palavras formais."
            )
        elif snap.formality_score >= 0.68:
            tone_parts.append(
                "Cliente tem perfil mais formal/exigente: fale de forma natural, segura e elegante, com clareza técnica, sem gírias soltas como 'amiga' ou 'top'."
            )
        else:
            tone_parts.append(
                "Use português falado brasileiro leve e humano (como uma consultora experiente mandando áudio/mensagem no WhatsApp), zero tom de telemarketing."
            )

        if snap.pace_label == "impulsivo_urgente":
            tone_parts.append("Cliente respondeu muito rápido/em rajada: seja bem objetiva (1 frase direta, sem rodeios).")
        elif snap.pace_label == "reflexivo_comparando":
            tone_parts.append(
                f"Cliente levou {int(gap or 0)}s para responder (está ponderando/comparando): passe segurança concreta sem pressionar fechamento."
            )
        elif snap.pace_label == "retorno_tardio":
            tone_parts.append("Cliente voltou após pausa longa: retome com leveza e naturalidade sem cobrar resposta.")

        if snap.hesitation_score >= 0.50:
            tone_parts.append("Há sinais claros de hesitação/receio nas palavras: acolha genuinamente antes de propor próximo passo.")
        if snap.ai_suspicion_detected:
            tone_parts.append(
                "O cliente demonstrou desconfiança sobre atendimento automático: responda com leveza, calor humano e foco prático no que ele precisa, sem discurso defensivo ou robótico."
            )

        snap.mirroring_instruction = " ".join(tone_parts)

        # 7. Compute optimal closing window ("Gran Finale") — NEVER spam scheduling CTAs!
        in_cooldown = (
            snap.last_booking_invite_turn is not None
            and (snap.turn_count - snap.last_booking_invite_turn) < 3
        )
        if snap.explicit_scheduling_asked:
            snap.closing_window = "gran_finale"
            snap.closing_directive = (
                "GRAN FINALE (pedido direto): o cliente sinalizou vontade real de agendar/ver horários. "
                "Agora sim, conduza para o fechamento com naturalidade e objetividade."
            )
        elif snap.ai_suspicion_detected:
            snap.closing_window = "escuta_e_rapport"
            snap.closing_directive = (
                "PROIBIDO falar de agendamento, horário ou avaliação neste turno. "
                "Apenas converse com leveza humana e foque na dúvida real do cliente."
            )
        elif snap.hesitation_score >= 0.45 or snap.pace_label == "reflexivo_comparando":
            snap.closing_window = "quebra_objecao_sem_pressao"
            snap.closing_directive = (
                "PROIBIDO empurrar agendamento, horário ou avaliação agora: o cliente ainda está receoso/ponderando. "
                "Acolha e esclareça com segurança concreta, sem pressionar nem encerrar perguntando se quer marcar."
            )
        elif in_cooldown:
            snap.closing_window = "resfriamento_pos_convite"
            snap.closing_directive = (
                "PROIBIDO insistir em agendamento/horário/avaliação neste turno (você já convidou recentemente). "
                "Deixe o cliente respirar, responda com naturalidade e mantenha a conversa fluida sem cobrar fechamento."
            )
        elif (
            snap.turn_count >= 2
            and snap.buying_readiness_score >= 0.62
            and snap.trust_momentum >= 0.58
            and snap.hesitation_score <= 0.35
        ):
            snap.closing_window = "gran_finale"
            snap.closing_directive = (
                "GRAN FINALE (momento comportamental ideal): confiança alta, hesitação resolvida e prontidão de compra madura. "
                "Agora sim, faça um convite natural, leve e elegante para dar o próximo passo (sem tom robótico ou apressado)."
            )
        else:
            snap.closing_window = "escuta_e_rapport"
            snap.closing_directive = (
                "PROIBIDO tentar marcar horário ou empurrar avaliação neste turno. "
                "Responda à dúvida com naturalidade humana; se fizer sentido, faça no máximo uma pergunta leve sobre o objetivo ou rotina do cliente (ou apenas conclua de forma acolhedora sem pergunta)."
            )

        return snap

    def record_assistant_turn(
        self, conversation_id: str, invited_booking: bool
    ) -> CustomerBehavioralSnapshot:
        """Records whether the assistant made a closing/booking invite so cooldown prevents nagging."""
        snap = self.get_snapshot(conversation_id)
        if invited_booking:
            snap.last_booking_invite_turn = snap.turn_count
            snap.booking_invites_sent += 1
        return snap
