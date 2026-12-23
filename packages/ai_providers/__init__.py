"""Multi-provider AI clients with automatic failover (Deepgram, ElevenLabs, Cartesia, Groq, Cerebras, Claude)."""

from .llm_reasoner import ReasonerLLMClient
from .llm_talker import CLINIC_TOOL_SCHEMAS, TalkerLLMClient, TalkerProviderEndpoint
from .stt_deepgram import DeepgramSTTClient, TranscriptionResult
from .tts_audio import SpeechSynthesizer, SynthesizedAudio, transcode_to_whatsapp_ogg_opus

__all__ = [
    "CLINIC_TOOL_SCHEMAS",
    "DeepgramSTTClient",
    "ReasonerLLMClient",
    "SpeechSynthesizer",
    "SynthesizedAudio",
    "TalkerLLMClient",
    "TalkerProviderEndpoint",
    "TranscriptionResult",
    "transcode_to_whatsapp_ogg_opus",
]
