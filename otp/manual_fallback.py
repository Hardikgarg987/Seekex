"""Manual OTP fallback — prompts in the terminal when Gmail fetch fails.

Used when:
  - Gmail API token has expired
  - OTP came via SMS instead of email
  - A platform uses a non-standard verification flow
"""
import logging

logger = logging.getLogger(__name__)


def prompt_manual_otp(context: str = "") -> str:
    """Block and wait for the user to type an OTP in the terminal.

    Args:
        context: Optional description of what triggered the OTP
                 (e.g., "Workday account creation for acme.myworkdayjobs.com")

    Returns:
        The OTP string entered by the user.
    """
    logger.warning("Falling back to manual OTP entry")

    print("\n" + "=" * 60)
    print("⚠️  MANUAL OTP REQUIRED")
    if context:
        print(f"   Context: {context}")
    print("   Check your email/SMS for the verification code.")
    print("=" * 60)

    while True:
        code = input("   Enter OTP code: ").strip()
        if code and code.isdigit() and 4 <= len(code) <= 8:
            logger.info("Manual OTP entered: %s", code)
            return code
        print("   ❌ Please enter a valid 4-8 digit code.")
