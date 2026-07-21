"""Lever (lever.co) filler — single-page application form, no login required.

Lever forms have a well-known, consistent DOM structure:
  - Application pages live at jobs.lever.co/<company>/<jobid>/apply
  - The posting page shows job details; the /apply path shows the form
  - Standard fields: name, email, phone, current company, LinkedIn
  - Resume upload via input[type="file"] (sometimes hidden behind a button)
  - Custom questions in labeled containers
  - Single page, no account/login required
  - Lever sometimes auto-parses the resume to pre-fill fields
"""
import logging
import os

from playwright.async_api import Page

from fillers.base import BaseFiller, FillResult

logger = logging.getLogger(__name__)


# Standard Lever field selectors mapped to answer pool keys.
KNOWN_FIELDS: list[tuple[str, str, str]] = [
    # (CSS selector, answer_pool category, answer_pool question_pattern)
    ('input[name="name"]', 'personal', 'Full Name'),
    ('input[name="email"]', 'personal', 'Email'),
    ('input[name="phone"]', 'personal', 'Phone'),
    ('input[name="org"], input[name="currentCompany"]', 'work', 'Current Company'),
    ('input[name="urls[LinkedIn]"], input[name*="linkedin"]', 'personal', 'LinkedIn Profile'),
    ('input[name="urls[GitHub]"], input[name*="github"]', 'personal', 'GitHub Profile'),
    ('input[name="urls[Portfolio]"], input[name*="portfolio"]', 'personal', 'Portfolio URL'),
    ('input[name="urls[Twitter]"], input[name*="twitter"]', 'personal', 'Twitter'),
]


