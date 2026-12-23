from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

from packages.domain_clinic.models import BuyerProfile


@dataclass
class ConversationAuditRecord:
    conversation_id: str
    patient_id: str
    buyer_profile: BuyerProfile
    procedure_slug: str
    outcome: str  # 'BOOKED' | 'QUOTE_SENT' | 'LOST' | 'HANDOFF_HUMAN'
    detected_objections: List[str]
    winning_arguments: List[str]
    trust_score: float
    judge_notes: str
    audited_at: datetime = field(default_factory=datetime.now)


@dataclass
class PlaybookExperimentProposal:
    proposal_id: str
    buyer_profile: BuyerProfile
    objection: str
    recommended_argument: str
    observed_conversion_lift_pct: float
    sample_size: int
    requires_owner_approval: bool = True


class ConversionAuditJudge:
    """
    Fase 3 — Closed-Loop Commercial Intelligence (runs strictly offline / post-call).
    Correlates completed transcripts with real CRM outcomes (`BOOKED` vs `LOST`) to:
    1. Measure trust & objection-handling quality per conversation.
    2. Discover which arguments actually convert each aesthetic buyer profile.
    3. Emit controlled A/B playbook proposals requiring owner approval (prevents prompt drift!).
    """

    _ARGUMENT_SIGNALS: Dict[str, tuple] = {
        "ancoragem_naturalidade": ("natural", "anatomia", "sutil", "sem exager"),
        "produto_lacrado_original": ("lacrado", "original", "allergan", "galderma", "procedência"),
        "conforto_anestesico": ("anestésic", "pomada", "confort", "indolor"),
        "retorno_incluso": ("retorno", "revisão", "retoque"),
        "parcelamento_facilitado": ("sem juros", "parcel", "vezes"),
        "condicao_pix": ("pix", "à vista", "a vista"),
    }

    def __init__(self) -> None:
        self.audits: List[ConversationAuditRecord] = []

    def audit_conversation(
        self,
        conversation_id: str,
        patient_id: str,
        buyer_profile: BuyerProfile,
        procedure_slug: str,
        outcome: str,
        turns: List[Dict[str, str]],
        detected_objections: Optional[List[str]] = None,
    ) -> ConversationAuditRecord:
        assistant_text = " ".join(
            t["text"].lower() for t in turns if t.get("role") == "assistant"
        )
        user_text = " ".join(t["text"].lower() for t in turns if t.get("role") == "user")

        used_args = [
            arg_name
            for arg_name, kws in self._ARGUMENT_SIGNALS.items()
            if any(kw in assistant_text for kw in kws)
        ]

        # Estimate trust score based on positive confirmation signals + outcome
        positive_cues = sum(
            1 for cue in ("perfeito", "combinado", "fechado", "pode reservar", "adorei", "obrigada")
            if cue in user_text
        )
        negative_cues = sum(
            1 for cue in ("robô", "robo", "caro demais", "não quero", "desisto", "absurdo")
            if cue in user_text
        )
        base_trust = 0.85 if outcome == "BOOKED" else (0.55 if outcome == "QUOTE_SENT" else 0.30)
        trust = max(0.05, min(1.0, base_trust + 0.05 * positive_cues - 0.15 * negative_cues))

        notes = (
            f"Desfecho {outcome}; argumentos eficazes={used_args or ['nenhum']}; "
            f"confiança estimada={trust:.2f}."
        )
        record = ConversationAuditRecord(
            conversation_id=conversation_id,
            patient_id=patient_id,
            buyer_profile=buyer_profile,
            procedure_slug=procedure_slug,
            outcome=outcome,
            detected_objections=list(detected_objections or []),
            winning_arguments=used_args if outcome == "BOOKED" else [],
            trust_score=trust,
            judge_notes=notes,
        )
        self.audits.append(record)
        return record

    def generate_ab_playbook_proposals(
        self, min_samples: int = 3
    ) -> List[PlaybookExperimentProposal]:
        """
        Aggregates audited outcomes to propose winning arguments for A/B testing
        ONLY when statistical evidence meets `min_samples` (never mutates prompts blindly).
        """
        stats: Dict[tuple, Dict[str, int]] = {}
        for rec in self.audits:
            objections = rec.detected_objections or ["geral"]
            for obj in objections:
                for arg in rec.winning_arguments or ["sem_argumento_chave"]:
                    key = (rec.buyer_profile, obj, arg)
                    bucket = stats.setdefault(key, {"booked": 0, "total": 0})
                    bucket["total"] += 1
                    if rec.outcome == "BOOKED":
                        bucket["booked"] += 1

        proposals: List[PlaybookExperimentProposal] = []
        idx = 1
        for (profile, objection, arg), counts in stats.items():
            if arg == "sem_argumento_chave" or counts["total"] < min_samples:
                continue
            rate = counts["booked"] / counts["total"]
            if rate >= 0.65:
                proposals.append(
                    PlaybookExperimentProposal(
                        proposal_id=f"ab_{idx:03d}",
                        buyer_profile=profile,
                        objection=objection,
                        recommended_argument=arg,
                        observed_conversion_lift_pct=round(rate * 100.0, 1),
                        sample_size=counts["total"],
                        requires_owner_approval=True,
                    )
                )
                idx += 1
        return proposals
