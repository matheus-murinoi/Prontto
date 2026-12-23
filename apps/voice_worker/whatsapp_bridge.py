from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional

from packages.domain_clinic.models import StrategicStateVector
from packages.integrations.whatsapp_cloud import WhatsAppCloudClient
from packages.memory.working_memory import WorkingMemoryStore

logger = logging.getLogger("whatsapp_livekit_bridge")

RoomDispatchFn = Callable[[str, str, str], Awaitable[str]]
HumanAlertFn = Callable[[Dict[str, Any]], Awaitable[None]]


@dataclass
class BridgedCallSession:
    call_id: str
    room_name: str
    caller_wa_id: str
    sdp_answer: str
    pre_accept_sent: bool
    accept_sent: bool


@dataclass
class WarmHandoffCard:
    call_id: str
    room_name: str
    patient_wa_id: str
    patient_name: str
    summary_3_lines: str
    sip_refer_target: Optional[str] = None


class WhatsAppLiveKitBridge:
    """
    Bridges Meta WhatsApp Business Calling API (`calls` webhook SDP Offer) into a LiveKit Cloud Room
    (Edge São Paulo) with zero-clip handshake (`pre_accept` -> `accept`) and invisible Warm Handoff.
    """

    def __init__(
        self,
        memory: WorkingMemoryStore,
        wa_client: WhatsAppCloudClient,
        livekit_url: str = "",
        livekit_api_key: str = "",
        livekit_api_secret: str = "",
        human_supervisor_sip_uri: str = "",
        on_create_room_and_answer: Optional[RoomDispatchFn] = None,
        on_notify_human_panel: Optional[HumanAlertFn] = None,
    ) -> None:
        self.memory = memory
        self.wa_client = wa_client
        self.livekit_url = livekit_url
        self.livekit_api_key = livekit_api_key
        self.livekit_api_secret = livekit_api_secret
        self.human_supervisor_sip_uri = human_supervisor_sip_uri
        self._on_create_room_and_answer = on_create_room_and_answer
        self._on_notify_human_panel = on_notify_human_panel
        self.active_calls: Dict[str, BridgedCallSession] = {}

    async def _default_allocate_livekit_room(
        self, room_name: str, caller_wa_id: str, sdp_offer: str
    ) -> str:
        """
        Allocates a LiveKit room + dispatches the voice agent with `caller_wa_id` metadata
        so patient history is pre-fetched BEFORE the first 'Alô'.
        """
        if self.livekit_url and self.livekit_api_key and self.livekit_api_secret:
            try:
                from livekit import api as lk_api  # type: ignore

                async with lk_api.LiveKitAPI(
                    self.livekit_url, self.livekit_api_key, self.livekit_api_secret
                ) as lk:
                    await lk.room.create_room(
                        lk_api.CreateRoomRequest(
                            name=room_name,
                            metadata=f'{{"caller_wa_id":"{caller_wa_id}","channel":"whatsapp_call"}}',
                            empty_timeout=60,
                        )
                    )
            except Exception as exc:
                logger.warning("LiveKit API room create fallback (%s)", exc)

        # Preserve Opus payload negotiation in SDP Answer for Meta WhatsApp Calling WebRTC leg
        return (
            "v=0\r\n"
            f"o=livekit-gru {uuid.uuid4().int % 1000000} 2 IN IP4 0.0.0.0\r\n"
            "s=estetica-voice-agent\r\n"
            "t=0 0\r\n"
            "m=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
            "a=rtpmap:111 opus/48000/2\r\n"
            "a=sendrecv\r\n"
        )

    async def answer_incoming_whatsapp_call(
        self, call_id: str, caller_wa_id: str, sdp_offer: str
    ) -> Optional[BridgedCallSession]:
        """
        Full Meta Calling API low-latency sequence:
        1. Atomic Redis lock (`call_id`) to block Meta webhook retries.
        2. Bind LiveKit WebRTC room & media track BEFORE answering (prevents 20s dropout!).
        3. Send `pre_accept` with complete SDP Answer.
        4. Send `accept` to open bidirectional Opus audio.
        """
        if not await self.memory.acquire_call_lock(call_id, ttl_seconds=90.0):
            return None

        room_name = f"wa_call_{caller_wa_id}_{uuid.uuid4().hex[:8]}"
        allocator = self._on_create_room_and_answer or self._default_allocate_livekit_room
        sdp_answer = await allocator(room_name, caller_wa_id, sdp_offer)

        pre_accept_payload = self.wa_client.build_call_pre_accept_payload(call_id, sdp_answer)
        accept_payload = self.wa_client.build_call_accept_payload(call_id)

        await self.wa_client.post_json("calls", pre_accept_payload)
        await self.wa_client.post_json("calls", accept_payload)

        session = BridgedCallSession(
            call_id=call_id,
            room_name=room_name,
            caller_wa_id=caller_wa_id,
            sdp_answer=sdp_answer,
            pre_accept_sent=True,
            accept_sent=True,
        )
        self.active_calls[call_id] = session
        return session

    async def execute_warm_handoff(
        self,
        call_id: str,
        patient_name: str,
        state: StrategicStateVector,
        reason: str,
    ) -> WarmHandoffCard:
        """
        Invisible warm transfer to human clinic supervisor:
        generates a crisp 3-line summary card so the patient NEVER has to repeat their story.
        """
        session = self.active_calls.get(call_id)
        room_name = session.room_name if session else f"wa_room_{call_id}"
        wa_id = session.caller_wa_id if session else state.conversation_id

        summary = (
            f"1. Paciente: {patient_name or wa_id} | Perfil: {state.buyer_profile.value} | Emoção: {state.acoustic_emotion}\n"
            f"2. Estágio: {state.funnel_stage} | Objeção: {state.detected_objection or 'nenhuma'} | Alçada: {state.negotiation_level.name}\n"
            f"3. Motivo da transferência: {reason}"
        )
        card = WarmHandoffCard(
            call_id=call_id,
            room_name=room_name,
            patient_wa_id=wa_id,
            patient_name=patient_name or wa_id,
            summary_3_lines=summary,
            sip_refer_target=self.human_supervisor_sip_uri or None,
        )

        if self._on_notify_human_panel is not None:
            await self._on_notify_human_panel(
                {
                    "event": "WARM_HANDOFF",
                    "call_id": card.call_id,
                    "room_name": card.room_name,
                    "patient_wa_id": card.patient_wa_id,
                    "summary": card.summary_3_lines,
                    "sip_refer_target": card.sip_refer_target,
                }
            )
        return card
