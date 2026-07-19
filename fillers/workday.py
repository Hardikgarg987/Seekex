"""Workday filler — the most complex ATS type.

Workday flow:
  1. Check if an account exists for this employer → if not, create one
  2. Login with stored credentials
  3. Navigate multi-step application wizard
  4. Fill each page: My Information, My Experience, Application Questions, Resume
  5. Screenshot the review page → stage for human review (don't submit)

Each employer has its own Workday instance, so one account per employer
domain is required.
"""
import logging
import os
import random
import secrets
import string
import time

from playwright.async_api import Page

from fillers.base import BaseFiller, FillResult
from otp.manual_fallback import prompt_manual_otp

logger = logging.getLogger(__name__)


def generate_password(length: int = 16) -> str:
    """Generate a random password meeting typical Workday requirements:
    uppercase, lowercase, digit, special character."""
    chars = string.ascii_letters + string.digits + "!@#$%&*"
    while True:
        pwd = "".join(secrets.choice(chars) for _ in range(length))
        if (any(c.isupper() for c in pwd) and
            any(c.islower() for c in pwd) and
            any(c.isdigit() for c in pwd) and
            any(c in "!@#$%&*" for c in pwd)):
            return pwd


class WorkdayFiller(BaseFiller):
    """Fills Workday job application forms."""

    async def fill(self, page: Page, job_url: str, app_id: int) -> FillResult:
        """Full Workday application flow."""
        filled_fields: dict[str, str] = {}
        unmapped_fields: list[str] = []

        # Extract employer domain from URL
        from urllib.parse import urlparse
        employer_domain = urlparse(job_url).netloc.lower()

        # Extract job info
        job_title = await self.extract_job_title(page)
        employer_name = await self._extract_workday_employer(page) or employer_domain

        # Step 1: Check if we have an account for this employer
        account = self._get_account(employer_domain)

        if not account:
            logger.info("No account for %s — creating one", employer_domain)
            account = await self._create_account(page, employer_domain, app_id)
            if not account:
                return FillResult(
                    success=False,
                    error="Account creation failed",
                    job_title=job_title,
                    employer_name=employer_name,
                )

        self.checkpoint(app_id, step="account_ready", data={"employer": employer_domain})

        # Step 2: Login
        login_success = await self._login(page, account)
        if not login_success:
            return FillResult(
                success=False,
                error="Login failed",
                job_title=job_title,
                employer_name=employer_name,
            )

        self.checkpoint(app_id, step="logged_in", data=filled_fields)

        # Step 3: Navigate to the specific job and start application
        await self._navigate_to_apply(page, job_url)
        await self.human_delay(2.0, 4.0)

        # Step 4: Fill multi-step application wizard
        step_count = 0
        max_steps = 10  # safety limit

        while step_count < max_steps:
            step_count += 1
            logger.info("Workday step %d", step_count)

            # Check if we're on the review/submit page
            if await self._is_review_page(page):
                logger.info("Reached review page — stopping")
                break

            # Fill visible fields on current step
            step_result = await self._fill_current_step(page)
            filled_fields.update(step_result["filled"])
            unmapped_fields.extend(step_result["unmapped"])

            self.checkpoint(app_id, step=f"step_{step_count}", data=filled_fields)

            # Try to upload resume if on a relevant page
            await self._try_resume_upload(page)

            # Click Next/Continue
            advanced = await self._click_next(page)
            if not advanced:
                logger.info("No Next button found — may be on final page")
                break

            # Wait for page transition
            await page.wait_for_load_state("networkidle", timeout=15_000)
            await self.human_delay(1.5, 3.0)

        return FillResult(
            success=len(unmapped_fields) == 0,
            filled_fields=filled_fields,
            unmapped_fields=unmapped_fields,
            job_title=job_title,
            employer_name=employer_name,
        )

    # ── Account management ────────────────────────────────────────────

    def _get_account(self, employer_domain: str) -> dict | None:
        """Check if we have stored credentials for this employer."""
        row = self.db.execute(
            "SELECT * FROM accounts WHERE employer_domain = ?",
            (employer_domain,),
        ).fetchone()
        return dict(row) if row else None

    async def _create_account(
        self, page: Page, employer_domain: str, app_id: int
    ) -> dict | None:
        """Create a new Workday account for this employer.

        Flow: fill signup form → click Create Account → handle OTP → verify.
        """
        email = self.answer_pool.get_by_key("personal", "Email")
        if not email:
            logger.error("No email in answer pool — cannot create Workday account")
            return None

        password = generate_password()
        logger.info("Creating Workday account: %s / %s", email, employer_domain)

        # Navigate to the signup page (Workday's "Sign In" → "Create Account")
        try:
            # Look for "Sign In" or "Create Account" buttons
            sign_in = await page.query_selector(
                '[data-automation-id="signInLink"], '
                'a[href*="signIn"], button:has-text("Sign In")'
            )
            if sign_in:
                await sign_in.click()
                await page.wait_for_load_state("networkidle")
                await self.human_delay(1.0, 2.0)

            create_btn = await page.query_selector(
                '[data-automation-id="createAccountLink"], '
                'a:has-text("Create Account"), button:has-text("Create Account")'
            )
            if create_btn:
                await create_btn.click()
                await page.wait_for_load_state("networkidle")
                await self.human_delay(1.0, 2.0)

            # Fill email and password fields
            await self.safe_fill(
                page,
                '[data-automation-id="email"], input[type="email"], '
                '#input-4, input[name="email"]',
                email,
            )
            await self.human_delay(0.5, 1.0)

            await self.safe_fill(
                page,
                '[data-automation-id="password"], input[type="password"], '
                '#input-5, input[name="password"]',
                password,
            )
            await self.human_delay(0.5, 1.0)

            # Confirm password if there's a second field
            confirm_field = await page.query_selector(
                '[data-automation-id="verifyPassword"], '
                'input[name="confirmPassword"], input[name="verifyPassword"]'
            )
            if confirm_field:
                await confirm_field.fill(password)
                await self.human_delay(0.3, 0.8)

            # Accept terms if checkbox exists
            terms_cb = await page.query_selector(
                '[data-automation-id="termsCheckbox"], '
                'input[type="checkbox"][name*="terms"], '
                'input[type="checkbox"][name*="agree"]'
            )
            if terms_cb:
                checked = await terms_cb.is_checked()
                if not checked:
                    await terms_cb.click()

            # Click "Create Account" submit button
            submit_btn = await page.query_selector(
                '[data-automation-id="createAccountSubmitButton"], '
                'button[type="submit"]:has-text("Create"), '
                'button:has-text("Create Account")'
            )
            if submit_btn:
                trigger_time = time.time()
                await submit_btn.click()
                await page.wait_for_load_state("networkidle", timeout=15_000)
                await self.human_delay(2.0, 4.0)

                # Handle OTP verification
                otp_handled = await self._handle_otp(page, trigger_time, employer_domain)
                if not otp_handled:
                    logger.error("OTP verification failed for %s", employer_domain)
                    return None
            else:
                logger.warning("Create Account submit button not found")
                return None

        except Exception as e:
            logger.error("Account creation failed: %s", e)
            return None

        # Store the account in the database
        self.db.execute(
            """INSERT INTO accounts (employer_domain, ats_type, email_used, password)
               VALUES (?, 'workday', ?, ?)""",
            (employer_domain, email, password),
        )
        self.db.commit()

        account = {
            "employer_domain": employer_domain,
            "email_used": email,
            "password": password,
        }
        logger.info("Account created successfully for %s", employer_domain)
        return account

    async def _handle_otp(
        self, page: Page, trigger_time: float, context: str
    ) -> bool:
        """Handle OTP/verification code entry."""
        # Check if there's a verification code input on the page
        otp_field = await page.query_selector(
            '[data-automation-id="verificationCode"], '
            'input[name="verificationCode"], '
            'input[placeholder*="code"], input[placeholder*="Code"]'
        )

        if not otp_field:
            # May not need OTP — check if already logged in
            logger.info("No OTP field found — may not be required")
            return True

        # Try Gmail OTP fetcher first
        code = None
        if self.otp:
            try:
                code = self.otp.wait_for_otp(trigger_time)
            except Exception as e:
                logger.warning("Gmail OTP fetch failed: %s", e)

        # Fall back to manual entry
        if not code:
            code = prompt_manual_otp(context=f"Workday account for {context}")

        # Enter the OTP
        await otp_field.fill(code)
        await self.human_delay(0.5, 1.0)

        # Click verify button
        verify_btn = await page.query_selector(
            '[data-automation-id="verifyButton"], '
            'button:has-text("Verify"), button[type="submit"]'
        )
        if verify_btn:
            await verify_btn.click()
            await page.wait_for_load_state("networkidle", timeout=15_000)
            await self.human_delay(2.0, 3.0)

        return True

    # ── Login ─────────────────────────────────────────────────────────

    async def _login(self, page: Page, account: dict) -> bool:
        """Login to Workday with stored credentials."""
        try:
            # Find and fill email field
            email_field = await page.query_selector(
                '[data-automation-id="email"], input[type="email"], '
                'input[name="email"]'
            )
            if email_field:
                await email_field.fill(account["email_used"])
                await self.human_delay(0.3, 0.8)

            # Fill password
            pwd_field = await page.query_selector(
                '[data-automation-id="password"], input[type="password"]'
            )
            if pwd_field:
                await pwd_field.fill(account["password"])
                await self.human_delay(0.3, 0.8)

            # Click sign in
            sign_in_btn = await page.query_selector(
                '[data-automation-id="signInButton"], '
                'button[type="submit"]:has-text("Sign In"), '
                'button:has-text("Sign In")'
            )
            if sign_in_btn:
                await sign_in_btn.click()
                await page.wait_for_load_state("networkidle", timeout=15_000)
                await self.human_delay(2.0, 4.0)

            logger.info("Login successful for %s", account["employer_domain"])
            return True

        except Exception as e:
            logger.error("Login failed: %s", e)
            return False

    # ── Navigation ────────────────────────────────────────────────────

    async def _navigate_to_apply(self, page: Page, job_url: str) -> None:
        """Ensure we're on the application form for the specific job."""
        # Look for "Apply" button on the job posting
        apply_btn = await page.query_selector(
            '[data-automation-id="jobPostingApplyButton"], '
            'a:has-text("Apply"), button:has-text("Apply")'
        )
        if apply_btn:
            await apply_btn.click()
            await page.wait_for_load_state("networkidle", timeout=15_000)
            await self.human_delay(2.0, 3.0)

    async def _is_review_page(self, page: Page) -> bool:
        """Check if we're on the final review/submit page."""
        indicators = [
            '[data-automation-id="reviewPage"]',
            '[data-automation-id="submitButton"]',
            'button:has-text("Submit")',
            'h2:has-text("Review")',
        ]
        for sel in indicators:
            el = await page.query_selector(sel)
            if el:
                return True
        return False

    async def _fill_current_step(self, page: Page) -> dict:
        """Fill all visible fields on the current wizard step."""
        filled: dict[str, str] = {}
        unmapped: list[str] = []

        # Find all visible form fields
        fields = await page.query_selector_all(
            '[data-automation-id] input:visible, '
            '[data-automation-id] select:visible, '
            '[data-automation-id] textarea:visible, '
            'label:visible'
        )

        # Process label+input pairs
        labels = await page.query_selector_all('label:visible')
        for label_el in labels:
            try:
                label_text = (await label_el.inner_text()).strip()
                if not label_text or len(label_text) < 2:
                    continue

                # Find the associated input
                for_id = await label_el.get_attribute("for")
                input_el = None
                if for_id:
                    input_el = await page.query_selector(f"#{for_id}")

                if not input_el:
                    # Try finding input within the label's parent
                    parent = await label_el.evaluate_handle(
                        "el => el.closest('[data-automation-id]') || el.parentElement"
                    )
                    input_el = await parent.as_element().query_selector(
                        'input, select, textarea'
                    )

                if not input_el:
                    continue

                # Match against answer pool
                match = self.answer_pool.match(label_text)
                if match is None:
                    unmapped.append(label_text)
                    continue

                # Fill the field
                tag = await input_el.evaluate("el => el.tagName.toLowerCase()")
                input_type = await input_el.get_attribute("type") or "text"

                if tag == "select":
                    try:
                        await input_el.select_option(label=match.answer_text)
                        filled[label_text] = match.answer_text
                    except Exception:
                        unmapped.append(f"{label_text} (select option not found)")
                elif tag == "textarea":
                    await input_el.fill(match.answer_text or "")
                    filled[label_text] = match.answer_text or ""
                elif input_type in ("text", "email", "tel", "url"):
                    await input_el.fill(match.answer_text or "")
                    filled[label_text] = match.answer_text or ""
                elif input_type == "file":
                    if match.file_path and os.path.exists(match.file_path):
                        await input_el.set_input_files(match.file_path)
                        filled[label_text] = match.file_path
                    else:
                        unmapped.append(f"{label_text} (file not found)")

                await self.human_delay(0.3, 0.8)

            except Exception as e:
                logger.debug("Error processing field: %s", e)
                continue

        return {"filled": filled, "unmapped": unmapped}

    async def _try_resume_upload(self, page: Page) -> bool:
        """Try to upload resume if we're on a page with a file input."""
        resume_path = self.answer_pool.get_resume_path()
        if not resume_path or not os.path.exists(resume_path):
            return False

        file_input = await page.query_selector(
            '[data-automation-id="resumeUpload"] input[type="file"], '
            'input[type="file"][name*="resume"], '
            'input[type="file"]'
        )
        if file_input:
            await file_input.set_input_files(resume_path)
            await self.human_delay(2.0, 4.0)
            logger.info("Resume uploaded on current step")
            return True
        return False

    async def _click_next(self, page: Page) -> bool:
        """Click the Next/Continue button to advance the wizard."""
        selectors = [
            '[data-automation-id="nextButton"]',
            '[data-automation-id="continueButton"]',
            'button:has-text("Next")',
            'button:has-text("Continue")',
            'button:has-text("Save and Continue")',
        ]
        for sel in selectors:
            btn = await page.query_selector(sel)
            if btn:
                await btn.click()
                await self.human_delay(1.0, 2.0)
                return True
        return False

    # ── Workday-specific extraction ──────────────────────────────────

    async def _extract_workday_employer(self, page: Page) -> str | None:
        """Extract employer name from Workday-specific elements."""
        selectors = [
            '[data-automation-id="companyName"]',
            '[data-automation-id="company"]',
            '.css-1q2dra3',  # common Workday company name class
        ]
        for sel in selectors:
            el = await page.query_selector(sel)
            if el:
                text = (await el.inner_text()).strip()
                if text:
                    return text
        return None
