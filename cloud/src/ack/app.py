import hmac
import html
import logging
import os
import time

logger = logging.getLogger()
logger.setLevel(logging.INFO)

ACKABLE_STATUSES = {"PENDING", "ESCALATED_PRIMARY"}
DISCLAIMER_HTML = (
    "<p style='font-size:12px;color:#64748b;margin-top:20px;border-top:1px solid #e2e8f0;padding-top:10px;'>"
    "声明 / Disclaimer: OpenFallGuard 仅为辅助性居家安全原型，不是医疗器械，不能替代专业护理或 911 紧急呼叫。"
    " / Auxiliary home safety prototype only — not a medical device or replacement for emergency services (911)."
    "</p>"
)


def _get_clients():
    import boto3

    return boto3.resource("dynamodb"), boto3.client("s3")


def _html_response(status_code: int, body: str) -> dict:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "text/html; charset=utf-8",
            "Cache-Control": "no-store",
        },
        "body": body,
    }


def handle_ack_request(method: str, event_id: str, token: str, clients=None) -> dict:
    dynamodb_resource, s3_client = clients or _get_clients()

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

    room_name = html.escape(str(item.get("room_name", "Unknown Room")))
    reason = html.escape(str(item.get("reason", "")))
    status = str(item.get("status", "PENDING"))

    # POST: explicit human button click -> mark ACKED and cancel any pending escalation calls
    if method.upper() == "POST":
        if status in ACKABLE_STATUSES:
            table.update_item(
                Key={"event_id": event_id},
                UpdateExpression="SET #s = :acked, acked_at = :ts",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":acked": "ACKED", ":ts": int(time.time())},
            )
            status = "ACKED"
            logger.info("Event acknowledged via POST event_id=%s", event_id)

        return _html_response(
            200,
            f"<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<style>body{{font-family:system-ui,sans-serif;max-width:520px;margin:40px auto;padding:0 16px;color:#0f172a;}}</style></head>"
            f"<body><h2>已确认：{room_name}</h2>"
            f"<p>当前状态：<strong>{html.escape(status)}</strong>。系统已取消后续自动外呼电话。</p>"
            f"<p>AI 判断摘要：{reason}</p>{DISCLAIMER_HTML}</body></html>",
        )

    # GET: display snapshot(s) + POST button (safe against Apple Mail / Outlook link prefetchers)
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
        "主联系人外呼已触发；点击下方按钮可取消备用联系人外呼。 / Primary escalation triggered; click below to cancel backup contact escalation."
        "</p>"
        if status == "ESCALATED_PRIMARY"
        else ""
    )

    action_block = (
        f"{primary_notice}<form method='POST' action='{safe_action}'>"
        f"<button type='submit' style='width:100%;padding:16px;font-size:18px;font-weight:700;"
        f"background:#1d4ed8;color:#fff;border:none;border-radius:8px;cursor:pointer;'>"
        f"我已看到现场，取消自动电话 / Acknowledge &amp; Cancel Call</button></form>"
        if status in ACKABLE_STATUSES
        else f"<p style='padding:12px;background:#e2e8f0;border-radius:6px;'>当前状态：<strong>{html.escape(status)}</strong>（无需重复确认）</p>"
    )

    page = (
        f"<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>OpenFallGuard Alert</title>"
        f"<style>body{{font-family:system-ui,sans-serif;max-width:560px;margin:24px auto;padding:0 16px;color:#0f172a;}}"
        f"img{{width:100%;border-radius:8px;border:1px solid #cbd5e1;margin:8px 0 14px 0;}}</style></head>"
        f"<body><h2>跌倒告警确认：{room_name}</h2>"
        f"<p><strong>AI 判断：</strong>{reason}</p>"
        f"{images_html}"
        f"{action_block}"
        f"<p style='font-size:13px;color:#475569;margin-top:14px;'>提示：仅打开本页面不会取消电话，必须点击上方按钮才会取消自动外呼。</p>"
        f"{DISCLAIMER_HTML}"
        f"</body></html>"
    )
    return _html_response(200, page)


def lambda_handler(event, context):
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    event_id = (event.get("pathParameters") or {}).get("event_id", "")
    token = (event.get("queryStringParameters") or {}).get("token", "")
    return handle_ack_request(method, event_id, token)
