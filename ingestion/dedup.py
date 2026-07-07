"""Insert-with-dedup logic for job_links rows."""
import sqlite3


def insert_job_link(conn: sqlite3.Connection, row: dict) -> bool:
    """Insert a job link row. Returns True if inserted, False if it was
    a duplicate (same normalized_url already present)."""
    try:
        conn.execute(
            """
            INSERT INTO job_links
                (source, source_name, message_id, posted_at, raw_message,
                 extracted_url, normalized_url, domain, detected_ats, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'new')
            """,
            (
                row["source"],
                row["source_name"],
                row.get("message_id"),
                row.get("posted_at"),
                row.get("raw_message"),
                row["extracted_url"],
                row["normalized_url"],
                row.get("domain"),
                row.get("detected_ats", "unknown"),
            ),
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        # normalized_url UNIQUE constraint hit -> already have this link
        conn.rollback()
        return False


def get_cursor(conn: sqlite3.Connection, source_name: str) -> str | None:
    row = conn.execute(
        "SELECT last_message_id FROM ingestion_cursor WHERE source_name = ?",
        (source_name,),
    ).fetchone()
    return row["last_message_id"] if row else None


def update_cursor(conn: sqlite3.Connection, source_name: str, last_message_id: str) -> None:
    conn.execute(
        """
        INSERT INTO ingestion_cursor (source_name, last_message_id, updated_at)
        VALUES (?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(source_name) DO UPDATE SET
            last_message_id = excluded.last_message_id,
            updated_at = CURRENT_TIMESTAMP
        """,
        (source_name, last_message_id),
    )
    conn.commit()
