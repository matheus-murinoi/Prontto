from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys

from apps.voice_worker.agent import ClinicTalkerPipeline, VoicePipelineConfig
from apps.voice_worker.livekit_session import build_livekit_agent_entrypoint
from packages.domain_clinic.scheduling_engine import MultiResourceSchedulingEngine
from packages.integrations.payments_pix import PixGatewayClient
from packages.integrations.whatsapp_cloud import WhatsAppCloudClient, WhatsAppConfig
from packages.memory.patient_graph import PatientDossierStore
from packages.memory.redis_store import create_working_memory_store

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [voice-worker] %(levelname)s %(message)s",
)
logger = logging.getLogger("voice_worker")


async def _run_standby_loop(stop_event: asyncio.Event) -> None:
    """Keeps worker healthy in Fly.io `gru` while LiveKit credentials are being configured."""
    memory = create_working_memory_store(os.getenv("REDIS_URL"))
    pipeline = ClinicTalkerPipeline(
        memory=memory,
        clinic_name=os.getenv("CLINIC_NAME", "Clínica Estética"),
        config=VoicePipelineConfig(),
    )
    logger.info(
        "Voice worker pronto em standby (stt=%s, talker=%s, tts=%s). "
        "Defina LIVEKIT_URL, LIVEKIT_API_KEY e LIVEKIT_API_SECRET para conectar ao LiveKit Cloud.",
        pipeline.config.stt_primary,
        pipeline.config.talker_primary,
        pipeline.config.tts_primary,
    )
    await stop_event.wait()


def main() -> None:
    livekit_url = os.getenv("LIVEKIT_URL", "").strip()
    livekit_key = os.getenv("LIVEKIT_API_KEY", "").strip()
    livekit_secret = os.getenv("LIVEKIT_API_SECRET", "").strip()

    if livekit_url and livekit_key and livekit_secret:
        try:
            from livekit.agents import WorkerOptions, cli  # type: ignore
        except ImportError:
            logger.warning(
                "LIVEKIT_* configuradas, mas extra `[voice]` não instalado nesta imagem. "
                "Compile com `--build-arg INSTALL_EXTRAS=voice,reasoner`."
            )
        else:
            memory = create_working_memory_store(os.getenv("REDIS_URL"))
            patients = PatientDossierStore()
            wa_client = WhatsAppCloudClient(
                WhatsAppConfig(
                    phone_number_id=os.getenv("WHATSAPP_PHONE_NUMBER_ID", ""),
                    access_token=os.getenv("WHATSAPP_ACCESS_TOKEN", ""),
                )
            )
            pix_client = PixGatewayClient(
                webhook_secret=os.getenv("ASAAS_WEBHOOK_TOKEN", ""),
                api_key=os.getenv("ASAAS_API_KEY", ""),
            )
            scheduler = MultiResourceSchedulingEngine({}, [], [], [], [])
            entrypoint_fn = build_livekit_agent_entrypoint(
                memory=memory,
                patients=patients,
                procedures={},
                packages={},
                scheduler=scheduler,
                wa_client=wa_client,
                pix_client=pix_client,
            )
            logger.info("Iniciando LiveKit Agents v1 worker conectado a %s...", livekit_url)
            cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint_fn))
            return

    stop_event = asyncio.Event()

    async def _serve() -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except NotImplementedError:
                pass
        await _run_standby_loop(stop_event)

    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
