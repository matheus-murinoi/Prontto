from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Sequence, Set

from .models import (
    AuthorizedQuote,
    NegotiationLevel,
    OfferOption,
    Procedure,
    ProcedurePackage,
)

# Regex patterns to catch ANY monetary value or percentage emitted by an LLM before TTS/WhatsApp send
_BRL_NUM = r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?"
_BRL_PATTERN = re.compile(
    rf"R\$\s*(?P<amount1>{_BRL_NUM})"
    rf"|(?P<amount2>{_BRL_NUM})\s*(?:reais|real)\b",
    re.IGNORECASE,
)
_PCT_PATTERN = re.compile(
    r"(?P<pct>\d+(?:[.,]\d+)?)\s*(?:%|por\s+cento\b)",
    re.IGNORECASE,
)


@dataclass
class FinancialGuardrailResult:
    passed: bool
    violations: List[str]
    detected_amounts_cents: List[int]
    detected_discounts_pct: List[float]


def format_brl(cents: int) -> str:
    """Formats integer cents into standard pt-BR currency, e.g. 165000 -> 'R$ 1.650,00'."""
    whole, frac = divmod(abs(int(cents)), 100)
    whole_str = f"{whole:,}".replace(",", ".")
    sign = "-" if cents < 0 else ""
    return f"{sign}R$ {whole_str},{frac:02d}"


def _parse_ptbr_amount_to_cents(raw: str) -> int:
    s = raw.strip()
    if "," in s:
        normalized = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+", s):
        normalized = s.replace(".", "")
    else:
        normalized = s
    return int(round(float(normalized) * 100))


class DeterministicPricingEngine:
    """
    100% deterministic pricing & negotiation FSM engine.
    The LLM NEVER calculates prices, installments, or discounts.
    It receives ONLY the `AuthorizedQuote` returned here.
    """

    def __init__(
        self,
        procedures: Dict[str, Procedure],
        packages: Optional[Dict[str, ProcedurePackage]] = None,
    ) -> None:
        self.procedures = procedures
        self.packages = packages or {}

    @staticmethod
    def resolve_next_negotiation_level(
        current_level: NegotiationLevel,
        objection_tag: Optional[str],
    ) -> NegotiationLevel:
        """
        Aesthetic clinic rule:
        - Fear / naturalness / pain objections NEVER trigger price discounts (stay at level 0).
        - Price / comparison / 'vou pensar' objections progress strictly one tier at a time.
        """
        if objection_tag in {"medo_dor", "medo_artificial", "duvida_tecnica", "tempo_recuperacao"}:
            return current_level
        if objection_tag in {"preco_alto", "comparacao_concorrente", "vou_pensar", "pediu_desconto"}:
            next_val = min(int(current_level) + 1, int(NegotiationLevel.PIX_DISCOUNT_FLOOR))
            return NegotiationLevel(next_val)
        return current_level

    def generate_authorized_quote(
        self,
        patient_id: str,
        procedure_slugs: Sequence[str],
        negotiation_level: NegotiationLevel = NegotiationLevel.VALUE_ANCHOR,
        package_slug: Optional[str] = None,
        now: Optional[datetime] = None,
        valid_hours: int = 24,
    ) -> AuthorizedQuote:
        ref_now = now or datetime.now()
        offers: List[OfferOption] = []
        authorized_brl: Set[int] = set()
        authorized_pcts: Set[float] = set()
        item_names: List[str] = []

        if package_slug is not None:
            if package_slug not in self.packages:
                raise ValueError(f"Pacote desconhecido: {package_slug}")
            pkg = self.packages[package_slug]
            base_total_cents = pkg.package_price_cents
            max_installments = pkg.max_installments
            max_pix_bps = pkg.max_pix_discount_bps
            deposit_cents = 20000
            bonus_label = None
            item_names = [pkg.name]
        else:
            if not procedure_slugs:
                raise ValueError("Informe ao menos um procedimento ou pacote.")
            procs = []
            for slug in procedure_slugs:
                if slug not in self.procedures:
                    raise ValueError(f"Procedimento desconhecido: {slug}")
                procs.append(self.procedures[slug])
            base_total_cents = sum(p.base_price_cents for p in procs)
            deposit_cents = max(p.deposit_cents for p in procs)
            max_installments = min(p.max_installments for p in procs)
            # Conservative floor when combining procedures: lowest max_pix_discount_bps wins
            max_pix_bps = min(p.max_pix_discount_bps for p in procs)
            bonus_label = procs[0].bonus_options[0].label if procs[0].bonus_options else None
            item_names = [p.name for p in procs]

        # Level 0: Full price + deposit
        offers.append(
            OfferOption(
                code="FULL_PRICE",
                label="Valor tabela",
                total_cents=base_total_cents,
                installments=1,
                installment_cents=base_total_cents,
                discount_pct=0.0,
            )
        )
        authorized_brl.add(base_total_cents)
        if deposit_cents > 0:
            authorized_brl.add(deposit_cents)
            # Remaining balance after deposit
            if base_total_cents > deposit_cents:
                authorized_brl.add(base_total_cents - deposit_cents)

        # Level 1+: Interest-free installments (no margin burn)
        if negotiation_level >= NegotiationLevel.INSTALLMENTS and max_installments > 1:
            inst_cents = int(round(base_total_cents / max_installments))
            offers.append(
                OfferOption(
                    code=f"INSTALLMENTS_{max_installments}X",
                    label=f"Até {max_installments}x sem juros no cartão",
                    total_cents=base_total_cents,
                    installments=max_installments,
                    installment_cents=inst_cents,
                    discount_pct=0.0,
                )
            )
            authorized_brl.add(inst_cents)

        # Level 2+: Value-add bonus instead of price cut
        if negotiation_level >= NegotiationLevel.VALUE_BONUS and bonus_label:
            inst_cents = int(round(base_total_cents / max(max_installments, 1)))
            offers.append(
                OfferOption(
                    code="VALUE_BONUS",
                    label="Valor tabela com cortesia inclusa",
                    total_cents=base_total_cents,
                    installments=max_installments,
                    installment_cents=inst_cents,
                    discount_pct=0.0,
                    bonus_label=bonus_label,
                )
            )
            authorized_brl.add(inst_cents)

        # Level 3: Hard-capped Pix discount (mathematically impossible to exceed max_pix_bps)
        if negotiation_level >= NegotiationLevel.PIX_DISCOUNT_FLOOR and max_pix_bps > 0:
            discount_pct = round(max_pix_bps / 100.0, 2)
            discounted_cents = int(round(base_total_cents * (10000 - max_pix_bps) / 10000))
            offers.append(
                OfferOption(
                    code="PIX_FLOOR_DISCOUNT",
                    label=f"Condição especial à vista no Pix ({discount_pct:g}% off)",
                    total_cents=discounted_cents,
                    installments=1,
                    installment_cents=discounted_cents,
                    discount_pct=discount_pct,
                    bonus_label=bonus_label,
                )
            )
            authorized_brl.add(discounted_cents)
            authorized_pcts.add(discount_pct)
            if deposit_cents > 0 and discounted_cents > deposit_cents:
                authorized_brl.add(discounted_cents - deposit_cents)

        return AuthorizedQuote(
            quote_id=f"qt_{uuid.uuid4().hex[:10]}",
            patient_id=patient_id,
            item_names=item_names,
            negotiation_level=negotiation_level,
            base_total_cents=base_total_cents,
            deposit_cents=deposit_cents,
            offers=offers,
            authorized_brl_cents=authorized_brl,
            authorized_discount_pcts=authorized_pcts,
            valid_until=ref_now + timedelta(hours=valid_hours),
        )


