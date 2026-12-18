# OpenFallGuard

**English** | [中文](README.zh-CN.md)

> **Disclaimer**: OpenFallGuard is an **auxiliary home safety prototype**, **NOT a medical device**. It cannot guarantee 100% detection accuracy or zero missed alerts, and must **never** replace professional medical care, human supervision, or emergency services (911).

A self-hosted, privacy-first **senior fall-detection & escalating alert system** built on a two-stage **Local ONNX + AWS Serverless Multimodal AI** pipeline — designed to eliminate daily false alarms at **~US$1–2/month**.

---

## Architecture & Design Highlights

```text
RTSP Camera (LAN-only, internet blocked at router)
  │
  ▼  edge/ (edge/python/ Docker or native Python, OR edge/android/ spare phone — ONNX yolov10n ~9 MB)
Edge Device ──[optional 15m ping]──► API Gateway ──► HeartbeatFunction (EventBridge 15m offline / Sun weekly digest)
  │
  │  3-frame burst (1.5s apart): *_1.jpeg, *_2.jpeg, then *_3.jpg (triggers S3 once)
  ▼
S3 EventsBucket (events/ 24h TTL) ──► VerifyFunction (Bedrock / OpenAI-compatible + optional backup failover)
                                         ├── Not a fall ──► Delete all 3 frames immediately
                                         └── Confirmed  ──► DynamoDB (EventsTable)
                                                              ├── Channel 1: HTML Email (SMTP w/ SNS fallback) / Telegram / Webhook
                                                              ├── API Gateway ──► AckFunction (GET view / POST Confirm or False Positive)
                                                              └── Step Functions (wait 120s + 120s) ──► EscalateFunction
                                                                    (Twilio Voice / AWS Voice / Pushover Emergency → Backup contact)

ConfigFunction (/admin/ai) ──► AWS SSM Parameter Store (Standard SecureString, $0/mo, 60s TTL cache in all Lambdas)
```

- **Two-stage filtering**: A ~9 MB local ONNX model screens LAN RTSP streams continuously (`DwellTracker` + per-device thresholds in `artifacts/rules/local_screening.json`). Video never leaves the home; only 3 chronological frames are uploaded on suspected floor posture for multimodal AI verification with room reference photos.
- **Single-trigger multi-frame burst**: Earlier frames upload as `.jpeg` and the final frame uploads last as `.jpg` with `burst-keys` metadata so S3's `.jpg` event invokes `VerifyFunction` **once** after all frames exist.
- **Bot-safe confirmation & feedback loop**: `GET /events/{id}` never mutates state (preventing Apple Mail / Gmail / Outlook link scanners from cancelling calls). Only an explicit `POST` cancels escalation: **Confirm** or **False Positive** (which optionally archives the snapshot to `artifacts/reference_images/false-positives/` for future AI prompts).
- **Zero-idle-cost runtime config & failover**: AI providers (`openai` standard API / `bedrock`, optional backup failover), notification channels, wait timers, and secrets live in `$0/mo` KMS-encrypted **SSM Parameter Store** via `/admin/ai` and hot-reload across all Lambdas within 60 seconds.
- **Testable offline**: All Lambda and local watcher unit tests run with Python's standard library via injectable AWS/HTTP/SMTP clients — zero AWS credentials or external services required.

---

## Repository Layout

```text
open-fall-guard/
├── edge/
│   ├── python/                   # Edge watcher for Linux / macOS / WSL / Docker (ONNX YOLOv10n, RTSP, 3-frame burst, heartbeat)
│   └── android/                  # Edge watcher app for spare Android phones (Kotlin + Compose, Media3 RTSP, ONNX Runtime, S3 SigV4)
├── cloud/
│   ├── template.yaml             # Canonical AWS SAM template
│   ├── cloudformation.yaml       # Auto-generated single-file CloudFormation release template (do not edit by hand)
│   ├── samconfig.toml.example    # Minimal SAM deploy config
│   └── src/
│       ├── verify/app.py         # S3 trigger → refs + burst AI (primary/backup) → SMTP/SNS/Telegram/Webhook + SFN
│       ├── ack/app.py            # GET multi-frame confirmation page / POST Confirm or False Positive
│       ├── config/app.py         # Password-protected /admin/ai Web UI → SSM SecureString + test triggers
│       ├── escalate/app.py       # Two-stage primary/backup escalation (Twilio Voice, AWS Voice, Pushover, SNS fallback)
│       └── heartbeat/app.py      # Device heartbeat, 15m offline check, Sunday weekly digest + service health probes
├── artifacts/                    # Live-overridable rules, prompts, alert/HTML email/digest templates & reference images
├── scripts/
│   ├── build_cloudformation.py   # Compiles cloud/template.yaml → cloud/cloudformation.yaml
│   ├── sync_artifacts.sh         # Syncs artifacts/ to S3 without redeploying SAM
│   └── eval_prompt.py            # Offline batch vision prompt evaluation harness
├── tests/                        # Offline unit tests (tests/cloud/* and tests/edge/*)
└── docs/                         # Bilingual end-user setup guides (CloudFormation, Channels, Home Box)
```

