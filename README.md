# OpenFallGuard

**English** | [中文](README.zh-CN.md)

> **IMPORTANT DISCLAIMER**: This open-source project is an **auxiliary home safety prototype**, **NOT a medical device**. It cannot guarantee 100% detection accuracy or zero missed alerts, and must **never** replace professional medical care, human supervision, or emergency services (911).

A self-hosted, privacy-first **DIY fall alert** for an elderly family member living at home — built so you are **not woken up by daily false alarms**, costs **~US$1–2/month**, and lets you **deploy the cloud stack in the AWS web console without any command-line tools** (starting your local home box still takes a few copy-paste commands).

---

## Why OpenFallGuard?

Most camera fall detectors cry wolf: lying on the sofa, bending down, or a pet on the floor all trigger false alarms until families stop paying attention.

OpenFallGuard uses **two passes**:

1. **Home box screening (local)**: A lightweight program (~9 MB ONNX model, runs on a mini PC or Raspberry Pi) watches your home camera over LAN and only picks out moments where someone may be on the floor. Video is never streamed to the cloud.
2. **Cloud AI verification (Primary + optional Backup)**: Looks at a short **3-photo sequence** (1.5s apart) plus your room reference photos to decide if it is a real fall. Works with any **OpenAI-compatible vision API** or **Amazon Bedrock**. If not a fall, **all 3 photos are deleted immediately** and nobody is bothered.
3. **Instant alert → 2-minute escalation**:
   - **Channel 1 (Instant)**: Rich HTML Email with inline photos (your own SMTP mailbox, with automatic AWS SNS fallback), Plain-Text Email (AWS SNS), or Telegram family group (plus optional free Pushover Normal push).
   - **Bot-safe confirmation page**: Tap **Confirm** (cancels calls) or **False Positive** (cancels calls and optionally saves that snapshot to your private reference folder to help the AI recognize similar non-fall scenes).
   - **Channel 2 (If nobody responds in 2 min)**: Automated phone call (**Twilio Voice** or **AWS Voice**) *or* **Pushover Emergency** (bypasses silent mode), then alerts a backup family contact after another 2 minutes.
4. **Peace-of-mind monitoring**: Optional **offline heartbeat alerts** (if the home box loses power/internet > 60 min) and a **Weekly Health Digest** with automatic service/balance checks.

## How it works

```text
 Your camera (Tapo / Reolink, internet blocked at the router)
        |  RTSP video over home LAN only
        v
 Home box (N100 mini PC / Raspberry Pi 5 / macOS / Docker)
        |-- every 15 min (optional) --> heartbeat ping (alerts if offline > 60 min)
        |
        |  "someone may be on the floor" for 3+ seconds
        v   uploads 3 chronological photos (1.5s apart)
 AWS Cloud (serverless — pay only when something happens)
   |
   +-- Cloud AI checks the 3 photos (+ your reference photos)
   |     +-- Not a fall  -->  all 3 photos deleted immediately, no alert
   |     +-- Real fall   -->  Channel 1 instant alert (Email w/ photos, SNS, or Telegram)
   |                               |
   |         tap "Confirm" or "False Positive" within 2 min --> all escalations cancelled
   |         nobody responds                                --> Channel 2 escalation
   |                                                            (Phone call OR Pushover Emergency)
   |         still no response after +2 min                 --> backup family contact
   |
   +-- Every Sunday --> Weekly Health Digest + service/billing health check
```

*(Why require clicking a button on the confirmation page? Apple Mail, Gmail, and Outlook automatically prefetch links and images to scan them — requiring a manual button press guarantees email scanners can never silently cancel an emergency call.)*

## What you need & expected cost

| Item | Notes |
|---|---|
| An inexpensive **RTSP camera** | Tapo / Reolink work great. Enable RTSP in the camera app and block its internet access at your router. |
| An always-on **home box** | N100 mini PC, Raspberry Pi 5, or any small Linux / macOS / Docker machine at home. |
| An **AWS account** | Works in **any AWS region** (recommended: `ca-central-1` for Canadian data residency). |

**Expected monthly cost: ~US$1–2/month** (serverless, nothing idle-billed):
- **Settings & secrets storage (AWS SSM Parameter Store)**: **US$0.00/month** (KMS-encrypted).
- **Email (SMTP / AWS SNS), Telegram, Weekly Health Digest, Heartbeat**: **US$0.00–$0.01/month**.
- **AI verification**: a fraction of a cent per suspected event.
- **Optional escalation**: Pushover Emergency is a small one-time app purchase (best on iOS & Google-Push Android); Twilio / AWS Voice adds a small monthly phone number rental + per-minute call fee.
- *Tip: Set a US$5/month AWS Budget alert so there are never any surprises.*

---

## Quickstart (Point & Click Cloud Setup)

### Step 1. Deploy the cloud in your browser (zero CLI)

