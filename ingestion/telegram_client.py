"""Telegram ingestion service.

Reads messages from configured channels/groups (that you are already a
member of), extracts job links, classifies them, and stores new ones in
the database with dedup. Uses telethon's official MTProto client — this
reads channels through your own account the same way the Telegram app
does, not a scraper against ToS.

Usage:
    python ingestion/telegram_client.py            # one-shot batch pull
    python ingestion/telegram_client.py --listen   # live event listener
"""
import argparse
import asyncio
import logging
import os
from pathlib import Path

import yaml
from dotenv import load_dotenv
from telethon import TelegramClient, events
from telethon.tl.custom.message import Message

from db.init_db import get_connection, init_db
from ingestion.url_extractor import extract_and_classify
from ingestion.dedup import insert_job_link, get_cursor, update_cursor

logger = logging.getLogger(__name__)

load_dotenv()

API_ID = os.getenv("TELEGRAM_API_ID")
API_HASH = os.getenv("TELEGRAM_API_HASH")
SESSION_NAME = os.getenv("TELEGRAM_SESSION_NAME", "job_pipeline_session")
DB_PATH = os.getenv("DB_PATH", "db/job_pipeline.db")
CHANNELS_CONFIG_PATH = os.getenv("CHANNELS_CONFIG_PATH", "config/channels.yaml")


def load_channels(config_path: str) -> list[dict]:
    with open(config_path, "r") as f:
        config = yaml.safe_load(f)
    return config.get("channels", [])


def message_to_rows(message: Message, source_name: str, source: str = "telegram") -> list[dict]:
    """Convert a single telethon Message into zero or more job_links rows
    (one per URL found in the message text)."""
    text = message.message or ""
    extracted = extract_and_classify(text)
    rows = []
    for item in extracted:
        rows.append({
            "source": source,
            "source_name": source_name,
            "message_id": str(message.id),
            "posted_at": message.date.isoformat() if message.date else None,
            "raw_message": text,
            **item,
        })
    return rows


async def ingest_batch(client: TelegramClient, channels: list[dict]) -> int:
    """One-shot pull: for each configured channel, fetch messages newer
    than the saved cursor, extract links, insert new ones."""
    conn = get_connection(DB_PATH)
    total_inserted = 0

    for ch in channels:
        source_name = ch["name"]
        identifier = ch["identifier"]
        last_id = get_cursor(conn, source_name)
        min_id = int(last_id) if last_id else 0

        entity = await client.get_entity(identifier)
        newest_id_seen = min_id

        async for message in client.iter_messages(entity, min_id=min_id, reverse=True):
            if not message.message:
                continue
            rows = message_to_rows(message, source_name)
            for row in rows:
                inserted = insert_job_link(conn, row)
                if inserted:
                    total_inserted += 1
            newest_id_seen = max(newest_id_seen, message.id)

        if newest_id_seen > min_id:
            update_cursor(conn, source_name, str(newest_id_seen))

    conn.close()
    return total_inserted


async def listen_live(client: TelegramClient, channels: list[dict]) -> None:
    """Live mode: keep the client running and process new messages as
    they arrive in any configured channel."""
    identifiers = [ch["identifier"] for ch in channels]
    name_by_identifier = {ch["identifier"]: ch["name"] for ch in channels}
    entities = [await client.get_entity(i) for i in identifiers]

    conn = get_connection(DB_PATH)

    @client.on(events.NewMessage(chats=entities))
    async def handler(event):
        source_name = name_by_identifier.get(
            getattr(event.chat, "username", None) and f"@{event.chat.username}",
            getattr(event.chat, "title", "unknown_source"),
        )
        rows = message_to_rows(event.message, source_name)
        inserted_count = sum(insert_job_link(conn, row) for row in rows)
        if inserted_count:
            logger.info("[live] +%d new link(s) from %s", inserted_count, source_name)

    logger.info("Listening for new messages... (Ctrl+C to stop)")
    await client.run_until_disconnected()


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--listen", action="store_true", help="Run in live listener mode instead of one-shot batch")
    args = parser.parse_args()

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
    await client.start()  # first run: interactive phone/code login, then session is cached

    if args.listen:
        await listen_live(client, channels)
    else:
        count = await ingest_batch(client, channels)
        logger.info("Ingested %d new job link(s) across %d channel(s).", count, len(channels))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(main())
