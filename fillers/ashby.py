"""Ashby (ashbyhq.com) filler — single-page application form, no login required.

Ashby forms have a well-known, consistent DOM structure:
  - Forms rendered inside `.ashby-application-form-container`
  - Individual fields in `.ashby-application-form-field-entry`
  - Question labels in `.ashby-application-form-question-title`
  - Often embedded in an iframe on the employer's careers page
  - Standard fields: name, email, phone, resume upload
  - Custom screening questions (text, select, radio, checkbox)
  - Single page, no account/login required
"""
import logging
import os

from playwright.async_api import Page

from fillers.base import BaseFiller, FillResult

logger = logging.getLogger(__name__)


# Standard Ashby field selectors mapped to answer pool keys.
# Ashby uses relatively predictable name/id attributes for standard fields.
KNOWN_FIELDS: list[tuple[str, str, str]] = [
    # (CSS selector, answer_pool category, answer_pool question_pattern)
    ('input[name="name"], input[name="_systemfield_name"]', 'personal', 'Full Name'),
    ('input[name="firstName"], input[name="_systemfield_firstName"]', 'personal', 'First Name'),
    ('input[name="lastName"], input[name="_systemfield_lastName"]', 'personal', 'Last Name'),
    ('input[name="email"], input[name="_systemfield_email"], input[type="email"]', 'personal', 'Email'),
    ('input[name="phone"], input[name="_systemfield_phone"], input[type="tel"]', 'personal', 'Phone'),
    ('input[name="location"], input[name="_systemfield_location"]', 'personal', 'City'),
    ('input[name="linkedInUrl"], input[name*="linkedin"]', 'personal', 'LinkedIn Profile'),
    ('input[name="currentCompany"], input[name*="company"]', 'work', 'Current Company'),
]


