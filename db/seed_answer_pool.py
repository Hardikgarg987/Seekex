"""Loads answer_pool_seed.yaml into the answer_pool database table.

Idempotent: uses INSERT OR REPLACE so re-running updates existing
entries without duplicating them.

Usage:
    python -m db.seed_answer_pool
"""
import json
import os
import sys
import logging
from pathlib import Path

import yaml
from dotenv import load_dotenv

from db.init_db import get_connection, init_db

load_dotenv()
logger = logging.getLogger(__name__)

DB_PATH = os.getenv("DB_PATH", "db/job_pipeline.db")
SEED_PATH = os.getenv("ANSWER_POOL_SEED_PATH", "config/answer_pool_seed.yaml")


def load_seed(seed_path: str) -> list[dict]:
    """Parse the YAML seed file into a flat list of answer_pool rows."""
    with open(seed_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    rows = []
    for category, entries in data.items():
        for entry in entries:
            rows.append({
                "category": category,
                "question_pattern": entry["question"],
                "answer_text": entry.get("answer"),
                "answer_type": entry.get("answer_type", "text"),
                "file_path": entry.get("file_path"),
                "aliases": json.dumps(entry.get("aliases", [])),
            })
    return rows


def seed_answer_pool(db_path: str = DB_PATH, seed_path: str = SEED_PATH) -> int:
    """Insert/update all answer pool entries from the seed file.
    Returns the number of rows upserted."""
    init_db(db_path)
    conn = get_connection(db_path)
    rows = load_seed(seed_path)

    upserted = 0
    for row in rows:
        conn.execute(
            """
            INSERT INTO answer_pool
                (category, question_pattern, answer_text, answer_type, file_path, aliases)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(category, question_pattern) DO UPDATE SET
                answer_text  = excluded.answer_text,
                answer_type  = excluded.answer_type,
                file_path    = excluded.file_path,
                aliases      = excluded.aliases
            """,
            (
                row["category"],
                row["question_pattern"],
                row["answer_text"],
                row["answer_type"],
                row["file_path"],
                row["aliases"],
            ),
        )
        upserted += 1

    conn.commit()
    conn.close()
    logger.info("Upserted %d answer pool entries from %s", upserted, seed_path)
    return upserted


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    count = seed_answer_pool()
    print(f"Seeded {count} answer pool entries into {DB_PATH}")
