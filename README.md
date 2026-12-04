# OpenFallGuard

**English** | [中文](README.zh-CN.md)

> **IMPORTANT DISCLAIMER**: This open-source project is an **auxiliary home safety prototype**, **NOT a medical device**. It cannot guarantee 100% detection accuracy or zero missed alerts, and must **never** replace professional medical care, human supervision, or emergency services (911).

A DIY fall alert for an elderly family member living at home, built so you are **not woken up by false alarms**.

## What problem does this solve?

Camera-based fall detectors often cry wolf: a person lying on the sofa, bending down, or a pet on the floor can all look like a "fall". After a few weeks of false alarms, families start ignoring them.

OpenFallGuard uses **two passes**:

1. **A small program on a home box** watches your camera and only picks out "someone might be lying on the floor". This is cheap and runs locally.
2. **Cloud AI (Primary + Optional Backup Failover)** then looks at a short **3-photo sequence** (spaced 1.5 seconds apart) alongside any normal room reference photos you provide, deciding if it is a real fall. Any **OpenAI-compatible vision API** and **Amazon Bedrock** are equal peers—you configure them in the built-in `/admin/ai` settings page (saved encrypted in AWS SSM Parameter Store at **US$0/month**). If you configure an optional backup model, any HTTP 502 or error on Primary **automatically fails over to Backup**. If not a fall, all photos are **deleted immediately** and nobody is bothered.

If it *is* a real fall, OpenFallGuard sends an instant **Channel 1 alert** using your chosen method: **Plain-Text Email (AWS SNS — zero extra setup)**, **Rich HTML Email with inline snapshot photos (your own SMTP mailbox, with automatic SNS fallback)**, or **Instant Chat Alert (Telegram family group with the 3 photos)** (plus an optional **Pushover Normal** push if you use Pushover for escalation). On the confirmation page you can tap **Confirm** or **False Positive** (which optionally saves that snapshot into your private AI prompt reference folder so similar false alarms stop happening).

If nobody responds within 2 minutes, **Channel 2 escalation** kicks in using the single escalation method you chose (mutually exclusive so you never pay twice): an **automated phone call** (**Twilio Voice** or **AWS End User Messaging Voice**) *or* **Pushover Emergency** (bypasses silent mode), and after another 2 minutes alerts your **backup family contact**.

It also includes an optional **offline heartbeat monitor** (alerts if the home box loses power/internet > 60 min) and a **weekly health digest** with multiple selectable templates plus automatic service/billing health checks (Twilio trial/balance, OpenAI balance, Pushover, Telegram) so your family knows everything is healthy every week.

## How it works

```text
 Your camera (Tapo / Reolink, outbound video/RTSP blocked at the router)
        |  video over your home network
        v
 Home box (Linux mini PC / Raspberry Pi 5 / macOS / WSL)
        |-- every 15 min (optional) --> heartbeat ping (alerts if silent > 60 min)
        |
        |  when "someone may be on the floor" for 3+ seconds
        |  (kept intentionally loose locally so the cloud AI makes the final call,
        |   balancing missed falls vs. false alarms)
        v   uploads a 3-photo burst (1.5s apart)
 AWS (serverless, you pay only when something happens)
   |
   +-- AI checks the 3 photos (+ your reference photos from artifacts/reference_images/)
   |     +-- Not a fall  -->  all 3 photos deleted immediately, no alert
   |     +-- Real fall   -->  Channel 1 instant alert (Rich HTML Email w/ photos,
   |                           Plain-Text SNS Email, or Telegram; + optional Pushover Normal)
   |                               |
   |         tap "Confirm" or "False Positive" within 2 min --> all escalations cancelled
   |           ("False Positive" saves snapshot as AI reference with your consent)
   |         nobody responds                                --> Channel 2 primary escalation
   |                                                            (Phone call OR Pushover Emergency)
   |         still no response after +2 min                 --> backup family contact escalation
   |
   +-- Every Sunday --> Weekly health digest + service/billing health check
                        (choose format in /admin/ai or customize in artifacts/)
```

