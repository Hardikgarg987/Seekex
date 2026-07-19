"""One-time interactive script to authorize Gmail API read-only access.

Run this once:
    python -m otp.gmail_setup

It will:
1. Open your browser for Google OAuth2 consent (scope: gmail.readonly)
2. Save the resulting token to the path in GMAIL_TOKEN_PATH (.env)

Prerequisites:
    - Create a Google Cloud project at https://console.cloud.google.com/
    - Enable the Gmail API
    - Create OAuth 2.0 credentials (Desktop application type)
    - Download the credentials JSON and save to config/gmail_credentials.json
    - See GMAIL_SETUP.md for detailed instructions
"""
import os
import logging

from dotenv import load_dotenv
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

load_dotenv()
logger = logging.getLogger(__name__)

# Read-only access to Gmail — cannot send, delete, or modify anything
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]

CREDENTIALS_PATH = os.getenv("GMAIL_CREDENTIALS_PATH", "config/gmail_credentials.json")
TOKEN_PATH = os.getenv("GMAIL_TOKEN_PATH", "config/gmail_token.json")


def authorize() -> Credentials:
    """Run the OAuth2 flow (or refresh an existing token) and return
    valid credentials."""
    creds = None

    # Check for existing token
    if os.path.exists(TOKEN_PATH):
        creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
        logger.info("Found existing token at %s", TOKEN_PATH)

    # If no valid credentials, run the consent flow
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            logger.info("Token expired — refreshing...")
            creds.refresh(Request())
        else:
            if not os.path.exists(CREDENTIALS_PATH):
                raise FileNotFoundError(
                    f"OAuth credentials not found at {CREDENTIALS_PATH}. "
                    "Download them from Google Cloud Console. "
                    "See GMAIL_SETUP.md for instructions."
                )
            logger.info("Starting OAuth2 consent flow...")
            flow = InstalledAppFlow.from_client_secrets_file(
                CREDENTIALS_PATH, SCOPES
            )
            creds = flow.run_local_server(port=0)

        # Save the token for future runs
        with open(TOKEN_PATH, "w") as token_file:
            token_file.write(creds.to_json())
        logger.info("Token saved to %s", TOKEN_PATH)

    return creds


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    creds = authorize()
    print("✅ Gmail API authorized successfully!")
    print(f"   Token saved to: {TOKEN_PATH}")
    print(f"   Scope: gmail.readonly (read-only)")
    print("   You can revoke access at: https://myaccount.google.com/permissions")
