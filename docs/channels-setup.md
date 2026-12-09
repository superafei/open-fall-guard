# Notification & Escalation Channels Setup Guide

**English** | [中文](channels-setup.zh-CN.md)

> **Disclaimer**: OpenFallGuard is an auxiliary home safety prototype only — **NOT a medical device**, and must never replace professional care or emergency services (911).

All alert channels and escalation settings are configured inside your **`/admin/ai`** Settings page (`AdminAiConfigUrl` from CloudFormation Outputs). Secrets are saved encrypted in **AWS SSM Parameter Store (Standard Tier, US$0/month)** and take effect within 60 seconds without redeploying.

<img src="images/admin-ai-channels.png" alt="OpenFallGuard Channels settings UI" width="680" />

---

## Channel 1 — Initial Alert (Instant)

Choose one primary instant alert method when a fall is confirmed:

### Option A: Plain-Text Email via AWS SNS (Default)
- Works out of the box with the `AlertEmail` you entered during CloudFormation deployment.
- **Required step**: Open the *"AWS Notification - Subscription Confirmation"* email in your **Inbox or Spam/Junk folder** and manually click **Confirm subscription**.
- **Important**: Even if you switch to SMTP or Telegram below, confirm this AWS SNS email subscription anyway — AWS SNS automatically acts as your safety fallback if your SMTP server ever fails.

### Option B: Rich HTML Email with Inline Photos (SMTP Server)
Sends a clean HTML alert card with embedded snapshot photos (and color-coded Weekly Health Digests) through your own email provider.

