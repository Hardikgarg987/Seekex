# Seekex

### Explore the review queue without accounts

With Python 3.11+, run `python -m pip install fastapi uvicorn jinja2 python-dotenv python-multipart` then `python -m review.demo`. Open http://127.0.0.1:8010. Edit a fictional answer, approve a draft and try the status filters. Stop with Ctrl+C to discard the temporary database. The demo never starts the worker or uses your account credentials.


A local job application assistant for collecting job links, preparing forms and reviewing drafts. The worker includes adapters for Ashby, Greenhouse, Lever, Oracle and Workday. Support depends on the individual site.

**Approval records a review decision only.** Complete and verify each submission directly on the employer website. Earlier versions could mark an application as submitted without sending it. Check those entries against actual confirmations.

---

## 🛠️ Step 1: Prerequisites

Before starting, ensure you have:
- **Python 3.11+** installed (and added to your PATH)
- A **Telegram Account** (to scrape job links)
- A **Google Cloud Account** (for Gmail OTP fetching)
- Your **Resume** in PDF format

---

## 📦 Step 2: Environment Setup

1. **Clone or download the project** and open a terminal (PowerShell) in the project directory:
   ```powershell
   cd path\to\seekex
   ```

2. **Create and activate a virtual environment:**
   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   ```
   *(Note: You must run `.\venv\Scripts\Activate.ps1` every time you open a new terminal to work on this project. You should see `(venv)` at the start of your prompt.)*

3. **Install the project and its dependencies:**
   ```powershell
   python -m pip install --upgrade pip
   pip install -e .
   ```

4. **Install Playwright browsers** (required for the form-filling bot):
   ```powershell
   playwright install chromium
   ```

---

## 🔑 Step 3: Credentials & Configuration (.env)

1. **Create the environment file:**
   Copy the provided `.env.example` file and name it `.env`:
   ```powershell
   cp .env.example .env
   ```

2. **Get your Telegram API Credentials:**
   - Go to [https://my.telegram.org](https://my.telegram.org) and log in.
   - Go to **API development tools** and create a new application.
   - Copy the **`App api_id`** and **`App api_hash`**.
   - Open your `.env` file and paste them into `TELEGRAM_API_ID` and `TELEGRAM_API_HASH`.

---

## 📝 Step 4: Configure Your Data

1. **Telegram Channels to Scrape:**
   Open `config/channels.yaml` and add the usernames or IDs of the Telegram channels/groups you want the bot to monitor for job links.

2. **Your Application Answers:**
   Copy `config/answer_pool_seed.example.yaml` to `config/answer_pool_seed.yaml` and fill in the blank answers locally. Back up any previous personal file outside the checkout before updating. Keep the filled file out of Git.

3. **Your Resume:**
   Place your resume PDF in the `config/` folder and name it exactly `resume.pdf` (`config/resume.pdf`).

4. **Seed the Database:**
   Once your answers are filled out in the YAML file, load them into the database by running:
   ```powershell
   python -m db.seed_answer_pool
   ```

---

## 📧 Step 5: Gmail OTP Setup (For Workday)

Workday and some other ATS systems require an OTP (One-Time Password) sent to your email when creating an account. Seekex uses the Gmail API to read these codes automatically.

1. Follow the detailed steps in [GMAIL_SETUP.md](GMAIL_SETUP.md) to create a Google Cloud project, enable the Gmail API, and download your OAuth credentials.
2. Save the downloaded credentials as `config/gmail_credentials.json`.
3. Run the one-time authorization script:
   ```powershell
   python -m otp.gmail_setup
   ```
   This will open your browser. Log into your Gmail account and grant read-only access. It will save a token for future use.

*(If you skip this step or the bot fails to find the OTP, it will pause and ask you to type the OTP manually in the terminal).*

---

## 🚀 Step 6: Running Seekex

Seekex is broken down into modular commands. **Remember to always activate your virtual environment (`.\venv\Scripts\Activate.ps1`) before running these!**

### 1. Ingestion (Phase 1)
To scrape new job links from Telegram and save them to the database:
```powershell
python -m scheduler.run_polling --ingestion
```
*(On the very first run, it will ask you to enter your phone number and a Telegram login code in the terminal to authenticate).*

### 2. Form Filling (Phase 2)
To launch the bot that automatically opens the job links and fills out the applications:
```powershell
python -m worker.orchestrator
```
*(This will open a visible Chromium browser so you can watch it work. It will process all links with a `new` status).*

### 3. Review & Approve
Once forms are filled, they are paused for your human review. Launch the Review UI:
```powershell
python -m review.app
```
- Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in your browser.
- You will see screenshots of the filled forms and any unmapped fields.
- Review them and click **Approve** (or edit/skip them).

### 4. Submit manually

Open the original job link and confirm the fields and attachments yourself before submitting. Keep the receipt. The legacy `--submit` option exits with an error and leaves your queue untouched.

### 🔁 Running Everything Automatically
If you want to run the ingestion and form filler on a continuous loop/schedule:
```powershell
python -m scheduler.run_polling
```
*(You can configure the intervals in your `.env` file).*

---

## 📁 Output & Spreadsheets

Seekex automatically maintains human-readable Excel spreadsheets of everything it does in the `export/` folder:
- `export/job_links.xlsx`: A mirror of all the scraped job URLs.
- `export/applications.xlsx`: A mirror of all filled/submitted applications. 

*(Note: Editing these Excel files by hand will not affect the bot. The internal SQLite database `db/job_pipeline.db` is the single source of truth).*
