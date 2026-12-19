import argparse
from collections import deque
import json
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
PERSON_CLASS_ID = 0
DEFAULT_ONNX_MODEL = "yolov10n.onnx"
DEFAULT_ONNX_MODEL_URL = "https://huggingface.co/onnx-community/yolov10n/resolve/main/onnx/model.onnx"
DEFAULT_SCREENING_RULES = {
    "conf_threshold": 0.3,
    "aspect_ratio_threshold": 1.15,
    "dwell_seconds": 3.0,
    "dwell_grace_seconds": 1.0,
    "cooldown_seconds": 30.0,
    "sample_fps": 3.0,
    "burst_frames": 3,
    "burst_interval_seconds": 1.5,
}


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
        if not value:
            continue
        if key not in os.environ:
            os.environ[key] = value
            loaded += 1
    return loaded


def load_screening_rules(rules_path=None, device_id: str = "") -> tuple:
    """Load local screening rules from artifacts/rules/local_screening.json with built-in fallback."""
    rules = dict(DEFAULT_SCREENING_RULES)
    candidates = []
    explicit = str(rules_path or os.environ.get("RULES_FILE", "")).strip()
    if explicit:
        candidates.append(Path(explicit))
    else:
        edge_dir = Path(__file__).resolve().parent
        candidates.append(edge_dir.parent.parent / "artifacts" / "rules" / "local_screening.json")
        candidates.append(edge_dir.parent / "artifacts" / "rules" / "local_screening.json")
        candidates.append(edge_dir / "local_screening.json")

    target = next((p for p in candidates if p.is_file()), None)
    if target is None:
        return rules, "builtin"

    try:
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        logging.warning("Failed to parse screening rules file %s (%s); using built-in defaults", target, type(exc).__name__)
        return rules, "builtin"

    if isinstance(data, dict):
        defaults_section = data.get("defaults")
        if isinstance(defaults_section, dict):
            for k in DEFAULT_SCREENING_RULES:
                if k in defaults_section and defaults_section[k] is not None:
                    rules[k] = defaults_section[k]
        devices_section = data.get("devices")
        if device_id and isinstance(devices_section, dict):
            dev_overrides = devices_section.get(device_id)
            if isinstance(dev_overrides, dict):
                for k in DEFAULT_SCREENING_RULES:
                    if k in dev_overrides and dev_overrides[k] is not None:
                        rules[k] = dev_overrides[k]
    return rules, str(target)


def _env_or_rule(env_key: str, rules: dict, rule_key: str, caster):
    raw = os.environ.get(env_key, "").strip()
    if raw:
        return caster(raw)
    return caster(rules[rule_key])


def load_config(dotenv_path=None, rules_path=None) -> dict:
    load_dotenv_file(dotenv_path=dotenv_path)
    device_id = os.environ.get("DEVICE_ID", "living-room-01").strip() or "living-room-01"
    rules, rules_source = load_screening_rules(rules_path=rules_path, device_id=device_id)
    return {
        "rtsp_url": os.environ.get("RTSP_URL", "0").strip() or "0",
        "s3_bucket": os.environ.get("S3_BUCKET", "").strip(),
        "device_id": device_id,
        "aws_region": os.environ.get("AWS_REGION", "ca-central-1").strip() or "ca-central-1",
        "model_path": os.environ.get("YOLO_MODEL", DEFAULT_ONNX_MODEL).strip() or DEFAULT_ONNX_MODEL,
        "model_url": os.environ.get("YOLO_MODEL_URL", DEFAULT_ONNX_MODEL_URL).strip() or DEFAULT_ONNX_MODEL_URL,
        "rules_source": rules_source,
        "conf_threshold": _env_or_rule("YOLO_CONF_THRESHOLD", rules, "conf_threshold", float),
        "aspect_ratio_threshold": _env_or_rule("ASPECT_RATIO_THRESHOLD", rules, "aspect_ratio_threshold", float),
        "dwell_seconds": _env_or_rule("DWELL_SECONDS", rules, "dwell_seconds", float),
        "dwell_grace_seconds": max(0.0, _env_or_rule("DWELL_GRACE_SECONDS", rules, "dwell_grace_seconds", float)),
        "cooldown_seconds": _env_or_rule("COOLDOWN_SECONDS", rules, "cooldown_seconds", float),
        "sample_fps": _env_or_rule("SAMPLE_FPS", rules, "sample_fps", float),
        "burst_frames": max(1, min(MAX_BURST_FRAMES, _env_or_rule("BURST_FRAMES", rules, "burst_frames", int))),
        "burst_interval_seconds": max(0.5, _env_or_rule("BURST_INTERVAL_SECONDS", rules, "burst_interval_seconds", float)),
        "debug_save_dir": os.environ.get("DEBUG_SAVE_DIR", "").strip(),
        "heartbeat_api_base_url": os.environ.get("HEARTBEAT_API_BASE_URL", "").strip(),
        "heartbeat_api_key": os.environ.get("HEARTBEAT_API_KEY", "").strip(),
        "heartbeat_interval_seconds": max(60.0, float(os.environ.get("HEARTBEAT_INTERVAL_SECONDS", "900"))),
    }


