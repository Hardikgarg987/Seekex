"""Oracle (Taleo / Fusion) filler — multi-step wizard with iframes.

Oracle ATS systems come in two flavors:
  - Taleo: Older system, often uses iframes heavily
  - Fusion (Oracle HCM Cloud / IRC): Newer, similar to Workday

Common traits:
  - Multi-step wizard with Next/Continue navigation
  - Sometimes requires account creation (similar to Workday)
  - Fields often inside iframes
  - Less standardized DOM than Workday or Greenhouse
"""
import logging
import os

from playwright.async_api import Page, Frame

from fillers.base import BaseFiller, FillResult

logger = logging.getLogger(__name__)


class OracleFiller(BaseFiller):
    """Fills Oracle Taleo/Fusion job application forms."""

    async def extract_job_title(self, page: Page) -> str | None:
        """Override to handle Oracle's client-side rendering quirks."""
        # Give Oracle a moment to render the real title instead of skeletons
        await self.human_delay(2.0, 4.0)
        
        target = await self._get_form_context(page)
        selectors = [
            'h1.job-title',
            'h1[class*="jobTitle"]',
            '[data-automation-id="jobPostingHeader"]',
            'h1'
        ]
        
        for sel in selectors:
            try:
                elements = await target.query_selector_all(sel)
                for el in elements:
                    text = (await el.inner_text()).strip()
                    # Oracle sometimes has h1s like "Are You Still With Us?" or "."
                    if text and len(text) > 3 and text not in (
                        "Are You Still With Us?", "Work Summary"
                    ):
                        return text
            except Exception:
                continue
                
        # Fallback to page title if it looks like a job title
        try:
            page_title = await page.title()
            if page_title and len(page_title) > 3:
                return page_title.split(" - ")[0].strip()
        except Exception:
            pass
            
        return None

    async def _dismiss_cookie_banner(self, page: Page):
        """Dismiss Oracle's cookie consent modal which intercepts clicks."""
        try:
            # Oracle often uses a consent modal with these classes
            btn = await page.query_selector('.cookie-consent-modal button:has-text("Accept"), .cookie-consent-modal button:has-text("Agree"), [class*="cookie"] button:has-text("Accept")')
            if btn:
                logger.info("Dismissing Oracle cookie consent modal")
                await btn.click(force=True)
                await self.human_delay(0.5, 1.0)
        except Exception as e:
            logger.debug("No cookie banner found or failed to dismiss: %s", e)

    async def fill(self, page: Page, job_url: str, app_id: int) -> FillResult:
        """Fill an Oracle application form."""
        filled_fields: dict[str, str] = {}
        unmapped_fields: list[str] = []

        # Wait longer on initial load for Oracle forms
        await self.human_delay(2.0, 4.0)

        # Clear any cookie banners that block the screen
        await self._dismiss_cookie_banner(page)

        # Extract job info
        job_title = await self.extract_job_title(page)
        employer_name = await self.extract_employer_name(page)

        # Check if we are on a job description page with an "Apply" button
        apply_btn = await page.query_selector('button:has-text("Apply"), a:has-text("Apply")')
        if apply_btn:
            logger.info("Found 'Apply' button — clicking to enter application flow")
            await apply_btn.click(force=True) # Force click in case a banner is still in the way
            await page.wait_for_load_state("networkidle")
            await self.human_delay(2.0, 3.0)

        # Detect if form is in an iframe
        target = await self._get_form_context(page)

        # Check if login/account creation is required
        login_form = await target.query_selector(
            'input[type="password"], form[action*="login"], '
            '#loginForm, [id*="signIn"]'
        )
        if login_form:
            logger.info("Oracle login required — attempting with stored credentials")
            login_success = await self._handle_login(target)
            if not login_success:
                return FillResult(
                    success=False,
                    error="Oracle login/account creation required — not yet automated",
                    job_title=job_title,
                    employer_name=employer_name,
                )
            await page.wait_for_load_state("networkidle")
            await self.human_delay(2.0, 3.0)
            # Re-detect frame context after login
            target = await self._get_form_context(page)

        # Multi-step wizard filling
        step_count = 0
        max_steps = 15  # Oracle can have many steps

        while step_count < max_steps:
            step_count += 1
            logger.info("Oracle step %d", step_count)

            # Check if we're on a submit/review page
            if await self._is_submit_page(target):
                logger.info("Reached submit page — stopping")
                break

            # Fill all visible fields on current step
            step_result = await self._fill_visible_fields(target)
            filled_fields.update(step_result["filled"])
            unmapped_fields.extend(step_result["unmapped"])

            # Try resume upload
            await self._try_resume_upload(target)

            self.checkpoint(app_id, step=f"oracle_step_{step_count}", data=filled_fields)

            # Try to advance to next step
            advanced = await self._click_next(target, page)
            if not advanced:
                logger.info("No Next button — may be on final page")
                break

            # Wait for page/form transition
            await page.wait_for_load_state("networkidle", timeout=15_000)
            await self.human_delay(1.5, 3.0)

            # Re-detect frame context (Oracle may change frames between steps)
            target = await self._get_form_context(page)

        return FillResult(
            success=len(unmapped_fields) == 0,
            filled_fields=filled_fields,
            unmapped_fields=unmapped_fields,
            job_title=job_title,
            employer_name=employer_name,
        )

    # ── Private helpers ───────────────────────────────────────────────

    async def _get_form_context(self, page: Page):
        """Detect if the form is inside an iframe and return the correct
        context (frame or page) to interact with."""
        # Common Oracle iframe selectors
        iframe_selectors = [
            'iframe#icims_content_iframe',
            'iframe[src*="oraclecloud"]',
            'iframe[src*="taleo"]',
            'iframe[id*="contentFrame"]',
            'iframe[name*="application"]',
        ]

        for sel in iframe_selectors:
            iframe = await page.query_selector(sel)
            if iframe:
                frame = await iframe.content_frame()
                if frame:
                    logger.info("Oracle form in iframe: %s", sel)
                    return frame

        return page

    async def _handle_login(self, target) -> bool:
        """Attempt to login to Oracle with stored credentials.

        Note: Oracle login automation is less standardized than Workday.
        This is a best-effort attempt.
        """
        email = self.answer_pool.get_by_key("personal", "Email")
        if not email:
            return False

        try:
            # Try to fill email/username field
            email_field = await target.query_selector(
                'input[type="email"], input[name*="email"], '
                'input[name*="user"], input[id*="email"]'
            )
            if email_field:
                await email_field.fill(email)
                await self.human_delay(0.3, 0.8)

            # Note: password handling for Oracle would need account table
            # lookup similar to Workday. For now, flag as needing attention.
            logger.warning("Oracle login requires manual setup — "
                          "full account automation not yet implemented")
            return False

        except Exception as e:
            logger.error("Oracle login attempt failed: %s", e)
            return False

    async def _is_submit_page(self, target) -> bool:
        """Check if we're on the final submit page."""
        indicators = [
            'button:has-text("Submit")',
            'input[type="submit"][value*="Submit"]',
            '[id*="submit"]',
            'button:has-text("Review")',
            'h1:has-text("Review")',
            'h2:has-text("Review")',
        ]
        for sel in indicators:
            el = await target.query_selector(sel)
            if el:
                text = (await el.inner_text()).strip() if hasattr(el, 'inner_text') else ""
                # Make sure it's a genuine submit, not a form field label
                if "submit" in text.lower() or "review" in text.lower():
                    return True
        return False

    async def _fill_visible_fields(self, target) -> dict:
        """Fill all visible form fields on the current step."""
        filled: dict[str, str] = {}
        unmapped: list[str] = []

        # Strategy: find all label elements, extract text, find associated input
        labels = await target.query_selector_all(
            'label:visible, .labelContent:visible, td.labelContent:visible'
        )

        for label_el in labels:
            try:
                label_text = (await label_el.inner_text()).strip()
                if not label_text or len(label_text) < 2:
                    continue

                # Clean up label text (remove required markers)
                label_text = label_text.rstrip("*").strip()

                # Find associated input
                input_el = await self._find_associated_input(label_el, target)
                if not input_el:
                    continue

                # Ignore honeypots (hidden anti-bot fields)
                is_honeypot = await input_el.evaluate(
                    "el => el.getAttribute('aria-hidden') === 'true' || "
                    "(el.name && el.name.toLowerCase().includes('honey')) || "
                    "(el.id && el.id.toLowerCase().includes('honey'))"
                )
                if is_honeypot:
                    logger.debug("Skipping honeypot field: %s", label_text)
                    continue

                # Check if field already has a value
                current_val = await input_el.input_value() if hasattr(input_el, 'input_value') else ""
                if current_val and len(current_val.strip()) > 0:
                    filled[label_text] = current_val.strip()
                    continue

                # Match against answer pool
                match = self.answer_pool.match(label_text)
                if match is None:
                    unmapped.append(label_text)
                    continue

                # Fill the field based on type
                tag = await input_el.evaluate("el => el.tagName.toLowerCase()")
                input_type = await input_el.get_attribute("type") or "text"

                if tag == "select":
                    try:
                        await input_el.select_option(label=match.answer_text)
                        filled[label_text] = match.answer_text or ""
                    except Exception:
                        # Try partial match on options
                        options = await input_el.query_selector_all("option")
                        matched = False
                        for opt in options:
                            opt_text = (await opt.inner_text()).strip()
                            if match.answer_text and match.answer_text.lower() in opt_text.lower():
                                val = await opt.get_attribute("value")
                                if val:
                                    await input_el.select_option(value=val)
                                    filled[label_text] = opt_text
                                    matched = True
                                    break
                        if not matched:
                            unmapped.append(f"{label_text} (option not found)")

                elif tag == "textarea":
                    await input_el.fill(match.answer_text or "")
                    filled[label_text] = match.answer_text or ""

                elif tag == "input":
                    if input_type == "file":
                        if match.file_path and os.path.exists(match.file_path):
                            await input_el.set_input_files(match.file_path)
                            filled[label_text] = match.file_path
                        else:
                            unmapped.append(f"{label_text} (file required)")
                    elif input_type in ("radio", "checkbox"):
                        # Radio/checkbox need different handling
                        await input_el.click(force=True)
                        filled[label_text] = match.answer_text or "checked"
                    else:
                        await input_el.click(force=True)
                        await input_el.fill("")
                        if hasattr(input_el, 'press_sequentially'):
                            await input_el.press_sequentially(match.answer_text or "", delay=50)
                        else:
                            await input_el.type(match.answer_text or "", delay=50)
                        await input_el.press("Tab")
                        filled[label_text] = match.answer_text or ""

                await self.human_delay(0.3, 0.8)

            except Exception as e:
                logger.debug("Error processing Oracle field: %s", e)
                continue

        return {"filled": filled, "unmapped": unmapped}

    async def _find_associated_input(self, label_el, target):
        """Find the input element associated with a label."""
        # Method 1: label[for] → #id
        for_id = await label_el.get_attribute("for")
        if for_id:
            input_el = await target.query_selector(f"#{for_id}")
            if input_el:
                return input_el

        # Method 2: Input within the same row/cell (common in Taleo table layouts)
        parent_row = await label_el.evaluate_handle(
            "el => el.closest('tr') || el.closest('.formRow') || el.parentElement"
        )
        if parent_row:
            input_el = await parent_row.as_element().query_selector(
                'input:not([type="hidden"]), select, textarea'
            )
            if input_el:
                return input_el

        # Method 3: Next sibling
        input_el = await label_el.evaluate_handle(
            """el => {
                let next = el.nextElementSibling;
                while (next) {
                    if (next.matches('input, select, textarea')) return next;
                    let child = next.querySelector('input, select, textarea');
                    if (child) return child;
                    next = next.nextElementSibling;
                }
                return null;
            }"""
        )
        element = await input_el.as_element()
        if element:
            return element

        return None

    async def _try_resume_upload(self, target) -> bool:
        """Try to upload resume on the current step."""
        resume_path = self.answer_pool.get_resume_path()
        if not resume_path or not os.path.exists(resume_path):
            return False

        file_inputs = await target.query_selector_all('input[type="file"]')
        for fi in file_inputs:
            # Check if this looks like a resume upload
            parent_text = await fi.evaluate(
                "el => (el.closest('div') || el.parentElement).innerText || ''"
            )
            if any(kw in parent_text.lower() for kw in ["resume", "cv", "attach"]):
                await fi.set_input_files(resume_path)
                await self.human_delay(2.0, 4.0)
                logger.info("Resume uploaded on Oracle step")
                return True
        return False

    async def _click_next(self, target, page: Page) -> bool:
        """Click Next/Continue to advance the wizard."""
        selectors = [
            'button:has-text("Next")',
            'button:has-text("Continue")',
            'button:has-text("Save and Continue")',
            'input[type="submit"][value*="Next"]',
            'input[type="button"][value*="Next"]',
            'a:has-text("Next")',
            '[id*="next"], [id*="Next"]',
            '[id*="continue"], [id*="Continue"]',
        ]
        for sel in selectors:
            btn = await target.query_selector(sel)
            if btn:
                await btn.click(force=True)
                await self.human_delay(1.0, 2.0)
                return True
        return False
