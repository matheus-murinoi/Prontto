from __future__ import annotations

import asyncio
import hashlib
import hmac
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional


@dataclass
class WhatsAppConfig:
    phone_number_id: str
    access_token: str
    api_version: str = "v21.0"
    app_secret: str = ""

    @property
    def graph_root(self) -> str:
        return f"https://graph.facebook.com/{self.api_version}"

    @property
    def base_url(self) -> str:
        return f"{self.graph_root}/{self.phone_number_id}"


def verify_meta_webhook_signature(
    raw_body: bytes, signature_header: str, app_secret: str
) -> bool:
    """Validates Meta `X-Hub-Signature-256: sha256=<hex>` header against WHATSAPP_APP_SECRET."""
    if not app_secret:
        return True
    if not signature_header.startswith("sha256="):
        return False
    received = signature_header.split("=", 1)[1].strip()
    expected = hmac.new(
        app_secret.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, received)


def split_into_natural_bubbles(text: str, max_chars_per_bubble: int = 110) -> List[str]:
    """
    Breaks a WhatsApp reply into 1-3 short, human-paced bubbles instead of an instant wall of text.
    """
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]
    if not sentences:
        return []
    bubbles: List[str] = []
    current = ""
    for sent in sentences:
        candidate = f"{current} {sent}".strip() if current else sent
        if len(candidate) <= max_chars_per_bubble:
            current = candidate
        else:
            if current:
                bubbles.append(current)
            current = sent
    if current:
        bubbles.append(current)
    return bubbles[:3]


