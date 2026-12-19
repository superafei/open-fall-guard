# AGENTS.md — OpenFallGuard

> Canonical guide for AI coding agents (Antigravity, Codex, Claude Code, Cursor, etc.).
> This is the single source of truth for project context; there is no separate `GEMINI.md`. If you change architecture decisions, update this file.

## 0. Who This Project Is For (Product Positioning)
- Target users: **IT-savvy but non-expert families** — comfortable following a README, running Docker and `sam deploy`, but not cloud/ML/IoT engineers.
- They already have (or can buy following this guide) an inexpensive home camera (Tapo / Reolink with RTSP) and a small always-on box (Raspberry Pi 5 / N100 mini PC).
- Core value: use cloud AI (Amazon Bedrock) as a **second-pass filter** so the family is **not bothered by daily false positives**, while real falls trigger instant family-group alerts and escalate to a phone call / Pushover Emergency.
- Non-negotiables for every change:
  1. **Quick, simple deployment** — copy `cloud/samconfig.toml.example` (only `AlertEmail` required) + `sam build && sam deploy` + one Docker container (`edge/python/.env.example`) or spare Android phone (`edge/android/`); no Kubernetes, no extra paid SaaS needed by default.
  2. **Predictable cost ~US$1–2/month** — serverless, pay-per-request, nothing idle-billed; call out any change that adds recurring cost.
  3. **Plain-language docs** — explain the why clearly; use **Edge** (`edge/python/` and `edge/android/`) consistently across the repo structure and docs.
  4. Privacy first, non-medical disclaimer always kept.

## 1. Project Goal
Open-source, self-hosted, privacy-first **home senior fall-detection & escalating alert system** designed for DIY families (Canada / North America friendly, zero vendor lock-in, <$1–$2 USD/month cloud cost).

## 2. Locked-In Architectural Decisions
- **Stage 1 — Edge Screening & Heartbeat (`edge/python/` & `edge/android/`)**:
  - Runs on a local Raspberry Pi 5 / N100 mini PC inside the home LAN.
  - Pulls standard **RTSP** streams from any inexpensive plugged-in night-vision camera (e.g., Tapo / Reolink, camera internet blocked at router).
  - Runs lightweight ONNX Runtime (`yolov10n.onnx`, ~9 MB, auto-downloaded on first run) initial screening with `DwellTracker` jitter grace (`conf=0.30`, `grace=1.0s`), externalized per-device thresholds (`artifacts/rules/local_screening.json`), RTSP TCP→UDP auto-negotiation, cooldown throttling, and a tiny rolling JPEG buffer.
  - **Multi-frame burst upload**: uploads 3 chronological frames spaced ~1.5s apart (`BURST_FRAMES=3`, `BURST_INTERVAL_SECONDS=1.5`) so Bedrock sees temporal motion (catching slow/slumping falls). Earlier frames use `.jpeg` (`events/{device_id}/{ts}_1.jpeg`, `_2.jpeg`) and the final frame uploads last as `.jpg` (`events/{device_id}/{ts}_3.jpg`) with `burst-keys` metadata so S3's `.jpg` trigger fires `VerifyFunction` **exactly once** after all frames exist (while keeping single-file `.jpg` uploads 100% backward compatible).
  - Uses minimal-privilege IAM (`s3:PutObject` ONLY on `events/*`, zero PII on device).
  - Optional **heartbeat pinger**: sends `POST /heartbeat/{device_id}` with `X-Heartbeat-Key` every 15 minutes (`HEARTBEAT_INTERVAL_SECONDS=900`).
