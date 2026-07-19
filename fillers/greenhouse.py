"""Greenhouse filler — single-page application form, no login required.

Greenhouse forms have a well-known, consistent DOM structure:
  - Standard fields with predictable IDs: #first_name, #last_name, #email, etc.
  - Resume upload via input[type="file"]
  - Custom questions in labeled field containers
  - Usually a single page, sometimes with sections
"""
import logging
from playwright.async_api import Page

from fillers.base import BaseFiller, FillResult

logger = logging.getLogger(__name__)


# Standard Greenhouse field selectors mapped to answer pool keys
KNOWN_FIELDS: list[tuple[str, str, str]] = [
    # (CSS selector, answer_pool category, answer_pool question_pattern)
    ('#first_name', 'personal', 'First Name'),
    ('#last_name', 'personal', 'Last Name'),
    ('#email', 'personal', 'Email'),
    ('#phone', 'personal', 'Phone'),
    ('#job_application_location', 'personal', 'City'),
    ('#job_application_answers_attributes_0_text_value', 'personal', 'LinkedIn Profile'),
]


class GreenhouseFiller(BaseFiller):
    """Fills Greenhouse job application forms."""

    async def fill(self, page: Page, job_url: str, app_id: int) -> FillResult:
        """Fill out a Greenhouse application form."""
        filled_fields: dict[str, str] = {}
        unmapped_fields: list[str] = []

        # Wait for the application form to load
        try:
            await page.wait_for_selector(
                '#application_form, #greenhouse_application, #grnhse_app, '
                'form[action*="greenhouse"], .application-form',
                timeout=15_000,
            )
        except Exception:
            logger.warning("Greenhouse form container not found — "
                          "trying to fill visible fields anyway")

        await self.human_delay(1.5, 3.0)

        # Check if the form is inside an iframe (Greenhouse embeds)
        iframe = await page.query_selector('#grnhse_iframe, iframe[src*="greenhouse"]')
        target = page
        if iframe:
            frame = await iframe.content_frame()
            if frame:
                logger.info("Greenhouse form is inside an iframe — switching context")
                target = frame
                await target.wait_for_load_state("domcontentloaded")

        # Extract job info
        job_title = await self.extract_job_title(target)
        employer_name = await self.extract_employer_name(target)
        if not employer_name:
            employer_name = await self._extract_greenhouse_company(target)

        # Step 1: Fill standard/known fields
        for selector, category, pattern in KNOWN_FIELDS:
            value = self.answer_pool.get_by_key(category, pattern)
            if value and await self.safe_fill(target, selector, value):
                filled_fields[pattern] = value
                logger.info("Filled standard field: %s → '%s'", selector, value[:30])
            await self.human_delay(0.3, 0.8)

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

        # Step 3: Upload cover letter (if a field exists)
        cover_letter = self.answer_pool.get_cover_letter()
        if cover_letter:
            cl_textarea = await target.query_selector(
                '#cover_letter_text, textarea[name*="cover_letter"], '
                'textarea[id*="cover_letter"]'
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

        # Step 5: Handle demographic/EEO questions (if present)
        demo_result = await self._fill_demographic_section(target)
        filled_fields.update(demo_result["filled"])
        unmapped_fields.extend(demo_result["unmapped"])

        return FillResult(
            success=len(unmapped_fields) == 0,
            filled_fields=filled_fields,
            unmapped_fields=unmapped_fields,
            job_title=job_title,
            employer_name=employer_name,
        )

    # ── Private helpers ───────────────────────────────────────────────

    async def _extract_greenhouse_company(self, page) -> str | None:
        """Extract company name from Greenhouse-specific selectors."""
        selectors = [
            '.company-name', '.posting-categories .sort-by-dept',
            'span.company-name', 'meta[property="og:title"]',
        ]
        for sel in selectors:
            el = await page.query_selector(sel)
            if el:
                text = (await el.inner_text()).strip()
                if text:
                    return text
        return None

    async def _upload_resume(self, page, resume_path: str) -> bool:
        """Upload resume file to Greenhouse's resume input."""
        # Greenhouse uses these selectors for resume upload
        selectors = [
            '#resume', 'input[name="resume"]',
            'input[type="file"][name*="resume"]',
            '#job_application_resume',
            'input[type="file"]',  # fallback: first file input
        ]
        for sel in selectors:
            if await self.safe_upload(page, sel, resume_path):
                return True

        # Some Greenhouse forms use a drag-drop zone
        drop_zone = await page.query_selector(
            '.drop-zone, [class*="dropzone"], [class*="file-upload"]'
        )
        if drop_zone:
            # Try to find a hidden file input within the drop zone
            hidden_input = await drop_zone.query_selector('input[type="file"]')
            if hidden_input:
                await hidden_input.set_input_files(resume_path)
                await self.human_delay(1.0, 2.0)
                return True

        return False

    async def _fill_custom_questions(self, page) -> dict:
        """Fill custom application questions (the non-standard fields).

        Greenhouse puts custom questions in containers with labels.
        We extract the label text and match it against the answer pool.
        """
        filled: dict[str, str] = {}
        unmapped: list[str] = []

        # Find all question containers
        containers = await page.query_selector_all(
            '.field, .application-field, div[class*="field"]'
        )

        for container in containers:
            try:
                # Extract label text
                label_el = await container.query_selector(
                    'label, .field__label, legend'
                )
                if not label_el:
                    continue

                label_text = (await label_el.inner_text()).strip()
                if not label_text or len(label_text) < 2:
                    continue

                # Skip if this is a known field we already filled
                if any(label_text.lower() in pattern.lower()
                       for _, _, pattern in KNOWN_FIELDS):
                    continue

                # Match against answer pool
                match = self.answer_pool.match(label_text)
                if match is None:
                    unmapped.append(label_text)
                    continue

                answer = match.answer_text or ""

                # Determine field type and fill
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
                                # Try partial match on options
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
                    logger.info("Filled custom: '%s' → '%s'", label_text, answer[:50])
                else:
                    unmapped.append(f"{label_text} (field type unrecognized)")

                await self.human_delay(0.3, 0.8)

            except Exception as e:
                logger.debug("Error processing custom field: %s", e)
                continue

        return {"filled": filled, "unmapped": unmapped}

    async def _fill_demographic_section(self, page) -> dict:
        """Fill optional demographic/EEO-like questions if present.

        India-focused, so we mostly handle gender, disability status, etc.
        rather than US-specific EEO categories.
        """
        filled: dict[str, str] = {}
        unmapped: list[str] = []

        # Common Indian demographic selectors
        demo_selectors = [
            ('#gender', 'personal', 'Gender'),
            ('[name*="disability"]', 'preferences', 'Disability Status'),
        ]

        for selector, category, pattern in demo_selectors:
            el = await page.query_selector(selector)
            if el:
                value = self.answer_pool.get_by_key(category, pattern)
                if value:
                    tag = await el.evaluate("el => el.tagName.toLowerCase()")
                    if tag == "select":
                        try:
                            await el.select_option(label=value)
                            filled[pattern] = value
                        except Exception:
                            unmapped.append(pattern)
                    elif tag == "input":
                        await el.fill(value)
                        filled[pattern] = value

        return {"filled": filled, "unmapped": unmapped}
