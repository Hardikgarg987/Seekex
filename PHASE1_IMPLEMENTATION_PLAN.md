# Phase 1 Implementation Plan — Link Collection (Stage 1)

Scope: pull job links from Telegram channels/groups into a structured DB,
then export/sync to an Excel sheet. Backend-heavy — no UI beyond the sheet
itself.

---

## 1. Objectives

- Continuously (or on a schedule) read messages from 3–4 Telegram
  channels/groups you belong to.
- Detect and extract job posting URLs from message text.
- Deduplicate and classify links (which ATS they likely belong to, if
  detectable from the URL).
- Persist to a database, and keep an Excel sheet in sync as the
  human-readable output.
- Provide a WhatsApp ingestion path that doesn't require automating a
  personal WhatsApp account.

---

## 2. Components

### 2.1 Telegram Ingestion Service
- **Library:** `telethon` (MTProto client) — works with your personal
  Telegram account/session to read channels and groups you're a member of.
  This is within Telegram's supported client API, not scraping.
- **Auth:** One-time interactive login (phone number + code) to generate a
  session file, reused on subsequent runs.
- **Polling model:** Two supported modes:
  - **Event-driven:** `telethon` event handler (`events.NewMessage`) listens
    live to configured channel IDs.
  - **Batch/cron:** periodic job (e.g., every 15 min) fetches messages
    since `last_seen_message_id` per channel.
- **Config:** a `channels.yaml` listing channel usernames/IDs to watch.

### 2.2 URL Extraction & Classification
- Regex-based URL extraction from message text (`re.findall` with a URL
  pattern), plus handling for Telegram's embedded link previews.
- Domain-based ATS pre-classification (cheap heuristic, refined later in
  Phase 2 with DOM inspection):
  - `myworkdayjobs.com` → `workday`
  - `oraclecloud.com`, `taleo.net` → `oracle`
  - `greenhouse.io` → `greenhouse`
  - `docs.google.com/forms` → `google_form`
  - else → `unknown`
- Basic dedup: hash of normalized URL (strip tracking params) checked
  against DB before insert.

### 2.3 WhatsApp Ingestion (ToS-compliant path)
Two options, both manual-trigger, no account automation:
1. **Telegram-forward bridge:** you forward relevant WhatsApp messages to a
   private Telegram channel you own → picked up by the same ingestion
   service above. Zero extra code needed.
2. **Chat export parser:** a small script that ingests a WhatsApp
   `_chat.txt` export (produced via WhatsApp's native "Export Chat"
   feature) on demand, parses it with the same URL-extraction logic, and
   inserts into the DB. Run manually/periodically as you export.

### 2.4 Database Layer
- **MVP:** SQLite (zero-setup, file-based). Swap to Postgres later if
  concurrency/scale demands it — schema stays the same.
- **Schema (`job_links` table):**

```sql
CREATE TABLE job_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,          -- 'telegram' | 'whatsapp_export'
    source_name TEXT NOT NULL,     -- channel/group name
    message_id TEXT,               -- for dedup/resume
    posted_at TIMESTAMP,
    raw_message TEXT,
    extracted_url TEXT NOT NULL,
    normalized_url TEXT NOT NULL UNIQUE,
    domain TEXT,
    detected_ats TEXT,             -- 'workday'|'oracle'|'greenhouse'|'google_form'|'unknown'
    status TEXT DEFAULT 'new',     -- new|queued|filled|needs_review|submitted|failed|skipped
    inserted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

### 2.5 Excel Sync
- `openpyxl`/`pandas`-based exporter that writes/updates `job_links.xlsx`
  from the DB — either full re-export on a schedule, or incremental append
  of new rows.
- Sheet columns mirror the DB schema (human-friendly column order):
  `Source | Group | Posted At | Job URL | Detected ATS | Status | Notes`.
- Excel is a **read-mostly mirror** of the DB — DB remains the source of
  truth so Stage 2 can update `status` reliably without fighting manual
  spreadsheet edits.

---

## 3. Folder structure

```
job-pipeline/
├── PROJECT_OVERVIEW.md
├── PHASE1_IMPLEMENTATION_PLAN.md
├── config/
│   └── channels.yaml
├── db/
│   ├── schema.sql
│   └── job_pipeline.db          (generated)
├── ingestion/
│   ├── telegram_client.py       # telethon session + listeners
│   ├── url_extractor.py         # regex + ATS classification
│   ├── whatsapp_export_parser.py
│   └── dedup.py
├── export/
│   └── excel_sync.py            # DB -> job_links.xlsx
├── scheduler/
│   └── run_polling.py           # cron/APScheduler entrypoint
└── requirements.txt
```

---

## 4. Build steps (in order)

1. **Project scaffolding** — repo structure above, `requirements.txt`
   (`telethon`, `openpyxl`, `pandas`, `pyyaml`, `apscheduler`).
2. **DB schema** — create SQLite DB from `schema.sql`.
3. **Telegram auth** — one-time interactive script to generate/save a
   `telethon` session file.
4. **URL extractor + ATS classifier** — pure function, unit-testable in
   isolation with sample message strings.
5. **Telegram ingestion service** — connect to configured channels, pull
   messages, run extractor, insert into DB with dedup check.
6. **WhatsApp export parser** — same extractor reused, parses exported
   `.txt`.
7. **Excel sync module** — DB → `job_links.xlsx`, run after each ingestion
   batch.
8. **Scheduler entrypoint** — wraps steps 5–7 into a repeatable job
   (cron or APScheduler interval).
9. **Smoke test** — point at 1 real channel, verify links land correctly
   in DB and sheet, confirm dedup works on a re-run.
10. **Scale to all 3–4 channels/groups** + WhatsApp bridge, confirm status
    column is ready for Stage 2 to consume.

---

## 5. Deliverable at end of Phase 1

- A running ingestion service you can start/stop or schedule.
- `job_links.xlsx`, continuously up to date, with every job link, its
  source, and a best-guess ATS classification.
- A clean `status='new'` queue for Phase 2 to pick up and process.

---

## 6. Explicit Phase 1 boundaries

- No form-filling, no browser automation — that's entirely Phase 2.
- No WhatsApp account automation — only Telegram-forward or manual-export
  paths.
- No decisions made about which links to apply to — Stage 1 only collects
  and classifies; you (or Phase 2's review queue) decide what happens
  next.