Why require an explicit confirmation button click instead of "opened the email = confirmed"? Apple Mail, Gmail and Outlook **automatically open links and images** to scan them. If opening the link cancelled the call, an email robot could silently cancel a real emergency. So only an actual button press counts—and pressing it after the primary alert also cancels the backup contact call.

## What you need

| Item | Notes |
|---|---|
| A home camera with **RTSP** support | Tapo / Reolink are popular and cheap. Enable RTSP in the camera app and note the camera's local IP address. |
| An always-on **home box** | A small N100 mini PC / Raspberry Pi 5 (Linux), macOS laptop, or Docker host. |
| An **AWS account** | You will create a low-privilege IAM user (see below). |
| **Docker** or **Python 3.11+** on the home box | Docker (recommended) or `./start.sh` on Linux / macOS / WSL (uses lightweight ~9 MB ONNX Runtime — no PyTorch needed). |
| **AWS CLI** and **AWS SAM CLI** *(optional, for developers)* | Skip completely if using our [**point-and-click CloudFormation template**](docs/cloudformation-deploy.md) in your browser! |

### Install the tools on your laptop (skip if using CloudFormation Web Console)

- **AWS CLI**: <https://aws.amazon.com/cli/>
- **AWS SAM CLI**: <https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html>
  - Windows: `winget install Amazon.SAM-CLI`
  - macOS: `brew install aws-sam-cli`

Check they work: `aws --version` and `sam --version`, then run `aws configure`.

## Expected monthly cost: about US$1–2

Everything in the cloud is pay-per-use, and nothing is billed while idle:

- Normal days: almost free (most months fall inside AWS free tiers or cost a few cents).
- Each camera alert (3-photo sequence + reference photos): a fraction of a cent for the AI check.
- **AI & Channels settings/secrets storage (AWS SSM Parameter Store Standard Tier `SecureString`)**: **US$0.00/month** (encrypted at rest using AWS-managed KMS; zero Secrets Manager fee).
- **Rich HTML Email (your own SMTP mailbox) / AWS SNS / Telegram / Weekly Health Digest**: US$0.00/month.
- **Offline heartbeat monitor**: checks every 15 min (~2,880 tiny Lambda runs/month), effectively US$0.00–$0.01/month within AWS free tiers.
- **Backup contact escalation**: adds 3 Step Functions transitions only on unacknowledged falls (effectively US$0.00/month).
- **Optional voice calls (Twilio or AWS Voice)**: requires a phone number (small monthly rental + per-minute call fee).
- **Optional Pushover Emergency Priority**: small one-time app purchase (no monthly phone rental) that **bypasses silent / Do Not Disturb mode** (works best on **iOS** Critical Alerts and GMS/Google-Push Android phones; on Chinese-ROM Android phones without Google Push, keeping the app alive in the background is unreliable, so phone calls are recommended instead).

> Tip: set an AWS Budget alert (for example, US$5/month) so you are never surprised.

## Quickstart (Simplified Setup)

### Step 1. Deploy the cloud part

> **Option A — Point & Click in AWS Web Console (Recommended, zero CLI!)**:
> Download [`cloud/cloudformation.yaml`](cloud/cloudformation.yaml), upload it in AWS CloudFormation Console, fill only `AlertEmail` and `AdminPassword`, and click **Submit** — works in any AWS region and includes **1-click full cleanup** when you delete the stack. Follow the step-by-step [**CloudFormation Point-and-Click Guide**](docs/cloudformation-deploy.md) (see [`docs/`](docs/README.md) for all guides).

**Option B — Developer CLI (`sam deploy`)**: Copy the minimal config file:

```bash
cd cloud
cp samconfig.toml.example samconfig.toml
```

Open `cloud/samconfig.toml` and fill in:
- `AlertEmail`: your email for alerts and digests
- `AdminPassword`: a strong password to unlock the built-in `/admin/ai` Settings web page

Then deploy:

```bash
sam build && sam deploy
```

> Click the AWS SNS confirmation link sent to your email so default/fallback email alerts are activated.

