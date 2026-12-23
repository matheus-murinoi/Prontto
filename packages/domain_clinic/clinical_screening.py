from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional

from .models import Procedure

# Clinical ethics & CRM/CRBM guardrail: block remote diagnosis or ml/unit prescription
_PROHIBITED_DIAGNOSIS_PATTERNS = [
    re.compile(r"\bvocê\s+precisa\s+de\s+\d+\s*(?:ml|mililitros|unidades)\b", re.IGNORECASE),
    re.compile(r"\bdiagn[óo]stico\s+(?:é|de)\b", re.IGNORECASE),
    re.compile(r"\bgaranto\s+(?:100\s*%|resultado\b)", re.IGNORECASE),
    re.compile(r"\bsome\s+(?:100\s*%|completamente|definitivamente)", re.IGNORECASE),
]

_CONTRAINDICATION_MESSAGES: Dict[str, str] = {
    "gestante": "Por segurança médica, esse procedimento não é realizado durante a gestação.",
    "lactante": "Durante a amamentação, a equipe médica evita esse ativo por precaução.",
    "roacutan_6m": "Para quem usou isotretinoína (Roacutan) nos últimos 6 meses, o laser fica contraindicado pelo risco de sensibilidade.",
    "pele_bronzeada": "Com a pele bronzeada recentemente, o laser tem risco de manchar — o ideal é aguardar a pele voltar ao tom natural.",
    "herpes_ativo": "Com lesão ativa de herpes, precisamos aguardar a cicatrização completa antes do preenchimento.",
    "marcapasso": "O ultrassom microfocado não é indicado para portadores de marcapasso.",
    "alergia_lidocaina": "Precisamos passar primeiro pela médica para definir um protocolo anestésico alternativo seguro.",
}


@dataclass
class ScreeningAnswers:
    pregnant: bool = False
    lactating: bool = False
    isotretinoin_last_6m: bool = False
    recently_tanned: bool = False
    active_herpes: bool = False
    has_pacemaker: bool = False
    lidocaine_allergy: bool = False
    has_prior_evaluation: bool = False
    upcoming_event_date: Optional[date] = None
    upcoming_event_name: Optional[str] = None

    def active_flags(self) -> List[str]:
        mapping = [
            (self.pregnant, "gestante"),
            (self.lactating, "lactante"),
            (self.isotretinoin_last_6m, "roacutan_6m"),
            (self.recently_tanned, "pele_bronzeada"),
            (self.active_herpes, "herpes_ativo"),
            (self.has_pacemaker, "marcapasso"),
            (self.lidocaine_allergy, "alergia_lidocaina"),
        ]
        return [flag for is_set, flag in mapping if is_set]


@dataclass
class ScreeningResult:
    eligible: bool
    blockers: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    recommended_alternative_slug: Optional[str] = None
    requires_evaluation_first: bool = False


class ClinicalSafetyScreener:
    """Deterministic clinical triage executed before promising any procedure slot."""

    def __init__(self, procedures: Dict[str, Procedure]) -> None:
        self.procedures = procedures

    def evaluate(
        self,
        procedure_slug: str,
        answers: ScreeningAnswers,
        intended_procedure_date: date,
    ) -> ScreeningResult:
        if procedure_slug not in self.procedures:
            raise ValueError(f"Procedimento desconhecido: {procedure_slug}")

        proc = self.procedures[procedure_slug]
        blockers: List[str] = []
        warnings: List[str] = []
        recommended_alt: Optional[str] = None

        # 1. Hard contraindications
        patient_flags = set(answers.active_flags())
        for contra in proc.contraindications:
            if contra in patient_flags:
                blockers.append(
                    _CONTRAINDICATION_MESSAGES.get(
                        contra, f"Contraindicação identificada: {contra}."
                    )
                )

        # 2. Prior evaluation requirement
        requires_eval = proc.requires_prior_eval and not answers.has_prior_evaluation
        if requires_eval:
            recommended_alt = "avaliacao-estrategica"
            warnings.append(
                f"Para {proc.name}, a especialista realiza uma avaliação presencial rápida primeiro para definir o plano seguro."
            )

        # 3. Pre-event safety margin (bruising / swelling window before wedding, trip, graduation)
        if answers.upcoming_event_date is not None and proc.min_days_before_event > 0:
            days_until_event = (answers.upcoming_event_date - intended_procedure_date).days
            if 0 <= days_until_event < proc.min_days_before_event:
                event_label = answers.upcoming_event_name or "seu evento"
                blockers.append(
                    f"Como {event_label} está a {days_until_event} dias, não indicamos fazer {proc.name} "
                    f"com menos de {proc.min_days_before_event} dias de antecedência pelo risco de leve inchaço ou roxinho."
                )
                recommended_alt = "avaliacao-estrategica"

        if blockers and recommended_alt is None:
            recommended_alt = "avaliacao-estrategica"

        return ScreeningResult(
            eligible=len(blockers) == 0 and not requires_eval,
            blockers=blockers,
            warnings=warnings,
            recommended_alternative_slug=recommended_alt,
            requires_evaluation_first=requires_eval,
        )

    @staticmethod
    def validate_photo_or_clinical_reply(text: str) -> List[str]:
        """Prevents AI from issuing remote diagnoses, exact ml prescriptions, or 100% guarantees."""
        violations: List[str] = []
        for pattern in _PROHIBITED_DIAGNOSIS_PATTERNS:
            if pattern.search(text):
                violations.append(f"Violação de diretriz clínica/CFM detectada: '{pattern.pattern}'")
        return violations
