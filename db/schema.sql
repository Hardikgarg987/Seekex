-- Schema: link collection + form filling.
-- Supports 5 ATS platforms: ashby, workday, greenhouse, lever, oracle.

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
    detected_ats    TEXT DEFAULT 'unknown',       -- ashby|workday|greenhouse|lever|oracle|unknown
    job_title       TEXT,                         -- scraped from the job page at orchestrator time
    filter_reason   TEXT,                         -- why the link was skipped (title filter)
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

-- =========================================================================
-- Phase 2 tables
-- =========================================================================

-- Stores your standard answers keyed by question pattern.
-- The filler engine matches form questions against these entries using
-- exact → alias → fuzzy matching.
CREATE TABLE IF NOT EXISTS answer_pool (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    category        TEXT NOT NULL,           -- 'personal'|'education'|'work'|'preferences'|'resume'|'cover_letter'|'custom'
    question_pattern TEXT NOT NULL,          -- canonical question text
    answer_text     TEXT,                    -- the answer value
    answer_type     TEXT DEFAULT 'text',     -- 'text'|'select'|'radio'|'checkbox'|'file'|'date'
    file_path       TEXT,                    -- for file uploads (resume, cover letter PDF)
    aliases         TEXT,                    -- JSON array of alternate phrasings
    UNIQUE(category, question_pattern)
);

-- One row per employer ATS account you create (primarily for Workday,
-- where each employer has a separate instance requiring its own account).
CREATE TABLE IF NOT EXISTS accounts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    employer_domain TEXT NOT NULL UNIQUE,    -- e.g. "acme.myworkdayjobs.com"
    ats_type        TEXT NOT NULL,           -- 'ashby'|'workday'|'greenhouse'|'lever'|'oracle'
    email_used      TEXT NOT NULL,
    password        TEXT NOT NULL,           -- generated random password
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Tracks each application's lifecycle from initial queuing through
-- submission.  One row per job_link that enters the filling pipeline.
CREATE TABLE IF NOT EXISTS applications (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    job_link_id     INTEGER REFERENCES job_links(id),
    employer_name   TEXT,
    job_title       TEXT,                    -- scraped from the page
    ats_type        TEXT,
    account_id      INTEGER REFERENCES accounts(id),
    status          TEXT DEFAULT 'queued',
        -- queued|filling|filled|needs_review|approved|submitted|failed|skipped
    filled_fields   TEXT,                    -- JSON: {field_label: filled_value}
    unmapped_fields TEXT,                    -- JSON: [field_labels agent couldn't map]
    screenshot_path TEXT,                    -- full-page screenshot before submit
    error_log       TEXT,                    -- if status='failed', what went wrong
    checkpoint_data TEXT,                    -- JSON: {step, data} for crash recovery
    filled_at       TIMESTAMP,
    reviewed_at     TIMESTAMP,
    submitted_at    TIMESTAMP,
    notes           TEXT,                    -- your manual notes from review queue
    inserted_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_applications_status ON applications(status);
CREATE INDEX IF NOT EXISTS idx_applications_job_link ON applications(job_link_id);
