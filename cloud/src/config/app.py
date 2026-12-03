import base64
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
import hashlib
import hmac
import html
import json
import logging
import os
import re
import smtplib
import ssl
import time
import urllib.parse

logger = logging.getLogger()
logger.setLevel(logging.INFO)

SUPPORTED_AI_PROVIDERS = {"openai", "bedrock"}
SUPPORTED_VOICE_PROVIDERS = {"none", "twilio", "aws"}
SUPPORTED_ESCALATION_CHANNELS = {"none", "twilio", "aws", "pushover"}
SUPPORTED_EMAIL_PROVIDERS = {"sns", "smtp"}
E164_RE = re.compile(r"^\+[1-9][0-9]{6,14}$")
TWILIO_SID_RE = re.compile(r"^AC[A-Za-z0-9]{16,64}$")
TEMPLATE_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SMTP_HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SESSION_COOKIE_NAME = "ofg_admin"
SESSION_TTL_SECONDS = 43200  # 12 hours

DISCLAIMER_HTML = (
    "<p style='font-size:12px;color:#64748b;margin-top:24px;border-top:1px solid #e2e8f0;padding-top:10px;'>"
    "Disclaimer: OpenFallGuard is an auxiliary home safety prototype only — NOT a medical device, "
    "and must never replace professional care or emergency services (911)."
    "</p>"
)


def _get_ssm_client():
    import boto3

    return boto3.client("ssm")


def _html_response(status_code: int, body: str, cookies: list = None) -> dict:
    resp = {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "text/html; charset=utf-8",
            "Cache-Control": "no-store",
        },
        "body": body,
    }
    if cookies:
        resp["cookies"] = cookies
    return resp


def _redirect_response(location: str, cookies: list = None) -> dict:
    resp = {
        "statusCode": 303,
        "headers": {
            "Location": location,
            "Cache-Control": "no-store",
        },
        "body": "",
    }
    if cookies:
        resp["cookies"] = cookies
    return resp


def _sign_session(secret: str, expires_at: int) -> str:
    payload = str(int(expires_at))
    sig = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def _verify_session(secret: str, token: str, now: int = None) -> bool:
    if not secret or not token or "." not in token:
        return False
    parts = token.split(".", 1)
    if len(parts) != 2:
        return False
    exp_str, provided_sig = parts
    if not exp_str.isdigit():
        return False
    ts = int(time.time()) if now is None else int(now)
    if int(exp_str) < ts:
        return False
    expected_sig = hmac.new(secret.encode("utf-8"), exp_str.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected_sig, provided_sig)


def _extract_session_cookie(event: dict) -> str:
    cookie_entries = list(event.get("cookies") or [])
    headers = event.get("headers") or {}
    for k, v in headers.items():
        if str(k).lower() == "cookie" and v:
            cookie_entries.extend(str(v).split(";"))
    for entry in cookie_entries:
        piece = str(entry).strip()
        if piece.startswith(f"{SESSION_COOKIE_NAME}="):
            return piece[len(SESSION_COOKIE_NAME) + 1 :].strip()
    return ""


def _parse_form_body(event: dict) -> dict:
    raw_body = event.get("body") or ""
    if raw_body and event.get("isBase64Encoded"):
        try:
            raw_body = base64.b64decode(raw_body).decode("utf-8", errors="replace")
        except Exception:
            raw_body = ""
    parsed = urllib.parse.parse_qs(raw_body, keep_blank_values=True)
    return {k: (v[0] if v else "") for k, v in parsed.items()}


def _read_ssm_param(ssm_client, name: str, with_decryption: bool = False) -> str:
    if not name:
        return ""
    try:
        resp = ssm_client.get_parameter(Name=name, WithDecryption=with_decryption)
        return str((resp.get("Parameter") or {}).get("Value", "")).strip()
    except Exception:
        return ""


def _read_ssm_json(ssm_client, name: str, with_decryption: bool = True) -> dict:
    raw = _read_ssm_param(ssm_client, name, with_decryption=with_decryption)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _ssm_param_exists(ssm_client, name: str) -> bool:
    return bool(_read_ssm_param(ssm_client, name, with_decryption=True))


def _load_current_ai_config(ssm_client, config_param: str) -> dict:
    data = _read_ssm_json(ssm_client, config_param, with_decryption=False)
    if data:
        return {
            "primary": data.get("primary") or {},
            "backup": data.get("backup") or {},
        }
    return {
        "primary": {
            "provider": os.environ.get("PRIMARY_AI_PROVIDER", "openai").strip().lower() or "openai",
            "model_id": os.environ.get("PRIMARY_AI_MODEL_ID", "").strip(),
            "base_url": os.environ.get("PRIMARY_AI_BASE_URL", "").strip(),
        },
        "backup": {
            "provider": os.environ.get("BACKUP_AI_PROVIDER", "none").strip().lower() or "none",
            "model_id": os.environ.get("BACKUP_AI_MODEL_ID", "").strip(),
            "base_url": os.environ.get("BACKUP_AI_BASE_URL", "").strip(),
        },
    }


