"""Abstract base class for all ATS-specific form fillers.

Every ATS filler (Google Forms, Greenhouse, Workday, Oracle) inherits
from BaseFiller and implements the `fill()` method.  The base class
provides shared utilities: human-like typing delays, screenshot capture,
crash-recovery checkpointing, and status updates.
"""
import asyncio
import json
import logging
import os
import random
import sqlite3
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from playwright.async_api import Page

from fillers.answer_pool import AnswerPool

logger = logging.getLogger(__name__)

SCREENSHOTS_DIR = os.getenv("SCREENSHOTS_DIR", "screenshots")


@dataclass
class FillResult:
    """Return value from a filler's fill() method."""
    success: bool
    filled_fields: dict[str, str] = field(default_factory=dict)
    unmapped_fields: list[str] = field(default_factory=list)
    error: str | None = None
    job_title: str | None = None
    employer_name: str | None = None


class BaseFiller(ABC):
    """Base class for all ATS form fillers."""

    def __init__(
        self,
        answer_pool: AnswerPool,
        db_conn: sqlite3.Connection,
        otp_fetcher=None,
    ):
        self.answer_pool = answer_pool
        self.db = db_conn
        self.otp = otp_fetcher

    @abstractmethod
    async def fill(self, page: Page, job_url: str, app_id: int) -> FillResult:
        """Fill out the application form on the given page.

        Must be implemented by each ATS-specific filler. Should NOT click
        the final Submit button — that's done by the orchestrator after
        human review.

        Args:
            page: Playwright Page already navigated to the job URL.
            job_url: The job application URL.
            app_id: The applications table row ID for status tracking.

        Returns:
            FillResult with filled/unmapped field details.
        """
        ...

    # ── Human-like interaction helpers ────────────────────────────────

    async def human_delay(self, min_s: float = 1.0, max_s: float = 3.0) -> None:
        """Random delay between actions to appear human."""
        delay = random.uniform(min_s, max_s)
        await asyncio.sleep(delay)

    async def human_type(self, page: Page, selector: str, text: str) -> None:
        """Type text with per-character random delay (human-like cadence)."""
        element = await page.query_selector(selector)
        if not element:
            logger.warning("Selector not found for typing: %s", selector)
            return

        await element.click()
        await asyncio.sleep(random.uniform(0.2, 0.5))

        # Clear any existing value first
        await element.fill("")
        await asyncio.sleep(random.uniform(0.1, 0.3))

        for char in text:
            await page.keyboard.type(char, delay=random.randint(50, 150))

        await self.human_delay(0.5, 1.5)

    async def human_click(self, page: Page, selector: str) -> bool:
        """Click an element with a small pre-click delay."""
        element = await page.query_selector(selector)
        if not element:
            logger.warning("Selector not found for clicking: %s", selector)
            return False

        await self.human_delay(0.3, 0.8)
        await element.click()
        await self.human_delay(0.5, 1.0)
        return True

    async def safe_fill(self, page: Page, selector: str, value: str) -> bool:
        """Fill a field using Playwright's fill() (faster than human_type,
        used for standard known fields like name/email)."""
        try:
            element = await page.query_selector(selector)
            if element:
                await element.click()
                await asyncio.sleep(random.uniform(0.1, 0.3))
                await element.fill(value)
                await self.human_delay(0.3, 0.8)
                return True
        except Exception as e:
            logger.debug("safe_fill failed for %s: %s", selector, e)
        return False

    async def safe_select(self, page: Page, selector: str, value: str) -> bool:
        """Select a dropdown option by visible text or value."""
        try:
            element = await page.query_selector(selector)
            if element:
                # Try by label first, then by value
                try:
                    await element.select_option(label=value)
                except Exception:
                    await element.select_option(value=value)
                await self.human_delay(0.3, 0.8)
                return True
        except Exception as e:
            logger.debug("safe_select failed for %s: %s", selector, e)
        return False

    async def safe_upload(self, page: Page, selector: str, file_path: str) -> bool:
        """Upload a file to an input[type=file] element."""
        try:
            if not os.path.exists(file_path):
                logger.error("File not found for upload: %s", file_path)
                return False
            element = await page.query_selector(selector)
            if element:
                await element.set_input_files(file_path)
                await self.human_delay(1.0, 2.0)
                return True
        except Exception as e:
            logger.debug("safe_upload failed for %s: %s", selector, e)
        return False

    # ── Screenshot & checkpointing ────────────────────────────────────

    async def screenshot_form(self, page: Page, app_id: int) -> str:
        """Take a full-page screenshot for the review queue.

        Returns the file path of the saved screenshot.
        """
        Path(SCREENSHOTS_DIR).mkdir(parents=True, exist_ok=True)
        filename = f"app_{app_id}_{int(time.time())}.png"
        filepath = os.path.join(SCREENSHOTS_DIR, filename)

        await page.screenshot(path=filepath, full_page=True)
        logger.info("Screenshot saved: %s", filepath)
        return filepath

    def checkpoint(self, app_id: int, step: int | str, data: dict) -> None:
        """Save filling progress for crash recovery.

        If the agent crashes mid-form, the orchestrator can resume from
        the last checkpointed step instead of starting over.
        """
        checkpoint_json = json.dumps({"step": step, "data": data})
        self.db.execute(
            "UPDATE applications SET checkpoint_data = ? WHERE id = ?",
            (checkpoint_json, app_id),
        )
        self.db.commit()
        logger.debug("Checkpoint saved: app_id=%d, step=%s", app_id, step)

    def load_checkpoint(self, app_id: int) -> dict | None:
        """Load a previously saved checkpoint, or None if none exists."""
        row = self.db.execute(
            "SELECT checkpoint_data FROM applications WHERE id = ?",
            (app_id,),
        ).fetchone()
        if row and row["checkpoint_data"]:
            return json.loads(row["checkpoint_data"])
        return None

    # ── Status updates ────────────────────────────────────────────────

    def update_app_status(
        self,
        app_id: int,
        status: str,
        filled_fields: dict | None = None,
        unmapped_fields: list | None = None,
        screenshot_path: str | None = None,
        error_log: str | None = None,
        job_title: str | None = None,
        employer_name: str | None = None,
    ) -> None:
        """Update the applications row with current fill status."""
        updates = ["status = ?"]
        params: list = [status]

        if filled_fields is not None:
            updates.append("filled_fields = ?")
            params.append(json.dumps(filled_fields))
        if unmapped_fields is not None:
            updates.append("unmapped_fields = ?")
            params.append(json.dumps(unmapped_fields))
        if screenshot_path:
            updates.append("screenshot_path = ?")
            params.append(screenshot_path)
        if error_log:
            updates.append("error_log = ?")
            params.append(error_log)
        if job_title:
            updates.append("job_title = ?")
            params.append(job_title)
        if employer_name:
            updates.append("employer_name = ?")
            params.append(employer_name)

        # Timestamp based on status
        if status == "filled" or status == "needs_review":
            updates.append("filled_at = CURRENT_TIMESTAMP")
        elif status == "submitted":
            updates.append("submitted_at = CURRENT_TIMESTAMP")

        params.append(app_id)
        sql = f"UPDATE applications SET {', '.join(updates)} WHERE id = ?"
        self.db.execute(sql, params)
        self.db.commit()
        logger.info("Application %d status → '%s'", app_id, status)

    # ── Page info extraction ──────────────────────────────────────────

    async def extract_job_title(self, page: Page) -> str | None:
        """Try to scrape the job title from common heading selectors."""
        selectors = [
            'h1', 'h2',
            '[data-automation-id="jobPostingHeader"]',
            '.job-title', '.posting-headline h2',
            '[class*="job-title"]', '[class*="jobTitle"]',
        ]
        for sel in selectors:
            try:
                el = await page.query_selector(sel)
                if el:
                    text = (await el.inner_text()).strip()
                    if text and 2 < len(text) < 200:
                        return text
            except Exception:
                continue
        return None

    async def extract_employer_name(self, page: Page) -> str | None:
        """Try to scrape the employer/company name from common selectors."""
        selectors = [
            '[class*="company"]', '[class*="employer"]',
            '[data-automation-id="company"]',
            '.company-name', '.employer-name',
        ]
        for sel in selectors:
            try:
                el = await page.query_selector(sel)
                if el:
                    text = (await el.inner_text()).strip()
                    if text and len(text) < 200:
                        return text
            except Exception:
                continue
        return None