1. In `/admin/ai` → **2. Channels** → **Channel 1**, choose **Rich HTML Email (SMTP Server)**.
2. Pick your provider from **SMTP Host** (automatically selects the matching port):
   - **Gmail (`smtp.gmail.com`, port `465`)**: Enable 2-Step Verification on your Google Account, then go to **Google Account → Security → App passwords** to generate a 16-character App Password. Use that App Password (not your regular login password).
   - **163 Mail (`smtp.163.com`, port `465`)**: Sign in on the web → **Settings → POP3/SMTP/IMAP** → enable **IMAP/SMTP** and copy the generated **Authorization Code** (授权码). Make sure **From Email** is blank or matches your 163 Username.
   - **QQ Mail (`smtp.qq.com`, port `465`)**: Sign in on the web → **Settings → Account → POP3/IMAP/SMTP** → enable **IMAP/SMTP** and generate an **Authorization Code**. Make sure **From Email** is blank or matches your QQ Username.
   - **iCloud (`smtp.mail.me.com`, port `587`)**: Go to [account.apple.com](https://account.apple.com/) → **App-Specific Passwords** → generate one for OpenFallGuard.
   - **Yahoo (`smtp.mail.yahoo.com`, port `465`)** / **Fastmail (`smtp.fastmail.com`, port `465`)** / **Custom**: Generate an App Password in your mailbox security settings.
3. **Recipient Email(s)**: Leave blank to send to `AlertEmail`, or enter multiple comma-separated family email addresses.
4. Click **Save**, then click **Send Test Rich HTML Email** right below to verify immediately.

<img src="images/hero-alert-email.jpg" alt="Rich HTML fall alert email example on mobile" width="340" />

### Option C: Instant Chat Alert (Telegram Family Group)
Sends all 3 snapshot photos directly into a Telegram family group with a tap-to-open confirmation button, plus automatic closure notices when someone handles the alert.

1. Open Telegram, search for **`@BotFather`**, send `/newbot`, follow the prompts, and copy the **Bot Token**.
2. Create a Telegram family group and add your new bot to the group.
3. Send a message in that group (for example, `hello`).
4. Open `https://api.telegram.org/bot<YOUR_BOT_TOKEN>/getUpdates` in a browser and look for `"chat":{"id":-100...}` — that negative number (including the `-` sign) is your **Telegram Chat / Family Group ID**.
5. Paste both values into `/admin/ai` and click **Save**.
6. *(Optional)* You can also add a **Generic Webhook URL** (Discord, Slack, Feishu, WeCom, or Home Assistant) to receive JSON alert payloads.

---

## Channel 2 — Escalation (After 2 Minutes If Unacknowledged)

If nobody clicks **Confirm** or **False Positive** on the confirmation page within 2 minutes, OpenFallGuard escalates using the single method you pick below (mutually exclusive so you never pay for two escalation services at once):

<!-- SCREENSHOT: docs/images/ack-confirm-page.png -->

### Option A: Phone Call — Twilio Voice *(Recommended for Canada / North America)*
Places an automated phone call to your Primary Phone, and if still unacknowledged after another 2 minutes, calls your Backup Phone.

1. Sign up at [twilio.com](https://www.twilio.com/).
2. **Trial vs. Paid Upgrade**:
   - **Trial accounts** can only call phone numbers you manually add under **Verified Caller IDs**, play a Twilio trial preamble, and restrict custom TwiML speech (OpenFallGuard automatically falls back so your test call still rings, and the Weekly Health Digest reminds you while in Trial mode).
   - **For real family protection**, upgrade to a standard pay-as-you-go account (add ~US$20 credit; typical cost is ~US$1.15/month for a Canadian/US phone number + ~US$0.014/min only when an emergency call is placed).
3. In **Twilio Console → Phone Numbers → Buy a number**, purchase a Voice-capable Canadian or US number (for example, `+14165550100`).
4. From the **Twilio Console Dashboard**, copy:
   - **Account SID** (starts with `AC...`)
   - **Auth Token**
5. In `/admin/ai` → **Channel 2**, select **Phone Call — Twilio Voice** and enter:
   - **Primary Phone** & optional **Backup Phone** in E.164 format (include country code, e.g. `+19025551234`, no spaces or dashes)
   - **Twilio From Number** (the number you bought, E.164 format)
   - **Twilio Account SID** and **Twilio Auth Token**
6. Click **Save**, then click **Place Test Twilio Voice Call** to confirm your phone rings!

### Option B: Pushover Emergency *(Bypasses Silent / Do Not Disturb Mode)*
Great alternative to voice calls if you want **no monthly phone number rental** — Pushover requires only a small one-time app purchase per platform (iOS / Android).

> **Platform reliability note**: Pushover Emergency Priority (`priority=2`) works reliably on **iOS** (enable *Critical Alerts* in iOS Settings → Notifications → Pushover) and **Android phones with Google Play Services / FCM**. On mainland-China Android ROMs without Google Push, background app delivery is often throttled — use **Twilio Voice** instead on those phones.

1. Install the **Pushover** app on your phone and create an account at [pushover.net](https://pushover.net/).
2. On the Pushover dashboard, copy **Your User Key** (and optionally a second family member's User Key for Backup).
3. Scroll down to **Your Applications** → click **Create an Application/API Token**, name it `OpenFallGuard`, and copy the **API Token/Key** (`Pushover App Token`).
4. In `/admin/ai` → **Channel 2**, select **Pushover Emergency**, paste the App Token and User Key(s).
   - Notice the checkbox **`Also send the Pushover Normal Alert in Channel 1`** (checked by default): this also sends an instant normal-priority push with snapshot photo in Stage 1 at `$0` extra cost.
5. Click **Save**, then click **Send Test Pushover Emergency Alert** (tap **Acknowledge** in the Pushover app to stop the repeating alarm).

### Option C: Phone Call — AWS End User Messaging Voice
If you prefer keeping voice calls natively inside AWS:
1. Request a Voice-capable Long Code origination phone number in the **AWS End User Messaging** console (availability varies by region; supported in `us-east-1`, `us-west-2`, `ca-central-1`).
2. In `/admin/ai` → **Channel 2**, choose **Phone Call — AWS End User Messaging Voice** and enter your E.164 **Primary Phone**, optional **Backup Phone**, and **AWS Voice Origination Number**.

---

## Testing Checklist

After saving your settings in `/admin/ai`:
1. Click the built-in test button(s) (**Send Test Rich HTML Email**, **Send Test Pushover Emergency Alert**, or **Place Test Twilio Voice Call**).
2. Confirm you received the alert cleanly on your phone/inbox.
3. Proceed to the [**Home Box & Camera Setup Guide**](home-box-setup.md) to connect your camera!
