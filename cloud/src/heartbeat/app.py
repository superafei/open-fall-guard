import hmac
import json
import logging
import os
import re
import time

logger = logging.getLogger()
logger.setLevel(logging.INFO)

DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _get_clients():
    import boto3

    return boto3.resource("dynamodb"), boto3.client("sns")


def _json_response(status_code: int, payload: dict) -> dict:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json; charset=utf-8",
            "Cache-Control": "no-store",
        },
        "body": json.dumps(payload),
    }


def _extract_header(headers: dict, name: str) -> str:
    if not headers:
        return ""
    target = name.lower()
    for key, value in headers.items():
        if str(key).lower() == target:
            return str(value).strip()
    return ""


def handle_heartbeat_ping(
    device_id: str,
    provided_key: str,
    clients=None,
    now: int = None,
) -> dict:
    dynamodb_resource, sns_client = clients or _get_clients()

    table_name = os.environ.get("DEVICES_TABLE", "")
    alert_topic_arn = os.environ.get("ALERT_TOPIC_ARN", "")
    expected_key = os.environ.get("HEARTBEAT_API_KEY", "").strip()

    if not expected_key:
        return _json_response(503, {"error": "Heartbeat monitoring is not enabled"})

    if not provided_key or not hmac.compare_digest(expected_key, provided_key):
        return _json_response(403, {"error": "Invalid heartbeat key"})

    if not device_id or not DEVICE_ID_RE.match(device_id):
        return _json_response(400, {"error": "Invalid device_id"})

    ts = int(time.time()) if now is None else int(now)
    table = dynamodb_resource.Table(table_name)
    existing = table.get_item(Key={"device_id": device_id}).get("Item") or {}
    was_offline_alerted = bool(existing.get("offline_alert_sent", False))
    room_name = str(existing.get("room_name", device_id))

    table.update_item(
        Key={"device_id": device_id},
        UpdateExpression="SET last_heartbeat_at = :ts, offline_alert_sent = :false",
        ExpressionAttributeValues={":ts": ts, ":false": False},
    )
    logger.info("Heartbeat recorded device_id=%s recovered=%s", device_id, was_offline_alerted)

    if was_offline_alerted and alert_topic_arn:
        sns_client.publish(
            TopicArn=alert_topic_arn,
            Subject=f"Home Box Back Online: {room_name}",
            Message=(
                f"[OpenFallGuard RECOVERY]\n"
                f"Your home box for {room_name} ({device_id}) is back online and sending heartbeats normally.\n"
                f"Disclaimer: Auxiliary home safety prototype only — not a medical device or replacement for 911."
            ),
        )

    return _json_response(
        200,
        {
            "status": "ok",
            "device_id": device_id,
            "last_heartbeat_at": ts,
            "recovered": was_offline_alerted,
        },
    )


def check_offline_devices(clients=None, now: int = None) -> dict:
    dynamodb_resource, sns_client = clients or _get_clients()

    table_name = os.environ.get("DEVICES_TABLE", "")
    alert_topic_arn = os.environ.get("ALERT_TOPIC_ARN", "")
    timeout_minutes = max(1, int(os.environ.get("HEARTBEAT_TIMEOUT_MINUTES", "60")))
    timeout_seconds = timeout_minutes * 60
    ts = int(time.time()) if now is None else int(now)

    table = dynamodb_resource.Table(table_name)
    items = []
    scan_kwargs = {}
    while True:
        resp = table.scan(**scan_kwargs)
        items.extend(resp.get("Items", []) or [])
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
        scan_kwargs["ExclusiveStartKey"] = last_key

    checked = 0
    alerted = []
    for item in items:
        last_hb = item.get("last_heartbeat_at")
        if last_hb is None:
            continue
        checked += 1

        device_id = str(item.get("device_id", "unknown-device"))
        room_name = str(item.get("room_name", device_id))
        already_alerted = bool(item.get("offline_alert_sent", False))
        silent_seconds = ts - int(last_hb)

        if silent_seconds > timeout_seconds and not already_alerted:
            silent_minutes = max(1, silent_seconds // 60)
            if alert_topic_arn:
                sns_client.publish(
                    TopicArn=alert_topic_arn,
                    Subject=f"Home Box Offline: {room_name}",
                    Message=(
                        f"[OpenFallGuard OFFLINE ALERT]\n"
                        f"Your home box for {room_name} ({device_id}) has not checked in for "
                        f"{silent_minutes} minutes (threshold: {timeout_minutes} minutes).\n"
                        f"Please check the home box power, internet connection, or Docker container.\n"
                        f"Disclaimer: Auxiliary home safety prototype only — not a medical device or replacement for 911."
                    ),
                )
            table.update_item(
                Key={"device_id": device_id},
                UpdateExpression="SET offline_alert_sent = :true, offline_alerted_at = :ts",
                ExpressionAttributeValues={":true": True, ":ts": ts},
            )
            alerted.append(device_id)
            logger.warning("Offline alert sent device_id=%s silent_minutes=%d", device_id, silent_minutes)

    return {"checked": checked, "alerted": alerted}


def lambda_handler(event, context):
    payload = event or {}
    if "http" in (payload.get("requestContext") or {}):
        device_id = (payload.get("pathParameters") or {}).get("device_id", "")
        provided_key = _extract_header(payload.get("headers") or {}, "x-heartbeat-key")
        return handle_heartbeat_ping(device_id, provided_key)

    return check_offline_devices()
