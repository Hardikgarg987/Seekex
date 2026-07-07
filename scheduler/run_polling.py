"""Scheduler entrypoint: periodically runs Telegram batch ingestion,
then re-syncs the Excel sheet, on a fixed interval.

Usage:
    python scheduler/run_polling.py
    (runs immediately once, then every POLL_INTERVAL_MINUTES thereafter;
     Ctrl+C to stop)

For production use, this can instead be triggered by system cron and run
once per invocation -- set POLL_INTERVAL_MINUTES and use whichever fits
your deployment (this script's built-in loop, or an external cron entry
calling `python ingestion/telegram_client.py && python export/excel_sync.py`).
"""
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv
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
from db.init_db import init_db
from export.excel_sync import export_to_excel

load_dotenv()
DB_PATH = os.getenv("DB_PATH", "db/job_pipeline.db")
POLL_INTERVAL_MINUTES = int(os.getenv("POLL_INTERVAL_MINUTES", "15"))


async def run_cycle(client: TelegramClient, channels: list[dict]) -> None:
    inserted = await ingest_batch(client, channels)
    exported = export_to_excel()
    print(f"[cycle] +{inserted} new link(s) ingested, {exported} total row(s) in sheet.")


async def main():
    if not API_ID or not API_HASH:
        raise SystemExit(
            "TELEGRAM_API_ID / TELEGRAM_API_HASH not set. "
            "Get them from https://my.telegram.org and put them in your .env file."
        )

    init_db(DB_PATH)
    channels = load_channels(CHANNELS_CONFIG_PATH)
    if not channels:
        raise SystemExit(f"No channels configured in {CHANNELS_CONFIG_PATH}")

    client = TelegramClient(SESSION_NAME, int(API_ID), API_HASH)
    await client.start()

    scheduler = AsyncIOScheduler()
    scheduler.add_job(
        run_cycle,
        "interval",
        minutes=POLL_INTERVAL_MINUTES,
        args=[client, channels],
        next_run_time=None,  # we trigger the first run manually below
    )
    scheduler.start()

    print(f"Running first ingestion cycle immediately, then every {POLL_INTERVAL_MINUTES} min...")
    await run_cycle(client, channels)

    try:
        await client.run_until_disconnected()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        scheduler.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
