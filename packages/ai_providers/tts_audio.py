from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional

logger = logging.getLogger("tts_audio")

HttpJsonToBytesFn = Callable[[str, Dict[str, str], Dict[str, Any], float], Awaitable[bytes]]

# Ordered from most emotive & natural conversational pt-BR -> fastest fallback
ELEVENLABS_HUMAN_MODEL_CASCADE: List[str] = [
    "eleven_v4_turbo",
    "eleven_v3_conversational",
    "eleven_flash_v2_5",
]


@dataclass
class SynthesizedAudio:
    audio_bytes: bytes
    mime_type: str
    provider: str


async def _default_http_json_to_bytes(
    url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float
) -> bytes:
    import httpx

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        return resp.content


async def transcode_to_whatsapp_ogg_opus(input_audio_bytes: bytes) -> bytes:
    """
    Transcodes MP3/WAV/PCM audio into WhatsApp-native OGG/Opus (16kHz mono VoIP 24kbps)
    using in-memory ffmpeg pipes so messages render as real recorded PTT (`voice: true`).
    """
    if input_audio_bytes.startswith(b"OggS"):
        return input_audio_bytes

    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        "pipe:0",
        "-c:a",
        "libopus",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-b:a",
        "24k",
        "-vbr",
        "on",
        "-application",
        "voip",
        "-f",
        "ogg",
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate(input=input_audio_bytes)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg transcode falhou: {stderr.decode('utf-8', errors='ignore')}")
    return stdout


class SpeechSynthesizer:
    """
    Ultra-human pt-BR TTS with automatic multi-model & multi-provider failover:
    Primary:  ElevenLabs `eleven_v4_turbo` (emotive conversational prosody, 128kbps, low stability=0.35 for breathing/warmth)
    Fallback: ElevenLabs `eleven_v3_conversational` -> `eleven_flash_v2_5` -> Cartesia `sonic-3`
    """

    def __init__(
        self,
        elevenlabs_api_key: str = "",
        elevenlabs_voice_id: str = "",
        elevenlabs_model_id: str = "eleven_v4_turbo",
        cartesia_api_key: str = "",
        cartesia_voice_id: str = "",
        timeout_sec: float = 10.0,
        http_post_bytes: Optional[HttpJsonToBytesFn] = None,
    ) -> None:
        self.elevenlabs_api_key = elevenlabs_api_key
        self.elevenlabs_voice_id = elevenlabs_voice_id
        self.elevenlabs_model_id = elevenlabs_model_id
        self.cartesia_api_key = cartesia_api_key
        self.cartesia_voice_id = cartesia_voice_id
        self.timeout_sec = timeout_sec
        self._http_post = http_post_bytes or _default_http_json_to_bytes

    async def _synth_elevenlabs(
        self, text_ptbr: str, speed: float, model_id: str, voice_id: str
    ) -> SynthesizedAudio:
        url = (
            f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
            "?output_format=mp3_44100_128"
        )
        headers = {
            "xi-api-key": self.elevenlabs_api_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        }
        # Lower stability (0.35) gives natural Brazilian intonation, warmth, and micro-breathing
        voice_settings: Dict[str, Any] = {
            "stability": 0.35,
            "similarity_boost": 0.80,
            "speed": max(0.88, min(1.12, speed)),
        }
        if model_id == "eleven_multilingual_v2":
            voice_settings["style"] = 0.42
            voice_settings["use_speaker_boost"] = True
        elif model_id == "eleven_v3_conversational":
            voice_settings["use_speaker_boost"] = True

        payload = {
            "text": text_ptbr,
            "model_id": model_id,
            "language_code": "pt",
            "voice_settings": voice_settings,
        }
        raw = await self._http_post(url, headers, payload, self.timeout_sec)
        return SynthesizedAudio(
            audio_bytes=raw,
            mime_type="audio/mpeg",
            provider=f"elevenlabs-{model_id}",
        )

    async def _synth_cartesia(self, text_ptbr: str, speed: float) -> SynthesizedAudio:
        url = "https://api.cartesia.ai/tts/bytes"
        headers = {
            "X-API-Key": self.cartesia_api_key,
            "Cartesia-Version": "2025-04-16",
            "Content-Type": "application/json",
        }
        speed_tag = "slow" if speed < 0.96 else ("fast" if speed > 1.04 else "normal")
        payload = {
            "model_id": "sonic-3",
            "transcript": text_ptbr,
            "voice": {"mode": "id", "id": self.cartesia_voice_id},
            "language": "pt",
            "output_format": {
                "container": "mp3",
                "bit_rate": 128000,
                "sample_rate": 24000,
            },
            "__experimental_controls": {"speed": speed_tag},
        }
        raw = await self._http_post(url, headers, payload, self.timeout_sec)
        return SynthesizedAudio(
            audio_bytes=raw, mime_type="audio/mpeg", provider="cartesia-sonic-3"
        )

    async def synthesize_ptbr(
        self,
        text_ptbr: str,
        speed: float = 1.0,
        voice_id_override: Optional[str] = None,
    ) -> SynthesizedAudio:
        last_err: Optional[Exception] = None
        target_voice = (voice_id_override or self.elevenlabs_voice_id).strip()

        if self.elevenlabs_api_key and target_voice:
            cascade = [self.elevenlabs_model_id] + [
                m for m in ELEVENLABS_HUMAN_MODEL_CASCADE if m != self.elevenlabs_model_id
            ]
            for model_id in cascade:
                try:
                    return await self._synth_elevenlabs(text_ptbr, speed, model_id, target_voice)
                except Exception as exc:
                    last_err = exc
                    logger.warning("ElevenLabs %s falhou (%s); tentando fallback.", model_id, exc)

        if self.cartesia_api_key and self.cartesia_voice_id:
            return await self._synth_cartesia(text_ptbr, speed)

        if last_err is not None:
            raise last_err
        raise RuntimeError("Nenhum provedor TTS configurado (ElevenLabs ou Cartesia).")