1. Download the single template file: **[`cloud/cloudformation.yaml`](https://raw.githubusercontent.com/superafei/open-fall-guard/main/cloud/cloudformation.yaml)** (right-click → *Save Link As...*).
2. Open **AWS Console → CloudFormation → Create stack → Upload a template file**, select `cloudformation.yaml`, and fill in **only 2 fields**:
   - **`AlertEmail`**: your email address for alerts and weekly digests.
   - **`AdminPassword`**: a strong password to protect your Settings web page.
3. Check the two acknowledgement boxes at the bottom and click **Submit**.
4. **Confirm your email right away**: check your **Inbox AND Spam/Junk folder** for *"AWS Notification - Subscription Confirmation"* and manually click **Confirm subscription** (required for AWS SNS alerts and as your automatic fallback even if you configure SMTP later).

> Want click-by-click screenshots and update instructions? See the [**CloudFormation Point-and-Click Guide**](docs/cloudformation-deploy.md).

### Step 2. Configure AI & notification channels in the Web UI

When the stack finishes (**`CREATE_COMPLETE`**), open the **Outputs** tab and click **`AdminAiConfigUrl`** (sign in with your `AdminPassword`). Changes take effect within 60 seconds — **no redeploy needed**:

1. **AI Verification Providers**: Enter your OpenAI-compatible Base URL, Model Name & API Key — or select **Amazon Bedrock** (uses your AWS IAM role automatically). Backup failover is optional.
2. **Channels**:
   - **Channel 1 (Instant)**: Keep default **AWS SNS**, switch to **Rich HTML Email (SMTP)** (built-in Gmail / 163 / QQ / iCloud / Yahoo / Fastmail presets; auto-falls back to SNS), or use **Telegram**.
   - **Channel 2 (2-Min Escalation)**: Pick **Twilio Voice**, **AWS Voice**, or **Pushover Emergency** (includes optional free Channel 1 Pushover Normal push).
   - Click the built-in **Test Email / Test Pushover / Test Twilio Call** buttons right below Save to verify everything immediately!
3. **Weekly Health Digest**: Choose your preferred summary style (`Concise`, `Warm Family`, `Detailed Metrics`, or `Off`).

### Step 3. Generate your home box upload credential (1 click)

Open the **`Step3`** link in CloudFormation **Outputs**. Your dedicated upload-only IAM account and minimal permission policy (`s3:PutObject` on `events/*` only) are **already created and attached**. Credentials are never placed into CloudFormation outputs or emails — click **Create** in the IAM page, save your credential securely, and configure it in `local/.env` in Step 4 below.

### Step 4. Start the home box

Copy `local/.env.example` to `local/.env`, fill in the 6 lines (`RTSP_URL`, `EVENTS_BUCKET` from `EventsBucketName`, `AWS_REGION`, and the credential from Step 3), then start:

- **Docker (recommended for mini PC / Raspberry Pi 5)**:
  ```bash
  cd local && cp .env.example .env
  # Edit local/.env with your 6 lines
  docker build -t openfallguard-local .
  docker run -d --restart unless-stopped --env-file .env openfallguard-local
  ```
- **Native Python (Linux / macOS / WSL)**:
  ```bash
  cd local && cp .env.example .env
  ./start.sh   # On macOS, use: caffeinate -s ./start.sh
  ```

> *No hardware camera yet?* Test immediately with any local video clip: `./start.sh --test-video sample_fall.mp4` (add `--upload` to test the full cloud alert pipeline).

### Removing the Cloud Stack

If you ever stop using OpenFallGuard, open **AWS CloudFormation**, select your stack, and click **Delete**. During stack deletion, built-in cleanup attempts to empty your private cloud storage, remove saved `/openfallguard/*` settings & secrets, and delete upload credentials on the home-box IAM account before removing the remaining resources. Once finished, verify in the CloudFormation console that the stack was deleted successfully.

---

## Guides & Customization

- [**CloudFormation Point-and-Click Deployment & Update Guide**](docs/cloudformation-deploy.md)
- [**All How-To Guides (`docs/`)**](docs/README.md)
- [**Customize Prompts, Email Templates & Local Screening Rules (`artifacts/`)**](artifacts/README.md)
- [**Improve AI Accuracy with Room Reference Photos (`artifacts/reference_images/`)**](artifacts/reference_images/README.md)

## Privacy & Known Limitations

- **Local-first**: Video never leaves your home network; only suspected 3-frame snapshots are uploaded.
- **Auto-deletion**: Non-fall snapshots are deleted immediately; confirmed event snapshots expire automatically after 24 hours. False-positive snapshots are only archived to your private reference folder when you explicitly click **False Positive**.
- **Zero PII in logs**: Camera credentials, phone numbers, API keys, webhooks, and tokens are never logged.
- **Limitations**: Requires home power & internet to reach the cloud (enable the optional heartbeat monitor for 60-minute offline alerts). Always test thoroughly in your own home before relying on it.

## Contributing & Developers

Want to run unit tests, deploy via AWS SAM CLI, tune prompts with `eval_prompt.py`, or contribute code?

- [**CONTRIBUTING.md**](CONTRIBUTING.md) — Developer setup, SAM CLI deploy, unit tests, artifact syncing, and PR guidelines.
- [**AGENTS.md**](AGENTS.md) — System architecture, coding rules, and roadmap.
- [**CHANGELOG.md**](CHANGELOG.md) — Recent updates and changes.

## License

Released under the [MIT License](LICENSE).