- **Stage 2 — Cloud Verification & Instant Alerts (`cloud/src/verify/app.py`)**:
  - Triggered by S3 `ObjectCreated` on `events/*.jpg` (S3 bucket has 24-hour Lifecycle Expiration on `events/`).
  - **Equal-peer AI Provider Layer + Optional Backup Failover**: supports `openai` (any standard OpenAI Chat Completions multimodal endpoint) and `bedrock` (Amazon Bedrock Converse — safely skipping `reasoningContent` blocks) as symmetric peers via `/admin/ai` Web UI (stored in SSM `/openfallguard/ai-config`) or `PrimaryAi*`/`BackupAi*` parameters (`BackupAiProvider` defaults to `none` and is optional). Neither hardcoded model lists nor default URLs are shown in the UI — users enter their own Base URL, Model ID, and API Secret Key. When Backup is configured, HTTP 502, Bedrock `ValidationException`/allowlisting, timeout, malformed JSON, or any other exception from primary automatically fails over to backup reusing already-loaded S3 bytes.
  - **Lowest-cost secure key & runtime config storage (`cloud/src/config/app.py`)**: `ConfigFunction` serves a password-protected `/admin/ai` page (HMAC-signed `HttpOnly; Secure` session cookie, fail-closed when `AdminPassword` is blank) with two sections: (1) AI Provider Settings (`/openfallguard/ai-config` + `SecureString` API keys), and (2) Escalation & Notification Settings (`/openfallguard/escalation-config` + `/openfallguard/escalation-secrets`, both **AWS SSM Parameter Store Standard Tier `SecureString`**, `$0.00/month`, KMS-encrypted, secrets never echoed back). All operational Lambdas (`VerifyFunction`, `AckFunction`, `EscalateFunction`, `HeartbeatFunction`) dynamically read SSM config/secrets with a 60s TTL cache and env var fallback so AI models, wait timers, E.164 phone numbers, Twilio/AWS Voice, Pushover, Telegram, Webhook, and Weekly Digest templates take effect live without redeploying.
  - Automatically discovers up to `MAX_REFERENCE_IMAGES` (default `4`) reference photos from S3 `artifacts/reference_images/` (prioritizing `false-positives/{device_id}/`, then `{device_id}/`, then `shared/`, plus legacy `DevicesTable.reference_image_keys`) and includes them in every AI verification call with explicit labels distinguishing normal baselines vs. user-confirmed false positives.
  - Loads system prompt from S3 `artifacts/templates/prompts/verify_system.txt` and alert message templates from S3 `artifacts/templates/alerts/fall_alert.txt` (falling back to built-in defaults).
  - Atomically increments weekly counters (`weekly_screened`, `weekly_false_positives`, `weekly_confirmed_falls`) on `DevicesTable`.
  - **False Positive**: Immediately deletes ALL frames in the burst (`s3:DeleteObject`), sends no alert.
  - **Confirmed Fall**: Writes a `PENDING` event record (`s3_key`, `s3_keys`, `ai_provider`, `ai_model`, `ai_slot`, random `ack_token`, + 24h TTL) to `EventsTable`, sends instant **Telegram** photo/media-group alert (with Inline Keyboard button to `ack_url`) + optional **generic Webhook** JSON + **SNS Email**, and starts **AWS Step Functions (`EscalationStateMachine`)**.
- **Stage 3 — Bot-Safe Human Confirmation & False-Positive Feedback (`cloud/src/ack/app.py`)**:
  - **Why not track email image loads or link `GET` clicks?** Apple Mail Privacy Protection, Gmail image proxy, and Outlook Safe Links automatically prefetch images and `GET` links—which would falsely cancel emergency calls!
  - `GET /events/{event_id}?token=...` renders a mobile-friendly HTML page showing 15-min Presigned snapshots for all burst frames (plus the non-medical disclaimer) and two explicit POST choices:
    1. **已确认 / Confirm** (`action=confirm`): marks `ACKED` (`ack_resolution=CONFIRMED`), cancels pending primary/backup calls.
    2. **误报 / False Positive** (`action=false_positive`, with explicit consent notice explaining the snapshot will be placed into future AI prompts): marks `ACKED` (`ack_resolution=FALSE_POSITIVE`), archives the snapshot to `artifacts/reference_images/false-positives/{device_id}/{ts}_{event_id}.jpg` (least-privilege `s3:PutObject` scoped only to that prefix), and cancels pending calls.
  - Sends a closure notice back to Telegram family group / Webhook so everyone knows the alert has been handled.
