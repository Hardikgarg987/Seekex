"""Google Forms filler — the simplest ATS type.

Google Forms have a predictable DOM structure:
  - Each question is in a div[role="listitem"]
  - Question text is in a [data-params] container or visible label
  - Field types: text input, radio, checkbox, dropdown, file upload
  - Single page, no login required

This is the first filler to build and test because it proves the entire
fill pipeline end-to-end with minimal complexity.
"""
import logging
from playwright.async_api import Page, ElementHandle

from fillers.base import BaseFiller, FillResult

logger = logging.getLogger(__name__)


class GoogleFormFiller(BaseFiller):
    """Fills Google Forms applications."""

    async def fill(self, page: Page, job_url: str, app_id: int) -> FillResult:
        """Fill all questions in a Google Form."""
        filled_fields: dict[str, str] = {}
        unmapped_fields: list[str] = []

        # Extract job info from the form title
        job_title = await self._get_form_title(page)
        employer_name = None  # Google Forms don't typically show employer

        # Wait for the form to fully load
        await page.wait_for_selector('[role="listitem"]', timeout=10_000)
        await self.human_delay(1.0, 2.0)

        # Get all question containers
        questions = await page.query_selector_all('[role="listitem"]')
        logger.info("Found %d question(s) in Google Form", len(questions))

        for i, question_el in enumerate(questions):
            try:
                question_text = await self._extract_question_text(question_el)
                if not question_text:
                    continue

                field_type = await self._detect_field_type(question_el)
                logger.debug("Q%d: '%s' (type=%s)", i, question_text, field_type)

                # Match against answer pool
                match = self.answer_pool.match(question_text)

                if match is None:
                    unmapped_fields.append(question_text)
                    logger.info("Unmapped: '%s'", question_text)
                    continue

                # Fill based on field type
                answer_value = match.answer_text or ""
                success = False

                if field_type == "short_text":
                    success = await self._fill_short_text(question_el, answer_value)
                elif field_type == "long_text":
                    success = await self._fill_long_text(question_el, answer_value)
                elif field_type == "radio":
                    success = await self._select_radio(question_el, answer_value)
                elif field_type == "checkbox":
                    success = await self._check_boxes(question_el, answer_value)
                elif field_type == "dropdown":
                    success = await self._select_dropdown(question_el, answer_value, page)
                elif field_type == "file_upload":
                    if match.file_path:
                        success = await self._upload_file(question_el, match.file_path, page)
                    else:
                        unmapped_fields.append(f"{question_text} (file required)")
                        continue
                elif field_type == "date":
                    success = await self._fill_date(question_el, answer_value)
                else:
                    logger.warning("Unknown field type '%s' for '%s'",
                                   field_type, question_text)
                    unmapped_fields.append(f"{question_text} (unknown type: {field_type})")
                    continue

                if success:
                    filled_fields[question_text] = answer_value
                    logger.info("Filled: '%s' → '%s' (tier=%s)",
                               question_text, answer_value[:50], match.match_tier)
                else:
                    unmapped_fields.append(f"{question_text} (fill failed)")

                # Checkpoint after each question
                self.checkpoint(app_id, step=i, data=filled_fields)
                await self.human_delay(0.5, 1.5)

            except Exception as e:
                logger.error("Error filling question %d: %s", i, e)
                unmapped_fields.append(f"Q{i}: error ({e})")

        return FillResult(
            success=len(unmapped_fields) == 0,
            filled_fields=filled_fields,
            unmapped_fields=unmapped_fields,
            job_title=job_title,
            employer_name=employer_name,
        )

    # ── Private helpers ───────────────────────────────────────────────

    async def _get_form_title(self, page: Page) -> str | None:
        """Extract the Google Form title."""
        selectors = [
            '[role="heading"][aria-level="1"]',
            'div.freebirdFormviewerViewHeaderTitle',
            'h1',
        ]
        for sel in selectors:
            el = await page.query_selector(sel)
            if el:
                text = (await el.inner_text()).strip()
                if text:
                    return text
        return None

    async def _extract_question_text(self, container: ElementHandle) -> str | None:
        """Extract the question text from a listitem container."""
        # Google Forms puts question text in a specific nested span
        selectors = [
            '[role="heading"]',
            'div[data-params] span',
            'span[dir="auto"]',
            'label',
        ]
        for sel in selectors:
            el = await container.query_selector(sel)
            if el:
                text = (await el.inner_text()).strip()
                # Filter out very short text (like "*" for required indicator)
                if text and len(text) > 1 and text != "*":
                    # Remove leading/trailing asterisks (required marker)
                    text = text.rstrip(" *").strip()
                    return text
        return None

    async def _detect_field_type(self, container: ElementHandle) -> str:
        """Detect the field type within a question container."""
        # Check in order of specificity
        checks = [
            ('input[type="text"]', "short_text"),
            ('input[type="email"]', "short_text"),
            ('input[type="url"]', "short_text"),
            ('input[type="tel"]', "short_text"),
            ('textarea', "long_text"),
            ('input[type="date"]', "date"),
            ('div[role="radiogroup"]', "radio"),
            ('div[role="group"]', "checkbox"),    # checkboxes use role=group
            ('div[role="listbox"]', "dropdown"),
            ('input[type="file"]', "file_upload"),
            # Fallback: look for specific Google Forms attributes
            ('[data-value]', "radio"),
        ]

        for selector, ftype in checks:
            el = await container.query_selector(selector)
            if el:
                return ftype

        return "unknown"

    async def _fill_short_text(self, container: ElementHandle, value: str) -> bool:
        """Fill a short text input."""
        input_el = await container.query_selector(
            'input[type="text"], input[type="email"], input[type="url"], '
            'input[type="tel"], input:not([type])'
        )
        if input_el:
            await input_el.click()
            await input_el.fill(value)
            await self.human_delay(0.3, 0.8)
            return True
        return False

    async def _fill_long_text(self, container: ElementHandle, value: str) -> bool:
        """Fill a textarea (long answer)."""
        textarea = await container.query_selector('textarea')
        if textarea:
            await textarea.click()
            await textarea.fill(value)
            await self.human_delay(0.3, 0.8)
            return True
        return False

    async def _select_radio(self, container: ElementHandle, value: str) -> bool:
        """Select a radio button option matching the value."""
        options = await container.query_selector_all('[role="radio"], [data-value]')
        for opt in options:
            label = (await opt.inner_text()).strip()
            if label.lower() == value.lower() or value.lower() in label.lower():
                await opt.click()
                await self.human_delay(0.3, 0.8)
                return True

        # Fallback: try to match by aria-label
        for opt in options:
            aria = await opt.get_attribute("aria-label") or ""
            if value.lower() in aria.lower():
                await opt.click()
                await self.human_delay(0.3, 0.8)
                return True

        logger.warning("Radio option not found: '%s'", value)
        return False

    async def _check_boxes(self, container: ElementHandle, value: str) -> bool:
        """Check one or more checkbox options.

        Value can be comma-separated for multiple selections:
        e.g., "Python, JavaScript, SQL"
        """
        targets = [v.strip().lower() for v in value.split(",")]
        options = await container.query_selector_all('[role="checkbox"]')

        matched_any = False
        for opt in options:
            label = (await opt.inner_text()).strip().lower()
            if any(t in label or label in t for t in targets):
                is_checked = await opt.get_attribute("aria-checked")
                if is_checked != "true":
                    await opt.click()
                    await self.human_delay(0.2, 0.5)
                matched_any = True

        return matched_any

    async def _select_dropdown(self, container: ElementHandle, value: str,
                                page: Page) -> bool:
        """Select a dropdown option in Google Forms.

        Google Forms dropdowns are custom div-based, not native <select>.
        """
        # Click the dropdown to open it
        dropdown = await container.query_selector('[role="listbox"]')
        if not dropdown:
            # Try the visible trigger element
            dropdown = await container.query_selector('[role="option"], [data-value]')

        if dropdown:
            await dropdown.click()
            await self.human_delay(0.5, 1.0)

            # Wait for dropdown options to appear
            options = await page.query_selector_all(
                '[role="option"], [data-value][role="option"]'
            )
            for opt in options:
                label = (await opt.inner_text()).strip()
                if label.lower() == value.lower() or value.lower() in label.lower():
                    await opt.click()
                    await self.human_delay(0.3, 0.8)
                    return True

            # Close dropdown if no match
            await page.keyboard.press("Escape")

        logger.warning("Dropdown option not found: '%s'", value)
        return False

    async def _upload_file(self, container: ElementHandle, file_path: str,
                           page: Page) -> bool:
        """Handle file upload in Google Forms.

        Note: Google Forms file uploads require Google sign-in. This may
        need special handling.
        """
        file_input = await container.query_selector('input[type="file"]')
        if file_input:
            await file_input.set_input_files(file_path)
            await self.human_delay(1.0, 2.0)
            return True

        # Google Forms sometimes uses a button that triggers a picker
        upload_btn = await container.query_selector('div[role="button"]')
        if upload_btn:
            logger.warning("Google Forms file upload via button — "
                          "may require manual interaction")
            return False

        return False

    async def _fill_date(self, container: ElementHandle, value: str) -> bool:
        """Fill a date input."""
        date_input = await container.query_selector('input[type="date"]')
        if date_input:
            await date_input.fill(value)
            await self.human_delay(0.3, 0.8)
            return True
        return False
