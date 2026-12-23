from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import sys

from apps.reasoner_worker.worker import ReasonerSidecar
from packages.memory.working_memory import WorkingMemoryStore

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [reasoner-worker] %(levelname)s %(message)s",
)
logger = logging.getLogger("reasoner_worker")


async def run_reasoner_loop(stop_event: asyncio.Event) -> None:
    """
    Async System 2 sidecar loop.
    In production (with REDIS_URL configured), consumes turn events from Redis List `reasoner:turns`
    via BLPOP and updates the StrategicStateVector without adding 1ms to voice latency.
    """
    memory = WorkingMemoryStore()
    sidecar = ReasonerSidecar(memory)
    redis_url = os.getenv("REDIS_URL", "").strip()

    redis_client = None
    if redis_url:
        try:
            import redis.asyncio as aioredis

            redis_client = aioredis.from_url(
                redis_url,
                decode_responses=True,
                socket_timeout=10.0,
                socket_connect_timeout=5.0,
                retry_on_timeout=True,
            )
            await redis_client.ping()
            logger.info("Reasoner Sidecar conectado ao Redis (%s).", redis_url.split("@")[-1])
        except Exception as exc:
            logger.warning("Redis indisponível no startup (%s); operando em standby.", exc)
            redis_client = None

    logger.info("Reasoner Sidecar ativo em modo assíncrono (zero bloqueio no Hot Path).")
    idle_poll_sec = float(os.getenv("REASONER_IDLE_POLL_SECONDS", "3.0"))

    while not stop_event.is_set():
        if redis_client is not None:
            try:
                raw = await redis_client.lpop("reasoner:turns")
                if raw:
                    payload = json.loads(raw)
                    state = await sidecar.analyze_turn_and_update_state(
                        conversation_id=payload["conversation_id"],
                        patient_utterance=payload["utterance"],
                        acoustic_emotion=payload.get("acoustic_emotion", "neutro"),
                    )
                    await redis_client.set(
                        f"estetica:state:{state.conversation_id}",
                        json.dumps(
                            {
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
                        ),
                        ex=7200,
                    )
                    # Drain queued turns immediately without sleeping
                    continue
            except Exception as exc:
                logger.error("Erro no loop Redis do Reasoner: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=idle_poll_sec)
        except asyncio.TimeoutError:
            continue

    if redis_client is not None:
        await redis_client.aclose()


def main() -> None:
    stop_event = asyncio.Event()

    async def _serve() -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except NotImplementedError:
                pass
        await run_reasoner_loop(stop_event)

    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
