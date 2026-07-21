"""Extracts URLs from raw message text and classifies which ATS
(Applicant Tracking System) each link likely belongs to.

This is a pure, dependency-free module so it can be unit tested with
plain strings without needing a Telegram connection or a database.
"""
import re
from urllib.parse import urlparse, urlunparse, parse_qsl, urlencode

URL_PATTERN = re.compile(
    r'https?://[^\s<>"\')\]]+',
    re.IGNORECASE,
)

# Ordered checks: first match wins. Match against the hostname.
# These 5 domains are the ONLY ones we care about — everything else is
# dropped at ingestion time.  The whitelist IS the ATS classification:
# if classify_ats() returns "unknown", the URL isn't whitelisted.
ATS_DOMAIN_RULES = [
    ("ashby",      lambda host: "ashbyhq.com" in host),
    ("workday",    lambda host: "myworkdayjobs.com" in host or "workday.com" in host),
    ("greenhouse", lambda host: "greenhouse.io" in host),
    ("lever",      lambda host: "lever.co" in host),
    ("oracle",     lambda host: "oraclecloud.com" in host or "taleo.net" in host),
]

# Tracking params we strip when normalizing a URL for dedup purposes.
TRACKING_PARAM_PREFIXES = ("utm_", "ref", "src", "fbclid", "gclid", "igshid")


def extract_urls(text: str) -> list[str]:
    """Return all http(s) URLs found in a block of text, in order."""
    if not text:
        return []
    found = URL_PATTERN.findall(text)
    # Strip trailing punctuation that regex sometimes swallows (e.g. "link.")
    cleaned = [u.rstrip(".,;:!?)»") for u in found]
    return cleaned


def normalize_url(url: str) -> str:
    """Lowercase host, strip tracking query params and fragments, so the
    same job posting shared with different tracking tags dedupes to one
    row."""
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    query_pairs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not any(k.lower().startswith(p) for p in TRACKING_PARAM_PREFIXES)
    ]
    query_pairs.sort()
    new_query = urlencode(query_pairs)
    normalized = urlunparse((
        parsed.scheme.lower(),
        host,
        parsed.path.rstrip("/") or "/",
        "",
        new_query,
        "",
    ))
    return normalized


def get_domain(url: str) -> str:
    return urlparse(url).netloc.lower()


def classify_ats(url: str) -> str:
    """Best-effort ATS classification based on the URL alone.
    Returns 'unknown' for URLs outside the 5 whitelisted domains —
    those are dropped at ingestion time."""
    host = get_domain(url)
    for ats_name, matcher in ATS_DOMAIN_RULES:
        if matcher(host):
            return ats_name
    return "unknown"


def is_whitelisted(url: str) -> bool:
    """True if the URL belongs to one of the 5 target ATS domains."""
    return classify_ats(url) != "unknown"


def extract_and_classify(text: str) -> list[dict]:
    """Convenience wrapper: returns a list of dicts, one per whitelisted
    URL found, ready to be inserted as job_links rows (minus source
    metadata, which the caller attaches).

    URLs that don't belong to the 5 target domains are silently dropped.
    """
    results = []
    for raw_url in extract_urls(text):
        normalized = normalize_url(raw_url)
        ats = classify_ats(normalized)
        if ats == "unknown":
            continue  # not a whitelisted domain — skip
        results.append({
            "extracted_url": raw_url,
            "normalized_url": normalized,
            "domain": get_domain(normalized),
            "detected_ats": ats,
        })
    return results


if __name__ == "__main__":
    samples = [
        "Ashby role: https://jobs.ashbyhq.com/somecompany/12345",
        "New opening! Apply here: https://mycompany.myworkdayjobs.com/en-US/careers/job/12345?utm_source=telegram",
        "Greenhouse role -> https://boards.greenhouse.io/somecompany/jobs/6789012",
        "Lever opening: https://jobs.lever.co/coolstartup/abcdef-1234",
        "Oracle careers page: https://company.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/999",
        "Google form (should be DROPPED): https://docs.google.com/forms/d/e/1FAIpQLSf.../viewform",
        "Random link (should be DROPPED): https://example.com/blog/post-1",
    ]
    for s in samples:
        print(s)
        results = extract_and_classify(s)
        if results:
            for r in results:
                print("  ->", r)
        else:
            print("  -> (dropped — not whitelisted)")