def _load_current_escalation_config(ssm_client, config_param: str) -> dict:
    data = _read_ssm_json(ssm_client, config_param, with_decryption=True)
    default_alert_email = os.environ.get("ALERT_EMAIL", "").strip()
    if data:
        v_provider = str(data.get("voice_provider", "none")).strip().lower() or "none"
        esc_channel = str(data.get("escalation_channel", "")).strip().lower()
        if esc_channel not in SUPPORTED_ESCALATION_CHANNELS:
            esc_channel = v_provider if v_provider in {"twilio", "aws"} else "none"
        smtp_host = str(data.get("smtp_host", "")).strip()
        email_provider = "smtp" if smtp_host else "sns"
        return {
            "escalation_wait_seconds": int(data.get("escalation_wait_seconds", 120)),
            "backup_escalation_wait_seconds": int(data.get("backup_escalation_wait_seconds", 120)),
            "escalation_channel": esc_channel,
            "voice_provider": esc_channel if esc_channel in {"twilio", "aws"} else "none",
            "emergency_phone_number": str(data.get("emergency_phone_number", "")).strip(),
            "backup_emergency_phone_number": str(data.get("backup_emergency_phone_number", "")).strip(),
            "voice_origination_number": str(data.get("voice_origination_number", "")).strip(),
            "twilio_from_number": str(data.get("twilio_from_number", "")).strip(),
            "email_provider": email_provider,
            "smtp_host": smtp_host,
            "smtp_port": int(data.get("smtp_port", 465) or 465),
            "smtp_username": str(data.get("smtp_username", "")).strip(),
            "smtp_from_email": str(data.get("smtp_from_email", "")).strip(),
            "smtp_to_emails": str(data.get("smtp_to_emails", "")).strip(),
            "smtp_inline_photos": bool(data.get("smtp_inline_photos", True)),
            "telegram_chat_id": str(data.get("telegram_chat_id", "")).strip(),
            "weekly_digest_template": str(data.get("weekly_digest_template", "concise")).strip() or "concise",
        }
    env_phone = os.environ.get("EMERGENCY_PHONE_NUMBER", "").strip()
    env_provider = os.environ.get("VOICE_PROVIDER", "aws").strip().lower() or "aws"
    init_channel = env_provider if (env_phone and env_provider in {"twilio", "aws"}) else "none"
    return {
        "escalation_wait_seconds": int(os.environ.get("ESCALATION_WAIT_SECONDS", "120")),
        "backup_escalation_wait_seconds": int(os.environ.get("BACKUP_ESCALATION_WAIT_SECONDS", "120")),
        "escalation_channel": init_channel,
        "voice_provider": init_channel if init_channel in {"twilio", "aws"} else "none",
        "emergency_phone_number": env_phone,
        "backup_emergency_phone_number": os.environ.get("BACKUP_EMERGENCY_PHONE_NUMBER", "").strip(),
        "voice_origination_number": os.environ.get("VOICE_ORIGINATION_NUMBER", "").strip(),
        "twilio_from_number": os.environ.get("TWILIO_FROM_NUMBER", "").strip(),
        "email_provider": "sns",
        "smtp_host": "",
        "smtp_port": 465,
        "smtp_username": "",
        "smtp_from_email": "",
        "smtp_to_emails": default_alert_email,
        "smtp_inline_photos": True,
        "telegram_chat_id": os.environ.get("TELEGRAM_CHAT_ID", "").strip(),
        "weekly_digest_template": os.environ.get("WEEKLY_DIGEST_TEMPLATE", "concise").strip() or "concise",
    }


def _load_current_escalation_secrets(ssm_client, secrets_param: str) -> dict:
    return _read_ssm_json(ssm_client, secrets_param, with_decryption=True)


def _validate_ai_slot(slot_label: str, provider: str, model_id: str, base_url: str, new_key: str, has_existing_key: bool) -> str:
    if provider not in SUPPORTED_AI_PROVIDERS:
        return f"{slot_label}: Provider must be 'openai' or 'bedrock'."
    if not model_id:
        return f"{slot_label}: Model ID is required."
    if provider == "openai":
        if not base_url or not (base_url.startswith("https://") or base_url.startswith("http://")):
            return f"{slot_label}: A valid Base URL starting with https:// (or http://) is required for OpenAI-compatible mode."
        if not new_key and not has_existing_key:
            return f"{slot_label}: API Secret Key is required for OpenAI-compatible mode."
    return ""


def _parse_wait_seconds(raw: str, label: str) -> tuple:
    try:
        val = int(str(raw).strip())
    except ValueError:
        return None, f"{label} must be a whole number of seconds."
    if val < 10 or val > 3600:
        return None, f"{label} must be between 10 and 3600 seconds."
    return val, ""


def _validate_phone(value: str, label: str) -> str:
    if value and not E164_RE.match(value):
        return f"{label} must be in international E.164 format (e.g. +19025551234)."
    return ""


def _parse_email_list(raw: str) -> list:
    parts = [p.strip() for p in re.split(r"[,;\n]+", str(raw or "")) if p.strip()]
    return parts


def _parse_smtp_port(raw: str) -> tuple:
    try:
        port = int(str(raw or "465").strip())
    except ValueError:
        return None, "SMTP Port must be a number (typically 465 for SSL or 587 for STARTTLS)."
    if port < 1 or port > 65535:
        return None, "SMTP Port must be between 1 and 65535."
    return port, ""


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


def _render_login_page(base_path: str, error_msg: str = "") -> str:
    err_html = (
        f"<p style='padding:10px;background:#fef2f2;border:1px solid #fecaca;border-radius:6px;color:#991b1b;'>"
        f"{html.escape(error_msg)}</p>"
        if error_msg
        else ""
    )
    login_action = html.escape(f"{base_path}/login")
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>OpenFallGuard Settings Login</title>"
        "<style>"
        "body{font-family:system-ui,sans-serif;max-width:440px;margin:48px auto;padding:0 16px;color:#0f172a;}"
        "input{width:100%;box-sizing:border-box;padding:12px;margin:8px 0 16px 0;border:1px solid #cbd5e1;border-radius:6px;font-size:15px;}"
        "button{width:100%;padding:12px;font-size:16px;font-weight:600;background:#1d4ed8;color:#fff;border:none;border-radius:8px;cursor:pointer;}"
        "</style></head><body>"
        "<h2>OpenFallGuard Settings</h2>"
        "<p style='color:#475569;font-size:14px;'>Sign in once to manage AI providers, phone call escalation, wait timers, and notification secrets in AWS SSM Parameter Store.</p>"
        f"{err_html}"
        f"<form method='POST' action='{login_action}'>"
        "<label for='password'><strong>Admin Password</strong></label>"
        "<input id='password' name='password' type='password' required autocomplete='current-password'/>"
        "<button type='submit'>Sign In</button>"
        "</form>"
        f"{DISCLAIMER_HTML}"
        "</body></html>"
    )


