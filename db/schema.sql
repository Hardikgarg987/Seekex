-- Phase 1 schema: link collection only.
-- Phase 2 will add tables for answer_pool, accounts, otp_queue, applications.

CREATE TABLE IF NOT EXISTS job_links (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source          TEXT NOT NULL,              -- 'telegram' | 'whatsapp_export'
    source_name     TEXT NOT NULL,               -- channel/group display name
    message_id      TEXT,                        -- telegram message id, for resume/dedup
    posted_at       TIMESTAMP,
    raw_message     TEXT,
    extracted_url   TEXT NOT NULL,
    normalized_url  TEXT NOT NULL UNIQUE,
    domain          TEXT,
    detected_ats    TEXT DEFAULT 'unknown',       -- workday|oracle|greenhouse|google_form|unknown
    status          TEXT DEFAULT 'new',           -- new|queued|filled|needs_review|submitted|failed|skipped
    inserted_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_job_links_status ON job_links(status);
CREATE INDEX IF NOT EXISTS idx_job_links_source_name ON job_links(source_name);

-- Tracks the last Telegram message id ingested per channel, so polling
-- runs can resume without re-scanning full history each time.
CREATE TABLE IF NOT EXISTS ingestion_cursor (
    source_name     TEXT PRIMARY KEY,
    last_message_id TEXT,
    updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
