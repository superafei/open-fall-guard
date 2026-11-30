from collections import deque
import logging
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.request

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

MAX_BURST_FRAMES = 5
BUFFER_CAPTURE_INTERVAL_SECONDS = 0.5


def load_dotenv_file(dotenv_path=None) -> int:
    """Load KEY=VALUE pairs from a .env file without overriding existing environment variables."""
    candidates = []
    if dotenv_path is not None:
        candidates.append(Path(dotenv_path))
    else:
        candidates.append(Path(__file__).resolve().parent / ".env")
        cwd_env = Path.cwd() / ".env"
        if cwd_env != candidates[0]:
            candidates.append(cwd_env)

    target = next((p for p in candidates if p.is_file()), None)
    if target is None:
        return 0

    loaded = 0
    for raw_line in target.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key not in os.environ:
            os.environ[key] = value
            loaded += 1
    return loaded


def load_config(dotenv_path=None) -> dict:
    load_dotenv_file(dotenv_path=dotenv_path)
    return {
        "rtsp_url": os.environ.get("RTSP_URL", "0"),
        "s3_bucket": os.environ.get("S3_BUCKET", "").strip(),
        "device_id": os.environ.get("DEVICE_ID", "living-room-01").strip() or "living-room-01",
        "aws_region": os.environ.get("AWS_REGION", "ca-central-1").strip() or "ca-central-1",
        "model_path": os.environ.get("YOLO_MODEL", "yolo11n.pt").strip() or "yolo11n.pt",
        "aspect_ratio_threshold": float(os.environ.get("ASPECT_RATIO_THRESHOLD", "1.15")),
        "dwell_seconds": float(os.environ.get("DWELL_SECONDS", "3.0")),
        "cooldown_seconds": float(os.environ.get("COOLDOWN_SECONDS", "30.0")),
        "sample_fps": float(os.environ.get("SAMPLE_FPS", "3.0")),
        "burst_frames": max(1, min(MAX_BURST_FRAMES, int(os.environ.get("BURST_FRAMES", "3")))),
        "burst_interval_seconds": max(0.5, float(os.environ.get("BURST_INTERVAL_SECONDS", "1.5"))),
        "heartbeat_api_base_url": os.environ.get("HEARTBEAT_API_BASE_URL", "").strip(),
        "heartbeat_api_key": os.environ.get("HEARTBEAT_API_KEY", "").strip(),
        "heartbeat_interval_seconds": max(60.0, float(os.environ.get("HEARTBEAT_INTERVAL_SECONDS", "900"))),
    }


def mask_rtsp_url(url: str) -> str:
    return re.sub(r"(rtsp://)([^:@/]+:[^@/]*@)", r"\1***@", str(url))


def encode_jpeg(frame, max_width: int = 640, quality: int = 75) -> bytes:
    import cv2

    h, w = frame.shape[:2]
    if w > max_width:
        scale = max_width / float(w)
        frame = cv2.resize(frame, (max_width, int(h * scale)))
    ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise RuntimeError("Failed to JPEG-encode frame")
    return buf.tobytes()


def select_burst_frames(
    history: list,
    latest_ts: float,
    latest_jpeg: bytes,
    burst_frames: int = 3,
    burst_interval_seconds: float = 1.5,
) -> list:
    """Pick up to `burst_frames` chronological JPEG payloads spaced ~`burst_interval_seconds` apart."""
    count = max(1, min(MAX_BURST_FRAMES, int(burst_frames)))
    if count == 1 or not history:
        return [latest_jpeg]

    candidates = [(float(ts), data) for ts, data in history if float(ts) < latest_ts]
    if not candidates:
        return [latest_jpeg]

    selected_indices = []
    used = set()
    # Select earlier slots from oldest to newest before latest_ts
    for slot in range(count - 1):
        target_ts = latest_ts - (count - 1 - slot) * burst_interval_seconds
        best_idx = None
        best_diff = None
        for idx, (ts, _) in enumerate(candidates):
            if idx in used:
                continue
            diff = abs(ts - target_ts)
            if best_diff is None or diff < best_diff:
                best_diff = diff
                best_idx = idx
        if best_idx is not None:
            used.add(best_idx)
            selected_indices.append(best_idx)

    selected_indices.sort()
    frames = [candidates[idx][1] for idx in selected_indices]
    frames.append(latest_jpeg)
    return frames


def upload_burst(
    s3_client,
    bucket: str,
    device_id: str,
    jpeg_frames: list,
    burst_interval_seconds: float = 1.5,
    ts: int = None,
) -> list:
    """Upload 1 or more JPEG frames so S3 `.jpg` trigger fires once after all earlier `.jpeg` frames exist."""
    if not jpeg_frames:
        raise ValueError("jpeg_frames must not be empty")

    epoch = int(time.time()) if ts is None else int(ts)

    if len(jpeg_frames) == 1:
        key = f"events/{device_id}/{epoch}.jpg"
        s3_client.put_object(
            Bucket=bucket,
            Key=key,
            Body=jpeg_frames[0],
            ContentType="image/jpeg",
        )
        logging.info("Uploaded suspected fall snapshot to s3://%s/%s (%d bytes)", bucket, key, len(jpeg_frames[0]))
        return [key]

    earlier_keys = []
    for idx, frame_bytes in enumerate(jpeg_frames[:-1], start=1):
        earlier_key = f"events/{device_id}/{epoch}_{idx}.jpeg"
        s3_client.put_object(
            Bucket=bucket,
            Key=earlier_key,
            Body=frame_bytes,
            ContentType="image/jpeg",
        )
        earlier_keys.append(earlier_key)

    final_key = f"events/{device_id}/{epoch}_{len(jpeg_frames)}.jpg"
    s3_client.put_object(
        Bucket=bucket,
        Key=final_key,
        Body=jpeg_frames[-1],
        ContentType="image/jpeg",
        Metadata={
            "burst-keys": ",".join(earlier_keys),
            "burst-interval-seconds": f"{burst_interval_seconds:.2f}".rstrip("0").rstrip("."),
        },
    )
    all_keys = earlier_keys + [final_key]
    total_bytes = sum(len(b) for b in jpeg_frames)
    logging.info(
        "Uploaded %d-frame burst to s3://%s/%s (%d bytes total)",
        len(all_keys),
        bucket,
        final_key,
        total_bytes,
    )
    return all_keys