def _secret_badge(is_set: bool) -> str:
    if is_set:
        return "<span style='color:#166534;font-weight:600;'>Saved in SSM (leave blank to keep current)</span>"
    return "<span style='color:#92400e;font-weight:600;'>Not set</span>"


def _render_config_page(
    base_path: str,
    ai_cfg: dict,
    primary_key_set: bool,
    backup_key_set: bool,
    esc_cfg: dict,
    secret_flags: dict,
    status_msg: str = "",
    error_msg: str = "",
) -> str:
    p = ai_cfg.get("primary") or {}
    b = ai_cfg.get("backup") or {}
    save_action = html.escape(base_path)
    logout_action = html.escape(f"{base_path}/logout")

    def _slot_section(prefix: str, title: str, data: dict, key_set: bool, optional: bool = False) -> str:
        default_prov = "none" if optional else "openai"
        prov = str(data.get("provider") or default_prov).strip().lower()
        model_val = html.escape(str(data.get("model_id", "")))
        url_val = html.escape(str(data.get("base_url", "")))
        none_sel = " selected" if optional and prov == "none" else ""
        openai_sel = " selected" if prov == "openai" else ""
        bedrock_sel = " selected" if prov == "bedrock" else ""
        none_opt = f"<option value='none'{none_sel}>Disabled (No Backup)</option>" if optional else ""
        req_attr = "" if optional else " required"
        return (
            "<fieldset style='border:1px solid #cbd5e1;border-radius:8px;padding:16px;margin-bottom:16px;'>"
            f"<legend style='font-weight:700;padding:0 6px;'>{html.escape(title)}</legend>"
            f"<label for='{prefix}_provider'><strong>Provider Mode</strong></label>"
            f"<select id='{prefix}_provider' name='{prefix}_provider'>"
            f"{none_opt}"
            f"<option value='openai'{openai_sel}>OpenAI-Compatible API</option>"
            f"<option value='bedrock'{bedrock_sel}>Amazon Bedrock (IAM Role, no API key needed)</option>"
            "</select>"
            f"<label for='{prefix}_base_url'><strong>Base URL</strong> <span style='font-weight:400;color:#64748b;'>(OpenAI-compatible mode only; calls &lt;Base URL&gt;/chat/completions)</span></label>"
            f"<input id='{prefix}_base_url' name='{prefix}_base_url' type='url' value='{url_val}' autocomplete='off'/>"
            f"<label for='{prefix}_model_id'><strong>Model ID</strong> <span style='font-weight:400;color:#64748b;'>(must support image/vision input)</span></label>"
            f"<input id='{prefix}_model_id' name='{prefix}_model_id' type='text' value='{model_val}'{req_attr} autocomplete='off'/>"
            f"<label for='{prefix}_api_key'><strong>API Secret Key</strong> — {_secret_badge(key_set)}</label>"
            f"<input id='{prefix}_api_key' name='{prefix}_api_key' type='password' value='' autocomplete='new-password'/>"
            "</fieldset>"
        )

    ec = str(esc_cfg.get("escalation_channel") or esc_cfg.get("voice_provider") or "none").strip().lower()
    if ec not in SUPPORTED_ESCALATION_CHANNELS:
        ec = "none"
    ec_none = " selected" if ec == "none" else ""
    ec_twilio = " selected" if ec == "twilio" else ""
    ec_aws = " selected" if ec == "aws" else ""
    ec_pushover = " selected" if ec == "pushover" else ""

    default_alert_email = os.environ.get("ALERT_EMAIL", "").strip()
    recipient_hint = (
        f"(Optional — defaults to {html.escape(default_alert_email)}; add comma-separated emails to notify multiple people)"
        if default_alert_email
        else "(comma-separated, e.g. you@outlook.com, family@gmail.com)"
    )

    phone_disp = "block" if ec in {"twilio", "aws"} else "none"
    twilio_disp = "block" if ec == "twilio" else "none"
    aws_disp = "block" if ec == "aws" else "none"
    pushover_disp = "block" if ec == "pushover" else "none"

    status_html = (
        f"<p style='padding:10px;background:#f0fdf4;border:1px solid #bbf7d0;border-radius:6px;color:#166534;'>"
        f"{html.escape(status_msg)}</p>"
        if status_msg
        else ""
    )
    err_html = (
        f"<p style='padding:10px;background:#fef2f2;border:1px solid #fecaca;border-radius:6px;color:#991b1b;'>"
        f"{html.escape(error_msg)}</p>"
        if error_msg
        else ""
    )

    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>OpenFallGuard Settings</title>"
        "<style>"
        "body{font-family:system-ui,sans-serif;max-width:680px;margin:28px auto;padding:0 16px;color:#0f172a;}"
        "h3{margin:28px 0 8px 0;padding-top:16px;border-top:1px solid #e2e8f0;}"
        "label{display:block;margin-top:10px;font-size:14px;}"
        "input,select{width:100%;box-sizing:border-box;padding:10px;margin-top:4px;border:1px solid #cbd5e1;border-radius:6px;font-size:14px;background:#fff;}"
        ".row{display:grid;grid-template-columns:1fr 1fr;gap:12px;}"
        "@media(max-width:560px){.row{grid-template-columns:1fr;}}"
        ".btn-save{width:100%;padding:13px;font-size:15px;font-weight:700;background:#1d4ed8;color:#fff;border:none;border-radius:8px;cursor:pointer;}"
        ".btn-save-alt{width:100%;padding:13px;font-size:15px;font-weight:700;background:#0f766e;color:#fff;border:none;border-radius:8px;cursor:pointer;}"
        ".btn-out{padding:8px 14px;font-size:13px;background:#f1f5f9;color:#334155;border:1px solid #cbd5e1;border-radius:6px;cursor:pointer;}"
        "</style></head><body>"
        "<div style='display:flex;justify-content:space-between;align-items:center;'>"
        "<h2 style='margin:0;'>OpenFallGuard Settings</h2>"
        f"<form method='POST' action='{logout_action}' style='margin:0;'><button type='submit' class='btn-out'>Sign Out</button></form>"
        "</div>"
        "<p style='color:#475569;font-size:14px;line-height:1.5;'>"
        "All settings and secrets are stored encrypted in <strong>AWS SSM Parameter Store (Standard Tier, $0/month)</strong> "
        "and loaded dynamically by Lambda within 60 seconds — no redeploy needed."
        "</p>"
        f"{status_html}{err_html}"
        "<h3 style='border-top:none;margin-top:12px;'>1. AI Verification Providers</h3>"
        "<p style='color:#475569;font-size:13px;'>Use any OpenAI-compatible vision API (or Amazon Bedrock). Backup is optional.</p>"
        f"<form method='POST' action='{save_action}'>"
        "<input type='hidden' name='form_section' value='ai'/>"
        f"{_slot_section('primary', 'Primary AI Provider', p, primary_key_set, optional=False)}"
        f"{_slot_section('backup', 'Backup AI Provider (Optional)', b, backup_key_set, optional=True)}"
        "<button type='submit' class='btn-save'>Save AI Provider Settings to SSM</button>"
        "</form>"
        "<h3>2. Stage 1 — Initial Alert (Instant)</h3>"
        "<p style='color:#475569;font-size:13px;'>Sent immediately when AI confirms a possible fall. Email defaults to <strong>AWS SNS</strong>; configure SMTP below to automatically upgrade to Rich HTML + inline snapshots (with automatic fallback to AWS SNS).</p>"
        f"<form method='POST' action='{save_action}'>"
        "<input type='hidden' name='form_section' value='escalation'/>"
        "<fieldset style='border:1px solid #cbd5e1;border-radius:8px;padding:16px;margin-bottom:16px;'>"
        "<legend style='font-weight:700;padding:0 6px;'>Email: Rich HTML via SMTP (Optional — Default: AWS SNS)</legend>"
        "<p style='color:#475569;font-size:13px;margin:0 0 8px 0;'>Enter a standard SMTP mailbox (e.g. 163, Gmail App Password, QQ, iCloud) to automatically send Rich HTML emails. Leave <strong>SMTP Host</strong> blank to use default AWS SNS plain-text email.</p>"
        "<div class='row'>"
        f"<div><label for='smtp_host'><strong>SMTP Host</strong> <span style='font-weight:400;color:#64748b;'>(e.g. smtp.163.com; blank = AWS SNS)</span></label>"
        f"<input id='smtp_host' name='smtp_host' type='text' value='{html.escape(str(esc_cfg.get('smtp_host', '')))}' autocomplete='off'/></div>"
        f"<div><label for='smtp_port'><strong>SMTP Port</strong> <span style='font-weight:400;color:#64748b;'>(465 SSL / 587 TLS)</span></label>"
        f"<input id='smtp_port' name='smtp_port' type='number' min='1' max='65535' value='{html.escape(str(esc_cfg.get('smtp_port', 465)))}' autocomplete='off'/></div>"
        "</div>"
        "<div class='row'>"
        f"<div><label for='smtp_username'><strong>SMTP Username (Sender Mailbox)</strong></label>"
        f"<input id='smtp_username' name='smtp_username' type='email' value='{html.escape(str(esc_cfg.get('smtp_username', '')))}' autocomplete='off'/></div>"
        f"<div><label for='smtp_from_email'><strong>From Email (Optional; defaults to Username)</strong></label>"
        f"<input id='smtp_from_email' name='smtp_from_email' type='email' value='{html.escape(str(esc_cfg.get('smtp_from_email', '')))}' autocomplete='off'/></div>"
        "</div>"
        f"<label for='smtp_password'><strong>SMTP Password / Authorization Code</strong> — {_secret_badge(secret_flags.get('smtp_password', False))}</label>"
        "<input id='smtp_password' name='smtp_password' type='password' value='' autocomplete='new-password'/>"
        f"<label for='smtp_to_emails'><strong>Recipient Email(s)</strong> <span style='font-weight:400;color:#64748b;'>{recipient_hint}</span></label>"
        f"<input id='smtp_to_emails' name='smtp_to_emails' type='text' value='{html.escape(str(esc_cfg.get('smtp_to_emails', '')))}' autocomplete='off'/>"
        "</fieldset>"
        "<fieldset style='border:1px solid #cbd5e1;border-radius:8px;padding:16px;margin-bottom:16px;'>"
        "<legend style='font-weight:700;padding:0 6px;'>Instant Chat Alerts (Optional — Sent Together With Email)</legend>"
        f"<label for='telegram_bot_token'><strong>Telegram Bot Token</strong> — {_secret_badge(secret_flags.get('telegram_bot_token', False))}</label>"
        "<input id='telegram_bot_token' name='telegram_bot_token' type='password' value='' autocomplete='new-password'/>"
        f"<label for='telegram_chat_id'><strong>Telegram Chat / Family Group ID</strong></label>"
        f"<input id='telegram_chat_id' name='telegram_chat_id' type='text' value='{html.escape(str(esc_cfg.get('telegram_chat_id', '')))}' autocomplete='off'/>"
        f"<label for='webhook_url'><strong>Generic Webhook URL</strong> — {_secret_badge(secret_flags.get('webhook_url', False))}</label>"
        "<input id='webhook_url' name='webhook_url' type='password' value='' autocomplete='new-password'/>"
        "</fieldset>"
        "<h3>3. Stage 2 — Unacknowledged Escalation (After 2 Minutes)</h3>"
        "<p style='color:#475569;font-size:13px;'>If nobody clicks Confirm within 2 minutes, escalate via <strong>one</strong> high-urgency channel (Phone Call OR Pushover Emergency).</p>"
        "<fieldset style='border:1px solid #cbd5e1;border-radius:8px;padding:16px;margin-bottom:16px;'>"
        "<legend style='font-weight:700;padding:0 6px;'>Escalation Channel</legend>"
        "<label for='escalation_channel'><strong>Choose Escalation Method</strong></label>"
        "<select id='escalation_channel' name='escalation_channel' onchange='toggleEscalationFields()'>"
        f"<option value='none'{ec_none}>Disabled (Stage 1 Email / Chat only)</option>"
        f"<option value='twilio'{ec_twilio}>Phone Call — Twilio Voice</option>"
        f"<option value='aws'{ec_aws}>Phone Call — AWS End User Messaging Voice</option>"
        f"<option value='pushover'{ec_pushover}>Pushover Emergency (Bypasses Silent Mode)</option>"
        "</select>"
        f"<div id='sec-phone' style='display:{phone_disp};'>"
        "<div class='row'>"
        f"<div><label for='emergency_phone_number'><strong>Primary Phone (E.164, e.g. +19025551234)</strong></label>"
        f"<input id='emergency_phone_number' name='emergency_phone_number' type='tel' value='{html.escape(str(esc_cfg.get('emergency_phone_number', '')))}' autocomplete='off'/></div>"
        f"<div><label for='backup_emergency_phone_number'><strong>Backup Phone (Optional, E.164)</strong></label>"
        f"<input id='backup_emergency_phone_number' name='backup_emergency_phone_number' type='tel' value='{html.escape(str(esc_cfg.get('backup_emergency_phone_number', '')))}' autocomplete='off'/></div>"
        "</div></div>"
        f"<div id='sec-twilio' style='display:{twilio_disp};'>"
        f"<label for='twilio_from_number'><strong>Twilio From Number (E.164)</strong></label>"
        f"<input id='twilio_from_number' name='twilio_from_number' type='tel' value='{html.escape(str(esc_cfg.get('twilio_from_number', '')))}' autocomplete='off'/>"
        f"<label for='twilio_account_sid'><strong>Twilio Account SID (starts with AC...)</strong> — {_secret_badge(secret_flags.get('twilio_account_sid', False))}</label>"
        "<input id='twilio_account_sid' name='twilio_account_sid' type='password' value='' autocomplete='new-password'/>"
        f"<label for='twilio_auth_token'><strong>Twilio Auth Token</strong> — {_secret_badge(secret_flags.get('twilio_auth_token', False))}</label>"
        "<input id='twilio_auth_token' name='twilio_auth_token' type='password' value='' autocomplete='new-password'/>"
        "</div>"
        f"<div id='sec-aws' style='display:{aws_disp};'>"
        f"<label for='voice_origination_number'><strong>AWS Voice Origination Number (E.164)</strong></label>"
        f"<input id='voice_origination_number' name='voice_origination_number' type='tel' value='{html.escape(str(esc_cfg.get('voice_origination_number', '')))}' autocomplete='off'/>"
        "</div>"
        f"<div id='sec-pushover' style='display:{pushover_disp};'>"
        f"<label for='pushover_app_token'><strong>Pushover App Token</strong> — {_secret_badge(secret_flags.get('pushover_app_token', False))}</label>"
        "<input id='pushover_app_token' name='pushover_app_token' type='password' value='' autocomplete='new-password'/>"
        f"<label for='pushover_user_key'><strong>Pushover Primary User Key</strong> — {_secret_badge(secret_flags.get('pushover_user_key', False))}</label>"
        "<input id='pushover_user_key' name='pushover_user_key' type='password' value='' autocomplete='new-password'/>"
        f"<label for='pushover_backup_user_key'><strong>Pushover Backup User Key (Optional)</strong> — {_secret_badge(secret_flags.get('pushover_backup_user_key', False))}</label>"
        "<input id='pushover_backup_user_key' name='pushover_backup_user_key' type='password' value='' autocomplete='new-password'/>"
        "</div>"
        "</fieldset>"
        "<h3>4. Weekly Health Digest</h3>"
        "<fieldset style='border:1px solid #cbd5e1;border-radius:8px;padding:16px;margin-bottom:16px;'>"
        f"<label for='weekly_digest_template'><strong>Weekly Digest Template</strong> <span style='font-weight:400;color:#64748b;'>(concise, warm_family, detailed_metrics, off, or custom name)</span></label>"
        f"<input id='weekly_digest_template' name='weekly_digest_template' type='text' value='{html.escape(str(esc_cfg.get('weekly_digest_template', 'concise')))}' autocomplete='off'/>"
        "</fieldset>"
        "<button type='submit' class='btn-save-alt'>Save Alert &amp; Escalation Settings to SSM</button>"
        "</form>"
        f"<form method='POST' action='{save_action}' style='margin-top:10px;'>"
        "<input type='hidden' name='form_section' value='smtp_test'/>"
        "<button type='submit' style='width:100%;padding:11px;font-size:14px;font-weight:600;background:#f8fafc;color:#0f172a;border:1px solid #94a3b8;border-radius:8px;cursor:pointer;'>Send Test Rich HTML Email (Using Saved SMTP Settings)</button>"
        "</form>"
        "<script>"
        "function toggleEscalationFields(){"
        "var v=document.getElementById('escalation_channel').value;"
        "document.getElementById('sec-phone').style.display=(v==='twilio'||v==='aws')?'block':'none';"
        "document.getElementById('sec-twilio').style.display=(v==='twilio')?'block':'none';"
        "document.getElementById('sec-aws').style.display=(v==='aws')?'block':'none';"
        "document.getElementById('sec-pushover').style.display=(v==='pushover')?'block':'none';"
        "}"
        "</script>"
        f"{DISCLAIMER_HTML}"
        "</body></html>"
    )


