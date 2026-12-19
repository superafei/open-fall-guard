# OpenFallGuard Android Edge Watcher (`edge/android/`)

> **Disclaimer**: OpenFallGuard is an **auxiliary home safety prototype**, **NOT a medical device**. It must never replace professional care, human supervision, or emergency services (911).

A native **Kotlin + Jetpack Compose** Android app that turns a spare Android phone (Android 8.0+ / API 26+, `arm64-v8a`) into an OpenFallGuard home box — pulling LAN RTSP camera streams, running the exact same ~9 MB `yolov10n.onnx` person screening model locally, and uploading 3-frame bursts & heartbeats to your existing OpenFallGuard AWS stack with **zero cloud changes**.

## Architecture

- **RTSP Reader (`vision/Media3RtspSource.kt`)**: AndroidX Media3 ExoPlayer RTSP with audio disabled (privacy + lower CPU), TCP-first with automatic UDP fallback, headless `ImageReader(YUV_420_888)` surface, and exponential-backoff auto-reconnect.
- **Screening Core (`core/`)**: Pure-Kotlin 1:1 port of `edge/python/app.py` (`DwellTracker`, `BurstFrameBuffer`, `YoloOnnxParser` supporting YOLOv10 end-to-end and YOLOv8/11 anchor outputs, `FrameDiffGate` static-room skip, `EnvConfigParser`, `UrlMasker`).
- **ONNX Runtime (`vision/OnnxPersonDetector.kt`, `vision/OnnxModelManager.kt`)**: `onnxruntime-android` (CPU/XNNPACK default, 2–4 threads, optional experimental NNAPI toggle). Loads bundled `assets/yolov10n.onnx` if built with it, or downloads atomically on first run.
- **Cloud Upload & Heartbeat (`cloud/`)**: Lightweight OkHttp + native AWS SigV4 (`S3SigV4Uploader`) uploading `_1.jpeg`, `_2.jpeg`, and finally `_3.jpg` with signed `x-amz-meta-burst-keys` and `x-amz-meta-burst-interval-seconds` headers, plus `HeartbeatClient` (`POST /heartbeat/{device_id}`).
- **24/7 Foreground Service (`service/EdgeWatcherService.kt`)**: `foregroundServiceType="mediaPlayback"`, `PARTIAL_WAKE_LOCK`, `WifiLock`, persistent notification, optional `BOOT_COMPLETED` auto-start, and `BatteryThermalGuard` (throttle at 42°C, pause at 46°C, resume below 40°C).
- **Encrypted Storage (`storage/SecureConfigStore.kt`)**: Stores `RTSP_URL`, AWS upload-only IAM keys, and `HEARTBEAT_API_KEY` in Android Keystore `EncryptedSharedPreferences`.

## Building & Testing

### Option A: Android Studio (Recommended)
1. Open the `edge/android/` directory in Android Studio (JDK 17, Android SDK 35).
2. Let Gradle sync using `gradle/wrapper/gradle-wrapper.properties` (Gradle `8.11.1`).
3. Run unit tests (`./gradlew :app:testDebugUnitTest` or via the IDE) or install directly onto a USB-connected spare phone.

### Option B: Command Line (Gradle 8.11.1 + JDK 17 + Android SDK)
```bash
# Run offline pure-JVM unit tests (SigV4 burst contract, DwellTracker, YOLO parser, Heartbeat, etc.)
gradle -p edge/android :app:testDebugUnitTest

# Build Debug APK (downloads yolov10n.onnx on first launch unless edge/python/yolov10n.onnx exists)
gradle -p edge/android :app:assembleDebug

# Optional: bundle yolov10n.onnx (~9 MB) directly into the APK assets during build
gradle -p edge/android :app:assembleDebug -PpreloadModel=true
```

### Option C: Download Pre-Built CI Debug APK
Every push/PR to GitHub runs the `Android Edge Unit Tests & Debug APK Build` CI job and publishes `openfallguard-edge-debug-apk` as a workflow artifact for 7 days — handy if you want to sideload onto a spare phone without installing Android Studio.

## Setup & Phase 0 Validation Guide

- English: [docs/android-edge-setup.md](../../docs/android-edge-setup.md)
- 中文: [docs/android-edge-setup.zh-CN.md](../../docs/android-edge-setup.zh-CN.md)
