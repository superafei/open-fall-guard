# Contributing to OpenFallGuard

Thank you for your interest in improving **OpenFallGuard**!

> **Non-negotiable product guardrails**: Keep deployment simple for non-expert families, keep idle/monthly cloud cost around **US$1–2/month** (serverless, pay-per-request), never log PII/secrets/images, and preserve the non-medical disclaimer on all user-facing docs, emails, and pages. See [`AGENTS.md`](AGENTS.md) for the complete architecture and coding rules.

---

## 1. Local Setup & Running Unit Tests

All cloud and local unit tests run with Python's standard library (zero AWS credentials or extra dependencies required):

```bash
git clone https://github.com/superafei/open-fall-guard.git
cd open-fall-guard
python3 -m unittest discover -s tests -v
```

### Keeping templates & artifacts in sync
Unit tests enforce two important invariants:
1. **`artifacts/templates/` ↔ Lambda built-in defaults**: If you edit any prompt, alert, email, or weekly digest template, keep the matching built-in fallback constant in `cloud/src/*/app.py` 1:1 in sync.
2. **`cloud/template.yaml` ↔ `cloud/cloudformation.yaml`**: `cloud/cloudformation.yaml` is **auto-generated** from `cloud/template.yaml` via `scripts/build_cloudformation.py`. Never edit `cloud/cloudformation.yaml` by hand — always regenerate and verify:
   ```bash
   python3 scripts/build_cloudformation.py
   python3 scripts/build_cloudformation.py --check
   aws cloudformation validate-template --template-body file://cloud/cloudformation.yaml
   ```

---

## 2. Developer Cloud Deployment (`sam deploy`)

If you are iterating on Lambda functions or infrastructure using AWS SAM CLI instead of the point-and-click CloudFormation template:

### Prerequisites
- **AWS CLI**: <https://aws.amazon.com/cli/> (`aws configure`)
- **AWS SAM CLI**: <https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html>
  - Windows: `winget install Amazon.SAM-CLI`
  - macOS: `brew install aws-sam-cli`

### Deploy
```bash
cd cloud
cp samconfig.toml.example samconfig.toml
# Fill in AlertEmail and AdminPassword (plus any optional parameters below)
sam build && sam deploy
```

<details>
<summary>All SAM / CloudFormation parameters (AI, Escalation, Pushover, Twilio, Webhook, Heartbeat)</summary>

| Group | Parameter | Notes |
|---|---|---|
| Core | `AlertEmail` | **Required.** Default email for alerts, offline notices, weekly digest (also reused as default SMTP recipient). |
| Core | `TelegramBotToken`, `TelegramChatId` | Instant family-group alerts with 3 photos + closure notices (can also be managed live in `/admin/ai`). |
| Core | `WebhookUrl` | Generic JSON webhook (Discord / Slack / Feishu / WeCom / Home Assistant). |
| Core | `WeeklyDigestTemplate` | `concise` (default), `warm_family`, `detailed_metrics`, `off`, or custom filename in `artifacts/templates/weekly_digest/`. |
| AI | `AdminPassword` | Enables the `/admin/ai` web UI to manage AI, Channels, and Digest settings live (leave blank to disable UI). |
| AI | `PrimaryAiProvider`, `PrimaryAiModelId`, `PrimaryAiBaseUrl`, `PrimaryAiApiKeyParam` | Optional parameter fallback if not configuring via `/admin/ai` (`openai` or `bedrock`). |
| AI | `BackupAiProvider`, `BackupAiModelId`, `BackupAiBaseUrl`, `BackupAiApiKeyParam` | **Optional** backup AI (`none`, `openai`, or `bedrock`) used automatically on HTTP 502 or any primary error. |
| AI | `MinConfidence` | Minimum AI confidence score (default `0.75`). |
| Escalation | `EscalationWaitSeconds`, `BackupEscalationWaitSeconds` | Primary & backup wait timers (default `120`s each). |
| Escalation | `VoiceProvider` | `none`, `aws`, or `twilio` (recommended to manage live via `/admin/ai`). |
| Escalation | `EmergencyPhoneNumber`, `BackupEmergencyPhoneNumber` | E.164 numbers, e.g. `+19025551234`. |
| Escalation | `VoiceOriginationNumber` | AWS Voice origination number (`VoiceProvider=aws`). |
| Escalation | `TwilioAccountSid`, `TwilioAuthToken`, `TwilioFromNumber` | Twilio credentials (`VoiceProvider=twilio`). |
| Escalation | `PushoverAppToken`, `PushoverUserKey`, `PushoverBackupUserKey` | Silent-mode-bypassing Emergency Priority alerts. |
| Monitoring | `HeartbeatApiKey`, `HeartbeatTimeoutMinutes` | Set any 24+ char random string to enable offline alerts (default `60` min). |