def handle_config_request(event: dict, ssm_client=None, now: int = None, smtp_send=None) -> dict:
    payload = event or {}
    expected_password = os.environ.get("ADMIN_PASSWORD", "").strip()
    if not expected_password:
        return _html_response(
            503,
            "<h2>AI Settings Web UI is disabled</h2>"
            "<p>Set the <code>AdminPassword</code> parameter when deploying to enable this page.</p>",
        )

    ai_config_param = os.environ.get("AI_CONFIG_SSM_PARAM", "/openfallguard/ai-config").strip()
    primary_key_param = os.environ.get("PRIMARY_AI_API_KEY_SSM_PARAM", "/openfallguard/primary-ai-api-key").strip()
    backup_key_param = os.environ.get("BACKUP_AI_API_KEY_SSM_PARAM", "/openfallguard/backup-ai-api-key").strip()
    esc_config_param = os.environ.get("ESCALATION_CONFIG_SSM_PARAM", "/openfallguard/escalation-config").strip()
    esc_secrets_param = os.environ.get("ESCALATION_SECRETS_SSM_PARAM", "/openfallguard/escalation-secrets").strip()

    http_ctx = (payload.get("requestContext") or {}).get("http") or {}
    method = str(http_ctx.get("method", "GET")).upper()
    raw_path = str(payload.get("rawPath") or http_ctx.get("path") or "/admin/ai").rstrip("/")
    idx = raw_path.rfind("/admin/ai")
    base_path = raw_path[: idx + len("/admin/ai")] if idx != -1 else "/admin/ai"

    ts = int(time.time()) if now is None else int(now)

    # Logout route
    if raw_path.endswith("/admin/ai/logout") and method == "POST":
        clear_cookie = f"{SESSION_COOKIE_NAME}=; Path={base_path}; HttpOnly; Secure; SameSite=Lax; Max-Age=0"
        return _redirect_response(base_path, cookies=[clear_cookie])

    # Login route
    if raw_path.endswith("/admin/ai/login") and method == "POST":
        form = _parse_form_body(payload)
        provided = str(form.get("password", "")).strip()
        if not provided or not hmac.compare_digest(expected_password, provided):
            logger.warning("Admin settings login rejected")
            return _html_response(403, _render_login_page(base_path, "Invalid admin password."))
        token = _sign_session(expected_password, ts + SESSION_TTL_SECONDS)
        cookie = (
            f"{SESSION_COOKIE_NAME}={token}; Path={base_path}; HttpOnly; Secure; SameSite=Lax; "
            f"Max-Age={SESSION_TTL_SECONDS}"
        )
        logger.info("Admin settings login succeeded")
        return _redirect_response(base_path, cookies=[cookie])

    # All /admin/ai routes require a valid signed session cookie
    session_token = _extract_session_cookie(payload)
    if not _verify_session(expected_password, session_token, now=ts):
        status = 403 if method == "POST" else 200
        err = "Session expired. Please sign in again." if method == "POST" else ""
        return _html_response(status, _render_login_page(base_path, error_msg=err))

    ssm = ssm_client or _get_ssm_client()
    primary_key_set = _ssm_param_exists(ssm, primary_key_param)
    backup_key_set = _ssm_param_exists(ssm, backup_key_param)
    current_ai_cfg = _load_current_ai_config(ssm, ai_config_param)
    current_esc_cfg = _load_current_escalation_config(ssm, esc_config_param)
    existing_secrets = _load_current_escalation_secrets(ssm, esc_secrets_param)

    secret_keys = (
        "twilio_account_sid",
        "twilio_auth_token",
        "pushover_app_token",
        "pushover_user_key",
        "pushover_backup_user_key",
        "telegram_bot_token",
        "webhook_url",
        "smtp_password",
    )
    secret_flags = {k: bool(str(existing_secrets.get(k, "")).strip()) for k in secret_keys}

    if method == "POST":
        form = _parse_form_body(payload)
        section = form.get("form_section", "ai").strip().lower()

        if section == "smtp_test":
            host = current_esc_cfg.get("smtp_host", "")
            port = int(current_esc_cfg.get("smtp_port", 465) or 465)
            username = current_esc_cfg.get("smtp_username", "")
            from_email = current_esc_cfg.get("smtp_from_email", "") or username
            raw_to = current_esc_cfg.get("smtp_to_emails", "") or os.environ.get("ALERT_EMAIL", "").strip()
            to_emails = _parse_email_list(raw_to)
            password = str(existing_secrets.get("smtp_password", "")).strip()
            if not (host and username and password and to_emails):
                return _html_response(
                    400,
                    _render_config_page(
                        base_path,
                        current_ai_cfg,
                        primary_key_set,
                        backup_key_set,
                        current_esc_cfg,
                        secret_flags,
                        error_msg="Save valid SMTP Host, Username, Password / Auth Code, and Recipient Email(s) first before sending a test email.",
                    ),
                )
            sender_fn = smtp_send or _default_smtp_send
            test_text = (
                "OpenFallGuard SMTP Rich Email Test\n\n"
                "Your SMTP server is configured and working properly.\n"
                "Future fall alerts and weekly health digests will arrive as rich HTML emails (with automatic AWS SNS fallback).\n"
                "Disclaimer: Auxiliary home safety prototype only — not a medical device or replacement for 911."
            )
            test_html = (
                "<!doctype html><html><body style='margin:0;padding:20px;background:#f1f5f9;font-family:system-ui,sans-serif;color:#0f172a;'>"
                "<div style='max-width:560px;margin:0 auto;background:#fff;border-radius:12px;overflow:hidden;border:1px solid #e2e8f0;'>"
                "<div style='background:#0f766e;color:#fff;padding:18px 24px;'>"
                "<div style='font-size:12px;text-transform:uppercase;letter-spacing:0.08em;opacity:0.9;'>OpenFallGuard Test</div>"
                "<div style='font-size:20px;font-weight:700;margin-top:4px;'>SMTP Rich HTML Email Connected</div>"
                "</div>"
                "<div style='padding:20px 24px;font-size:14px;line-height:1.6;'>"
                "<p>Your SMTP server is configured and delivering rich HTML emails cleanly.</p>"
                "<p style='color:#475569;'>Fall alerts (with optional inline snapshots) and weekly health digests will now use this channel, with automatic fallback to AWS SNS if SMTP is ever unreachable.</p>"
                "<p style='font-size:12px;color:#64748b;border-top:1px solid #e2e8f0;margin-top:18px;padding-top:10px;'>"
                "Disclaimer: Auxiliary home safety prototype only — not a medical device or replacement for 911.</p>"
                "</div></div></body></html>"
            )
            try:
                sender_fn(
                    host=host,
                    port=port,
                    username=username,
                    password=password,
                    from_email=from_email,
                    to_emails=to_emails,
                    subject="OpenFallGuard SMTP Rich Email Test",
                    text_body=test_text,
                    html_body=test_html,
                )
                logger.info("SMTP test email sent host=%s port=%d recipients=%d", host, port, len(to_emails))
                return _html_response(
                    200,
                    _render_config_page(
                        base_path,
                        current_ai_cfg,
                        primary_key_set,
                        backup_key_set,
                        current_esc_cfg,
                        secret_flags,
                        status_msg=f"Test rich HTML email sent successfully via {host}:{port} to {len(to_emails)} recipient(s)! Check your inbox (and spam folder on first send).",
                    ),
                )
            except Exception as exc:
                err_code = f" ({exc.smtp_code})" if hasattr(exc, "smtp_code") and getattr(exc, "smtp_code") else ""
                logger.warning("SMTP test email failed host=%s port=%d error=%s%s", host, port, type(exc).__name__, err_code)
                return _html_response(
                    400,
                    _render_config_page(
                        base_path,
                        current_ai_cfg,
                        primary_key_set,
                        backup_key_set,
                        current_esc_cfg,
                        secret_flags,
                        error_msg=f"SMTP test failed: {type(exc).__name__}{err_code}. Check SMTP host/port (465 SSL or 587 STARTTLS), authorization code, and ensure From Email matches Username for 163/QQ.",
                    ),
                )

        if section == "escalation":
            raw_wait = form.get("escalation_wait_seconds")
            raw_backup_wait = form.get("backup_escalation_wait_seconds")
            err = ""
            if raw_wait is not None and str(raw_wait).strip() != "":
                wait_sec, err = _parse_wait_seconds(raw_wait, "Primary Wait")
            else:
                wait_sec = 120
            if not err and raw_backup_wait is not None and str(raw_backup_wait).strip() != "":
                backup_wait_sec, err = _parse_wait_seconds(raw_backup_wait, "Backup Contact Wait")
            elif not err:
                backup_wait_sec = 120
            else:
                backup_wait_sec = 120

            # Support both new single `escalation_channel` selector and legacy `voice_provider` field
            esc_channel = form.get("escalation_channel", "").strip().lower()
            if not esc_channel:
                esc_channel = form.get("voice_provider", "none").strip().lower() or "none"
            v_provider = esc_channel if esc_channel in {"twilio", "aws"} else "none"

            primary_phone = form.get("emergency_phone_number", "").strip()
            backup_phone = form.get("backup_emergency_phone_number", "").strip()
            aws_orig = form.get("voice_origination_number", "").strip()
            twilio_from = form.get("twilio_from_number", "").strip()
            smtp_host = form.get("smtp_host", "").strip()
            e_provider = "smtp" if smtp_host else "sns"
            smtp_port_val, port_err = _parse_smtp_port(form.get("smtp_port", "465"))
            smtp_user = form.get("smtp_username", "").strip()
            smtp_from = form.get("smtp_from_email", "").strip()
            smtp_to = form.get("smtp_to_emails", "").strip()
            smtp_inline = True
            tg_chat_id = form.get("telegram_chat_id", "").strip()
            digest_tpl = form.get("weekly_digest_template", "concise").strip() or "concise"

            draft_esc = {
                "escalation_wait_seconds": wait_sec if wait_sec is not None else 120,
                "backup_escalation_wait_seconds": backup_wait_sec if backup_wait_sec is not None else 120,
                "escalation_channel": esc_channel,
                "voice_provider": v_provider,
                "emergency_phone_number": primary_phone,
                "backup_emergency_phone_number": backup_phone,
                "voice_origination_number": aws_orig,
                "twilio_from_number": twilio_from,
                "email_provider": e_provider,
                "smtp_host": smtp_host,
                "smtp_port": smtp_port_val if smtp_port_val is not None else form.get("smtp_port", "465"),
                "smtp_username": smtp_user,
                "smtp_from_email": smtp_from,
                "smtp_to_emails": smtp_to,
                "smtp_inline_photos": smtp_inline,
                "telegram_chat_id": tg_chat_id,
                "weekly_digest_template": digest_tpl,
            }

            merged_secrets = dict(existing_secrets)
            for k in secret_keys:
                new_val = form.get(k, "").strip()
                if new_val:
                    merged_secrets[k] = new_val

            if not err and esc_channel not in SUPPORTED_ESCALATION_CHANNELS:
                err = "Escalation Channel must be 'none', 'twilio', 'aws', or 'pushover'."
            if not err:
                err = (
                    _validate_phone(primary_phone, "Primary Phone")
                    or _validate_phone(backup_phone, "Backup Phone")
                    or _validate_phone(aws_orig, "AWS Voice Origination Number")
                    or _validate_phone(twilio_from, "Twilio From Number")
                )
            if not err and esc_channel == "twilio":
                tw_sid = str(merged_secrets.get("twilio_account_sid") or "").strip()
                tw_tok = str(merged_secrets.get("twilio_auth_token") or "").strip()
                if not primary_phone or not twilio_from:
                    err = "Twilio Voice requires Primary Phone and Twilio From Number in E.164 format."
                elif not tw_sid or not tw_tok:
                    err = "Twilio Voice requires Twilio Account SID and Twilio Auth Token."
                elif not TWILIO_SID_RE.match(tw_sid):
                    err = "Twilio Account SID must start with 'AC' and contain only letters/digits (no spaces)."
                elif any(ch.isspace() for ch in tw_tok):
                    err = "Twilio Auth Token must not contain spaces."
            if not err and esc_channel == "aws":
                if not primary_phone or not aws_orig:
                    err = "AWS Voice requires Primary Phone and AWS Voice Origination Number in E.164 format."
            if not err and esc_channel == "pushover":
                if not merged_secrets.get("pushover_app_token") or not merged_secrets.get("pushover_user_key"):
                    err = "Pushover Emergency requires Pushover App Token and Pushover Primary User Key."
            if not err and smtp_host and port_err:
                err = port_err
            if not err and smtp_host:
                smtp_pw = str(merged_secrets.get("smtp_password") or "").strip()
                effective_to = smtp_to or os.environ.get("ALERT_EMAIL", "").strip()
                recipients = _parse_email_list(effective_to)
                if not SMTP_HOST_RE.match(smtp_host):
                    err = "SMTP Host is invalid (e.g. smtp.163.com or smtp.gmail.com)."
                elif not smtp_user or not EMAIL_RE.match(smtp_user):
                    err = "SMTP Username must be a valid email address (e.g. you@163.com)."
                elif smtp_from and not EMAIL_RE.match(smtp_from):
                    err = "From Email must be a valid email address (or leave blank to use SMTP Username)."
                elif not smtp_pw:
                    err = "SMTP Password / Authorization Code is required when SMTP Host is set."
                elif not recipients or any(not EMAIL_RE.match(r) for r in recipients):
                    err = "Enter at least one valid Recipient Email address (comma-separated)."
            if not err and not TEMPLATE_NAME_RE.match(digest_tpl):
                err = "Weekly Digest Template name may only contain letters, digits, underscores, and hyphens."

            if err:
                return _html_response(
                    400,
                    _render_config_page(
                        base_path,
                        current_ai_cfg,
                        primary_key_set,
                        backup_key_set,
                        draft_esc,
                        secret_flags,
                        error_msg=err,
                    ),
                )

            esc_doc = {**draft_esc, "updated_at": ts}
            ssm.put_parameter(
                Name=esc_config_param,
                Value=json.dumps(esc_doc, ensure_ascii=False),
                Type="SecureString",
                Overwrite=True,
            )
            if any(merged_secrets.get(k) for k in secret_keys):
                ssm.put_parameter(
                    Name=esc_secrets_param,
                    Value=json.dumps(merged_secrets, ensure_ascii=False),
                    Type="SecureString",
                    Overwrite=True,
                )
            updated_flags = {k: bool(str(merged_secrets.get(k, "")).strip()) for k in secret_keys}
            logger.info(
                "Saved escalation/notification config voice_provider=%s wait=%ss backup_wait=%ss",
                v_provider,
                wait_sec,
                backup_wait_sec,
            )
            return _html_response(
                200,
                _render_config_page(
                    base_path,
                    current_ai_cfg,
                    primary_key_set,
                    backup_key_set,
                    draft_esc,
                    updated_flags,
                    status_msg="Saved Escalation & Notification settings to AWS SSM Parameter Store. Changes take effect within 60 seconds (no redeploy needed).",
                ),
            )

        # Default section: AI Provider Settings
        p_provider = form.get("primary_provider", "").strip().lower()
        p_model = form.get("primary_model_id", "").strip()
        p_url = form.get("primary_base_url", "").strip()
        p_key = form.get("primary_api_key", "").strip()

        b_provider = form.get("backup_provider", "none").strip().lower() or "none"
        b_model = form.get("backup_model_id", "").strip()
        b_url = form.get("backup_base_url", "").strip()
        b_key = form.get("backup_api_key", "").strip()

        draft_ai = {
            "primary": {"provider": p_provider, "model_id": p_model, "base_url": p_url},
            "backup": {"provider": b_provider, "model_id": b_model, "base_url": b_url},
        }

        err = _validate_ai_slot("Primary", p_provider, p_model, p_url, p_key, primary_key_set)
        if not err and b_provider != "none":
            err = _validate_ai_slot("Backup", b_provider, b_model, b_url, b_key, backup_key_set)
        if err:
            return _html_response(
                400,
                _render_config_page(
                    base_path,
                    draft_ai,
                    primary_key_set,
                    backup_key_set,
                    current_esc_cfg,
                    secret_flags,
                    error_msg=err,
                ),
            )

        if p_provider == "openai" and p_key:
            ssm.put_parameter(
                Name=primary_key_param,
                Value=p_key,
                Type="SecureString",
                Overwrite=True,
            )
            primary_key_set = True

        if b_provider == "openai" and b_key:
            ssm.put_parameter(
                Name=backup_key_param,
                Value=b_key,
                Type="SecureString",
                Overwrite=True,
            )
            backup_key_set = True

        stored_doc = {
            "primary": {
                "provider": p_provider,
                "model_id": p_model,
                "base_url": p_url if p_provider == "openai" else "",
                "api_key_ssm_param": primary_key_param,
            },
            "backup": {
                "provider": b_provider,
                "model_id": "" if b_provider == "none" else b_model,
                "base_url": b_url if b_provider == "openai" else "",
                "api_key_ssm_param": backup_key_param,
            },
            "updated_at": ts,
        }
        ssm.put_parameter(
            Name=ai_config_param,
            Value=json.dumps(stored_doc, ensure_ascii=False),
            Type="String",
            Overwrite=True,
        )
        logger.info(
            "Saved AI provider config primary=%s/%s backup=%s/%s",
            p_provider,
            p_model,
            b_provider,
            b_model,
        )
        return _html_response(
            200,
            _render_config_page(
                base_path,
                draft_ai,
                primary_key_set,
                backup_key_set,
                current_esc_cfg,
                secret_flags,
                status_msg="Saved AI Provider settings to AWS SSM Parameter Store. Changes take effect within 60 seconds (no redeploy needed).",
            ),
        )

    return _html_response(
        200,
        _render_config_page(
            base_path,
            current_ai_cfg,
            primary_key_set,
            backup_key_set,
            current_esc_cfg,
            secret_flags,
        ),
    )


def lambda_handler(event, context):
    return handle_config_request(event)
