import base64
import hashlib
import hmac
import html
import json
import logging
import os
import time
import urllib.parse

logger = logging.getLogger()
logger.setLevel(logging.INFO)

SUPPORTED_AI_PROVIDERS = {"openai", "bedrock"}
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


def _ssm_param_exists(ssm_client, name: str) -> bool:
    return bool(_read_ssm_param(ssm_client, name, with_decryption=True))


def _load_current_config(ssm_client, config_param: str) -> dict:
    raw = _read_ssm_param(ssm_client, config_param, with_decryption=False)
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return {
                    "primary": data.get("primary") or {},
                    "backup": data.get("backup") or {},
                }
        except Exception:
            pass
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


def _validate_slot(slot_label: str, provider: str, model_id: str, base_url: str, new_key: str, has_existing_key: bool) -> str:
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
        "<title>OpenFallGuard AI Configuration Login</title>"
        "<style>"
        "body{font-family:system-ui,sans-serif;max-width:440px;margin:48px auto;padding:0 16px;color:#0f172a;}"
        "input{width:100%;box-sizing:border-box;padding:12px;margin:8px 0 16px 0;border:1px solid #cbd5e1;border-radius:6px;font-size:15px;}"
        "button{width:100%;padding:12px;font-size:16px;font-weight:600;background:#1d4ed8;color:#fff;border:none;border-radius:8px;cursor:pointer;}"
        "</style></head><body>"
        "<h2>OpenFallGuard AI Provider Settings</h2>"
        "<p style='color:#475569;font-size:14px;'>Sign in once to manage your Primary and Backup AI endpoints and store API keys securely in AWS SSM Parameter Store.</p>"
        f"{err_html}"
        f"<form method='POST' action='{login_action}'>"
        "<label for='password'><strong>Admin Password</strong></label>"
        "<input id='password' name='password' type='password' required autocomplete='current-password'/>"
        "<button type='submit'>Sign In</button>"
        "</form>"
        f"{DISCLAIMER_HTML}"
        "</body></html>"
    )


