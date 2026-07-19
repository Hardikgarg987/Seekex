# Gmail API Setup Guide for Seekex OTP Retrieval

## Overview

Seekex uses the Gmail API with **read-only** access (`gmail.readonly` scope) to
automatically retrieve OTP/verification codes sent by job application platforms
(Workday, Oracle, etc.). The agent **cannot** send, delete, or modify any emails.

---

## Step-by-Step Setup

### 1. Create a Google Cloud Project

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Click **Select a Project** → **New Project**
3. Name it something like `seekex-otp` → **Create**
4. Make sure the new project is selected in the top-left dropdown

### 2. Enable the Gmail API

1. Go to **APIs & Services** → **Library**
2. Search for **Gmail API**
3. Click **Gmail API** → **Enable**

### 3. Configure OAuth Consent Screen

1. Go to **APIs & Services** → **OAuth consent screen**
2. Select **External** → **Create**
3. Fill in:
   - App name: `Seekex OTP Reader`
   - User support email: your email
   - Developer contact: your email
4. Click **Save and Continue**
5. On **Scopes** page, click **Add or Remove Scopes**
   - Find and select `https://www.googleapis.com/auth/gmail.readonly`
   - Click **Update** → **Save and Continue**
6. On **Test users** page, click **Add Users**
   - Add your Gmail address
   - Click **Save and Continue**

### 4. Create OAuth 2.0 Credentials

1. Go to **APIs & Services** → **Credentials**
2. Click **Create Credentials** → **OAuth client ID**
3. Application type: **Desktop app**
4. Name: `Seekex Desktop`
5. Click **Create**
6. Click **Download JSON** on the popup
7. Save the downloaded file as:
   ```
   config/gmail_credentials.json
   ```

### 5. Authorize the App

Run the setup script:

```bash
python -m otp.gmail_setup
```

This will:
1. Open your browser for Google sign-in
2. Ask you to grant read-only Gmail access
3. Save the token to `config/gmail_token.json`

You only need to do this **once**. The token auto-refreshes.

---

## Verifying It Works

After setup, the OTP fetcher is used automatically by the Workday filler
when it needs to enter a verification code. You can test it manually:

```python
from otp.gmail_otp import GmailOTPFetcher
import time

fetcher = GmailOTPFetcher()
# This will search for OTP emails received in the last 2 minutes
code = fetcher.wait_for_otp(trigger_time=time.time() - 120)
print(f"Found code: {code}")
```

---

## Revoking Access

You can revoke the app's access at any time:

1. Go to [Google Account → Security → Third-party apps](https://myaccount.google.com/permissions)
2. Find **Seekex OTP Reader**
3. Click **Remove Access**

After revoking, delete `config/gmail_token.json` and re-run `python -m otp.gmail_setup`.

---

## Troubleshooting

| Issue | Solution |
|-------|----------|
| "Access blocked: This app's request is invalid" | Make sure you added your email as a test user (Step 3.6) |
| "File not found: gmail_credentials.json" | Download OAuth credentials again (Step 4) |
| Token expired errors | Delete `config/gmail_token.json` and re-run setup |
| OTP not found by Gmail fetcher | The agent falls back to manual terminal input automatically |
