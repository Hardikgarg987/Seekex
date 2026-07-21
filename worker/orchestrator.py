"""Orchestrator — the main automation worker.

Picks job links with status='new', routes each to the correct ATS filler,
manages the Playwright browser lifecycle, and updates the database
throughout the process.

Usage:
    python -m worker.orchestrator          # one-shot: fill all 'new' links
    python -m worker.orchestrator --limit 5  # fill at most 5 links
"""
import argparse
import asyncio
import json
import logging
import os
import random
import sqlite3

from dotenv import load_dotenv
from playwright.async_api import async_playwright

from ats.detector import detect_ats
from db.init_db import get_connection, init_db
from fillers.answer_pool import AnswerPool
from fillers.ashby import AshbyFiller
from fillers.base import BaseFiller, FillResult
from fillers.greenhouse import GreenhouseFiller
from fillers.lever import LeverFiller
from fillers.oracle import OracleFiller
from fillers.workday import WorkdayFiller
from ingestion.job_title_filter import is_relevant as is_title_relevant

load_dotenv()
logger = logging.getLogger(__name__)

DB_PATH = os.getenv("DB_PATH", "db/job_pipeline.db")
GMAIL_TOKEN_PATH = os.getenv("GMAIL_TOKEN_PATH", "config/gmail_token.json")

# How long to wait between applications (seconds) to appear human
MIN_GAP = 10
MAX_GAP = 30


