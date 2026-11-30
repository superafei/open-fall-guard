# AGENTS.md — OpenFallGuard

> Canonical guide for AI coding agents (Antigravity, Codex, Claude Code, Cursor, etc.).
> This is the single source of truth for project context; there is no separate `GEMINI.md`. If you change architecture decisions, update this file.

## 0. Who This Project Is For (Product Positioning)
- Target users: **IT-savvy but non-expert families** — comfortable following a README, running Docker and `sam deploy`, but not cloud/ML/IoT engineers.
- They already have (or can buy following this guide) an inexpensive home camera (Tapo / Reolink with RTSP) and a small always-on box (Raspberry Pi 5 / N100 mini PC).
- Core value: use cloud AI (Amazon Bedrock) as a **second-pass filter** so the family is **not bothered by daily false positives**, while real falls escalate to a phone call.
- Non-negotiables for every change:
  1. **Quick, simple deployment** — one `sam deploy --guided` + one Docker container; no Kubernetes, no extra paid SaaS needed by default.
  2. **Predictable cost ~US$1–2/month** — serverless, pay-per-request, nothing idle-billed; call out any change that adds recurring cost.
  3. **Plain-language docs** — explain the why; avoid jargon (we say "home box", not "edge device"/"IoT").
  4. Privacy first, non-medical disclaimer always kept.

## 1. Project Goal
Open-source, self-hosted, privacy-first **home senior fall-detection & escalating alert system** designed for DIY families (Canada / North America friendly, zero vendor lock-in, <$1–$2 USD/month cloud cost).

## 2. Locked-In Architectural Decisions
- **Stage 1 — Home Screening & Heartbeat (`local/`)**:
  - Runs on a local Raspberry Pi 5 / N100 mini PC inside the home LAN.
  - Pulls standard **RTSP** streams from any inexpensive plugged-in night-vision camera (e.g., Tapo / Reolink, camera internet blocked at router).
  - Runs lightweight YOLO initial screening with dwell-time persistence + cooldown throttling and maintains a tiny rolling JPEG buffer.
  - **Multi-frame burst upload**: uploads 3 chronological frames spaced ~1.5s apart (`BURST_FRAMES=3`, `BURST_INTERVAL_SECONDS=1.5`) so Bedrock sees temporal motion (catching slow/slumping falls). Earlier frames use `.jpeg` (`events/{device_id}/{ts}_1.jpeg`, `_2.jpeg`) and the final frame uploads last as `.jpg` (`events/{device_id}/{ts}_3.jpg`) with `burst-keys` metadata so S3's `.jpg` trigger fires `VerifyFunction` **exactly once** after all frames exist (while keeping single-file `.jpg` uploads 100% backward compatible).
  - Uses minimal-privilege IAM (`s3:PutObject` ONLY on `events/*`, zero PII on device).
  - Optional **heartbeat pinger**: sends `POST /heartbeat/{device_id}` with `X-Heartbeat-Key` every 15 minutes (`HEARTBEAT_INTERVAL_SECONDS=900`).
- **Stage 2 — Cloud Verification (`cloud/src/verify/app.py`)**:
  - Triggered by S3 `ObjectCreated` on `events/*.jpg` (S3 bucket has 24-hour Lifecycle Expiration on `events/`).
  - Fetches any validated earlier `burst-keys` (strictly restricted to `events/{device_id}/`) plus non-PII room context (`room_name`, `home_context_note`, optional Few-Shot `reference_image_keys`) from DynamoDB `DevicesTable`.
  - Calls **Amazon Bedrock Converse API** (`amazon.nova-lite-v1:0` default, configurable) with the chronological frame sequence to verify if a real fall occurred.
  - **False Positive**: Immediately deletes ALL frames in the burst (`s3:DeleteObject`), sends no alert.
  - **Confirmed Fall**: Writes a `PENDING` event record (with `s3_key`, `s3_keys`, random `ack_token`, + 24h TTL) to DynamoDB `EventsTable`, sends an SNS alert containing the **Confirmation Page URL** (`GET /events/{event_id}?token=...`), and starts **AWS Step Functions (`EscalationStateMachine`)**.
- **Stage 3 — Bot-Safe Human Confirmation (`cloud/src/ack/app.py`)**:
  - **Why not track email image loads or link `GET` clicks?** Apple Mail Privacy Protection, Gmail image proxy, and Outlook Safe Links automatically prefetch images and `GET` links—which would falsely cancel emergency calls!
  - `GET /events/{event_id}?token=...` renders a mobile-friendly HTML page showing 15-min Presigned snapshots for all burst frames (plus the non-medical disclaimer) and does **NOT** cancel escalation.
  - Only an explicit human click on the **`POST /events/{event_id}?token=...`** button flips DynamoDB `status` from `PENDING` (or `ESCALATED_PRIMARY`, to cancel the backup contact call) to `ACKED`.
- **Stage 4 — Two-Stage Timed Escalation (`cloud/src/escalate/app.py` + Step Functions)**:
  - `EscalationStateMachine` waits `EscalationWaitSeconds` (default `120s`, zero Lambda idle cost), then invokes `EscalateFunction` (`stage="primary"`).
  - If `status == ACKED`: cancels escalation cleanly.
  - If still `PENDING`: updates status to `ESCALATED_PRIMARY` (when a backup contact is configured) or `ESCALATED`, and triggers configured escalation drivers:
    - Outbound voice call via **AWS End User Messaging Voice (`pinpoint-sms-voice-v2`)** (`VoiceProvider=aws`, default) or **Twilio Voice** (`VoiceProvider=twilio`).
    - Optional **Pushover Emergency Priority** (`priority=2`, bypasses silent mode) standalone or alongside voice calls.
    - Urgent SNS email fallback if neither voice nor Pushover is configured (or if all configured drivers fail).
  - **Second-contact escalation**: if a backup contact (`BackupEmergencyPhoneNumber` or `PushoverBackupUserKey`) is configured, Step Functions waits another `BackupEscalationWaitSeconds` (default `120s`) and invokes `EscalateFunction` (`stage="backup"`). If still unacknowledged (`ESCALATED_PRIMARY`), updates status to `ESCALATED_BACKUP` and alerts the backup contact.