class LeverFiller(BaseFiller):
    """Fills Lever (lever.co) job application forms."""

    async def fill(self, page: Page, job_url: str, app_id: int) -> FillResult:
        """Fill out a Lever application form."""
        filled_fields: dict[str, str] = {}
        unmapped_fields: list[str] = []

        # Lever application forms are at /apply — navigate if needed
        if "/apply" not in page.url:
            apply_link = await page.query_selector(
                'a[href*="/apply"], a.posting-btn-submit, '
                'a:has-text("Apply"), button:has-text("Apply")'
            )
            if apply_link:
                await apply_link.click()
                await page.wait_for_load_state("networkidle", timeout=15_000)
                await self.human_delay(1.5, 3.0)

        # Wait for the application form to load
        try:
            await page.wait_for_selector(
                '.application-form, form[action*="lever"], '
                '.application-page, #application-form',
                timeout=15_000,
            )
        except Exception:
            logger.warning("Lever form container not found — "
                          "trying to fill visible fields anyway")

        await self.human_delay(1.5, 3.0)

        # Extract job info
        job_title = await self._extract_lever_title(page)
        if not job_title:
            job_title = await self.extract_job_title(page)
        employer_name = await self._extract_lever_company(page)
        if not employer_name:
            employer_name = await self.extract_employer_name(page)

        # Step 1: Fill standard/known fields
        for selector, category, pattern in KNOWN_FIELDS:
            value = self.answer_pool.get_by_key(category, pattern)
            if value and await self.safe_fill(page, selector, value):
                filled_fields[pattern] = value
                logger.info("Filled standard field: %s → '%s'", pattern, value[:30])
            await self.human_delay(0.3, 0.8)

        # Try filling Full Name as First + Last if Full Name wasn't matched
        if "Full Name" not in filled_fields:
            first = self.answer_pool.get_by_key("personal", "First Name")
            last = self.answer_pool.get_by_key("personal", "Last Name")
            if first and last:
                full_name = f"{first} {last}"
                name_sel = 'input[name="name"]'
                if await self.safe_fill(page, name_sel, full_name):
                    filled_fields["Full Name"] = full_name

        self.checkpoint(app_id, step="known_fields", data=filled_fields)

        # Step 2: Upload resume
        resume_path = self.answer_pool.get_resume_path()
        if resume_path:
            resume_uploaded = await self._upload_resume(page, resume_path)
            if resume_uploaded:
                filled_fields["Resume"] = resume_path
                logger.info("Resume uploaded: %s", resume_path)
                # Wait for Lever to parse the resume (it sometimes auto-fills)
                await self.human_delay(2.0, 4.0)
            else:
                unmapped_fields.append("Resume (upload failed)")

        self.checkpoint(app_id, step="resume", data=filled_fields)

        # Step 3: Upload cover letter if available
        cover_letter = self.answer_pool.get_cover_letter()
        if cover_letter:
            cl_textarea = await page.query_selector(
                'textarea[name*="comments"], textarea[name*="coverLetter"], '
                'textarea[name*="cover_letter"]'
            )
            if cl_textarea:
                await cl_textarea.fill(cover_letter)
                filled_fields["Cover Letter"] = cover_letter[:50] + "..."
                await self.human_delay(0.5, 1.0)

        # Step 4: Fill custom/dynamic questions
        custom_result = await self._fill_custom_questions(page)
        filled_fields.update(custom_result["filled"])
        unmapped_fields.extend(custom_result["unmapped"])

        self.checkpoint(app_id, step="custom_questions", data=filled_fields)

        # Step 5: Handle additional "cards" sections (Lever-specific)
        cards_result = await self._fill_card_sections(page)
        filled_fields.update(cards_result["filled"])
        unmapped_fields.extend(cards_result["unmapped"])

        return FillResult(
            success=len(unmapped_fields) == 0,
            filled_fields=filled_fields,
            unmapped_fields=unmapped_fields,
            job_title=job_title,
            employer_name=employer_name,
        )

    # ── Private helpers ───────────────────────────────────────────────

    async def _extract_lever_title(self, page) -> str | None:
        """Extract job title from Lever-specific selectors."""
        selectors = [
            '.posting-headline h2',
            'h2.posting-title',
            '.posting-headline',
            'h1.posting-title',
        ]
        for sel in selectors:
            el = await page.query_selector(sel)
            if el:
                text = (await el.inner_text()).strip()
                if text and len(text) < 200:
                    return text
        return None

    async def _extract_lever_company(self, page) -> str | None:
        """Extract company name from Lever-specific selectors."""
        selectors = [
            '.posting-categories .sort-by-team',
            '.main-header-logo img',
            'meta[property="og:site_name"]',
        ]
        for sel in selectors:
            el = await page.query_selector(sel)
            if el:
                if sel.startswith("meta"):
                    content = await el.get_attribute("content")
                    if content:
                        return content.strip()
                elif "img" in sel:
                    alt = await el.get_attribute("alt")
                    if alt:
                        return alt.strip()
                else:
                    text = (await el.inner_text()).strip()
                    if text:
                        return text
        return None

    async def _upload_resume(self, page, resume_path: str) -> bool:
        """Upload resume to Lever's file input."""
        selectors = [
            'input[type="file"][name*="resume"]',
            'input[type="file"][name*="Resume"]',
            '.application-form input[type="file"]',
            'input[type="file"]',  # fallback
        ]
        for sel in selectors:
            if await self.safe_upload(page, sel, resume_path):
                return True

        # Lever sometimes hides the file input behind a styled button
        upload_btn = await page.query_selector(
            '.resume-upload-button, button:has-text("Upload"), '
            'a:has-text("Upload Resume"), [class*="upload"]'
        )
        if upload_btn:
            # Try to find hidden file input nearby
            hidden_input = await page.evaluate_handle(
                """() => {
                    const fileInputs = document.querySelectorAll('input[type="file"]');
                    return fileInputs.length > 0 ? fileInputs[0] : null;
                }"""
            )
            element = await hidden_input.as_element()
            if element:
                await element.set_input_files(resume_path)
                await self.human_delay(1.0, 2.0)
                return True

        return False

    async def _fill_custom_questions(self, page) -> dict:
        """Fill custom application questions.

        Lever uses clear <label> tags with for attributes linking to
        inputs. Custom questions are typically in labeled containers.
        """
        filled: dict[str, str] = {}
        unmapped: list[str] = []

        # Find all question containers
        containers = await page.query_selector_all(
            '.application-question, .custom-question, '
            'div[class*="question"], div[class*="field"]'
        )

        # Fallback: use label-based approach if no specific containers
        if not containers:
            containers = await page.query_selector_all(
                '.application-form > div, form > div'
            )

        for container in containers:
            try:
                label_el = await container.query_selector(
                    'label, legend, [class*="label"]'
                )
                if not label_el:
                    continue

                label_text = (await label_el.inner_text()).strip()
                if not label_text or len(label_text) < 2:
                    continue

                # Skip standard fields we already handled
                if any(label_text.lower() in pattern.lower()
                       for _, _, pattern in KNOWN_FIELDS):
                    continue
                # Also skip resume/cover letter labels
                if any(kw in label_text.lower()
                       for kw in ["resume", "cv", "cover letter"]):
                    continue

                # Match against answer pool
                match = self.answer_pool.match(label_text)
                if match is None:
                    unmapped.append(label_text)
                    continue

                answer = match.answer_text or ""
                success = False

                # Text input
                text_input = await container.query_selector(
                    'input[type="text"], input[type="email"], '
                    'input[type="tel"], input[type="url"], input:not([type])'
                )
                if text_input:
                    await text_input.fill(answer)
                    success = True

                # Textarea
                if not success:
                    textarea = await container.query_selector('textarea')
                    if textarea:
                        await textarea.fill(answer)
                        success = True

                # Select dropdown
                if not success:
                    select = await container.query_selector('select')
                    if select:
                        try:
                            await select.select_option(label=answer)
                            success = True
                        except Exception:
                            try:
                                await select.select_option(value=answer)
                                success = True
                            except Exception:
                                options = await select.query_selector_all('option')
                                for opt in options:
                                    opt_text = (await opt.inner_text()).strip()
                                    if answer.lower() in opt_text.lower():
                                        val = await opt.get_attribute('value')
                                        if val:
                                            await select.select_option(value=val)
                                            success = True
                                            break

                # Radio buttons
                if not success:
                    radios = await container.query_selector_all(
                        'input[type="radio"]'
                    )
                    if radios:
                        for radio in radios:
                            radio_label = await radio.evaluate(
                                """el => {
                                    const label = el.closest('label') ||
                                                  document.querySelector(`label[for="${el.id}"]`);
                                    return label ? label.innerText.trim() : '';
                                }"""
                            )
                            if answer.lower() in radio_label.lower():
                                await radio.click()
                                success = True
                                break

                # Checkbox
                if not success:
                    checkboxes = await container.query_selector_all(
                        'input[type="checkbox"]'
                    )
                    if checkboxes:
                        targets = [v.strip().lower() for v in answer.split(",")]
                        for cb in checkboxes:
                            cb_label = await cb.evaluate(
                                """el => {
                                    const label = el.closest('label') ||
                                                  document.querySelector(`label[for="${el.id}"]`);
                                    return label ? label.innerText.trim() : '';
                                }"""
                            )
                            if any(t in cb_label.lower() for t in targets):
                                await cb.click()
                                success = True

                if success:
                    filled[label_text] = answer
                    logger.info("Filled custom: '%s' → '%s'",
                               label_text, answer[:50])
                else:
                    unmapped.append(f"{label_text} (field type unrecognized)")

                await self.human_delay(0.3, 0.8)

            except Exception as e:
                logger.debug("Error processing Lever custom field: %s", e)
                continue

        return {"filled": filled, "unmapped": unmapped}

    async def _fill_card_sections(self, page) -> dict:
        """Fill Lever's 'card' sections (work history, education, etc.).

        Some Lever forms have expandable card sections for structured
        data like work experience and education history. We attempt to
        fill these if present.
        """
        filled: dict[str, str] = {}
        unmapped: list[str] = []

        # Look for "Add" buttons for experience/education cards
        card_sections = await page.query_selector_all(
            '.application-additional, [class*="additional-cards"]'
        )

        for section in card_sections:
            try:
                header = await section.query_selector(
                    'h3, h4, [class*="header"], [class*="title"]'
                )
                if not header:
                    continue

                header_text = (await header.inner_text()).strip().lower()

                # Skip complex structured sections — these need special
                # handling that's beyond basic field mapping. Flag them
                # for manual review instead.
                if any(kw in header_text
                       for kw in ["experience", "education", "work history"]):
                    # Try to find and fill any simple text fields in the section
                    labels = await section.query_selector_all('label')
                    for label_el in labels:
                        label_text = (await label_el.inner_text()).strip()
                        if not label_text:
                            continue
                        match = self.answer_pool.match(label_text)
                        if match:
                            for_id = await label_el.get_attribute("for")
                            if for_id:
                                input_el = await page.query_selector(f"#{for_id}")
                                if input_el:
                                    await input_el.fill(match.answer_text or "")
                                    filled[label_text] = match.answer_text or ""

            except Exception as e:
                logger.debug("Error processing Lever card section: %s", e)
                continue

        return {"filled": filled, "unmapped": unmapped}