def _render_config_page(
    base_path: str,
    cfg: dict,
    primary_key_set: bool,
    backup_key_set: bool,
    status_msg: str = "",
    error_msg: str = "",
) -> str:
    p = cfg.get("primary") or {}
    b = cfg.get("backup") or {}
    save_action = html.escape(base_path)
    logout_action = html.escape(f"{base_path}/logout")

    def _slot_section(prefix: str, title: str, data: dict, key_set: bool, optional: bool = False) -> str:
        default_prov = "none" if optional else "openai"
        prov = str(data.get("provider") or default_prov).strip().lower()
        model_val = html.escape(str(data.get("model_id", "")))
        url_val = html.escape(str(data.get("base_url", "")))
        key_badge = (
            "<span style='color:#166534;font-weight:600;'>Saved in SSM (leave blank to keep current key)</span>"
            if key_set
            else "<span style='color:#92400e;font-weight:600;'>Not set yet</span>"
        )
        none_sel = " selected" if optional and prov == "none" else ""
        openai_sel = " selected" if prov == "openai" else ""
        bedrock_sel = " selected" if prov == "bedrock" else ""
        none_opt = f"<option value='none'{none_sel}>Disabled (No Backup)</option>" if optional else ""
        req_attr = "" if optional else " required"
        return (
            "<fieldset style='border:1px solid #cbd5e1;border-radius:8px;padding:16px;margin-bottom:18px;'>"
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
            f"<label for='{prefix}_api_key'><strong>API Secret Key</strong> — {key_badge}</label>"
            f"<input id='{prefix}_api_key' name='{prefix}_api_key' type='password' value='' autocomplete='new-password'/>"
            "</fieldset>"
        )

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
        "<title>OpenFallGuard AI Provider Settings</title>"
        "<style>"
        "body{font-family:system-ui,sans-serif;max-width:640px;margin:28px auto;padding:0 16px;color:#0f172a;}"
        "label{display:block;margin-top:10px;font-size:14px;}"
        "input,select{width:100%;box-sizing:border-box;padding:10px;margin-top:4px;border:1px solid #cbd5e1;border-radius:6px;font-size:14px;background:#fff;}"
        ".btn-save{width:100%;padding:14px;font-size:16px;font-weight:700;background:#1d4ed8;color:#fff;border:none;border-radius:8px;cursor:pointer;}"
        ".btn-out{padding:8px 14px;font-size:13px;background:#f1f5f9;color:#334155;border:1px solid #cbd5e1;border-radius:6px;cursor:pointer;}"
        "</style></head><body>"
        "<div style='display:flex;justify-content:space-between;align-items:center;'>"
        "<h2 style='margin:0;'>AI Provider Settings</h2>"
        f"<form method='POST' action='{logout_action}' style='margin:0;'><button type='submit' class='btn-out'>Sign Out</button></form>"
        "</div>"
        "<p style='color:#475569;font-size:14px;line-height:1.5;'>"
        "Use any <strong>OpenAI-compatible</strong> vision API (or Amazon Bedrock) for Primary and optional Backup. "
        "When Backup is configured, verification automatically fails over to Backup if Primary returns HTTP 502 or any error. "
        "Keys are stored encrypted in AWS SSM Parameter Store (Standard SecureString, $0/month) and never displayed again."
        "</p>"
        f"{status_html}{err_html}"
        f"<form method='POST' action='{save_action}'>"
        f"{_slot_section('primary', 'Primary AI Provider', p, primary_key_set, optional=False)}"
        f"{_slot_section('backup', 'Backup AI Provider (Optional)', b, backup_key_set, optional=True)}"
        "<button type='submit' class='btn-save'>Save Configuration to AWS SSM</button>"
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

    config_param = os.environ.get("AI_CONFIG_SSM_PARAM", "/openfallguard/ai-config").strip()
    primary_key_param = os.environ.get("PRIMARY_AI_API_KEY_SSM_PARAM", "/openfallguard/primary-ai-api-key").strip()
    backup_key_param = os.environ.get("BACKUP_AI_API_KEY_SSM_PARAM", "/openfallguard/backup-ai-api-key").strip()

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
            logger.warning("Admin AI settings login rejected")
            return _html_response(403, _render_login_page(base_path, "Invalid admin password."))
        token = _sign_session(expected_password, ts + SESSION_TTL_SECONDS)
        cookie = (
            f"{SESSION_COOKIE_NAME}={token}; Path={base_path}; HttpOnly; Secure; SameSite=Lax; "
            f"Max-Age={SESSION_TTL_SECONDS}"
        )
        logger.info("Admin AI settings login succeeded")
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

    if method == "POST":
        form = _parse_form_body(payload)
        p_provider = form.get("primary_provider", "").strip().lower()
        p_model = form.get("primary_model_id", "").strip()
        p_url = form.get("primary_base_url", "").strip()
        p_key = form.get("primary_api_key", "").strip()

        b_provider = form.get("backup_provider", "none").strip().lower() or "none"
        b_model = form.get("backup_model_id", "").strip()
        b_url = form.get("backup_base_url", "").strip()
        b_key = form.get("backup_api_key", "").strip()

        draft_cfg = {
            "primary": {"provider": p_provider, "model_id": p_model, "base_url": p_url},
            "backup": {"provider": b_provider, "model_id": b_model, "base_url": b_url},
        }

        err = _validate_slot("Primary", p_provider, p_model, p_url, p_key, primary_key_set)
        if not err and b_provider != "none":
            err = _validate_slot("Backup", b_provider, b_model, b_url, b_key, backup_key_set)
        if err:
            return _html_response(
                400,
                _render_config_page(base_path, draft_cfg, primary_key_set, backup_key_set, error_msg=err),
            )

        # Save encrypted keys first (only when newly provided)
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

        # Save non-secret provider/model/base_url JSON config to SSM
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
            Name=config_param,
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
                draft_cfg,
                primary_key_set,
                backup_key_set,
                status_msg="Saved to AWS SSM Parameter Store. Changes take effect automatically within 60 seconds (no redeploy needed).",
            ),
        )

    current_cfg = _load_current_config(ssm, config_param)
    return _html_response(200, _render_config_page(base_path, current_cfg, primary_key_set, backup_key_set))


def lambda_handler(event, context):
    return handle_config_request(event)
