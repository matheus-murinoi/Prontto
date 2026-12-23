from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from packages.domain_clinic.models import (
    AuthorizedQuote,
    BuyerProfile,
    NegotiationLevel,
    OfferOption,
    StrategicStateVector,
)
from packages.memory.working_memory import WorkingMemoryStore


class RedisWorkingMemoryStore(WorkingMemoryStore):
    """
    Production Redis-backed working memory (<5ms in Fly `gru` / Upstash SP).
    Drop-in replacement for `WorkingMemoryStore` that works across horizontally scaled workers.
    """

    def __init__(self, redis_client: Any, key_prefix: str = "estetica") -> None:
        super().__init__()
        self.redis = redis_client
        self.prefix = key_prefix

    def _k(self, suffix: str) -> str:
        return f"{self.prefix}:{suffix}"

    async def acquire_call_lock(self, call_id: str, ttl_seconds: float = 60.0) -> bool:
        """Atomic distributed lock via `SET key 1 NX EX ttl` across all Fly machines."""
        acquired = await self.redis.set(
            self._k(f"call_lock:{call_id}"),
            "1",
            nx=True,
            ex=max(1, int(ttl_seconds)),
        )
        return bool(acquired)

    async def get_strategic_state(self, conversation_id: str) -> StrategicStateVector:
        raw = await self.redis.get(self._k(f"state:{conversation_id}"))
        if not raw:
            return StrategicStateVector(conversation_id=conversation_id)
        data = json.loads(raw)
        return StrategicStateVector(
            conversation_id=conversation_id,
            buyer_profile=BuyerProfile(data.get("buyer_profile", "indefinido")),
            acoustic_emotion=data.get("acoustic_emotion", "neutro"),
            funnel_stage=data.get("funnel_stage", "descoberta"),
            detected_objection=data.get("detected_objection"),
            trust_score=float(data.get("trust_score", 0.5)),
            negotiation_level=NegotiationLevel(int(data.get("negotiation_level", 0))),
            talker_directive=data.get("talker_directive", ""),
            tts_speed_multiplier=float(data.get("tts_speed_multiplier", 1.0)),
            requires_human_handoff=bool(data.get("requires_human_handoff", False)),
            updated_at=datetime.fromisoformat(data["updated_at"]) if data.get("updated_at") else None,
        )

    async def set_strategic_state(self, state: StrategicStateVector) -> None:
        payload = {
            "buyer_profile": state.buyer_profile.value,
            "acoustic_emotion": state.acoustic_emotion,
            "funnel_stage": state.funnel_stage,
            "detected_objection": state.detected_objection,
            "trust_score": state.trust_score,
            "negotiation_level": int(state.negotiation_level),
            "talker_directive": state.talker_directive,
            "tts_speed_multiplier": state.tts_speed_multiplier,
            "requires_human_handoff": state.requires_human_handoff,
            "updated_at": state.updated_at.isoformat() if state.updated_at else None,
        }
        await self.redis.set(
            self._k(f"state:{state.conversation_id}"),
            json.dumps(payload),
            ex=7200,
        )

    async def set_active_quote(self, conversation_id: str, quote: AuthorizedQuote) -> None:
        payload = {
            "quote_id": quote.quote_id,
            "patient_id": quote.patient_id,
            "item_names": quote.item_names,
            "negotiation_level": int(quote.negotiation_level),
            "base_total_cents": quote.base_total_cents,
            "deposit_cents": quote.deposit_cents,
            "offers": [
                {
                    "code": o.code,
                    "label": o.label,
                    "total_cents": o.total_cents,
                    "installments": o.installments,
                    "installment_cents": o.installment_cents,
                    "discount_pct": o.discount_pct,
                    "bonus_label": o.bonus_label,
                }
                for o in quote.offers
            ],
            "authorized_brl_cents": sorted(quote.authorized_brl_cents),
            "authorized_discount_pcts": sorted(quote.authorized_discount_pcts),
            "valid_until": quote.valid_until.isoformat(),
        }
        await self.redis.set(
            self._k(f"quote:{conversation_id}"),
            json.dumps(payload),
            ex=86400,
        )

    async def get_active_quote(self, conversation_id: str) -> Optional[AuthorizedQuote]:
        raw = await self.redis.get(self._k(f"quote:{conversation_id}"))
        if not raw:
            return None
        d = json.loads(raw)
        return AuthorizedQuote(
            quote_id=d["quote_id"],
            patient_id=d["patient_id"],
            item_names=list(d["item_names"]),
            negotiation_level=NegotiationLevel(int(d["negotiation_level"])),
            base_total_cents=int(d["base_total_cents"]),
            deposit_cents=int(d["deposit_cents"]),
            offers=[OfferOption(**o) for o in d["offers"]],
            authorized_brl_cents=set(int(x) for x in d["authorized_brl_cents"]),
            authorized_discount_pcts=set(float(x) for x in d["authorized_discount_pcts"]),
            valid_until=datetime.fromisoformat(d["valid_until"]),
        )

    async def append_turn(self, conversation_id: str, role: str, text: str) -> None:
        key = self._k(f"turns:{conversation_id}")
        await self.redis.rpush(key, json.dumps({"role": role, "text": text}))
        await self.redis.ltrim(key, -16, -1)
        await self.redis.expire(key, 7200)

    async def truncate_last_assistant_turn(
        self, conversation_id: str, spoken_prefix: str
    ) -> None:
        key = self._k(f"turns:{conversation_id}")
        raw_items = await self.redis.lrange(key, 0, -1)
        for idx in range(len(raw_items) - 1, -1, -1):
            item = json.loads(raw_items[idx])
            if item.get("role") == "assistant":
                item["text"] = spoken_prefix.strip()
                await self.redis.lset(key, idx, json.dumps(item))
                break

    async def get_recent_turns(self, conversation_id: str) -> List[Dict[str, str]]:
        raw_items = await self.redis.lrange(self._k(f"turns:{conversation_id}"), 0, -1)
        return [json.loads(x) for x in raw_items]

    async def enqueue_reasoner_turn(
        self, conversation_id: str, utterance: str, acoustic_emotion: str = "neutro"
    ) -> None:
        """Non-blocking RPUSH to `reasoner:turns` consumed by System 2 sidecar worker."""
        await self.redis.rpush(
            "reasoner:turns",
            json.dumps(
                {
                    "conversation_id": conversation_id,
                    "utterance": utterance,
                    "acoustic_emotion": acoustic_emotion,
                }
            ),
        )


def create_working_memory_store(redis_url: Optional[str] = None) -> WorkingMemoryStore:
    """Factory selecting RedisWorkingMemoryStore when REDIS_URL & redis package are available."""
    if redis_url:
        try:
            import redis.asyncio as aioredis

            client = aioredis.from_url(redis_url, decode_responses=True)
            return RedisWorkingMemoryStore(client)
        except ImportError:
            pass
    return WorkingMemoryStore()
