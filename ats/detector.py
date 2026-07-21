"""ATS DOM detector — confirms which Applicant Tracking System powers a
job application page by inspecting the live DOM, not just the URL.

This refines/overrides the URL-based guess from Phase 1's
url_extractor.classify_ats() by actually loading the page in Playwright
and checking for ATS-specific DOM fingerprints.
"""
import logging

from playwright.async_api import Page

logger = logging.getLogger(__name__)


# Each ATS type maps to a list of CSS selectors that are strong signals.
# If ANY selector in the list matches, we consider it a confirmed detection.
ATS_FINGERPRINTS: dict[str, list[str]] = {
    "ashby": [
        '.ashby-application-form-container',
        '.ashby-application-form-field-entry',
        'script[src*="ashbyhq"]',
        'iframe[src*="ashbyhq"]',
        'meta[content*="ashby"]',
        'link[href*="ashbyhq.com"]',
    ],
    "workday": [
        '[data-automation-id]',                          # Workday's custom attribute
        '[data-automation-id="workdayMainContent"]',
        'script[src*="workday"]',
        'div[data-automation-id="pageHeaderContainer"]',
        'meta[name="generator"][content*="Workday"]',
    ],
    "greenhouse": [
        '#greenhouse_application',
        '#grnhse_app',
        'meta[content*="greenhouse"]',
        'div[data-controller="application"]',
        'form[action*="greenhouse.io"]',
        'link[href*="greenhouse.io"]',
    ],
    "lever": [
        '.posting-page',
        '.posting-headline',
        'div[class*="lever"]',
        'form[action*="lever.co"]',
        'link[href*="lever.co"]',
        'meta[property="og:url"][content*="lever.co"]',
        '.application-form[action*="lever"]',
    ],
    "oracle": [
        '[id*="taleo"]',
        'iframe[src*="oraclecloud"]',
        'div[id*="ORA_"]',
        'meta[name="generator"][content*="Oracle"]',
        'script[src*="oraclecloud"]',
        'form[action*="oraclecloud.com"]',
    ],
}

# Additional URL-based fallback patterns (supplements Phase 1 classifier)
URL_PATTERNS: dict[str, list[str]] = {
    "ashby": ["ashbyhq.com"],
    "workday": ["myworkdayjobs.com", "workday.com"],
    "greenhouse": ["greenhouse.io", "boards.greenhouse.io"],
    "lever": ["lever.co", "jobs.lever.co"],
    "oracle": ["oraclecloud.com", "taleo.net", "taleo.com"],
}


async def detect_ats(page: Page, url: str) -> str:
    """Detect the ATS type by inspecting the page DOM.

    Args:
        page: A Playwright Page that has already navigated to the job URL.
        url: The URL (used as a fallback signal).

    Returns:
        One of: 'workday', 'greenhouse', 'oracle', 'google_form', 'unknown'
    """
    # Phase 1: DOM fingerprinting (most reliable)
    for ats_type, selectors in ATS_FINGERPRINTS.items():
        for selector in selectors:
            try:
                element = await page.query_selector(selector)
                if element:
                    logger.info("Detected ATS '%s' via DOM selector: %s",
                               ats_type, selector)
                    return ats_type
            except Exception:
                # Some selectors may throw on complex pages; skip silently
                continue

    # Phase 2: URL-based fallback
    url_lower = url.lower()
    for ats_type, patterns in URL_PATTERNS.items():
        for pattern in patterns:
            if pattern in url_lower:
                logger.info("Detected ATS '%s' via URL pattern: %s",
                           ats_type, pattern)
                return ats_type

    # Phase 3: Page title / body text heuristics
    try:
        title = (await page.title()).lower()
        for ats_type in ("ashby", "workday", "greenhouse", "lever", "oracle"):
            if ats_type in title:
                logger.info("Detected ATS '%s' via page title", ats_type)
                return ats_type
    except Exception:
        pass

    logger.warning("Could not detect ATS type for URL: %s", url)
    return "unknown"


async def detect_and_update(page: Page, url: str, db_conn, job_link_id: int) -> str:
    """Detect ATS type and update the job_links row if the detection
    differs from the initial URL-based guess."""
    ats_type = await detect_ats(page, url)

    if ats_type != "unknown":
        db_conn.execute(
            "UPDATE job_links SET detected_ats = ? WHERE id = ?",
            (ats_type, job_link_id),
        )
        db_conn.commit()
        logger.info("Updated job_link %d: detected_ats = '%s'",
                    job_link_id, ats_type)

    return ats_type
