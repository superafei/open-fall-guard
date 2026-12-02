import base64
import hmac
import html
import json
import logging
import os
import re
import time
import urllib.parse
import urllib.request

logger = logging.getLogger()
logger.setLevel(logging.INFO)

ACKABLE_STATUSES = {"PENDING", "ESCALATED_PRIMARY"}
SAFE_DEVICE_ID_RE = re.compile(r"[^A-Za-z0-9._-]+")
DEFAULT_SSM_CACHE_TTL_SECONDS = 60
_SSM_CACHE = {}
FALSE_POSITIVE_HINT = (
    "(Once authorized, these confirmed false-positive images will be used to better improve your model "
    "by including them in future AI prompts.)"
)
DISCLAIMER_HTML = (
    "<p style='font-size:12px;color:#64748b;margin-top:20px;border-top:1px solid #e2e8f0;padding-top:10px;'>"
    "Disclaimer: OpenFallGuard is an auxiliary home safety prototype only — NOT a medical device, "
    "and must never replace professional care or emergency services (911)."
    "</p>"
)


def _get_clients():
    import boto3

    return boto3.resource("dynamodb"), boto3.client("s3"), boto3.client("ssm")


def _unpack_clients(clients):
    if clients is None:
        return _get_clients()
    if len(clients) == 2:
        ddb, s3 = clients
        return ddb, s3, None
    return clients


def _ssm_cache_ttl() -> float:
    return max(0.0, float(os.environ.get("SSM_CACHE_TTL_SECONDS", str(DEFAULT_SSM_CACHE_TTL_SECONDS))))


def _load_ssm_json(ssm_client, param_name: str, now: float = None) -> dict:
    name = str(param_name or "").strip()
    if not name or ssm_client is None:
        return {}
    ts = time.time() if now is None else float(now)
    ttl = _ssm_cache_ttl()
    cached = _SSM_CACHE.get(name)
    if cached is not None and (ts - cached[1]) < ttl:
        return cached[0]
    try:
        resp = ssm_client.get_parameter(Name=name, WithDecryption=True)
        raw = str((resp.get("Parameter") or {}).get("Value", "")).strip()
        parsed = json.loads(raw) if raw else {}
        if isinstance(parsed, dict):
            _SSM_CACHE[name] = (parsed, ts)
            return parsed
    except Exception:
        pass
    _SSM_CACHE[name] = ({}, ts)
    return {}


def _default_http_request(url: str, body: bytes, content_type: str, timeout: float = 8.0) -> tuple:
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": content_type},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return getattr(resp, "status", 200), resp.read().decode("utf-8", errors="replace")


def _html_response(status_code: int, body: str) -> dict:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "text/html; charset=utf-8",
            "Cache-Control": "no-store",
        },
        "body": body,
    }


def _safe_device_id(device_id: str) -> str:
    cleaned = SAFE_DEVICE_ID_RE.sub("-", str(device_id or "").strip()).strip("-")
    return cleaned[:64] or "unknown-device"


def _archive_false_positive_snapshot(s3_client, bucket: str, item: dict, ts: int) -> str:
    source_key = str(item.get("s3_key", "")).strip()
    if not bucket or not source_key:
        return ""
    device_id = _safe_device_id(item.get("device_id", "unknown-device"))
    event_id = _safe_device_id(item.get("event_id", "evt"))
    dest_key = f"artifacts/reference_images/false-positives/{device_id}/{ts}_{event_id}.jpg"
    try:
        img_bytes = s3_client.get_object(Bucket=bucket, Key=source_key)["Body"].read()
        s3_client.put_object(
            Bucket=bucket,
            Key=dest_key,
            Body=img_bytes,
            ContentType="image/jpeg",
        )
        logger.info("Archived authorized false-positive reference device_id=%s event_id=%s", device_id, event_id)
        return dest_key
    except Exception as exc:
        logger.warning("Failed to archive false-positive reference event_id=%s: %s", event_id, type(exc).__name__)
        return ""