def mask_rtsp_url(url: str) -> str:
    return re.sub(r"(rtsp://)([^:@/]+:[^@/]*@)", r"\1***@", str(url))


def ensure_onnx_model(
    model_path: str,
    model_url: str = DEFAULT_ONNX_MODEL_URL,
    timeout: float = 60.0,
    opener=None,
) -> Path:
    """Ensure a local .onnx model file exists, downloading atomically on first run if missing."""
    raw = str(model_path or DEFAULT_ONNX_MODEL).strip()
    if raw.lower().endswith(".pt"):
        raise ValueError(
            "OpenFallGuard now uses lightweight ONNX models (.onnx) instead of PyTorch .pt weights. "
            f"Set YOLO_MODEL={DEFAULT_ONNX_MODEL} (or remove YOLO_MODEL from edge/python/.env) to auto-download."
        )

    candidate = Path(raw)
    if candidate.is_file() and candidate.stat().st_size > 0:
        return candidate

    target = candidate if candidate.is_absolute() else (Path(__file__).resolve().parent / candidate)
    if target.is_file() and target.stat().st_size > 0:
        return target

    if not model_url:
        raise FileNotFoundError(f"ONNX model not found at {target} and YOLO_MODEL_URL is empty.")

    target.parent.mkdir(parents=True, exist_ok=True)
    part_path = target.with_suffix(target.suffix + ".part")
    open_fn = opener or urllib.request.urlopen
    logging.info("Downloading lightweight ONNX model to %s ...", target.name)
    req = urllib.request.Request(model_url, headers={"User-Agent": "OpenFallGuard/1.0"})
    total_bytes = 0
    try:
        with open_fn(req, timeout=timeout) as resp, part_path.open("wb") as fh:
            while True:
                chunk = resp.read(1024 * 256)
                if not chunk:
                    break
                fh.write(chunk)
                total_bytes += len(chunk)
        if total_bytes == 0:
            raise RuntimeError("Downloaded ONNX model file was empty.")
        os.replace(part_path, target)
        logging.info("Downloaded ONNX model %s (%.2f MB)", target.name, total_bytes / (1024 * 1024))
        return target
    except Exception as exc:
        try:
            if part_path.exists():
                part_path.unlink()
        except OSError:
            pass
        raise RuntimeError(f"Failed to download ONNX model ({type(exc).__name__}): {exc}") from exc


def letterbox_image(frame, target_size=(640, 640), pad_color=(114, 114, 114)):
    """Resize while preserving aspect ratio and pad symmetrically to target_size (width, height)."""
    import cv2

    target_w, target_h = int(target_size[0]), int(target_size[1])
    orig_h, orig_w = frame.shape[:2]
    ratio = min(target_w / float(orig_w), target_h / float(orig_h))
    new_w = max(1, int(round(orig_w * ratio)))
    new_h = max(1, int(round(orig_h * ratio)))

    resized = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    pad_w = (target_w - new_w) / 2.0
    pad_h = (target_h - new_h) / 2.0
    top = int(round(pad_h - 0.1))
    bottom = int(round(pad_h + 0.1))
    left = int(round(pad_w - 0.1))
    right = int(round(pad_w + 0.1))
    padded = cv2.copyMakeBorder(resized, top, bottom, left, right, cv2.BORDER_CONSTANT, value=pad_color)
    return padded, ratio, float(left), float(top)


