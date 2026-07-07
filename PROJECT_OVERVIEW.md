# Job Application Pipeline — Project Overview

## 1. What we're building

A two-stage, backend-heavy automation system that reduces manual effort in
sourcing and applying to jobs, while keeping a human decision point at every
action that has real-world consequence (account creation, OTP entry, final
submission).

The system is **not** a fully autonomous "spray and pray" applier. It is an
**accuracy + speed tool**: it does all the mechanical work (parsing links,
identifying form types, mapping your answer pool to fields, filling forms,
tracking state) and leaves a small number of human checkpoints so nothing
goes out to an employer without you having reviewed it.

---

## 2. Stage 1 — Link Collection

**Goal:** Continuously pull job-posting links shared in Telegram
channels/groups (and WhatsApp, via export/forwarding — see note below) into
a structured spreadsheet.

**Sources:**
- 3–4 Telegram channels/groups (via official Telegram Bot API / MTProto
  client for channels you are a member of)
- WhatsApp groups — **not scraped live** (WhatsApp ToS prohibits automated
  extraction from personal accounts). Two supported options instead:
  1. You forward relevant WhatsApp messages into a Telegram channel you
     control, and the same Telegram ingestion pipeline picks them up.
  2. Periodic manual chat export (WhatsApp's built-in "Export Chat"), parsed
     by a local script on a schedule.

**Output:** Rows appended to a master Excel sheet (`job_links.xlsx`) with:
`source | group_name | posted_at | raw_message | extracted_url | domain | detected_ats | status`

`status` starts as `new` and is later updated by Stage 2 as links move
through the pipeline (`queued`, `filled`, `needs_review`, `submitted`,
`failed`, `skipped`).

---

## 3. Stage 2 — Intelligent Form Filling

**Goal:** For each `new` link, detect which Applicant Tracking System (ATS)
is powering the form, and fill it out using a predefined **answer pool**
stored in a database — pausing at defined human checkpoints.

### 3.1 Supported ATS types (Phase 2 scope)
| ATS | Detection signal | Notes |
|---|---|---|
| Workday | URL pattern `*.myworkdayjobs.com`, DOM fingerprints | Requires account creation + login before applying |
| Oracle (Taleo/Fusion) | URL pattern `*.oraclecloud.com`, `*taleo*` | Form-heavy, multi-step wizard |
| Greenhouse | URL pattern `boards.greenhouse.io`, `*.greenhouse.io` | Usually single-page form, no login |
| Google Forms | `docs.google.com/forms` | Simple field-mapping, no login |

### 3.2 Answer pool (database)
A structured store of your standard answers: contact info, work history,
education, EEO/demographic responses, cover-letter snippets, common
free-text answers ("Why do you want to work here" fallback, notice period,
salary expectations, visa status, etc.), keyed so the field-mapper can
match form questions to the closest pool entry.

### 3.3 Human checkpoints (non-negotiable design constraint)
The system deliberately stops and waits for a human action at:
1. **Workday account creation** — agent fills the signup form and generates
   a random password (stored back into the DB/Excel row), but **you** click
   "Create Account."
2. **OTP entry** — when Workday/other platforms email an OTP, you read it
   from your inbox and paste it into a shared "OTP sheet." The agent polls
   that sheet and enters the code — the agent never reads your email
   directly.
3. **CAPTCHA** — solved by you if/when encountered; the agent pauses and
   flags it.
4. **Final submission — the biggest checkpoint.** The agent fills every
   application and stages it in a **review queue**. You review each filled
   application (fast pass, since the answer pool is pre-vetted) and click
   submit individually, per application. There is no "submit all"
   mass-action — batching unattended submissions across many employer ATS
   instances is both a ToS/anti-bot risk and removes your ability to catch
   per-form mapping errors before they go out under your name.

### 3.4 Anti-bot posture
We do not attempt to evade or defeat platform bot-detection (no fingerprint
spoofing, proxy rotation, or CAPTCHA-solving services). Instead, the design
avoids triggering it in the first place: human-paced interaction (one
application reviewed and submitted at a time), no synchronized mass
submissions, and real human confirmation at login/OTP/submit.

---

## 4. Architecture (backend-heavy)

```
┌─────────────────────┐      ┌──────────────────────┐
│  Stage 1: Ingestion  │      │   Stage 2: Applier    │
│  (Telegram bot/      │      │   (Playwright/        │
│   MTProto client)    │─────▶│   browser automation) │
└──────────┬───────────┘      └───────────┬───────────┘
           │                              │
           ▼                              ▼
   ┌───────────────┐            ┌───────────────────┐
   │  Postgres/     │◀──────────│  ATS detector +     │
   │  SQLite DB     │            │  field-mapper       │
   │  - job_links   │            │  engine              │
   │  - answer_pool │            └───────────┬───────────┘
   │  - accounts    │                        │
   │  - otp_queue   │                        ▼
   └───────┬────────┘            ┌───────────────────┐
           │                     │  Review Queue API   │
           ▼                     │  (minimal, JSON-    │
   ┌───────────────┐             │  driven, thin UI)   │
   │  Excel export  │             └───────────────────┘
   │  (openpyxl)    │
   └───────────────┘
```

**Backend-heavy by design:**
- All intelligence (ATS detection, field mapping, retry/state logic, OTP
  polling) lives in backend services/workers.
- The only user-facing surface is (a) the Excel sheet for Stage 1 output
  and (b) a minimal review-queue interface for Stage 2 — no elaborate
  frontend, just enough surface to review and click submit per
  application.
- Components communicate through the database as the source of truth, so
  each stage can run, fail, and retry independently.

---

## 5. Tech stack (proposed)

| Layer | Choice | Why |
|---|---|---|
| Language | Python | Best library support for Telegram, browser automation, Excel |
| Telegram ingestion | `telethon` (MTProto) or `python-telegram-bot` (Bot API) | Official, ToS-compliant channel reading |
| Browser automation | Playwright | Robust selectors, multi-form-type handling, headful mode for human checkpoints |
| Database | PostgreSQL (or SQLite for MVP) | Structured state across links, accounts, answer pool |
| Excel I/O | `openpyxl` / `pandas` | Stage 1 output, human-readable |
| Review queue | Lightweight FastAPI + minimal HTML template (or even a Streamlit table) | Backend-heavy per your requirement — UI is functional, not designed |
| Scheduling | `cron` / `APScheduler` | Periodic Stage 1 polling |

---

## 6. Build order

1. **Phase 1 — Stage 1 (Link Collection).** Telegram ingestion → DB →
   Excel export. Relatively simple, self-contained. *(Detailed plan in
   `PHASE1_IMPLEMENTATION_PLAN.md`.)*
2. **Phase 2 — Stage 2 (Form Filling).** ATS detection engine, field
   mapper, Workday auth/OTP flow, review queue. Built after Phase 1 is
   stable, since Stage 2 consumes Stage 1's output.

---

## 7. Explicitly out of scope

- WhatsApp live scraping/automation of a personal account.
- Any bot-detection evasion (fingerprint spoofing, proxy rotation,
  automated CAPTCHA solving).
- Unattended mass/batch submission of applications without per-application
  human review.
- Agent reading OTPs directly from your email inbox.