def _notify_family_closure(http_request, room_name: str, resolution: str, saved_ref: bool, ssm_client=None) -> None:
    esc_cfg = _load_ssm_json(ssm_client, os.environ.get("ESCALATION_CONFIG_SSM_PARAM", ""))
    esc_secrets = _load_ssm_json(ssm_client, os.environ.get("ESCALATION_SECRETS_SSM_PARAM", ""))

    telegram_token = str(esc_secrets.get("telegram_bot_token") or os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip()
    telegram_chat_id = (
        str(esc_cfg.get("telegram_chat_id") or "").strip()
        if "telegram_chat_id" in esc_cfg
        else os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    )
    webhook_url = str(esc_secrets.get("webhook_url") or os.environ.get("WEBHOOK_URL", "")).strip()

    if resolution == "FALSE_POSITIVE":
        ref_note = " Snapshot archived to your AI reference folder as authorized." if saved_ref else ""
        text = f"ℹ️ Marked as False Positive: Alert for {room_name} is closed and pending automated calls are cancelled.{ref_note}"
        event_type = "ack_false_positive"
    else:
        text = f"✅ Confirmed: Fall alert for {room_name} was handled by family and pending automated calls are cancelled."
        event_type = "ack_confirmed"

    if telegram_token and telegram_chat_id:
        try:
            http_request(
                f"https://api.telegram.org/bot{telegram_token}/sendMessage",
                json.dumps({"chat_id": telegram_chat_id, "text": text}, ensure_ascii=False).encode("utf-8"),
                "application/json",
            )
        except Exception as exc:
            logger.warning("Telegram closure notice failed error=%s", type(exc).__name__)

    if webhook_url:
        try:
            payload = {
                "event_type": event_type,
                "room_name": room_name,
                "resolution": resolution,
                "saved_reference_image": saved_ref,
                "message": text,
                "text": text,
                "content": text,
                "timestamp": int(time.time()),
            }
            http_request(
                webhook_url,
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                "application/json",
            )
        except Exception as exc:
            logger.warning("Webhook closure notice failed error=%s", type(exc).__name__)


def _parse_action_from_event(event: dict) -> str:
    raw_body = event.get("body") or ""
    if raw_body and event.get("isBase64Encoded"):
        try:
            raw_body = base64.b64decode(raw_body).decode("utf-8", errors="replace")
        except Exception:
            raw_body = ""
    if raw_body:
        parsed = urllib.parse.parse_qs(raw_body)
        values = parsed.get("action")
        if values:
            return str(values[0]).strip().lower()
    query_action = (event.get("queryStringParameters") or {}).get("action", "")
    return str(query_action).strip().lower() or "confirm"


def handle_ack_request(
    method: str,
    event_id: str,
    token: str,
    action: str = "confirm",
    clients=None,
    http_request=None,
) -> dict:
    dynamodb_resource, s3_client, ssm_client = _unpack_clients(clients)
    req_fn = http_request or _default_http_request

    table_name = os.environ.get("EVENTS_TABLE", "")
    bucket = os.environ.get("EVENTS_BUCKET", "")
    presigned_ttl = int(os.environ.get("PRESIGNED_URL_TTL_SECONDS", "900"))

    if not event_id or not token:
        return _html_response(400, "<h2>Missing event_id or token</h2>")

    table = dynamodb_resource.Table(table_name)
    item = table.get_item(Key={"event_id": event_id}).get("Item")
    if not item:
        return _html_response(404, "<h2>Alert event not found or expired</h2>")

    expected_token = str(item.get("ack_token", ""))
    if not expected_token or not hmac.compare_digest(expected_token, token):
        return _html_response(403, "<h2>Invalid acknowledgement token</h2>")

    raw_room_name = str(item.get("room_name", "Unknown Room"))
    room_name = html.escape(raw_room_name)
    reason = html.escape(str(item.get("reason", "")))
    status = str(item.get("status", "PENDING"))

    # POST: explicit human button click -> mark ACKED and cancel any pending escalation calls
    if method.upper() == "POST":
        normalized_action = "false_positive" if str(action).strip().lower() == "false_positive" else "confirm"
        resolution = "FALSE_POSITIVE" if normalized_action == "false_positive" else "CONFIRMED"
        saved_ref_key = ""

        if status in ACKABLE_STATUSES:
            ts = int(time.time())
            if resolution == "FALSE_POSITIVE":
                saved_ref_key = _archive_false_positive_snapshot(s3_client, bucket, item, ts)

            update_expr = "SET #s = :acked, acked_at = :ts, ack_resolution = :res"
            expr_values = {":acked": "ACKED", ":ts": ts, ":res": resolution}
            if saved_ref_key:
                update_expr += ", saved_reference_key = :ref_key"
                expr_values[":ref_key"] = saved_ref_key

            table.update_item(
                Key={"event_id": event_id},
                UpdateExpression=update_expr,
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues=expr_values,
            )
            status = "ACKED"
            logger.info("Event acknowledged via POST event_id=%s resolution=%s", event_id, resolution)
            _notify_family_closure(req_fn, raw_room_name, resolution, saved_ref=bool(saved_ref_key), ssm_client=ssm_client)

        if resolution == "FALSE_POSITIVE":
            title_text = f"Marked as False Positive: {room_name}"
            detail_html = (
                "<p>Status: <strong>ACKED (False Positive)</strong>. Pending automated phone calls have been cancelled.</p>"
                "<p style='padding:10px;background:#f0fdf4;border:1px solid #bbf7d0;border-radius:6px;color:#166534;'>"
                "Thank you for your feedback. As authorized, this snapshot has been saved to your private AI reference "
                "folder and will be included in future AI prompts to help reduce similar false alarms."
                "</p>"
            )
        else:
            title_text = f"Confirmed: {room_name}"
            detail_html = (
                f"<p>Status: <strong>{html.escape(status)}</strong>. Pending automated phone calls have been cancelled.</p>"
            )

        return _html_response(
            200,
            f"<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<style>body{{font-family:system-ui,sans-serif;max-width:520px;margin:40px auto;padding:0 16px;color:#0f172a;}}</style></head>"
            f"<body><h2>{title_text}</h2>"
            f"{detail_html}"
            f"<p>AI observation: {reason}</p>{DISCLAIMER_HTML}</body></html>",
        )

    # GET: display snapshot(s) + POST buttons (safe against Apple Mail / Outlook link prefetchers)
    s3_keys = item.get("s3_keys") or ([item["s3_key"]] if item.get("s3_key") else [])
    images_html_parts = []
    total_frames = len(s3_keys)
    for idx, frame_key in enumerate(s3_keys, start=1):
        img_url = s3_client.generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket, "Key": frame_key},
            ExpiresIn=presigned_ttl,
        )
        safe_img_url = html.escape(img_url)
        caption = (
            f"<div style='font-size:12px;color:#475569;margin-top:10px;'>Frame {idx} / {total_frames}</div>"
            if total_frames > 1
            else ""
        )
        images_html_parts.append(f"{caption}<img src='{safe_img_url}' alt='Event Snapshot {idx}'/>")
    images_html = "".join(images_html_parts)

    safe_action = html.escape(f"?token={token}")
    primary_notice = (
        "<p style='padding:10px;background:#fef3c7;border-radius:6px;color:#92400e;'>"
        "Primary contact escalation was triggered; click a button below to cancel backup contact escalation."
        "</p>"
        if status == "ESCALATED_PRIMARY"
        else ""
    )

    if status in ACKABLE_STATUSES:
        action_block = (
            f"{primary_notice}"
            f"<form method='POST' action='{safe_action}' style='margin-bottom:12px;'>"
            f"<input type='hidden' name='action' value='confirm'/>"
            f"<button type='submit' style='width:100%;padding:16px;font-size:18px;font-weight:700;"
            f"background:#1d4ed8;color:#fff;border:none;border-radius:8px;cursor:pointer;'>"
            f"Confirm &amp; Cancel Call</button></form>"
            f"<form method='POST' action='{safe_action}'>"
            f"<input type='hidden' name='action' value='false_positive'/>"
            f"<button type='submit' style='width:100%;padding:14px;font-size:16px;font-weight:600;"
            f"background:#f8fafc;color:#0f172a;border:2px solid #94a3b8;border-radius:8px;cursor:pointer;'>"
            f"False Positive (Cancel Call)</button>"
            f"<p style='font-size:13px;color:#475569;margin:8px 0 0 0;line-height:1.5;'>"
            f"{html.escape(FALSE_POSITIVE_HINT)}</p>"
            f"</form>"
        )
    else:
        resolution_label = html.escape(str(item.get("ack_resolution", "")))
        extra = f" ({resolution_label})" if resolution_label else ""
        action_block = (
            f"<p style='padding:12px;background:#e2e8f0;border-radius:6px;'>"
            f"Status: <strong>{html.escape(status)}</strong>{extra} (already handled)</p>"
        )

    page = (
        f"<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>OpenFallGuard Alert</title>"
        f"<style>body{{font-family:system-ui,sans-serif;max-width:560px;margin:24px auto;padding:0 16px;color:#0f172a;}}"
        f"img{{width:100%;border-radius:8px;border:1px solid #cbd5e1;margin:8px 0 14px 0;}}</style></head>"
        f"<body><h2>Fall Alert Confirmation: {room_name}</h2>"
        f"<p><strong>AI observation:</strong> {reason}</p>"
        f"{images_html}"
        f"{action_block}"
        f"<p style='font-size:13px;color:#475569;margin-top:14px;'>"
        f"Note: Simply opening this page will NOT cancel the phone call. You must click a button above."
        f"</p>"
        f"{DISCLAIMER_HTML}"
        f"</body></html>"
    )
    return _html_response(200, page)


def lambda_handler(event, context):
    payload = event or {}
    method = (payload.get("requestContext") or {}).get("http", {}).get("method", "GET")
    event_id = (payload.get("pathParameters") or {}).get("event_id", "")
    token = (payload.get("queryStringParameters") or {}).get("token", "")
    action = _parse_action_from_event(payload) if method.upper() == "POST" else "confirm"
    return handle_ack_request(method, event_id, token, action=action)
