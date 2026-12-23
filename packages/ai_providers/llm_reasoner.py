from __future__ import annotations

import json
import logging
import re
from typing import Any, Awaitable, Callable, Dict, List, Optional

from packages.owner_voice_admin.command_extractor import (
    KnowledgePatch,
    PriceUpdatePatch,
    ProcedureRulePatch,
)

logger = logging.getLogger("llm_reasoner")

HttpJsonPostFn = Callable[[str, Dict[str, str], Dict[str, Any], float], Awaitable[Dict[str, Any]]]


async def _default_http_json_post(
    url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float
) -> Dict[str, Any]:
    import httpx

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        return resp.json()


class ReasonerLLMClient:
    """
    System 2 Deep Intelligence Client (Anthropic Claude Sonnet primary, Gemini Pro fallback).
    Used strictly OFF the voice hot path:
    1. Asynchronous behavioral & sales-strategy updates (`reasoner_worker`).
    2. Structured diff extraction for Modo Gestor voice commands (accuracy > speed).
    """

    def __init__(
        self,
        anthropic_api_key: str = "",
        anthropic_model: str = "claude-sonnet-4-20250514",
        http_post: Optional[HttpJsonPostFn] = None,
    ) -> None:
        self.anthropic_api_key = anthropic_api_key
        self.anthropic_model = anthropic_model
        self._http_post = http_post or _default_http_json_post

    async def _ask_claude_json(self, system: str, user_prompt: str) -> Dict[str, Any]:
        url = "https://api.anthropic.com/v1/messages"
        headers = {
            "x-api-key": self.anthropic_api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.anthropic_model,
            "max_tokens": 700,
            "temperature": 0.1,
            "system": system,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        data = await self._http_post(url, headers, payload, 12.0)
        text = "".join(
            block.get("text", "") for block in data.get("content", []) if block.get("type") == "text"
        )
        # Extract JSON block cleanly even if fenced in markdown
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if not match:
            raise ValueError(f"Resposta do Reasoner sem JSON válido: {text[:200]}")
        return json.loads(match.group(0))

    async def extract_owner_voice_diff(
        self, transcript: str, valid_procedure_slugs: List[str]
    ) -> Dict[str, Any]:
        """
        Converts clinic owner's voice transcript into validated SQL & Knowledge patches.
        Uses Claude Sonnet when configured, with a deterministic Brazilian Portuguese parser fallback.
        """
        if self.anthropic_api_key:
            try:
                system = (
                    "Você extrai atualizações estruturadas de comandos de voz da dona de uma clínica de estética.\n"
                    f"Slugs válidos de procedimentos: {valid_procedure_slugs}.\n"
                    "Retorne ESTRITAMENTE JSON com as chaves: "
                    '{"price_patches":[{"procedure_slug":"","new_base_price_cents":null,"new_max_pix_discount_bps":null}],'
                    '"rule_patches":[{"procedure_slug":"","new_active_exec_min":null,"new_followup_days_min":null}],'
                    '"knowledge_patches":[{"topic":"","content":"","tags":[]}]}'
                )
                raw = await self._ask_claude_json(system, transcript)
                return {
                    "price_patches": [
                        PriceUpdatePatch(
                            procedure_slug=p["procedure_slug"],
                            new_base_price_cents=p.get("new_base_price_cents"),
                            new_max_pix_discount_bps=p.get("new_max_pix_discount_bps"),
                        )
                        for p in raw.get("price_patches", [])
                        if p.get("procedure_slug") in valid_procedure_slugs
                    ],
                    "rule_patches": [
                        ProcedureRulePatch(
                            procedure_slug=r["procedure_slug"],
                            new_active_exec_min=r.get("new_active_exec_min"),
                            new_followup_days_min=r.get("new_followup_days_min"),
                        )
                        for r in raw.get("rule_patches", [])
                        if r.get("procedure_slug") in valid_procedure_slugs
                    ],
                    "knowledge_patches": [
                        KnowledgePatch(
                            topic=k["topic"],
                            content=k["content"],
                            tags=list(k.get("tags", [])),
                        )
                        for k in raw.get("knowledge_patches", [])
                        if k.get("topic") and k.get("content")
                    ],
                }
            except Exception as exc:
                logger.warning("Claude diff extractor falhou (%s); usando parser determinístico.", exc)

        # Deterministic pt-BR fallback parser (great for local dev/offline verification)
        lower = transcript.lower()
        matched_slug = None
        alias_map = {
            "lavieen": "laser-lavieen",
            "botox": "toxina-botulinica",
            "toxina": "toxina-botulinica",
            "labial": "preenchimento-labial",
            "ultraformer": "ultraformer-fullface",
            "bioestimulador": "bioestimulador-colageno",
        }
        for alias, slug in alias_map.items():
            if alias in lower and slug in valid_procedure_slugs:
                matched_slug = slug
                break

        price_patches: List[PriceUpdatePatch] = []
        knowledge_patches: List[KnowledgePatch] = []

        if matched_slug:
            price_match = re.search(
                r"(?:para|pra|por)\s*(?:R\$\s*)?(\d{1,3}(?:\.\d{3})*|\d+)(?:,(\d{2}))?",
                lower,
            )
            disc_match = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:%|por\s+cento)", lower)
            new_price_cents = None
            new_disc_bps = None
            if price_match:
                reais = int(price_match.group(1).replace(".", ""))
                cents = int(price_match.group(2) or "0")
                new_price_cents = reais * 100 + cents
            if disc_match:
                new_disc_bps = int(round(float(disc_match.group(1).replace(",", ".")) * 100))
            if new_price_cents is not None or new_disc_bps is not None:
                price_patches.append(
                    PriceUpdatePatch(
                        procedure_slug=matched_slug,
                        new_base_price_cents=new_price_cents,
                        new_max_pix_discount_bps=new_disc_bps,
                    )
                )

        if not price_patches:
            knowledge_patches.append(
                KnowledgePatch(
                    topic=f"orientacao_{matched_slug or 'clinica'}",
                    content=transcript.strip(),
                    tags=[matched_slug] if matched_slug else ["geral"],
                )
            )

        return {
            "price_patches": price_patches,
            "rule_patches": [],
            "knowledge_patches": knowledge_patches,
        }
