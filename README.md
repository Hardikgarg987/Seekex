# Job Application Pipeline — Phase 1 (Link Collection)

Backend-heavy service that pulls job links from Telegram channels/groups
(and a ToS-safe WhatsApp export path) into a SQLite database and a
human-readable Excel sheet. See `PROJECT_OVERVIEW.md` and
`PHASE1_IMPLEMENTATION_PLAN.md` for the full design.

## Setup

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Edit .env:
#   - Get TELEGRAM_API_ID / TELEGRAM_API_HASH from https://my.telegram.org
```

Edit `config/channels.yaml` with the actual Telegram channel/group
usernames or IDs you want monitored (see comments in the file — includes
a slot for a "WhatsApp bridge" channel you forward messages into).

## Initialize the database

```bash
python3 db/init_db.py
```

## Run ingestion

**One-shot batch pull** (good for a first run or cron-triggered use):
```bash
python3 ingestion/telegram_client.py
python3 export/excel_sync.py
```
First run will prompt for your phone number + login code interactively
(one-time Telegram auth); after that, a session file is cached and reused.

**Live listener** (keeps running, ingests new messages as they arrive):
```bash
python3 ingestion/telegram_client.py --listen
```

**Scheduled loop** (runs immediately, then every `POLL_INTERVAL_MINUTES`,
ingesting + re-exporting to Excel each cycle):
```bash
python3 scheduler/run_polling.py
```

## WhatsApp links (manual export path — no account automation)

1. In WhatsApp: open the group → ⋮ → More → Export Chat → Without Media.
2. Run:
   ```bash
   python3 ingestion/whatsapp_export_parser.py path/to/_chat.txt "Group Display Name"
   python3 export/excel_sync.py
   ```

## Output

`export/job_links.xlsx` — synced from the database on every export run.
Columns: Source, Group, Posted At, Job URL, Domain, Detected ATS, Status,
Raw Message.

`Status` starts as `new` for every row and is the field Phase 2 will
update as links move through the review/apply pipeline. Editing the
sheet by hand doesn't affect pipeline state — the database is the source
of truth and the sheet is a read-mostly mirror.

## Verified in this build

- URL extraction + ATS classification tested against sample Workday,
  Oracle, Greenhouse, and Google Forms links — all classified correctly.
- WhatsApp export parser tested against a sample multi-line chat export —
  correctly parsed single-line and message-then-URL-on-next-line formats.
- Dedup confirmed: re-ingesting the same source produces 0 new rows.
- Excel export confirmed: correct columns, formatting, and data round-trip
  verified via pandas read-back.

## Not yet run against real data

Telegram ingestion (`telegram_client.py`, `run_polling.py`) requires your
own `TELEGRAM_API_ID`/`TELEGRAM_API_HASH` and real channel identifiers, so
it hasn't been exercised end-to-end in this environment — the URL
extraction/classification/dedup/export logic it depends on has been,
via the WhatsApp path which shares the same core modules.
