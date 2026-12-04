import base64
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
import html
import json
import logging
import os
import re
import secrets
import smtplib
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from urllib.parse import unquote_plus

logger = logging.getLogger()
logger.setLevel(logging.INFO)

MAX_BURST_FRAMES = 5
DEFAULT_MAX_REFERENCE_IMAGES = 4
DEFAULT_AI_HTTP_TIMEOUT_SECONDS = 15.0
DEFAULT_SSM_CACHE_TTL_SECONDS = 60.0
PUSHOVER_API_URL = "https://api.pushover.net/1/messages.json"
SUPPORTED_AI_PROVIDERS = {"openai", "bedrock"}
IMAGE_FORMATS = {".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png"}

# Short-TTL in-memory caches per warm Lambda container so /admin/ai updates take effect within ~60s
_SSM_KEY_CACHE = {}
_SSM_CONFIG_CACHE = {}

DISCLAIMER = (
    "Disclaimer: Auxiliary home safety prototype only — not a medical device or replacement for 911."
)

DEFAULT_FALL_ALERT_TEMPLATE = (
    "[OpenFallGuard ALERT]\n"
    "Room / Device: {room_name} ({device_id})\n"
    "Frames Analyzed: {frames_analyzed}\n"
    "Confidence: {confidence_pct}\n"
    "Observation: {reason}\n\n"
    "Open to view snapshot(s), confirm or mark false positive, and CANCEL automated escalation "
    "(must click button within {wait_seconds}s):\n"
    "{ack_url}\n\n"
    "Note: Simply opening the link will NOT cancel the emergency alert.\n"
    "This is an automated message — please do not reply to this email.\n"
    "{disclaimer}\n"
)