Write down from **Outputs**:
- `AdminAiConfigUrl`: web page to manage AI providers, alert channels, escalation, test buttons, and weekly digest in AWS SSM
- `EventsBucketName`
- `HomeDevicePutOnlyPolicyArn`
- `HeartbeatApiBaseUrl` (optional, only if you enabled `HeartbeatApiKey`)

### Step 2. Configure AI, Channels & Weekly Digest in the Web UI (US$0/month SSM storage)

Open **`AdminAiConfigUrl`** in your browser and sign in once with `AdminPassword`. All settings and secrets save encrypted in **AWS SSM Parameter Store Standard `SecureString` (US$0.00/month)** and take effect automatically within 60 seconds with **no redeploy needed**:

1. **1. AI Verification Providers**:
   - **OpenAI-Compatible API** (`openai`): enter your provider's **Base URL** (calls `<Base URL>/chat/completions` with vision input), **Model Name**, and **API Secret Key** (no hardcoded model lists or default URLs).
   - **Amazon Bedrock** (`bedrock`): authenticates via your AWS IAM Role (Base URL and API key fields are hidden automatically). Type your Bedrock **Model Name** directly; note that some AWS accounts/models require enabling model access or submitting an AWS Support ticket in the Bedrock console before first use.
   - **Backup AI Provider** is optional (`Disabled` by default).
2. **2. Channels** (with built-in **one-click live test buttons** right below the Save button):
   - **Channel 1 — Initial Alert (Instant)**:
     - **Plain-Text Email (AWS SNS — Default)**: works out of the box with `AlertEmail`.
     - **Rich HTML Email (with snapshot photos — SMTP Server)**: pick your email provider from built-in ISP presets (**Gmail**, **163.com**, **QQ Mail**, **iCloud**, **Yahoo**, **Fastmail**, or **Custom**), select port **`465`** or **`587`**, enter your SMTP username and App Password / Auth Code, and optionally add extra recipients (leave blank to reuse `AlertEmail`). Snapshot photos are embedded inline inside the email, and if SMTP ever fails it automatically falls back to AWS SNS.
     - **Instant Chat Alert (Telegram)**: enter your Telegram Bot Token and Chat ID for instant family-group alerts with photos and closure notices.
   - **Channel 2 — Escalation (After 2 Minutes If Unacknowledged)** *(mutually exclusive — choose one)*:
     - **Disabled (No Escalation)**
     - **Phone Call — Twilio Voice** (recommended for Canada / North America — enter E.164 numbers like `+14165550199`, Twilio From Number, Account SID `AC...`, and Auth Token; includes automatic Trial account fallback handling)
     - **Phone Call — AWS End User Messaging Voice**
     - **Pushover Emergency (Bypasses Silent Mode)**: includes an auto-checked **`Also send the Pushover Normal Alert in Channel 1`** option so you also get an instant normal-priority push with snapshot in Stage 1 at `$0` extra cost.
   - **One-Click Live Test Buttons**: directly below Section 2, click **Send Test Rich HTML Email**, **Send Test Pushover Emergency Alert**, or **Place Test Twilio Voice Call** to verify your saved configuration immediately.
3. **3. Weekly Health Digest**:
   - Pick your preferred weekly digest format (`Concise Summary`, `Warm Family Check-in`, `Detailed Metrics & System Report`, or `Disabled (Off)`) from a standalone dropdown that saves independently without overwriting your Channel 1/2 settings.
   - All secrets and phone numbers are encrypted in SSM, never displayed back in the browser, and leaving password fields blank keeps your existing saved secrets.

<details>
<summary>All cloud parameters (Primary/Backup AI, Escalation, Pushover, Twilio, Webhook, Heartbeat)</summary>