- **Stage 4 — Two-Stage Timed Escalation (`cloud/src/escalate/app.py` + Step Functions)**:
  - `EscalationStateMachine` waits `EscalationWaitSeconds` (default `120s`, zero Lambda idle cost), then invokes `EscalateFunction` (`stage="primary"`).
  - Loads voice/fallback templates from `artifacts/templates/alerts/` (with built-in fallbacks).
  - Supports **AWS End User Messaging Voice** (`VoiceProvider=aws`), **Twilio Voice** (`VoiceProvider=twilio`), **Pushover Emergency Priority** (`priority=2`), and SNS fallback.
  - **Second-contact escalation**: if a backup contact (`BackupEmergencyPhoneNumber` or `PushoverBackupUserKey`) is configured, waits another `BackupEscalationWaitSeconds` (default `120s`) and invokes `EscalateFunction` (`stage="backup"`).
- **Stage 5 — Offline Heartbeat Monitor & Weekly Health Digest (`cloud/src/heartbeat/app.py`)**:
  - `POST /heartbeat/{device_id}` validates `X-Heartbeat-Key` (timing-safe `hmac.compare_digest`, fail-closed when unset), updates `last_heartbeat_at` + `weekly_heartbeats`, and sends recovery alerts (SNS + Telegram + Webhook) if previously offline.
  - EventBridge `rate(15 minutes)` scans `DevicesTable` for enrolled devices silent > `HeartbeatTimeoutMinutes` (default `60` min) and sends a one-time offline alert.
  - EventBridge `cron(0 16 ? * SUN *)` (`{"mode":"weekly_digest"}`) renders the user-selected template (`WeeklyDigestTemplate`: `concise`, `warm_family`, `detailed_metrics`, `off`, or any custom template uploaded to `artifacts/templates/weekly_digest/<name>.txt`), publishes to SNS + Telegram + Webhook, and resets weekly counters.
- **User-Managed `artifacts/` Directory**:
  - Holds editable alert templates (`artifacts/templates/alerts/`), selectable weekly digest templates (`artifacts/templates/weekly_digest/`), and user-uploaded AI reference photos (`artifacts/reference_images/`).
  - Synced to `s3://<EventsBucketName>/artifacts/` via `scripts/sync_artifacts.sh` (live overrides without redeploying SAM; built-in defaults guarantee zero-setup out-of-the-box operation).
- **Privacy & Legal Guardrails**:
  - Default AWS region: `ca-central-1` (Montreal, Canada) for Canadian data residency.
  - Zero PII, camera passwords, phone numbers, webhook URLs, API keys, or tokens in logs.
  - Strict non-medical disclaimer: auxiliary home safety prototype only, never a replacement for professional care or 911.

