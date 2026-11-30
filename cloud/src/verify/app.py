import json
import logging
import os
import re
import secrets
import time
import uuid
from urllib.parse import unquote_plus

logger = logging.getLogger()
logger.setLevel(logging.INFO)

MAX_BURST_FRAMES = 5

SYSTEM_PROMPT = (
    "You are a careful home safety vision verifier assisting with senior fall detection. "
    "Examine the current event image or chronological sequence of event frames "
    "(and any labeled normal reference images of the same room, if provided). "
    "When multiple sequential frames are provided, pay close attention to temporal motion across frames "
    "(such as slowly slumping or sliding onto the floor and staying down, versus bending briefly or getting back up). "
    "Distinguish an accidental fall onto the floor from normal activities such as lying on a bed or sofa, "
    "sitting in a chair, bending briefly, or pets on the floor. "
    "Respond ONLY with a valid JSON object matching this exact schema: "
    '{"is_fall": true/false, "confidence": 0.0-1.0, "reason": "brief objective observation"}'
)


def _get_clients():
    import boto3

    return (
        boto3.client("s3"),
        boto3.resource("dynamodb"),
        boto3.client("bedrock-runtime"),
        boto3.client("sns"),
        boto3.client("stepfunctions"),
    )


def _extract_device_id(s3_key: str) -> str:
    parts = s3_key.split("/")
    if len(parts) >= 3 and parts[0] == "events":
        return parts[1]
    return "unknown-device"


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


def _build_bedrock_content(
    s3_client,
    bucket: str,
    event_frames: list,
    device_ctx: dict,
    burst_interval_seconds: str = "",
) -> list:
    content = []

    room_name = device_ctx.get("room_name", "Unknown Room")
    home_note = device_ctx.get("home_context_note", "")
    ref_keys = device_ctx.get("reference_image_keys", []) or []

    for idx, ref_key in enumerate(ref_keys[:3], start=1):
        try:
            ref_bytes = s3_client.get_object(Bucket=bucket, Key=ref_key)["Body"].read()
            content.append({"text": f"Reference Image {idx} (NORMAL room baseline, NOT a fall):"})
            content.append({"image": {"format": "jpeg", "source": {"bytes": ref_bytes}}})
        except Exception as exc:
            logger.warning("Skipping reference image %s: %s", ref_key, exc)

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


def process_s3_event(bucket: str, key: str, clients=None) -> dict:
    s3_client, dynamodb_resource, bedrock_client, sns_client, sfn_client = clients or _get_clients()

    devices_table = os.environ.get("DEVICES_TABLE", "")
    events_table_name = os.environ.get("EVENTS_TABLE", "")
    alert_topic_arn = os.environ.get("ALERT_TOPIC_ARN", "")
    model_id = os.environ.get("BEDROCK_MODEL_ID", "amazon.nova-lite-v1:0")
    min_confidence = float(os.environ.get("MIN_CONFIDENCE", "0.75"))
    sfn_arn = os.environ.get("ESCALATION_STATE_MACHINE_ARN", "")
    wait_seconds = int(os.environ.get("ESCALATION_WAIT_SECONDS", "120"))
    backup_wait_seconds = int(os.environ.get("BACKUP_ESCALATION_WAIT_SECONDS", "120"))
    ack_api_base = os.environ.get("ACK_API_BASE_URL", "").rstrip("/")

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
        event_frames,
        device_ctx,
        burst_interval_seconds=burst_interval,
    )

    response = bedrock_client.converse(
        modelId=model_id,
        system=[{"text": SYSTEM_PROMPT}],
        messages=[{"role": "user", "content": user_content}],
        inferenceConfig={"temperature": 0.0, "maxTokens": 256},
    )

    raw_text = response["output"]["message"]["content"][0]["text"]
    verdict = _parse_json_response(raw_text)
    logger.info(
        "Verification complete device_id=%s frames=%d is_fall=%s confidence=%.2f",
        device_id,
        len(event_frames),
        verdict["is_fall"],
        verdict["confidence"],
    )

    if verdict["is_fall"] and verdict["confidence"] >= min_confidence:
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

        message = (
            f"[OpenFallGuard ALERT]\n"
            f"Room / Device: {room_name} ({device_id})\n"
            f"Frames Analyzed: {len(event_frames)}\n"
            f"Confidence: {verdict['confidence']:.0%}\n"
            f"Observation: {verdict['reason']}\n\n"
            f"Open to view snapshot(s) and CANCEL automated escalation (must click button within {wait_seconds}s):\n"
            f"{ack_url}\n\n"
            f"Note: Simply opening the link will NOT cancel the emergency alert.\n"
            f"Disclaimer: Auxiliary home safety prototype only — not a medical device or replacement for 911."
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
    for record in event.get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        key = unquote_plus(record["s3"]["object"]["key"])
        if not key.startswith("events/"):
            continue
        results.append(process_s3_event(bucket, key))
    return {"statusCode": 200, "results": results}
