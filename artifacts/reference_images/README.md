# AI Reference Images (`artifacts/reference_images/`)

**English** | [中文](README.zh-CN.md)

Place photos here that help the cloud AI distinguish **normal everyday home scenes** from a **real fall** (supports `.jpg`, `.jpeg`, `.png`). Every cloud AI verification call (both OpenAI-compatible APIs and Amazon Bedrock) automatically includes matching reference images.

## Recommended Folder Layout

- `shared/`: Reference photos shared across all cameras (for example, family pets, dark rugs, or low furniture).
- `<device_id>/`: Normal baseline photos for a specific room (for example, `living-room-01/sofa-normal.jpg`, `living-room-01/empty-floor.jpg`).
- `false-positives/<device_id>/`: When you click **False Positive** on the alert confirmation page and confirm authorization, the system automatically archives that snapshot into this folder in S3 so future AI prompts learn to ignore similar scenes. You can delete any image from S3 anytime.

## Upload to the Cloud

- **macOS / Linux**:
  ```bash
  ./scripts/sync_artifacts.sh <YourEventsBucketName>
  ```
- **Windows (PowerShell)**:
  ```powershell
  aws s3 sync artifacts s3://<YourEventsBucketName>/artifacts --region ca-central-1 --exclude "*README*.md"
  ```

> Tip: 2–4 representative photos per room is plenty. By default, the system attaches up to 4 reference images per AI call (prioritizing recent authorized false positives for that room, then room baselines, then `shared/`) to keep response times fast and monthly cost around US$1–2.
