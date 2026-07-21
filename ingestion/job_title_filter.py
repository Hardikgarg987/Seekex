"""Job title filter — decides whether a scraped title matches the target
roles (Software Developer / AI / ML) at the entry level (<1 year exp).

This is a pure, dependency-free module so it can be unit tested with
plain strings without needing Playwright or a database.

Strategy:
    PASS if the title matches at least one ROLE keyword
         AND does NOT match any SENIORITY disqualifier.
    Titles with no seniority indicator are kept (false positive > missed
    opportunity).
"""
import re
from dataclasses import dataclass


@dataclass
class FilterResult:
    """Result of filtering a job title."""
    passes: bool
    reason: str
    matched_role: str | None = None


# ── Role keywords (any of these must appear) ───────────────────────────

ROLE_KEYWORDS: list[str] = [
    # Software Engineering
    "software developer",
    "software engineer",
    "sde",
    "swe",
    "full stack",
    "fullstack",
    "full-stack",
    "frontend",
    "front end",
    "front-end",
    "backend",
    "back end",
    "back-end",
    "web developer",
    "application developer",
    "dev engineer",
    "developer",

    # AI / ML
    "machine learning",
    "ml engineer",
    "ai engineer",
    "artificial intelligence",
    "data scientist",
    "deep learning",
    "nlp engineer",
    "computer vision",
    "ai/ml",
    "ml/ai",
    "ai developer",
    "ml developer",
    "research engineer",
    "applied scientist",
    "data engineer",
    "generative ai",
    "genai",
    "llm",
]

# ── Seniority disqualifiers (any of these → reject) ───────────────────

SENIORITY_DISQUALIFIERS: list[str] = [
    "senior",
    "sr.",
    "sr ",
    "lead",
    "staff",
    "principal",
    "architect",
    "manager",
    "director",
    "vp ",
    "vice president",
    "head of",
    "distinguished",

    # Explicit high-experience requirements
    "5+ year",
    "4+ year",
    "3+ year",
    "5-7 year",
    "3-5 year",
    "4-6 year",
    "6+ year",
    "7+ year",
    "8+ year",
    "10+ year",
]

# ── Entry-level boosters (positive signal but not required) ───────────

ENTRY_LEVEL_BOOSTERS: list[str] = [
    "entry level",
    "entry-level",
    "junior",
    "jr.",
    "jr ",
    "new grad",
    "new graduate",
    "fresher",
    "intern",
    "associate",
    "0-1 year",
    "0-2 year",
    "1 year",
    "graduate",
    "trainee",
    "apprentice",
    "campus",
]


def _normalize(text: str) -> str:
    """Lowercase and collapse whitespace for matching."""
    return re.sub(r"\s+", " ", text.strip().lower())


def is_relevant(title: str | None) -> FilterResult:
    """Check whether a job title matches the target profile.

    Args:
        title: The scraped job title string. None/empty → passes
               (benefit of the doubt if we couldn't scrape a title).

    Returns:
        FilterResult with passes=True/False and a human-readable reason.
    """
    if not title or not title.strip():
        return FilterResult(
            passes=True,
            reason="No title available — keeping (benefit of the doubt)",
        )

    normalized = _normalize(title)

    # Step 1: Check for at least one matching role keyword
    matched_role = None
    for keyword in ROLE_KEYWORDS:
        if keyword in normalized:
            matched_role = keyword
            break

    if matched_role is None:
        return FilterResult(
            passes=False,
            reason=f"Title '{title}' does not match any SWE/AI/ML role keyword",
        )

    # Step 2: Check for seniority disqualifiers
    for disqualifier in SENIORITY_DISQUALIFIERS:
        if disqualifier in normalized:
            return FilterResult(
                passes=False,
                reason=(
                    f"Title '{title}' matches role '{matched_role}' but "
                    f"disqualified by seniority keyword '{disqualifier.strip()}'"
                ),
            )

    # Step 3: Check for entry-level boosters (informational, doesn't
    # affect the pass/fail decision)
    booster_found = None
    for booster in ENTRY_LEVEL_BOOSTERS:
        if booster in normalized:
            booster_found = booster
            break

    if booster_found:
        reason = (
            f"Matches role '{matched_role}' with entry-level signal "
            f"'{booster_found}'"
        )
    else:
        reason = (
            f"Matches role '{matched_role}' — no explicit seniority "
            f"indicator, keeping"
        )

    return FilterResult(passes=True, reason=reason, matched_role=matched_role)


if __name__ == "__main__":
    test_titles = [
        # Should PASS
        "Software Developer",
        "Junior Software Engineer",
        "Entry Level ML Engineer",
        "AI/ML Developer - New Grad",
        "Full Stack Developer Intern",
        "Machine Learning Engineer",
        "Frontend Developer",
        "Associate Data Scientist",
        "SDE I",
        "Research Engineer - NLP",
        "GenAI Engineer",
        "Graduate Software Developer",
        "Backend Developer (0-1 years)",

        # Should FAIL (wrong role)
        "Marketing Manager",
        "Sales Representative",
        "Product Manager",
        "HR Coordinator",
        "UX Designer",

        # Should FAIL (right role but too senior)
        "Senior Software Engineer",
        "Staff ML Engineer",
        "Lead AI Engineer",
        "Principal Software Architect",
        "Sr. Full Stack Developer",
        "Software Engineer (5+ years)",
        "Senior Data Scientist",
        "Director of Engineering",
        "VP Engineering",

        # Edge cases
        None,
        "",
        "Software Developer / Machine Learning",
    ]

    for title in test_titles:
        result = is_relevant(title)
        status = "PASS" if result.passes else "FAIL"
        display = title if title else repr(title)
        print(f"  {status}  {display}")
        print(f"         {result.reason}")
        print()