class Orchestrator:
    """Picks new job links and fills them using the correct ATS filler."""

    def __init__(self, db_conn: sqlite3.Connection, answer_pool: AnswerPool):
        self.db = db_conn
        self.answer_pool = answer_pool

        # Initialize OTP fetcher if Gmail token is available
        otp_fetcher = None
        try:
            if os.path.exists(GMAIL_TOKEN_PATH):
                from otp.gmail_otp import GmailOTPFetcher
                otp_fetcher = GmailOTPFetcher(GMAIL_TOKEN_PATH)
                logger.info("Gmail OTP fetcher initialized")
        except Exception as e:
            logger.warning("Gmail OTP fetcher not available: %s", e)

        # Initialize fillers for all 5 ATS types
        self.fillers = {
            "ashby": AshbyFiller(answer_pool, db_conn),
            "greenhouse": GreenhouseFiller(answer_pool, db_conn),
            "lever": LeverFiller(answer_pool, db_conn),
            "oracle": OracleFiller(answer_pool, db_conn),
            "workday": WorkdayFiller(answer_pool, db_conn, otp_fetcher),
        }

    def get_pending_links(self, limit: int | None = None) -> list[dict]:
        """Fetch job links with status='new' ready for processing."""
        sql = """
            SELECT id, extracted_url, normalized_url, detected_ats, domain,
                   source_name
            FROM job_links
            WHERE status = 'new'
            ORDER BY inserted_at DESC
        """
        if limit:
            sql += f" LIMIT {limit}"

        rows = self.db.execute(sql).fetchall()
        return [dict(r) for r in rows]

    def create_application(self, job_link: dict) -> int:
        """Create an application record for a job link. Returns the app ID."""
        cursor = self.db.execute(
            """
            INSERT INTO applications (job_link_id, ats_type, status)
            VALUES (?, ?, 'queued')
            """,
            (job_link["id"], job_link["detected_ats"]),
        )
        self.db.commit()

        # Update job_link status to 'queued'
        self.db.execute(
            "UPDATE job_links SET status = 'queued' WHERE id = ?",
            (job_link["id"],),
        )
        self.db.commit()

        return cursor.lastrowid

    async def run_cycle(self, limit: int | None = None) -> dict:
        """Run one filling cycle: process all pending 'new' links.

        Returns a summary dict: {total, filled, failed, skipped}.
        """
        links = self.get_pending_links(limit)
        logger.info("Found %d pending job link(s) to process", len(links))

        summary = {"total": len(links), "filled": 0, "failed": 0, "skipped": 0}

        if not links:
            return summary

        async with async_playwright() as p:
            # Launch in headful mode so you can see what's happening
            browser = await p.chromium.launch(headless=False)

            for i, link in enumerate(links):
                logger.info(
                    "── Processing %d/%d: %s (ATS: %s) ──",
                    i + 1, len(links),
                    link["extracted_url"][:60],
                    link["detected_ats"],
                )

                app_id = self.create_application(link)

                try:
                    result = await self._process_single(browser, link, app_id)

                    if result and result.success:
                        summary["filled"] += 1
                    elif result:
                        summary["filled"] += 1  # partially filled still counts
                    else:
                        summary["failed"] += 1

                except Exception as e:
                    logger.error("Fatal error processing link %d: %s",
                                link["id"], e)
                    self._mark_failed(app_id, link["id"], str(e))
                    summary["failed"] += 1

                # Gap between applications
                if i < len(links) - 1:
                    gap = random.uniform(MIN_GAP, MAX_GAP)
                    logger.info("Waiting %.0f seconds before next application...", gap)
                    await asyncio.sleep(gap)

            await browser.close()

        logger.info(
            "Cycle complete: %d total, %d filled, %d failed, %d skipped",
            summary["total"], summary["filled"],
            summary["failed"], summary["skipped"],
        )
        return summary

    async def _process_single(
        self, browser, link: dict, app_id: int
    ) -> FillResult | None:
        """Process a single job link: detect ATS, fill form, screenshot.

        Flow:
          1. Navigate to the page
          2. Detect ATS type (DOM + URL fallback)
          3. Scrape job title → run title filter
          4. If title passes → fill form → screenshot → needs_review
          5. If title fails → mark skipped with filter_reason
        """
        context = await browser.new_context(
            viewport={"width": 1280, "height": 900},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/126.0.0.0 Safari/537.36"
            ),
        )
        page = await context.new_page()

        try:
            # Navigate to the job URL
            url = link["extracted_url"]
            await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            await page.wait_for_load_state("networkidle", timeout=15_000)

            # Confirm ATS type via DOM inspection
            ats_type = await detect_ats(page, url)
            if ats_type == "unknown":
                # Use the Phase 1 URL-based guess as fallback
                ats_type = link["detected_ats"]

            if ats_type == "unknown" or ats_type not in self.fillers:
                logger.warning(
                    "No filler available for ATS type '%s' — skipping", ats_type
                )
                self._mark_skipped(app_id, link["id"],
                                   f"No filler for ATS type: {ats_type}")
                return None

            # ── Job title filter ──────────────────────────────────────
            # Scrape the title from the loaded page before we start filling.
            filler = self.fillers[ats_type]
            job_title = await filler.extract_job_title(page)

            # Store the scraped title in job_links regardless of filter outcome
            if job_title:
                self.db.execute(
                    "UPDATE job_links SET job_title = ? WHERE id = ?",
                    (job_title, link["id"]),
                )
                self.db.commit()

            # Run the title filter
            filter_result = is_title_relevant(job_title)
            if not filter_result.passes:
                logger.info(
                    "Title filter SKIPPED link %d: %s",
                    link["id"], filter_result.reason,
                )
                self._mark_skipped(
                    app_id, link["id"],
                    filter_result.reason,
                    filter_reason=filter_result.reason,
                )
                return None

            logger.info(
                "Title filter PASSED link %d: %s",
                link["id"], filter_result.reason,
            )
            # ── End title filter ──────────────────────────────────────

            # Update application with confirmed ATS type
            self.db.execute(
                "UPDATE applications SET ats_type = ?, status = 'filling' WHERE id = ?",
                (ats_type, app_id),
            )
            self.db.commit()

            # Fill the form
            logger.info("Using %s filler for app %d", ats_type, app_id)
            result = await filler.fill(page, url, app_id)

            # Take screenshot for review
            screenshot = await filler.screenshot_form(page, app_id)

            # Update application status
            filler.update_app_status(
                app_id,
                status="needs_review",
                filled_fields=result.filled_fields,
                unmapped_fields=result.unmapped_fields,
                screenshot_path=screenshot,
                job_title=result.job_title or job_title,
                employer_name=result.employer_name,
            )

            # Update job_link status
            self.db.execute(
                "UPDATE job_links SET status = 'filled' WHERE id = ?",
                (link["id"],),
            )
            self.db.commit()

            logger.info(
                "App %d: filled %d fields, %d unmapped → needs_review",
                app_id, len(result.filled_fields), len(result.unmapped_fields),
            )
            return result

        finally:
            await context.close()

    def _mark_failed(self, app_id: int, link_id: int, error: str) -> None:
        """Mark an application as failed."""
        self.db.execute(
            "UPDATE applications SET status = 'failed', error_log = ? WHERE id = ?",
            (error[:2000], app_id),
        )
        self.db.execute(
            "UPDATE job_links SET status = 'failed' WHERE id = ?",
            (link_id,),
        )
        self.db.commit()

    def _mark_skipped(self, app_id: int, link_id: int, reason: str,
                      filter_reason: str | None = None) -> None:
        """Mark an application as skipped."""
        self.db.execute(
            "UPDATE applications SET status = 'skipped', error_log = ? WHERE id = ?",
            (reason, app_id),
        )
        if filter_reason:
            self.db.execute(
                "UPDATE job_links SET status = 'skipped', filter_reason = ? WHERE id = ?",
                (filter_reason, link_id),
            )
        else:
            self.db.execute(
                "UPDATE job_links SET status = 'skipped' WHERE id = ?",
                (link_id,),
            )
        self.db.commit()


