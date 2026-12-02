import base64
import hashlib
import hmac
import html
import json
import logging
import os
import re
import time
import urllib.parse

logger = logging.getLogger()
logger.setLevel(logging.INFO)

SUPPORTED_AI_PROVIDERS = {"openai", "bedrock"}
SUPPORTED_VOICE_PROVIDERS = {"none", "twilio", "aws"}
E164_RE = re.compile(r"^\+[1-9][0-9]{6,14}$")
TWILIO_SID_RE = re.compile(r"^AC[A-Za-z0-9]{16,64}$")
TEMPLATE_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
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
    if data:
        return {
            "escalation_wait_seconds": int(data.get("escalation_wait_seconds", 120)),
            "backup_escalation_wait_seconds": int(data.get("backup_escalation_wait_seconds", 120)),
            "voice_provider": str(data.get("voice_provider", "none")).strip().lower() or "none",
            "emergency_phone_number": str(data.get("emergency_phone_number", "")).strip(),
            "backup_emergency_phone_number": str(data.get("backup_emergency_phone_number", "")).strip(),
            "voice_origination_number": str(data.get("voice_origination_number", "")).strip(),
            "twilio_from_number": str(data.get("twilio_from_number", "")).strip(),
            "telegram_chat_id": str(data.get("telegram_chat_id", "")).strip(),
            "weekly_digest_template": str(data.get("weekly_digest_template", "concise")).strip() or "concise",
        }
    env_phone = os.environ.get("EMERGENCY_PHONE_NUMBER", "").strip()
    env_provider = os.environ.get("VOICE_PROVIDER", "aws").strip().lower() or "aws"
    return {
        "escalation_wait_seconds": int(os.environ.get("ESCALATION_WAIT_SECONDS", "120")),
        "backup_escalation_wait_seconds": int(os.environ.get("BACKUP_ESCALATION_WAIT_SECONDS", "120")),
        "voice_provider": env_provider if env_phone else "none",
        "emergency_phone_number": env_phone,
        "backup_emergency_phone_number": os.environ.get("BACKUP_EMERGENCY_PHONE_NUMBER", "").strip(),
        "voice_origination_number": os.environ.get("VOICE_ORIGINATION_NUMBER", "").strip(),
        "twilio_from_number": os.environ.get("TWILIO_FROM_NUMBER", "").strip(),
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

    vp = str(esc_cfg.get("voice_provider", "none")).strip().lower()
    vp_none = " selected" if vp == "none" else ""
    vp_twilio = " selected" if vp == "twilio" else ""
    vp_aws = " selected" if vp == "aws" else ""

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
        "<h3>2. Escalation, Phone Calls &amp; Notifications</h3>"
        "<p style='color:#475569;font-size:13px;'>Configure wait timers, phone call escalation (Twilio or AWS Voice), Pushover Emergency, Telegram, Webhook, and Weekly Digest.</p>"
        f"<form method='POST' action='{save_action}'>"
        "<input type='hidden' name='form_section' value='escalation'/>"
        "<fieldset style='border:1px solid #cbd5e1;border-radius:8px;padding:16px;margin-bottom:16px;'>"
        "<legend style='font-weight:700;padding:0 6px;'>Escalation Wait Timers</legend>"
        "<div class='row'>"
        f"<div><label for='escalation_wait_seconds'><strong>Primary Wait (seconds)</strong></label>"
        f"<input id='escalation_wait_seconds' name='escalation_wait_seconds' type='number' min='10' max='3600' value='{html.escape(str(esc_cfg.get('escalation_wait_seconds', 120)))}' required/></div>"
        f"<div><label for='backup_escalation_wait_seconds'><strong>Backup Contact Wait (seconds)</strong></label>"
        f"<input id='backup_escalation_wait_seconds' name='backup_escalation_wait_seconds' type='number' min='10' max='3600' value='{html.escape(str(esc_cfg.get('backup_escalation_wait_seconds', 120)))}' required/></div>"
        "</div>"
        "</fieldset>"
        "<fieldset style='border:1px solid #cbd5e1;border-radius:8px;padding:16px;margin-bottom:16px;'>"
        "<legend style='font-weight:700;padding:0 6px;'>Automated Phone Call Escalation</legend>"
        "<label for='voice_provider'><strong>Voice Provider</strong></label>"
        "<select id='voice_provider' name='voice_provider'>"
        f"<option value='none'{vp_none}>Disabled (Email / Pushover only)</option>"
        f"<option value='twilio'{vp_twilio}>Twilio Voice</option>"
        f"<option value='aws'{vp_aws}>AWS End User Messaging Voice</option>"
        "</select>"
        "<div class='row'>"
        f"<div><label for='emergency_phone_number'><strong>Primary Phone (E.164, e.g. +19025551234)</strong></label>"
        f"<input id='emergency_phone_number' name='emergency_phone_number' type='tel' value='{html.escape(str(esc_cfg.get('emergency_phone_number', '')))}' autocomplete='off'/></div>"
        f"<div><label for='backup_emergency_phone_number'><strong>Backup Phone (Optional, E.164)</strong></label>"
        f"<input id='backup_emergency_phone_number' name='backup_emergency_phone_number' type='tel' value='{html.escape(str(esc_cfg.get('backup_emergency_phone_number', '')))}' autocomplete='off'/></div>"
        "</div>"
        "<div class='row'>"
        f"<div><label for='twilio_from_number'><strong>Twilio From Number</strong> (Twilio mode)</label>"
        f"<input id='twilio_from_number' name='twilio_from_number' type='tel' value='{html.escape(str(esc_cfg.get('twilio_from_number', '')))}' autocomplete='off'/></div>"
        f"<div><label for='voice_origination_number'><strong>AWS Voice Origination Number</strong> (AWS mode)</label>"
        f"<input id='voice_origination_number' name='voice_origination_number' type='tel' value='{html.escape(str(esc_cfg.get('voice_origination_number', '')))}' autocomplete='off'/></div>"
        "</div>"
        f"<label for='twilio_account_sid'><strong>Twilio Account SID (starts with AC...)</strong> — {_secret_badge(secret_flags.get('twilio_account_sid', False))}</label>"
        "<input id='twilio_account_sid' name='twilio_account_sid' type='password' value='' autocomplete='new-password'/>"
        f"<label for='twilio_auth_token'><strong>Twilio Auth Token</strong> — {_secret_badge(secret_flags.get('twilio_auth_token', False))}</label>"
        "<input id='twilio_auth_token' name='twilio_auth_token' type='password' value='' autocomplete='new-password'/>"
        "</fieldset>"
        "<fieldset style='border:1px solid #cbd5e1;border-radius:8px;padding:16px;margin-bottom:16px;'>"
        "<legend style='font-weight:700;padding:0 6px;'>Pushover Emergency (Optional — Bypasses Silent Mode)</legend>"
        f"<label for='pushover_app_token'><strong>Pushover App Token</strong> — {_secret_badge(secret_flags.get('pushover_app_token', False))}</label>"
        "<input id='pushover_app_token' name='pushover_app_token' type='password' value='' autocomplete='new-password'/>"
        f"<label for='pushover_user_key'><strong>Pushover Primary User Key</strong> — {_secret_badge(secret_flags.get('pushover_user_key', False))}</label>"
        "<input id='pushover_user_key' name='pushover_user_key' type='password' value='' autocomplete='new-password'/>"
        f"<label for='pushover_backup_user_key'><strong>Pushover Backup User Key</strong> — {_secret_badge(secret_flags.get('pushover_backup_user_key', False))}</label>"
        "<input id='pushover_backup_user_key' name='pushover_backup_user_key' type='password' value='' autocomplete='new-password'/>"
        "</fieldset>"
        "<fieldset style='border:1px solid #cbd5e1;border-radius:8px;padding:16px;margin-bottom:16px;'>"
        "<legend style='font-weight:700;padding:0 6px;'>Instant Chat &amp; Weekly Digest (Optional)</legend>"
        f"<label for='telegram_bot_token'><strong>Telegram Bot Token</strong> — {_secret_badge(secret_flags.get('telegram_bot_token', False))}</label>"
        "<input id='telegram_bot_token' name='telegram_bot_token' type='password' value='' autocomplete='new-password'/>"
        f"<label for='telegram_chat_id'><strong>Telegram Chat / Family Group ID</strong></label>"
        f"<input id='telegram_chat_id' name='telegram_chat_id' type='text' value='{html.escape(str(esc_cfg.get('telegram_chat_id', '')))}' autocomplete='off'/>"
        f"<label for='webhook_url'><strong>Generic Webhook URL</strong> — {_secret_badge(secret_flags.get('webhook_url', False))}</label>"
        "<input id='webhook_url' name='webhook_url' type='password' value='' autocomplete='new-password'/>"
        f"<label for='weekly_digest_template'><strong>Weekly Digest Template</strong> <span style='font-weight:400;color:#64748b;'>(concise, warm_family, detailed_metrics, off, or custom name)</span></label>"
        f"<input id='weekly_digest_template' name='weekly_digest_template' type='text' value='{html.escape(str(esc_cfg.get('weekly_digest_template', 'concise')))}' autocomplete='off'/>"
        "</fieldset>"
        "<button type='submit' class='btn-save-alt'>Save Escalation &amp; Notification Settings to SSM</button>"
        "</form>"
        f"{DISCLAIMER_HTML}"
        "</body></html>"
    )


