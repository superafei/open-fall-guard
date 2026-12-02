# Changelog

All notable changes to **OpenFallGuard** are documented in this file.
This project is currently pre-release; active development changes are tracked under **[Unreleased]** so collaborators can see what changed and whether a redeploy or artifact sync is needed.

Format follows [Keep a Changelog](https://keepachangelog.com/).

## [Unreleased]

### Added
- **Offline prompt evaluation CLI** (`scripts/eval_prompt.py` & `tests/cloud/test_eval_prompt.py`): Batch-evaluates the vision verification prompt against local test image sets.
- **Weekly digest service health checks** (`cloud/src/heartbeat/app.py`): Checks configured Twilio (including low-balance warning), OpenAI-compatible, Pushover, and Telegram services during weekly digest runs *(requires `sam build && sam deploy`)*.
- **Dynamic SSM-backed escalation & notification settings** (`/admin/ai` in `cloud/src/config/app.py`, read with 60s TTL cache by `verify`, `ack`, `escalate`, and `heartbeat`): Configure wait timers, E.164 phone numbers, Twilio/AWS Voice, Pushover, Telegram, Webhook, and Weekly Digest templates without redeploying *(requires `sam build && sam deploy` once to create/grant SSM parameters)*.
- **Equal-peer AI provider layer & optional backup failover** (`cloud/src/verify/app.py` & `/admin/ai`): Supports `openai` standard multimodal endpoints and `bedrock` symmetrically, with automatic failover and `$0/month` SSM Parameter Store `SecureString` key storage.
- **Externalized AI system prompt** (`artifacts/templates/prompts/verify_system.txt`): Allows live prompt updates via `./scripts/sync_artifacts.sh <EventsBucketName>` without redeploying SAM.
- **Cross-platform local launchers** (`local/start.bat`, `local/start.sh`) and `.env` auto-loading in `local/app.py`.
- **Git commit & changelog conventions** in `AGENTS.md` (Section 7) and this `CHANGELOG.md`.

### Changed
- **Reason-first AI JSON schema** (`artifacts/templates/prompts/verify_system.txt` & `cloud/src/verify/app.py`): Prompt now asks the model to write `"reason"` before `"is_fall"` and `"confidence"` to improve consistency *(run `./scripts/sync_artifacts.sh <EventsBucketName>` if you already synced `artifacts/` to S3)*.
- **AI output parsing & token budget** (`cloud/src/verify/app.py`): Increased `max_tokens` / `maxTokens` to `1024`, hardened JSON extraction, and added safe snippet logging for unparseable responses.
- **Default notification language**: Switched default alerts, confirmation page, and weekly digests to English.

### Fixed
- **Twilio configuration & trial handling** (`cloud/src/config/app.py`, `cloud/src/escalate/app.py`): Added `AC...` Account SID and whitespace validation in `/admin/ai`, plus clearer error reporting and Twilio trial TwiML restriction handling *(requires `sam build && sam deploy`)*.
- **SAM template deployment** (`cloud/template.yaml`): Fixed circular dependency and `PublicAccessBlock` typo.
