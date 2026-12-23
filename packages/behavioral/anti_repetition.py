from __future__ import annotations

import re
from typing import Dict, List, Sequence, Set, Tuple

# Robotic corporate / brochure tells that instantly expose an AI in Brazilian Portuguese
_ROBOTIC_REPLACEMENTS: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"\bO procedimento\s+[“\"]([^”\"]+)[”\"]", re.IGNORECASE), r"\1"),
    (re.compile(r"\s*\((?![^)]*(?:R\$|dias?|úteis|uteis|cm|tam\.?|parcela|grátis|gratis|sem juros))[^)]{3,35}\)", re.IGNORECASE), ""),  # strip DB parenthetical specs like "(Terço Superior)" without eating totals/sizes/shipping
    (re.compile(r"\bproporcionando\b", re.IGNORECASE), "trazendo"),
    (re.compile(r"\bminimizando\b", re.IGNORECASE), "reduzindo bem"),
    (re.compile(r"\butiliza\s+uma\b", re.IGNORECASE), "usa uma"),
    (re.compile(r"\boferecemos\b", re.IGNORECASE), "a gente faz"),
    (re.compile(r"\bdisponibilizamos\b", re.IGNORECASE), "a gente tem"),
    (re.compile(r"\bestou à disposição\.?", re.IGNORECASE), ""),
    (re.compile(r"\bcaso tenha mais dúvidas[^.!?]*[.!?]?", re.IGNORECASE), ""),
    (re.compile(r"\bcomo posso (?:te )?ajudar[^.!?]*[.!?]?", re.IGNORECASE), "Me conta o que você tá querendo resolver primeiro?"),
    (re.compile(r"\b(?:qualquer (?:outra )?(?:dúvida|duvida|curiosidade)[^.!?]*[.!?]?)\s*$", re.IGNORECASE), ""),
    (re.compile(r"\b(?:estou|tô|to) aqui pra (?:te )?(?:tirar|esclarecer)[^.!?]*[.!?]?\s*$", re.IGNORECASE), ""),
    (re.compile(r"\bse precisar,?\s*(?:é só chamar|me avisa|pode chamar|tô por aqui)[.!?]?\s*$", re.IGNORECASE), ""),
    (re.compile(r"\*\*([^*]+)\*\*"), r"\1"),  # strip ChatGPT-style **bold** markdown
    (re.compile(r"\s*—\s*"), ", "),
]

# Detects pushy/premature scheduling CTAs so they NEVER leak before the Gran Finale window
_BOOKING_CTA_PATTERNS: List[re.Pattern] = [
    re.compile(
        r"\b(?:quer|quiser|vamos|gostaria de|que tal|pensou em|pensa em|topa|podemos|posso|prefere|preferir)\b[^.!?]{0,45}\b(?:marcar|agendar|reservar|olho um horário|olho um horario|vejo um horário|vejo um horario|ver um horário|ver um horario|ver horários|ver horarios|ver uma vaga|encaixar um horário|encaixar um horario|avaliação|avaliacao|consulta|visita)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:como você se sente|como voce se sente|o que acha)\b[^.!?]{0,45}\b(?:marcar|agendar|avaliação|avaliacao|horário|horario|visita|consulta)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:quer que eu|posso|se quiser)\b[^.!?]{0,40}\b(?:veja|ver|olhe|olho|olhar|confira|conferir|separe|separar|reserve|reservar)\b[^.!?]{0,40}\b(?:horário|horario|horários|horarios|agenda|vaga|vagas|dia|dias)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:quer|vamos|gostaria de|que tal|topa)\b[^.!?]{0,40}\b(?:fechar o pedido|finalizar a compra|finalizar agora|fechar agora|garantir agora|reservar agora)\b",
        re.IGNORECASE,
    ),
]

_RECOVERY_POOLS: Dict[str, List[str]] = {
    "financial_guardrail": [
        "Peraí que eu vou conferir esse valor certinho aqui na tabela pra não te passar errado, tá?",
        "Deixa eu só validar essa condição aqui com o sistema da equipe rapidinho pra te dar o número exato.",
        "Só um instante que eu confirmo essa condição aqui pra garantir que não falo nada desatualizado pra você.",
        "Vou dar uma olhada rápida aqui na tabela atualizada pra te passar tudo certinho, sem chute.",
        "Me dá um segundinho que eu checo a condição liberada hoje aqui no sistema pra você.",
        "Prefiro confirmar esse valor certinho aqui no painel antes de te falar, já te passo exato.",
    ],
    "compliance_guardrail": [
        "Cada caso tem um detalhe diferente, então a melhor forma de te orientar com segurança é olhando isso certinho com o especialista.",
        "Pra não te passar nada no chute, o ideal é o especialista avaliar seu caso certinho pessoalmente, aí a gente define o melhor caminho.",
        "Eu prefiro ser bem transparente contigo: essa avaliação mais detalhada só o especialista consegue fechar com segurança ao vivo.",
        "Como cada pessoa responde de um jeito, a equipe sempre analisa isso certinho na avaliação antes de cravar qualquer detalhe.",
    ],
    "empty_fallback": [
        "Opa, cortou um pedacinho aqui pra mim — pode me falar de novo?",
        "Acabei não pegando certinho o final, me repete rapidinho?",
        "Desculpa, deu uma falhada aqui — o que você tinha comentado?",
    ],
}