## 3. Repository Layout
```text
open-fall-guard/
├── artifacts/                      # User-editable rules, templates & AI reference photos (templates/refs synced to S3 artifacts/)
│   ├── README.md
│   ├── rules/
│   │   └── local_screening.json    # Local home box screening thresholds (defaults + per-device overrides)
│   ├── templates/
│   │   ├── prompts/                # verify_system.txt (live-overridable AI system prompt)
│   │   ├── alerts/                 # fall_alert, escalation_voice, escalation_fallback, offline_alert, recovery_alert
│   │   └── weekly_digest/          # concise.txt, warm_family.txt, detailed_metrics.txt
│   └── reference_images/           # shared/, <device_id>/, false-positives/<device_id>/
├── docs/                           # Practical bilingual How-To guides
│   ├── README.md
│   └── cloudformation-deploy.md    # Point-and-click zero-CLI CloudFormation deploy & 1-click uninstall guide
├── scripts/
│   ├── build_cloudformation.py     # Generates single-file cloud/cloudformation.yaml from cloud/template.yaml
│   ├── sync_artifacts.sh           # One-command sync of artifacts/ to S3
│   └── eval_prompt.py              # Offline vision prompt batch evaluation script
├── edge/                           # On-premises Edge screening clients (same S3 burst + heartbeat wire contract)
│   ├── python/                     # Linux / macOS / WSL / Docker edge watcher (ONNX YOLOv10n, RTSP, 3-frame burst, heartbeat)
│   │   ├── app.py                  # Auto-loads .env, RTSP/video + ONNX YOLOv10n screening, 3-frame burst upload, heartbeat pinger
│   │   ├── start.sh                # One-click Linux/macOS launcher (.venv + deps + app.py)
│   │   ├── .env.example
│   │   ├── Dockerfile
│   │   └── requirements.txt
│   └── android/                    # Spare Android phone edge app (Kotlin + Compose, Media3 RTSP, ONNX Runtime, S3 SigV4)
│       ├── app/src/main/java/com/openfallguard/edge/   # core/, cloud/, vision/, storage/, service/, ui/
│       ├── app/src/test/java/com/openfallguard/edge/   # Offline JVM unit tests (DwellTracker, Burst, YOLO, SigV4, Heartbeat)
│       └── README.md
├── cloud/                          # AWS SAM & single-file CloudFormation stack (ca-central-1 by default)
│   ├── template.yaml               # Canonical SAM template
│   ├── cloudformation.yaml         # Auto-generated single-file point-and-click CloudFormation template (with 1-click full cleanup)
│   ├── samconfig.toml.example      # Zero-wizard minimal deploy template
│   └── src/
│       ├── verify/app.py           # VerifyFunction: S3 trigger → refs + burst AI (primary/backup) → Telegram/Webhook/SNS
│       ├── ack/app.py              # AckFunction: GET multi-frame page / POST Confirm or False Positive
│       ├── config/app.py           # ConfigFunction: Protected /admin/ai Web UI saving AI, phone/escalation & notification config to SSM SecureString
│       ├── escalate/app.py         # EscalateFunction: primary & backup calls (AWS/Twilio) / Pushover / SNS
│       └── heartbeat/app.py        # HeartbeatFunction: POST ping, 15-min offline check, weekly health digest
├── tests/
│   ├── cloud/test_pipeline.py
│   ├── cloud/test_eval_prompt.py
│   └── edge/test_watcher.py
├── README.md                       # English (keep in sync with README.zh-CN.md)
├── README.zh-CN.md                 # 中文
├── CHANGELOG.md                    # Pre-release & release change log ([Unreleased] section)
└── AGENTS.md
```

## 4. Naming Conventions
- Every entry file is `app.py`; Lambda handler is `app.lambda_handler`.
- Lambda dirs use short verbs (`verify`, `ack`, `escalate`, `heartbeat`); SAM logical ID = PascalCase dir name + `Function`.
- The on-premises part is grouped under **`edge/`** (`edge/python/` for Docker/Linux/macOS/WSL, `edge/android/` for spare Android phones; IAM policy `HomeDevicePutOnlyPolicy`).
- Tests mirror the source tree: `tests/cloud/`, `tests/edge/`.
- A new Lambda goes in `cloud/src/<verb>/app.py`.

## 5. Common Commands
- Deploy cloud (simplified): `cd cloud && cp samconfig.toml.example samconfig.toml` (fill `AlertEmail`) → `sam build && sam deploy`
- Sync templates & AI reference photos: `./scripts/sync_artifacts.sh <EventsBucketName>`
- Run Python edge watcher: `cd edge/python && cp .env.example .env` → `docker build -t openfallguard-edge . && docker run -d --restart unless-stopped --env-file .env openfallguard-edge`
- Unit tests (from repo root): `python3 -m unittest discover -s tests -v`
- Android edge unit tests & debug APK: `gradle -p edge/android :app:testDebugUnitTest :app:assembleDebug`

