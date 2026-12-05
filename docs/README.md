# OpenFallGuard Documentation

**English** | [中文](README.zh-CN.md)

> **Disclaimer**: OpenFallGuard is an auxiliary home safety prototype only — **NOT a medical device**, and must never replace professional care or emergency services (911).

Practical, step-by-step How-To guides for setting up and running OpenFallGuard.

## Guides

| Guide | What it covers |
|---|---|
| [Browser-Based AWS Cloud Deployment via CloudFormation](cloudformation-deploy.md) | Deploy the cloud stack in the AWS web console using one template file (`cloud/cloudformation.yaml`) — no CLI tools needed for AWS setup, works in any region, and includes built-in cleanup on stack deletion. |

## References

- [Main README](../README.md) — Architecture overview, monthly cost (~US$1–2), and quickstart.
- [Artifacts Guide](../artifacts/README.md) — Customize AI prompts, alert/HTML email templates, weekly digests, local screening rules (`artifacts/rules/local_screening.json`), and AI reference photos.
- [AI Reference Images Guide](../artifacts/reference_images/README.md) — How to add room baseline photos and manage false-positive feedback images.
- [Contributing Guide](../CONTRIBUTING.md) — Developer setup, SAM CLI deploy, unit tests, and PR guidelines.
- [Changelog](../CHANGELOG.md) — Notable changes and upgrade notes.
