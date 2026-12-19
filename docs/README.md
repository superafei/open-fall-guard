# OpenFallGuard Documentation

**English** | [中文](README.zh-CN.md)

> **Disclaimer**: OpenFallGuard is an auxiliary home safety prototype only — **NOT a medical device**, and must never replace professional care or emergency services (911).

Practical, step-by-step How-To guides for setting up and running OpenFallGuard.

## Guides

| Guide | What it covers |
|---|---|
| [Browser-Based AWS Cloud Deployment via CloudFormation](cloudformation-deploy.md) | Deploy the cloud stack in the AWS web console using one release template (`openfallguard-cloudformation.yaml`) — no CLI tools needed for AWS setup, works in any region, and includes built-in cleanup on stack deletion. |
| [Notification & Escalation Channels Setup Guide](channels-setup.md) | Step-by-step setup for Gmail / 163 / QQ / iCloud SMTP rich HTML email, AWS SNS fallback, Telegram family group, Twilio Voice (Canada / North America), Pushover Emergency, and AWS Voice. |
| [Edge Python / Docker & RTSP Camera Setup Guide](home-box-setup.md) | Enabling RTSP on Tapo / Reolink cameras, blocking camera internet access on your router, running the pre-built multi-arch GHCR Docker image (or `edge/python/start.sh`), offline video testing, and troubleshooting. |
| [Spare Android Phone Edge Setup & Validation Guide](android-edge-setup.md) | Running OpenFallGuard on a spare Android phone (`edge/android/`) instead of a Raspberry Pi / mini PC — Phase 0 quick validation checklist, OEM battery keep-alive, thermal guard, and Paste `.env` setup. |

## References

- [Main README](../README.md) — Architecture overview, monthly cost (~US$1–2), and quickstart.
- [Artifacts Guide](../artifacts/README.md) — Customize AI prompts, alert/HTML email templates, weekly digests, local screening rules (`artifacts/rules/local_screening.json`), and AI reference photos.
- [AI Reference Images Guide](../artifacts/reference_images/README.md) — How to add room baseline photos and manage false-positive feedback images.
- [Contributing Guide](../CONTRIBUTING.md) — Developer setup, SAM CLI deploy, unit tests, and PR guidelines.
- [Changelog](../CHANGELOG.md) — Notable changes and upgrade notes.
