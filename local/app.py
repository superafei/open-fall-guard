import logging
import os
import time
import cv2
import boto3
from ultralytics import YOLO

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

RTSP_URL = os.environ.get("RTSP_URL", "0")
S3_BUCKET = os.environ["S3_BUCKET"]
DEVICE_ID = os.environ.get("DEVICE_ID", "living-room-01")
AWS_REGION = os.environ.get("AWS_REGION", "ca-central-1")
MODEL_PATH = os.environ.get("YOLO_MODEL", "yolo11n.pt")

ASPECT_RATIO_THRESHOLD = float(os.environ.get("ASPECT_RATIO_THRESHOLD", "1.15"))
DWELL_SECONDS = float(os.environ.get("DWELL_SECONDS", "3.0"))
COOLDOWN_SECONDS = float(os.environ.get("COOLDOWN_SECONDS", "30.0"))
SAMPLE_FPS = float(os.environ.get("SAMPLE_FPS", "3.0"))


def encode_jpeg(frame, max_width: int = 640, quality: int = 75) -> bytes:
    h, w = frame.shape[:2]
    if w > max_width:
        scale = max_width / float(w)
        frame = cv2.resize(frame, (max_width, int(h * scale)))
    ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise RuntimeError("Failed to JPEG-encode frame")
    return buf.tobytes()


def upload_snapshot(s3_client, frame) -> str:
    ts = int(time.time())
    key = f"events/{DEVICE_ID}/{ts}.jpg"
    jpeg_bytes = encode_jpeg(frame)
    s3_client.put_object(
        Bucket=S3_BUCKET,
        Key=key,
        Body=jpeg_bytes,
        ContentType="image/jpeg",
    )
    logging.info("Uploaded suspected fall snapshot to s3://%s/%s (%d bytes)", S3_BUCKET, key, len(jpeg_bytes))
    return key


def main():
    source = int(RTSP_URL) if RTSP_URL.isdigit() else RTSP_URL
    model = YOLO(MODEL_PATH)
    s3_client = boto3.client("s3", region_name=AWS_REGION)

    cap = cv2.VideoCapture(source)
    if not cap.isOpened():
        raise RuntimeError(f"Unable to open video source: {RTSP_URL}")

    logging.info("Home watcher started for device_id=%s source=%s", DEVICE_ID, RTSP_URL)
    fall_start_ts = None
    last_upload_ts = 0.0
    frame_interval = 1.0 / max(SAMPLE_FPS, 0.5)

    try:
        while True:
            loop_start = time.time()
            ok, frame = cap.read()
            if not ok:
                logging.warning("Frame read failed; retrying in 2s...")
                time.sleep(2)
                cap.open(source)
                continue

            results = model.predict(frame, classes=[0], conf=0.45, verbose=False)
            suspected_horizontal = False

            for r in results:
                for box in r.boxes:
                    x1, y1, x2, y2 = box.xyxy[0].tolist()
                    w = max(x2 - x1, 1.0)
                    h = max(y2 - y1, 1.0)
                    if (w / h) >= ASPECT_RATIO_THRESHOLD:
                        suspected_horizontal = True
                        break

            now = time.time()
            if suspected_horizontal:
                if fall_start_ts is None:
                    fall_start_ts = now
                elif (now - fall_start_ts) >= DWELL_SECONDS and (now - last_upload_ts) >= COOLDOWN_SECONDS:
                    upload_snapshot(s3_client, frame)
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