def _compute_iou(box_a: tuple, box_b: tuple) -> float:
    ax1, ay1, ax2, ay2 = box_a
    bx1, by1, bx2, by2 = box_b
    ix1 = max(ax1, bx1)
    iy1 = max(ay1, by1)
    ix2 = min(ax2, bx2)
    iy2 = min(ay2, by2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    denom = area_a + area_b - inter
    return (inter / denom) if denom > 0.0 else 0.0


def _nms_boxes(detections: list, iou_threshold: float = 0.45) -> list:
    ordered = sorted(detections, key=lambda d: d["conf"], reverse=True)
    kept = []
    for cand in ordered:
        if all(_compute_iou(cand["xyxy"], prev["xyxy"]) < iou_threshold for prev in kept):
            kept.append(cand)
    return kept


def _finalize_box(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    conf: float,
    orig_w: int,
    orig_h: int,
    input_w: int,
    input_h: int,
    ratio: float,
    pad_x: float,
    pad_y: float,
):
    if max(abs(x1), abs(y1), abs(x2), abs(y2)) <= 1.5:
        x1 *= input_w
        x2 *= input_w
        y1 *= input_h
        y2 *= input_h

    inv_ratio = 1.0 / max(float(ratio), 1e-6)
    ox1 = max(0.0, min(float(orig_w), (x1 - pad_x) * inv_ratio))
    oy1 = max(0.0, min(float(orig_h), (y1 - pad_y) * inv_ratio))
    ox2 = max(0.0, min(float(orig_w), (x2 - pad_x) * inv_ratio))
    oy2 = max(0.0, min(float(orig_h), (y2 - pad_y) * inv_ratio))
    bw = ox2 - ox1
    bh = oy2 - oy1
    if bw <= 1.0 or bh <= 1.0:
        return None
    return {
        "xyxy": (ox1, oy1, ox2, oy2),
        "conf": float(conf),
        "aspect_ratio": bw / bh,
    }


def parse_yolo_onnx_output(
    raw_output,
    orig_shape: tuple,
    input_shape: tuple = (640, 640),
    ratio: float = 1.0,
    pad: tuple = (0.0, 0.0),
    conf_threshold: float = 0.45,
    iou_threshold: float = 0.45,
    person_class_id: int = PERSON_CLASS_ID,
) -> list:
    """Parse YOLO ONNX outputs for both end-to-end [1, N, 6] (YOLOv10) and raw [1, 4+C, N] (YOLOv8/11)."""
    orig_h, orig_w = int(orig_shape[0]), int(orig_shape[1])
    input_h, input_w = int(input_shape[0]), int(input_shape[1])
    pad_x, pad_y = float(pad[0]), float(pad[1])

    # Fast NumPy path when raw_output is an ndarray
    if hasattr(raw_output, "ndim") and hasattr(raw_output, "shape"):
        import numpy as np

        arr = np.asarray(raw_output, dtype=np.float32)
        if arr.ndim == 3 and arr.shape[0] == 1:
            arr = arr[0]
        if arr.ndim != 2 or arr.size == 0:
            return []

        # Layout A: End-to-end NMS-free [N, 6] => [x1, y1, x2, y2, score, class_id]
        if arr.shape[1] == 6:
            mask = (arr[:, 4] >= conf_threshold) & (np.rint(arr[:, 5]).astype(np.int32) == int(person_class_id))
            dets = []
            for row in arr[mask]:
                det = _finalize_box(
                    float(row[0]), float(row[1]), float(row[2]), float(row[3]), float(row[4]),
                    orig_w, orig_h, input_w, input_h, ratio, pad_x, pad_y,
                )
                if det is not None:
                    dets.append(det)
            return sorted(dets, key=lambda d: d["conf"], reverse=True)

        # Layout B: Raw anchors [4+C, N] (e.g. 84x8400) or [N, 4+C]
        if arr.shape[0] < arr.shape[1] and arr.shape[0] >= 5:
            arr = arr.T
        if arr.shape[1] <= 4 + int(person_class_id):
            return []
        class_scores = arr[:, 4:]
        best_cls = np.argmax(class_scores, axis=1)
        best_conf = class_scores[np.arange(arr.shape[0]), best_cls]
        mask = (best_cls == int(person_class_id)) & (best_conf >= conf_threshold)
        dets = []
        for row, score in zip(arr[mask], best_conf[mask]):
            cx, cy, bw, bh = float(row[0]), float(row[1]), float(row[2]), float(row[3])
            det = _finalize_box(
                cx - bw / 2.0, cy - bh / 2.0, cx + bw / 2.0, cy + bh / 2.0, float(score),
                orig_w, orig_h, input_w, input_h, ratio, pad_x, pad_y,
            )
            if det is not None:
                dets.append(det)
        return _nms_boxes(dets, iou_threshold=iou_threshold)

    # Pure-Python fallback (allows zero-dependency unit tests without numpy installed)
    rows = raw_output
    if isinstance(rows, (list, tuple)) and len(rows) == 1 and isinstance(rows[0], (list, tuple)):
        if rows[0] and isinstance(rows[0][0], (list, tuple)):
            rows = rows[0]
    if not rows or not isinstance(rows[0], (list, tuple)):
        return []

    num_rows = len(rows)
    num_cols = len(rows[0])

    if num_cols == 6:
        dets = []
        for row in rows:
            score = float(row[4])
            cls_id = int(round(float(row[5])))
            if score >= conf_threshold and cls_id == int(person_class_id):
                det = _finalize_box(
                    float(row[0]), float(row[1]), float(row[2]), float(row[3]), score,
                    orig_w, orig_h, input_w, input_h, ratio, pad_x, pad_y,
                )
                if det is not None:
                    dets.append(det)
        return sorted(dets, key=lambda d: d["conf"], reverse=True)

    if num_rows < num_cols and num_rows >= 5:
        rows = [[rows[r][c] for r in range(num_rows)] for c in range(num_cols)]
        num_cols = num_rows

    if num_cols <= 4 + int(person_class_id):
        return []

    dets = []
    for row in rows:
        scores = [float(v) for v in row[4:]]
        best_cls = max(range(len(scores)), key=lambda idx: scores[idx])
        best_conf = scores[best_cls]
        if best_cls == int(person_class_id) and best_conf >= conf_threshold:
            cx, cy, bw, bh = float(row[0]), float(row[1]), float(row[2]), float(row[3])
            det = _finalize_box(
                cx - bw / 2.0, cy - bh / 2.0, cx + bw / 2.0, cy + bh / 2.0, best_conf,
                orig_w, orig_h, input_w, input_h, ratio, pad_x, pad_y,
            )
            if det is not None:
                dets.append(det)
    return _nms_boxes(dets, iou_threshold=iou_threshold)


def has_horizontal_person(detections: list, aspect_ratio_threshold: float) -> bool:
    return any(float(d.get("aspect_ratio", 0.0)) >= float(aspect_ratio_threshold) for d in detections)


class DwellTracker:
    """Track sustained horizontal-person dwell time with brief jitter/occlusion grace tolerance."""

    def __init__(self, dwell_seconds: float = 3.0, grace_seconds: float = 1.0, cooldown_seconds: float = 30.0):
        self.dwell_seconds = max(0.0, float(dwell_seconds))
        self.grace_seconds = max(0.0, float(grace_seconds))
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self.start_ts = None
        self.last_positive_ts = None
        self.last_trigger_ts = None

    def update(self, ts: float, is_horizontal: bool) -> tuple:
        """Advance state at timestamp `ts`. Returns `(triggered: bool, dwell_elapsed: float)`."""
        ts = float(ts)
        if is_horizontal:
            if self.start_ts is None:
                self.start_ts = ts
            self.last_positive_ts = ts
            dwell = ts - self.start_ts
            cooldown_ok = self.last_trigger_ts is None or (ts - self.last_trigger_ts) >= self.cooldown_seconds
            if dwell >= self.dwell_seconds and cooldown_ok:
                self.last_trigger_ts = ts
                self.start_ts = None
                self.last_positive_ts = None
                return True, dwell
            return False, dwell

        if self.start_ts is not None and self.last_positive_ts is not None:
            if (ts - self.last_positive_ts) > self.grace_seconds:
                self.start_ts = None
                self.last_positive_ts = None
                return False, 0.0
            return False, ts - self.start_ts
        return False, 0.0


def annotate_detections(frame, detections: list, aspect_ratio_threshold: float = 1.15):
    """Draw person bounding boxes with resolution-scaled labels (readable on 640p through 4K)."""
    import cv2

    canvas = frame.copy()
    fh, fw = canvas.shape[:2]
    longest = max(fh, fw, 640)
    box_thick = max(2, int(round(longest / 400.0)))
    font_scale = max(0.6, longest / 1400.0)
    text_thick = max(2, int(round(longest / 750.0)))

    for det in detections or []:
        x1, y1, x2, y2 = [int(round(v)) for v in det["xyxy"]]
        wh = float(det.get("aspect_ratio", 0.0))
        conf = float(det.get("conf", 0.0))
        color = (0, 0, 255) if wh >= aspect_ratio_threshold else (0, 200, 0)
        cv2.rectangle(canvas, (x1, y1), (x2, y2), color, box_thick)
        label = f"person {conf:.2f} w/h={wh:.2f}"
        (tw, th), baseline = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, font_scale, text_thick)
        pad = max(4, box_thick * 2)
        ty = max(th + pad * 2, y1)
        cv2.rectangle(canvas, (x1, ty - th - pad * 2), (min(fw, x1 + tw + pad * 2), ty), color, -1)
        cv2.putText(
            canvas,
            label,
            (x1 + pad, ty - pad - baseline // 2),
            cv2.FONT_HERSHEY_SIMPLEX,
            font_scale,
            (255, 255, 255),
            text_thick,
            cv2.LINE_AA,
        )
    return canvas


def save_debug_trigger(
    save_dir,
    tag: str,
    jpeg_frames: list,
    frame=None,
    detections: list = None,
    aspect_ratio_threshold: float = 1.15,
) -> list:
    """Save triggered burst frames (plus optional annotated box view) locally for debugging."""
    if not save_dir:
        return []
    out_dir = Path(save_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    for idx, payload in enumerate(jpeg_frames, start=1):
        out_path = out_dir / f"{tag}_{idx}.jpg"
        out_path.write_bytes(payload)
        saved.append(out_path)
    if frame is not None:
        annotated = annotate_detections(frame, detections or [], aspect_ratio_threshold=aspect_ratio_threshold)
        ann_path = out_dir / f"{tag}_annotated.jpg"
        ann_path.write_bytes(encode_jpeg(annotated, max_width=1280, quality=85))
        saved.append(ann_path)
    logging.info("Saved %d debug snapshot(s) to %s (%s_*.jpg)", len(saved), out_dir, tag)
    return saved


class OnnxPersonDetector:
    """Lightweight CPU ONNX Runtime person detector (no PyTorch / Ultralytics needed)."""

    def __init__(self, model_file, conf_threshold: float = 0.45, iou_threshold: float = 0.45):
        import onnxruntime as ort

        self.model_file = Path(model_file)
        self.conf_threshold = float(conf_threshold)
        self.iou_threshold = float(iou_threshold)

        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        opts.intra_op_num_threads = min(4, max(1, os.cpu_count() or 2))

        self.session = ort.InferenceSession(
            str(self.model_file),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        self.input_type = str(inp.type or "")
        shape = inp.shape or []
        self.input_h = int(shape[2]) if len(shape) >= 4 and isinstance(shape[2], int) and shape[2] > 0 else 640
        self.input_w = int(shape[3]) if len(shape) >= 4 and isinstance(shape[3], int) and shape[3] > 0 else 640

    def detect(self, frame, conf_threshold=None) -> list:
        import cv2
        import numpy as np

        padded, ratio, pad_x, pad_y = letterbox_image(frame, target_size=(self.input_w, self.input_h))
        rgb = cv2.cvtColor(padded, cv2.COLOR_BGR2RGB)
        dtype = np.float16 if "float16" in self.input_type else np.float32
        tensor = (rgb.astype(dtype) / dtype(255.0)).transpose(2, 0, 1)[None, ...]
        raw_out = self.session.run(None, {self.input_name: tensor})[0]
        eff_conf = self.conf_threshold if conf_threshold is None else float(conf_threshold)
        return parse_yolo_onnx_output(
            raw_out,
            orig_shape=frame.shape[:2],
            input_shape=(self.input_h, self.input_w),
            ratio=ratio,
            pad=(pad_x, pad_y),
            conf_threshold=eff_conf,
            iou_threshold=self.iou_threshold,
        )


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


def run_self_test(cfg: dict) -> int:
    """Download/verify ONNX model and benchmark CPU inference latency without touching S3."""
    import numpy as np

    model_file = ensure_onnx_model(cfg["model_path"], cfg["model_url"])
    detector = OnnxPersonDetector(model_file, conf_threshold=cfg["conf_threshold"])
    dummy = np.zeros((480, 640, 3), dtype=np.uint8)
    # Warmup + timed run
    detector.detect(dummy)
    t0 = time.perf_counter()
    detector.detect(dummy)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    size_mb = model_file.stat().st_size / (1024 * 1024)
    logging.info(
        "Self-test PASS: model=%s (%.2f MB) input=%dx%d latency=%.1f ms",
        model_file.name,
        size_mb,
        detector.input_w,
        detector.input_h,
        elapsed_ms,
    )
    return 0


def run_image_test(cfg: dict, image_path: str, upload: bool = False, save_dir: str = "") -> int:
    """Run local ONNX screening on a single local image file for quick edge testing."""
    import cv2

    frame = cv2.imread(str(image_path))
    if frame is None:
        raise RuntimeError(f"Unable to read image file: {image_path}")

    model_file = ensure_onnx_model(cfg["model_path"], cfg["model_url"])
    detector = OnnxPersonDetector(model_file, conf_threshold=cfg["conf_threshold"])
    t0 = time.perf_counter()
    detections = detector.detect(frame)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    suspected = has_horizontal_person(detections, cfg["aspect_ratio_threshold"])

    logging.info(
        "Image test: persons=%d suspected_horizontal=%s (conf>=%.2f w/h>=%.2f) latency=%.1f ms",
        len(detections),
        suspected,
        cfg["conf_threshold"],
        cfg["aspect_ratio_threshold"],
        elapsed_ms,
    )
    for idx, det in enumerate(detections, start=1):
        x1, y1, x2, y2 = det["xyxy"]
        logging.info(
            "  person #%d: box=(%.0f, %.0f, %.0f, %.0f) conf=%.2f w/h=%.2f",
            idx,
            x1,
            y1,
            x2,
            y2,
            det["conf"],
            det["aspect_ratio"],
        )

    eff_save_dir = save_dir or cfg["debug_save_dir"] or str(Path(__file__).resolve().parent / "debug_snapshots")
    stem = Path(image_path).stem
    save_debug_trigger(
        eff_save_dir,
        tag=f"img_{stem}",
        jpeg_frames=[encode_jpeg(frame)],
        frame=frame,
        detections=detections,
        aspect_ratio_threshold=cfg["aspect_ratio_threshold"],
    )

    if upload and suspected:
        if not cfg["s3_bucket"]:
            raise RuntimeError("S3_BUCKET environment variable is required when using --upload")
        import boto3

        s3_client = boto3.client("s3", region_name=cfg["aws_region"])
        upload_burst(s3_client, cfg["s3_bucket"], cfg["device_id"], [encode_jpeg(frame)])
    return 0


def run_video_test(cfg: dict, video_path: str, upload: bool = False, save_dir: str = "") -> int:
    """Run local ONNX screening over a local video file (.mp4/.mkv/.avi) without a camera."""
    import cv2

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Unable to open video file: {video_path}")

    video_fps = cap.get(cv2.CAP_PROP_FPS) or 15.0
    if video_fps <= 0.0:
        video_fps = 15.0
    sample_stride = max(1, int(round(video_fps / max(cfg["sample_fps"], 0.5))))

    model_file = ensure_onnx_model(cfg["model_path"], cfg["model_url"])
    detector = OnnxPersonDetector(model_file, conf_threshold=cfg["conf_threshold"])
    s3_client = None
    if upload:
        if not cfg["s3_bucket"]:
            raise RuntimeError("S3_BUCKET environment variable is required when using --upload")
        import boto3

        s3_client = boto3.client("s3", region_name=cfg["aws_region"])

    eff_save_dir = save_dir or cfg["debug_save_dir"] or str(Path(__file__).resolve().parent / "debug_snapshots")
    video_stem = Path(video_path).stem
    history_window = max(cfg["burst_interval_seconds"] * (cfg["burst_frames"] + 1), 10.0)
    frame_history = deque()
    tracker = DwellTracker(
        dwell_seconds=cfg["dwell_seconds"],
        grace_seconds=cfg["dwell_grace_seconds"],
        cooldown_seconds=cfg["cooldown_seconds"],
    )
    last_buffer_ts = -BUFFER_CAPTURE_INTERVAL_SECONDS
    frame_idx = 0
    sampled = 0
    triggers = 0
    total_infer_ms = 0.0

    probe_conf = min(0.15, cfg["conf_threshold"])
    logging.info(
        "Video test started: fps=%.1f conf_threshold=%.2f aspect_ratio_threshold=%.2f dwell=%.1fs grace=%.1fs save_dir=%s",
        video_fps,
        cfg["conf_threshold"],
        cfg["aspect_ratio_threshold"],
        cfg["dwell_seconds"],
        cfg["dwell_grace_seconds"],
        eff_save_dir,
    )

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            sim_ts = frame_idx / video_fps
            frame_idx += 1
            if (frame_idx - 1) % sample_stride != 0:
                continue

            sampled += 1
            if cfg["burst_frames"] > 1 and (sim_ts - last_buffer_ts) >= BUFFER_CAPTURE_INTERVAL_SECONDS:
                frame_history.append((sim_ts, encode_jpeg(frame)))
                last_buffer_ts = sim_ts
                cutoff = sim_ts - history_window
                while frame_history and frame_history[0][0] < cutoff:
                    frame_history.popleft()

            t0 = time.perf_counter()
            all_dets = detector.detect(frame, conf_threshold=probe_conf)
            total_infer_ms += (time.perf_counter() - t0) * 1000.0
            detections = [d for d in all_dets if d["conf"] >= cfg["conf_threshold"]]
            suspected = has_horizontal_person(detections, cfg["aspect_ratio_threshold"])

            triggered_now, dwell_now = tracker.update(sim_ts, suspected)

            if detections:
                max_conf = max(d["conf"] for d in detections)
                max_wh = max(d["aspect_ratio"] for d in detections)
                det_summary = f"persons={len(detections)} max_conf={max_conf:.2f} max_w/h={max_wh:.2f}"
            elif all_dets:
                best_low = all_dets[0]
                det_summary = f"persons=0 (below conf: best_conf={best_low['conf']:.2f} w/h={best_low['aspect_ratio']:.2f})"
            else:
                det_summary = "persons=0"

            logging.info(
                "  t=%5.1fs | %-52s | horizontal=%-5s dwell=%.1fs/%.1fs",
                sim_ts,
                det_summary,
                suspected,
                dwell_now,
                cfg["dwell_seconds"],
            )

            if triggered_now:
                triggers += 1
                latest_jpeg = encode_jpeg(frame)
                burst = select_burst_frames(
                    list(frame_history),
                    sim_ts,
                    latest_jpeg,
                    burst_frames=cfg["burst_frames"],
                    burst_interval_seconds=cfg["burst_interval_seconds"],
                )
                logging.info(
                    "Video test TRIGGER #%d at t=%.1fs (burst_frames=%d, upload=%s)",
                    triggers,
                    sim_ts,
                    len(burst),
                    upload,
                )
                save_debug_trigger(
                    eff_save_dir,
                    tag=f"{video_stem}_trig{triggers}_t{sim_ts:.1f}s",
                    jpeg_frames=burst,
                    frame=frame,
                    detections=detections,
                    aspect_ratio_threshold=cfg["aspect_ratio_threshold"],
                )
                if upload and s3_client is not None:
                    upload_burst(
                        s3_client,
                        cfg["s3_bucket"],
                        cfg["device_id"],
                        burst,
                        burst_interval_seconds=cfg["burst_interval_seconds"],
                    )
    finally:
        cap.release()

    avg_ms = (total_infer_ms / sampled) if sampled else 0.0
    logging.info(
        "Video test complete: frames_sampled=%d triggers=%d avg_latency=%.1f ms",
        sampled,
        triggers,
        avg_ms,
    )
    return 0


def _open_video_capture(cv2_mod, source, is_rtsp: bool):
    """Open VideoCapture; for RTSP auto-negotiate TCP first then fall back to UDP on 461 servers."""
    if not is_rtsp:
        return cv2_mod.VideoCapture(source)

    user_opts = os.environ.get("OPENCV_FFMPEG_CAPTURE_OPTIONS", "").strip()
    if user_opts:
        cap = cv2_mod.VideoCapture(source, cv2_mod.CAP_FFMPEG)
        if cap.isOpened():
            cap.set(cv2_mod.CAP_PROP_BUFFERSIZE, 1)
        return cap

    last_cap = None
    for transport in ("tcp", "udp"):
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = f"rtsp_transport;{transport}"
        cap = cv2_mod.VideoCapture(source, cv2_mod.CAP_FFMPEG)
        if cap.isOpened():
            cap.set(cv2_mod.CAP_PROP_BUFFERSIZE, 1)
            logging.info("RTSP stream opened using transport=%s", transport)
            return cap
        cap.release()
        last_cap = cap
    return last_cap


def main(argv=None):
    parser = argparse.ArgumentParser(description="OpenFallGuard home box ONNX fall-screening watcher")
    parser.add_argument("--self-test", action="store_true", help="Verify ONNX model and benchmark local CPU latency")
    parser.add_argument("--test-image", metavar="PATH", help="Run local ONNX person screening on a single image file")
    parser.add_argument("--test-video", metavar="PATH", help="Run local ONNX screening + burst logic on a local video file")
    parser.add_argument("--upload", action="store_true", help="With --test-image or --test-video, upload to S3 when triggered")
    parser.add_argument("--save-dir", metavar="DIR", default="", help="Save triggered burst + annotated snapshots locally for debugging")
    args = parser.parse_args(argv)

    cfg = load_config()

    if args.self_test:
        return run_self_test(cfg)
    if args.test_image:
        return run_image_test(cfg, args.test_image, upload=args.upload, save_dir=args.save_dir)
    if args.test_video:
        return run_video_test(cfg, args.test_video, upload=args.upload, save_dir=args.save_dir)

    import boto3
    import cv2

    if not cfg["s3_bucket"]:
        raise RuntimeError("S3_BUCKET environment variable is required")

    source = int(cfg["rtsp_url"]) if cfg["rtsp_url"].isdigit() else cfg["rtsp_url"]
    is_rtsp = isinstance(source, str) and source.lower().startswith(("rtsp://", "rtsps://"))
    model_file = ensure_onnx_model(cfg["model_path"], cfg["model_url"])
    detector = OnnxPersonDetector(model_file, conf_threshold=cfg["conf_threshold"])
    s3_client = boto3.client("s3", region_name=cfg["aws_region"])

    cap = _open_video_capture(cv2, source, is_rtsp)
    if cap is None or not cap.isOpened():
        raise RuntimeError(f"Unable to open video source: {mask_rtsp_url(cfg['rtsp_url'])}")

    logging.info(
        "Home watcher started for device_id=%s source=%s model=%s burst_frames=%d interval=%.1fs",
        cfg["device_id"],
        mask_rtsp_url(cfg["rtsp_url"]),
        model_file.name,
        cfg["burst_frames"],
        cfg["burst_interval_seconds"],
    )

    tracker = DwellTracker(
        dwell_seconds=cfg["dwell_seconds"],
        grace_seconds=cfg["dwell_grace_seconds"],
        cooldown_seconds=cfg["cooldown_seconds"],
    )
    debug_save_dir = args.save_dir or cfg["debug_save_dir"]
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
                cap.open(source, cv2.CAP_FFMPEG) if is_rtsp else cap.open(source)
                if is_rtsp:
                    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                continue

            now = time.time()
            if cfg["burst_frames"] > 1 and (now - last_buffer_ts) >= BUFFER_CAPTURE_INTERVAL_SECONDS:
                frame_history.append((now, encode_jpeg(frame)))
                last_buffer_ts = now
                cutoff = now - history_window
                while frame_history and frame_history[0][0] < cutoff:
                    frame_history.popleft()

            detections = detector.detect(frame)
            suspected_horizontal = has_horizontal_person(detections, cfg["aspect_ratio_threshold"])
            triggered, _ = tracker.update(now, suspected_horizontal)

            if triggered:
                latest_jpeg = encode_jpeg(frame)
                burst = select_burst_frames(
                    list(frame_history),
                    now,
                    latest_jpeg,
                    burst_frames=cfg["burst_frames"],
                    burst_interval_seconds=cfg["burst_interval_seconds"],
                )
                if debug_save_dir:
                    save_debug_trigger(
                        debug_save_dir,
                        tag=f"{cfg['device_id']}_{int(now)}",
                        jpeg_frames=burst,
                        frame=frame,
                        detections=detections,
                        aspect_ratio_threshold=cfg["aspect_ratio_threshold"],
                    )
                upload_burst(
                    s3_client,
                    cfg["s3_bucket"],
                    cfg["device_id"],
                    burst,
                    burst_interval_seconds=cfg["burst_interval_seconds"],
                    ts=int(now),
                )

            elapsed = time.time() - loop_start
            if elapsed < frame_interval:
                time.sleep(frame_interval - elapsed)
    finally:
        cap.release()


if __name__ == "__main__":
    main()