def validate_outbound_financial_text(
    text: str,
    quote: Optional[AuthorizedQuote],
    tolerance_cents: int = 100,
) -> FinancialGuardrailResult:
    """
    Ultra-fast (<3ms) deterministic guardrail executed BEFORE TTS synthesis or WhatsApp send.
    Blocks ANY hallucinated currency value or unauthorized discount percentage.
    """
    detected_amounts: List[int] = []
    detected_pcts: List[float] = []
    violations: List[str] = []

    for match in _BRL_PATTERN.finditer(text):
        raw_amount = match.group("amount1") or match.group("amount2")
        if raw_amount:
            cents = _parse_ptbr_amount_to_cents(raw_amount)
            detected_amounts.append(cents)
            if quote is None:
                violations.append(
                    f"Valor monetário citado ({raw_amount}) sem orçamento autorizado no turno."
                )
            else:
                allowed = any(
                    abs(cents - auth_c) <= tolerance_cents for auth_c in quote.authorized_brl_cents
                )
                if not allowed:
                    violations.append(
                        f"Valor R$ {cents / 100:.2f} não consta nas ofertas autorizadas do orçamento {quote.quote_id}."
                    )

    for match in _PCT_PATTERN.finditer(text):
        pct = round(float(match.group("pct").replace(",", ".")), 2)
        detected_pcts.append(pct)
        # Allow non-discount mentions like "100% revertido" or "reembolso de 100% / 100% do valor",
        # otherwise verify against authorized discounts.
        snippet_window = text[max(0, match.start() - 25) : match.end() + 30].lower()
        if pct == 100.0 and any(
            k in snippet_window
            for k in ("revertid", "crédito", "credito", "reembols", "devolv", "do valor", "valor pago")
        ):
            continue
        if quote is None:
            violations.append(f"Percentual citado ({pct}%) sem orçamento autorizado no turno.")
        else:
            max_allowed = max(quote.authorized_discount_pcts) if quote.authorized_discount_pcts else 0.0
            if pct > max_allowed:
                violations.append(
                    f"Desconto de {pct:g}% excede o teto autorizado ({max_allowed:g}%) para o nível {quote.negotiation_level.name}."
                )

    return FinancialGuardrailResult(
        passed=len(violations) == 0,
        violations=violations,
        detected_amounts_cents=detected_amounts,
        detected_discounts_pct=detected_pcts,
    )
