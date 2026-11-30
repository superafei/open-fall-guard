import logging
import os
import time

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def _get_clients():
    import boto3

    return (
        boto3.resource("dynamodb"),
        boto3.client("pinpoint-sms-voice-v2"),
        boto3.client("sns"),
    )


def check_and_escalate(event_id: str, clients=None) -> dict:
    dynamodb_resource, voice_client, sns_client = clients or _get_clients()

    table_name = os.environ.get("EVENTS_TABLE", "")
    alert_topic_arn = os.environ.get("ALERT_TOPIC_ARN", "")
    dest_phone = os.environ.get("EMERGENCY_PHONE_NUMBER", "").strip()
    orig_phone = os.environ.get("VOICE_ORIGINATION_NUMBER", "").strip()

    table = dynamodb_resource.Table(table_name)
    item = table.get_item(Key={"event_id": event_id}).get("Item")
    if not item:
        logger.warning("Escalation skipped: event_id=%s not found", event_id)
        return {"action": "event_not_found", "event_id": event_id}

    status = str(item.get("status", "PENDING"))
    if status != "PENDING":
        logger.info("Escalation cancelled: event_id=%s already status=%s", event_id, status)
        return {"action": "cancelled_by_ack", "event_id": event_id, "status": status}

    room_name = str(item.get("room_name", "the room"))
    reason = str(item.get("reason", "a suspected fall was detected"))

    table.update_item(
        Key={"event_id": event_id},
        UpdateExpression="SET #s = :esc, escalated_at = :ts",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":esc": "ESCALATED", ":ts": int(time.time())},
    )

    if dest_phone and orig_phone:
        ssml = (
            "<speak>"
            f"Urgent alert from Open Fall Guard. A possible fall was detected in {room_name}. "
            f"{reason}. Please check your alert message and contact your family member immediately. "
            f"Repeating: possible fall detected in {room_name}."
            "</speak>"
        )
        voice_client.send_voice_message(
            DestinationPhoneNumber=dest_phone,
            OriginationIdentity=orig_phone,
            MessageBody=ssml,
            MessageBodyTextType="SSML",
            VoiceId="JOANNA",
        )
        logger.info("Outbound emergency voice call triggered for event_id=%s", event_id)
        return {"action": "voice_call_placed", "event_id": event_id}

    # Fallback if voice numbers are not configured yet
    if alert_topic_arn:
        sns_client.publish(
            TopicArn=alert_topic_arn,
            Subject=f"URGENT UNACKNOWLEDGED FALL ALERT: {room_name}",
            Message=(
                f"[ESCALATED ALERT] No human acknowledgement was received for {room_name}.\n"
                f"Observation: {reason}\n"
                f"Please check immediately. (Configure EmergencyPhoneNumber and VoiceOriginationNumber "
                f"to enable automated outbound phone calls.)"
            ),
        )
    logger.info("Escalation fallback SNS published for event_id=%s", event_id)
    return {"action": "escalated_via_sns_fallback", "event_id": event_id}


def lambda_handler(event, context):
    event_id = event.get("event_id", "")
    return check_and_escalate(event_id)