def _word_tokens(text: str) -> List[str]:
    return re.findall(r"[a-zà-ú0-9]+", text.lower())


def _bigrams(tokens: Sequence[str]) -> Set[Tuple[str, str]]:
    if len(tokens) < 2:
        return set()
    return {(tokens[i], tokens[i + 1]) for i in range(len(tokens) - 1)}


class AntiRepetitionEngine:
    """
    Guarantees the attendant NEVER repeats the same message, opening phrase, or canned fallback.
    1. Extracts previously used openings so the Talker prompt explicitly bans them.
    2. Detects lexical / bigram similarity against prior assistant turns before sending.
    3. Provides non-repeating human recovery pools when guardrails intervene.
    4. Strips brochure/database AI tells from Brazilian Portuguese replies.
    """

    def __init__(self, similarity_threshold: float = 0.48) -> None:
        self.similarity_threshold = similarity_threshold
        self._recovery_cursor: Dict[str, int] = {}

    @staticmethod
    def extract_forbidden_openings(previous_assistant_turns: Sequence[str], limit: int = 6) -> List[str]:
        openings: List[str] = []
        seen: Set[str] = set()
        for msg in previous_assistant_turns[-limit:]:
            tokens = _word_tokens(msg)
            if not tokens:
                continue
            prefix = " ".join(tokens[:3])
            if prefix not in seen:
                seen.add(prefix)
                openings.append(prefix)
        return openings

    def is_repetitive(
        self, candidate: str, previous_assistant_turns: Sequence[str]
    ) -> Tuple[bool, str]:
        cand_clean = candidate.strip().lower()
        cand_tokens = _word_tokens(cand_clean)
        if not cand_tokens or not previous_assistant_turns:
            return False, ""

        cand_prefix = " ".join(cand_tokens[:3])
        cand_bi = _bigrams(cand_tokens)

        for idx, prev in enumerate(previous_assistant_turns[-6:]):
            prev_clean = prev.strip().lower()
            if cand_clean == prev_clean:
                return True, f"exact_match_turn_{idx}"

            prev_tokens = _word_tokens(prev_clean)
            if not prev_tokens:
                continue

            # Same opening 3 words in consecutive or recent turns sounds robotic
            if len(cand_tokens) >= 3 and cand_prefix == " ".join(prev_tokens[:3]):
                return True, f"repeated_opening:'{cand_prefix}'"

            # Bigram Jaccard overlap catches paraphrased near-duplicates
            prev_bi = _bigrams(prev_tokens)
            if cand_bi and prev_bi:
                jaccard = len(cand_bi & prev_bi) / len(cand_bi | prev_bi)
                if jaccard >= self.similarity_threshold:
                    return True, f"high_bigram_overlap:{jaccard:.2f}"

        return False, ""

    def pick_non_repeating_recovery(
        self,
        category: str,
        previous_assistant_turns: Sequence[str],
        conversation_id: str = "default",
    ) -> str:
        pool = _RECOVERY_POOLS.get(category) or _RECOVERY_POOLS["financial_guardrail"]
        used_lower = {t.strip().lower() for t in previous_assistant_turns}
        cursor_key = f"{conversation_id}:{category}"
        start = self._recovery_cursor.get(cursor_key, 0)

        for offset in range(len(pool)):
            idx = (start + offset) % len(pool)
            candidate = pool[idx]
            if candidate.strip().lower() not in used_lower:
                self._recovery_cursor[cursor_key] = (idx + 1) % len(pool)
                return candidate

        # If every pool variant was already exhausted, vary dynamically with subtle suffix
        chosen = pool[start % len(pool)]
        self._recovery_cursor[cursor_key] = (start + 1) % len(pool)
        return f"Olha, {chosen[0].lower()}{chosen[1:]}"

    @staticmethod
    def humanize_spoken_ptbr(text: str) -> str:
        """Removes brochure/DB phrasing tells while preserving exact monetary values and slots."""
        result = text.strip()
        # Normalize non-breaking spaces that some LLMs put after R$
        result = result.replace("\u202f", " ").replace("\u00a0", " ")
        for pattern, repl in _ROBOTIC_REPLACEMENTS:
            result = pattern.sub(repl, result)
        result = re.sub(r"\s{2,}", " ", result).strip()
        # Clean stray punctuation artifacts like " ," or ".."
        result = re.sub(r"\s+([,.!?])", r"\1", result)
        return result

    @staticmethod
    def detects_booking_push(text: str) -> bool:
        """Returns True if the reply contains an invitation/push to schedule, book, or mark an evaluation."""
        return any(p.search(text) for p in _BOOKING_CTA_PATTERNS)

    @classmethod
    def strip_premature_booking_cta(cls, text: str) -> Tuple[str, bool]:
        """
        If the LLM prematurely appended a booking/evaluation CTA sentence when NOT in the
        Gran Finale window, cleanly removes ONLY the pushy sentence(s) while preserving the
        substantive human answer. Returns `(cleaned_text, was_modified)`.
        """
        if not cls.detects_booking_push(text):
            return text, False

        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]
        kept = [s for s in sentences if not cls.detects_booking_push(s)]
        if kept and len(" ".join(kept)) >= 20:
            return " ".join(kept).strip(), True
        # Entire message was a booking push; return empty string so orchestrator triggers clean rewrite
        return "", True
