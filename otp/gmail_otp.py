"""Gmail OTP fetcher — polls your inbox for OTP/verification emails
after a trigger event (e.g., clicking "Create Account" on Workday).

Usage:
    from otp.gmail_otp import GmailOTPFetcher

    fetcher = GmailOTPFetcher()
    code = fetcher.wait_for_otp(trigger_time=time.time())
    if code:
        # type code into the form
    else:
        # fall back to manual entry
"""
import base64
import logging
import os
import re
import time

from dotenv import load_dotenv
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

load_dotenv()
logger = logging.getLogger(__name__)

TOKEN_PATH = os.getenv("GMAIL_TOKEN_PATH", "config/gmail_token.json")


class GmailOTPFetcher:
    """Polls Gmail for OTP emails received after a given trigger time."""

    POLL_INTERVAL = 5       # seconds between inbox checks
    MAX_WAIT = 120          # total timeout in seconds (2 minutes)

    # Matches 4-8 digit numeric codes — the most common OTP format
    OTP_PATTERN = re.compile(r'\b(\d{4,8})\b')

    # Known ATS sender domains — emails from these are prioritized
    ATS_SENDER_DOMAINS = [
        "workday.com", "myworkday.com", "myworkdayjobs.com",
        "oraclecloud.com", "taleo.net",
        "greenhouse.io",
        "noreply@",
    ]

    # Gmail search query fragments for OTP-like emails
    SUBJECT_KEYWORDS = [
        "verification", "verify", "OTP", "code",
        "one-time", "one time", "security code",
        "confirm your email", "confirm email",
    ]

    def __init__(self, token_path: str = TOKEN_PATH):
        """Initialize with a saved Gmail API token.

        Run `python -m otp.gmail_setup` first to create the token.
        """
        if not os.path.exists(token_path):
            raise FileNotFoundError(
                f"Gmail token not found at {token_path}. "
                "Run `python -m otp.gmail_setup` first."
            )
        creds = Credentials.from_authorized_user_file(token_path)
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
        self._service = build("gmail", "v1", credentials=creds)
        logger.info("Gmail OTP fetcher initialized")

    def wait_for_otp(self, trigger_time: float) -> str | None:
        """Poll Gmail for OTP emails received after trigger_time.

        Args:
            trigger_time: Unix timestamp (time.time()) of when the OTP was
                triggered (e.g., when the agent clicked "Create Account").

        Returns:
            The OTP code string if found, or None on timeout.
        """
        deadline = time.time() + self.MAX_WAIT
        after_epoch = int(trigger_time)

        logger.info("Waiting for OTP email (timeout: %ds)...", self.MAX_WAIT)

        while time.time() < deadline:
            messages = self._search_otp_emails(after_epoch)
            for msg_id in messages:
                body = self._get_message_body(msg_id)
                if body:
                    code = self._extract_code(body)
                    if code:
                        logger.info("Found OTP: %s", code)
                        return code

            remaining = int(deadline - time.time())
            logger.debug("No OTP yet, retrying in %ds (%ds remaining)...",
                        self.POLL_INTERVAL, remaining)
            time.sleep(self.POLL_INTERVAL)

        logger.warning("OTP not found within %ds timeout", self.MAX_WAIT)
        return None

    def _search_otp_emails(self, after_epoch: int) -> list[str]:
        """Search Gmail for recent OTP-like emails. Returns message IDs."""
        # Build subject filter: (subject:verification OR subject:OTP OR ...)
        subject_parts = " OR ".join(
            f"subject:{kw}" for kw in self.SUBJECT_KEYWORDS
        )
        query = f"after:{after_epoch} ({subject_parts})"

        try:
            results = self._service.users().messages().list(
                userId="me", q=query, maxResults=5
            ).execute()
            messages = results.get("messages", [])
            return [m["id"] for m in messages]
        except Exception as e:
            logger.error("Gmail API search failed: %s", e)
            return []

    def _get_message_body(self, message_id: str) -> str | None:
        """Fetch the plain-text body of a Gmail message."""
        try:
            msg = self._service.users().messages().get(
                userId="me", id=message_id, format="full"
            ).execute()
            return self._extract_text_from_payload(msg.get("payload", {}))
        except Exception as e:
            logger.error("Failed to fetch message %s: %s", message_id, e)
            return None

    def _extract_text_from_payload(self, payload: dict) -> str:
        """Recursively extract plain text from a Gmail message payload."""
        mime_type = payload.get("mimeType", "")
        body_data = payload.get("body", {}).get("data")

        if mime_type == "text/plain" and body_data:
            return base64.urlsafe_b64decode(body_data).decode("utf-8", errors="ignore")

        if mime_type == "text/html" and body_data:
            # Strip HTML tags for a rough text extraction
            html = base64.urlsafe_b64decode(body_data).decode("utf-8", errors="ignore")
            return re.sub(r'<[^>]+>', ' ', html)

        # Multipart: recurse into parts
        parts = payload.get("parts", [])
        texts = []
        for part in parts:
            text = self._extract_text_from_payload(part)
            if text:
                texts.append(text)
        return "\n".join(texts)

    def _extract_code(self, body: str) -> str | None:
        """Extract an OTP code from the email body text.

        Strategy: find all 4-8 digit numbers, prefer the one that appears
        near keywords like 'code', 'OTP', 'verification'.
        """
        # Look for codes near OTP-related keywords (within 100 chars)
        context_pattern = re.compile(
            r'(?:code|otp|verification|verify|one.?time|pin)[^a-zA-Z0-9]{0,30}(\d{4,8})',
            re.IGNORECASE
        )
        match = context_pattern.search(body)
        if match:
            return match.group(1)

        # Also check for code *before* the keyword
        reverse_pattern = re.compile(
            r'(\d{4,8})[^a-zA-Z0-9]{0,30}(?:is your|is the|verification|code)',
            re.IGNORECASE
        )
        match = reverse_pattern.search(body)
        if match:
            return match.group(1)

        # Fallback: just grab the first standalone 4-8 digit number
        match = self.OTP_PATTERN.search(body)
        if match:
            return match.group(1)

        return None
