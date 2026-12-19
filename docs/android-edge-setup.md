# Spare Android Phone Edge Setup & Quick Validation Guide

**English** | [中文](android-edge-setup.zh-CN.md)

> **Disclaimer**: OpenFallGuard is an **auxiliary home safety prototype**, **NOT a medical device**. It cannot guarantee 100% detection accuracy or zero missed alerts, and must **never** replace professional medical care, human supervision, or emergency services (911).

Instead of buying a Raspberry Pi 5 or N100 mini PC, you can repurpose a **spare Android phone** as your OpenFallGuard home box. The phone stays on your home Wi-Fi, pulls your camera's local RTSP sub-stream, runs the ~9 MB `yolov10n.onnx` model on-device, and uploads 3-frame bursts & heartbeats to the exact same AWS CloudFormation stack — **$0/month extra cloud cost**.

---

## 1. Recommended Spare Phone Specs

| Item | Minimum | Recommended |
|---|---|---|
| Android Version | Android 8.0 (API 26) | Android 10–14 (`arm64-v8a`) |
| CPU / RAM | 64-bit ARM, 3 GB RAM | Snapdragon 6xx/7xx/8xx or equivalent, 4 GB+ RAM |
| Network | 2.4 GHz / 5 GHz Wi-Fi on same LAN as camera | 5 GHz Wi-Fi or USB-C Ethernet adapter |
| Power Safety | Standard 5V/1A–2A charger, well-ventilated spot | Enable OEM **80% battery charge limit** (Samsung Protect Battery / Pixel Adaptive Charging) or smart plug schedule to prevent battery swelling during 24/7 operation |

> **Tip (Sub-stream matters!)**: Point the phone at your camera's **sub-stream** (e.g., Tapo `.../stream2`, 640×360 or 720p) instead of the 2K/4K main stream. This cuts Wi-Fi bandwidth, decoding heat, and CPU load dramatically while keeping YOLO accuracy identical.

---

## 2. Phase 0: Quick Validation Before Long-Term Deployment (Go / No-Go)

Before relying on a spare phone 24/7, run a fast feasibility check on the actual device you plan to use.

### Path A (Fastest): Install the Native Debug APK
1. Build `edge/android/app/build/outputs/apk/debug/app-debug.apk` in Android Studio (or download the `openfallguard-edge-debug-apk` artifact from GitHub Actions CI) and install it on your spare phone.
2. Open **Tuning → Run ONNX Self-Test Benchmark** to measure on-device `yolov10n.onnx` latency.
3. Open **Setup**, paste your `edge/python/.env` (or fill the 6 required fields), and tap **Test RTSP + ONNX** and **Test Heartbeat**.
4. Tap **Dashboard → Start Monitoring**, lock the screen, and run an **overnight (12–24 hour) soak test** while plugged in.

### Path B (Optional 30-Minute Zero-Android-Code Check via Termux)
If you want to verify your spare phone's raw CPU speed and camera RTSP reachability before touching any APK:
1. Install **Termux** from F-Droid (not the outdated Google Play version).
2. Run inside Termux:
   ```bash
   pkg update && pkg install -y proot-distro
   proot-distro install ubuntu
   proot-distro login ubuntu
   ```
3. Inside Ubuntu PRoot, run the existing Python edge watcher (`edge/python/app.py --self-test` and `edge/python/app.py` with your `RTSP_URL`):
   ```bash
   apt update && apt install -y python3 python3-venv python3-pip libgl1 libglib2.0-0
   git clone https://github.com/superafei/open-fall-guard.git
   cd open-fall-guard/edge/python && ./start.sh --self-test
   ```
   *(Termux proves raw SoC speed & RTSP reachability, but does not verify OEM background keep-alive — always run the native APK soak test below before trusting the phone.)*

### Phase 0 Go / No-Go Checklist

| Check | Target (Pass) | Action if Failed |
|---|---|---|
| **ONNX Latency** | ≤ 300 ms/frame (supports 2–3 FPS) | Lower `Sample Rate` to `1.5–2.0 FPS` in **Tuning**, or use a newer spare phone |
| **RTSP Stream** | Connects within 10s (TCP or UDP fallback) and draws person boxes | Verify camera RTSP is enabled & phone is on same LAN; switch to `/stream2` |
| **Overnight Survival** | Still sending 15-min heartbeats after 12–24h with screen locked | Follow OEM battery-exemption steps below (Section 4) |
| **Battery Temperature** | Stays below 42°C while plugged in | Remove thick phone case, place upright in open air, enable `Motion-diff gate`, lower FPS to `2.0` |
| **End-to-End Cloud Test** | Simulated lie-down triggers 3-frame upload → AI check → email/Telegram alert | Check `AWS_ACCESS_KEY_ID`, `EVENTS_BUCKET`, and `/admin/ai` settings |

---

## 3. Daily Setup (5 Minutes)

1. Deploy your AWS cloud stack first using [CloudFormation Deployment Guide](cloudformation-deploy.md) and grab your 6 values from `Step3` (plus optional `HeartbeatApiUrl` and `HeartbeatApiKey`).
2. Open **OpenFallGuard Edge → Setup**.
   - **Shortcut**: Tap **Paste `.env`** and paste your existing `edge/python/.env` block to auto-fill all fields at once.
   - All credentials (`RTSP_URL`, AWS keys, `HEARTBEAT_API_KEY`) are stored locally in Android Keystore `EncryptedSharedPreferences` and never written to logs.
3. Tap **Save Configuration**, then **Test RTSP + ONNX** to verify live frame decoding and bounding boxes.
4. Enable **Auto-start monitoring on phone reboot** if the phone will run unattended.
5. Switch to **Dashboard** and tap **Start Monitoring**.

---

## 4. Preventing Android OEM Process Kills (Critical for 24/7 Stability)

Many Android vendors aggressively kill background apps after a few hours of screen-off time. Before leaving the phone unattended:

1. Tap **Dashboard → Battery Opt.** and select **Unrestricted / Don't optimize** for OpenFallGuard Edge.
2. Apply vendor-specific settings (reference: [dontkillmyapp.com](https://dontkillmyapp.com/)):
   - **Pixel / Stock Android**: App info → App battery usage → **Unrestricted**.
   - **Samsung (One UI)**: Settings → Battery → Background usage limits → add to **Never sleeping apps**; enable **Protect battery (80% cap)**.
   - **Xiaomi / Redmi / POCO (MIUI / HyperOS)**: App info → Battery saver → **No restrictions** + enable **Autostart** + lock app in Recents.
   - **Huawei / Honor / OPPO / OnePlus / vivo**: Disable automatic power management for the app and enable **Allow background activity** & **Auto-launch**.
3. **Enable Heartbeat (`HEARTBEAT_API_URL` + `HEARTBEAT_API_KEY`)**: Even if the phone reboots, loses Wi-Fi, or gets killed by an OS update, your AWS `HeartbeatFunction` will email/message the family after 60 minutes of silence.

---

## 5. Built-In Thermal & Battery Protection

To protect aging lithium batteries on always-plugged-in spare phones, `EdgeWatcherService` automatically monitors battery temperature:
- **< 42°C (`NORMAL`)**: Runs at your configured `SAMPLE_FPS` (default `3.0 FPS`) with the static-room `Motion-diff gate` skipping redundant ONNX calls.
- **≥ 42°C (`THROTTLED`)**: Automatically drops sampling to `1.0 FPS` until cooled below `40°C`.
- **≥ 46°C (`PAUSED`)**: Pauses ONNX inference until cooled below `40°C` and shows a warning in the persistent notification.
