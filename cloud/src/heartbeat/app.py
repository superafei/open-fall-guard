import base64
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
import hmac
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

logger = logging.getLogger()
logger.setLevel(logging.INFO)

DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
TEMPLATE_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
DEFAULT_SSM_CACHE_TTL_SECONDS = 60
_SSM_CACHE = {}

DISCLAIMER = (
    "Disclaimer: Auxiliary home safety prototype only — not a medical device or replacement for 911."
)

DEFAULT_OFFLINE_TEMPLATE = (
    "[OpenFallGuard OFFLINE ALERT]\n"
    "Your home box for {room_name} ({device_id}) has not checked in for "
    "{silent_minutes} minutes (threshold: {timeout_minutes} minutes).\n"
    "Please check the home box power, internet connection, or Docker container.\n"
    "This is an automated message — please do not reply to this email.\n"
    "{disclaimer}\n"
)

DEFAULT_RECOVERY_TEMPLATE = (
    "[OpenFallGuard RECOVERY]\n"
    "Your home box for {room_name} ({device_id}) is back online and sending heartbeats normally.\n"
    "This is an automated message — please do not reply to this email.\n"
    "{disclaimer}\n"
)

DEFAULT_OFFLINE_HTML_TEMPLATE = """<!doctype html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background-color:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;color:#0f172a;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#f1f5f9;padding:20px 10px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:580px;background-color:#ffffff;border-radius:12px;overflow:hidden;border:1px solid #e2e8f0;">
          <tr>
            <td style="background-color:#d97706;padding:18px 24px;color:#ffffff;">
              <div style="font-size:12px;letter-spacing:0.08em;text-transform:uppercase;opacity:0.9;font-weight:700;">OpenFallGuard Offline Notice</div>
              <div style="font-size:20px;font-weight:700;margin-top:4px;">Home Box Offline: {room_name}</div>
            </td>
          </tr>
          <tr>
            <td style="padding:20px 24px;font-size:14px;line-height:1.6;">
              <p style="margin:0 0 12px 0;">Your home box for <strong>{room_name}</strong> ({device_id}) has not checked in for <strong>{silent_minutes} minutes</strong> (threshold: {timeout_minutes} minutes).</p>
              <p style="margin:0 0 12px 0;color:#475569;">Please check the home box power, internet connection, or running service.</p>
              <p style="font-size:12px;color:#64748b;border-top:1px solid #e2e8f0;margin-top:18px;padding-top:12px;">This is an automated message — please do not reply to this email.<br/>{disclaimer}</p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""

DEFAULT_RECOVERY_HTML_TEMPLATE = """<!doctype html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background-color:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;color:#0f172a;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#f1f5f9;padding:20px 10px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:580px;background-color:#ffffff;border-radius:12px;overflow:hidden;border:1px solid #e2e8f0;">
          <tr>
            <td style="background-color:#15803d;padding:18px 24px;color:#ffffff;">
              <div style="font-size:12px;letter-spacing:0.08em;text-transform:uppercase;opacity:0.9;font-weight:700;">OpenFallGuard Recovery</div>
              <div style="font-size:20px;font-weight:700;margin-top:4px;">Home Box Back Online: {room_name}</div>
            </td>
          </tr>
          <tr>
            <td style="padding:20px 24px;font-size:14px;line-height:1.6;">
              <p style="margin:0 0 12px 0;">Your home box for <strong>{room_name}</strong> ({device_id}) is back online and sending heartbeats normally.</p>
              <p style="font-size:12px;color:#64748b;border-top:1px solid #e2e8f0;margin-top:18px;padding-top:12px;">This is an automated message — please do not reply to this email.<br/>{disclaimer}</p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""

