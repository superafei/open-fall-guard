# Changelog

All notable changes to **OpenFallGuard** are documented in this file.
This project is currently pre-release; active development changes are tracked under **[Unreleased]** so collaborators can see what changed and whether a redeploy or artifact sync is needed.

Format follows [Keep a Changelog](https://keepachangelog.com/).

## [Unreleased]

### Added
- **Rich HTML email via standard SMTP with automatic AWS SNS fallback** (`artifacts/templates/emails/*.html`, `cloud/src/config/app.py`, `verify`, `heartbeat`, `escalate`): Configure any standard SMTP mailbox (e.g., 163, Gmail App Password, QQ, iCloud) in `/admin/ai` — with a built-in "Send Test Rich HTML Email" button — to deliver responsive HTML alert cards with inline CID snapshot photos and color-coded weekly health digests; automatically falls back to AWS SNS if SMTP fails or `SMTP Host` is left blank *(run `./scripts/sync_artifacts.sh <EventsBucketName>` for S3 templates; `sam build && sam deploy` passes `ALERT_EMAIL` so recipient list can be left blank to reuse `AlertEmail`)*.
- **Offline prompt evaluation CLI** (`scripts/eval_prompt.py` & `tests/cloud/test_eval_prompt.py`): Batch-evaluates the vision verification prompt against local test image sets.
- **Weekly digest service health checks** (`cloud/src/heartbeat/app.py`): Checks configured Twilio (including low-balance warning), OpenAI-compatible, Pushover, and Telegram services during weekly digest runs *(requires `sam build && sam deploy`)*.
- **Dynamic SSM-backed escalation & notification settings** (`/admin/ai` in `cloud/src/config/app.py`, read with 60s TTL cache by `verify`, `ack`, `escalate`, and `heartbeat`): Configure wait timers, E.164 phone numbers, Twilio/AWS Voice, Pushover, Telegram, Webhook, and Weekly Digest templates without redeploying *(requires `sam build && sam deploy` once to create/grant SSM parameters)*.
- **Equal-peer AI provider layer & optional backup failover** (`cloud/src/verify/app.py` & `/admin/ai`): Supports `openai` standard multimodal endpoints and `bedrock` symmetrically, with automatic failover and `$0/month` SSM Parameter Store `SecureString` key storage.
- **Externalized AI system prompt** (`artifacts/templates/prompts/verify_system.txt`): Allows live prompt updates via `./scripts/sync_artifacts.sh <EventsBucketName>` without redeploying SAM.
- **Cross-platform local launchers** (`local/start.bat`, `local/start.sh`) and `.env` auto-loading in `local/app.py`.
- **Git commit & changelog conventions** in `AGENTS.md` (Section 7) and this `CHANGELOG.md`.

### Changed
- **Stage-based `/admin/ai` UI redesign** (`cloud/src/config/app.py`, `cloud/src/escalate/app.py`, `cloud/template.yaml`): Reorganized settings cleanly into **Stage 1 — Initial Alert (Instant)** (Email defaulting to AWS SNS / auto-upgrading to SMTP when configured, plus optional Telegram/Webhook), **Stage 2 — Unacknowledged Escalation (After 2 Minutes)** (fixed 2-minute default without wait-timer clutter, and a single mutually exclusive channel selector with progressive disclosure: Disabled / Twilio Voice / AWS Voice / Pushover Emergency), and **Weekly Health Digest**.
  - *Design Note — Default inline CID snapshots (no toggle)*: Fall alert HTML emails always embed snapshot frame(s) inline via `cid:` by default instead of exposing a UI toggle. Keeping it always-on reduces cognitive load for non-expert families and avoids 15-minute expiring presigned image links breaking inside emails; S3 copies still auto-expire after 24 hours, and users who do not want photos kept in their mailbox can simply delete the email.
  - *Trade-off to remember (spam-filter weight)*: Inline `cid:` image attachments vs. external image URLs can carry different spam-filter weights depending on the receiving email provider. Both Outlook and Gmail delivered cleanly in live 163 SMTP testing, so we intentionally keep inline CID as-is for now and record this note for future reference if deliverability issues ever appear.
  - *Planned email follow-ups (tracked in `AGENTS.md` To-Do)*: Add an explicit "Do not reply to this email" notice to both SMTP and AWS SNS email templates; when Amazon SES is added later, include a working unsubscribe link clearly distinguishing OpenFallGuard fall alerts, weekly health digests, and any other newsletters.
- **Reason-first AI JSON schema** (`artifacts/templates/prompts/verify_system.txt` & `cloud/src/verify/app.py`): Prompt now asks the model to write `"reason"` before `"is_fall"` and `"confidence"` to improve consistency *(run `./scripts/sync_artifacts.sh <EventsBucketName>` if you already synced `artifacts/` to S3)*.
- **AI output parsing & token budget** (`cloud/src/verify/app.py`): Increased `max_tokens` / `maxTokens` to `1024`, hardened JSON extraction, and added safe snippet logging for unparseable responses.
- **Default notification language**: Switched default alerts, confirmation page, and weekly digests to English.

### Fixed
- **Twilio configuration & trial handling** (`cloud/src/config/app.py`, `cloud/src/escalate/app.py`): Added `AC...` Account SID and whitespace validation in `/admin/ai`, plus clearer error reporting and Twilio trial TwiML restriction handling *(requires `sam build && sam deploy`)*.
- **SAM template deployment** (`cloud/template.yaml`): Fixed circular dependency and `PublicAccessBlock` typo.
