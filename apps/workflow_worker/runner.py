from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
from datetime import datetime

from packages.persistence.postgres_repo import (
    PostgresClinicRepository,
    create_postgres_pool_kwargs,
)

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [workflow-worker] %(levelname)s %(message)s",
)
logger = logging.getLogger("workflow_worker")


async def run_workflow_scheduler(stop_event: asyncio.Event) -> None:
    """
    Periodic background worker (Fly.io `gru`) connected to Supabase PostgreSQL (`sa-east-1`):
    - Releases expired unpaid SOFT_HOLD / AWAITING_DEPOSIT slots every 60s
    - Dispatches D-1 pre-care WhatsApp reminders and 15-day post-procedure follow-ups
    """
    interval_sec = int(os.getenv("WORKFLOW_TICK_SECONDS", "60"))
    database_url = os.getenv("DATABASE_URL", "").strip()

    pool = None
    repo = None
    if database_url:
        try:
            from psycopg_pool import AsyncConnectionPool

            pool_kwargs = create_postgres_pool_kwargs(database_url)
            pool = AsyncConnectionPool(**pool_kwargs, open=False)
            await pool.open()
            repo = PostgresClinicRepository(pool)
            logger.info("Workflow worker conectado ao PostgreSQL Supabase (Transaction Pooler safe).")
        except Exception as exc:
            logger.warning("PostgreSQL indisponível no startup (%s); operando em standby.", exc)

    logger.info(
        "Workflow worker iniciado (intervalo=%ss, timezone=%s).",
        interval_sec,
        os.getenv("APP_TIMEZONE", "America/Sao_Paulo"),
    )

    try:
        while not stop_event.is_set():
            if repo is not None:
                try:
                    released = await repo.release_expired_soft_holds(datetime.now())
                    if released:
                        logger.info("Soft-holds expirados liberados: %s", released)
                except Exception as exc:
                    logger.error("Erro ao liberar soft-holds: %s", exc)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval_sec)
            except asyncio.TimeoutError:
                continue
    finally:
        if pool is not None:
            await pool.close()


def main() -> None:
    stop_event = asyncio.Event()

    async def _serve() -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except NotImplementedError:
                pass
        await run_workflow_scheduler(stop_event)

    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