| Group | Parameter | Notes |
|---|---|---|
| Core | `AlertEmail` | **Required.** Default email for alerts, offline notices, weekly digest (also reused as default SMTP recipient). |
| Core | `TelegramBotToken`, `TelegramChatId` | Instant family-group alerts with 3 photos + closure notices (can also be managed in `/admin/ai`). |
| Core | `WebhookUrl` | Generic JSON webhook (Discord / Slack / Feishu / WeCom / Home Assistant). |
| Core | `WeeklyDigestTemplate` | `concise` (default), `warm_family`, `detailed_metrics`, `off`, or custom filename in `artifacts/templates/weekly_digest/` (can also be managed in `/admin/ai`). |
| AI | `AdminPassword` | Enables the `/admin/ai` web page to manage AI, Channels, and Digest settings live (leave blank to disable UI). |
| AI | `PrimaryAiProvider`, `PrimaryAiModelId`, `PrimaryAiBaseUrl`, `PrimaryAiApiKeyParam` | Optional parameter fallback if not using `/admin/ai` UI (`openai` or `bedrock`). |
| AI | `BackupAiProvider`, `BackupAiModelId`, `BackupAiBaseUrl`, `BackupAiApiKeyParam` | **Optional** backup AI (`none`, `openai`, or `bedrock`; configured via `/admin/ai` UI or parameters) used automatically on HTTP 502 or any primary error. |
| AI | `MinConfidence` | Minimum AI confidence score (default `0.75`). |
| Escalation | `EscalationWaitSeconds`, `BackupEscalationWaitSeconds` | Primary & backup wait timers (default `120`s each). |
| Escalation | `VoiceProvider` | `none`, `aws`, or `twilio` (recommended to manage live via `/admin/ai`). |
| Escalation | `EmergencyPhoneNumber`, `BackupEmergencyPhoneNumber` | E.164 numbers, e.g. `+19025551234`. |
| Escalation | `VoiceOriginationNumber` | AWS Voice origination number (`VoiceProvider=aws`). |
| Escalation | `TwilioAccountSid`, `TwilioAuthToken`, `TwilioFromNumber` | Twilio credentials (`VoiceProvider=twilio`). |
| Escalation | `PushoverAppToken`, `PushoverUserKey`, `PushoverBackupUserKey` | Silent-mode-bypassing Emergency Priority alerts. |
| Monitoring | `HeartbeatApiKey`, `HeartbeatTimeoutMinutes` | Set any 24+ char random string to enable offline alerts (default `60` min). |

</details>

### Step 3. Give the home box an upload-only key

In the AWS console:
1. IAM → Users → create a user, e.g. `openfallguard-home`.
2. Attach the policy whose ARN is `HomeDevicePutOnlyPolicyArn` (upload-only on `events/*`).
3. Create an access key for that user.

### Step 4. Start the home box (Linux / macOS / Docker)

First copy `local/.env.example` to `local/.env` and fill in the 6 required lines (`local/app.py` automatically loads `.env` from the same folder). On first run it automatically downloads the tiny **`yolov10n.onnx`** model (~9 MB, pure CPU ONNX Runtime — no PyTorch needed):

#### Option A: Docker (recommended for Linux mini PCs / Raspberry Pi 5; also works via Docker Desktop)

```bash
cd local
cp .env.example .env
# Edit local/.env and fill in the 6 required lines
docker build -t openfallguard-local .
docker run -d --restart unless-stopped --env-file .env openfallguard-local
```

#### Option B: One-click native Python (Linux / macOS / WSL)

```bash
cd local
cp .env.example .env
# Edit local/.env and fill in the 6 required lines
./start.sh
```
> On macOS, run `caffeinate -s ./start.sh` to keep the Mac awake while monitoring.