- **Stage 5 — Offline Heartbeat Monitor (`cloud/src/heartbeat/app.py`)**:
  - `POST /heartbeat/{device_id}` validates `X-Heartbeat-Key` (timing-safe `hmac.compare_digest`, fail-closed when unset), updates `last_heartbeat_at` in `DevicesTable`, and sends a recovery SNS notice if previously offline.
  - EventBridge scheduled rule (`rate(15 minutes)`) scans `DevicesTable` for enrolled devices silent longer than `HeartbeatTimeoutMinutes` (default `60` min) and sends a one-time offline SNS alert (`offline_alert_sent = True`) so the family knows if power or internet failed.
- **Privacy & Legal Guardrails**:
  - Default AWS region: `ca-central-1` (Montreal, Canada) for Canadian data residency.
  - Zero PII, camera passwords, phone numbers, API keys, or tokens in logs.
  - Strict non-medical disclaimer: auxiliary home safety prototype only, never a replacement for professional care or 911.

## 3. Repository Layout
```text
open-fall-guard/
├── local/                  # Runs on the home box (Raspberry Pi / N100), Docker
│   ├── app.py              # RTSP + YOLO screening, 3-frame burst upload, heartbeat pinger
│   ├── Dockerfile
│   └── requirements.txt
├── cloud/                  # AWS SAM stack (ca-central-1 by default)
│   ├── template.yaml
│   └── src/
│       ├── verify/app.py     # VerifyFunction: S3 trigger → multi-frame Bedrock → alert / delete
│       ├── ack/app.py        # AckFunction: GET multi-frame page / POST acknowledge
│       ├── escalate/app.py   # EscalateFunction: primary & backup calls (AWS/Twilio) / Pushover / SNS
│       └── heartbeat/app.py  # HeartbeatFunction: POST ping + 15-min EventBridge offline check
├── tests/
│   ├── cloud/test_pipeline.py
│   └── local/test_watcher.py
├── README.md               # English (keep in sync with README.zh-CN.md)
├── README.zh-CN.md         # 中文
└── AGENTS.md
```

## 4. Naming Conventions
- Every entry file is `app.py`; Lambda handler is `app.lambda_handler`.
- Lambda dirs use short verbs (`verify`, `ack`, `escalate`, `heartbeat`); SAM logical ID = PascalCase dir name + `Function` (e.g. `src/heartbeat/` → `HeartbeatFunction`).
- The on-premises part is called the **home box** in prose and docs (dir `local/`, policy `HomeDevicePutOnlyPolicy`).
- Tests mirror the source tree: `tests/cloud/`, `tests/local/`.
- A new Lambda goes in `cloud/src/<verb>/app.py`.

## 5. Common Commands
- Deploy cloud: `cd cloud && sam build && sam deploy --guided`
- Run home watcher: `cd local && pip install -r requirements.txt && python3 app.py` (env: `RTSP_URL`, `S3_BUCKET`, `DEVICE_ID`, `AWS_REGION`, optional `BURST_FRAMES`, `BURST_INTERVAL_SECONDS`, `ASPECT_RATIO_THRESHOLD`, `DWELL_SECONDS`, `COOLDOWN_SECONDS`, `SAMPLE_FPS`, `YOLO_MODEL`, `HEARTBEAT_API_BASE_URL`, `HEARTBEAT_API_KEY`, `HEARTBEAT_INTERVAL_SECONDS`)
- Home box via Docker: `cd local && docker build -t openfallguard-local . && docker run --env-file .env openfallguard-local`
- Unit tests (from repo root): `python3 -m unittest discover -s tests -v`

## 6. Coding Rules for Agents
- Lambdas take injectable `clients=` tuples (and optional `http_post=` where outbound HTTP is used) so tests mock AWS and HTTP with `MagicMock`; keep that pattern and add a test for every behavior change.
- Never log PII, images, camera credentials, tokens, API keys, or phone numbers.
- IAM stays least-privilege; the home box may only `s3:PutObject` on `events/*`.
- Ack flow: GET must never change state; only POST with a valid token flips `PENDING` / `ESCALATED_PRIMARY` → `ACKED`.
- Prefer pay-per-request AWS services and Python stdlib HTTP over extra dependencies; state the monthly cost impact in the PR/summary for any new resource.
- Keep the non-medical disclaimer in README and any user-facing page.

## 7. Completed Roadmap & Future Ideas
Previously planned milestones (all implemented):
- [x] **Multi-frame burst upload** (3 frames spaced 1.5s apart) for temporal fall verification and full-burst privacy cleanup.
- [x] **Second-contact escalation** in Step Functions (Wait another 120s → alert backup contact if still unacknowledged).
- [x] **Offline heartbeat monitor** (Home box pings API every 15 min; EventBridge alerts family if silent > 60 min + recovery alert).
- [x] **Pushover Emergency Priority** (bypass silent mode) and **Twilio Voice** drivers alongside AWS End User Messaging Voice.

Potential future enhancements:
1. Optional **pose-keypoint local pre-filter** (YOLO-Pose) to reduce false triggers from steep camera angles.
2. Simple **multi-camera support** inside one Docker container (`CAMERAS` config list) for homes with 2–3 rooms.
3. Optional **quiet-hours / room-schedule** rules per device in `DevicesTable` (e.g., higher threshold on bedroom bed zones at night).
