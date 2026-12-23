from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional

HttpBytesPostFn = Callable[[str, Dict[str, str], bytes, float], Awaitable[Dict[str, Any]]]


@dataclass
class TranscriptionResult:
    transcript: str
    confidence: float
    duration_seconds: float
    provider: str = "deepgram-nova-3"


async def _default_http_bytes_post(
    url: str, headers: Dict[str, str], body: bytes, timeout: float
) -> Dict[str, Any]:
    import httpx

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, headers=headers, content=body)
        resp.raise_for_status()
        return resp.json()


class DeepgramSTTClient:
    """
    Ultra-low-latency streaming/prerecorded pt-BR STT via Deepgram Nova-3.
    Designed for WhatsApp OGG/Opus voice notes (PTT) with noisy mobile environments.
    """

    def __init__(
        self,
        api_key: str,
        model: str = "nova-3",
        language: str = "pt-BR",
        timeout_sec: float = 8.0,
        http_post: Optional[HttpBytesPostFn] = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.language = language
        self.timeout_sec = timeout_sec
        self._http_post = http_post or _default_http_bytes_post

    async def transcribe_audio(
        self, audio_bytes: bytes, content_type: str = "audio/ogg"
    ) -> TranscriptionResult:
        if not self.api_key:
            raise RuntimeError("DEEPGRAM_API_KEY não configurada.")

        url = (
            f"https://api.deepgram.com/v1/listen"
            f"?model={self.model}&language={self.language}&smart_format=true&punctuate=true"
        )
        headers = {
            "Authorization": f"Token {self.api_key}",
            "Content-Type": content_type,
        }
        data = await self._http_post(url, headers, audio_bytes, self.timeout_sec)

        channels = data.get("results", {}).get("channels", [])
        alt = channels[0]["alternatives"][0] if channels and channels[0].get("alternatives") else {}
        transcript = str(alt.get("transcript", "")).strip()
        confidence = float(alt.get("confidence", 0.0))
        duration = float(data.get("metadata", {}).get("duration", 0.0))

        return TranscriptionResult(
            transcript=transcript,
            confidence=confidence,
            duration_seconds=duration,
            provider=f"deepgram-{self.model}",
        )