def send_heartbeat(
    api_base_url: str,
    api_key: str,
    device_id: str,
    timeout: float = 5.0,
    opener=None,
) -> bool:
    """Send an authenticated heartbeat ping to the cloud API. Never logs the API key."""
    if not api_base_url or not api_key:
        return False

    base = api_base_url.rstrip("/")
    url = base if base.endswith(f"/{device_id}") else f"{base}/{device_id}"
    req = urllib.request.Request(
        url,
        data=b"{}",
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Heartbeat-Key": api_key,
        },
    )
    open_fn = opener or urllib.request.urlopen
    try:
        with open_fn(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            if 200 <= status < 300:
                logging.info("Heartbeat sent for device_id=%s", device_id)
                return True
            logging.warning("Heartbeat returned HTTP %s for device_id=%s", status, device_id)
            return False
    except (urllib.error.URLError, OSError, ValueError) as exc:
        logging.warning("Heartbeat request failed for device_id=%s: %s", device_id, exc)
        return False


def main():
    import boto3
    import cv2
    from ultralytics import YOLO

    cfg = load_config()
    if not cfg["s3_bucket"]:
        raise RuntimeError("S3_BUCKET environment variable is required")

    source = int(cfg["rtsp_url"]) if cfg["rtsp_url"].isdigit() else cfg["rtsp_url"]
    model = YOLO(cfg["model_path"])
    s3_client = boto3.client("s3", region_name=cfg["aws_region"])

    cap = cv2.VideoCapture(source)
    if not cap.isOpened():
        raise RuntimeError(f"Unable to open video source: {mask_rtsp_url(cfg['rtsp_url'])}")

    logging.info(
        "Home watcher started for device_id=%s source=%s burst_frames=%d interval=%.1fs",
        cfg["device_id"],
        mask_rtsp_url(cfg["rtsp_url"]),
        cfg["burst_frames"],
        cfg["burst_interval_seconds"],
    )

    fall_start_ts = None
    last_upload_ts = 0.0
    last_buffer_ts = 0.0
    last_heartbeat_ts = 0.0
    frame_interval = 1.0 / max(cfg["sample_fps"], 0.5)
    history_window = max(cfg["burst_interval_seconds"] * (cfg["burst_frames"] + 1), 10.0)
    frame_history = deque()

    if cfg["heartbeat_api_base_url"] and cfg["heartbeat_api_key"]:
        send_heartbeat(cfg["heartbeat_api_base_url"], cfg["heartbeat_api_key"], cfg["device_id"])
        last_heartbeat_ts = time.time()

    try:
        while True:
            loop_start = time.time()

            if (
                cfg["heartbeat_api_base_url"]
                and cfg["heartbeat_api_key"]
                and (loop_start - last_heartbeat_ts) >= cfg["heartbeat_interval_seconds"]
            ):
                send_heartbeat(cfg["heartbeat_api_base_url"], cfg["heartbeat_api_key"], cfg["device_id"])
                last_heartbeat_ts = loop_start

            ok, frame = cap.read()
            if not ok:
                logging.warning("Frame read failed; retrying in 2s...")
                time.sleep(2)
                cap.open(source)
                continue

            now = time.time()
            if cfg["burst_frames"] > 1 and (now - last_buffer_ts) >= BUFFER_CAPTURE_INTERVAL_SECONDS:
                frame_history.append((now, encode_jpeg(frame)))
                last_buffer_ts = now
                cutoff = now - history_window
                while frame_history and frame_history[0][0] < cutoff:
                    frame_history.popleft()

            results = model.predict(frame, classes=[0], conf=0.45, verbose=False)
            suspected_horizontal = False

            for r in results:
                for box in r.boxes:
                    x1, y1, x2, y2 = box.xyxy[0].tolist()
                    w = max(x2 - x1, 1.0)
                    h = max(y2 - y1, 1.0)
                    if (w / h) >= cfg["aspect_ratio_threshold"]:
                        suspected_horizontal = True
                        break

            if suspected_horizontal:
                if fall_start_ts is None:
                    fall_start_ts = now
                elif (now - fall_start_ts) >= cfg["dwell_seconds"] and (now - last_upload_ts) >= cfg["cooldown_seconds"]:
                    latest_jpeg = encode_jpeg(frame)
                    burst = select_burst_frames(
                        list(frame_history),
                        now,
                        latest_jpeg,
                        burst_frames=cfg["burst_frames"],
                        burst_interval_seconds=cfg["burst_interval_seconds"],
                    )
                    upload_burst(
                        s3_client,
                        cfg["s3_bucket"],
                        cfg["device_id"],
                        burst,
                        burst_interval_seconds=cfg["burst_interval_seconds"],
                        ts=int(now),
                    )
                    last_upload_ts = now
                    fall_start_ts = None
            else:
                fall_start_ts = None

            elapsed = time.time() - loop_start
            if elapsed < frame_interval:
                time.sleep(frame_interval - elapsed)
    finally:
        cap.release()


if __name__ == "__main__":
    main()