async def submit_approved(db_conn: sqlite3.Connection, answer_pool: AnswerPool):
    """Submit applications that have been approved in the review queue.

    This is run as a separate step after you've reviewed and approved
    applications in the FastAPI review queue.
    """
    approved = db_conn.execute(
        "SELECT a.id, a.job_link_id, a.ats_type, jl.extracted_url "
        "FROM applications a JOIN job_links jl ON a.job_link_id = jl.id "
        "WHERE a.status = 'approved'"
    ).fetchall()

    if not approved:
        logger.info("No approved applications to submit")
        return

    logger.info("Found %d approved application(s) to submit", len(approved))

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)

        for app in approved:
            app = dict(app)
            context = await browser.new_context()
            page = await context.new_page()

            try:
                await page.goto(app["extracted_url"], wait_until="domcontentloaded")
                # NOTE: For actual submission, the filler would need to:
                # 1. Re-login if needed (Workday)
                # 2. Navigate to the filled form
                # 3. Click the submit button
                # This is ATS-specific and will be implemented per-filler.
                logger.info("Submitting app %d (placeholder — needs per-ATS submit logic)",
                           app["id"])

                # For now, mark as submitted
                db_conn.execute(
                    "UPDATE applications SET status = 'submitted', "
                    "submitted_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (app["id"],),
                )
                db_conn.execute(
                    "UPDATE job_links SET status = 'submitted' WHERE id = ?",
                    (app["job_link_id"],),
                )
                db_conn.commit()

            except Exception as e:
                logger.error("Failed to submit app %d: %s", app["id"], e)
                db_conn.execute(
                    "UPDATE applications SET status = 'failed', error_log = ? WHERE id = ?",
                    (str(e)[:2000], app["id"]),
                )
                db_conn.commit()
            finally:
                await context.close()
                await asyncio.sleep(random.uniform(5, 15))

        await browser.close()


async def main():
    parser = argparse.ArgumentParser(description="Seekex form-filling orchestrator")
    parser.add_argument("--limit", type=int, default=None,
                        help="Max number of links to process")
    parser.add_argument("--submit", action="store_true",
                        help="Submit approved applications instead of filling new ones")
    args = parser.parse_args()

    init_db(DB_PATH)
    conn = get_connection(DB_PATH)
    answer_pool = AnswerPool(conn)

    if args.submit:
        await submit_approved(conn, answer_pool)
    else:
        orchestrator = Orchestrator(conn, answer_pool)
        summary = await orchestrator.run_cycle(limit=args.limit)
        logger.info("Summary: %s", json.dumps(summary))

    conn.close()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    asyncio.run(main())
