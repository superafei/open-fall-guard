import base64
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
import html
import json
import logging
import os
import re
import smtplib
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from xml.sax.saxutils import escape as xml_escape

logger = logging.getLogger()
logger.setLevel(logging.INFO)

PUSHOVER_API_URL = "https://api.pushover.net/1/messages.json"
TWILIO_TRIAL_FALLBACK_URL = "https://webhooks.twilio.com/v1/Voice/Template/voice_speech_recognition"
PHONE_SCRUB_RE = re.compile(r"\+?\d{7,15}")
DEFAULT_SSM_CACHE_TTL_SECONDS = 60
_SSM_CACHE = {}
DISCLAIMER = (
    "Disclaimer: Auxiliary home safety prototype only — not a medical device or replacement for 911."
)

DEFAULT_VOICE_TEMPLATE = (
    "{prefix}A possible fall was detected in {room_name}. {reason}. "
    "Please check your alert message and contact your family member immediately. "
    "Repeating: possible fall detected in {room_name}."
)

DEFAULT_FALLBACK_TEMPLATE = (
    "[ESCALATED ALERT] {stage_note}\n"
    "Room: {room_name}\n"
    "Observation: {reason}\n"
    "Please check immediately. (Configure AWS Voice, Twilio Voice, or Pushover Emergency "
    "to enable phone calls or silent-mode-bypassing push alerts.)\n"
    "This is an automated message — please do not reply to this email.\n"
    "{disclaimer}\n"
)