def handle_config_request(event: dict, ssm_client=None, now: int = None) -> dict:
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
    )
    secret_flags = {k: bool(str(existing_secrets.get(k, "")).strip()) for k in secret_keys}

    if method == "POST":
        form = _parse_form_body(payload)
        section = form.get("form_section", "ai").strip().lower()

        if section == "escalation":
            wait_sec, err = _parse_wait_seconds(form.get("escalation_wait_seconds", "120"), "Primary Wait")
            if not err:
                backup_wait_sec, err = _parse_wait_seconds(
                    form.get("backup_escalation_wait_seconds", "120"),
                    "Backup Contact Wait",
                )
            else:
                backup_wait_sec = current_esc_cfg["backup_escalation_wait_seconds"]

            v_provider = form.get("voice_provider", "none").strip().lower() or "none"
            primary_phone = form.get("emergency_phone_number", "").strip()
            backup_phone = form.get("backup_emergency_phone_number", "").strip()
            aws_orig = form.get("voice_origination_number", "").strip()
            twilio_from = form.get("twilio_from_number", "").strip()
            tg_chat_id = form.get("telegram_chat_id", "").strip()
            digest_tpl = form.get("weekly_digest_template", "concise").strip() or "concise"

            draft_esc = {
                "escalation_wait_seconds": wait_sec if wait_sec is not None else form.get("escalation_wait_seconds", "120"),
                "backup_escalation_wait_seconds": (
                    backup_wait_sec if backup_wait_sec is not None else form.get("backup_escalation_wait_seconds", "120")
                ),
                "voice_provider": v_provider,
                "emergency_phone_number": primary_phone,
                "backup_emergency_phone_number": backup_phone,
                "voice_origination_number": aws_orig,
                "twilio_from_number": twilio_from,
                "telegram_chat_id": tg_chat_id,
                "weekly_digest_template": digest_tpl,
            }

            merged_secrets = dict(existing_secrets)
            for k in secret_keys:
                new_val = form.get(k, "").strip()
                if new_val:
                    merged_secrets[k] = new_val

            if not err and v_provider not in SUPPORTED_VOICE_PROVIDERS:
                err = "Voice Provider must be 'none', 'twilio', or 'aws'."
            if not err:
                err = (
                    _validate_phone(primary_phone, "Primary Phone")
                    or _validate_phone(backup_phone, "Backup Phone")
                    or _validate_phone(aws_orig, "AWS Voice Origination Number")
                    or _validate_phone(twilio_from, "Twilio From Number")
                )
            if not err and v_provider == "twilio":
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
            if not err and v_provider == "aws":
                if not primary_phone or not aws_orig:
                    err = "AWS Voice requires Primary Phone and AWS Voice Origination Number in E.164 format."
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
