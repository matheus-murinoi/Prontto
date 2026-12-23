from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Dict, List, Optional

from packages.domain_clinic.models import AuthorizedQuote, StrategicStateVector


@dataclass
class BufferedInboundChunk:
    wa_id: str
    message_id: str
    modality: str  # "text" | "audio_ptt" | "image"
    content: str   # text body, transcript, or vision caption
    media_id: Optional[str] = None
    phone_number_id: Optional[str] = None
    received_at: float = field(default_factory=time.monotonic)


class WorkingMemoryStore:
    """
    Ultra-low-latency (<5ms) working memory layer.
    Uses in-memory storage by default for local dev/tests and exposes the exact async contract
    for Redis Cluster in production (call webhook locks, state vectors, active authorized quotes).
    """

    def __init__(self) -> None:
        self._call_locks: Dict[str, float] = {}
        self._state_vectors: Dict[str, StrategicStateVector] = {}
        self._active_quotes: Dict[str, AuthorizedQuote] = {}
        self._conversation_turns: Dict[str, List[Dict[str, str]]] = {}

    async def acquire_call_lock(self, call_id: str, ttl_seconds: float = 60.0) -> bool:
        """
        Atomic idempotency lock for Meta WhatsApp Calling `calls` webhooks.
        Prevents duplicate WebRTC bridges if Meta retries the webhook delivery.
        """
        now = time.monotonic()
        expires = self._call_locks.get(call_id)
        if expires is not None and expires > now:
            return False
        self._call_locks[call_id] = now + ttl_seconds
        return True

    async def get_strategic_state(self, conversation_id: str) -> StrategicStateVector:
        if conversation_id not in self._state_vectors:
            self._state_vectors[conversation_id] = StrategicStateVector(
                conversation_id=conversation_id
            )
        return self._state_vectors[conversation_id]

    async def set_strategic_state(self, state: StrategicStateVector) -> None:
        self._state_vectors[state.conversation_id] = state

    async def set_active_quote(self, conversation_id: str, quote: AuthorizedQuote) -> None:
        self._active_quotes[conversation_id] = quote

    async def get_active_quote(self, conversation_id: str) -> Optional[AuthorizedQuote]:
        return self._active_quotes.get(conversation_id)

    async def append_turn(self, conversation_id: str, role: str, text: str) -> None:
        history = self._conversation_turns.setdefault(conversation_id, [])
        history.append({"role": role, "text": text})
        # Keep hot working window compact for sub-150ms LLM TTFT
        if len(history) > 16:
            self._conversation_turns[conversation_id] = history[-16:]

    async def truncate_last_assistant_turn(
        self, conversation_id: str, spoken_prefix: str
    ) -> None:
        """
        Called immediately on barge-in (<50ms) so the LLM context only contains the words
        the patient actually heard before interrupting.
        """
        history = self._conversation_turns.get(conversation_id)
        if not history:
            return
        for idx in range(len(history) - 1, -1, -1):
            if history[idx]["role"] == "assistant":
                history[idx]["text"] = spoken_prefix.strip()
                break

    async def get_recent_turns(self, conversation_id: str) -> List[Dict[str, str]]:
        return list(self._conversation_turns.get(conversation_id, []))


class AdaptiveWhatsAppDebouncer:
    """
    Coalesces fragmented WhatsApp messages (e.g., 'Oi' / 'tudo bem?' / 'quanto custa botox?' / [PTT])
    into a single coherent conversational turn so the agent never replies robotically to 'Oi' in 0.5s.
    """

    def __init__(
        self,
        on_flush: Callable[[str, List[BufferedInboundChunk]], Awaitable[None]],
        short_msg_delay_sec: float = 5.0,
        normal_msg_delay_sec: float = 3.5,
        max_wait_sec: float = 12.0,
    ) -> None:
        self.on_flush = on_flush
        self.short_msg_delay_sec = short_msg_delay_sec
        self.normal_msg_delay_sec = normal_msg_delay_sec
        self.max_wait_sec = max_wait_sec
        self._buffers: Dict[str, List[BufferedInboundChunk]] = {}
        self._first_ts: Dict[str, float] = {}
        self._tasks: Dict[str, asyncio.Task] = {}

    def _compute_delay(self, chunk: BufferedInboundChunk) -> float:
        # Short greetings ('oi', 'bom dia') almost always precede the real question
        if chunk.modality == "text" and len(chunk.content.strip()) <= 18:
            return self.short_msg_delay_sec
        return self.normal_msg_delay_sec

    async def push(self, chunk: BufferedInboundChunk) -> None:
        wa_id = chunk.wa_id
        now = time.monotonic()
        if wa_id not in self._buffers:
            self._buffers[wa_id] = []
            self._first_ts[wa_id] = now
        self._buffers[wa_id].append(chunk)

        existing = self._tasks.get(wa_id)
        if existing and not existing.done():
            existing.cancel()

        elapsed = now - self._first_ts[wa_id]
        remaining_cap = max(0.05, self.max_wait_sec - elapsed)
        delay = min(self._compute_delay(chunk), remaining_cap)

        self._tasks[wa_id] = asyncio.create_task(self._delayed_flush(wa_id, delay))

    async def _delayed_flush(self, wa_id: str, delay: float) -> None:
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        chunks = self._buffers.pop(wa_id, [])
        self._first_ts.pop(wa_id, None)
        self._tasks.pop(wa_id, None)
        if chunks:
            await self.on_flush(wa_id, chunks)