</details>

### Syncing `artifacts/` to S3 without redeploying
Changes under `artifacts/templates/` and `artifacts/reference_images/` take effect immediately once synced:

- **macOS / Linux**:
  ```bash
  ./scripts/sync_artifacts.sh <EventsBucketName>
  ```
- **Windows (PowerShell)**:
  ```powershell
  aws s3 sync artifacts s3://<EventsBucketName>/artifacts --region ca-central-1 --exclude "*README*.md"
  ```

### End-to-end cloud smoke test
```bash
aws s3 cp test.jpg s3://<EventsBucketName>/events/living-room-01/test.jpg
```
Within a few seconds, check for your Channel 1 alert (or verify the photo was deleted immediately if judged not a fall).

---

## 3. Developing & Testing the Edge Watchers (`edge/python/` & `edge/android/`)

You do not need a hardware RTSP camera to develop or test edge screening:

- **Offline video / photo test (`edge/python/`)**:
  ```bash
  cd edge/python
  ./start.sh --test-video sample_fall.mp4
  ./start.sh --test-image test.jpg
  ```
- **Android edge unit tests & Debug APK (`edge/android/`)**:
  ```bash
  gradle -p edge/android :app:testDebugUnitTest :app:assembleDebug
  ```
  Add `--upload` to upload the 3-frame burst to S3 and trigger the full cloud pipeline, or `--save-dir /tmp/debug` to inspect annotated bounding boxes. You can also point `RTSP_URL=/path/to/sample_fall.mp4` to loop a video clip as a simulated camera.
- **Using a Windows laptop webcam from Linux / WSL**: Run lightweight [MediaMTX](https://github.com/bluenviron/mediamtx) (`mediamtx.exe`) + `ffmpeg` on Windows to publish the webcam as a local RTSP stream (`rtsp://<windows-host-ip>:8554/cam`), or turn a spare phone into an RTSP camera on the same Wi-Fi.
- **Tuning local screening rules**: Edit `artifacts/rules/local_screening.json` (`conf_threshold`, `aspect_ratio_threshold`, `dwell_seconds`, `dwell_grace_seconds`, and per-device overrides).

---

## 4. Offline Vision Prompt Evaluation

Before modifying `artifacts/templates/prompts/verify_system.txt`, batch-evaluate prompt recall, false-positive rate, and flip rate against a local labeled dataset:

```bash
python3 scripts/eval_prompt.py --help
```

---

## 5. Branching, Coding Standards & Pull Requests

1. **Branching & PR workflow (GitHub Flow)**:
   - Keep `main` always green and releasable — do not push changes directly to `main`.
   - Create a short-lived branch off `main` using `<type>/<short-topic>` (e.g., `feat/roi-ignore-zone`, `fix/rtsp-reconnect`, `docs/channels-guide`, `chore/update-deps`).
   - Open a Pull Request into `main` and ensure all CI checks (`Unit Tests & CloudFormation Checks` and `Local Home-Box Docker Build & Trivy Scan`) pass; merge via **Squash and merge** and delete the branch.
2. **Injectable clients for unit testing**: Lambdas accept injectable `clients=` tuples (and `http_post=` / `http_request=` / `smtp_send=` where outbound I/O is used) so tests stay fast and offline with `MagicMock`. Add unit tests for every behavior change.
3. **Least-privilege IAM & zero secret logging**: Never log images, camera credentials, tokens, API keys, webhook URLs, or phone numbers. Keep the home box policy strictly limited to `s3:PutObject` on `events/*`.
4. **Commit messages (Conventional Commits)**:
   - Format: `<type>(<scope>): <short imperative summary>` (≤ 72 chars), where type is `feat`, `fix`, `docs`, `refactor`, `test`, or `chore`.
   - Include a concise 1–2 sentence body explaining *why* and *what* changed (do not list file names).
5. **Changelog**: Update `CHANGELOG.md` under `## [Unreleased]` for any user-facing change, and note any collaborator action required (e.g., redeploy or artifact sync).
6. **Bilingual docs**: Keep `README.md` / `README.zh-CN.md` and `docs/*.md` / `docs/*.zh-CN.md` in sync.

For full architectural context and roadmap items, see [`AGENTS.md`](AGENTS.md).
