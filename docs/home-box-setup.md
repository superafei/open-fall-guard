# Home Box & RTSP Camera Setup Guide

**English** | [中文](home-box-setup.zh-CN.md)

> **Disclaimer**: OpenFallGuard is an auxiliary home safety prototype only — **NOT a medical device**, and must never replace professional care or emergency services (911).

Your home box (a small N100 mini PC, Raspberry Pi 5, or spare Linux/macOS machine) watches your home camera over your local network using a lightweight **~9 MB ONNX model (`yolov10n.onnx`)**. Video never leaves your home LAN — only 3 short snapshot frames are uploaded when a possible fall is detected.

---

## 1. Prepare Your RTSP Camera (and Block Its Internet Access)

Any inexpensive plugged-in night-vision camera that supports **RTSP** works well. Two popular family-friendly choices:

### TP-Link Tapo (e.g., C110 / C200 / C210)
1. Set up the camera in the Tapo app on your home Wi-Fi.
2. Open the camera → **Device Settings → Advanced Settings → Camera Account**, and create a local username & password (this is separate from your TP-Link cloud login).
3. Note the camera's local IP address under **Device Info** (e.g., `192.168.1.50`), and optionally assign it a **DHCP reservation (static LAN IP)** in your home router so its IP never changes.
4. Your RTSP URL is:
   - Main stream (HD): `rtsp://<username>:<password>@192.168.1.50:554/stream1`
   - Sub stream (lighter CPU): `rtsp://<username>:<password>@192.168.1.50:554/stream2`

<!-- SCREENSHOT: docs/images/camera-rtsp-settings.png -->

### Reolink (e.g., E1 Pro / E1 Zoom / RLC series)
1. In the Reolink app or web UI, go to **Settings → Network → Advanced → Server Settings** and enable **RTSP** (port `554`).
2. Assign a static LAN IP on your router (e.g., `192.168.1.51`).
3. Your RTSP URL is:
   - Main stream: `rtsp://<username>:<password>@192.168.1.51:554/h264Preview_01_main`
   - Sub stream: `rtsp://<username>:<password>@192.168.1.51:554/h264Preview_01_sub`

### Privacy Best Practice: Block the Camera From the Internet
Once RTSP is enabled, open your home router admin page (Parental Controls / Access Control / Firewall) and **block WAN / internet access for the camera's MAC or IP address**. The camera can still stream RTSP to your home box on LAN while being completely isolated from external clouds.

---

## 2. Create Your `.env` File (6 Required Lines)

Download the template on your home box and fill in the top 6 lines:

```bash
curl -fsSL https://raw.githubusercontent.com/superafei/open-fall-guard/main/edge/python/.env.example -o .env
nano .env
```

Fill in:
```dotenv
RTSP_URL=rtsp://camera-user:camera-password@192.168.1.50:554/stream1
S3_BUCKET=<EventsBucketName from CloudFormation Outputs>
DEVICE_ID=living-room-01
AWS_REGION=ca-central-1
AWS_ACCESS_KEY_ID=<credential created via CloudFormation Step3 link>
AWS_SECRET_ACCESS_KEY=<credential created via CloudFormation Step3 link>
```

> Make sure **`AWS_REGION`** matches the exact AWS region where you deployed your CloudFormation stack (e.g., `ca-central-1`, `us-west-2`, `us-east-1`).

---

## 3. Start the Home Box

### Option A: Pre-Built Multi-Arch Docker Image *(Recommended)*
Works on both **x86_64 (`linux/amd64`, N100 mini PC)** and **ARM64 (`linux/arm64`, Raspberry Pi 5 / Apple Silicon)** with the ~9 MB `yolov10n.onnx` model already bundled — no `git clone` or local `docker build` needed:

```bash
docker run -d \
  --name openfallguard-local \
  --restart unless-stopped \
  --log-opt max-size=10m \
  --log-opt max-file=3 \
  --env-file .env \
  ghcr.io/superafei/open-fall-guard-local:latest
```

Check that it connected to your camera cleanly:
```bash
docker logs -f openfallguard-local
```
You should see:
```text
[INFO] RTSP stream opened using transport=tcp
[INFO] Home watcher started for device_id=living-room-01 source=rtsp://***@192.168.1.50:554/stream1 model=yolov10n.onnx burst_frames=3 interval=1.5s
```

<!-- SCREENSHOT: docs/images/home-box-running-logs.png -->

#### Updating the Docker Container to a Newer Version
```bash
docker pull ghcr.io/superafei/open-fall-guard-local:latest
docker rm -f openfallguard-local
docker run -d --name openfallguard-local --restart unless-stopped \
  --log-opt max-size=10m --log-opt max-file=3 \
  --env-file .env \
  ghcr.io/superafei/open-fall-guard-local:latest
```

### Option B: Native Python (Linux / macOS / WSL)
If you prefer running directly without Docker (after cloning the repository):

```bash
cd edge/python
cp .env.example .env
# Edit .env with your 6 required lines
./start.sh
```
*(On macOS, run `caffeinate -s ./start.sh` to prevent sleep while monitoring.)*

---

## 4. Testing Without a Hardware Camera

You can verify local screening and the full cloud pipeline using any local test video or photo:

```bash
cd local
# Benchmark local CPU latency and verify ONNX model
./start.sh --self-test

# Test locally on a sample video clip (no cloud upload)
./start.sh --test-video sample_fall.mp4 --save-dir /tmp/debug

# Trigger the full cloud pipeline (uploads 3-frame burst when triggered)
./start.sh --test-video sample_fall.mp4 --upload
```

---

## 5. Common Troubleshooting

| Symptom | Cause & Fix |
|---|---|
| `Unable to open video source` | Verify the camera IP, RTSP username/password (URL-encode special characters like `@` as `%40`), and confirm the home box is on the same LAN/VLAN as the camera. |
| `method SETUP failed: 461 (Unsupported transport)` followed by `RTSP stream opened using transport=udp` | Normal automatic fallback! Your RTSP server/camera rejected TCP, so OpenFallGuard switched to UDP automatically. Real Tapo/Reolink cameras support TCP natively. |
| `S3_BUCKET environment variable is required` | Make sure your `.env` uses `S3_BUCKET=...` (not `EVENTS_BUCKET`) and that `--env-file .env` points to the right file. |
| `AccessDenied` when uploading | Confirm you created the credential on the pre-created `Step3` IAM user (`HomeDeviceUser`) and that `AWS_REGION` and `S3_BUCKET` match your CloudFormation stack. |
| Too many false triggers from a bed or sofa | Add normal room photos (e.g., someone resting on the sofa) to `artifacts/reference_images/<device_id>/` or tap **False Positive** on the confirmation page. See [`artifacts/reference_images/README.md`](../artifacts/reference_images/README.md). |
