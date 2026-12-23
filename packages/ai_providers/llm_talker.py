from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional

logger = logging.getLogger("llm_talker")

HttpJsonPostFn = Callable[[str, Dict[str, str], Dict[str, Any], float], Awaitable[Dict[str, Any]]]
ToolExecutorFn = Callable[[str, Dict[str, Any]], Awaitable[Dict[str, Any]]]

# Deterministic Aesthetic Clinic Tool Definitions (OpenAI Function Calling Format)
CLINIC_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "screen_clinical_safety",
            "description": (
                "Executa triagem determinística de segurança antes de prometer horário "
                "(gestação, lactação, Roacutan, pele bronzeada, herpes, marcapasso, janela pré-evento)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "procedure_slug": {"type": "string"},
                    "intended_date_iso": {"type": "string", "description": "YYYY-MM-DD"},
                    "pregnant": {"type": "boolean"},
                    "lactating": {"type": "boolean"},
                    "isotretinoin_last_6m": {"type": "boolean"},
                    "recently_tanned": {"type": "boolean"},
                    "active_herpes": {"type": "boolean"},
                    "has_pacemaker": {"type": "boolean"},
                    "upcoming_event_date_iso": {"type": "string"},
                    "upcoming_event_name": {"type": "string"},
                },
                "required": ["procedure_slug"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_available_slots",
            "description": (
                "Busca até 3 horários reais livres cruzando profissional, aparelho (inclusive Laser Day), "
                "sala e preparo anestésico. NUNCA invente horários."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "procedure_slug": {"type": "string"},
                    "days_ahead": {"type": "integer", "default": 7},
                    "period_preference": {"type": "string", "enum": ["manha", "tarde", "noite"]},
                },
                "required": ["procedure_slug"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_authorized_quote",
            "description": (
                "Retorna os ÚNICOS valores, parcelamentos, cortesias e desconto Pix autorizados "
                "para o nível atual de negociação. Obrigatório antes de falar qualquer R$ ou %."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "procedure_slugs": {"type": "array", "items": {"type": "string"}},
                    "package_slug": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "hold_and_book_slot",
            "description": "Reserva o slot escolhido com lock transacional e gera Pix de sinal anti no-show.",
            "parameters": {
                "type": "object",
                "properties": {
                    "slot_token": {"type": "string"},
                    "patient_name": {"type": "string"},
                },
                "required": ["slot_token"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "reschedule_or_cancel",
            "description": "Remarca ou cancela um agendamento existente e aciona lista de espera se abrir vaga.",
            "parameters": {
                "type": "object",
                "properties": {
                    "appointment_id": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["appointment_id", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "escalate_to_human",
            "description": "Transfere suavemente para a supervisora humana em casos sensíveis ou solicitados.",
            "parameters": {
                "type": "object",
                "properties": {"summary_for_human": {"type": "string"}},
                "required": ["summary_for_human"],
            },
        },
    },
]

# Deterministic real-time e-commerce tool schemas for Cabide Livre (https://nandalin.com/cabide-livre/)
CABIDE_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_cabide_catalog",
            "description": (
                "Busca peças ÚNICAS disponíveis ao vivo no catálogo real do Cabide Livre (nandalin.com/cabide-livre/catalogo.json). "
                "Use sempre que a cliente perguntar o que tem disponível, pedir sugestões de roupas/bolsas/acessórios, filtrar por tamanho ou faixa de preço."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Palavras-chave (ex.: 'vestido branco', 'bolsa croche', 'blusa bolinhas', 'blazer')"},
                    "category": {"type": "string", "description": "Categoria opcional (ex.: 'vestidos', 'blusas', 'bolsas', 'saias', 'acessorios', 'joias', 'roupas')"},
                    "size": {"type": "string", "description": "Tamanho opcional (ex.: 'PP', 'P', 'M', 'G', '38', '40', '42', 'Único')"},
                    "max_price_brl": {"type": "number", "description": "Preço máximo em reais (ex.: 30, 60, 100)"},
                    "limit": {"type": "integer", "default": 4},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_piece_details",
            "description": "Retorna ficha completa ao vivo de uma peça (preço, tamanho, condição, descrição/história, status live ou vendida, link direto e medidas de referência da Nanda).",
            "parameters": {
                "type": "object",
                "properties": {
                    "piece_id_or_name": {"type": "string", "description": "ID da peça (ex.: cl-...) ou nome aproximado citado pela cliente"},
                },
                "required": ["piece_id_or_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate_cabide_shipping",
            "description": (
                "Calcula o FRETE REAL ao vivo via API oficial do Cabide Livre para qualquer CEP do Brasil "
                "(Motoboy e Retirada grátis em São Lourenço - MG, ou Correios Mini Envios / SEDEX / J&T Express para outras cidades) "
                "e já devolve subtotal, opções de frete, prazos e total com frete."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "cep": {"type": "string", "description": "CEP de 8 dígitos informado pela cliente (ex.: '04538-132' ou '37470000')"},
                    "piece_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "IDs ou nomes das peças para cotar juntas em um único pacote",
                    },
                },
                "required": ["cep"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "build_cabide_checkout",
            "description": (
                "Confirma em tempo real se a(s) peça(s) ainda estão disponíveis no estoque único, calcula o total final com frete (se houver CEP) "
                "e gera o resumo pronto + link direto para pagamento via Pix (com reserva de 30 min) ou cartão em até 10x no Mercado Pago, ou fechamento assistido no WhatsApp."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "piece_ids": {"type": "array", "items": {"type": "string"}, "description": "IDs ou nomes das peças que a cliente quer levar"},
                    "cep": {"type": "string", "description": "CEP opcional para incluir frete no resumo"},
                    "preferred_shipping": {"type": "string", "description": "Opção de frete escolhida (ex.: 'SEDEX', 'J&T', 'Mini Envios', 'Motoboy', 'Retirada')"},
                },
                "required": ["piece_ids"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_cabide_policy",
            "description": "Consulta políticas oficiais exatas do Cabide Livre: 'trocas' (7d grátis / 90d defeito), 'entregas', 'pagamento', 'medidas_provador' ou 'sobre'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "enum": ["trocas", "entregas", "pagamento", "medidas_provador", "sobre"]},
                },
                "required": ["topic"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "escalate_to_human",
            "description": "Aciona a Nanda / equipe humana quando precisar tirar medida manual extra de uma peça, combinar motoboy/retirada presencial em São Lourenço, tratar troca/devolução ou pedido especial.",
            "parameters": {
                "type": "object",
                "properties": {"summary_for_human": {"type": "string"}},
                "required": ["summary_for_human"],
            },
        },
    },
]


@dataclass
class TalkerProviderEndpoint:
    name: str
    url: str
    api_key: str
    model: str
    timeout_sec: float = 6.0


async def _default_http_json_post(
    url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float
) -> Dict[str, Any]:
    import httpx

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        return resp.json()


class TalkerLLMClient:
    """
    Ultra-low-latency System 1 Talker client with automatic multi-provider failover:
    1. Groq LPU (`llama-3.3-70b-versatile`) — ~100-150ms TTFT
    2. Cerebras WSE (`llama-3.3-70b`) — ~130-180ms TTFT
    3. OpenAI (`gpt-4.1-mini`) — reliable fallback
    """

    def __init__(
        self,
        endpoints: List[TalkerProviderEndpoint],
        http_post: Optional[HttpJsonPostFn] = None,
    ) -> None:
        self.endpoints = [ep for ep in endpoints if ep.api_key]
        self._http_post = http_post or _default_http_json_post

    @classmethod
    def from_keys(
        cls,
        groq_api_key: str = "",
        cerebras_api_key: str = "",
        openai_api_key: str = "",
        groq_model: str = "openai/gpt-oss-120b",
        http_post: Optional[HttpJsonPostFn] = None,
    ) -> "TalkerLLMClient":
        fallback_groq = (
            "openai/gpt-oss-20b" if groq_model == "openai/gpt-oss-120b" else "openai/gpt-oss-120b"
        )
        endpoints = [
            TalkerProviderEndpoint(
                name="groq",
                url="https://api.groq.com/openai/v1/chat/completions",
                api_key=groq_api_key,
                model=groq_model,
                timeout_sec=7.0,
            ),
            TalkerProviderEndpoint(
                name="groq-fallback",
                url="https://api.groq.com/openai/v1/chat/completions",
                api_key=groq_api_key,
                model=fallback_groq,
                timeout_sec=6.0,
            ),
            TalkerProviderEndpoint(
                name="groq-qwen",
                url="https://api.groq.com/openai/v1/chat/completions",
                api_key=groq_api_key,
                model="qwen/qwen3.8-27b",
                timeout_sec=7.0,
            ),
            TalkerProviderEndpoint(
                name="cerebras",
                url="https://api.cerebras.ai/v1/chat/completions",
                api_key=cerebras_api_key,
                model="llama-3.3-70b",
                timeout_sec=6.0,
            ),
            TalkerProviderEndpoint(
                name="openai",
                url="https://api.openai.com/v1/chat/completions",
                api_key=openai_api_key,
                model="gpt-4.1-mini",
                timeout_sec=8.0,
            ),
        ]
        return cls(endpoints=endpoints, http_post=http_post)

    async def _call_with_failover(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: float = 0.72,
        max_tokens: int = 450,
    ) -> Dict[str, Any]:
        if not self.endpoints:
            raise RuntimeError("Nenhum endpoint Talker configurado (GROQ / CEREBRAS / OPENAI).")

        last_err: Optional[Exception] = None
        for ep in self.endpoints:
            headers = {
                "Authorization": f"Bearer {ep.api_key}",
                "Content-Type": "application/json",
            }
            payload: Dict[str, Any] = {
                "model": ep.model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            if ep.model.startswith("openai/gpt-oss"):
                payload["reasoning_effort"] = "low"
            if tools:
                payload["tools"] = tools
                payload["tool_choice"] = "auto"

            try:
                data = await self._http_post(ep.url, headers, payload, ep.timeout_sec)
                data["_provider_used"] = ep.name
                return data
            except Exception as exc:
                last_err = exc
                if "429" in str(exc):
                    await asyncio.sleep(0.8)
                logger.warning("Talker provider '%s' falhou (%s); tentando próximo fallback.", ep.name, exc)

        raise RuntimeError(f"Todos os provedores Talker falharam: {last_err}")

    async def generate_with_tools(
        self,
        system_prompt: str,
        history: List[Dict[str, str]],
        user_message: str,
        tool_executor: ToolExecutorFn,
        max_tool_rounds: int = 3,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Executes Talker generation with deterministic tool-calling loop."""
        messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for turn in history:
            messages.append({"role": turn["role"], "content": turn["text"]})
        messages.append({"role": "user", "content": user_message})

        tools_called: List[str] = []
        provider_used = ""

        for _ in range(max_tool_rounds + 1):
            resp = await self._call_with_failover(messages=messages, tools=tools or CLINIC_TOOL_SCHEMAS)
            provider_used = resp.get("_provider_used", provider_used)
            choice = resp["choices"][0]["message"]
            tool_calls = choice.get("tool_calls") or []

            if not tool_calls:
                return {
                    "text": (choice.get("content") or "").strip(),
                    "provider": provider_used,
                    "tools_called": tools_called,
                }

            messages.append(
                {
                    "role": "assistant",
                    "content": choice.get("content") or "",
                    "tool_calls": tool_calls,
                }
            )
            for tc in tool_calls:
                fn_name = tc["function"]["name"]
                raw_args = tc["function"].get("arguments") or "{}"
                try:
                    parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except Exception:
                    parsed_args = {}
                tools_called.append(fn_name)
                try:
                    result = await tool_executor(fn_name, parsed_args)
                except Exception as exc:
                    logger.warning("Tool '%s' falhou com args %s: %s", fn_name, parsed_args, exc)
                    result = {"error": str(exc)}
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "name": fn_name,
                        "content": json.dumps(result, ensure_ascii=False, default=str),
                    }
                )

        # Final synthesis pass without further tools if loop capped
        final_resp = await self._call_with_failover(messages=messages, tools=None)
        return {
            "text": (final_resp["choices"][0]["message"].get("content") or "").strip(),
            "provider": final_resp.get("_provider_used", provider_used),
            "tools_called": tools_called,
        }