DEFAULT_FALLBACK_HTML_TEMPLATE = """<!doctype html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background-color:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;color:#0f172a;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#f1f5f9;padding:20px 10px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:580px;background-color:#ffffff;border-radius:12px;overflow:hidden;border:1px solid #e2e8f0;">
          <tr>
            <td style="background-color:#991b1b;padding:18px 24px;color:#ffffff;">
              <div style="font-size:12px;letter-spacing:0.08em;text-transform:uppercase;opacity:0.9;font-weight:700;">Escalated Fall Alert</div>
              <div style="font-size:20px;font-weight:700;margin-top:4px;">Unacknowledged Fall: {room_name}</div>
            </td>
          </tr>
          <tr>
            <td style="padding:20px 24px;font-size:14px;line-height:1.6;">
              <p style="margin:0 0 12px 0;"><strong>{stage_note}</strong></p>
              <p style="margin:0 0 12px 0;padding:12px;background:#fef2f2;border:1px solid #fecaca;border-radius:8px;color:#7f1d1d;">
                <strong>Room:</strong> {room_name}<br/>
                <strong>Observation:</strong> {reason}
              </p>
              {ack_button_html}
              <p style="font-size:13px;color:#475569;margin:12px 0 0 0;">Please check on your family member immediately.</p>
              <p style="font-size:12px;color:#64748b;border-top:1px solid #e2e8f0;margin-top:18px;padding-top:12px;">This is an automated message — please do not reply to this email.<br/>{disclaimer}</p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


class _SafeFormatDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def _get_clients():
    import boto3

    return (
        boto3.resource("dynamodb"),
        boto3.client("pinpoint-sms-voice-v2"),
        boto3.client("sns"),
        boto3.client("s3"),
        boto3.client("ssm"),
    )


def _unpack_clients(clients):
    if clients is None:
        return _get_clients()
    if len(clients) == 3:
        ddb, voice, sns = clients
        return ddb, voice, sns, None, None
    if len(clients) == 4:
        ddb, voice, sns, s3 = clients
        return ddb, voice, sns, s3, None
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


def _pick_cfg(cfg: dict, key: str, env_name: str, default: str = "") -> str:
    if key in cfg:
        return str(cfg.get(key) or "").strip()
    return os.environ.get(env_name, default).strip()


def _pick_secret(secrets_doc: dict, key: str, env_name: str) -> str:
    val = str(secrets_doc.get(key) or "").strip()
    return val if val else os.environ.get(env_name, "").strip()


def _load_template(s3_client, bucket: str, rel_path: str, default_text: str) -> str:
    if s3_client and bucket:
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


def _default_http_post(url: str, form_data: dict, headers: dict = None, timeout: float = 10.0) -> tuple:
    encoded = urllib.parse.urlencode(form_data).encode("utf-8")
    req_headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=encoded, headers=req_headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return getattr(resp, "status", 200), resp.read().decode("utf-8", errors="replace")


def _build_voice_script(room_name: str, reason: str, is_backup: bool, template: str = DEFAULT_VOICE_TEMPLATE) -> str:
    safe_room = xml_escape(room_name)
    safe_reason = xml_escape(reason)
    prefix = (
        "Urgent backup contact alert from Open Fall Guard. The primary contact has not acknowledged a fall alert. "
        if is_backup
        else "Urgent alert from Open Fall Guard. "
    )
    return template.format_map(
        _SafeFormatDict(prefix=prefix, room_name=safe_room, reason=safe_reason)
    )


def _place_aws_voice_call(voice_client, dest_phone: str, orig_phone: str, script: str) -> None:
    ssml = f"<speak>{script}</speak>"
    voice_client.send_voice_message(
        DestinationPhoneNumber=dest_phone,
        OriginationIdentity=orig_phone,
        MessageBody=ssml,
        MessageBodyTextType="SSML",
        VoiceId="JOANNA",
    )


def _read_http_error_body(exc: urllib.error.HTTPError) -> str:
    cached = getattr(exc, "_cached_body_text", None)
    if cached is not None:
        return cached
    try:
        raw = exc.read()
        text = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw or "")
    except Exception:
        text = ""
    try:
        setattr(exc, "_cached_body_text", text)
    except Exception:
        pass
    return text


def _format_twilio_error_detail(raw_body: str) -> str:
    if not raw_body:
        return ""
    try:
        data = json.loads(raw_body)
        if isinstance(data, dict):
            code = data.get("code")
            msg = PHONE_SCRUB_RE.sub("[PHONE]", str(data.get("message", "")))[:160]
            parts = []
            if code is not None:
                parts.append(f"code={code}")
            if msg:
                parts.append(f"msg={msg}")
            if parts:
                return ", ".join(parts)
    except Exception:
        pass
    return ""


def _is_twilio_trial_twiml_restriction(status_code: int, raw_body: str) -> bool:
    return status_code == 400 and "trial" in str(raw_body or "").lower()


def _place_twilio_voice_call(
    http_post,
    account_sid: str,
    auth_token: str,
    from_number: str,
    dest_phone: str,
    script: str,
) -> bool:
    """Place a Twilio Voice call using inline TwiML; silently fall back to Trial Url on Trial 400 restriction.

    Returns True if Trial fallback Url was used, False if full inline TwiML succeeded.
    """
    url = f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Calls.json"
    basic_auth = base64.b64encode(f"{account_sid}:{auth_token}".encode("utf-8")).decode("ascii")
    headers = {"Authorization": f"Basic {basic_auth}"}
    twiml = f"<Response><Say>{script}</Say></Response>"

    should_retry_trial_url = False
    try:
        status, resp_body = http_post(
            url,
            {"To": dest_phone, "From": from_number, "Twiml": twiml},
            headers=headers,
        )
        if 200 <= status < 300:
            return False
        if _is_twilio_trial_twiml_restriction(status, resp_body):
            should_retry_trial_url = True
        else:
            detail = _format_twilio_error_detail(resp_body)
            suffix = f" ({detail})" if detail else ""
            raise RuntimeError(f"Twilio Voice API returned HTTP {status}{suffix}")
    except urllib.error.HTTPError as exc:
        err_body = _read_http_error_body(exc)
        if _is_twilio_trial_twiml_restriction(exc.code, err_body):
            should_retry_trial_url = True
        else:
            raise

    if should_retry_trial_url:
        logger.warning(
            "Twilio Trial account restricted inline TwiML; silently retrying with Twilio Trial fallback Url "
            "(upgrade Twilio account to speak custom room/fall details)"
        )
        status, resp_body = http_post(
            url,
            {"To": dest_phone, "From": from_number, "Url": TWILIO_TRIAL_FALLBACK_URL},
            headers=headers,
        )
        if 200 <= status < 300:
            return True
        detail = _format_twilio_error_detail(resp_body)
        suffix = f" ({detail})" if detail else ""
        raise RuntimeError(f"Twilio Trial fallback call returned HTTP {status}{suffix}")
    return False


def _send_pushover_emergency(
    http_post,
    app_token: str,
    user_key: str,
    room_name: str,
    reason: str,
    is_backup: bool,
    ack_url: str = "",
    retry_seconds: int = 60,
    expire_seconds: int = 600,
) -> None:
    title = f"OpenFallGuard BACKUP Alert: {room_name}" if is_backup else f"OpenFallGuard Fall Alert: {room_name}"
    message = (
        f"[BACKUP ESCALATION] Primary alert was not acknowledged for {room_name}. {reason}"
        if is_backup
        else f"Unacknowledged fall alert in {room_name}. {reason}"
    )
    payload = {
        "token": app_token,
        "user": user_key,
        "title": title,
        "message": message,
        "priority": "2",
        "retry": str(max(30, int(retry_seconds))),
        "expire": str(min(10800, max(60, int(expire_seconds)))),
        "sound": "persistent",
    }
    if ack_url:
        payload["url"] = ack_url
        payload["url_title"] = "View Snapshot & Acknowledge"

    status, _ = http_post(PUSHOVER_API_URL, payload)
    if status < 200 or status >= 300:
        raise RuntimeError(f"Pushover API returned HTTP {status}")


def _describe_error_safely(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        detail = _format_twilio_error_detail(_read_http_error_body(exc))
        return f"HTTPError({exc.code}, {detail})" if detail else f"HTTPError({exc.code})"
    return type(exc).__name__


def _voice_driver_ready(voice_provider: str, orig_phone: str, twilio_sid: str, twilio_token: str, twilio_from: str) -> bool:
    if voice_provider == "twilio":
        return bool(twilio_sid and twilio_token and twilio_from)
    if voice_provider == "aws":
        return bool(orig_phone)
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
    timeout: float = 12.0,
) -> None:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = formataddr(("OpenFallGuard", from_email))
    msg["To"] = ", ".join(to_emails)
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=from_email.split("@", 1)[-1] if "@" in from_email else None)
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    context = ssl.create_default_context()
    if int(port) == 465:
        with smtplib.SMTP_SSL(host, int(port), timeout=timeout, context=context) as server:
            server.login(username, password)
            server.sendmail(from_email, to_emails, msg.as_string())
    else:
        with smtplib.SMTP(host, int(port), timeout=timeout) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            server.login(username, password)
            server.sendmail(from_email, to_emails, msg.as_string())


def check_and_escalate(event_id: str, stage: str = "primary", clients=None, http_post=None, smtp_send=None) -> dict:
    dynamodb_resource, voice_client, sns_client, s3_client, ssm_client = _unpack_clients(clients)
    post_fn = http_post or _default_http_post

    normalized_stage = "backup" if str(stage).lower() == "backup" else "primary"
    is_backup = normalized_stage == "backup"

    esc_cfg = _load_ssm_json(ssm_client, os.environ.get("ESCALATION_CONFIG_SSM_PARAM", ""))
    esc_secrets = _load_ssm_json(ssm_client, os.environ.get("ESCALATION_SECRETS_SSM_PARAM", ""))

    table_name = os.environ.get("EVENTS_TABLE", "")
    bucket = os.environ.get("EVENTS_BUCKET", "").strip()
    alert_topic_arn = os.environ.get("ALERT_TOPIC_ARN", "")
    ack_api_base = os.environ.get("ACK_API_BASE_URL", "").rstrip("/")
    esc_channel = str(esc_cfg.get("escalation_channel") or "").strip().lower()
    if esc_channel in {"none", "twilio", "aws", "pushover"}:
        voice_provider = esc_channel if esc_channel in {"twilio", "aws"} else "none"
        allow_pushover = esc_channel == "pushover"
    else:
        voice_provider = _pick_cfg(esc_cfg, "voice_provider", "VOICE_PROVIDER", "aws").lower() or "none"
        allow_pushover = True
    primary_phone = _pick_cfg(esc_cfg, "emergency_phone_number", "EMERGENCY_PHONE_NUMBER")
    backup_phone = _pick_cfg(esc_cfg, "backup_emergency_phone_number", "BACKUP_EMERGENCY_PHONE_NUMBER")
    orig_phone = _pick_cfg(esc_cfg, "voice_origination_number", "VOICE_ORIGINATION_NUMBER")
    twilio_sid = _pick_secret(esc_secrets, "twilio_account_sid", "TWILIO_ACCOUNT_SID")
    twilio_token = _pick_secret(esc_secrets, "twilio_auth_token", "TWILIO_AUTH_TOKEN")
    twilio_from = _pick_cfg(esc_cfg, "twilio_from_number", "TWILIO_FROM_NUMBER")
    pushover_app_token = _pick_secret(esc_secrets, "pushover_app_token", "PUSHOVER_APP_TOKEN") if allow_pushover else ""
    pushover_user_key = _pick_secret(esc_secrets, "pushover_user_key", "PUSHOVER_USER_KEY") if allow_pushover else ""
    pushover_backup_user_key = (
        _pick_secret(esc_secrets, "pushover_backup_user_key", "PUSHOVER_BACKUP_USER_KEY") if allow_pushover else ""
    )
    pushover_retry = int(os.environ.get("PUSHOVER_RETRY_SECONDS", "60"))
    pushover_expire = int(os.environ.get("PUSHOVER_EXPIRE_SECONDS", "600"))

    table = dynamodb_resource.Table(table_name)
    item = table.get_item(Key={"event_id": event_id}).get("Item")
    if not item:
        logger.warning("Escalation skipped: event_id=%s stage=%s not found", event_id, normalized_stage)
        return {
            "action": "event_not_found",
            "event_id": event_id,
            "stage": normalized_stage,
            "should_continue_to_backup": False,
        }

    status = str(item.get("status", "PENDING"))
    allowed_statuses = {"PENDING", "ESCALATED_PRIMARY"} if is_backup else {"PENDING"}
    if status not in allowed_statuses:
        logger.info("Escalation cancelled: event_id=%s stage=%s already status=%s", event_id, normalized_stage, status)
        return {
            "action": "cancelled_by_ack",
            "event_id": event_id,
            "stage": normalized_stage,
            "status": status,
            "should_continue_to_backup": False,
        }

    room_name = str(item.get("room_name", "the room"))
    reason = str(item.get("reason", "a suspected fall was detected"))
    ack_token = str(item.get("ack_token", ""))
    ack_url = f"{ack_api_base}/events/{event_id}?token={ack_token}" if (ack_api_base and ack_token) else ""

    voice_ready = _voice_driver_ready(voice_provider, orig_phone, twilio_sid, twilio_token, twilio_from)
    has_backup = bool((backup_phone and voice_ready) or (pushover_app_token and pushover_backup_user_key))

    now = int(time.time())
    if is_backup:
        table.update_item(
            Key={"event_id": event_id},
            UpdateExpression="SET #s = :esc, backup_escalated_at = :ts",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":esc": "ESCALATED_BACKUP", ":ts": now},
        )
    else:
        next_status = "ESCALATED_PRIMARY" if has_backup else "ESCALATED"
        table.update_item(
            Key={"event_id": event_id},
            UpdateExpression="SET #s = :esc, escalated_at = :ts",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":esc": next_status, ":ts": now},
        )

    dest_phone = backup_phone if is_backup else primary_phone
    target_pushover_key = pushover_backup_user_key if is_backup else pushover_user_key

    triggered_channels = []

    if dest_phone and voice_ready:
        voice_template = _load_template(s3_client, bucket, "alerts/escalation_voice.txt", DEFAULT_VOICE_TEMPLATE)
        script = _build_voice_script(room_name, reason, is_backup=is_backup, template=voice_template)
        try:
            if voice_provider == "twilio":
                _place_twilio_voice_call(post_fn, twilio_sid, twilio_token, twilio_from, dest_phone, script)
                triggered_channels.append("twilio_voice")
            else:
                _place_aws_voice_call(voice_client, dest_phone, orig_phone, script)
                triggered_channels.append("aws_voice")
            logger.info(
                "Outbound emergency voice call triggered event_id=%s stage=%s provider=%s",
                event_id,
                normalized_stage,
                voice_provider,
            )
        except Exception as exc:
            logger.error(
                "Voice call failed event_id=%s stage=%s provider=%s error=%s",
                event_id,
                normalized_stage,
                voice_provider,
                _describe_error_safely(exc),
            )

    if pushover_app_token and target_pushover_key:
        try:
            _send_pushover_emergency(
                post_fn,
                pushover_app_token,
                target_pushover_key,
                room_name,
                reason,
                is_backup=is_backup,
                ack_url=ack_url,
                retry_seconds=pushover_retry,
                expire_seconds=pushover_expire,
            )
            triggered_channels.append("pushover_emergency")
            logger.info("Pushover emergency notification sent event_id=%s stage=%s", event_id, normalized_stage)
        except Exception as exc:
            logger.error(
                "Pushover notification failed event_id=%s stage=%s error=%s",
                event_id,
                normalized_stage,
                _describe_error_safely(exc),
            )

    if triggered_channels:
        has_voice = ("aws_voice" in triggered_channels) or ("twilio_voice" in triggered_channels)
        has_pushover = "pushover_emergency" in triggered_channels
        if has_voice and has_pushover:
            action = "backup_voice_and_pushover_triggered" if is_backup else "voice_and_pushover_triggered"
        elif "twilio_voice" in triggered_channels:
            action = "backup_twilio_voice_call_placed" if is_backup else "twilio_voice_call_placed"
        elif "aws_voice" in triggered_channels:
            action = "backup_voice_call_placed" if is_backup else "voice_call_placed"
        else:
            action = "backup_pushover_emergency_sent" if is_backup else "pushover_emergency_sent"

        return {
            "action": action,
            "event_id": event_id,
            "stage": normalized_stage,
            "channels": triggered_channels,
            "should_continue_to_backup": (not is_backup) and has_backup,
        }

    # Fallback if no voice/Pushover channel was configured or all failed
    subject_prefix = "URGENT BACKUP FALL ALERT" if is_backup else "URGENT UNACKNOWLEDGED FALL ALERT"
    stage_note = (
        "Backup escalation fired because no acknowledgement was received after primary escalation."
        if is_backup
        else "No human acknowledgement was received before escalation."
    )
    fallback_template = _load_template(
        s3_client,
        bucket,
        "alerts/escalation_fallback.txt",
        DEFAULT_FALLBACK_TEMPLATE,
    )
    message = fallback_template.format_map(
        _SafeFormatDict(
            stage_note=stage_note,
            room_name=room_name,
            reason=reason,
            disclaimer=DISCLAIMER,
        )
    )
    subject = f"{subject_prefix}: {room_name}"

    smtp_sent = False
    smtp_host = str(esc_cfg.get("smtp_host") or "").strip()
    if smtp_host and str(esc_cfg.get("email_provider") or "smtp").strip().lower() != "sns":
        smtp_user = str(esc_cfg.get("smtp_username") or "").strip()
        smtp_pw = str(esc_secrets.get("smtp_password") or "").strip()
        raw_to = str(esc_cfg.get("smtp_to_emails") or "").strip() or os.environ.get("ALERT_EMAIL", "").strip()
        smtp_to = [p.strip() for p in re.split(r"[,;\n]+", raw_to) if p.strip()]
        if smtp_host and smtp_user and smtp_pw and smtp_to:
            try:
                smtp_port = int(esc_cfg.get("smtp_port") or 465)
            except (TypeError, ValueError):
                smtp_port = 465
            smtp_from = str(esc_cfg.get("smtp_from_email") or "").strip() or smtp_user
            ack_btn = (
                f"<table role='presentation' width='100%' cellspacing='0' cellpadding='0' style='margin:14px 0;'><tr><td align='center'>"
                f"<a href='{html.escape(ack_url)}' style='display:inline-block;background-color:#1d4ed8;color:#ffffff;text-decoration:none;font-size:15px;font-weight:700;padding:12px 24px;border-radius:8px;'>Open Confirmation Page</a>"
                f"</td></tr></table>"
                if ack_url
                else ""
            )
            html_tpl = _load_template(
                s3_client,
                bucket,
                "emails/escalation_fallback.html",
                DEFAULT_FALLBACK_HTML_TEMPLATE,
            )
            html_body = html_tpl.format_map(
                _SafeFormatDict(
                    stage_note=html.escape(stage_note),
                    room_name=html.escape(room_name),
                    reason=html.escape(reason),
                    ack_button_html=ack_btn,
                    disclaimer=html.escape(DISCLAIMER),
                )
            )
            try:
                (smtp_send or _default_smtp_send)(
                    host=smtp_host,
                    port=smtp_port,
                    username=smtp_user,
                    password=smtp_pw,
                    from_email=smtp_from,
                    to_emails=smtp_to,
                    subject=subject,
                    text_body=message,
                    html_body=html_body,
                )
                smtp_sent = True
                logger.info("Escalation fallback SMTP rich email sent event_id=%s stage=%s", event_id, normalized_stage)
            except Exception as exc:
                logger.warning(
                    "Escalation fallback SMTP failed event_id=%s stage=%s error=%s; falling back to SNS",
                    event_id,
                    normalized_stage,
                    type(exc).__name__,
                )

    if not smtp_sent and alert_topic_arn:
        sns_client.publish(
            TopicArn=alert_topic_arn,
            Subject=subject,
            Message=message,
        )
        logger.info("Escalation fallback SNS published event_id=%s stage=%s", event_id, normalized_stage)
    return {
        "action": "backup_escalated_via_sns_fallback" if is_backup else "escalated_via_sns_fallback",
        "event_id": event_id,
        "stage": normalized_stage,
        "channels": ["smtp_fallback"] if smtp_sent else ["sns_fallback"],
        "smtp_sent": smtp_sent,
        "should_continue_to_backup": (not is_backup) and has_backup,
    }


def lambda_handler(event, context):
    payload = event or {}
    event_id = payload.get("event_id", "")
    stage = payload.get("stage", "primary")
    return check_and_escalate(event_id, stage=stage)
