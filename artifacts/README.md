# OpenFallGuard Artifacts (Templates & AI Reference Images)

**English** | [中文](README.zh-CN.md)

This folder keeps all user-editable **alert templates**, **rich HTML email templates**, **weekly health digest templates**, **AI system prompts**, and **AI reference photos** in one place so you can customize them for your family without touching any code.

## Folder Structure

```text
artifacts/
├── rules/
│   └── local_screening.json            # Local home box screening thresholds (defaults + per-device overrides)
├── templates/
│   ├── prompts/                        # Cloud AI system prompt (live-reloaded, no redeploy needed)
│   │   └── verify_system.txt           # Fall-verification System Prompt (keep the JSON output schema)
│   ├── alerts/                         # Plain-text alert, voice script & notice templates
│   │   ├── fall_alert.txt              # Initial fall alert (AWS SNS / Telegram / Webhook)
│   │   ├── escalation_voice.txt        # Automated phone call script (AWS Voice / Twilio)
│   │   ├── escalation_fallback.txt     # Urgent fallback email when no phone/Pushover is configured
│   │   ├── offline_alert.txt           # Home box offline notice
│   │   └── recovery_alert.txt          # Home box back online notice
│   ├── emails/                         # Rich HTML email templates (used when SMTP is configured)
│   │   ├── fall_alert.html             # Fall alert card with inline CID snapshot photos
│   │   ├── escalation_fallback.html    # Urgent unacknowledged escalation fallback HTML email
│   │   ├── offline_alert.html          # Home box offline HTML email
│   │   ├── recovery_alert.html         # Home box back online HTML email
│   │   └── weekly_digest.html          # Color-coded weekly health digest HTML email
│   └── weekly_digest/                  # Selectable plain-text weekly digest templates
│       ├── concise.txt                 # Concise summary (default)
│       ├── warm_family.txt             # Warm family check-in
│       └── detailed_metrics.txt        # Detailed metrics & system report
└── reference_images/                   # Normal room & false-positive reference photos (auto-included in AI calls)
    ├── shared/                         # Shared across all cameras (e.g., pets, rugs)
    ├── <device_id>/                    # Room-specific normal baselines, e.g., living-room-01/
    └── false-positives/<device_id>/    # Auto-archived here when you click "False Positive" on the ack page
```

> See [reference_images/README.md](reference_images/README.md) for guidelines on adding room reference photos.

## Sync to the Cloud (One Command)

After editing any template or adding room reference photos, sync them to S3:

- **macOS / Linux**:
  ```bash
  ./scripts/sync_artifacts.sh <YourEventsBucketName>
  ```
- **Windows (PowerShell)**:
  ```powershell
  aws s3 sync artifacts s3://<YourEventsBucketName>/artifacts --region ca-central-1 --exclude "*README*.md"
  ```

Cloud Lambdas automatically prefer custom files in `s3://<EventsBucketName>/artifacts/` (**active immediately, no `sam deploy` needed**). If you have not synced a file yet, the system falls back seamlessly to its built-in default template.

## Switching the Weekly Health Digest Format

Open your **`/admin/ai`** Settings page → **Section 3 (Weekly Health Digest)** and pick from the dropdown (or set `WeeklyDigestTemplate` during deploy):

- `concise` (default): Concise Summary
- `warm_family`: Warm Family Check-in
- `detailed_metrics`: Detailed Metrics & System Report
- `off`: Disabled (Off)
- Or any custom `.txt` file you add under `artifacts/templates/weekly_digest/` (for example, `my_style.txt` → set `WeeklyDigestTemplate=my_style`).
