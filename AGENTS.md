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
- **Stage 1 — Home Screening (`local/`)**:
  - Runs on a local Raspberry Pi 5 / N100 mini PC inside the home LAN.
  - Pulls standard **RTSP** streams from any inexpensive plugged-in night-vision camera (e.g., Tapo / Reolink, camera internet blocked at router).
  - Runs lightweight YOLO initial screening with dwell-time persistence + cooldown throttling; uploads compressed JPEG snapshot to S3 (`events/{device_id}/{timestamp}.jpg`) using minimal-privilege IAM (`s3:PutObject` ONLY on `events/*`, zero PII on device).
- **Stage 2 — Cloud Verification (`cloud/src/verify/app.py`)**:
  - Triggered by S3 `ObjectCreated` on `events/*.jpg` (S3 bucket has 24-hour Lifecycle Expiration on `events/`).
  - Reads non-PII room context (`room_name`, `home_context_note`, optional Few-Shot `reference_image_keys`) from DynamoDB `DevicesTable`.
  - Calls **Amazon Bedrock Converse API** (`amazon.nova-lite-v1:0` default, configurable) to verify if a real fall occurred.
  - **False Positive**: Immediately deletes the S3 object (`s3:DeleteObject`), sends no alert.
  - **Confirmed Fall**: Writes a `PENDING` event record (with random `ack_token` + 24h TTL) to DynamoDB `EventsTable`, sends an SNS alert containing the **Confirmation Page URL** (`GET /events/{event_id}?token=...`), and starts **AWS Step Functions (`EscalationStateMachine`)**.
- **Stage 3 — Bot-Safe Human Confirmation (`cloud/src/ack/app.py`)**:
  - **Why not track email image loads or link `GET` clicks?** Apple Mail Privacy Protection, Gmail image proxy, and Outlook Safe Links automatically prefetch images and `GET` links—which would falsely cancel emergency calls!
  - `GET /events/{event_id}?token=...` renders a mobile-friendly HTML page showing the 15-min Presigned snapshot and does **NOT** cancel the call.
  - Only an explicit human click on the **`POST /events/{event_id}?token=...`** button flips DynamoDB `status` from `PENDING` to `ACKED`.
- **Stage 4 — Timed Escalation to Outbound Phone Call (`cloud/src/escalate/app.py` + Step Functions)**:
  - `EscalationStateMachine` waits `EscalationWaitSeconds` (default `120s`, zero Lambda idle cost), then invokes `EscalateFunction`.
  - If `status == ACKED`: cancels escalation cleanly.
  - If still `PENDING`: updates status to `ESCALATED` and places an automated outbound voice call via **AWS End User Messaging Voice (`pinpoint-sms-voice-v2` `send_voice_message`)** (or publishes an urgent SNS escalation fallback if voice numbers are not yet configured).
- **Privacy & Legal Guardrails**:
  - Default AWS region: `ca-central-1` (Montreal, Canada) for Canadian data residency.
  - Zero PII in home-box payloads or CloudWatch logs.
  - Strict non-medical disclaimer: auxiliary home safety prototype only, never a replacement for professional care or 911.

## 3. Repository Layout
```text
open-fall-guard/
├── local/                # Runs on the home box (Raspberry Pi / N100), Docker
│   ├── app.py            # RTSP + YOLO screening, uploads snapshot to S3
│   ├── Dockerfile
│   └── requirements.txt
├── cloud/                # AWS SAM stack (ca-central-1 by default)
│   ├── template.yaml
│   └── src/
│       ├── verify/app.py    # VerifyFunction: S3 trigger → Bedrock → alert / delete
│       ├── ack/app.py       # AckFunction: GET page / POST acknowledge
│       └── escalate/app.py  # EscalateFunction: called by Step Functions → voice call / SNS
├── tests/
│   └── cloud/test_pipeline.py
├── README.md             # English (keep in sync with README.zh-CN.md)
├── README.zh-CN.md       # 中文
└── AGENTS.md
```

## 4. Naming Conventions
- Every entry file is `app.py`; Lambda handler is `app.lambda_handler`.
- Lambda dirs use short verbs (`verify`, `ack`, `escalate`); SAM logical ID = PascalCase dir name + `Function` (e.g. `src/verify/` → `VerifyFunction`).
- The on-premises part is called the **home box** in prose and docs (dir `local/`, policy `HomeDevicePutOnlyPolicy`).
- Tests mirror the source tree: `tests/cloud/`, `tests/local/` (add when local code gets tests).
- A new Lambda goes in `cloud/src/<verb>/app.py` (e.g. a future `heartbeat/`).

## 5. Common Commands
- Deploy cloud: `cd cloud && sam build && sam deploy --guided`
- Run home watcher: `cd local && pip install -r requirements.txt && python3 app.py` (env: `RTSP_URL`, `S3_BUCKET`, `DEVICE_ID`, `AWS_REGION`, optional `ASPECT_RATIO_THRESHOLD`, `DWELL_SECONDS`, `COOLDOWN_SECONDS`, `SAMPLE_FPS`, `YOLO_MODEL`)
- Home box via Docker: `cd local && docker build -t openfallguard-local . && docker run --env-file .env openfallguard-local`
- Unit tests (from repo root): `python3 -m unittest discover -s tests -v`

## 6. Coding Rules for Agents
- Lambdas take injectable `clients=` tuples so tests mock boto3 with `MagicMock`; keep that pattern and add a test for every behavior change.
- Never log PII, images, tokens or phone numbers.
- IAM stays least-privilege; the home box may only `s3:PutObject` on `events/*`.
- Ack flow: GET must never change state; only POST with a valid token flips `PENDING → ACKED`.
- Prefer pay-per-request AWS services; state the monthly cost impact in the PR/summary for any new resource.
- Keep the non-medical disclaimer in README and any user-facing page.

## 7. Suggested Next Steps
1. Add **multi-frame burst upload** (3 frames spaced 1.5s apart) so Bedrock sees temporal motion and catches slow/slumping falls.
2. Add **second-contact escalation** in Step Functions (Wait another 120s → call backup contact if still unacknowledged).
3. Add an **offline heartbeat monitor** (Home box pings API every 15 min; EventBridge alerts family if silent > 60 min).
4. Add optional **Pushover Emergency Priority** (bypass silent mode) or **Twilio Voice** driver alongside AWS End User Messaging Voice.