class WhatsAppCloudClient:
    """
    Official WhatsApp Business Cloud API payload builder & async HTTP client:
    - Calling API (`pre_accept` + `accept` with WebRTC SDP Answer)
    - Media download (incoming PTT voice notes & patient photos)
    - OGG/Opus media upload + Voice Note PTT (`voice: true`)
    - Interactive confirmation buttons (Modo Gestor)
    - Rich assets (Quote PDF, Pix copy-paste) during live calls
    """

    def __init__(
        self,
        config: WhatsAppConfig,
        on_post_json: Optional[Callable[[str, Dict[str, Any]], Awaitable[Dict[str, Any]]]] = None,
        on_download_media: Optional[Callable[[str], Awaitable[bytes]]] = None,
        on_upload_audio: Optional[Callable[[bytes], Awaitable[str]]] = None,
    ) -> None:
        self.config = config
        self._custom_post_json = on_post_json
        self._custom_download_media = on_download_media
        self._custom_upload_audio = on_upload_audio

    def _auth_headers(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self.config.access_token}"}

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.config.access_token}",
            "Content-Type": "application/json",
        }

    def build_call_pre_accept_payload(self, call_id: str, sdp_answer: str) -> Dict[str, Any]:
        return {
            "messaging_product": "whatsapp",
            "call_id": call_id,
            "action": "pre_accept",
            "session": {"sdp_type": "answer", "sdp": sdp_answer},
        }

    def build_call_accept_payload(self, call_id: str) -> Dict[str, Any]:
        return {
            "messaging_product": "whatsapp",
            "call_id": call_id,
            "action": "accept",
        }

    def build_ptt_voice_note_payload(self, to_wa_id: str, uploaded_ogg_media_id: str) -> Dict[str, Any]:
        """`voice: true` makes the audio render as a native recorded voice note (PTT) in WhatsApp."""
        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to_wa_id,
            "type": "audio",
            "audio": {
                "id": uploaded_ogg_media_id,
                "voice": True,
            },
        }

    def build_text_payload(self, to_wa_id: str, body: str) -> Dict[str, Any]:
        has_store_link = "https://nandalin.com/cabide-livre" in body
        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to_wa_id,
            "type": "text",
            "text": {"preview_url": has_store_link, "body": body},
        }

    def build_mark_read_payload(self, message_id: str) -> Dict[str, Any]:
        return {
            "messaging_product": "whatsapp",
            "status": "read",
            "message_id": message_id,
        }

    def build_owner_confirmation_buttons(
        self, owner_wa_id: str, diff_id: str, summary_ptbr: str
    ) -> Dict[str, Any]:
        """1-tap WhatsApp interactive confirmation for Modo Gestor voice updates."""
        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": owner_wa_id,
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": summary_ptbr[:1024]},
                "action": {
                    "buttons": [
                        {
                            "type": "reply",
                            "reply": {"id": f"owner_confirm:{diff_id}", "title": "Ativar agora"},
                        },
                        {
                            "type": "reply",
                            "reply": {"id": f"owner_reject:{diff_id}", "title": "Cancelar"},
                        },
                    ]
                },
            },
        }

    def build_document_payload(
        self, to_wa_id: str, document_url: str, filename: str, caption: str
    ) -> Dict[str, Any]:
        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to_wa_id,
            "type": "document",
            "document": {
                "link": document_url,
                "filename": filename,
                "caption": caption,
            },
        }

    async def post_json(self, endpoint_suffix: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if self._custom_post_json is not None:
            return await self._custom_post_json(endpoint_suffix, payload)
        import logging
        import httpx

        url = f"{self.config.base_url}/{endpoint_suffix.lstrip('/')}"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, headers=self._headers(), json=payload)
            if resp.status_code >= 400:
                logging.getLogger("whatsapp_cloud").error(
                    "Meta Graph API %s em %s: %s",
                    resp.status_code,
                    endpoint_suffix,
                    resp.text[:600],
                )
            resp.raise_for_status()
            return resp.json()

    async def download_media(self, media_id: str) -> bytes:
        """2-step official Meta Cloud API media download (resolve URL -> fetch binary)."""
        if self._custom_download_media is not None:
            return await self._custom_download_media(media_id)
        import httpx

        async with httpx.AsyncClient(timeout=15.0) as client:
            meta_resp = await client.get(
                f"{self.config.graph_root}/{media_id}", headers=self._auth_headers()
            )
            meta_resp.raise_for_status()
            media_url = meta_resp.json()["url"]
            bin_resp = await client.get(media_url, headers=self._auth_headers())
            bin_resp.raise_for_status()
            return bin_resp.content

    async def upload_ogg_voice_note(self, ogg_bytes: bytes) -> str:
        """Uploads OGG/Opus audio to Meta Media API and returns `media_id`."""
        if self._custom_upload_audio is not None:
            return await self._custom_upload_audio(ogg_bytes)
        import httpx

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{self.config.base_url}/media",
                headers=self._auth_headers(),
                data={"messaging_product": "whatsapp", "type": "audio/ogg"},
                files={"file": ("voice_note.ogg", ogg_bytes, "audio/ogg; codecs=opus")},
            )
            resp.raise_for_status()
            return str(resp.json()["id"])

    async def send_ptt_voice_note(self, to_wa_id: str, ogg_bytes: bytes) -> Dict[str, Any]:
        media_id = await self.upload_ogg_voice_note(ogg_bytes)
        payload = self.build_ptt_voice_note_payload(to_wa_id, media_id)
        return await self.post_json("messages", payload)

    async def send_text_bubbles(
        self, to_wa_id: str, text: str, pace_delay_sec: float = 0.0
    ) -> List[Dict[str, Any]]:
        bubbles = split_into_natural_bubbles(text)
        results: List[Dict[str, Any]] = []
        for idx, bubble in enumerate(bubbles):
            if idx > 0 and pace_delay_sec > 0:
                await asyncio.sleep(pace_delay_sec)
            results.append(await self.post_json("messages", self.build_text_payload(to_wa_id, bubble)))
        return results

    async def send_owner_confirmation(
        self, owner_wa_id: str, diff_id: str, summary_ptbr: str
    ) -> Dict[str, Any]:
        payload = self.build_owner_confirmation_buttons(owner_wa_id, diff_id, summary_ptbr)
        return await self.post_json("messages", payload)