## 6. Coding Rules for Agents
- Lambdas take injectable `clients=` tuples (and optional `http_post=` / `http_request=` where outbound HTTP is used) so tests mock AWS and HTTP with `MagicMock`; keep that pattern and add a test for every behavior change.
- Keep `artifacts/templates/` files and Lambda built-in fallback templates 1:1 in sync (enforced by `test_artifact_templates_stay_in_sync_with_builtin_defaults`).
- Never log PII, images, camera credentials, tokens, webhook URLs, API keys, or phone numbers.
- IAM stays least-privilege; the home box may only `s3:PutObject` on `events/*`.
- Ack flow: GET must never change state; only POST with a valid token flips `PENDING` / `ESCALATED_PRIMARY` → `ACKED`.
- Prefer pay-per-request AWS services and Python stdlib HTTP over extra dependencies; state the monthly cost impact in the PR/summary for any new resource.
- Keep the non-medical disclaimer in README, alerts, weekly digests, and any user-facing page.

## 7. Git Branching, Commit & Changelog Rules
- **Branching & PR Workflow (GitHub Flow)**:
  - Keep `main` permanently green and releasable. **Do not commit directly to `main`** unless the user explicitly asks to.
  - Before making changes, create a short-lived branch off `main` named `<type>/<short-topic>` (e.g., `feat/roi-ignore-zone`, `fix/ci-trivy-tag`, `docs/setup-screenshots`, `chore/bump-deps`).
  - Push the branch, open a Pull Request into `main`, wait for all CI checks (`Unit Tests & CloudFormation Checks` and `Local Home-Box Docker Build & Trivy Scan`) to pass, then merge via **Squash and merge** and delete the branch.
  - Tag releases (`vX.Y.Z`) only from a green `main`.
- **Conventional Commit Subject**: Always prefix commit subjects with `<type>(<optional-scope>): <short imperative summary>` (≤ 72 chars).
  - Allowed types: `feat` (new feature), `fix` (bug fix), `docs` (docs/changelog only), `refactor` (code restructure without behavior change), `test` (tests only), `chore` (build/scripts/deps/config housekeeping).
  - Optional scopes: `local`, `verify`, `ack`, `config`, `escalate`, `heartbeat`, `infra`, `artifacts`, `scripts`, `docs`, `ci`.
  - Keep one logical concern per commit when practical so history stays easy to review and revert.
- **Concise Commit Body**: For any non-trivial commit (more than a single-line typo fix), include a blank line followed by a short 1–2 sentence overview explaining *why* and *what* changed at a high level.
  - Do **not** list modified/added file names in the commit body (Git already tracks changed files automatically).
  - Never include secrets, tokens, phone numbers, webhook URLs, or real AWS Account IDs in commit messages.
