"""Parses a WhatsApp chat export (.txt, produced via WhatsApp's native
"Export Chat" feature) and inserts any job links found into the same
database used by the Telegram ingestion pipeline.

This intentionally does NOT automate a WhatsApp account. You export the
chat yourself (WhatsApp > group > ... > More > Export Chat > Without Media)
and run this script against the resulting .txt file whenever you want to
sync it.

Usage:
    python ingestion/whatsapp_export_parser.py path/to/_chat.txt "Group Display Name"
"""
import argparse
import logging
import os
import re
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from db.init_db import get_connection, init_db
from ingestion.url_extractor import extract_and_classify
from ingestion.dedup import insert_job_link

logger = logging.getLogger(__name__)

load_dotenv()
DB_PATH = os.getenv("DB_PATH", "db/job_pipeline.db")

# Matches lines like: "[12/05/24, 9:41:03 AM] John Doe: message text"
# or Android format: "12/05/24, 9:41 AM - John Doe: message text"
LINE_PATTERN = re.compile(
    r'^\[?(?P<date>\d{1,2}/\d{1,2}/\d{2,4}),?\s+(?P<time>\d{1,2}:\d{2}(?::\d{2})?\s?(?:AM|PM|am|pm)?)\]?\s*[-]?\s*'
    r'(?P<sender>[^:]+):\s(?P<message>.*)$'
)


def parse_export(file_path: str) -> list[dict]:
    """Parse a WhatsApp export file into a list of {date, sender, message} dicts.
    Multi-line messages are appended to the previous message's text."""
    messages = []
    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.rstrip("\n")
            match = LINE_PATTERN.match(line)
            if match:
                messages.append({
                    "date": match.group("date"),
                    "time": match.group("time"),
                    "sender": match.group("sender").strip(),
                    "message": match.group("message"),
                })
            elif messages:
                # continuation of previous multi-line message
                messages[-1]["message"] += "\n" + line
    return messages


def ingest_whatsapp_export(file_path: str, group_name: str) -> int:
    init_db(DB_PATH)
    conn = get_connection(DB_PATH)
    messages = parse_export(file_path)

    inserted = 0
    for msg in messages:
        extracted = extract_and_classify(msg["message"])
        for item in extracted:
            row = {
                "source": "whatsapp_export",
                "source_name": group_name,
                "message_id": None,  # exports don't carry stable message IDs
                "posted_at": f"{msg['date']} {msg['time']}",
                "raw_message": msg["message"],
                **item,
            }
            if insert_job_link(conn, row):
                inserted += 1

    conn.close()
    return inserted


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("chat_file", help="Path to exported WhatsApp _chat.txt file")
    parser.add_argument("group_name", help="Display name to store as source_name")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    count = ingest_whatsapp_export(args.chat_file, args.group_name)
    logger.info("Ingested %d new job link(s) from WhatsApp export '%s'.", count, args.group_name)
