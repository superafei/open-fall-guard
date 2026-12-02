#!/usr/bin/env python3
"""Evaluate vision-model accuracy and stability (flip rate) on local fall/non-fall images.

Zero extra pip dependencies (Python 3 stdlib only). Supports .jpg, .jpeg, .png, and .webp.

Examples:
  # 1. Test stability of a single tricky photo (5 runs using your saved AWS SSM AI config):
  python3 scripts/eval_prompt.py --image /path/to/photo.png --runs 5 --from-ssm

  # 2. Evaluate a labeled dataset folder containing pos/ (falls) and neg/ (non-falls):
  python3 scripts/eval_prompt.py --dataset ./eval_photos --runs 5 --from-ssm --output report.json

  # 3. Compare another OpenAI-compatible model directly without touching SSM:
  python3 scripts/eval_prompt.py --dataset ./eval_photos --runs 5 \\
      --base-url https://api.example.com/v1 --model my-vision-model --api-key sk-...
"""

import argparse
import base64
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROMPT_PATH = REPO_ROOT / "artifacts" / "templates" / "prompts" / "verify_system.txt"
SUPPORTED_EXTS = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def detect_image_mime(path: Path, data: bytes) -> str:
    """Detect image MIME type from magic bytes first, falling back to file extension."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return SUPPORTED_EXTS.get(path.suffix.lower(), "image/jpeg")


def parse_json_verdict(raw_text: str) -> dict:
    """Extract verdict JSON robustly from model output (tolerates markdown fences / extra prose)."""
    text = str(raw_text or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    decoder = json.JSONDecoder()
    data = None
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            data = parsed
    except json.JSONDecodeError:
        pass

    if data is None:
        idx = 0
        while True:
            start = text.find("{", idx)
            if start < 0:
                break
            try:
                candidate, _ = decoder.raw_decode(text, start)
                if isinstance(candidate, dict) and (
                    "is_fall" in candidate or "confidence" in candidate or "reason" in candidate
                ):
                    data = candidate
                    break
            except json.JSONDecodeError:
                pass
            idx = start + 1

    if not isinstance(data, dict):
        raise ValueError("Model response did not contain a valid verdict JSON object")

    raw_is_fall = data.get("is_fall", False)
    if isinstance(raw_is_fall, str):
        is_fall = raw_is_fall.strip().lower() == "true"
    else:
        is_fall = bool(raw_is_fall)
    confidence = max(0.0, min(1.0, float(data.get("confidence", 0.0))))
    reason = str(data.get("reason", "")).strip()
    return {"is_fall": is_fall, "confidence": confidence, "reason": reason}


def extract_openai_text(response_body: str) -> str:
    payload = json.loads(response_body)
    choices = payload.get("choices") or []
    if not choices:
        raise ValueError("OpenAI-compatible response contained no choices")
    msg_content = (choices[0].get("message") or {}).get("content")
    if isinstance(msg_content, str):
        return msg_content
    if isinstance(msg_content, list):
        parts = [str(p.get("text", "")) for p in msg_content if isinstance(p, dict) and "text" in p]
        joined = "\n".join(p for p in parts if p)
        if joined:
            return joined
    raise ValueError("OpenAI-compatible response contained no text content")


def default_http_request(url: str, body: bytes, content_type: str, headers: dict = None, timeout: float = 30.0) -> tuple:
    req_headers = {"Content-Type": content_type}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return getattr(resp, "status", 200), resp.read().decode("utf-8", errors="replace")


def _read_ssm_via_cli(name: str, region: str, with_decryption: bool = True) -> str:
    cmd = ["aws", "ssm", "get-parameter", "--name", name, "--region", region, "--query", "Parameter.Value", "--output", "text"]
    if with_decryption:
        cmd.append("--with-decryption")
    out = subprocess.check_output(cmd, text=True, stderr=subprocess.PIPE)
    return out.strip()


def load_config_from_ssm(region: str = "ca-central-1", slot: str = "primary") -> tuple:
    """Read (base_url, model_id, api_key) from /openfallguard/ai-config + SecureString key param."""
    raw_cfg = _read_ssm_via_cli("/openfallguard/ai-config", region=region, with_decryption=False)
    cfg = json.loads(raw_cfg)
    slot_cfg = cfg.get(slot) or {}
    provider = str(slot_cfg.get("provider", "")).strip().lower()
    if provider != "openai":
        raise ValueError(f"SSM slot '{slot}' uses provider='{provider}'; eval_prompt.py currently targets OpenAI-compatible endpoints.")
    base_url = str(slot_cfg.get("base_url", "")).strip()
    model_id = str(slot_cfg.get("model_id", "")).strip()
    key_param = str(slot_cfg.get("api_key_ssm_param") or f"/openfallguard/{slot}-ai-api-key").strip()
    api_key = _read_ssm_via_cli(key_param, region=region, with_decryption=True)
    return base_url, model_id, api_key


def list_images(directory: Path) -> list:
    if not directory or not directory.is_dir():
        return []
    return sorted(
        p for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS
    )


def discover_eval_samples(image_path: str = "", dataset_dir: str = "") -> list:
    """Return list of dicts: {'path': Path, 'expected': True | False | None, 'group': str}."""
    if image_path:
        p = Path(image_path)
        if not p.is_file():
            raise FileNotFoundError(f"Image not found: {p}")
        return [{"path": p, "expected": None, "group": "single"}]

    root = Path(dataset_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"Dataset directory not found: {root}")

    pos_dir = root / "pos"
    neg_dir = root / "neg"
    if pos_dir.is_dir() or neg_dir.is_dir():
        samples = []
        for p in list_images(pos_dir):
            samples.append({"path": p, "expected": True, "group": "pos"})
        for p in list_images(neg_dir):
            samples.append({"path": p, "expected": False, "group": "neg"})
        return samples

    return [{"path": p, "expected": None, "group": "unlabeled"} for p in list_images(root)]


def build_openai_user_content(
    image_path: Path,
    fp_ref_paths: list = None,
    normal_ref_paths: list = None,
    room_name: str = "Living Room",
    max_refs: int = 4,
) -> list:
    content = []
    refs = []
    for p in (fp_ref_paths or []):
        refs.append((p, "false_positive"))
    for p in (normal_ref_paths or []):
        refs.append((p, "normal"))

    for idx, (ref_path, kind) in enumerate(refs[:max_refs], start=1):
        ref_bytes = ref_path.read_bytes()
        mime = detect_image_mime(ref_path, ref_bytes)
        b64 = base64.b64encode(ref_bytes).decode("ascii")
        if kind == "false_positive":
            label = (
                f"Reference Image {idx} "
                "(USER-CONFIRMED FALSE POSITIVE from this home — NOT a fall; avoid alerting on similar scenes):"
            )
        else:
            label = f"Reference Image {idx} (NORMAL room baseline, NOT a fall):"
        content.append({"type": "text", "text": label})
        content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})

    img_bytes = image_path.read_bytes()
    img_mime = detect_image_mime(image_path, img_bytes)
    img_b64 = base64.b64encode(img_bytes).decode("ascii")
    content.append(
        {
            "type": "text",
            "text": f"Current Event Image from room '{room_name}'. Determine if a person has fallen on the floor. Return JSON only.",
        }
    )
    content.append({"type": "image_url", "image_url": {"url": f"data:{img_mime};base64,{img_b64}"}})
    return content


def call_vision_model(
    base_url: str,
    model_id: str,
    api_key: str,
    system_prompt: str,
    user_content: list,
    temperature: float = 0.0,
    max_tokens: int = 1024,
    http_request=None,
) -> tuple:
    """Invoke OpenAI-compatible vision endpoint; returns (verdict_dict, latency_seconds)."""
    req_fn = http_request or default_http_request
    endpoint = f"{base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": model_id,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    t0 = time.monotonic()
    status, resp_text = req_fn(
        endpoint,
        body,
        "application/json",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    latency = time.monotonic() - t0
    if status < 200 or status >= 300:
        raise RuntimeError(f"HTTP {status}")
    raw_text = extract_openai_text(resp_text)
    return parse_json_verdict(raw_text), latency


def summarize_sample_runs(sample: dict, run_records: list, min_confidence: float = 0.75) -> dict:
    """Aggregate K runs on a single image into votes, flip status, and majority verdict."""
    valid = [r for r in run_records if r.get("error") is None]
    errors = len(run_records) - len(valid)
    alerts = [bool(r["is_fall"] and r["confidence"] >= min_confidence) for r in valid]
    fall_votes = sum(1 for a in alerts if a)
    non_fall_votes = len(alerts) - fall_votes
    flipped = fall_votes > 0 and non_fall_votes > 0
    majority_alert = (fall_votes * 2 >= len(alerts)) if alerts else None
    latencies = [r["latency_s"] for r in valid if r.get("latency_s") is not None]
    confidences = [r["confidence"] for r in valid]
    return {
        "file": str(sample["path"]),
        "name": sample["path"].name,
        "group": sample["group"],
        "expected": sample["expected"],
        "runs": len(run_records),
        "valid_runs": len(valid),
        "errors": errors,
        "alert_votes": fall_votes,
        "non_alert_votes": non_fall_votes,
        "flipped": flipped,
        "majority_alert": majority_alert,
        "mean_confidence": round(statistics.mean(confidences), 3) if confidences else None,
        "mean_latency_s": round(statistics.mean(latencies), 3) if latencies else None,
        "details": run_records,
    }


def compute_overall_metrics(sample_summaries: list) -> dict:
    """Compute overall consistency/flip rate and labeled Recall/FNR/FPR/Accuracy."""
    total_images = len(sample_summaries)
    flipped_images = sum(1 for s in sample_summaries if s["flipped"])
    total_runs = sum(s["runs"] for s in sample_summaries)
    total_errors = sum(s["errors"] for s in sample_summaries)

    all_latencies = [
        r["latency_s"]
        for s in sample_summaries
        for r in s["details"]
        if r.get("error") is None and r.get("latency_s") is not None
    ]

    tp = fn = fp = tn = 0
    for s in sample_summaries:
        exp = s["expected"]
        if exp is None:
            continue
        for r in s["details"]:
            if r.get("error") is not None:
                continue
            pred = bool(r["alert"])
            if exp and pred:
                tp += 1
            elif exp and not pred:
                fn += 1
            elif not exp and pred:
                fp += 1
            else:
                tn += 1

    labeled_total = tp + fn + fp + tn
    pos_total = tp + fn
    neg_total = fp + tn

    return {
        "total_images": total_images,
        "total_runs": total_runs,
        "total_errors": total_errors,
        "flipped_images": flipped_images,
        "flip_rate": round(flipped_images / total_images, 4) if total_images else 0.0,
        "consistency_rate": round(1.0 - (flipped_images / total_images), 4) if total_images else 1.0,
        "mean_latency_s": round(statistics.mean(all_latencies), 3) if all_latencies else None,
        "labeled_runs": labeled_total,
        "tp": tp,
        "fn": fn,
        "fp": fp,
        "tn": tn,
        "recall": round(tp / pos_total, 4) if pos_total else None,
        "fnr": round(fn / pos_total, 4) if pos_total else None,
        "fpr": round(fp / neg_total, 4) if neg_total else None,
        "accuracy": round((tp + tn) / labeled_total, 4) if labeled_total else None,
    }


def run_evaluation(
    samples: list,
    base_url: str,
    model_id: str,
    api_key: str,
    system_prompt: str,
    runs: int = 5,
    min_confidence: float = 0.75,
    delay_seconds: float = 0.2,
    fp_ref_paths: list = None,
    normal_ref_paths: list = None,
    http_request=None,
    progress_cb=None,
) -> dict:
    summaries = []
    for sample in samples:
        user_content = build_openai_user_content(
            sample["path"],
            fp_ref_paths=fp_ref_paths,
            normal_ref_paths=normal_ref_paths,
        )
        run_records = []
        for run_idx in range(1, runs + 1):
            try:
                verdict, latency = call_vision_model(
                    base_url=base_url,
                    model_id=model_id,
                    api_key=api_key,
                    system_prompt=system_prompt,
                    user_content=user_content,
                    http_request=http_request,
                )
                alert = bool(verdict["is_fall"] and verdict["confidence"] >= min_confidence)
                rec = {
                    "run": run_idx,
                    "is_fall": verdict["is_fall"],
                    "confidence": verdict["confidence"],
                    "alert": alert,
                    "reason": verdict["reason"],
                    "latency_s": round(latency, 3),
                    "error": None,
                }
            except Exception as exc:
                err_name = f"HTTPError({exc.code})" if isinstance(exc, urllib.error.HTTPError) else f"{type(exc).__name__}: {exc}"
                rec = {
                    "run": run_idx,
                    "is_fall": None,
                    "confidence": None,
                    "alert": None,
                    "reason": "",
                    "latency_s": None,
                    "error": err_name,
                }
            run_records.append(rec)
            if progress_cb:
                progress_cb(sample, rec)
            if delay_seconds > 0 and run_idx < runs:
                time.sleep(delay_seconds)
        summaries.append(summarize_sample_runs(sample, run_records, min_confidence=min_confidence))

    metrics = compute_overall_metrics(summaries)
    return {
        "model": model_id,
        "runs_per_image": runs,
        "min_confidence": min_confidence,
        "metrics": metrics,
        "samples": summaries,
    }


def format_report(result: dict) -> str:
    m = result["metrics"]
    lines = [
        "=" * 72,
        f"OpenFallGuard Prompt Stability & Accuracy Eval",
        f"Model: {result['model']} | Runs/image: {result['runs_per_image']} | Min confidence: {result['min_confidence']}",
        "=" * 72,
        f"Images tested   : {m['total_images']} (Total runs: {m['total_runs']}, Errors: {m['total_errors']})",
        f"Consistency     : {m['consistency_rate']:.1%} (Flipped images: {m['flipped_images']}/{m['total_images']}, Flip rate: {m['flip_rate']:.1%})",
    ]
    if m["mean_latency_s"] is not None:
        lines.append(f"Mean latency    : {m['mean_latency_s']:.2f}s / call")
    if m["labeled_runs"] > 0:
        lines.append("-" * 72)
        if m["recall"] is not None:
            lines.append(f"Recall (Fall detection): {m['recall']:.1%}  |  FNR (Missed falls): {m['fnr']:.1%}  (TP={m['tp']}, FN={m['fn']})")
        if m["fpr"] is not None:
            lines.append(f"FPR (False alarm rate) : {m['fpr']:.1%}  (FP={m['fp']}, TN={m['tn']})")
        lines.append(f"Overall Accuracy       : {m['accuracy']:.1%}")

    lines.append("-" * 72)
    lines.append("Per-image breakdown:")
    for s in result["samples"]:
        tag = "FLAKY!" if s["flipped"] else "STABLE"
        exp_str = "FALL" if s["expected"] is True else ("NON-FALL" if s["expected"] is False else "UNLABELED")
        votes = f"{s['alert_votes']}/{s['valid_runs']} alert"
        conf = f"avg_conf={s['mean_confidence']:.2f}" if s["mean_confidence"] is not None else "avg_conf=N/A"
        lines.append(f"  [{tag:6}] ({exp_str:9}) {s['name']} -> {votes}, {conf}, errors={s['errors']}")
        for r in s["details"]:
            if r["error"]:
                lines.append(f"      run {r['run']}: ERROR {r['error']}")
            else:
                verdict_lbl = "ALERT" if r["alert"] else "OK   "
                lines.append(
                    f"      run {r['run']}: {verdict_lbl} (is_fall={str(r['is_fall']):5}, conf={r['confidence']:.2f}, {r['latency_s']:.2f}s) | {r['reason']}"
                )
    lines.append("=" * 72)
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate OpenFallGuard prompt accuracy and stability (flip rate).")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--image", help="Path to a single image (.jpg/.jpeg/.png/.webp) to test K times.")
    group.add_argument("--dataset", help="Directory of test images (supports pos/ and neg/ subdirs for labeled metrics).")
    parser.add_argument("--runs", type=int, default=5, help="Number of repeated runs per image (default: 5).")
    parser.add_argument("--min-confidence", type=float, default=0.75, help="Alert confidence threshold (default: 0.75).")
    parser.add_argument("--prompt", default=str(DEFAULT_PROMPT_PATH), help="Path to system prompt file.")
    parser.add_argument("--fp-ref-dir", default="", help="Optional folder of false-positive reference images.")
    parser.add_argument("--normal-ref-dir", default="", help="Optional folder of normal room baseline reference images.")
    parser.add_argument("--delay", type=float, default=0.2, help="Seconds to pause between runs (default: 0.2).")
    parser.add_argument("--from-ssm", action="store_true", help="Load Base URL, Model ID, and API key from AWS SSM (/openfallguard/ai-config).")
    parser.add_argument("--region", default="ca-central-1", help="AWS region when using --from-ssm (default: ca-central-1).")
    parser.add_argument("--slot", choices=["primary", "backup"], default="primary", help="SSM AI slot to evaluate (default: primary).")
    parser.add_argument("--base-url", default=os.environ.get("EVAL_BASE_URL", ""), help="OpenAI-compatible Base URL (or env EVAL_BASE_URL).")
    parser.add_argument("--model", default=os.environ.get("EVAL_MODEL", ""), help="Vision Model ID (or env EVAL_MODEL).")
    parser.add_argument("--api-key", default=os.environ.get("EVAL_API_KEY", ""), help="API key (or env EVAL_API_KEY).")
    parser.add_argument("--output", default="", help="Optional path to save detailed JSON report.")
    args = parser.parse_args(argv)

    if args.from_ssm:
        base_url, model_id, api_key = load_config_from_ssm(region=args.region, slot=args.slot)
    else:
        base_url = args.base_url.strip()
        model_id = args.model.strip()
        api_key = args.api_key.strip()

    if not base_url or not model_id or not api_key:
        parser.error("Provide --from-ssm, OR set --base-url, --model, and --api-key (or EVAL_* env vars).")

    prompt_path = Path(args.prompt)
    if not prompt_path.is_file():
        parser.error(f"Prompt file not found: {prompt_path}")
    system_prompt = prompt_path.read_text(encoding="utf-8").strip()

    samples = discover_eval_samples(image_path=args.image or "", dataset_dir=args.dataset or "")
    if not samples:
        print("No supported images (.jpg, .jpeg, .png, .webp) found.", file=sys.stderr)
        return 1

    fp_refs = list_images(Path(args.fp_ref_dir)) if args.fp_ref_dir else []
    normal_refs = list_images(Path(args.normal_ref_dir)) if args.normal_ref_dir else []

    print(f"Running {args.runs}x evaluation on {len(samples)} image(s) with model '{model_id}'...", file=sys.stderr)
    result = run_evaluation(
        samples=samples,
        base_url=base_url,
        model_id=model_id,
        api_key=api_key,
        system_prompt=system_prompt,
        runs=max(1, args.runs),
        min_confidence=args.min_confidence,
        delay_seconds=max(0.0, args.delay),
        fp_ref_paths=fp_refs,
        normal_ref_paths=normal_refs,
    )

    print(format_report(result))
    if args.output:
        out_path = Path(args.output)
        out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Saved detailed JSON report to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
