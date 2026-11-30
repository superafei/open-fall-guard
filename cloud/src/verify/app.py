import json
import logging
import os
import re
import secrets
import time
import urllib.request
import uuid
from urllib.parse import unquote_plus

logger = logging.getLogger()
logger.setLevel(logging.INFO)

MAX_BURST_FRAMES = 5
DEFAULT_MAX_REFERENCE_IMAGES = 4
IMAGE_FORMATS = {".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png"}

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
    "{disclaimer}\n"
)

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
    "Respond ONLY with a valid JSON object matching this exact schema: "
    '{"is_fall": true/false, "confidence": 0.0-1.0, "reason": "brief objective observation"}'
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
    )


def _default_http_request(url: str, body: bytes, content_type: str, timeout: float = 10.0) -> tuple:
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": content_type},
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
    cleaned = text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    data = json.loads(cleaned)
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
    if _add(_list_s3_image_keys(s3_client, bucket, f"artifacts/reference_images/false-positives/{device_id}/", newest_first=True), "false_positive"):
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


def _build_bedrock_content(
    s3_client,
    bucket: str,
    device_id: str,
    event_frames: list,
    device_ctx: dict,
    burst_interval_seconds: str = "",
    max_reference_images: int = DEFAULT_MAX_REFERENCE_IMAGES,
) -> list:
    content = []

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
            content.append({"text": label})
            content.append({"image": {"format": img_format, "source": {"bytes": ref_bytes}}})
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

    content.append({"text": prompt_text})

    if frame_count == 1:
        content.append({"image": {"format": "jpeg", "source": {"bytes": event_frames[0][1]}}})
    else:
        for idx, (_, frame_bytes) in enumerate(event_frames, start=1):
            label = f"Event Frame {idx} of {frame_count}" + (" (latest):" if idx == frame_count else ":")
            content.append({"text": label})
            content.append({"image": {"format": "jpeg", "source": {"bytes": frame_bytes}}})

    return content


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


def process_s3_event(bucket: str, key: str, clients=None, http_request=None) -> dict:
    s3_client, dynamodb_resource, bedrock_client, sns_client, sfn_client = clients or _get_clients()
    req_fn = http_request or _default_http_request

    devices_table = os.environ.get("DEVICES_TABLE", "")
    events_table_name = os.environ.get("EVENTS_TABLE", "")
    alert_topic_arn = os.environ.get("ALERT_TOPIC_ARN", "")
    model_id = os.environ.get("BEDROCK_MODEL_ID", "amazon.nova-lite-v1:0")
    min_confidence = float(os.environ.get("MIN_CONFIDENCE", "0.75"))
    sfn_arn = os.environ.get("ESCALATION_STATE_MACHINE_ARN", "")
    wait_seconds = int(os.environ.get("ESCALATION_WAIT_SECONDS", "120"))
    backup_wait_seconds = int(os.environ.get("BACKUP_ESCALATION_WAIT_SECONDS", "120"))
    ack_api_base = os.environ.get("ACK_API_BASE_URL", "").rstrip("/")
    max_ref_images = max(0, min(6, int(os.environ.get("MAX_REFERENCE_IMAGES", str(DEFAULT_MAX_REFERENCE_IMAGES)))))
    telegram_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    telegram_chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    webhook_url = os.environ.get("WEBHOOK_URL", "").strip()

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

    user_content = _build_bedrock_content(
        s3_client,
        bucket,
        device_id,
        event_frames,
        device_ctx,
        burst_interval_seconds=burst_interval,
        max_reference_images=max_ref_images,
    )

    response = bedrock_client.converse(
        modelId=model_id,
        system=[{"text": SYSTEM_PROMPT}],
        messages=[{"role": "user", "content": user_content}],
        inferenceConfig={"temperature": 0.0, "maxTokens": 256},
    )

    raw_text = response["output"]["message"]["content"][0]["text"]
    verdict = _parse_json_response(raw_text)
    is_confirmed_fall = bool(verdict["is_fall"] and verdict["confidence"] >= min_confidence)
    logger.info(
        "Verification complete device_id=%s frames=%d is_fall=%s confidence=%.2f",
        device_id,
        len(event_frames),
        verdict["is_fall"],
        verdict["confidence"],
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

        if alert_topic_arn:
            sns_client.publish(
                TopicArn=alert_topic_arn,
                Subject=f"Fall Alert: {room_name}",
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
            "verdict": verdict,
        }

    # False positive: delete all snapshot(s) immediately for privacy
    for frame_key in cleanup_keys:
        s3_client.delete_object(Bucket=bucket, Key=frame_key)
    return {
        "action": "deleted_false_positive",
        "device_id": device_id,
        "frames_deleted": len(cleanup_keys),
        "verdict": verdict,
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