- **Changelog Maintenance (`CHANGELOG.md`)**:
  - Follows [Keep a Changelog](https://keepachangelog.com/) style. While pre-release, log notable changes under `## [Unreleased]` (`Added`, `Changed`, `Fixed`, `Removed`).
  - Update `CHANGELOG.md` in the same commit for any user-facing or collaborator-impacting `feat`, `fix`, config, or deployment change.
  - Explicitly note collaborator actions when required (e.g., *(requires `sam build && sam deploy`)*, *(run `./scripts/sync_artifacts.sh <BucketName>`)*, or *(update `edge/python/.env`)*).

## 8. Completed Roadmap & Future Ideas
Implemented milestones:
- [x] **Multi-frame burst upload** (3 frames spaced 1.5s apart) & full-burst privacy cleanup.
- [x] **Second-contact escalation** in Step Functions + **Pushover Emergency** & **Twilio Voice** drivers.
- [x] **Offline heartbeat monitor** + **Weekly health digest** with selectable templates (`concise`, `warm_family`, `detailed_metrics`, custom).
- [x] **Telegram family-group photo alerts** (with closure notices) & **generic Webhook**.
- [x] **Two-option confirmation page** (`Confirm` / `False Positive` with explicit consent archiving snapshots into `artifacts/reference_images/false-positives/`).
- [x] **User-managed `artifacts/` directory** (alert/digest templates + AI reference images auto-loaded on every AI verification call) & streamlined `samconfig.toml.example` / `.env.example`.
- [x] **Equal-peer AI Provider Layer (`openai` standard API + `bedrock`) with optional backup failover**, protected `/admin/ai` Web UI (no hardcoded model/URL defaults), & **$0/month AWS SSM Parameter Store `SecureString`** key storage.
- [x] **Dynamic SSM-backed Escalation & Notification Settings** in `/admin/ai` (wait timers, E.164 phone numbers, Twilio/AWS Voice, Pushover, Telegram, Webhook, Weekly Digest template) loaded live by all operational Lambdas with 60s TTL cache.
- [x] **Rich HTML email via SMTP with automatic AWS SNS fallback** (`artifacts/templates/emails/*.html`, inline CID snapshot embedding, built-in SMTP/Pushover/Twilio test buttons) & **stage-based `/admin/ai` UI** (Channel 1 Instant Alert vs. Channel 2 mutually exclusive 2-minute escalation).
- [x] **Lightweight ONNX Runtime home box** (`yolov10n.onnx`, ~9 MB, `DwellTracker`, externalized `artifacts/rules/local_screening.json`, `--self-test`/`--test-image`/`--test-video`, slim multi-stage Python 3.12 Docker image).
- [x] **Single-file browser CloudFormation template (`cloud/cloudformation.yaml`)** with pre-created upload-only `HomeDeviceUser`, streamlined 5-item Outputs, and built-in stack Delete cleanup (S3 + SSM + IAM credentials).
- [x] **GitHub Actions CI & automated Release workflows** (`.github/workflows/ci.yml` & `.github/workflows/release.yml` publishing tag-pinned `openfallguard-cloudformation.yaml` to GitHub Releases and multi-arch `linux/amd64` + `linux/arm64` home-box images with bundled ONNX weights to GHCR) & user-first bilingual README / `CONTRIBUTING.md` split.
- [x] **Spare Android phone edge app (`edge/android/`) & unified `edge/` layout**: Restructured on-premises edge clients under `edge/python/` (formerly `local/`) and `edge/android/` (native Kotlin + Jetpack Compose app using Media3 ExoPlayer RTSP with audio disabled and TCP→UDP fallback, `onnxruntime-android` `yolov10n.onnx`, motion-diff gate, battery thermal guard, EncryptedSharedPreferences, and native OkHttp AWS SigV4 3-frame burst + heartbeat upload — zero cloud changes).

Potential future enhancements (To-Do):
1. Update `README*.md` & `docs/cloudformation-deploy*.md` after `v0.1.0` ships to point directly to the GitHub Releases download link, GHCR `docker run` image, and add step-by-step screenshots.
2. Plain-language step-by-step setup guide for signing up & configuring **Twilio Voice** (Canadian/North American caller numbers, trial vs. paid upgrade, Account SID/Auth Token), **Pushover Emergency**, and **AWS End User Messaging Voice** (plus Telegram Bot / Webhook) for non-expert families.
3. Local **ROI ignore zones** (mask out bed/sofa polygons) and optional **YOLO-Pose** pre-filter.
4. **Multi-camera support** inside one Docker container (`CAMERAS` config list).
5. Evaluate **Amazon Nova 2 Lite** (`global.amazon.nova-2-lite-v1:0`) accuracy/latency in real home environment (`verify/app.py` already safely skips `reasoningContent` blocks; optionally expose `BedrockReasoningEffort` if needed).
6. Evaluate **S3-only state vs. DynamoDB** trade-offs (whether `DevicesTable`/`EventsTable` can be simplified further).
7. **Future Amazon SES compliance**: When adding **Amazon SES** support later, include a **real, working unsubscribe link** in every SES template with clear per-category separation (e.g., **OpenFallGuard Fall Alerts** vs. **Weekly Health Digest** vs. other newsletters/updates) so unsubscribing from digests never disables emergency fall alerts *(no-reply notices are already added to all SMTP and SNS templates)*.