DEFAULT_FALL_ALERT_HTML_TEMPLATE = """<!doctype html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background-color:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;color:#0f172a;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#f1f5f9;padding:20px 10px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:600px;background-color:#ffffff;border-radius:12px;overflow:hidden;border:1px solid #e2e8f0;">
          <tr>
            <td style="background-color:#dc2626;padding:20px 24px;color:#ffffff;">
              <div style="font-size:12px;letter-spacing:0.08em;text-transform:uppercase;opacity:0.9;font-weight:700;">OpenFallGuard Emergency Alert</div>
              <div style="font-size:22px;font-weight:700;margin-top:4px;">Possible Fall Detected: {room_name}</div>
            </td>
          </tr>
          <tr>
            <td style="padding:22px 24px;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#fef2f2;border:1px solid #fecaca;border-radius:8px;margin-bottom:18px;">
                <tr>
                  <td style="padding:14px 16px;font-size:14px;line-height:1.55;color:#7f1d1d;">
                    <strong>AI Observation:</strong> {reason}<br/>
                    <span style="font-size:13px;color:#991b1b;">Device: {device_id} &nbsp;|&nbsp; Confidence: {confidence_pct} &nbsp;|&nbsp; Frames Analyzed: {frames_analyzed}</span>
                  </td>
                </tr>
              </table>
              {inline_images_html}
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin:20px 0 12px 0;">
                <tr>
                  <td align="center">
                    <a href="{ack_url}" style="display:inline-block;background-color:#1d4ed8;color:#ffffff;text-decoration:none;font-size:16px;font-weight:700;padding:14px 28px;border-radius:8px;">Open Confirmation Page &amp; Cancel Call</a>
                  </td>
                </tr>
              </table>
              <p style="font-size:13px;color:#475569;line-height:1.5;margin:10px 0 0 0;text-align:center;">
                Click the button above and confirm within <strong>{wait_seconds} seconds</strong> to cancel automated escalation.<br/>
                Simply opening this email will <strong>not</strong> cancel the emergency call.
              </p>
              <p style="font-size:12px;color:#64748b;border-top:1px solid #e2e8f0;margin-top:20px;padding-top:12px;line-height:1.5;">
                This is an automated message — please do not reply to this email.<br/>
                {disclaimer}
              </p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""

SYSTEM_PROMPT = (
    "You are a careful home safety vision verifier assisting with senior fall detection. "
    "Examine the current event image or chronological sequence of event frames "
    "(and any labeled normal reference images or user-confirmed false-positive examples of the same home, if provided). "
    "When multiple sequential frames are provided, pay close attention to temporal motion across frames "
    "(such as slowly slumping or sliding onto the floor and staying down, versus bending briefly or getting back up). "
    "When user-confirmed false-positive reference images are provided, treat similar postures/locations as NON-FALLS "
    "unless there is clear new evidence of an accidental fall onto the floor. "
    "Distinguish an accidental fall onto the floor from normal activities such as lying on a bed or sofa, "
    "sitting in a chair, bending briefly, or pets on the floor. "
    'Respond ONLY with a valid JSON object matching this exact schema (write "reason" first so your observation guides your decision): '
    '{"reason": "brief objective observation", "is_fall": true/false, "confidence": 0.0-1.0}'
)


class _SafeFormatDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def _get_clients():
    import boto3

    return (
        boto3.client("s3"),
        boto3.resource("dynamodb"),
        boto3.client("bedrock-runtime"),
        boto3.client("sns"),
        boto3.client("stepfunctions"),
        boto3.client("ssm"),
    )


def _unpack_clients(clients):
    if clients is None:
        return _get_clients()
    if len(clients) == 5:
        s3_client, ddb, bedrock, sns, sfn = clients
        return s3_client, ddb, bedrock, sns, sfn, None
    return clients


def _default_http_request(
    url: str,
    body: bytes,
    content_type: str,
    headers: dict = None,
    timeout: float = DEFAULT_AI_HTTP_TIMEOUT_SECONDS,
) -> tuple:
    req_headers = {"Content-Type": content_type}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(
        url,
        data=body,
        headers=req_headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return getattr(resp, "status", 200), resp.read().decode("utf-8", errors="replace")


def _encode_multipart(fields: dict, files: list) -> tuple:
    boundary = f"----OpenFallGuard{uuid.uuid4().hex}"
    chunks = []
    for name, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        chunks.append(str(value).encode("utf-8"))
        chunks.append(b"\r\n")
    for field_name, filename, content_type, data in files:
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
        )
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _extract_device_id(s3_key: str) -> str:
    parts = s3_key.split("/")
    if len(parts) >= 3 and parts[0] == "events":
        return parts[1]
    return "unknown-device"


def _image_format_for_key(key: str) -> str:
    lower = str(key).lower()
    for ext, fmt in IMAGE_FORMATS.items():
        if lower.endswith(ext):
            return fmt
    return ""


def _parse_json_response(text: str) -> dict:
    raw = str(text or "").strip()
    cleaned = raw
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    data = None
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            data = parsed
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        for match in re.finditer(r"\{", raw):
            try:
                candidate, _ = decoder.raw_decode(raw[match.start() :])
                if isinstance(candidate, dict) and "is_fall" in candidate:
                    data = candidate
                    break
            except json.JSONDecodeError:
                continue
        if data is None:
            snippet = " ".join(raw.split())[:200]
            logger.warning("Unparseable AI response snippet=%r", snippet)
            raise

    if not isinstance(data, dict) or "is_fall" not in data:
        snippet = " ".join(raw.split())[:200]
        logger.warning("AI response JSON missing 'is_fall' snippet=%r", snippet)
        raise ValueError("AI response JSON missing required 'is_fall' field")
    return {
        "is_fall": bool(data.get("is_fall", False)),
        "confidence": float(data.get("confidence", 0.0)),
        "reason": str(data.get("reason", "No reason provided")),
    }


def _parse_burst_keys(metadata: dict, device_id: str, trigger_key: str) -> list:
    if not metadata:
        return []
    lowered = {str(k).lower(): str(v) for k, v in metadata.items()}
    raw = lowered.get("burst-keys", "").strip()
    if not raw:
        return []

    expected_prefix = f"events/{device_id}/"
    valid_keys = []
    seen = {trigger_key}
    for candidate in raw.split(","):
        key = candidate.strip()
        if not key or key in seen:
            continue
        if not key.startswith(expected_prefix) or ".." in key:
            logger.warning("Ignoring invalid burst key for device_id=%s", device_id)
            continue
        seen.add(key)
        valid_keys.append(key)
        if len(valid_keys) >= MAX_BURST_FRAMES - 1:
            break
    return valid_keys


def _load_template(s3_client, bucket: str, rel_path: str, default_text: str) -> str:
    if bucket:
        try:
            obj = s3_client.get_object(Bucket=bucket, Key=f"artifacts/templates/{rel_path}")
            body = obj.get("Body")
            if body is not None:
                text = body.read().decode("utf-8").strip()
                if text:
                    return text
        except Exception:
            pass
    return default_text.strip()


def _load_device_context(dynamodb_resource, table_name: str, device_id: str) -> dict:
    if not table_name:
        return {}
    try:
        table = dynamodb_resource.Table(table_name)
        resp = table.get_item(Key={"device_id": device_id})
        return resp.get("Item", {}) or {}
    except Exception as exc:
        logger.warning("DynamoDB lookup failed for device_id=%s: %s", device_id, exc)
        return {}


def _list_s3_image_keys(s3_client, bucket: str, prefix: str, newest_first: bool = False) -> list:
    try:
        resp = s3_client.list_objects_v2(Bucket=bucket, Prefix=prefix)
        contents = resp.get("Contents", []) if isinstance(resp, dict) else []
    except Exception:
        return []

    items = []
    for obj in contents:
        if not isinstance(obj, dict):
            continue
        key = obj.get("Key", "")
        if _image_format_for_key(key):
            items.append((obj.get("LastModified") or "", key))

    if newest_first:
        items.sort(key=lambda pair: (str(pair[0]), pair[1]), reverse=True)
    else:
        items.sort(key=lambda pair: pair[1])
    return [key for _, key in items]


def _discover_reference_images(s3_client, bucket: str, device_id: str, device_ctx: dict, max_images: int) -> list:
    """Return list of (s3_key, label_kind) up to `max_images`, prioritizing confirmed false positives & room baselines."""
    candidates = []
    seen = set()

    def _add(keys, kind):
        for k in keys:
            if not k or k in seen or not _image_format_for_key(k):
                continue
            seen.add(k)
            candidates.append((k, kind))
            if len(candidates) >= max_images:
                return True
        return False

    # 1. Most recent user-confirmed false positives for this device
    if _add(
        _list_s3_image_keys(
            s3_client,
            bucket,
            f"artifacts/reference_images/false-positives/{device_id}/",
            newest_first=True,
        ),
        "false_positive",
    ):
        return candidates
    # 2. Room-specific user-uploaded reference photos
    if _add(_list_s3_image_keys(s3_client, bucket, f"artifacts/reference_images/{device_id}/"), "normal"):
        return candidates
    # 3. Shared user-uploaded reference photos
    if _add(_list_s3_image_keys(s3_client, bucket, "artifacts/reference_images/shared/"), "normal"):
        return candidates
    # 4. Legacy DynamoDB reference_image_keys (backward compatibility)
    _add(device_ctx.get("reference_image_keys", []) or [], "normal")
    return candidates


def _build_multimodal_blocks(
    s3_client,
    bucket: str,
    device_id: str,
    event_frames: list,
    device_ctx: dict,
    burst_interval_seconds: str = "",
    max_reference_images: int = DEFAULT_MAX_REFERENCE_IMAGES,
) -> list:
    """Build provider-agnostic multimodal blocks once so failover reuses already-loaded S3 bytes."""
    blocks = []

    room_name = device_ctx.get("room_name", "Unknown Room")
    home_note = device_ctx.get("home_context_note", "")
    references = _discover_reference_images(s3_client, bucket, device_id, device_ctx, max_reference_images)

    for idx, (ref_key, kind) in enumerate(references, start=1):
        img_format = _image_format_for_key(ref_key) or "jpeg"
        try:
            ref_bytes = s3_client.get_object(Bucket=bucket, Key=ref_key)["Body"].read()
            if kind == "false_positive":
                label = (
                    f"Reference Image {idx} "
                    "(USER-CONFIRMED FALSE POSITIVE from this home — NOT a fall; avoid alerting on similar scenes):"
                )
            else:
                label = f"Reference Image {idx} (NORMAL room baseline, NOT a fall):"
            blocks.append({"type": "text", "text": label})
            blocks.append({"type": "image", "format": img_format, "bytes": ref_bytes})
        except Exception as exc:
            logger.warning("Skipping reference image for device_id=%s: %s", device_id, exc)

    frame_count = len(event_frames)
    if frame_count == 1:
        prompt_text = f"Current Event Image from room '{room_name}'."
    else:
        spacing = f" spaced ~{burst_interval_seconds}s apart" if burst_interval_seconds else ""
        prompt_text = (
            f"Current Event Sequence from room '{room_name}': "
            f"{frame_count} sequential frames{spacing}, shown in chronological order from earliest to latest."
        )

    if home_note:
        prompt_text += f" Room context note: {home_note}"
    prompt_text += " Determine if a person has fallen on the floor. Return JSON only."

    blocks.append({"type": "text", "text": prompt_text})

    if frame_count == 1:
        blocks.append({"type": "image", "format": "jpeg", "bytes": event_frames[0][1]})
    else:
        for idx, (_, frame_bytes) in enumerate(event_frames, start=1):
            label = f"Event Frame {idx} of {frame_count}" + (" (latest):" if idx == frame_count else ":")
            blocks.append({"type": "text", "text": label})
            blocks.append({"type": "image", "format": "jpeg", "bytes": frame_bytes})

    return blocks


def _to_bedrock_content(blocks: list) -> list:
    content = []
    for block in blocks:
        if block["type"] == "text":
            content.append({"text": block["text"]})
        elif block["type"] == "image":
            content.append(
                {"image": {"format": block["format"], "source": {"bytes": block["bytes"]}}}
            )
    return content


def _to_openai_content(blocks: list) -> list:
    content = []
    for block in blocks:
        if block["type"] == "text":
            content.append({"type": "text", "text": block["text"]})
        elif block["type"] == "image":
            mime = "image/png" if block["format"] == "png" else "image/jpeg"
            b64 = base64.b64encode(block["bytes"]).decode("ascii")
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime};base64,{b64}"},
                }
            )
    return content


def _ssm_cache_ttl() -> float:
    return max(0.0, float(os.environ.get("SSM_CACHE_TTL_SECONDS", str(DEFAULT_SSM_CACHE_TTL_SECONDS))))


def _get_ssm_api_key(ssm_client, param_name: str, now: float = None) -> str:
    """Read an encrypted SecureString API key from AWS SSM Parameter Store ($0/month) with short-TTL cache."""
    name = str(param_name or "").strip()
    if not name:
        raise ValueError("Missing SSM parameter name for OpenAI-compatible API key")
    ts = time.time() if now is None else float(now)
    ttl = _ssm_cache_ttl()
    cached = _SSM_KEY_CACHE.get(name)
    if cached is not None and (ts - cached[1]) < ttl:
        return cached[0]
    if ssm_client is None:
        import boto3

        ssm_client = boto3.client("ssm")
    resp = ssm_client.get_parameter(Name=name, WithDecryption=True)
    value = str((resp.get("Parameter") or {}).get("Value", "")).strip()
    if not value:
        raise ValueError(f"SSM parameter '{name}' is empty")
    _SSM_KEY_CACHE[name] = (value, ts)
    return value


def _load_ssm_json(ssm_client, param_name: str, with_decryption: bool = True, now: float = None) -> dict:
    """Read a JSON document from AWS SSM Parameter Store (60s TTL cache)."""
    name = str(param_name or "").strip()
    if not name or ssm_client is None:
        return {}
    ts = time.time() if now is None else float(now)
    ttl = _ssm_cache_ttl()
    cached = _SSM_CONFIG_CACHE.get(name)
    if cached is not None and (ts - cached[1]) < ttl:
        return cached[0]
    try:
        resp = ssm_client.get_parameter(Name=name, WithDecryption=with_decryption)
        raw = str((resp.get("Parameter") or {}).get("Value", "")).strip()
        parsed = json.loads(raw) if raw else {}
        if isinstance(parsed, dict):
            _SSM_CONFIG_CACHE[name] = (parsed, ts)
            return parsed
    except Exception:
        pass
    _SSM_CONFIG_CACHE[name] = ({}, ts)
    return {}


def _load_ssm_ai_config(ssm_client, config_param: str, now: float = None) -> dict:
    """Read dynamic AI provider JSON config saved by /admin/ai from SSM Parameter Store (60s TTL cache)."""
    parsed = _load_ssm_json(ssm_client, config_param, with_decryption=False, now=now)
    if isinstance(parsed, dict) and ("primary" in parsed or "backup" in parsed):
        return parsed
    return {}


def _extract_bedrock_text(response: dict) -> str:
    content_blocks = ((response or {}).get("output") or {}).get("message", {}).get("content") or []
    for block in content_blocks:
        if isinstance(block, dict) and "text" in block:
            return str(block["text"])
    raise ValueError("Bedrock response contained no text content block")


def _extract_openai_text(response_body: str) -> str:
    payload = json.loads(response_body)
    choices = payload.get("choices") or []
    if not choices:
        raise ValueError("OpenAI-compatible response contained no choices")
    choice = choices[0]
    finish_reason = choice.get("finish_reason")
    if finish_reason == "length":
        logger.warning("OpenAI-compatible response hit token limit (finish_reason=length)")
    msg_content = (choice.get("message") or {}).get("content")
    if isinstance(msg_content, str):
        return msg_content
    if isinstance(msg_content, list):
        parts = [str(part.get("text", "")) for part in msg_content if isinstance(part, dict) and "text" in part]
        joined = "\n".join(p for p in parts if p)
        if joined:
            return joined
    raise ValueError("OpenAI-compatible response contained no text content")


def _call_bedrock_provider(
    bedrock_client,
    model_id: str,
    blocks: list,
    system_prompt: str = SYSTEM_PROMPT,
) -> dict:
    response = bedrock_client.converse(
        modelId=model_id,
        system=[{"text": system_prompt}],
        messages=[{"role": "user", "content": _to_bedrock_content(blocks)}],
        inferenceConfig={"temperature": 0.0, "maxTokens": 1024},
    )
    raw_text = _extract_bedrock_text(response)
    return _parse_json_response(raw_text)


def _call_openai_provider(
    http_request,
    ssm_client,
    model_id: str,
    base_url: str,
    api_key_ssm_param: str,
    blocks: list,
    system_prompt: str = SYSTEM_PROMPT,
) -> dict:
    clean_base = str(base_url or "").strip().rstrip("/")
    if not clean_base or not (clean_base.startswith("https://") or clean_base.startswith("http://")):
        raise ValueError("A valid OpenAI-compatible Base URL is required")
    api_key = _get_ssm_api_key(ssm_client, api_key_ssm_param)
    endpoint = f"{clean_base}/chat/completions"
    payload = {
        "model": model_id,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": _to_openai_content(blocks)},
        ],
        "temperature": 0.0,
        "max_tokens": 1024,
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    status, resp_text = http_request(
        endpoint,
        body,
        "application/json",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    if status < 200 or status >= 300:
        raise RuntimeError(f"OpenAI-compatible endpoint returned HTTP {status}")
    raw_text = _extract_openai_text(resp_text)
    return _parse_json_response(raw_text)


def _load_ai_provider_configs(ssm_client=None) -> tuple:
    """Load Primary (required) and Backup (optional) AI provider configs (SSM /admin/ai overrides env vars)."""
    config_param = os.environ.get("AI_CONFIG_SSM_PARAM", "").strip()
    ssm_doc = _load_ssm_ai_config(ssm_client, config_param) if config_param else {}
    ssm_primary = ssm_doc.get("primary") or {}
    ssm_backup = ssm_doc.get("backup") or {}

    legacy_bedrock_model = os.environ.get("BEDROCK_MODEL_ID", "").strip()

    primary_provider = str(ssm_primary.get("provider") or os.environ.get("PRIMARY_AI_PROVIDER", "")).strip().lower()
    primary_model = str(ssm_primary.get("model_id") or os.environ.get("PRIMARY_AI_MODEL_ID", "")).strip()
    if not primary_provider and legacy_bedrock_model:
        primary_provider = "bedrock"
        primary_model = primary_model or legacy_bedrock_model

    primary_cfg = {
        "slot": "primary",
        "provider": primary_provider,
        "model_id": primary_model,
        "base_url": str(ssm_primary.get("base_url") or os.environ.get("PRIMARY_AI_BASE_URL", "")).strip(),
        "api_key_ssm_param": str(
            ssm_primary.get("api_key_ssm_param")
            or os.environ.get("PRIMARY_AI_API_KEY_SSM_PARAM", "/openfallguard/primary-ai-api-key")
        ).strip(),
    }

    if primary_cfg["provider"] not in SUPPORTED_AI_PROVIDERS or not primary_cfg["model_id"]:
        raise ValueError(
            "Primary AI provider and model ID are required. Configure them via the /admin/ai settings page "
            "or deployment parameters."
        )
    if primary_cfg["provider"] == "openai" and not (
        primary_cfg["base_url"].startswith("https://") or primary_cfg["base_url"].startswith("http://")
    ):
        raise ValueError(
            "Primary AI Base URL is required for OpenAI-compatible mode (must start with https:// or http://)."
        )

    backup_provider = str(ssm_backup.get("provider") or os.environ.get("BACKUP_AI_PROVIDER", "")).strip().lower()
    backup_model = str(ssm_backup.get("model_id") or os.environ.get("BACKUP_AI_MODEL_ID", "")).strip()
    backup_base_url = str(ssm_backup.get("base_url") or os.environ.get("BACKUP_AI_BASE_URL", "")).strip()

    if not backup_provider or backup_provider == "none" or not backup_model:
        return primary_cfg, None

    backup_cfg = {
        "slot": "backup",
        "provider": backup_provider,
        "model_id": backup_model,
        "base_url": backup_base_url,
        "api_key_ssm_param": str(
            ssm_backup.get("api_key_ssm_param")
            or os.environ.get("BACKUP_AI_API_KEY_SSM_PARAM", "/openfallguard/backup-ai-api-key")
        ).strip(),
    }

    if backup_cfg["provider"] not in SUPPORTED_AI_PROVIDERS:
        raise ValueError(
            "Backup AI provider must be 'none', 'openai', or 'bedrock'."
        )
    if backup_cfg["provider"] == "openai" and not (
        backup_cfg["base_url"].startswith("https://") or backup_cfg["base_url"].startswith("http://")
    ):
        raise ValueError(
            "Backup AI Base URL is required for OpenAI-compatible mode (must start with https:// or http://)."
        )

    if (
        primary_cfg["provider"] == backup_cfg["provider"]
        and primary_cfg["model_id"] == backup_cfg["model_id"]
        and (primary_cfg["provider"] != "openai" or primary_cfg["base_url"] == backup_cfg["base_url"])
    ):
        logger.warning(
            "Primary and backup AI configs point to the same provider/model (%s/%s); "
            "configure a distinct backup model for real redundancy.",
            primary_cfg["provider"],
            primary_cfg["model_id"],
        )

    return primary_cfg, backup_cfg


def _invoke_ai_provider(
    cfg: dict,
    bedrock_client,
    ssm_client,
    http_request,
    blocks: list,
    system_prompt: str = SYSTEM_PROMPT,
) -> dict:
    if cfg["provider"] == "bedrock":
        return _call_bedrock_provider(bedrock_client, cfg["model_id"], blocks, system_prompt=system_prompt)
    if cfg["provider"] == "openai":
        return _call_openai_provider(
            http_request,
            ssm_client,
            cfg["model_id"],
            cfg["base_url"],
            cfg["api_key_ssm_param"],
            blocks,
            system_prompt=system_prompt,
        )
    raise ValueError(f"Unsupported AI provider: {cfg['provider']}")


def _describe_error_safely(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTPError({exc.code})"
    return type(exc).__name__


def _verify_with_failover(
    primary_cfg: dict,
    backup_cfg: dict,
    bedrock_client,
    ssm_client,
    http_request,
    blocks: list,
    system_prompt: str = SYSTEM_PROMPT,
) -> tuple:
    """Invoke primary AI provider; on HTTP 502 or ANY exception, fail over to backup if configured."""
    try:
        verdict = _invoke_ai_provider(
            primary_cfg,
            bedrock_client,
            ssm_client,
            http_request,
            blocks,
            system_prompt=system_prompt,
        )
        return verdict, {
            "ai_slot": "primary",
            "ai_provider": primary_cfg["provider"],
            "ai_model": primary_cfg["model_id"],
            "failover_used": False,
        }
    except Exception as primary_exc:
        primary_err = _describe_error_safely(primary_exc)
        if not backup_cfg:
            logger.error(
                "Primary AI verification failed provider=%s model=%s error=%s (no backup AI provider configured)",
                primary_cfg["provider"],
                primary_cfg["model_id"],
                primary_err,
            )
            raise RuntimeError(
                f"Primary AI verification failed ({primary_cfg['provider']}: {primary_err}) and no backup AI provider is configured"
            ) from primary_exc
        logger.warning(
            "Primary AI verification failed provider=%s model=%s error=%s; failing over to backup provider=%s model=%s",
            primary_cfg["provider"],
            primary_cfg["model_id"],
            primary_err,
            backup_cfg["provider"],
            backup_cfg["model_id"],
        )
        try:
            verdict = _invoke_ai_provider(
                backup_cfg,
                bedrock_client,
                ssm_client,
                http_request,
                blocks,
                system_prompt=system_prompt,
            )
            logger.info(
                "Backup AI verification succeeded provider=%s model=%s",
                backup_cfg["provider"],
                backup_cfg["model_id"],
            )
            return verdict, {
                "ai_slot": "backup",
                "ai_provider": backup_cfg["provider"],
                "ai_model": backup_cfg["model_id"],
                "failover_used": True,
                "primary_error": primary_err,
            }
        except Exception as backup_exc:
            backup_err = _describe_error_safely(backup_exc)
            logger.error(
                "Both primary (%s/%s: %s) and backup (%s/%s: %s) AI providers failed",
                primary_cfg["provider"],
                primary_cfg["model_id"],
                primary_err,
                backup_cfg["provider"],
                backup_cfg["model_id"],
                backup_err,
            )
            raise RuntimeError(
                f"Both primary ({primary_cfg['provider']}: {primary_err}) and "
                f"backup ({backup_cfg['provider']}: {backup_err}) AI verification failed"
            ) from backup_exc


def _record_weekly_stats(dynamodb_resource, table_name: str, device_id: str, is_confirmed_fall: bool) -> None:
    if not table_name or not device_id:
        return
    try:
        dynamodb_resource.Table(table_name).update_item(
            Key={"device_id": device_id},
            UpdateExpression=(
                "ADD weekly_screened :one, weekly_false_positives :fp, weekly_confirmed_falls :cf"
            ),
            ExpressionAttributeValues={
                ":one": 1,
                ":fp": 0 if is_confirmed_fall else 1,
                ":cf": 1 if is_confirmed_fall else 0,
            },
        )
    except Exception as exc:
        logger.warning("Weekly stats update failed device_id=%s: %s", device_id, type(exc).__name__)


def _send_telegram_fall_alert(
    http_request,
    bot_token: str,
    chat_id: str,
    event_frames: list,
    room_name: str,
    reason: str,
    confidence: float,
    wait_seconds: int,
    ack_url: str,
) -> bool:
    if not bot_token or not chat_id:
        return False
    base = f"https://api.telegram.org/bot{bot_token}"
    try:
        caption = f"🚨 Fall Alert: {room_name} (Confidence {confidence:.0%})\nAI observation: {reason}"
        if len(event_frames) == 1:
            body, content_type = _encode_multipart(
                {"chat_id": chat_id, "caption": caption},
                [("photo", "frame1.jpg", "image/jpeg", event_frames[0][1])],
            )
            http_request(f"{base}/sendPhoto", body, content_type)
        else:
            media = []
            files = []
            for idx, (_, frame_bytes) in enumerate(event_frames):
                attach_name = f"frame{idx}"
                item = {"type": "photo", "media": f"attach://{attach_name}"}
                if idx == 0:
                    item["caption"] = f"{caption}\n({len(event_frames)} sequential frames)"
                media.append(item)
                files.append((attach_name, f"{attach_name}.jpg", "image/jpeg", frame_bytes))
            body, content_type = _encode_multipart(
                {"chat_id": chat_id, "media": json.dumps(media, ensure_ascii=False)},
                files,
            )
            http_request(f"{base}/sendMediaGroup", body, content_type)

        msg_payload = {
            "chat_id": chat_id,
            "text": (
                f"Click the button below within {wait_seconds}s to confirm or mark as false positive "
                f"and cancel automated escalation:\n{DISCLAIMER}"
            ),
        }
        if ack_url.startswith("http"):
            msg_payload["reply_markup"] = {
                "inline_keyboard": [
                    [{"text": "👁 View & Confirm / Mark False Positive", "url": ack_url}]
                ]
            }
        http_request(
            f"{base}/sendMessage",
            json.dumps(msg_payload, ensure_ascii=False).encode("utf-8"),
            "application/json",
        )
        logger.info("Telegram fall alert sent")
        return True
    except Exception as exc:
        logger.error("Telegram alert failed error=%s", type(exc).__name__)
        return False


def _send_webhook_fall_alert(
    http_request,
    webhook_url: str,
    event_id: str,
    device_id: str,
    room_name: str,
    confidence: float,
    frames_analyzed: int,
    reason: str,
    ack_url: str,
    message: str,
) -> bool:
    if not webhook_url:
        return False
    payload = {
        "event_type": "fall_alert",
        "title": f"Fall Alert: {room_name}",
        "event_id": event_id,
        "device_id": device_id,
        "room_name": room_name,
        "confidence": round(confidence, 3),
        "frames_analyzed": frames_analyzed,
        "reason": reason,
        "ack_url": ack_url,
        "message": message,
        "text": message,
        "content": message,
        "timestamp": int(time.time()),
    }
    try:
        http_request(
            webhook_url,
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            "application/json",
        )
        logger.info("Webhook fall alert sent event_id=%s", event_id)
        return True
    except Exception as exc:
        logger.error("Webhook alert failed event_id=%s error=%s", event_id, type(exc).__name__)
        return False


def _send_pushover_normal_alert(
    http_request,
    app_token: str,
    user_key: str,
    room_name: str,
    reason: str,
    confidence: float,
    wait_seconds: int,
    ack_url: str,
    event_frames: list,
) -> bool:
    if not (app_token and user_key):
        return False
    payload = {
        "token": app_token,
        "user": user_key,
        "title": f"OpenFallGuard Alert: {room_name}",
        "message": f"Possible fall ({confidence:.0%}). {reason} Tap link to confirm within {wait_seconds}s.",
        "priority": "0",
    }
    if ack_url and ack_url.startswith("http"):
        payload["url"] = ack_url
        payload["url_title"] = "View Snapshot & Cancel Escalation"
    if event_frames:
        latest_key, latest_bytes = event_frames[-1]
        if latest_bytes and len(latest_bytes) <= 2_500_000:
            fmt = _image_format_for_key(latest_key) or "jpeg"
            payload["attachment_base64"] = base64.b64encode(latest_bytes).decode("ascii")
            payload["attachment_type"] = f"image/{fmt}"
    try:
        body = urllib.parse.urlencode(payload).encode("utf-8")
        status, _ = http_request(PUSHOVER_API_URL, body, "application/x-www-form-urlencoded")
        if status < 200 or status >= 300:
            raise RuntimeError(f"HTTP {status}")
        logger.info("Pushover normal Channel 1 alert sent")
        return True
    except Exception as exc:
        logger.warning("Pushover normal Channel 1 alert failed error=%s", type(exc).__name__)
        return False


def _default_smtp_send(
    host: str,
    port: int,
    username: str,
    password: str,
    from_email: str,
    to_emails: list,
    subject: str,
    text_body: str,
    html_body: str,
    inline_images: list = None,
    timeout: float = 12.0,
) -> None:
    root = MIMEMultipart("related")
    root["Subject"] = subject
    root["From"] = formataddr(("OpenFallGuard", from_email))
    root["To"] = ", ".join(to_emails)
    root["Date"] = formatdate(localtime=True)
    root["Message-ID"] = make_msgid(domain=from_email.split("@", 1)[-1] if "@" in from_email else None)

    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText(text_body, "plain", "utf-8"))
    alt.attach(MIMEText(html_body, "html", "utf-8"))
    root.attach(alt)

    for cid, img_bytes, subtype in (inline_images or []):
        img_part = MIMEImage(img_bytes, _subtype=subtype or "jpeg")
        img_part.add_header("Content-ID", f"<{cid}>")
        img_part.add_header("Content-Disposition", "inline", filename=f"{cid}.{subtype or 'jpg'}")
        root.attach(img_part)

    context = ssl.create_default_context()
    if int(port) == 465:
        with smtplib.SMTP_SSL(host, int(port), timeout=timeout, context=context) as server:
            server.login(username, password)
            server.sendmail(from_email, to_emails, root.as_string())
    else:
        with smtplib.SMTP(host, int(port), timeout=timeout) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            server.login(username, password)
            server.sendmail(from_email, to_emails, root.as_string())


def _resolve_smtp_settings(esc_cfg: dict, esc_secrets: dict) -> dict:
    host = str(esc_cfg.get("smtp_host") or "").strip()
    init_ch = str(esc_cfg.get("initial_channel") or "").strip().lower()
    if init_ch and init_ch != "smtp":
        return {}
    provider = str(esc_cfg.get("email_provider") or ("smtp" if host else "sns")).strip().lower()
    if not host or provider == "sns":
        return {}
    username = str(esc_cfg.get("smtp_username") or "").strip()
    password = str(esc_secrets.get("smtp_password") or "").strip()
    to_raw = str(esc_cfg.get("smtp_to_emails") or "").strip() or os.environ.get("ALERT_EMAIL", "").strip()
    to_emails = [p.strip() for p in re.split(r"[,;\n]+", to_raw) if p.strip()]
    if not (username and password and to_emails):
        return {}
    try:
        port = int(esc_cfg.get("smtp_port") or 465)
    except (TypeError, ValueError):
        port = 465
    from_email = str(esc_cfg.get("smtp_from_email") or "").strip() or username
    return {
        "host": host,
        "port": port,
        "username": username,
        "password": password,
        "from_email": from_email,
        "to_emails": to_emails,
        "inline_photos": True,
    }


def process_s3_event(bucket: str, key: str, clients=None, http_request=None, smtp_send=None) -> dict:
    s3_client, dynamodb_resource, bedrock_client, sns_client, sfn_client, ssm_client = _unpack_clients(clients)
    req_fn = http_request or _default_http_request
    smtp_fn = smtp_send or _default_smtp_send

    esc_cfg = _load_ssm_json(ssm_client, os.environ.get("ESCALATION_CONFIG_SSM_PARAM", ""), with_decryption=True)
    esc_secrets = _load_ssm_json(ssm_client, os.environ.get("ESCALATION_SECRETS_SSM_PARAM", ""), with_decryption=True)

    devices_table = os.environ.get("DEVICES_TABLE", "")
    events_table_name = os.environ.get("EVENTS_TABLE", "")
    alert_topic_arn = os.environ.get("ALERT_TOPIC_ARN", "")
    min_confidence = float(os.environ.get("MIN_CONFIDENCE", "0.75"))
    sfn_arn = os.environ.get("ESCALATION_STATE_MACHINE_ARN", "")
    raw_wait = esc_cfg.get("escalation_wait_seconds") if "escalation_wait_seconds" in esc_cfg else os.environ.get("ESCALATION_WAIT_SECONDS", "120")
    raw_backup_wait = esc_cfg.get("backup_escalation_wait_seconds") if "backup_escalation_wait_seconds" in esc_cfg else os.environ.get("BACKUP_ESCALATION_WAIT_SECONDS", "120")
    try:
        wait_seconds = max(1, int(raw_wait))
    except (TypeError, ValueError):
        wait_seconds = 120
    try:
        backup_wait_seconds = max(1, int(raw_backup_wait))
    except (TypeError, ValueError):
        backup_wait_seconds = 120
    ack_api_base = os.environ.get("ACK_API_BASE_URL", "").rstrip("/")
    max_ref_images = max(0, min(6, int(os.environ.get("MAX_REFERENCE_IMAGES", str(DEFAULT_MAX_REFERENCE_IMAGES)))))
    init_channel = str(esc_cfg.get("initial_channel") or "").strip().lower()
    allow_chat = (not init_channel) or (init_channel == "telegram")
    telegram_token = str(esc_secrets.get("telegram_bot_token") or os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip() if allow_chat else ""
    telegram_chat_id = (
        (
            str(esc_cfg.get("telegram_chat_id") or "").strip()
            if "telegram_chat_id" in esc_cfg
            else os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        )
        if allow_chat
        else ""
    )
    webhook_url = str(esc_secrets.get("webhook_url") or os.environ.get("WEBHOOK_URL", "")).strip() if allow_chat else ""

    primary_cfg, backup_cfg = _load_ai_provider_configs(ssm_client=ssm_client)

    device_id = _extract_device_id(key)
    device_ctx = _load_device_context(dynamodb_resource, devices_table, device_id)
    room_name = device_ctx.get("room_name", device_id)

    trigger_obj = s3_client.get_object(Bucket=bucket, Key=key)
    trigger_bytes = trigger_obj["Body"].read()
    metadata = trigger_obj.get("Metadata") or {}
    lowered_meta = {str(k).lower(): str(v) for k, v in metadata.items()}
    burst_interval = lowered_meta.get("burst-interval-seconds", "").strip()

    earlier_keys = _parse_burst_keys(metadata, device_id, key)
    event_frames = []
    for earlier_key in earlier_keys:
        try:
            frame_bytes = s3_client.get_object(Bucket=bucket, Key=earlier_key)["Body"].read()
            event_frames.append((earlier_key, frame_bytes))
        except Exception as exc:
            logger.warning("Skipping unreadable burst frame for device_id=%s: %s", device_id, exc)
    event_frames.append((key, trigger_bytes))

    all_event_keys = [frame_key for frame_key, _ in event_frames]
    cleanup_keys = list(dict.fromkeys(earlier_keys + [key]))

    blocks = _build_multimodal_blocks(
        s3_client,
        bucket,
        device_id,
        event_frames,
        device_ctx,
        burst_interval_seconds=burst_interval,
        max_reference_images=max_ref_images,
    )

    system_prompt = _load_template(s3_client, bucket, "prompts/verify_system.txt", SYSTEM_PROMPT)

    verdict, ai_meta = _verify_with_failover(
        primary_cfg,
        backup_cfg,
        bedrock_client,
        ssm_client,
        req_fn,
        blocks,
        system_prompt=system_prompt,
    )
    is_confirmed_fall = bool(verdict["is_fall"] and verdict["confidence"] >= min_confidence)
    safe_reason = " ".join(str(verdict.get("reason", "")).split())[:200]
    logger.info(
        "Verification complete device_id=%s frames=%d slot=%s provider=%s model=%s failover=%s is_fall=%s confidence=%.2f reason=%s",
        device_id,
        len(event_frames),
        ai_meta["ai_slot"],
        ai_meta["ai_provider"],
        ai_meta["ai_model"],
        ai_meta["failover_used"],
        verdict["is_fall"],
        verdict["confidence"],
        safe_reason,
    )

    _record_weekly_stats(dynamodb_resource, devices_table, device_id, is_confirmed_fall=is_confirmed_fall)

    if is_confirmed_fall:
        event_id = uuid.uuid4().hex
        ack_token = secrets.token_urlsafe(24)
        now = int(time.time())

        if events_table_name:
            dynamodb_resource.Table(events_table_name).put_item(
                Item={
                    "event_id": event_id,
                    "device_id": device_id,
                    "room_name": room_name,
                    "s3_key": key,
                    "s3_keys": all_event_keys,
                    "ack_token": ack_token,
                    "status": "PENDING",
                    "confidence": str(round(verdict["confidence"], 3)),
                    "reason": verdict["reason"],
                    "ai_provider": ai_meta["ai_provider"],
                    "ai_model": ai_meta["ai_model"],
                    "ai_slot": ai_meta["ai_slot"],
                    "created_at": now,
                    "ttl": now + 86400,
                }
            )

        ack_url = f"{ack_api_base}/events/{event_id}?token={ack_token}" if ack_api_base else "(Ack API not configured)"

        alert_template = _load_template(s3_client, bucket, "alerts/fall_alert.txt", DEFAULT_FALL_ALERT_TEMPLATE)
        message = alert_template.format_map(
            _SafeFormatDict(
                room_name=room_name,
                device_id=device_id,
                frames_analyzed=len(event_frames),
                confidence_pct=f"{verdict['confidence']:.0%}",
                reason=verdict["reason"],
                wait_seconds=wait_seconds,
                ack_url=ack_url,
                disclaimer=DISCLAIMER,
            )
        )

        telegram_sent = _send_telegram_fall_alert(
            req_fn,
            telegram_token,
            telegram_chat_id,
            event_frames,
            room_name,
            verdict["reason"],
            verdict["confidence"],
            wait_seconds,
            ack_url,
        )
        webhook_sent = _send_webhook_fall_alert(
            req_fn,
            webhook_url,
            event_id,
            device_id,
            room_name,
            verdict["confidence"],
            len(event_frames),
            verdict["reason"],
            ack_url,
            message,
        )

        esc_channel = str(esc_cfg.get("escalation_channel") or "").strip().lower()
        po_ch1_enabled = (esc_channel == "pushover") and bool(esc_cfg.get("pushover_channel1_normal", False))
        pushover_normal_sent = False
        if po_ch1_enabled:
            po_app = str(esc_secrets.get("pushover_app_token") or os.environ.get("PUSHOVER_APP_TOKEN", "")).strip()
            po_user = str(esc_secrets.get("pushover_user_key") or os.environ.get("PUSHOVER_USER_KEY", "")).strip()
            pushover_normal_sent = _send_pushover_normal_alert(
                req_fn,
                po_app,
                po_user,
                room_name,
                verdict["reason"],
                verdict["confidence"],
                wait_seconds,
                ack_url,
                event_frames,
            )

        smtp_cfg = _resolve_smtp_settings(esc_cfg, esc_secrets)
        smtp_sent = False
        email_subject = f"Fall Alert: {room_name}"
        if smtp_cfg:
            inline_images = []
            inline_html_parts = []
            if smtp_cfg["inline_photos"]:
                total_frames = len(event_frames)
                for idx, (frame_key, frame_bytes) in enumerate(event_frames, start=1):
                    cid = f"frame{idx}"
                    subtype = _image_format_for_key(frame_key) or "jpeg"
                    inline_images.append((cid, frame_bytes, subtype))
                    caption = (
                        f"<div style='font-size:12px;color:#64748b;margin:8px 0 4px 0;'>Frame {idx} of {total_frames}</div>"
                        if total_frames > 1
                        else ""
                    )
                    inline_html_parts.append(
                        f"{caption}<img src='cid:{cid}' alt='Event Snapshot {idx}' "
                        f"style='width:100%;max-width:552px;border-radius:8px;border:1px solid #cbd5e1;display:block;margin-bottom:10px;'/>"
                    )
            html_template = _load_template(
                s3_client,
                bucket,
                "emails/fall_alert.html",
                DEFAULT_FALL_ALERT_HTML_TEMPLATE,
            )
            html_body = html_template.format_map(
                _SafeFormatDict(
                    room_name=html.escape(room_name),
                    device_id=html.escape(device_id),
                    frames_analyzed=len(event_frames),
                    confidence_pct=f"{verdict['confidence']:.0%}",
                    reason=html.escape(verdict["reason"]),
                    wait_seconds=wait_seconds,
                    ack_url=html.escape(ack_url),
                    inline_images_html="".join(inline_html_parts),
                    disclaimer=html.escape(DISCLAIMER),
                )
            )
            try:
                smtp_fn(
                    host=smtp_cfg["host"],
                    port=smtp_cfg["port"],
                    username=smtp_cfg["username"],
                    password=smtp_cfg["password"],
                    from_email=smtp_cfg["from_email"],
                    to_emails=smtp_cfg["to_emails"],
                    subject=email_subject,
                    text_body=message,
                    html_body=html_body,
                    inline_images=inline_images,
                )
                smtp_sent = True
                logger.info("SMTP rich HTML fall alert sent event_id=%s inline_images=%d", event_id, len(inline_images))
            except Exception as exc:
                logger.warning(
                    "SMTP fall alert failed event_id=%s error=%s; falling back to SNS",
                    event_id,
                    type(exc).__name__,
                )

        # If Channel 1 is explicitly Telegram and Telegram succeeded, skip redundant SNS; otherwise fall back to SNS
        skip_sns = smtp_sent or (init_channel == "telegram" and telegram_sent)
        if not skip_sns and alert_topic_arn:
            sns_client.publish(
                TopicArn=alert_topic_arn,
                Subject=email_subject,
                Message=message,
            )

        if sfn_arn:
            sfn_client.start_execution(
                stateMachineArn=sfn_arn,
                name=f"fall-{event_id}",
                input=json.dumps(
                    {
                        "event_id": event_id,
                        "wait_seconds": wait_seconds,
                        "backup_wait_seconds": backup_wait_seconds,
                    }
                ),
            )

        return {
            "action": "alert_sent_and_escalation_started",
            "event_id": event_id,
            "device_id": device_id,
            "frames_analyzed": len(event_frames),
            "telegram_sent": telegram_sent,
            "webhook_sent": webhook_sent,
            "smtp_sent": smtp_sent,
            "pushover_normal_sent": pushover_normal_sent,
            "verdict": verdict,
            **ai_meta,
        }

    # False positive: delete all snapshot(s) immediately for privacy
    for frame_key in cleanup_keys:
        s3_client.delete_object(Bucket=bucket, Key=frame_key)
    return {
        "action": "deleted_false_positive",
        "device_id": device_id,
        "frames_deleted": len(cleanup_keys),
        "verdict": verdict,
        **ai_meta,
    }


def lambda_handler(event, context):
    results = []
    for record in (event or {}).get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        key = unquote_plus(record["s3"]["object"]["key"])
        if not key.startswith("events/"):
            continue
        results.append(process_s3_event(bucket, key))
    return {"statusCode": 200, "results": results}