class AshbyFiller(BaseFiller):
    """Fills Ashby (ashbyhq.com) job application forms."""

    async def fill(self, page: Page, job_url: str, app_id: int) -> FillResult:
        """Fill out an Ashby application form."""
        filled_fields: dict[str, str] = {}
        unmapped_fields: list[str] = []

        # Wait for the Ashby form to load
        try:
            await page.wait_for_selector(
                '.ashby-application-form-container, '
                'form[class*="ashby"], '
                '[class*="application-form"]',
                timeout=15_000,
            )
        except Exception:
            logger.warning("Ashby form container not found — "
                          "trying to fill visible fields anyway")

        await self.human_delay(1.5, 3.0)

        # Check if the form is inside an iframe (Ashby embeds)
        iframe = await page.query_selector(
            'iframe[src*="ashbyhq"], iframe[src*="ashby"]'
        )
        target = page
        if iframe:
            frame = await iframe.content_frame()
            if frame:
                logger.info("Ashby form is inside an iframe — switching context")
                target = frame
                await target.wait_for_load_state("domcontentloaded")

        # Extract job info
        job_title = await self._extract_ashby_title(target)
        if not job_title:
            job_title = await self.extract_job_title(target)
        employer_name = await self._extract_ashby_company(target)
        if not employer_name:
            employer_name = await self.extract_employer_name(target)

        # Step 1: Fill standard/known fields
        for selector, category, pattern in KNOWN_FIELDS:
            value = self.answer_pool.get_by_key(category, pattern)
            if value and await self.safe_fill(target, selector, value):
                filled_fields[pattern] = value
                logger.info("Filled standard field: %s → '%s'", pattern, value[:30])
            await self.human_delay(0.3, 0.8)

        # Try filling Full Name as First + Last if Full Name wasn't matched
        if "Full Name" not in filled_fields:
            first = self.answer_pool.get_by_key("personal", "First Name")
            last = self.answer_pool.get_by_key("personal", "Last Name")
            if first and last:
                full_name = f"{first} {last}"
                name_sel = 'input[name="name"], input[name="_systemfield_name"]'
                if await self.safe_fill(target, name_sel, full_name):
                    filled_fields["Full Name"] = full_name

        self.checkpoint(app_id, step="known_fields", data=filled_fields)

        # Step 2: Upload resume
        resume_path = self.answer_pool.get_resume_path()
        if resume_path:
            resume_uploaded = await self._upload_resume(target, resume_path)
            if resume_uploaded:
                filled_fields["Resume"] = resume_path
                logger.info("Resume uploaded: %s", resume_path)
            else:
                unmapped_fields.append("Resume (upload failed)")

        self.checkpoint(app_id, step="resume", data=filled_fields)

        # Step 3: Upload cover letter if available
        cover_letter = self.answer_pool.get_cover_letter()
        if cover_letter:
            cl_textarea = await target.query_selector(
                'textarea[name*="cover"], textarea[name*="coverLetter"]'
            )
            if cl_textarea:
                await cl_textarea.fill(cover_letter)
                filled_fields["Cover Letter"] = cover_letter[:50] + "..."
                await self.human_delay(0.5, 1.0)

        # Step 4: Fill custom/dynamic questions
        custom_result = await self._fill_custom_questions(target)
        filled_fields.update(custom_result["filled"])
        unmapped_fields.extend(custom_result["unmapped"])

        self.checkpoint(app_id, step="custom_questions", data=filled_fields)

        return FillResult(
            success=len(unmapped_fields) == 0,
            filled_fields=filled_fields,
            unmapped_fields=unmapped_fields,
            job_title=job_title,
            employer_name=employer_name,
        )

    # ── Private helpers ───────────────────────────────────────────────

    async def _extract_ashby_title(self, page) -> str | None:
        """Extract job title from Ashby-specific selectors."""
        selectors = [
            'h1[class*="posting-headline"]',
            'h1[class*="job-title"]',
            '.ashby-job-posting-brief-title',
            'h1',
        ]
        for sel in selectors:
            el = await page.query_selector(sel)
            if el:
                text = (await el.inner_text()).strip()
                if text and len(text) < 200:
                    return text
        return None

    async def _extract_ashby_company(self, page) -> str | None:
        """Extract company name from Ashby-specific selectors."""
        selectors = [
            '.ashby-job-posting-brief-company-name',
            '[class*="company-name"]',
            'meta[property="og:site_name"]',
        ]
        for sel in selectors:
            el = await page.query_selector(sel)
            if el:
                # Handle meta tags differently
                if sel.startswith("meta"):
                    content = await el.get_attribute("content")
                    if content:
                        return content.strip()
                else:
                    text = (await el.inner_text()).strip()
                    if text:
                        return text
        return None

    async def _upload_resume(self, page, resume_path: str) -> bool:
        """Upload resume to Ashby's file input."""
        selectors = [
            'input[type="file"][name*="resume"]',
            'input[type="file"][name*="Resume"]',
            '.ashby-application-form-field-entry input[type="file"]',
            'input[type="file"]',  # fallback: first file input
        ]
        for sel in selectors:
            if await self.safe_upload(page, sel, resume_path):
                return True

        # Try hidden file input behind a button
        upload_btn = await page.query_selector(
            'button:has-text("Upload"), button:has-text("Attach"), '
            '[class*="file-upload"], [class*="dropzone"]'
        )
        if upload_btn:
            hidden_input = await upload_btn.evaluate_handle(
                """el => {
                    const parent = el.closest('.ashby-application-form-field-entry') || el.parentElement;
                    return parent ? parent.querySelector('input[type="file"]') : null;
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

        Ashby wraps each question in a `.ashby-application-form-field-entry`
        container with a `.ashby-application-form-question-title` label.
        """
        filled: dict[str, str] = {}
        unmapped: list[str] = []

        # Find all field-entry containers (Ashby-specific)
        containers = await page.query_selector_all(
            '.ashby-application-form-field-entry, '
            '.ashby-application-form-section-container div[class*="field"], '
            'div[class*="field-entry"], '
            'div[class*="form-field"]'
        )

        # Fallback: if no Ashby-specific containers found, use generic approach
        if not containers:
            containers = await page.query_selector_all(
                '.field, div[class*="field"], div[class*="question"]'
            )

        for container in containers:
            try:
                # Extract label/question text
                label_el = await container.query_selector(
                    '.ashby-application-form-question-title, '
                    'label, legend, [class*="label"], [class*="title"]'
                )
                if not label_el:
                    continue

                label_text = (await label_el.inner_text()).strip()
                if not label_text or len(label_text) < 2:
                    continue

                # Skip already-filled standard fields
                if any(label_text.lower() in pattern.lower()
                       for _, _, pattern in KNOWN_FIELDS):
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
                logger.debug("Error processing Ashby custom field: %s", e)
                continue

        return {"filled": filled, "unmapped": unmapped}
