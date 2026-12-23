from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, Sequence, Set


@dataclass
class SpeakerVerificationResult:
    authorized: bool
    wa_id: str
    cosine_score: float
    reason: str


class VoiceBiometryVerifier:
    """
    Two-factor voice security gate for Modo Gestor:
    1. Sender `wa_id` must be on the clinic owner whitelist.
    2. Speaker embedding (ECAPA-TDNN / SpeechBrain) cosine similarity must meet threshold (>= 0.82).
    """

    def __init__(
        self,
        whitelist_wa_ids: Set[str],
        enrolled_embeddings: Optional[Dict[str, Sequence[float]]] = None,
        threshold: float = 0.82,
    ) -> None:
        self.whitelist_wa_ids = set(whitelist_wa_ids)
        self.enrolled_embeddings: Dict[str, Sequence[float]] = dict(enrolled_embeddings or {})
        self.threshold = threshold

    @staticmethod
    def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
        if len(a) != len(b) or not a:
            return 0.0
        dot = sum(x * y for x, y in zip(a, b))
        norm_a = math.sqrt(sum(x * x for x in a))
        norm_b = math.sqrt(sum(y * y for y in b))
        if norm_a == 0.0 or norm_b == 0.0:
            return 0.0
        return dot / (norm_a * norm_b)

    def verify(self, wa_id: str, probe_embedding: Sequence[float]) -> SpeakerVerificationResult:
        if wa_id not in self.whitelist_wa_ids:
            return SpeakerVerificationResult(
                authorized=False,
                wa_id=wa_id,
                cosine_score=0.0,
                reason="Número fora da whitelist de gestores da clínica.",
            )

        enrolled = self.enrolled_embeddings.get(wa_id)
        if enrolled is None:
            return SpeakerVerificationResult(
                authorized=False,
                wa_id=wa_id,
                cosine_score=0.0,
                reason="Voz da gestora ainda não cadastrada no cofre biométrico.",
            )

        score = self.cosine_similarity(enrolled, probe_embedding)
        if score < self.threshold:
            return SpeakerVerificationResult(
                authorized=False,
                wa_id=wa_id,
                cosine_score=score,
                reason=f"Score biométrico ({score:.2f}) abaixo do mínimo de segurança ({self.threshold:.2f}).",
            )

        return SpeakerVerificationResult(
            authorized=True,
            wa_id=wa_id,
            cosine_score=score,
            reason="Gestora autenticada com sucesso.",
        )


from typing import Optional  # kept explicit for Python 3.9 annotations runtime safety
