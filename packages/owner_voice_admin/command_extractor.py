from __future__ import annotations

import copy
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

from packages.domain_clinic.models import Procedure
from packages.memory.patient_graph import BiTemporalKnowledgeStore


@dataclass
class PriceUpdatePatch:
    procedure_slug: str
    new_base_price_cents: Optional[int] = None
    new_max_pix_discount_bps: Optional[int] = None
    new_deposit_cents: Optional[int] = None


@dataclass
class ProcedureRulePatch:
    procedure_slug: str
    new_active_exec_min: Optional[int] = None
    new_followup_days_min: Optional[int] = None
    new_followup_days_max: Optional[int] = None


@dataclass
class KnowledgePatch:
    topic: str
    content: str
    tags: List[str] = field(default_factory=list)


@dataclass
class PendingOwnerDiff:
    diff_id: str
    owner_wa_id: str
    biometry_score: float
    raw_transcript: str
    price_patches: List[PriceUpdatePatch] = field(default_factory=list)
    rule_patches: List[ProcedureRulePatch] = field(default_factory=list)
    knowledge_patches: List[KnowledgePatch] = field(default_factory=list)
    summary_ptbr: str = ""
    status: str = "PENDING_CONFIRMATION"  # PENDING_CONFIRMATION | APPLIED | REJECTED | ROLLED_BACK
    applied_at: Optional[datetime] = None


class OwnerVoiceAdminService:
    """
    Transactional pipeline for learning by voice command (Modo Gestor):
    1. Receives structured patches extracted by the Extractor LLM (Claude Sonnet / GPT-4.1).
    2. Validates constraints (no negative prices, discount <= 30% safety cap, valid procedure slugs).
    3. Builds clear pt-BR read-back summary for voice or 1-tap WhatsApp button confirmation.
    4. Applies atomically on explicit confirmation and retains snapshot for 1-click rollback.
    """

    MAX_HARD_SAFETY_DISCOUNT_BPS = 3000  # 30% circuit breaker against transcription typos

    def __init__(
        self,
        procedures: Dict[str, Procedure],
        knowledge_store: BiTemporalKnowledgeStore,
    ) -> None:
        self.procedures = procedures
        self.knowledge_store = knowledge_store
        self.pending_diffs: Dict[str, PendingOwnerDiff] = {}
        self._rollback_snapshots: Dict[str, Dict[str, Procedure]] = {}

    def propose_update(
        self,
        owner_wa_id: str,
        biometry_score: float,
        raw_transcript: str,
        price_patches: Optional[List[PriceUpdatePatch]] = None,
        rule_patches: Optional[List[ProcedureRulePatch]] = None,
        knowledge_patches: Optional[List[KnowledgePatch]] = None,
    ) -> PendingOwnerDiff:
        p_patches = list(price_patches or [])
        r_patches = list(rule_patches or [])
        k_patches = list(knowledge_patches or [])

        summary_lines: List[str] = []

        for patch in p_patches:
            if patch.procedure_slug not in self.procedures:
                raise ValueError(f"Procedimento inexistente: {patch.procedure_slug}")
            proc = self.procedures[patch.procedure_slug]
            if patch.new_base_price_cents is not None:
                if patch.new_base_price_cents <= 0:
                    raise ValueError("Preço precisa ser maior que zero.")
                summary_lines.append(
                    f"• {proc.name}: valor tabela para R$ {patch.new_base_price_cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                )
            if patch.new_max_pix_discount_bps is not None:
                if not (0 <= patch.new_max_pix_discount_bps <= self.MAX_HARD_SAFETY_DISCOUNT_BPS):
                    raise ValueError("Teto de desconto Pix fora da faixa segura (0% a 30%).")
                summary_lines.append(
                    f"• {proc.name}: teto de desconto no Pix para {patch.new_max_pix_discount_bps / 100:g}%"
                )

        for patch in r_patches:
            if patch.procedure_slug not in self.procedures:
                raise ValueError(f"Procedimento inexistente: {patch.procedure_slug}")
            proc = self.procedures[patch.procedure_slug]
            if patch.new_active_exec_min is not None:
                if patch.new_active_exec_min < 10:
                    raise ValueError("Duração mínima de execução inválida.")
                summary_lines.append(f"• {proc.name}: tempo de atendimento para {patch.new_active_exec_min} min")
            if patch.new_followup_days_min is not None:
                summary_lines.append(f"• {proc.name}: retorno a partir de {patch.new_followup_days_min} dias")

        for kpatch in k_patches:
            summary_lines.append(f"• Orientação ({kpatch.topic}): {kpatch.content}")

        diff_id = f"upd_{uuid.uuid4().hex[:10]}"
        summary = (
            "Entendi as seguintes atualizações:\n"
            + "\n".join(summary_lines)
            + "\nPosso ativar agora para os próximos atendimentos?"
        )
        diff = PendingOwnerDiff(
            diff_id=diff_id,
            owner_wa_id=owner_wa_id,
            biometry_score=biometry_score,
            raw_transcript=raw_transcript,
            price_patches=p_patches,
            rule_patches=r_patches,
            knowledge_patches=k_patches,
            summary_ptbr=summary,
        )
        self.pending_diffs[diff_id] = diff
        return diff

    def commit_update(self, diff_id: str, now: Optional[datetime] = None) -> PendingOwnerDiff:
        diff = self.pending_diffs.get(diff_id)
        if diff is None or diff.status != "PENDING_CONFIRMATION":
            raise ValueError(f"Atualização {diff_id} inválida ou já processada.")

        ts = now or datetime.now()
        # Snapshot affected procedures for instant 1-click rollback
        self._rollback_snapshots[diff_id] = copy.deepcopy(self.procedures)

        for patch in diff.price_patches:
            proc = self.procedures[patch.procedure_slug]
            if patch.new_base_price_cents is not None:
                proc.base_price_cents = patch.new_base_price_cents
            if patch.new_max_pix_discount_bps is not None:
                proc.max_pix_discount_bps = patch.new_max_pix_discount_bps
            if patch.new_deposit_cents is not None:
                proc.deposit_cents = patch.new_deposit_cents
            proc.version += 1

        for patch in diff.rule_patches:
            proc = self.procedures[patch.procedure_slug]
            if patch.new_active_exec_min is not None:
                proc.active_exec_min = patch.new_active_exec_min
            if patch.new_followup_days_min is not None:
                proc.followup_days_min = patch.new_followup_days_min
            if patch.new_followup_days_max is not None:
                proc.followup_days_max = patch.new_followup_days_max
            proc.version += 1

        for kpatch in diff.knowledge_patches:
            self.knowledge_store.upsert_fact(
                topic=kpatch.topic,
                content=kpatch.content,
                now=ts,
                source_update_id=diff.diff_id,
                tags=kpatch.tags,
            )

        diff.status = "APPLIED"
        diff.applied_at = ts
        return diff

    def rollback_update(self, diff_id: str) -> PendingOwnerDiff:
        diff = self.pending_diffs.get(diff_id)
        snapshot = self._rollback_snapshots.get(diff_id)
        if diff is None or snapshot is None or diff.status != "APPLIED":
            raise ValueError(f"Não é possível reverter {diff_id}.")
        self.procedures.clear()
        self.procedures.update(snapshot)
        diff.status = "ROLLED_BACK"
        return diff
