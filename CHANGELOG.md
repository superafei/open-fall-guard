# Changelog

All notable changes to **OpenFallGuard** will be documented in this file.

## [Unreleased]

### Added
- **Container security scanning & supply-chain attestations**: Added Trivy vulnerability and secret scanning to CI and Release workflows with Actions Summary tables, GitHub Security SARIF upload, a blocking gate on fixable `CRITICAL` findings, and SBOM/provenance attestations for GHCR releases.

### Changed
- **Renamed `local/` to `edge/` & modernized path-filtered CI**: Renamed the on-premises Python/Docker edge watcher directory from `local/` to `edge/` (and unit tests from `tests/local/` to `tests/edge/`), and updated `.github/workflows/ci.yml` to run path-filtered checks on pull requests and manual dispatch with a single `CI Gate` job *(Docker GHCR image name `ghcr.io/superafei/open-fall-guard-local` and `artifacts/rules/local_screening.json` remain unchanged for backward compatibility; source contributors should update paths to `edge/.env`)*.

## [0.1.0] - 2026-12-07

Initial public release.

### Added
- **Browser CloudFormation deployment**: Single-file template with pre-created upload-only IAM account, streamlined 5-item outputs, and built-in cleanup on stack delete.
- **Lightweight ONNX Runtime home box**: Local RTSP screening (`yolov10n.onnx`, ~9 MB), 3-frame burst upload, externalized screening rules, CLI test modes (`--self-test`, `--test-image`, `--test-video`), and slim multi-stage Python 3.12 Docker image.
- **Cloud AI verification & failover**: Support for any OpenAI-compatible vision API and Amazon Bedrock with optional backup failover, automatic room reference image loading, and immediate deletion of non-fall snapshots.
- **Web settings UI (`/admin/ai`)**: Password-protected configuration stored encrypted in AWS SSM Parameter Store (Standard Tier, US$0/month) with live reload and built-in channel test buttons.
- **Instant alerts & 2-minute escalation**: Channel 1 alerts via SMTP rich HTML email (with inline photos and AWS SNS fallback), AWS SNS, Telegram, or Pushover Normal; bot-safe confirmation page (`Confirm` / `False Positive`); Channel 2 escalation via Twilio Voice, AWS Voice, or Pushover Emergency with backup contact support.
- **Heartbeat monitoring & weekly health digest**: Offline home-box alerts and Sunday health summaries with service/billing checks.
- **CI & automated Releases**: GitHub Actions workflows for unit tests, template checks, tag-pinned CloudFormation release artifacts, and multi-arch (`amd64`/`arm64`) GHCR home-box images.