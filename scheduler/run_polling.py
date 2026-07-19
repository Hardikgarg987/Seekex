"""Scheduler entrypoint — runs both Phase 1 (ingestion) and Phase 2
(form filling) on configurable schedules.

Phase 1: Telegram batch ingestion → Excel sync (every POLL_INTERVAL_MINUTES)
Phase 2: Form-filling orchestrator (at AGENT_RUN_TIMES, e.g. 09:00, 13:00, 18:00)

Usage:
    python -m scheduler.run_polling                # run both phases
    python -m scheduler.run_polling --ingestion     # Phase 1 only
    python -m scheduler.run_polling --filler        # Phase 2 only

For production, you can also use system cron or Task Scheduler to invoke
the individual modules directly.
"""
import argparse
import asyncio
import logging
import os

from dotenv import load_dotenv

logger = logging.getLogger(__name__)

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from ingestion.telegram_client import (
    ingest_batch,
    load_channels,
    API_ID,
    API_HASH,
    SESSION_NAME,
    CHANNELS_CONFIG_PATH,
)
from telethon import TelegramClient
from db.init_db import get_connection, init_db
from export.excel_sync import export_to_excel
from export.applications_sync import export_applications
from fillers.answer_pool import AnswerPool
from worker.orchestrator import Orchestrator

load_dotenv()
DB_PATH = os.getenv("DB_PATH", "db/job_pipeline.db")
POLL_INTERVAL_MINUTES = int(os.getenv("POLL_INTERVAL_MINUTES", "15"))
AGENT_RUN_TIMES = os.getenv("AGENT_RUN_TIMES", "09:00,13:00,18:00")


async def run_ingestion_cycle(client: TelegramClient, channels: list[dict]) -> None:
    """Phase 1: pull new links from Telegram → sync to Excel."""
    try:
        inserted = await ingest_batch(client, channels)
        exported = export_to_excel()
        logger.info("[ingestion] +%d new link(s), %d total in sheet", inserted, exported)
    except Exception as e:
        logger.error("[ingestion] cycle failed: %s", e)


async def run_filler_cycle() -> None:
    """Phase 2: fill forms for 'new' job links → sync applications Excel."""
    try:
        conn = get_connection(DB_PATH)
        answer_pool = AnswerPool(conn)
        orchestrator = Orchestrator(conn, answer_pool)

        summary = await orchestrator.run_cycle()
        logger.info("[filler] cycle complete: %s", summary)

        # Sync applications Excel
        app_count = export_applications()
        logger.info("[filler] exported %d application(s) to Excel", app_count)

        conn.close()
    except Exception as e:
        logger.error("[filler] cycle failed: %s", e)


async def main():
    parser = argparse.ArgumentParser(description="Seekex scheduler")
    parser.add_argument("--ingestion", action="store_true",
                        help="Run Phase 1 (ingestion) only")
    parser.add_argument("--filler", action="store_true",
                        help="Run Phase 2 (form filling) only")
    args = parser.parse_args()

    run_both = not args.ingestion and not args.filler

    init_db(DB_PATH)

    scheduler = AsyncIOScheduler()
    client = None

    # ── Phase 1: Telegram ingestion ──────────────────────────────────
    if args.ingestion or run_both:
        if not API_ID or not API_HASH:
            if args.ingestion:
                raise SystemExit(
                    "TELEGRAM_API_ID / TELEGRAM_API_HASH not set. "
                    "Get them from https://my.telegram.org"
                )
            else:
                logger.warning("Telegram credentials not set — skipping ingestion")
        else:
            channels = load_channels(CHANNELS_CONFIG_PATH)
            if not channels:
                logger.warning("No channels in %s — skipping ingestion",
                              CHANNELS_CONFIG_PATH)
            else:
                client = TelegramClient(SESSION_NAME, int(API_ID), API_HASH)
                await client.start()

                scheduler.add_job(
                    run_ingestion_cycle,
                    "interval",
                    minutes=POLL_INTERVAL_MINUTES,
                    args=[client, channels],
                    next_run_time=None,
                    id="ingestion",
                )
                logger.info("Ingestion scheduled every %d min", POLL_INTERVAL_MINUTES)

                # Run first ingestion immediately
                await run_ingestion_cycle(client, channels)

    # ── Phase 2: Form-filling agent ──────────────────────────────────
    if args.filler or run_both:
        for time_str in AGENT_RUN_TIMES.split(","):
            time_str = time_str.strip()
            if not time_str:
                continue
            try:
                hour, minute = time_str.split(":")
                scheduler.add_job(
                    run_filler_cycle,
                    "cron",
                    hour=int(hour),
                    minute=int(minute),
                    id=f"filler_{time_str}",
                )
                logger.info("Filler scheduled at %s", time_str)
            except ValueError:
                logger.error("Invalid time format in AGENT_RUN_TIMES: '%s'", time_str)

        # If --filler only, run immediately once
        if args.filler:
            await run_filler_cycle()

    scheduler.start()

    if client:
        logger.info("Scheduler running (Ctrl+C to stop)")
        try:
            await client.run_until_disconnected()
        except (KeyboardInterrupt, SystemExit):
            pass
        finally:
            scheduler.shutdown()
    else:
        # No Telegram client — just run the scheduler loop
        logger.info("Scheduler running (filler only, Ctrl+C to stop)")
        try:
            while True:
                await asyncio.sleep(60)
        except (KeyboardInterrupt, SystemExit):
            scheduler.shutdown()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    asyncio.run(main())