---

## Quick Start

### 1. Developers & Contributors (Clone, Test, SAM Deploy)

```bash
git clone https://github.com/superafei/open-fall-guard.git
cd open-fall-guard

# Run the full offline unit test suite (stdlib only, no AWS account needed)
python3 -m unittest discover -s tests -v
```

- **Test edge screening without a camera**:
  ```bash
  cd edge/python
  ./start.sh --test-video sample_fall.mp4   # add --upload to trigger cloud, or --save-dir /tmp/debug
  ```
- **Deploy cloud via AWS SAM CLI**:
  ```bash
  cd cloud && cp samconfig.toml.example samconfig.toml   # fill AlertEmail & AdminPassword
  sam build && sam deploy
  ```
- **Sync prompt/template/reference overrides to S3**: `./scripts/sync_artifacts.sh <EventsBucketName>`
- **Regenerate single-file CloudFormation after editing `cloud/template.yaml` or `cloud/src/`**:
  `python3 scripts/build_cloudformation.py && python3 scripts/build_cloudformation.py --check`
- **Evaluate prompt changes offline**: `python3 scripts/eval_prompt.py --help`

See [**CONTRIBUTING.md**](CONTRIBUTING.md) for the full SAM parameter reference, template sync invariants, and PR workflow, and [**AGENTS.md**](AGENTS.md) for architectural decisions and coding rules.

### 2. Direct Deployment (Release Artifacts, No Local Build)

If you just want to run the latest release without cloning or installing SAM CLI:

1. **Cloud**: Download [`openfallguard-cloudformation.yaml`](https://github.com/superafei/open-fall-guard/releases/latest/download/openfallguard-cloudformation.yaml), upload it in **AWS CloudFormation → Create stack** (`AlertEmail` + `AdminPassword`), confirm the AWS SNS subscription email, and create the home-box upload credential from the `Step3` output link.
2. **Settings**: Open `AdminAiConfigUrl` from CloudFormation **Outputs** to configure your AI provider (OpenAI-compatible or Bedrock), Channel 1 (SMTP HTML Email / SNS / Telegram), Channel 2 (Twilio Voice / AWS Voice / Pushover Emergency), and run the built-in test buttons.
3. **Edge Device** *(Docker/Python in `edge/python/`, or a [spare Android phone](docs/android-edge-setup.md) in `edge/android/`)*: Run the multi-arch GHCR image (`linux/amd64` & `linux/arm64`, ONNX model bundled):
   ```bash
   curl -fsSL https://raw.githubusercontent.com/superafei/open-fall-guard/main/edge/python/.env.example -o .env
   # Edit .env with your 6 required values
   docker run -d --name openfallguard-edge --restart unless-stopped \
     --log-opt max-size=10m --log-opt max-file=3 --env-file .env \
     ghcr.io/superafei/open-fall-guard-local:latest
   ```

Step-by-step screenshots, channel setup, and stack cleanup instructions live in [**docs/README.md**](docs/README.md).

---

## Cost, Privacy & Limitations

- **Cost (~US$1–2/month)**: Pay-per-request AWS serverless (Lambda, DynamoDB, S3, Step Functions, EventBridge) + `$0/mo` SSM `SecureString`; AI verification costs a fraction of a cent per trigger. Optional escalation: Pushover is a one-time app purchase; Twilio / AWS Voice adds a small monthly number rental + per-minute fee.
- **Privacy**: LAN-only RTSP video; non-fall frames deleted immediately; confirmed frames expire in 24 hours; zero PII, secrets, phone numbers, or camera credentials in logs.
- **Limitations**: Cloud alerts depend on home power and internet (enable the optional 15-minute heartbeat for 60-minute offline alerts). Test thoroughly in your own environment before relying on it.

---

## Documentation & Links

| Document | Audience & Scope |
|---|---|
| [**CONTRIBUTING.md**](CONTRIBUTING.md) | Developer setup, SAM CLI deploy, full parameter table, offline tests, PR guidelines |
| [**AGENTS.md**](AGENTS.md) | Canonical architecture decisions, coding rules, commit conventions, roadmap |
| [**docs/README.md**](docs/README.md) | End-user guides: [CloudFormation deploy](docs/cloudformation-deploy.md), [Channels setup](docs/channels-setup.md), [Home box & camera](docs/home-box-setup.md) |
| [**artifacts/README.md**](artifacts/README.md) | Customizing prompts, alert/HTML email/digest templates, local screening rules & [reference images](artifacts/reference_images/README.md) |
| [**CHANGELOG.md**](CHANGELOG.md) | Pre-release and release change history |

## License

Released under the [MIT License](LICENSE).