DEFAULT_WEEKLY_DIGEST_HTML_TEMPLATE = """<!doctype html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background-color:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;color:#0f172a;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#f1f5f9;padding:20px 10px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:620px;background-color:#ffffff;border-radius:12px;overflow:hidden;border:1px solid #e2e8f0;">
          <tr>
            <td style="background-color:{header_bg};padding:20px 24px;color:#ffffff;">
              <div style="font-size:12px;letter-spacing:0.08em;text-transform:uppercase;opacity:0.9;font-weight:700;">OpenFallGuard Weekly Health Digest</div>
              <div style="font-size:20px;font-weight:700;margin-top:4px;">{period_label}</div>
              <div style="font-size:12px;opacity:0.9;margin-top:4px;">Generated: {generated_at}</div>
            </td>
          </tr>
          <tr>
            <td style="padding:20px 24px;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-bottom:18px;">
                <tr>
                  <td width="25%" style="padding:10px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;text-align:center;">
                    <div style="font-size:11px;color:#64748b;text-transform:uppercase;">Online</div>
                    <div style="font-size:18px;font-weight:700;color:#0f766e;margin-top:2px;">{online_devices}/{total_devices}</div>
                  </td>
                  <td width="25%" style="padding:10px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;text-align:center;">
                    <div style="font-size:11px;color:#64748b;text-transform:uppercase;">Screened</div>
                    <div style="font-size:18px;font-weight:700;color:#0f172a;margin-top:2px;">{total_screened}</div>
                  </td>
                  <td width="25%" style="padding:10px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;text-align:center;">
                    <div style="font-size:11px;color:#64748b;text-transform:uppercase;">Filtered FP</div>
                    <div style="font-size:18px;font-weight:700;color:#334155;margin-top:2px;">{total_false_positives}</div>
                  </td>
                  <td width="25%" style="padding:10px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;text-align:center;">
                    <div style="font-size:11px;color:#64748b;text-transform:uppercase;">Alerts</div>
                    <div style="font-size:18px;font-weight:700;color:#b91c1c;margin-top:2px;">{total_confirmed_falls}</div>
                  </td>
                </tr>
              </table>
              <h3 style="margin:0 0 8px 0;font-size:15px;color:#0f172a;">Monitored Rooms</h3>
              <table role="presentation" width="100%" cellspacing="0" cellpadding="8" style="border-collapse:collapse;font-size:13px;border:1px solid #e2e8f0;margin-bottom:18px;">
                <tr style="background:#f8fafc;color:#475569;text-align:left;">
                  <th style="border-bottom:1px solid #e2e8f0;">Room</th>
                  <th style="border-bottom:1px solid #e2e8f0;">Status</th>
                  <th style="border-bottom:1px solid #e2e8f0;">Screened / FP / Alerts / Offline</th>
                </tr>
                {device_rows_html}
              </table>
              {service_health_html}
              {admin_link_html}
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

WEEKLY_DIGEST_TEMPLATES = {
    "concise": (
        "[OpenFallGuard Weekly Health Digest] ({period_label})\n"
        "Devices online: {online_devices}/{total_devices}\n"
        "Screened locally: {total_screened} | AI-filtered false positives: {total_false_positives} | "
        "Confirmed alerts: {total_confirmed_falls} | Offline events: {total_offline_events}\n"
        "{device_lines}\n\n"
        "This is an automated message — please do not reply to this email.\n"
        "{disclaimer}\n"
    ),
    "warm_family": (
        "Hello family — here is your weekly check-in from OpenFallGuard ({period_label}):\n\n"
        "{online_devices} of {total_devices} monitored home box(es) are online and running smoothly.\n"
        "Over the past week, the system screened {total_screened} potential moment(s), "
        "automatically filtered out {total_false_positives} everyday false positive(s), "
        "sent {total_confirmed_falls} confirmed fall alert(s), and recorded {total_offline_events} offline event(s).\n\n"
        "Room summary:\n"
        "{device_lines}\n\n"
        "Wishing everyone at home a safe and peaceful week ahead!\n"
        "This is an automated message — please do not reply to this email.\n"
        "{disclaimer}\n"
    ),
    "detailed_metrics": (
        "=== OpenFallGuard Weekly Health & System Report ===\n"
        "Period: {period_label}\n"
        "Generated (UTC): {generated_at}\n\n"
        "[Summary]\n"
        "- Monitored Devices: {total_devices} (Online: {online_devices}, Offline: {offline_devices})\n"
        "- Total Local Triggers Screened: {total_screened}\n"
        "- Auto-Filtered False Positives: {total_false_positives}\n"
        "- Confirmed Fall Alerts Sent: {total_confirmed_falls}\n"
        "- Offline Incidents: {total_offline_events}\n\n"
        "[Per-Device Breakdown]\n"
        "{device_lines}\n\n"
        "This is an automated message — please do not reply to this email.\n"
        "{disclaimer}\n"
    ),
}


class _SafeFormatDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def _get_clients():
    import boto3

    return boto3.resource("dynamodb"), boto3.client("sns"), boto3.client("s3"), boto3.client("ssm")


def _unpack_clients(clients):
    if clients is None:
        return _get_clients()
    if len(clients) == 2:
        ddb, sns = clients
        return ddb, sns, None, None
    if len(clients) == 3:
        ddb, sns, s3 = clients
        return ddb, sns, s3, None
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


def _load_ssm_string(ssm_client, param_name: str, now: float = None) -> str:
    name = str(param_name or "").strip()
    if not name or ssm_client is None:
        return ""
    ts = time.time() if now is None else float(now)
    ttl = _ssm_cache_ttl()
    cache_key = f"str:{name}"
    cached = _SSM_CACHE.get(cache_key)
    if cached is not None and (ts - cached[1]) < ttl:
        return cached[0]
    try:
        resp = ssm_client.get_parameter(Name=name, WithDecryption=True)
        val = str((resp.get("Parameter") or {}).get("Value", "")).strip()
        _SSM_CACHE[cache_key] = (val, ts)
        return val
    except Exception:
        _SSM_CACHE[cache_key] = ("", ts)
        return ""


def _default_http_get(url: str, headers: dict = None, timeout: float = 8.0) -> tuple:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return getattr(resp, "status", 200), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            err_body = ""
        return exc.code, err_body


def _default_http_request(url: str, body: bytes, content_type: str, timeout: float = 8.0) -> tuple:
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": content_type},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return getattr(resp, "status", 200), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            err_body = ""
        return exc.code, err_body


def _check_twilio_health(http_get, account_sid: str, auth_token: str, low_balance: float = 2.0) -> tuple:
    """Free read-only check of Twilio account type (Trial vs Full), status, and remaining balance."""
    auth = base64.b64encode(f"{account_sid}:{auth_token}".encode("utf-8")).decode("ascii")
    headers = {"Authorization": f"Basic {auth}"}
    base = f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}"
    try:
        status, body = http_get(f"{base}.json", headers=headers)
    except Exception as exc:
        return "error", f"[ACTION NEEDED] Twilio Voice: Connection check failed ({type(exc).__name__})."

    if status in (401, 403):
        return "error", "[ACTION NEEDED] Twilio Voice: Authentication failed — check Account SID / Auth Token in /admin/ai."
    if status < 200 or status >= 300:
        return "error", f"[ACTION NEEDED] Twilio Voice: Account check returned HTTP {status}."

    try:
        acc = json.loads(body)
    except Exception:
        acc = {}
    acc_type = str(acc.get("type", "")).strip()
    acc_status = str(acc.get("status", "")).strip().lower()

    bal_str = ""
    bal_num = None
    try:
        b_status, b_body = http_get(f"{base}/Balance.json", headers=headers)
        if 200 <= b_status < 300:
            b_data = json.loads(b_body)
            raw_bal = b_data.get("balance")
            currency = str(b_data.get("currency", "USD")).strip() or "USD"
            if raw_bal is not None:
                bal_num = float(raw_bal)
                bal_str = f"{bal_num:.2f} {currency}"
    except Exception:
        pass

    bal_note = f" (balance: {bal_str})" if bal_str else ""
    if acc_status and acc_status != "active":
        return "error", f"[ACTION NEEDED] Twilio Voice: Account status is '{acc_status}'{bal_note} — emergency calls will fail until resolved."
    if acc_type.lower() == "trial":
        return (
            "warn",
            f"[ACTION NEEDED] Twilio Voice: Account is still in TRIAL mode{bal_note}. "
            "Trial accounts cannot speak custom fall details and stop calling when trial credits run out — upgrade in Twilio Console for full protection.",
        )
    if bal_num is not None and bal_num < low_balance:
        return "warn", f"[ACTION NEEDED] Twilio Voice: Low balance ({bal_str}) — please top up so emergency calls are not interrupted."
    return "ok", f"[OK] Twilio Voice: Active paid account{bal_note}."


def _check_openai_health(
    http_get,
    slot_label: str,
    base_url: str,
    model_id: str,
    api_key: str,
    low_balance: float = 1.0,
) -> tuple:
    """Free read-only check of OpenAI-compatible API key validity + balance (where provider exposes a balance API)."""
    clean_base = str(base_url or "").strip().rstrip("/")
    if not clean_base or not api_key:
        return "error", f"[ACTION NEEDED] {slot_label} AI ({model_id or 'unset'}): Missing Base URL or API key in /admin/ai."

    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        status, _ = http_get(f"{clean_base}/models", headers=headers)
    except Exception as exc:
        return "error", f"[ACTION NEEDED] {slot_label} AI ({model_id}): Endpoint unreachable ({type(exc).__name__})."

    if status in (401, 403):
        return "error", f"[ACTION NEEDED] {slot_label} AI ({model_id}): API key rejected (HTTP {status}) — rotate key in /admin/ai."
    if status == 402:
        return "error", f"[ACTION NEEDED] {slot_label} AI ({model_id}): Insufficient credit / payment required (HTTP 402) — please top up."
    if status == 429:
        return "warn", f"[ACTION NEEDED] {slot_label} AI ({model_id}): Rate limit or quota exceeded (HTTP 429) — check account billing/quota."
    if status < 200 or status >= 300:
        return "warn", f"[ACTION NEEDED] {slot_label} AI ({model_id}): Health check returned HTTP {status}."

    # Optional balance check for well-known OpenAI-compatible providers that expose a free balance endpoint
    host = (urllib.parse.urlparse(clean_base).hostname or "").lower()
    bal_note = ""
    if host == "api.deepseek.com" or host.endswith(".deepseek.com"):
        try:
            b_status, b_body = http_get("https://api.deepseek.com/user/balance", headers=headers)
            if 200 <= b_status < 300:
                b_data = json.loads(b_body)
                is_avail = b_data.get("is_available", True)
                infos = b_data.get("balance_infos") or []
                parts = []
                min_bal = None
                for info in infos:
                    if isinstance(info, dict) and info.get("total_balance") is not None:
                        val = float(info["total_balance"])
                        cur = str(info.get("currency", "")).strip()
                        parts.append(f"{val:.2f} {cur}".strip())
                        min_bal = val if min_bal is None else min(min_bal, val)
                bal_str = ", ".join(parts)
                bal_note = f" (balance: {bal_str})" if bal_str else ""
                if not is_avail or (min_bal is not None and min_bal <= 0.0):
                    return "error", f"[ACTION NEEDED] {slot_label} AI ({model_id}): Account balance depleted{bal_note} — please top up!"
                if min_bal is not None and min_bal < low_balance:
                    return "warn", f"[ACTION NEEDED] {slot_label} AI ({model_id}): Low balance{bal_note} — please top up soon."
        except Exception:
            pass
    elif host == "openrouter.ai" or host.endswith(".openrouter.ai"):
        try:
            b_status, b_body = http_get("https://openrouter.ai/api/v1/credits", headers=headers)
            if 200 <= b_status < 300:
                b_data = (json.loads(b_body) or {}).get("data") or {}
                total_c = b_data.get("total_credits")
                total_u = b_data.get("total_usage")
                if total_c is not None and total_u is not None:
                    remaining = float(total_c) - float(total_u)
                    bal_note = f" (remaining: {remaining:.2f} USD)"
                    if remaining <= 0.0:
                        return "error", f"[ACTION NEEDED] {slot_label} AI ({model_id}): OpenRouter credits depleted{bal_note} — please top up!"
                    if remaining < low_balance:
                        return "warn", f"[ACTION NEEDED] {slot_label} AI ({model_id}): Low OpenRouter credits{bal_note} — please top up soon."
        except Exception:
            pass

    return "ok", f"[OK] {slot_label} AI ({model_id}): Key valid{bal_note}."


def _check_pushover_health(http_request, app_token: str, user_key: str) -> tuple:
    """Free official Pushover validation endpoint (sends zero push notifications)."""
    form_body = urllib.parse.urlencode({"token": app_token, "user": user_key}).encode("utf-8")
    try:
        status, body = http_request(
            "https://api.pushover.net/1/users/validate.json",
            form_body,
            "application/x-www-form-urlencoded",
        )
    except Exception as exc:
        return "error", f"[ACTION NEEDED] Pushover Emergency: Connection check failed ({type(exc).__name__})."

    try:
        data = json.loads(body) if body else {}
    except Exception:
        data = {}
    if status < 200 or status >= 300 or data.get("status") != 1:
        return "error", f"[ACTION NEEDED] Pushover Emergency: Validation failed (HTTP {status}) — check App Token / User Key in /admin/ai."
    devices = data.get("devices") or []
    if not devices:
        return "warn", "[ACTION NEEDED] Pushover Emergency: Key is valid but no active mobile devices are registered on this Pushover account."
    return "ok", f"[OK] Pushover Emergency: Active ({len(devices)} device(s) registered)."


def _check_telegram_health(http_get, bot_token: str) -> tuple:
    """Free official Telegram getMe check (sends zero chat messages)."""
    try:
        status, body = http_get(f"https://api.telegram.org/bot{bot_token}/getMe")
    except Exception as exc:
        return "error", f"[ACTION NEEDED] Telegram Bot: Connection check failed ({type(exc).__name__})."

    try:
        data = json.loads(body) if body else {}
    except Exception:
        data = {}
    if status < 200 or status >= 300 or not data.get("ok"):
        return "error", f"[ACTION NEEDED] Telegram Bot: Token check failed (HTTP {status}) — check Bot Token in /admin/ai."
    return "ok", "[OK] Telegram Bot: Token valid."


def _run_service_health_checks(ssm_client, http_get, http_request) -> list:
    """Probe all configured external services via free read-only endpoints to catch Trial/billing/key issues early."""
    if ssm_client is None:
        return []

    checks = []
    ai_cfg_param = os.environ.get("AI_CONFIG_SSM_PARAM", "/openfallguard/ai-config").strip()
    ai_cfg = _load_ssm_json(ssm_client, ai_cfg_param) if ai_cfg_param else {}
    for slot_key, slot_label in (("primary", "Primary"), ("backup", "Backup")):
        slot = ai_cfg.get(slot_key) or {}
        provider = str(slot.get("provider", "")).strip().lower()
        model_id = str(slot.get("model_id", "")).strip()
        if provider == "openai":
            key_param = str(slot.get("api_key_ssm_param") or f"/openfallguard/{slot_key}-ai-api-key").strip()
            api_key = _load_ssm_string(ssm_client, key_param)
            checks.append(_check_openai_health(http_get, slot_label, slot.get("base_url", ""), model_id, api_key))
        elif provider == "bedrock" and model_id:
            checks.append(("ok", f"[OK] {slot_label} AI ({model_id}): Amazon Bedrock (AWS IAM billing)."))

    esc_cfg = _load_ssm_json(ssm_client, os.environ.get("ESCALATION_CONFIG_SSM_PARAM", ""))
    esc_secrets = _load_ssm_json(ssm_client, os.environ.get("ESCALATION_SECRETS_SSM_PARAM", ""))

    voice_provider = str(esc_cfg.get("voice_provider", "")).strip().lower()
    tw_sid = str(esc_secrets.get("twilio_account_sid") or "").strip()
    tw_tok = str(esc_secrets.get("twilio_auth_token") or "").strip()
    if voice_provider == "twilio" and tw_sid and tw_tok:
        checks.append(_check_twilio_health(http_get, tw_sid, tw_tok))

    po_app = str(esc_secrets.get("pushover_app_token") or "").strip()
    po_user = str(esc_secrets.get("pushover_user_key") or "").strip()
    if po_app and po_user:
        checks.append(_check_pushover_health(http_request, po_app, po_user))

    tg_token = str(esc_secrets.get("telegram_bot_token") or "").strip()
    if tg_token:
        checks.append(_check_telegram_health(http_get, tg_token))

    # Sort warnings/errors to the top so urgent billing/key alerts stand out immediately
    priority = {"error": 0, "warn": 1, "ok": 2}
    checks.sort(key=lambda item: priority.get(item[0], 3))
    return checks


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


def _notify_chat_channels(http_request, event_type: str, title: str, message: str, ssm_client=None) -> dict:
    esc_cfg = _load_ssm_json(ssm_client, os.environ.get("ESCALATION_CONFIG_SSM_PARAM", ""))
    esc_secrets = _load_ssm_json(ssm_client, os.environ.get("ESCALATION_SECRETS_SSM_PARAM", ""))

    telegram_token = str(esc_secrets.get("telegram_bot_token") or os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip()
    telegram_chat_id = (
        str(esc_cfg.get("telegram_chat_id") or "").strip()
        if "telegram_chat_id" in esc_cfg
        else os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    )
    webhook_url = str(esc_secrets.get("webhook_url") or os.environ.get("WEBHOOK_URL", "")).strip()

    telegram_sent = False
    webhook_sent = False

    if telegram_token and telegram_chat_id:
        try:
            http_request(
                f"https://api.telegram.org/bot{telegram_token}/sendMessage",
                json.dumps({"chat_id": telegram_chat_id, "text": message}, ensure_ascii=False).encode("utf-8"),
                "application/json",
            )
            telegram_sent = True
        except Exception as exc:
            logger.warning("Telegram notice failed event_type=%s error=%s", event_type, type(exc).__name__)

    if webhook_url:
        try:
            payload = {
                "event_type": event_type,
                "title": title,
                "message": message,
                "text": message,
                "content": message,
                "timestamp": int(time.time()),
            }
            http_request(
                webhook_url,
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                "application/json",
            )
            webhook_sent = True
        except Exception as exc:
            logger.warning("Webhook notice failed event_type=%s error=%s", event_type, type(exc).__name__)

    return {"telegram_sent": telegram_sent, "webhook_sent": webhook_sent}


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


def _scan_all_devices(table) -> list:
    items = []
    scan_kwargs = {}
    while True:
        resp = table.scan(**scan_kwargs)
        items.extend(resp.get("Items", []) or [])
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
        scan_kwargs["ExclusiveStartKey"] = last_key
    return items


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


def _deliver_email_with_fallback(
    ssm_client,
    sns_client,
    alert_topic_arn: str,
    subject: str,
    text_body: str,
    html_body: str,
    smtp_send=None,
) -> bool:
    """Try SMTP rich HTML if enabled in SSM; automatically fall back to SNS on error or when disabled."""
    esc_cfg = _load_ssm_json(ssm_client, os.environ.get("ESCALATION_CONFIG_SSM_PARAM", ""))
    esc_secrets = _load_ssm_json(ssm_client, os.environ.get("ESCALATION_SECRETS_SSM_PARAM", ""))
    smtp_sent = False
    host = str(esc_cfg.get("smtp_host") or "").strip()
    init_ch = str(esc_cfg.get("initial_channel") or "").strip().lower()
    use_smtp = bool(host) and (init_ch == "smtp" if init_ch else str(esc_cfg.get("email_provider") or "smtp").strip().lower() != "sns")
    if use_smtp:
        username = str(esc_cfg.get("smtp_username") or "").strip()
        password = str(esc_secrets.get("smtp_password") or "").strip()
        raw_to = str(esc_cfg.get("smtp_to_emails") or "").strip() or os.environ.get("ALERT_EMAIL", "").strip()
        to_emails = [p.strip() for p in re.split(r"[,;\n]+", raw_to) if p.strip()]
        if host and username and password and to_emails:
            try:
                port = int(esc_cfg.get("smtp_port") or 465)
            except (TypeError, ValueError):
                port = 465
            from_email = str(esc_cfg.get("smtp_from_email") or "").strip() or username
            sender_fn = smtp_send or _default_smtp_send
            try:
                sender_fn(
                    host=host,
                    port=port,
                    username=username,
                    password=password,
                    from_email=from_email,
                    to_emails=to_emails,
                    subject=subject,
                    text_body=text_body,
                    html_body=html_body,
                )
                smtp_sent = True
                logger.info("SMTP rich HTML email sent subject_len=%d", len(subject))
            except Exception as exc:
                logger.warning("SMTP email failed error=%s; falling back to SNS", type(exc).__name__)
    if not smtp_sent and alert_topic_arn:
        sns_client.publish(TopicArn=alert_topic_arn, Subject=subject, Message=text_body)
    return smtp_sent


def handle_heartbeat_ping(
    device_id: str,
    provided_key: str,
    clients=None,
    http_request=None,
    now: int = None,
    smtp_send=None,
) -> dict:
    dynamodb_resource, sns_client, s3_client, ssm_client = _unpack_clients(clients)
    req_fn = http_request or _default_http_request

    table_name = os.environ.get("DEVICES_TABLE", "")
    bucket = os.environ.get("EVENTS_BUCKET", "").strip()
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
        UpdateExpression="SET last_heartbeat_at = :ts, offline_alert_sent = :false ADD weekly_heartbeats :one",
        ExpressionAttributeValues={":ts": ts, ":false": False, ":one": 1},
    )
    logger.info("Heartbeat recorded device_id=%s recovered=%s", device_id, was_offline_alerted)

    if was_offline_alerted:
        template = _load_template(s3_client, bucket, "alerts/recovery_alert.txt", DEFAULT_RECOVERY_TEMPLATE)
        message = template.format_map(
            _SafeFormatDict(room_name=room_name, device_id=device_id, disclaimer=DISCLAIMER)
        )
        html_tpl = _load_template(s3_client, bucket, "emails/recovery_alert.html", DEFAULT_RECOVERY_HTML_TEMPLATE)
        html_body = html_tpl.format_map(
            _SafeFormatDict(
                room_name=html.escape(room_name),
                device_id=html.escape(device_id),
                disclaimer=html.escape(DISCLAIMER),
            )
        )
        subject = f"Home Box Back Online: {room_name}"
        _deliver_email_with_fallback(ssm_client, sns_client, alert_topic_arn, subject, message, html_body, smtp_send=smtp_send)
        _notify_chat_channels(req_fn, "home_box_recovery", subject, message, ssm_client=ssm_client)

    return _json_response(
        200,
        {
            "status": "ok",
            "device_id": device_id,
            "last_heartbeat_at": ts,
            "recovered": was_offline_alerted,
        },
    )


def check_offline_devices(clients=None, http_request=None, now: int = None, smtp_send=None) -> dict:
    dynamodb_resource, sns_client, s3_client, ssm_client = _unpack_clients(clients)
    req_fn = http_request or _default_http_request

    table_name = os.environ.get("DEVICES_TABLE", "")
    bucket = os.environ.get("EVENTS_BUCKET", "").strip()
    alert_topic_arn = os.environ.get("ALERT_TOPIC_ARN", "")
    timeout_minutes = max(1, int(os.environ.get("HEARTBEAT_TIMEOUT_MINUTES", "60")))
    timeout_seconds = timeout_minutes * 60
    ts = int(time.time()) if now is None else int(now)

    table = dynamodb_resource.Table(table_name)
    items = _scan_all_devices(table)

    checked = 0
    alerted = []
    offline_template = None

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
            if offline_template is None:
                offline_template = _load_template(
                    s3_client,
                    bucket,
                    "alerts/offline_alert.txt",
                    DEFAULT_OFFLINE_TEMPLATE,
                )
            message = offline_template.format_map(
                _SafeFormatDict(
                    room_name=room_name,
                    device_id=device_id,
                    silent_minutes=silent_minutes,
                    timeout_minutes=timeout_minutes,
                    disclaimer=DISCLAIMER,
                )
            )
            subject = f"Home Box Offline: {room_name}"
            offline_html_tpl = _load_template(s3_client, bucket, "emails/offline_alert.html", DEFAULT_OFFLINE_HTML_TEMPLATE)
            html_body = offline_html_tpl.format_map(
                _SafeFormatDict(
                    room_name=html.escape(room_name),
                    device_id=html.escape(device_id),
                    silent_minutes=silent_minutes,
                    timeout_minutes=timeout_minutes,
                    disclaimer=html.escape(DISCLAIMER),
                )
            )
            _deliver_email_with_fallback(ssm_client, sns_client, alert_topic_arn, subject, message, html_body, smtp_send=smtp_send)
            _notify_chat_channels(req_fn, "home_box_offline", subject, message, ssm_client=ssm_client)
            table.update_item(
                Key={"device_id": device_id},
                UpdateExpression=(
                    "SET offline_alert_sent = :true, offline_alerted_at = :ts ADD weekly_offline_events :one"
                ),
                ExpressionAttributeValues={":true": True, ":ts": ts, ":one": 1},
            )
            alerted.append(device_id)
            logger.warning("Offline alert sent device_id=%s silent_minutes=%d", device_id, silent_minutes)

    return {"checked": checked, "alerted": alerted}


def send_weekly_digest(
    template_name: str = None,
    clients=None,
    http_request=None,
    http_get=None,
    now: int = None,
    smtp_send=None,
) -> dict:
    dynamodb_resource, sns_client, s3_client, ssm_client = _unpack_clients(clients)
    req_fn = http_request or _default_http_request
    get_fn = http_get or _default_http_get

    esc_cfg = _load_ssm_json(ssm_client, os.environ.get("ESCALATION_CONFIG_SSM_PARAM", ""))
    if template_name is not None:
        selected = str(template_name).strip()
    else:
        if "weekly_digest_template" in esc_cfg:
            selected = str(esc_cfg.get("weekly_digest_template") or "").strip()
        else:
            selected = os.environ.get("WEEKLY_DIGEST_TEMPLATE", "concise").strip()

    if not selected or selected.lower() in {"off", "none", "disabled"}:
        logger.info("Weekly digest disabled")
        return {"action": "weekly_digest_disabled"}

    if not TEMPLATE_NAME_RE.match(selected):
        logger.warning("Invalid weekly digest template name; falling back to concise")
        selected = "concise"

    table_name = os.environ.get("DEVICES_TABLE", "")
    bucket = os.environ.get("EVENTS_BUCKET", "").strip()
    alert_topic_arn = os.environ.get("ALERT_TOPIC_ARN", "")
    timeout_minutes = max(1, int(os.environ.get("HEARTBEAT_TIMEOUT_MINUTES", "60")))
    timeout_seconds = timeout_minutes * 60
    ts = int(time.time()) if now is None else int(now)

    table = dynamodb_resource.Table(table_name)
    items = _scan_all_devices(table)

    total_devices = len(items)
    online_devices = 0
    offline_devices = 0
    total_screened = 0
    total_false_positives = 0
    total_confirmed_falls = 0
    total_offline_events = 0
    device_lines = []
    device_rows_html = []

    for item in items:
        device_id = str(item.get("device_id", "unknown-device"))
        room_name = str(item.get("room_name", device_id))
        last_hb = item.get("last_heartbeat_at")
        screened = int(item.get("weekly_screened", 0) or 0)
        false_positives = int(item.get("weekly_false_positives", 0) or 0)
        confirmed = int(item.get("weekly_confirmed_falls", 0) or 0)
        offline_cnt = int(item.get("weekly_offline_events", 0) or 0)

        total_screened += screened
        total_false_positives += false_positives
        total_confirmed_falls += confirmed
        total_offline_events += offline_cnt

        if last_hb is None:
            status_label = "No heartbeat enabled"
            status_color = "#475569"
            online_devices += 1
        elif (ts - int(last_hb)) <= timeout_seconds and not item.get("offline_alert_sent", False):
            status_label = "Online"
            status_color = "#15803d"
            online_devices += 1
        else:
            status_label = "Offline"
            status_color = "#b91c1c"
            offline_devices += 1

        device_lines.append(
            f"- {room_name} ({device_id}): {status_label} | "
            f"screened {screened} / filtered {false_positives} / confirmed {confirmed} / offline {offline_cnt}"
        )
        device_rows_html.append(
            "<tr>"
            f"<td style='border-bottom:1px solid #e2e8f0;'><strong>{html.escape(room_name)}</strong> <span style='color:#64748b;'>({html.escape(device_id)})</span></td>"
            f"<td style='border-bottom:1px solid #e2e8f0;color:{status_color};font-weight:600;'>{html.escape(status_label)}</td>"
            f"<td style='border-bottom:1px solid #e2e8f0;'>{screened} / {false_positives} / {confirmed} / {offline_cnt}</td>"
            "</tr>"
        )

    if not device_lines:
        device_lines.append("- No devices recorded yet (devices appear automatically after uploading or sending a heartbeat)")
        device_rows_html.append(
            "<tr><td colspan='3' style='color:#64748b;'>No devices recorded yet (devices appear automatically after uploading or sending a heartbeat)</td></tr>"
        )

    end_dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    start_dt = datetime.fromtimestamp(ts - 7 * 86400, tz=timezone.utc)
    period_label = f"{start_dt.strftime('%Y-%m-%d')} ~ {end_dt.strftime('%Y-%m-%d')}"
    generated_at = end_dt.strftime("%Y-%m-%d %H:%M UTC")

    default_tpl = WEEKLY_DIGEST_TEMPLATES.get(selected, WEEKLY_DIGEST_TEMPLATES["concise"])
    tpl_text = _load_template(s3_client, bucket, f"weekly_digest/{selected}.txt", default_tpl)

    message = tpl_text.format_map(
        _SafeFormatDict(
            period_label=period_label,
            generated_at=generated_at,
            total_devices=total_devices,
            online_devices=online_devices,
            offline_devices=offline_devices,
            total_screened=total_screened,
            total_false_positives=total_false_positives,
            total_confirmed_falls=total_confirmed_falls,
            total_offline_events=total_offline_events,
            device_lines="\n".join(device_lines),
            disclaimer=DISCLAIMER,
        )
    )

    service_checks = _run_service_health_checks(ssm_client, get_fn, req_fn)
    has_service_alert = any(level in ("warn", "error") for level, _ in service_checks)
    service_health_html = ""
    if service_checks:
        health_block = "[Service Health & Billing Check]\n" + "\n".join(f"- {line}" for _, line in service_checks)
        if DISCLAIMER in message:
            message = message.replace(DISCLAIMER, f"{health_block}\n\n{DISCLAIMER}", 1)
        else:
            message = f"{message.rstrip()}\n\n{health_block}\n"
        check_rows = []
        for level, line in service_checks:
            if level == "ok":
                bg, fg, bdr = "#f0fdf4", "#166534", "#bbf7d0"
            elif level == "warn":
                bg, fg, bdr = "#fffbeb", "#92400e", "#fde68a"
            else:
                bg, fg, bdr = "#fef2f2", "#991b1b", "#fecaca"
            check_rows.append(
                f"<div style='padding:8px 12px;margin-bottom:6px;border-radius:6px;background:{bg};"
                f"border:1px solid {bdr};color:{fg};font-size:13px;'>{html.escape(line)}</div>"
            )
        service_health_html = (
            "<h3 style='margin:0 0 8px 0;font-size:15px;color:#0f172a;'>Service Health &amp; Billing Check</h3>"
            + "".join(check_rows)
        )

    admin_url = os.environ.get("ADMIN_AI_CONFIG_URL", "").strip() or str(esc_cfg.get("admin_ai_url", "")).strip()
    admin_link_html = ""
    if admin_url:
        settings_line = f"Manage settings & notification channels: {admin_url}"
        no_reply_marker = "This is an automated message — please do not reply to this email."
        if no_reply_marker in message:
            message = message.replace(no_reply_marker, f"{settings_line}\n\n{no_reply_marker}", 1)
        elif DISCLAIMER in message:
            message = message.replace(DISCLAIMER, f"{settings_line}\n\n{DISCLAIMER}", 1)
        else:
            message = f"{message.rstrip()}\n\n{settings_line}\n"
        admin_link_html = (
            "<p style='font-size:13px;color:#475569;margin:14px 0 0 0;'>"
            "Manage AI, alert channels &amp; weekly digest settings: "
            f"<a href='{html.escape(admin_url)}' style='color:#1d4ed8;font-weight:600;'>Open Settings Page</a>"
            "</p>"
        )

    digest_html_tpl = _load_template(
        s3_client,
        bucket,
        "emails/weekly_digest.html",
        DEFAULT_WEEKLY_DIGEST_HTML_TEMPLATE,
    )
    html_body = digest_html_tpl.format_map(
        _SafeFormatDict(
            header_bg="#b45309" if has_service_alert else "#0f766e",
            period_label=html.escape(period_label),
            generated_at=html.escape(generated_at),
            total_devices=total_devices,
            online_devices=online_devices,
            offline_devices=offline_devices,
            total_screened=total_screened,
            total_false_positives=total_false_positives,
            total_confirmed_falls=total_confirmed_falls,
            total_offline_events=total_offline_events,
            device_rows_html="".join(device_rows_html),
            service_health_html=service_health_html,
            admin_link_html=admin_link_html,
            disclaimer=html.escape(DISCLAIMER),
        )
    )

    subject = f"OpenFallGuard Weekly Health Digest ({period_label})"
    if has_service_alert:
        subject = f"[ACTION NEEDED] {subject}"
    smtp_sent = _deliver_email_with_fallback(
        ssm_client, sns_client, alert_topic_arn, subject, message, html_body, smtp_send=smtp_send
    )
    chat_result = _notify_chat_channels(req_fn, "weekly_digest", subject, message, ssm_client=ssm_client)

    # Reset weekly counters cleanly for the next 7-day window
    for item in items:
        device_id = item.get("device_id")
        if not device_id:
            continue
        table.update_item(
            Key={"device_id": device_id},
            UpdateExpression=(
                "SET weekly_screened = :zero, weekly_false_positives = :zero, "
                "weekly_confirmed_falls = :zero, weekly_offline_events = :zero, "
                "weekly_heartbeats = :zero, last_digest_at = :ts"
            ),
            ExpressionAttributeValues={":zero": 0, ":ts": ts},
        )

    logger.info(
        "Weekly digest sent template=%s devices=%d service_checks=%d service_alert=%s",
        selected,
        total_devices,
        len(service_checks),
        has_service_alert,
    )
    return {
        "action": "weekly_digest_sent",
        "template": selected,
        "devices": total_devices,
        "message": message,
        "smtp_sent": smtp_sent,
        "service_health": [{"level": lvl, "detail": txt} for lvl, txt in service_checks],
        "has_service_alert": has_service_alert,
        **chat_result,
    }


def lambda_handler(event, context):
    payload = event or {}
    if "http" in (payload.get("requestContext") or {}):
        device_id = (payload.get("pathParameters") or {}).get("device_id", "")
        provided_key = _extract_header(payload.get("headers") or {}, "x-heartbeat-key")
        return handle_heartbeat_ping(device_id, provided_key)

    if str(payload.get("mode", "")).strip().lower() == "weekly_digest":
        return send_weekly_digest()

    return check_offline_devices()