> **Testing without a hardware RTSP camera (super easy on Linux / WSL)**:
> - **No camera at all (local video / photo)**: run `./start.sh --test-video sample_fall.mp4` (or `./start.sh --test-image test.jpg`) to test ONNX detection, dwell-time trigger, and 3-frame burst locally; add `--upload` to trigger the full cloud pipeline. You can also set `RTSP_URL=/path/to/sample_fall.mp4` to loop a video clip as a simulated camera.
> - **Using a Windows laptop webcam from Linux / WSL**: run lightweight [MediaMTX](https://github.com/bluenviron/mediamtx) (`mediamtx.exe`) + `ffmpeg` on Windows to publish the webcam as a local RTSP stream (`rtsp://<windows-host-ip>:8554/cam`), or turn any spare phone into a temporary RTSP camera app on the same Wi-Fi — testing the exact same RTSP path as Tapo / Reolink!

### Step 5. Customize templates & AI reference photos (`artifacts/`)

All user-editable templates and AI reference images live in one folder — [`artifacts/`](artifacts/README.md):

- `artifacts/rules/local_screening.json`: tune local home box thresholds (`conf_threshold`, `aspect_ratio_threshold`, `dwell_seconds`, `dwell_grace_seconds`, and per-room overrides).
- `artifacts/templates/prompts/verify_system.txt`: edit the cloud AI verification system prompt (live-reloaded from S3 without redeploying).
- `artifacts/templates/alerts/`: edit plain-text alert, voice script, offline, and recovery wording.
- `artifacts/templates/emails/`: edit rich HTML email templates (`fall_alert.html`, `escalation_fallback.html`, `offline_alert.html`, `recovery_alert.html`, `weekly_digest.html`) used by SMTP.
- `artifacts/templates/weekly_digest/`: pick between `concise.txt`, `warm_family.txt`, `detailed_metrics.txt`, or add your own `.txt` template.
- `artifacts/reference_images/`: drop normal room photos into `shared/` or `<device_id>/` (e.g., `living-room-01/sofa.jpg`). Cloud AI automatically includes them on every check! See [`artifacts/reference_images/README.md`](artifacts/reference_images/README.md).
- When you tap **False Positive** on the confirmation page, you explicitly authorize archiving that snapshot into `artifacts/reference_images/false-positives/<device_id>/` so future AI prompts learn to ignore similar non-fall scenes.

Sync changes to the cloud in one command (**takes effect immediately, no redeploy needed**):

- **macOS / Linux**:
  ```bash
  ./scripts/sync_artifacts.sh <EventsBucketName>
  ```
- **Windows (PowerShell)**:
  ```powershell
  aws s3 sync artifacts s3://<EventsBucketName>/artifacts --region ca-central-1 --exclude "*README*.md"
  ```

### Step 6. Test it

1. Use the **one-click test buttons** in `/admin/ai` (Rich HTML Email / Pushover Emergency / Twilio Voice) to verify your alert channels right away.
2. Then test the full end-to-end AI pipeline by uploading a sample snapshot:
   ```bash
   aws s3 cp test.jpg s3://<EventsBucketName>/events/living-room-01/test.jpg
   ```
   Within a few seconds you should receive your Channel 1 alert (or see the photo deleted if judged not a fall). Open the confirmation page to test **Confirm** and **False Positive**.

## Privacy

- Snapshots are only captured and uploaded when the local YOLO model flags a possible fall — video is never streamed to the cloud.
- Photos judged not to be a fall are **deleted right away** (all frames in the burst); event snapshots auto-delete after 24 hours.
- Confirmed false-positive photos are **only** saved to your private `artifacts/reference_images/false-positives/` folder when you explicitly click **False Positive** on the confirmation page (and you can delete them anytime).
- Region defaults to `ca-central-1` (Montreal) for Canadian data residency.
- Logs never contain photos, camera passwords, phone numbers, API keys, webhook URLs, or tokens.

## Known limitations

- If the home internet or power goes out, fall photos cannot reach the cloud (the optional offline heartbeat monitor alerts you after 60 minutes of silence).
- This has not replaced real-world testing: try it in your own home before relying on it.

## For developers and AI agents

```bash
python3 -m unittest discover -s tests -v
```

- Batch-evaluate changes to `artifacts/templates/prompts/verify_system.txt` against local test images with `scripts/eval_prompt.py`.
- See [AGENTS.md](AGENTS.md) for the architecture, roadmap, and coding rules, and [CHANGELOG.md](CHANGELOG.md) for recent changes.

## License

Released under the [MIT License](LICENSE).
