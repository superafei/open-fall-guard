import importlib.util
import io
import json
import os
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[2]


def _load_module(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


verify_app = _load_module("verify_app", "cloud/src/verify/app.py")
ack_app = _load_module("ack_app", "cloud/src/ack/app.py")
config_app = _load_module("config_app", "cloud/src/config/app.py")
escalate_app = _load_module("escalate_app", "cloud/src/escalate/app.py")
heartbeat_app = _load_module("heartbeat_app", "cloud/src/heartbeat/app.py")


class TestOpenFallGuardPipeline(unittest.TestCase):
    def setUp(self):
        self._env_backup = os.environ.copy()
        verify_app._SSM_KEY_CACHE.clear()
        verify_app._SSM_CONFIG_CACHE.clear()
        escalate_app._SSM_CACHE.clear()
        ack_app._SSM_CACHE.clear()
        heartbeat_app._SSM_CACHE.clear()
        os.environ["DEVICES_TABLE"] = "TestDevices"
        os.environ["EVENTS_TABLE"] = "TestEvents"
        os.environ["EVENTS_BUCKET"] = "my-bucket"
        os.environ["ALERT_TOPIC_ARN"] = "arn:aws:sns:ca-central-1:123456789012:TestAlerts"
        os.environ["ESCALATION_STATE_MACHINE_ARN"] = "arn:aws:states:ca-central-1:123456789012:stateMachine:TestEsc"
        os.environ["ESCALATION_WAIT_SECONDS"] = "120"
        os.environ["BACKUP_ESCALATION_WAIT_SECONDS"] = "120"
        os.environ["ACK_API_BASE_URL"] = "https://example.execute-api.ca-central-1.amazonaws.com/prod"
        os.environ["ADMIN_PASSWORD"] = "test-admin-pass"
        os.environ["AI_CONFIG_SSM_PARAM"] = ""
        os.environ["ESCALATION_CONFIG_SSM_PARAM"] = ""
        os.environ["ESCALATION_SECRETS_SSM_PARAM"] = ""
        os.environ["PRIMARY_AI_PROVIDER"] = "bedrock"
        os.environ["PRIMARY_AI_MODEL_ID"] = "amazon.nova-lite-v1:0"
        os.environ["PRIMARY_AI_BASE_URL"] = "https://api.openai.com/v1"
        os.environ["PRIMARY_AI_API_KEY_SSM_PARAM"] = "/openfallguard/primary-ai-api-key"
        os.environ["BACKUP_AI_PROVIDER"] = "openai"
        os.environ["BACKUP_AI_MODEL_ID"] = "gpt-5-mini"
        os.environ["BACKUP_AI_BASE_URL"] = "https://api.openai.com/v1"
        os.environ["BACKUP_AI_API_KEY_SSM_PARAM"] = "/openfallguard/backup-ai-api-key"
        os.environ["MIN_CONFIDENCE"] = "0.75"
        os.environ["VOICE_PROVIDER"] = "aws"
        os.environ["EMERGENCY_PHONE_NUMBER"] = "+19025550199"
        os.environ["BACKUP_EMERGENCY_PHONE_NUMBER"] = ""
        os.environ["VOICE_ORIGINATION_NUMBER"] = "+19025550100"
        os.environ["TWILIO_ACCOUNT_SID"] = ""
        os.environ["TWILIO_AUTH_TOKEN"] = ""
        os.environ["TWILIO_FROM_NUMBER"] = ""
        os.environ["PUSHOVER_APP_TOKEN"] = ""
        os.environ["PUSHOVER_USER_KEY"] = ""
        os.environ["PUSHOVER_BACKUP_USER_KEY"] = ""
        os.environ["HEARTBEAT_API_KEY"] = "hb-secret-key"
        os.environ["HEARTBEAT_TIMEOUT_MINUTES"] = "60"
        os.environ["TELEGRAM_BOT_TOKEN"] = ""
        os.environ["TELEGRAM_CHAT_ID"] = ""
        os.environ["WEBHOOK_URL"] = ""
        os.environ["WEEKLY_DIGEST_TEMPLATE"] = "concise"
        os.environ["MAX_REFERENCE_IMAGES"] = "4"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env_backup)

    def test_confirmed_fall_starts_step_functions_and_sns(self):
        s3 = MagicMock()
        s3.get_object.return_value = {"Body": io.BytesIO(b"jpeg")}

        ddb = MagicMock()
        devices_tbl = MagicMock()
        devices_tbl.get_item.return_value = {"Item": {"device_id": "lr-1", "room_name": "Living Room"}}
        events_tbl = MagicMock()
        ddb.Table.side_effect = lambda name: devices_tbl if name == "TestDevices" else events_tbl

        bedrock = MagicMock()
        bedrock.converse.return_value = {
            "output": {"message": {"content": [{"text": json.dumps({"is_fall": True, "confidence": 0.94, "reason": "On floor"})}]}}
        }
        sns = MagicMock()
        sfn = MagicMock()

        res = verify_app.process_s3_event("my-bucket", "events/lr-1/1700.jpg", clients=(s3, ddb, bedrock, sns, sfn))

        self.assertEqual(res["action"], "alert_sent_and_escalation_started")
        self.assertEqual(res["frames_analyzed"], 1)
        events_tbl.put_item.assert_called_once()
        sns.publish.assert_called_once()
        sfn.start_execution.assert_called_once()
        sfn_payload = json.loads(sfn.start_execution.call_args.kwargs["input"])
        self.assertEqual(sfn_payload["wait_seconds"], 120)
        self.assertEqual(sfn_payload["backup_wait_seconds"], 120)
        s3.delete_object.assert_not_called()

    def test_false_positive_deletes_s3_and_skips_escalation(self):
        s3 = MagicMock()
        s3.get_object.return_value = {"Body": io.BytesIO(b"jpeg")}
        ddb = MagicMock()
        ddb.Table.return_value.get_item.return_value = {}
        bedrock = MagicMock()
        bedrock.converse.return_value = {
            "output": {"message": {"content": [{"text": json.dumps({"is_fall": False, "confidence": 0.9, "reason": "On sofa"})}]}}
        }
        sns = MagicMock()
        sfn = MagicMock()

        res = verify_app.process_s3_event("my-bucket", "events/lr-1/1701.jpg", clients=(s3, ddb, bedrock, sns, sfn))

        self.assertEqual(res["action"], "deleted_false_positive")
        s3.delete_object.assert_called_once_with(Bucket="my-bucket", Key="events/lr-1/1701.jpg")
        sns.publish.assert_not_called()
        sfn.start_execution.assert_not_called()

    def test_multiframe_burst_confirmed_fall_sends_all_frames_and_saves_keys(self):
        frames = {
            "events/lr-1/1700_1.jpeg": {"Body": io.BytesIO(b"frame1")},
            "events/lr-1/1700_2.jpeg": {"Body": io.BytesIO(b"frame2")},
            "events/lr-1/1700_3.jpg": {
                "Body": io.BytesIO(b"frame3"),
                "Metadata": {
                    "burst-keys": "events/lr-1/1700_1.jpeg,events/lr-1/1700_2.jpeg",
                    "burst-interval-seconds": "1.5",
                },
            },
        }
        s3 = MagicMock()
        s3.get_object.side_effect = lambda Bucket, Key: frames[Key]

        ddb = MagicMock()
        devices_tbl = MagicMock()
        devices_tbl.get_item.return_value = {"Item": {"device_id": "lr-1", "room_name": "Living Room"}}
        events_tbl = MagicMock()
        ddb.Table.side_effect = lambda name: devices_tbl if name == "TestDevices" else events_tbl

        bedrock = MagicMock()
        bedrock.converse.return_value = {
            "output": {"message": {"content": [{"text": json.dumps({"is_fall": True, "confidence": 0.91, "reason": "Slowly slumped onto floor"})}]}}
        }
        sns = MagicMock()
        sfn = MagicMock()

        res = verify_app.process_s3_event("my-bucket", "events/lr-1/1700_3.jpg", clients=(s3, ddb, bedrock, sns, sfn))

        self.assertEqual(res["action"], "alert_sent_and_escalation_started")
        self.assertEqual(res["frames_analyzed"], 3)

        # Verify Bedrock received all 3 images in chronological order
        content = bedrock.converse.call_args.kwargs["messages"][0]["content"]
        image_bytes = [block["image"]["source"]["bytes"] for block in content if "image" in block]
        self.assertEqual(image_bytes, [b"frame1", b"frame2", b"frame3"])

        # Verify DynamoDB stores all frame keys
        stored_item = events_tbl.put_item.call_args.kwargs["Item"]
        self.assertEqual(
            stored_item["s3_keys"],
            ["events/lr-1/1700_1.jpeg", "events/lr-1/1700_2.jpeg", "events/lr-1/1700_3.jpg"],
        )

    def test_multiframe_burst_false_positive_deletes_all_frames_and_rejects_bad_keys(self):
        frames = {
            "events/lr-1/1702_1.jpeg": {"Body": io.BytesIO(b"frame1")},
            "events/lr-1/1702_2.jpg": {
                "Body": io.BytesIO(b"frame2"),
                "Metadata": {
                    # Include an invalid cross-device key and reference key that must be ignored
                    "burst-keys": "events/lr-1/1702_1.jpeg,references/normal.jpg,events/other/x.jpeg",
                },
            },
        }
        s3 = MagicMock()
        s3.get_object.side_effect = lambda Bucket, Key: frames[Key]
        ddb = MagicMock()
        ddb.Table.return_value.get_item.return_value = {}
        bedrock = MagicMock()
        bedrock.converse.return_value = {
            "output": {"message": {"content": [{"text": json.dumps({"is_fall": False, "confidence": 0.85, "reason": "Bending to tie shoe"})}]}}
        }
        sns = MagicMock()
        sfn = MagicMock()

        res = verify_app.process_s3_event("my-bucket", "events/lr-1/1702_2.jpg", clients=(s3, ddb, bedrock, sns, sfn))

        self.assertEqual(res["action"], "deleted_false_positive")
        self.assertEqual(res["frames_deleted"], 2)
        deleted_keys = [call.kwargs["Key"] for call in s3.delete_object.call_args_list]
        self.assertEqual(deleted_keys, ["events/lr-1/1702_1.jpeg", "events/lr-1/1702_2.jpg"])

    def test_ack_get_does_not_cancel_call_but_post_does(self):
        ddb = MagicMock()
        tbl = MagicMock()
        tbl.get_item.return_value = {
            "Item": {
                "event_id": "evt123",
                "room_name": "Living Room",
                "s3_key": "events/lr-1/1700_3.jpg",
                "s3_keys": ["events/lr-1/1700_1.jpeg", "events/lr-1/1700_2.jpeg", "events/lr-1/1700_3.jpg"],
                "ack_token": "secret-tok",
                "status": "PENDING",
                "reason": "On floor",
            }
        }
        ddb.Table.return_value = tbl
        s3 = MagicMock()
        s3.generate_presigned_url.side_effect = lambda op, Params, ExpiresIn: f"https://s3.example.com/{Params['Key']}"

        # 1. GET (e.g., email security bot or user viewing page) must NOT update DynamoDB
        get_resp = ack_app.handle_ack_request("GET", "evt123", "secret-tok", clients=(ddb, s3))
        self.assertEqual(get_resp["statusCode"], 200)
        self.assertIn("Frame 1 / 3", get_resp["body"])
        self.assertIn("Frame 3 / 3", get_resp["body"])
        self.assertIn("911", get_resp["body"])
        tbl.update_item.assert_not_called()

        # 2. Invalid token must be rejected
        bad_resp = ack_app.handle_ack_request("POST", "evt123", "wrong-tok", clients=(ddb, s3))
        self.assertEqual(bad_resp["statusCode"], 403)
        tbl.update_item.assert_not_called()

        # 3. Valid POST (human clicked cancel button) MUST mark ACKED
        post_resp = ack_app.handle_ack_request("POST", "evt123", "secret-tok", clients=(ddb, s3))
        self.assertEqual(post_resp["statusCode"], 200)
        tbl.update_item.assert_called_once()

    def test_ack_post_cancels_backup_when_primary_already_escalated(self):
        ddb = MagicMock()
        tbl = MagicMock()
        tbl.get_item.return_value = {
            "Item": {
                "event_id": "evt_primary",
                "room_name": "Kitchen",
                "s3_key": "events/k1/1700.jpg",
                "ack_token": "tok-1",
                "status": "ESCALATED_PRIMARY",
                "reason": "On floor",
            }
        }
        ddb.Table.return_value = tbl
        s3 = MagicMock()
        s3.generate_presigned_url.return_value = "https://s3.example.com/img"

        get_resp = ack_app.handle_ack_request("GET", "evt_primary", "tok-1", clients=(ddb, s3))
        self.assertIn("form method='POST'", get_resp["body"])
        tbl.update_item.assert_not_called()

        post_resp = ack_app.handle_ack_request("POST", "evt_primary", "tok-1", clients=(ddb, s3))
        self.assertEqual(post_resp["statusCode"], 200)
        tbl.update_item.assert_called_once()

    def test_escalate_skips_call_when_acked_and_calls_when_pending(self):
        ddb = MagicMock()
        tbl = MagicMock()
        ddb.Table.return_value = tbl
        voice = MagicMock()
        sns = MagicMock()

        # Case A: Already ACKED -> no phone call
        tbl.get_item.return_value = {"Item": {"event_id": "evt1", "status": "ACKED", "room_name": "Bedroom"}}
        res_acked = escalate_app.check_and_escalate("evt1", clients=(ddb, voice, sns))
        self.assertEqual(res_acked["action"], "cancelled_by_ack")
        self.assertFalse(res_acked["should_continue_to_backup"])
        voice.send_voice_message.assert_not_called()

        # Case B: Still PENDING -> places outbound voice call (no backup configured)
        tbl.get_item.return_value = {
            "Item": {"event_id": "evt2", "status": "PENDING", "room_name": "Bedroom", "reason": "Person on floor"}
        }
        res_pending = escalate_app.check_and_escalate("evt2", clients=(ddb, voice, sns))
        self.assertEqual(res_pending["action"], "voice_call_placed")
        self.assertFalse(res_pending["should_continue_to_backup"])
        voice.send_voice_message.assert_called_once()

    def test_two_stage_backup_contact_escalation_and_cancel(self):
        os.environ["BACKUP_EMERGENCY_PHONE_NUMBER"] = "+19025550299"
        ddb = MagicMock()
        tbl = MagicMock()
        ddb.Table.return_value = tbl
        voice = MagicMock()
        sns = MagicMock()

        # Stage 1: Primary escalation signals Step Functions to continue to backup wait
        tbl.get_item.return_value = {
            "Item": {"event_id": "evt3", "status": "PENDING", "room_name": "Hallway", "reason": "Fell near stairs"}
        }
        res_primary = escalate_app.check_and_escalate("evt3", stage="primary", clients=(ddb, voice, sns))
        self.assertEqual(res_primary["action"], "voice_call_placed")
        self.assertTrue(res_primary["should_continue_to_backup"])
        self.assertEqual(
            tbl.update_item.call_args.kwargs["ExpressionAttributeValues"][":esc"],
            "ESCALATED_PRIMARY",
        )
        self.assertEqual(voice.send_voice_message.call_args.kwargs["DestinationPhoneNumber"], "+19025550199")

        # Stage 2A: Still unacknowledged -> calls backup contact
        tbl.get_item.return_value = {
            "Item": {"event_id": "evt3", "status": "ESCALATED_PRIMARY", "room_name": "Hallway", "reason": "Fell near stairs"}
        }
        res_backup = escalate_app.check_and_escalate("evt3", stage="backup", clients=(ddb, voice, sns))
        self.assertEqual(res_backup["action"], "backup_voice_call_placed")
        self.assertFalse(res_backup["should_continue_to_backup"])
        self.assertEqual(voice.send_voice_message.call_args.kwargs["DestinationPhoneNumber"], "+19025550299")

        # Stage 2B: Acknowledged between stage 1 and stage 2 -> cancels backup call
        voice.reset_mock()
        tbl.get_item.return_value = {"Item": {"event_id": "evt3", "status": "ACKED", "room_name": "Hallway"}}
        res_cancelled = escalate_app.check_and_escalate("evt3", stage="backup", clients=(ddb, voice, sns))
        self.assertEqual(res_cancelled["action"], "cancelled_by_ack")
        voice.send_voice_message.assert_not_called()

    def test_twilio_voice_driver_primary_and_backup(self):
        os.environ["VOICE_PROVIDER"] = "twilio"
        os.environ["TWILIO_ACCOUNT_SID"] = "AC12345"
        os.environ["TWILIO_AUTH_TOKEN"] = "auth-secret"
        os.environ["TWILIO_FROM_NUMBER"] = "+19025550101"
        os.environ["BACKUP_EMERGENCY_PHONE_NUMBER"] = "+19025550299"

        ddb = MagicMock()
        tbl = MagicMock()
        ddb.Table.return_value = tbl
        voice = MagicMock()
        sns = MagicMock()
        http_post = MagicMock(return_value=(201, '{"sid": "CA123"}'))

        tbl.get_item.return_value = {
            "Item": {"event_id": "evt4", "status": "PENDING", "room_name": "Bath & Hall", "reason": "Slip <detected>"}
        }
        res = escalate_app.check_and_escalate("evt4", stage="primary", clients=(ddb, voice, sns), http_post=http_post)
        self.assertEqual(res["action"], "twilio_voice_call_placed")
        self.assertTrue(res["should_continue_to_backup"])
        voice.send_voice_message.assert_not_called()

        called_url, form_data = http_post.call_args.args
        self.assertIn("/Accounts/AC12345/Calls.json", called_url)
        self.assertEqual(form_data["To"], "+19025550199")
        self.assertEqual(form_data["From"], "+19025550101")
        self.assertIn("Bath &amp; Hall", form_data["Twiml"])
        self.assertIn("Slip &lt;detected&gt;", form_data["Twiml"])
        self.assertNotIn('voice="alice"', form_data["Twiml"])
        self.assertIn("Basic ", http_post.call_args.kwargs["headers"]["Authorization"])

    def test_twilio_trial_account_400_silently_falls_back_to_url(self):
        import urllib.error

        os.environ["VOICE_PROVIDER"] = "twilio"
        os.environ["TWILIO_ACCOUNT_SID"] = "AC12345"
        os.environ["TWILIO_AUTH_TOKEN"] = "auth-secret"
        os.environ["TWILIO_FROM_NUMBER"] = "+19025550101"

        ddb = MagicMock()
        tbl = MagicMock()
        ddb.Table.return_value = tbl
        voice = MagicMock()
        sns = MagicMock()
        tbl.get_item.return_value = {
            "Item": {"event_id": "evt4_trial", "status": "PENDING", "room_name": "Living Room", "reason": "On floor"}
        }

        calls = []

        def trial_http_post(url, form_data, headers=None):
            calls.append(dict(form_data))
            if "Twiml" in form_data:
                err_body = json.dumps(
                    {
                        "code": 0,
                        "message": "Invalid or disallowed parameters provided - trial accounts have limited parameter access",
                        "status": 400,
                    }
                ).encode("utf-8")
                raise urllib.error.HTTPError(url, 400, "Bad Request", hdrs=None, fp=io.BytesIO(err_body))
            return 201, '{"sid": "CA_TRIAL_OK"}'

        res = escalate_app.check_and_escalate("evt4_trial", stage="primary", clients=(ddb, voice, sns), http_post=trial_http_post)
        self.assertEqual(res["action"], "twilio_voice_call_placed")
        self.assertEqual(len(calls), 2)
        self.assertIn("Twiml", calls[0])
        self.assertEqual(calls[1].get("Url"), escalate_app.TWILIO_TRIAL_FALLBACK_URL)
        sns.publish.assert_not_called()

        # Non-trial 400 (e.g. unverified phone) should NOT retry with Url and must scrub phones in safe error log
        non_trial_err = urllib.error.HTTPError(
            "https://api.twilio.com",
            400,
            "Bad Request",
            hdrs=None,
            fp=io.BytesIO(json.dumps({"code": 21219, "message": "The number +17825551234 is unverified."}).encode("utf-8")),
        )
        safe_desc = escalate_app._describe_error_safely(non_trial_err)
        self.assertIn("code=21219", safe_desc)
        self.assertNotIn("17825551234", safe_desc)
        self.assertIn("[PHONE]", safe_desc)

    def test_pushover_emergency_standalone_and_combined(self):
        os.environ["EMERGENCY_PHONE_NUMBER"] = ""
        os.environ["VOICE_ORIGINATION_NUMBER"] = ""
        os.environ["PUSHOVER_APP_TOKEN"] = "app-tok"
        os.environ["PUSHOVER_USER_KEY"] = "user-key-1"
        os.environ["PUSHOVER_BACKUP_USER_KEY"] = "user-key-2"

        ddb = MagicMock()
        tbl = MagicMock()
        ddb.Table.return_value = tbl
        voice = MagicMock()
        sns = MagicMock()
        http_post = MagicMock(return_value=(200, '{"status": 1}'))

        tbl.get_item.return_value = {
            "Item": {
                "event_id": "evt5",
                "status": "PENDING",
                "room_name": "Living Room",
                "reason": "Person motionless on floor",
                "ack_token": "tok-xyz",
            }
        }
        res_primary = escalate_app.check_and_escalate("evt5", stage="primary", clients=(ddb, voice, sns), http_post=http_post)
        self.assertEqual(res_primary["action"], "pushover_emergency_sent")
        self.assertTrue(res_primary["should_continue_to_backup"])
        sns.publish.assert_not_called()

        url, payload = http_post.call_args.args
        self.assertEqual(url, escalate_app.PUSHOVER_API_URL)
        self.assertEqual(payload["priority"], "2")
        self.assertEqual(payload["user"], "user-key-1")
        self.assertIn("/events/evt5?token=tok-xyz", payload["url"])

        # Backup stage sends to backup Pushover user
        tbl.get_item.return_value = {
            "Item": {
                "event_id": "evt5",
                "status": "ESCALATED_PRIMARY",
                "room_name": "Living Room",
                "reason": "Person motionless on floor",
                "ack_token": "tok-xyz",
            }
        }
        res_backup = escalate_app.check_and_escalate("evt5", stage="backup", clients=(ddb, voice, sns), http_post=http_post)
        self.assertEqual(res_backup["action"], "backup_pushover_emergency_sent")
        self.assertEqual(http_post.call_args.args[1]["user"], "user-key-2")

    def test_channel_failure_falls_back_cleanly(self):
        os.environ["PUSHOVER_APP_TOKEN"] = "app-tok"
        os.environ["PUSHOVER_USER_KEY"] = "user-key-1"

        ddb = MagicMock()
        tbl = MagicMock()
        ddb.Table.return_value = tbl
        voice = MagicMock()
        voice.send_voice_message.side_effect = RuntimeError("Voice outage")
        sns = MagicMock()
        http_post = MagicMock(return_value=(200, '{"status": 1}'))

        tbl.get_item.return_value = {
            "Item": {"event_id": "evt6", "status": "PENDING", "room_name": "Bedroom", "reason": "On floor"}
        }
        res = escalate_app.check_and_escalate("evt6", clients=(ddb, voice, sns), http_post=http_post)
        self.assertEqual(res["action"], "pushover_emergency_sent")
        self.assertEqual(res["channels"], ["pushover_emergency"])

        # If Pushover also fails, SNS fallback must fire
        http_post.side_effect = RuntimeError("Pushover outage")
        res_fb = escalate_app.check_and_escalate("evt6", clients=(ddb, voice, sns), http_post=http_post)
        self.assertEqual(res_fb["action"], "escalated_via_sns_fallback")
        sns.publish.assert_called_once()

    def test_heartbeat_ping_auth_record_and_recovery(self):
        ddb = MagicMock()
        tbl = MagicMock()
        ddb.Table.return_value = tbl
        sns = MagicMock()

        # Disabled when key unset
        os.environ["HEARTBEAT_API_KEY"] = ""
        resp_disabled = heartbeat_app.handle_heartbeat_ping("lr-1", "any", clients=(ddb, sns), now=1000)
        self.assertEqual(resp_disabled["statusCode"], 503)

        # Wrong key rejected
        os.environ["HEARTBEAT_API_KEY"] = "hb-secret-key"
        resp_bad = heartbeat_app.handle_heartbeat_ping("lr-1", "wrong-key", clients=(ddb, sns), now=1000)
        self.assertEqual(resp_bad["statusCode"], 403)
        tbl.update_item.assert_not_called()

        # Valid normal ping records timestamp without recovery SNS
        tbl.get_item.return_value = {"Item": {"device_id": "lr-1", "room_name": "Living Room", "offline_alert_sent": False}}
        resp_ok = heartbeat_app.handle_heartbeat_ping("lr-1", "hb-secret-key", clients=(ddb, sns), now=1000)
        self.assertEqual(resp_ok["statusCode"], 200)
        tbl.update_item.assert_called_once()
        sns.publish.assert_not_called()

        # Recovery ping after offline alert publishes recovery notice
        tbl.get_item.return_value = {"Item": {"device_id": "lr-1", "room_name": "Living Room", "offline_alert_sent": True}}
        resp_rec = heartbeat_app.handle_heartbeat_ping("lr-1", "hb-secret-key", clients=(ddb, sns), now=5000)
        self.assertEqual(resp_rec["statusCode"], 200)
        sns.publish.assert_called_once()
        self.assertIn("Back Online", sns.publish.call_args.kwargs["Subject"])

    def test_heartbeat_offline_check_alerts_only_silent_devices_once(self):
        ddb = MagicMock()
        tbl = MagicMock()
        ddb.Table.return_value = tbl
        sns = MagicMock()

        now = 10_000
        tbl.scan.return_value = {
            "Items": [
                # Silent 90 min -> should alert
                {"device_id": "lr-1", "room_name": "Living Room", "last_heartbeat_at": now - 5400, "offline_alert_sent": False},
                # Silent 90 min but already alerted -> skip
                {"device_id": "br-1", "room_name": "Bedroom", "last_heartbeat_at": now - 5400, "offline_alert_sent": True},
                # Healthy (10 min ago) -> skip
                {"device_id": "kit-1", "room_name": "Kitchen", "last_heartbeat_at": now - 600, "offline_alert_sent": False},
                # Never enrolled in heartbeat -> skip
                {"device_id": "den-1", "room_name": "Den"},
            ]
        }

        res = heartbeat_app.check_offline_devices(clients=(ddb, sns), now=now)
        self.assertEqual(res["checked"], 3)
        self.assertEqual(res["alerted"], ["lr-1"])
        sns.publish.assert_called_once()
        self.assertIn("Home Box Offline: Living Room", sns.publish.call_args.kwargs["Subject"])
        tbl.update_item.assert_called_once()

    def test_lambda_handler_routing(self):
        from unittest.mock import patch

        with patch.object(heartbeat_app, "handle_heartbeat_ping", return_value={"statusCode": 200}) as mock_ping:
            res = heartbeat_app.lambda_handler(
                {
                    "requestContext": {"http": {"method": "POST"}},
                    "pathParameters": {"device_id": "lr-1"},
                    "headers": {"X-Heartbeat-Key": "hb-secret-key"},
                },
                None,
            )
            self.assertEqual(res["statusCode"], 200)
            mock_ping.assert_called_once_with("lr-1", "hb-secret-key")

        with patch.object(heartbeat_app, "check_offline_devices", return_value={"checked": 1, "alerted": []}) as mock_chk:
            res = heartbeat_app.lambda_handler({"source": "aws.events"}, None)
            self.assertEqual(res["checked"], 1)
            mock_chk.assert_called_once()

        with patch.object(escalate_app, "check_and_escalate", return_value={"action": "backup_voice_call_placed"}) as mock_esc:
            res = escalate_app.lambda_handler({"event_id": "evt9", "stage": "backup"}, None)
            self.assertEqual(res["action"], "backup_voice_call_placed")
            mock_esc.assert_called_once_with("evt9", stage="backup")

        with patch.object(heartbeat_app, "send_weekly_digest", return_value={"action": "weekly_digest_sent"}) as mock_wk:
            res = heartbeat_app.lambda_handler({"mode": "weekly_digest"}, None)
            self.assertEqual(res["action"], "weekly_digest_sent")
            mock_wk.assert_called_once()

    def test_verify_auto_loads_reference_images_and_sends_telegram_and_webhook(self):
        os.environ["TELEGRAM_BOT_TOKEN"] = "123456:TESTTOKEN"
        os.environ["TELEGRAM_CHAT_ID"] = "-100999888"
        os.environ["WEBHOOK_URL"] = "https://hooks.example.com/fall"

        s3_objects = {
            "events/lr-1/1700_1.jpeg": {"Body": io.BytesIO(b"evt1")},
            "events/lr-1/1700_2.jpg": {
                "Body": io.BytesIO(b"evt2"),
                "Metadata": {"burst-keys": "events/lr-1/1700_1.jpeg", "burst-interval-seconds": "1.5"},
            },
            "artifacts/reference_images/false-positives/lr-1/100_fp1.jpg": {"Body": io.BytesIO(b"fp_img")},
            "artifacts/reference_images/lr-1/sofa.png": {"Body": io.BytesIO(b"room_img")},
            "artifacts/reference_images/shared/pet.jpg": {"Body": io.BytesIO(b"shared_img")},
            "artifacts/templates/prompts/verify_system.txt": {
                "Body": io.BytesIO(b"CUSTOM SYSTEM PROMPT FOR FALL VERIFICATION")
            },
            "artifacts/templates/alerts/fall_alert.txt": {
                "Body": io.BytesIO(b"CUSTOM ALERT {room_name}: {reason} -> {ack_url}")
            },
        }
        s3_listings = {
            "artifacts/reference_images/false-positives/lr-1/": {
                "Contents": [
                    {"Key": "artifacts/reference_images/false-positives/lr-1/100_fp1.jpg", "LastModified": "2026-11-28"},
                ]
            },
            "artifacts/reference_images/lr-1/": {
                "Contents": [
                    {"Key": "artifacts/reference_images/lr-1/README.md"},
                    {"Key": "artifacts/reference_images/lr-1/sofa.png"},
                ]
            },
            "artifacts/reference_images/shared/": {
                "Contents": [
                    {"Key": "artifacts/reference_images/shared/pet.jpg"},
                ]
            },
        }
        s3 = MagicMock()
        s3.get_object.side_effect = lambda Bucket, Key: s3_objects[Key]
        s3.list_objects_v2.side_effect = lambda Bucket, Prefix: s3_listings.get(Prefix, {"Contents": []})

        ddb = MagicMock()
        devices_tbl = MagicMock()
        devices_tbl.get_item.return_value = {"Item": {"device_id": "lr-1", "room_name": "Living Room"}}
        events_tbl = MagicMock()
        ddb.Table.side_effect = lambda name: devices_tbl if name == "TestDevices" else events_tbl

        bedrock = MagicMock()
        bedrock.converse.return_value = {
            "output": {"message": {"content": [{"text": json.dumps({"is_fall": True, "confidence": 0.93, "reason": "On floor"})}]}}
        }
        sns = MagicMock()
        sfn = MagicMock()
        http_calls = []

        def fake_http(url, body, content_type):
            http_calls.append((url, body, content_type))
            return 200, '{"ok": true}'

        res = verify_app.process_s3_event(
            "my-bucket",
            "events/lr-1/1700_2.jpg",
            clients=(s3, ddb, bedrock, sns, sfn),
            http_request=fake_http,
        )

        self.assertTrue(res["telegram_sent"])
        self.assertTrue(res["webhook_sent"])
        # Weekly stats updated on DevicesTable
        devices_tbl.update_item.assert_called_once()

        # Verify Bedrock received 3 reference images (FP + room + shared) + 2 event frames
        content = bedrock.converse.call_args.kwargs["messages"][0]["content"]
        img_blocks = [b["image"] for b in content if "image" in b]
        self.assertEqual(len(img_blocks), 5)
        self.assertEqual([b["source"]["bytes"] for b in img_blocks], [b"fp_img", b"room_img", b"shared_img", b"evt1", b"evt2"])
        self.assertEqual(img_blocks[1]["format"], "png")
        text_joined = "\n".join(b["text"] for b in content if "text" in b)
        self.assertIn("USER-CONFIRMED FALSE POSITIVE", text_joined)

        # Custom S3 system prompt override passed to AI provider
        self.assertEqual(
            bedrock.converse.call_args.kwargs["system"],
            [{"text": "CUSTOM SYSTEM PROMPT FOR FALL VERIFICATION"}],
        )

        # Custom S3 alert template used in SNS
        self.assertTrue(sns.publish.call_args.kwargs["Message"].startswith("CUSTOM ALERT Living Room: On floor"))

        # Telegram sendMediaGroup + sendMessage + Webhook POST
        urls = [c[0] for c in http_calls]
        self.assertTrue(any("/sendMediaGroup" in u for u in urls))
        self.assertTrue(any("/sendMessage" in u for u in urls))
        self.assertIn("https://hooks.example.com/fall", urls)

    def test_ack_page_two_options_and_false_positive_archives_reference_image(self):
        os.environ["TELEGRAM_BOT_TOKEN"] = "123456:TESTTOKEN"
        os.environ["TELEGRAM_CHAT_ID"] = "-100999888"
        os.environ["WEBHOOK_URL"] = "https://hooks.example.com/ack"

        ddb = MagicMock()
        tbl = MagicMock()
        tbl.get_item.return_value = {
            "Item": {
                "event_id": "evt_fp",
                "device_id": "living-room-01",
                "room_name": "客厅",
                "s3_key": "events/living-room-01/1700_3.jpg",
                "ack_token": "tok-fp",
                "status": "PENDING",
                "reason": "Possible fall near sofa",
            }
        }
        ddb.Table.return_value = tbl

        s3 = MagicMock()
        s3.generate_presigned_url.return_value = "https://s3.example.com/img"
        s3.get_object.return_value = {"Body": io.BytesIO(b"fp-snapshot-bytes")}

        http_calls = []

        def fake_http(url, body, content_type):
            http_calls.append((url, json.loads(body.decode("utf-8"))))
            return 200, '{"ok": true}'

        # 1. GET page shows both Confirm and False Positive options + consent hint in English
        get_resp = ack_app.handle_ack_request("GET", "evt_fp", "tok-fp", clients=(ddb, s3), http_request=fake_http)
        self.assertEqual(get_resp["statusCode"], 200)
        self.assertIn("value='confirm'", get_resp["body"])
        self.assertIn("value='false_positive'", get_resp["body"])
        self.assertIn("confirmed false-positive images will be used to better improve your model", get_resp["body"])
        s3.put_object.assert_not_called()
        self.assertEqual(len(http_calls), 0)

        # 2. POST action=false_positive marks ACKED, saves image under artifacts/reference_images/false-positives/, notifies group
        post_resp = ack_app.handle_ack_request(
            "POST",
            "evt_fp",
            "tok-fp",
            action="false_positive",
            clients=(ddb, s3),
            http_request=fake_http,
        )
        self.assertEqual(post_resp["statusCode"], 200)
        self.assertIn("Marked as False Positive", post_resp["body"])
        s3.put_object.assert_called_once()
        saved_key = s3.put_object.call_args.kwargs["Key"]
        self.assertTrue(saved_key.startswith("artifacts/reference_images/false-positives/living-room-01/"))
        self.assertTrue(saved_key.endswith("_evt_fp.jpg"))
        self.assertEqual(s3.put_object.call_args.kwargs["Body"], b"fp-snapshot-bytes")

        # DynamoDB updated with resolution & saved_reference_key
        expr_vals = tbl.update_item.call_args.kwargs["ExpressionAttributeValues"]
        self.assertEqual(expr_vals[":res"], "FALSE_POSITIVE")
        self.assertEqual(expr_vals[":ref_key"], saved_key)

        # Family group Telegram + Webhook closure notices sent
        self.assertEqual(len(http_calls), 2)
        self.assertIn("Marked as False Positive", http_calls[0][1]["text"])
        self.assertEqual(http_calls[1][1]["event_type"], "ack_false_positive")

        # Base64 form body parsing in lambda_handler
        import base64
        encoded = base64.b64encode(b"action=false_positive").decode("ascii")
        self.assertEqual(
            ack_app._parse_action_from_event({"body": encoded, "isBase64Encoded": True}),
            "false_positive",
        )

    def test_weekly_digest_templates_custom_override_and_counter_reset(self):
        os.environ["TELEGRAM_BOT_TOKEN"] = "123456:TESTTOKEN"
        os.environ["TELEGRAM_CHAT_ID"] = "-100999888"
        os.environ["WEBHOOK_URL"] = "https://hooks.example.com/digest"

        now = 1_760_000_000
        ddb = MagicMock()
        tbl = MagicMock()
        tbl.scan.return_value = {
            "Items": [
                {
                    "device_id": "lr-1",
                    "room_name": "客厅",
                    "last_heartbeat_at": now - 300,
                    "offline_alert_sent": False,
                    "weekly_screened": 12,
                    "weekly_false_positives": 11,
                    "weekly_confirmed_falls": 1,
                    "weekly_offline_events": 0,
                },
                {
                    "device_id": "br-1",
                    "room_name": "卧室",
                    "last_heartbeat_at": now - 7200,
                    "offline_alert_sent": True,
                    "weekly_screened": 3,
                    "weekly_false_positives": 3,
                    "weekly_confirmed_falls": 0,
                    "weekly_offline_events": 1,
                },
            ]
        }
        ddb.Table.return_value = tbl
        sns = MagicMock()
        s3 = MagicMock()
        s3.get_object.side_effect = KeyError("no custom override")
        http_calls = []

        def fake_http(url, body, content_type):
            http_calls.append((url, json.loads(body.decode("utf-8"))))
            return 200, '{"ok": true}'

        # Built-in warm_family template
        res_warm = heartbeat_app.send_weekly_digest(
            template_name="warm_family",
            clients=(ddb, sns, s3),
            http_request=fake_http,
            now=now,
        )
        self.assertEqual(res_warm["action"], "weekly_digest_sent")
        self.assertEqual(res_warm["template"], "warm_family")
        self.assertIn("Hello family", res_warm["message"])
        self.assertIn("screened 15 potential moment(s)", res_warm["message"])
        self.assertIn("filtered out 14 everyday false positive(s)", res_warm["message"])
        self.assertTrue(res_warm["telegram_sent"])
        self.assertTrue(res_warm["webhook_sent"])
        sns.publish.assert_called_once()
        # Counters reset for both devices
        self.assertEqual(tbl.update_item.call_count, 2)

        # Custom S3 template override
        s3.get_object.side_effect = None
        s3.get_object.return_value = {
            "Body": io.BytesIO(b"CUSTOM WEEKLY: online={online_devices}/{total_devices}, filtered={total_false_positives}")
        }
        res_custom = heartbeat_app.send_weekly_digest(
            template_name="my_family_style",
            clients=(ddb, sns, s3),
            http_request=fake_http,
            now=now,
        )
        self.assertEqual(res_custom["message"], "CUSTOM WEEKLY: online=1/2, filtered=14")

        # Disabled when set to "off"
        sns.reset_mock()
        res_off = heartbeat_app.send_weekly_digest(template_name="off", clients=(ddb, sns, s3), http_request=fake_http, now=now)
        self.assertEqual(res_off["action"], "weekly_digest_disabled")
        sns.publish.assert_not_called()

    def test_artifact_templates_stay_in_sync_with_builtin_defaults(self):
        pairs = [
            ("artifacts/templates/prompts/verify_system.txt", verify_app.SYSTEM_PROMPT),
            ("artifacts/templates/alerts/fall_alert.txt", verify_app.DEFAULT_FALL_ALERT_TEMPLATE),
            ("artifacts/templates/alerts/escalation_voice.txt", escalate_app.DEFAULT_VOICE_TEMPLATE),
            ("artifacts/templates/alerts/escalation_fallback.txt", escalate_app.DEFAULT_FALLBACK_TEMPLATE),
            ("artifacts/templates/alerts/offline_alert.txt", heartbeat_app.DEFAULT_OFFLINE_TEMPLATE),
            ("artifacts/templates/alerts/recovery_alert.txt", heartbeat_app.DEFAULT_RECOVERY_TEMPLATE),
            ("artifacts/templates/weekly_digest/concise.txt", heartbeat_app.WEEKLY_DIGEST_TEMPLATES["concise"]),
            ("artifacts/templates/weekly_digest/warm_family.txt", heartbeat_app.WEEKLY_DIGEST_TEMPLATES["warm_family"]),
            ("artifacts/templates/weekly_digest/detailed_metrics.txt", heartbeat_app.WEEKLY_DIGEST_TEMPLATES["detailed_metrics"]),
            ("artifacts/templates/emails/fall_alert.html", verify_app.DEFAULT_FALL_ALERT_HTML_TEMPLATE),
            ("artifacts/templates/emails/weekly_digest.html", heartbeat_app.DEFAULT_WEEKLY_DIGEST_HTML_TEMPLATE),
            ("artifacts/templates/emails/offline_alert.html", heartbeat_app.DEFAULT_OFFLINE_HTML_TEMPLATE),
            ("artifacts/templates/emails/recovery_alert.html", heartbeat_app.DEFAULT_RECOVERY_HTML_TEMPLATE),
            ("artifacts/templates/emails/escalation_fallback.html", escalate_app.DEFAULT_FALLBACK_HTML_TEMPLATE),
        ]
        for rel_path, builtin_text in pairs:
            file_text = (ROOT / rel_path).read_text(encoding="utf-8").strip()
            self.assertEqual(file_text, builtin_text.strip(), f"Template mismatch for {rel_path}")

    def test_openai_compatible_primary_uses_ssm_securestring_and_caches_key(self):
        os.environ["PRIMARY_AI_PROVIDER"] = "openai"
        os.environ["PRIMARY_AI_MODEL_ID"] = "gemini-2.5-flash"
        os.environ["PRIMARY_AI_BASE_URL"] = "https://generativelanguage.googleapis.com/v1beta/openai"
        os.environ["BACKUP_AI_PROVIDER"] = "openai"
        os.environ["BACKUP_AI_MODEL_ID"] = "gpt-5-mini"

        s3 = MagicMock()
        s3.get_object.return_value = {"Body": io.BytesIO(b"jpeg-bytes")}
        s3.list_objects_v2.return_value = {"Contents": []}
        ddb = MagicMock()
        ddb.Table.return_value.get_item.return_value = {"Item": {"device_id": "lr-1", "room_name": "Living Room"}}
        bedrock = MagicMock()
        sns = MagicMock()
        sfn = MagicMock()
        ssm = MagicMock()
        ssm.get_parameter.return_value = {"Parameter": {"Value": "AIza-secret-primary-key"}}

        captured = []

        def fake_http(url, body, content_type, headers=None):
            captured.append((url, json.loads(body.decode("utf-8")), headers or {}))
            return 200, json.dumps(
                {"choices": [{"message": {"content": json.dumps({"is_fall": True, "confidence": 0.92, "reason": "Fall detected"})}}]}
            )

        res1 = verify_app.process_s3_event(
            "my-bucket",
            "events/lr-1/1700.jpg",
            clients=(s3, ddb, bedrock, sns, sfn, ssm),
            http_request=fake_http,
        )
        # Second invocation verifies SSM key is cached in warm Lambda container
        s3.get_object.return_value = {"Body": io.BytesIO(b"jpeg-bytes")}
        res2 = verify_app.process_s3_event(
            "my-bucket",
            "events/lr-1/1701.jpg",
            clients=(s3, ddb, bedrock, sns, sfn, ssm),
            http_request=fake_http,
        )

        self.assertEqual(res1["ai_slot"], "primary")
        self.assertEqual(res1["ai_provider"], "openai")
        self.assertEqual(res1["ai_model"], "gemini-2.5-flash")
        self.assertFalse(res1["failover_used"])
        self.assertEqual(res2["ai_slot"], "primary")
        bedrock.converse.assert_not_called()
        ssm.get_parameter.assert_called_once_with(Name="/openfallguard/primary-ai-api-key", WithDecryption=True)

        url, payload, headers = captured[0]
        self.assertEqual(url, "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer AIza-secret-primary-key")
        self.assertEqual(payload["model"], "gemini-2.5-flash")
        img_parts = [p for p in payload["messages"][1]["content"] if p["type"] == "image_url"]
        self.assertEqual(len(img_parts), 1)
        self.assertTrue(img_parts[0]["image_url"]["url"].startswith("data:image/jpeg;base64,"))

    def test_primary_502_failover_to_backup_openai_model(self):
        import urllib.error

        os.environ["PRIMARY_AI_PROVIDER"] = "openai"
        os.environ["PRIMARY_AI_MODEL_ID"] = "gemini-2.5-flash"
        os.environ["PRIMARY_AI_BASE_URL"] = "https://primary.example.com/v1"
        os.environ["BACKUP_AI_PROVIDER"] = "openai"
        os.environ["BACKUP_AI_MODEL_ID"] = "gpt-5-mini"
        os.environ["BACKUP_AI_BASE_URL"] = "https://openrouter.ai/api/v1"

        s3 = MagicMock()
        s3.get_object.return_value = {"Body": io.BytesIO(b"jpeg-bytes")}
        s3.list_objects_v2.return_value = {"Contents": []}
        ddb = MagicMock()
        ddb.Table.return_value.get_item.return_value = {}
        bedrock = MagicMock()
        sns = MagicMock()
        sfn = MagicMock()
        ssm = MagicMock()
        ssm.get_parameter.side_effect = lambda Name, WithDecryption: {
            "Parameter": {"Value": "primary-key" if "primary" in Name else "backup-key"}
        }

        def fake_http(url, body, content_type, headers=None):
            if "primary.example.com" in url:
                raise urllib.error.HTTPError(url, 502, "Bad Gateway", hdrs=None, fp=None)
            return 200, json.dumps(
                {"choices": [{"message": {"content": json.dumps({"is_fall": True, "confidence": 0.88, "reason": "Backup confirmed fall"})}}]}
            )

        res = verify_app.process_s3_event(
            "my-bucket",
            "events/lr-1/1700.jpg",
            clients=(s3, ddb, bedrock, sns, sfn, ssm),
            http_request=fake_http,
        )
        self.assertEqual(res["action"], "alert_sent_and_escalation_started")
        self.assertEqual(res["ai_slot"], "backup")
        self.assertEqual(res["ai_model"], "gpt-5-mini")
        self.assertTrue(res["failover_used"])
        self.assertEqual(res["primary_error"], "HTTPError(502)")
        sns.publish.assert_called_once()
        sfn.start_execution.assert_called_once()

    def test_bedrock_allowlisting_error_fails_over_to_openai_backup(self):
        os.environ["PRIMARY_AI_PROVIDER"] = "bedrock"
        os.environ["PRIMARY_AI_MODEL_ID"] = "amazon.nova-lite-v1:0"
        os.environ["BACKUP_AI_PROVIDER"] = "openai"
        os.environ["BACKUP_AI_MODEL_ID"] = "gpt-5-mini"

        s3 = MagicMock()
        s3.get_object.return_value = {"Body": io.BytesIO(b"jpeg")}
        s3.list_objects_v2.return_value = {"Contents": []}
        ddb = MagicMock()
        ddb.Table.return_value.get_item.return_value = {}
        bedrock = MagicMock()
        bedrock.converse.side_effect = RuntimeError("ValidationException: bedrock-allowlisting")
        sns = MagicMock()
        sfn = MagicMock()
        ssm = MagicMock()
        ssm.get_parameter.return_value = {"Parameter": {"Value": "sk-backup-key"}}

        def fake_http(url, body, content_type, headers=None):
            return 200, json.dumps(
                {"choices": [{"message": {"content": json.dumps({"is_fall": False, "confidence": 0.91, "reason": "Resting on sofa"})}}]}
            )

        res = verify_app.process_s3_event(
            "my-bucket",
            "events/lr-1/1705.jpg",
            clients=(s3, ddb, bedrock, sns, sfn, ssm),
            http_request=fake_http,
        )
        self.assertEqual(res["action"], "deleted_false_positive")
        self.assertEqual(res["ai_slot"], "backup")
        self.assertEqual(res["ai_provider"], "openai")
        self.assertTrue(res["failover_used"])
        s3.delete_object.assert_called_once_with(Bucket="my-bucket", Key="events/lr-1/1705.jpg")

    def test_openai_timeout_fails_over_to_bedrock_with_reasoning_content(self):
        os.environ["PRIMARY_AI_PROVIDER"] = "openai"
        os.environ["PRIMARY_AI_MODEL_ID"] = "gpt-5-mini"
        os.environ["BACKUP_AI_PROVIDER"] = "bedrock"
        os.environ["BACKUP_AI_MODEL_ID"] = "global.amazon.nova-2-lite-v1:0"

        s3 = MagicMock()
        s3.get_object.return_value = {"Body": io.BytesIO(b"jpeg")}
        s3.list_objects_v2.return_value = {"Contents": []}
        ddb = MagicMock()
        ddb.Table.return_value.get_item.return_value = {}
        bedrock = MagicMock()
        bedrock.converse.return_value = {
            "output": {
                "message": {
                    "content": [
                        {"reasoningContent": {"reasoningText": {"text": "Checking posture..."}}},
                        {"text": json.dumps({"is_fall": True, "confidence": 0.95, "reason": "Person collapsed on floor"})},
                    ]
                }
            }
        }
        sns = MagicMock()
        sfn = MagicMock()
        ssm = MagicMock()
        ssm.get_parameter.return_value = {"Parameter": {"Value": "sk-primary-key"}}

        def failing_http(url, body, content_type, headers=None):
            raise TimeoutError("upstream timeout")

        res = verify_app.process_s3_event(
            "my-bucket",
            "events/lr-1/1706.jpg",
            clients=(s3, ddb, bedrock, sns, sfn, ssm),
            http_request=failing_http,
        )
        self.assertEqual(res["ai_slot"], "backup")
        self.assertEqual(res["ai_provider"], "bedrock")
        self.assertEqual(res["ai_model"], "global.amazon.nova-2-lite-v1:0")
        self.assertTrue(res["failover_used"])
        self.assertEqual(res["action"], "alert_sent_and_escalation_started")

    def test_optional_backup_provider_and_double_failure_raises(self):
        # Backup is optional: leaving BACKUP_AI_PROVIDER blank or "none" returns backup_cfg=None
        os.environ["BACKUP_AI_PROVIDER"] = "none"
        os.environ["BACKUP_AI_MODEL_ID"] = ""
        p_cfg, b_cfg = verify_app._load_ai_provider_configs()
        self.assertEqual(p_cfg["provider"], "bedrock")
        self.assertIsNone(b_cfg)

        # Primary failing with no backup raises a clear RuntimeError without leaking keys
        os.environ["PRIMARY_AI_PROVIDER"] = "openai"
        os.environ["PRIMARY_AI_MODEL_ID"] = "gpt-5-mini"
        os.environ["PRIMARY_AI_BASE_URL"] = "https://primary.example.com/v1"
        os.environ["BACKUP_AI_PROVIDER"] = "none"
        os.environ["BACKUP_AI_MODEL_ID"] = ""

        s3 = MagicMock()
        s3.get_object.return_value = {"Body": io.BytesIO(b"jpeg")}
        s3.list_objects_v2.return_value = {"Contents": []}
        ddb = MagicMock()
        ddb.Table.return_value.get_item.return_value = {}
        bedrock = MagicMock()
        sns = MagicMock()
        sfn = MagicMock()
        ssm = MagicMock()
        ssm.get_parameter.return_value = {"Parameter": {"Value": "super-secret-api-key-never-log"}}

        def failing_http(url, body, content_type, headers=None):
            return 502, "Bad Gateway"

        with self.assertRaises(RuntimeError) as ctx_no_backup:
            verify_app.process_s3_event(
                "my-bucket",
                "events/lr-1/1707.jpg",
                clients=(s3, ddb, bedrock, sns, sfn, ssm),
                http_request=failing_http,
            )
        self.assertIn("no backup", str(ctx_no_backup.exception))
        self.assertNotIn("super-secret-api-key-never-log", str(ctx_no_backup.exception))

        # When backup IS configured and both fail, raises RuntimeError mentioning both without leaking keys
        os.environ["BACKUP_AI_PROVIDER"] = "bedrock"
        os.environ["BACKUP_AI_MODEL_ID"] = "amazon.nova-lite-v1:0"
        bedrock.converse.side_effect = RuntimeError("Bedrock down")
        s3.get_object.return_value = {"Body": io.BytesIO(b"jpeg")}

        with self.assertRaises(RuntimeError) as ctx:
            verify_app.process_s3_event(
                "my-bucket",
                "events/lr-1/1708.jpg",
                clients=(s3, ddb, bedrock, sns, sfn, ssm),
                http_request=failing_http,
            )
        self.assertIn("Both primary", str(ctx.exception))
        self.assertNotIn("super-secret-api-key-never-log", str(ctx.exception))

    def test_config_ui_login_and_save_to_ssm_without_hardcoded_defaults(self):
        import urllib.parse

        os.environ["AI_CONFIG_SSM_PARAM"] = "/openfallguard/ai-config"
        os.environ["PRIMARY_AI_MODEL_ID"] = ""
        os.environ["PRIMARY_AI_BASE_URL"] = ""
        os.environ["BACKUP_AI_MODEL_ID"] = ""
        os.environ["BACKUP_AI_BASE_URL"] = ""

        # 1. Disabled when ADMIN_PASSWORD is blank
        os.environ["ADMIN_PASSWORD"] = ""
        resp_disabled = config_app.handle_config_request(
            {"rawPath": "/prod/admin/ai", "requestContext": {"http": {"method": "GET"}}}
        )
        self.assertEqual(resp_disabled["statusCode"], 503)

        # 2. Unauthenticated GET renders login form
        os.environ["ADMIN_PASSWORD"] = "family-secret-pass"
        resp_login_page = config_app.handle_config_request(
            {"rawPath": "/prod/admin/ai", "requestContext": {"http": {"method": "GET"}}}
        )
        self.assertEqual(resp_login_page["statusCode"], 200)
        self.assertIn("action='/prod/admin/ai/login'", resp_login_page["body"])

        # 3. Wrong password rejected
        resp_bad = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai/login",
                "requestContext": {"http": {"method": "POST"}},
                "body": "password=wrong",
            },
            now=1000,
        )
        self.assertEqual(resp_bad["statusCode"], 403)

        # 4. Valid password sets signed HttpOnly cookie & redirects
        resp_ok_login = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai/login",
                "requestContext": {"http": {"method": "POST"}},
                "body": "password=family-secret-pass",
            },
            now=1000,
        )
        self.assertEqual(resp_ok_login["statusCode"], 303)
        self.assertEqual(resp_ok_login["headers"]["Location"], "/prod/admin/ai")
        set_cookie = resp_ok_login["cookies"][0]
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("Secure", set_cookie)
        cookie_pair = set_cookie.split(";", 1)[0]

        # 5. Authenticated GET shows blank user-entered inputs (no pre-filled URL or model suggestions)
        ssm_store = {}
        ssm = MagicMock()

        def fake_get(Name, WithDecryption=False):
            if Name not in ssm_store:
                raise KeyError(Name)
            return {"Parameter": {"Value": ssm_store[Name]["Value"]}}

        def fake_put(Name, Value, Type="String", Overwrite=True):
            ssm_store[Name] = {"Value": Value, "Type": Type}

        ssm.get_parameter.side_effect = fake_get
        ssm.put_parameter.side_effect = fake_put

        resp_form = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "GET"}},
                "cookies": [cookie_pair],
            },
            ssm_client=ssm,
            now=1010,
        )
        self.assertEqual(resp_form["statusCode"], 200)
        self.assertIn("OpenAI-compatible", resp_form["body"])
        self.assertNotIn("gpt-4o", resp_form["body"])
        self.assertNotIn("gpt-5-mini", resp_form["body"])
        self.assertNotIn("api.openai.com", resp_form["body"])

        # 6. Enabling backup with missing fields is rejected with 400
        bad_form = urllib.parse.urlencode(
            {
                "primary_provider": "openai",
                "primary_base_url": "https://my-provider.example.com/v1",
                "primary_model_id": "my-vision-v1",
                "primary_api_key": "secret-1",
                "backup_provider": "openai",
                "backup_base_url": "",
                "backup_model_id": "",
                "backup_api_key": "",
            }
        )
        resp_invalid = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "POST"}},
                "cookies": [cookie_pair],
                "body": bad_form,
            },
            ssm_client=ssm,
            now=1020,
        )
        self.assertEqual(resp_invalid["statusCode"], 400)
        self.assertEqual(ssm_store, {})

        # 6b. Saving Primary-only (backup_provider=none) succeeds cleanly!
        primary_only_form = urllib.parse.urlencode(
            {
                "primary_provider": "openai",
                "primary_base_url": "https://custom-a.example.com/v1",
                "primary_model_id": "custom-vision-a",
                "primary_api_key": "sk-secret-primary-only",
                "backup_provider": "none",
                "backup_base_url": "",
                "backup_model_id": "",
                "backup_api_key": "",
            }
        )
        resp_primary_only = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "POST"}},
                "cookies": [cookie_pair],
                "body": primary_only_form,
            },
            ssm_client=ssm,
            now=1025,
        )
        self.assertEqual(resp_primary_only["statusCode"], 200)
        p_only_cfg, b_only_cfg = verify_app._load_ai_provider_configs(ssm_client=ssm)
        self.assertEqual(p_only_cfg["model_id"], "custom-vision-a")
        self.assertIsNone(b_only_cfg)
        verify_app._SSM_CONFIG_CACHE.clear()
        verify_app._SSM_KEY_CACHE.clear()

        # 7. Valid save writes SecureString keys + String JSON config (never echoing keys in HTML or JSON)
        valid_form = urllib.parse.urlencode(
            {
                "primary_provider": "openai",
                "primary_base_url": "https://custom-a.example.com/v1",
                "primary_model_id": "custom-vision-a",
                "primary_api_key": "sk-secret-primary-xyz",
                "backup_provider": "openai",
                "backup_base_url": "https://custom-b.example.com/v1",
                "backup_model_id": "custom-vision-b",
                "backup_api_key": "sk-secret-backup-abc",
            }
        )
        resp_saved = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "POST"}},
                "cookies": [cookie_pair],
                "body": valid_form,
            },
            ssm_client=ssm,
            now=1030,
        )
        self.assertEqual(resp_saved["statusCode"], 200)
        self.assertNotIn("sk-secret-primary-xyz", resp_saved["body"])
        self.assertNotIn("sk-secret-backup-abc", resp_saved["body"])
        self.assertEqual(ssm_store["/openfallguard/primary-ai-api-key"]["Type"], "SecureString")
        self.assertEqual(ssm_store["/openfallguard/backup-ai-api-key"]["Type"], "SecureString")
        self.assertEqual(ssm_store["/openfallguard/ai-config"]["Type"], "String")
        self.assertNotIn("sk-secret-primary-xyz", ssm_store["/openfallguard/ai-config"]["Value"])

        # 8. VerifyFunction dynamically loads the saved SSM config & key (even with blank env vars!)
        res_primary_cfg, res_backup_cfg = verify_app._load_ai_provider_configs(ssm_client=ssm)
        self.assertEqual(res_primary_cfg["base_url"], "https://custom-a.example.com/v1")
        self.assertEqual(res_primary_cfg["model_id"], "custom-vision-a")
        self.assertEqual(res_backup_cfg["base_url"], "https://custom-b.example.com/v1")
        self.assertEqual(res_backup_cfg["model_id"], "custom-vision-b")

        # 9. Key cache expires after TTL so updated keys take effect live without redeploying
        os.environ["SSM_CACHE_TTL_SECONDS"] = "60"
        k1 = verify_app._get_ssm_api_key(ssm, "/openfallguard/primary-ai-api-key", now=2000.0)
        self.assertEqual(k1, "sk-secret-primary-xyz")
        ssm_store["/openfallguard/primary-ai-api-key"]["Value"] = "sk-rotated-new-key"
        # Within 60s returns cached
        self.assertEqual(verify_app._get_ssm_api_key(ssm, "/openfallguard/primary-ai-api-key", now=2030.0), "sk-secret-primary-xyz")
        # After 60s fetches updated key
        self.assertEqual(verify_app._get_ssm_api_key(ssm, "/openfallguard/primary-ai-api-key", now=2065.0), "sk-rotated-new-key")

    def test_parse_json_response_handles_prose_and_multiple_braces(self):
        messy = 'Here is my assessment {note}: {"is_fall": true, "confidence": 0.87, "reason": "Person on floor"} Hope this helps.'
        verdict = verify_app._parse_json_response(messy)
        self.assertTrue(verdict["is_fall"])
        self.assertAlmostEqual(verdict["confidence"], 0.87)
        self.assertEqual(verdict["reason"], "Person on floor")

        with self.assertRaises(json.JSONDecodeError):
            verify_app._parse_json_response('{"is_fall": true, "reason": "truncated mid-sentence')

    def test_config_ui_saves_escalation_and_notification_settings_to_ssm(self):
        import urllib.parse

        os.environ["ADMIN_PASSWORD"] = "family-secret-pass"
        os.environ["AI_CONFIG_SSM_PARAM"] = "/openfallguard/ai-config"
        os.environ["ESCALATION_CONFIG_SSM_PARAM"] = "/openfallguard/escalation-config"
        os.environ["ESCALATION_SECRETS_SSM_PARAM"] = "/openfallguard/escalation-secrets"
        os.environ["PRIMARY_AI_MODEL_ID"] = ""
        os.environ["PRIMARY_AI_BASE_URL"] = ""
        os.environ["BACKUP_AI_MODEL_ID"] = ""
        os.environ["BACKUP_AI_BASE_URL"] = ""

        resp_login = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai/login",
                "requestContext": {"http": {"method": "POST"}},
                "body": "password=family-secret-pass",
            },
            now=1000,
        )
        cookie_pair = resp_login["cookies"][0].split(";", 1)[0]

        ssm_store = {}
        ssm = MagicMock()

        def fake_get(Name, WithDecryption=False):
            if Name not in ssm_store:
                raise KeyError(Name)
            return {"Parameter": {"Value": ssm_store[Name]["Value"]}}

        def fake_put(Name, Value, Type="String", Overwrite=True):
            ssm_store[Name] = {"Value": Value, "Type": Type}

        ssm.get_parameter.side_effect = fake_get
        ssm.put_parameter.side_effect = fake_put

        # 1. Bad phone format rejected
        bad_phone_body = urllib.parse.urlencode(
            {
                "form_section": "escalation",
                "escalation_wait_seconds": "120",
                "backup_escalation_wait_seconds": "120",
                "voice_provider": "twilio",
                "emergency_phone_number": "902-555-1234",
                "twilio_from_number": "+19025550100",
                "twilio_account_sid": "AC123",
                "twilio_auth_token": "tok-secret",
            }
        )
        resp_bad = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "POST"}},
                "cookies": [cookie_pair],
                "body": bad_phone_body,
            },
            ssm_client=ssm,
            now=1010,
        )
        self.assertEqual(resp_bad["statusCode"], 400)
        self.assertIn("E.164", resp_bad["body"])
        self.assertEqual(ssm_store, {})

        # 2. Out-of-range wait timer rejected
        bad_wait_body = urllib.parse.urlencode(
            {
                "form_section": "escalation",
                "escalation_wait_seconds": "5",
                "backup_escalation_wait_seconds": "120",
                "voice_provider": "none",
            }
        )
        resp_bad_wait = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "POST"}},
                "cookies": [cookie_pair],
                "body": bad_wait_body,
            },
            ssm_client=ssm,
            now=1015,
        )
        self.assertEqual(resp_bad_wait["statusCode"], 400)
        self.assertIn("between 10 and 3600", resp_bad_wait["body"])

        # 2b. Invalid Twilio Account SID (spaces / wrong prefix) rejected with clear guidance
        bad_sid_body = urllib.parse.urlencode(
            {
                "form_section": "escalation",
                "escalation_wait_seconds": "60",
                "backup_escalation_wait_seconds": "120",
                "voice_provider": "twilio",
                "emergency_phone_number": "+14165550199",
                "twilio_from_number": "+19025550100",
                "twilio_account_sid": "Twilio Account (trial)",
                "twilio_auth_token": "tok1234567890abcdef1234567890abcd",
            }
        )
        resp_bad_sid = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "POST"}},
                "cookies": [cookie_pair],
                "body": bad_sid_body,
            },
            ssm_client=ssm,
            now=1018,
        )
        self.assertEqual(resp_bad_sid["statusCode"], 400)
        self.assertIn("AC", resp_bad_sid["body"])

        # 3. Valid Twilio + Pushover + Telegram + Webhook save writes SecureStrings and never echoes secrets
        valid_esc_body = urllib.parse.urlencode(
            {
                "form_section": "escalation",
                "escalation_wait_seconds": "45",
                "backup_escalation_wait_seconds": "90",
                "voice_provider": "twilio",
                "emergency_phone_number": "+14165550199",
                "backup_emergency_phone_number": "+16045550188",
                "twilio_from_number": "+19025550100",
                "twilio_account_sid": "ACtestaccountsid000001",
                "twilio_auth_token": "TWILIO_SECRET_TOKEN_XYZ",
                "pushover_app_token": "PO_APP_SECRET",
                "pushover_user_key": "PO_USER_SECRET",
                "pushover_backup_user_key": "PO_BACKUP_SECRET",
                "telegram_bot_token": "TG_BOT_SECRET_123",
                "telegram_chat_id": "-100999888",
                "webhook_url": "https://hooks.example.com/secret-hook",
                "weekly_digest_template": "warm_family",
            }
        )
        resp_ok = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "POST"}},
                "cookies": [cookie_pair],
                "body": valid_esc_body,
            },
            ssm_client=ssm,
            now=1020,
        )
        self.assertEqual(resp_ok["statusCode"], 200)
        self.assertEqual(ssm_store["/openfallguard/escalation-config"]["Type"], "SecureString")
        self.assertEqual(ssm_store["/openfallguard/escalation-secrets"]["Type"], "SecureString")
        for secret_val in (
            "ACtestaccountsid000001",
            "TWILIO_SECRET_TOKEN_XYZ",
            "PO_APP_SECRET",
            "PO_USER_SECRET",
            "TG_BOT_SECRET_123",
            "https://hooks.example.com/secret-hook",
        ):
            self.assertNotIn(secret_val, resp_ok["body"])

        # 4. Saving again with blank secret inputs preserves existing secrets in SSM
        update_timer_body = urllib.parse.urlencode(
            {
                "form_section": "escalation",
                "escalation_wait_seconds": "60",
                "backup_escalation_wait_seconds": "120",
                "voice_provider": "twilio",
                "emergency_phone_number": "+14165550199",
                "backup_emergency_phone_number": "+16045550188",
                "twilio_from_number": "+19025550100",
                "twilio_account_sid": "",
                "twilio_auth_token": "",
                "telegram_chat_id": "-100999888",
                "weekly_digest_template": "warm_family",
            }
        )
        resp_ok2 = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "POST"}},
                "cookies": [cookie_pair],
                "body": update_timer_body,
            },
            ssm_client=ssm,
            now=1030,
        )
        self.assertEqual(resp_ok2["statusCode"], 200)
        saved_cfg = json.loads(ssm_store["/openfallguard/escalation-config"]["Value"])
        saved_secrets = json.loads(ssm_store["/openfallguard/escalation-secrets"]["Value"])
        self.assertEqual(saved_cfg["escalation_wait_seconds"], 60)
        self.assertEqual(saved_secrets["twilio_account_sid"], "ACtestaccountsid000001")
        self.assertEqual(saved_secrets["twilio_auth_token"], "TWILIO_SECRET_TOKEN_XYZ")
        self.assertEqual(saved_secrets["telegram_bot_token"], "TG_BOT_SECRET_123")

    def test_lambdas_dynamically_load_escalation_and_notifications_from_ssm(self):
        # Clear env vars so values MUST come from SSM Parameter Store
        os.environ["ESCALATION_CONFIG_SSM_PARAM"] = "/openfallguard/escalation-config"
        os.environ["ESCALATION_SECRETS_SSM_PARAM"] = "/openfallguard/escalation-secrets"
        os.environ["ESCALATION_WAIT_SECONDS"] = "120"
        os.environ["BACKUP_ESCALATION_WAIT_SECONDS"] = "120"
        os.environ["VOICE_PROVIDER"] = "none"
        os.environ["EMERGENCY_PHONE_NUMBER"] = ""
        os.environ["BACKUP_EMERGENCY_PHONE_NUMBER"] = ""
        os.environ["VOICE_ORIGINATION_NUMBER"] = ""
        os.environ["TWILIO_ACCOUNT_SID"] = ""
        os.environ["TWILIO_AUTH_TOKEN"] = ""
        os.environ["TWILIO_FROM_NUMBER"] = ""
        os.environ["PUSHOVER_APP_TOKEN"] = ""
        os.environ["PUSHOVER_USER_KEY"] = ""
        os.environ["TELEGRAM_BOT_TOKEN"] = ""
        os.environ["TELEGRAM_CHAT_ID"] = ""
        os.environ["WEBHOOK_URL"] = ""
        os.environ["WEEKLY_DIGEST_TEMPLATE"] = "concise"

        ssm_values = {
            "/openfallguard/escalation-config": json.dumps(
                {
                    "escalation_wait_seconds": 45,
                    "backup_escalation_wait_seconds": 90,
                    "voice_provider": "twilio",
                    "emergency_phone_number": "+14165550199",
                    "backup_emergency_phone_number": "+16045550188",
                    "twilio_from_number": "+19025550100",
                    "telegram_chat_id": "-100555",
                    "weekly_digest_template": "warm_family",
                }
            ),
            "/openfallguard/escalation-secrets": json.dumps(
                {
                    "twilio_account_sid": "AC_SSM_SID",
                    "twilio_auth_token": "SSM_TWILIO_TOKEN",
                    "pushover_app_token": "SSM_PO_APP",
                    "pushover_user_key": "SSM_PO_USER",
                    "telegram_bot_token": "SSM_TG_BOT",
                    "webhook_url": "https://hooks.example.com/ssm-hook",
                }
            ),
        }
        ssm = MagicMock()
        ssm.get_parameter.side_effect = lambda Name, WithDecryption=False: {
            "Parameter": {"Value": ssm_values[Name]}
        }

        # 1. VerifyFunction loads wait_seconds=45, backup_wait_seconds=90, Telegram & Webhook from SSM
        s3 = MagicMock()
        s3.get_object.return_value = {"Body": io.BytesIO(b"jpeg")}
        s3.list_objects_v2.return_value = {"Contents": []}
        ddb = MagicMock()
        ddb.Table.return_value.get_item.return_value = {"Item": {"device_id": "lr-1", "room_name": "Living Room"}}
        bedrock = MagicMock()
        bedrock.converse.return_value = {
            "output": {"message": {"content": [{"text": json.dumps({"is_fall": True, "confidence": 0.93, "reason": "On floor"})}]}}
        }
        sns = MagicMock()
        sfn = MagicMock()
        verify_http_calls = []

        def fake_req(url, body, content_type, headers=None):
            verify_http_calls.append(url)
            return 200, '{"ok":true}'

        v_res = verify_app.process_s3_event(
            "my-bucket",
            "events/lr-1/1700.jpg",
            clients=(s3, ddb, bedrock, sns, sfn, ssm),
            http_request=fake_req,
        )
        self.assertTrue(v_res["telegram_sent"])
        self.assertTrue(v_res["webhook_sent"])
        sfn_payload = json.loads(sfn.start_execution.call_args.kwargs["input"])
        self.assertEqual(sfn_payload["wait_seconds"], 45)
        self.assertEqual(sfn_payload["backup_wait_seconds"], 90)
        self.assertTrue(any("api.telegram.org/botSSM_TG_BOT" in u for u in verify_http_calls))
        self.assertIn("https://hooks.example.com/ssm-hook", verify_http_calls)

        # 2. EscalateFunction loads Twilio + Pushover from SSM and triggers both
        esc_ddb = MagicMock()
        esc_ddb.Table.return_value.get_item.return_value = {
            "Item": {"event_id": "evt-ssm-1", "status": "PENDING", "room_name": "Living Room", "reason": "On floor", "ack_token": "tok"}
        }
        voice = MagicMock()
        esc_sns = MagicMock()
        esc_posts = []

        def fake_post(url, form_data, headers=None):
            esc_posts.append((url, form_data))
            return 200, "{}"

        e_res = escalate_app.check_and_escalate(
            "evt-ssm-1",
            stage="primary",
            clients=(esc_ddb, voice, esc_sns, s3, ssm),
            http_post=fake_post,
        )
        self.assertEqual(e_res["action"], "voice_and_pushover_triggered")
        self.assertTrue(e_res["should_continue_to_backup"])
        self.assertTrue(any("AC_SSM_SID/Calls.json" in u and d.get("To") == "+14165550199" for u, d in esc_posts))
        self.assertTrue(any("api.pushover.net" in u and d.get("user") == "SSM_PO_USER" for u, d in esc_posts))

        # 2b. When SSM sets voice_provider="none", voice call is disabled even if env vars had numbers
        escalate_app._SSM_CACHE.clear()
        os.environ["VOICE_PROVIDER"] = "aws"
        os.environ["EMERGENCY_PHONE_NUMBER"] = "+19025550199"
        os.environ["VOICE_ORIGINATION_NUMBER"] = "+19025550100"
        ssm_values["/openfallguard/escalation-config"] = json.dumps(
            {"voice_provider": "none", "emergency_phone_number": "", "telegram_chat_id": "-100555", "weekly_digest_template": "warm_family"}
        )
        ssm_values["/openfallguard/escalation-secrets"] = json.dumps({"telegram_bot_token": "SSM_TG_BOT", "webhook_url": "https://hooks.example.com/ssm-hook"})
        e_res_none = escalate_app.check_and_escalate(
            "evt-ssm-1",
            stage="primary",
            clients=(esc_ddb, voice, esc_sns, s3, ssm),
            http_post=fake_post,
        )
        self.assertEqual(e_res_none["action"], "escalated_via_sns_fallback")
        voice.send_voice_message.assert_not_called()

        # 3. AckFunction loads Telegram & Webhook closure channels from SSM
        ack_ddb = MagicMock()
        ack_ddb.Table.return_value.get_item.return_value = {
            "Item": {"event_id": "evt-ssm-1", "status": "PENDING", "room_name": "Living Room", "reason": "On floor", "ack_token": "tok"}
        }
        ack_http_calls = []
        ack_resp = ack_app.handle_ack_request(
            "POST",
            "evt-ssm-1",
            "tok",
            action="confirm",
            clients=(ack_ddb, s3, ssm),
            http_request=lambda url, body, ct: (ack_http_calls.append(url) or 200, "ok"),
        )
        self.assertEqual(ack_resp["statusCode"], 200)
        self.assertTrue(any("api.telegram.org/botSSM_TG_BOT/sendMessage" in u for u in ack_http_calls))
        self.assertIn("https://hooks.example.com/ssm-hook", ack_http_calls)

        # 4. HeartbeatFunction loads weekly_digest_template="warm_family" & Telegram/Webhook from SSM
        hb_ddb = MagicMock()
        hb_ddb.Table.return_value.scan.return_value = {"Items": []}
        hb_sns = MagicMock()
        hb_http_calls = []
        hb_res = heartbeat_app.send_weekly_digest(
            clients=(hb_ddb, hb_sns, s3, ssm),
            http_request=lambda url, body, ct: (hb_http_calls.append(url) or 200, "ok"),
            http_get=lambda url, headers=None: (200, '{"ok": true}'),
            now=1700000000,
        )
        self.assertEqual(hb_res["template"], "warm_family")
        self.assertTrue(hb_res["telegram_sent"])
        self.assertTrue(hb_res["webhook_sent"])
        self.assertIn("Hello family", hb_res["message"])

    def test_weekly_digest_probes_all_configured_services_for_trial_billing_and_keys(self):
        os.environ["ESCALATION_CONFIG_SSM_PARAM"] = "/openfallguard/escalation-config"
        os.environ["ESCALATION_SECRETS_SSM_PARAM"] = "/openfallguard/escalation-secrets"
        os.environ["AI_CONFIG_SSM_PARAM"] = "/openfallguard/ai-config"

        ssm_values = {
            "/openfallguard/ai-config": json.dumps(
                {
                    "primary": {
                        "provider": "openai",
                        "model_id": "deepseek-vision",
                        "base_url": "https://api.deepseek.com/v1",
                        "api_key_ssm_param": "/openfallguard/primary-ai-api-key",
                    },
                    "backup": {
                        "provider": "openai",
                        "model_id": "gpt-5-mini",
                        "base_url": "https://custom-backup.example.com/v1",
                        "api_key_ssm_param": "/openfallguard/backup-ai-api-key",
                    },
                }
            ),
            "/openfallguard/primary-ai-api-key": "sk-secret-deepseek-never-echo",
            "/openfallguard/backup-ai-api-key": "sk-secret-backup-never-echo",
            "/openfallguard/escalation-config": json.dumps(
                {
                    "voice_provider": "twilio",
                    "weekly_digest_template": "concise",
                }
            ),
            "/openfallguard/escalation-secrets": json.dumps(
                {
                    "twilio_account_sid": "ACtestaccountsid000001",
                    "twilio_auth_token": "TWILIO_TOKEN_NEVER_ECHO",
                    "pushover_app_token": "PO_APP_NEVER_ECHO",
                    "pushover_user_key": "PO_USER_NEVER_ECHO",
                    "telegram_bot_token": "TG_BOT_NEVER_ECHO",
                }
            ),
        }
        ssm = MagicMock()
        ssm.get_parameter.side_effect = lambda Name, WithDecryption=False: {
            "Parameter": {"Value": ssm_values[Name]}
        }

        def fake_get(url, headers=None):
            if url.endswith("/Accounts/ACtestaccountsid000001.json"):
                return 200, json.dumps({"type": "Trial", "status": "active"})
            if url.endswith("/Balance.json"):
                return 200, json.dumps({"balance": "14.25", "currency": "USD"})
            if url == "https://api.deepseek.com/v1/models":
                return 200, '{"data": []}'
            if url == "https://api.deepseek.com/user/balance":
                return 200, json.dumps(
                    {"is_available": False, "balance_infos": [{"currency": "CNY", "total_balance": "0.00"}]}
                )
            if url == "https://custom-backup.example.com/v1/models":
                return 402, '{"error": "insufficient credit"}'
            if "/getMe" in url:
                return 200, '{"ok": true}'
            return 404, "{}"

        def fake_post(url, body, ct):
            if "users/validate.json" in url:
                return 200, json.dumps({"status": 1, "devices": ["iphone-1"]})
            return 200, "{}"

        ddb = MagicMock()
        ddb.Table.return_value.scan.return_value = {"Items": []}
        sns = MagicMock()
        s3 = MagicMock()
        s3.get_object.side_effect = Exception("use builtin")

        res = heartbeat_app.send_weekly_digest(
            clients=(ddb, sns, s3, ssm),
            http_request=fake_post,
            http_get=fake_get,
            now=1700000000,
        )
        self.assertTrue(res["has_service_alert"])
        msg = res["message"]
        self.assertIn("[Service Health & Billing Check]", msg)
        self.assertIn("TRIAL mode (balance: 14.25 USD)", msg)
        self.assertIn("Account balance depleted (balance: 0.00 CNY)", msg)
        self.assertIn("HTTP 402", msg)
        self.assertIn("[OK] Pushover Emergency: Active (1 device(s) registered)", msg)
        self.assertIn("[OK] Telegram Bot: Token valid.", msg)

        # Subject must be prefixed with [ACTION NEEDED] when any service check fails/warns
        published_subject = sns.publish.call_args.kwargs["Subject"]
        self.assertTrue(published_subject.startswith("[ACTION NEEDED] "))

        # Never leak any secret in the digest message
        for secret in (
            "sk-secret-deepseek-never-echo",
            "sk-secret-backup-never-echo",
            "TWILIO_TOKEN_NEVER_ECHO",
            "PO_APP_NEVER_ECHO",
            "PO_USER_NEVER_ECHO",
            "TG_BOT_NEVER_ECHO",
        ):
            self.assertNotIn(secret, msg)

    def test_smtp_config_ui_save_and_test_email_button(self):
        import urllib.parse

        os.environ["ADMIN_PASSWORD"] = "family-secret-pass"
        os.environ["AI_CONFIG_SSM_PARAM"] = "/openfallguard/ai-config"
        os.environ["ESCALATION_CONFIG_SSM_PARAM"] = "/openfallguard/escalation-config"
        os.environ["ESCALATION_SECRETS_SSM_PARAM"] = "/openfallguard/escalation-secrets"
        os.environ["PRIMARY_AI_MODEL_ID"] = ""
        os.environ["PRIMARY_AI_BASE_URL"] = ""
        os.environ["BACKUP_AI_MODEL_ID"] = ""
        os.environ["BACKUP_AI_BASE_URL"] = ""

        resp_login = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai/login",
                "requestContext": {"http": {"method": "POST"}},
                "body": "password=family-secret-pass",
            },
            now=1000,
        )
        cookie_pair = resp_login["cookies"][0].split(";", 1)[0]

        ssm_store = {}
        ssm = MagicMock()
        ssm.get_parameter.side_effect = lambda Name, WithDecryption=False: (
            {"Parameter": {"Value": ssm_store[Name]["Value"]}}
            if Name in ssm_store
            else (_ for _ in ()).throw(KeyError(Name))
        )
        ssm.put_parameter.side_effect = lambda Name, Value, Type="String", Overwrite=True: ssm_store.__setitem__(
            Name, {"Value": Value, "Type": Type}
        )

        # 1. Missing SMTP auth code rejected when email_provider=smtp
        bad_smtp = urllib.parse.urlencode(
            {
                "form_section": "escalation",
                "escalation_wait_seconds": "120",
                "backup_escalation_wait_seconds": "120",
                "voice_provider": "none",
                "email_provider": "smtp",
                "smtp_host": "smtp.163.com",
                "smtp_port": "465",
                "smtp_username": "sender@163.com",
                "smtp_to_emails": "family@outlook.com",
            }
        )
        resp_bad = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "POST"}},
                "cookies": [cookie_pair],
                "body": bad_smtp,
            },
            ssm_client=ssm,
            now=1010,
        )
        self.assertEqual(resp_bad["statusCode"], 400)
        self.assertIn("SMTP Password", resp_bad["body"])

        # 2. Valid 163 SMTP config saves encrypted SecureString and never echoes auth code
        valid_smtp = urllib.parse.urlencode(
            {
                "form_section": "escalation",
                "escalation_wait_seconds": "120",
                "backup_escalation_wait_seconds": "120",
                "voice_provider": "none",
                "email_provider": "smtp",
                "smtp_host": "smtp.163.com",
                "smtp_port": "465",
                "smtp_username": "sender@163.com",
                "smtp_from_email": "",
                "smtp_password": "AUTH_CODE_163_NEVER_ECHO",
                "smtp_to_emails": "family1@outlook.com, family2@gmail.com",
                "smtp_inline_photos": "1",
                "weekly_digest_template": "concise",
            }
        )
        resp_ok = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "POST"}},
                "cookies": [cookie_pair],
                "body": valid_smtp,
            },
            ssm_client=ssm,
            now=1020,
        )
        self.assertEqual(resp_ok["statusCode"], 200)
        self.assertNotIn("AUTH_CODE_163_NEVER_ECHO", resp_ok["body"])
        saved_sec = json.loads(ssm_store["/openfallguard/escalation-secrets"]["Value"])
        self.assertEqual(saved_sec["smtp_password"], "AUTH_CODE_163_NEVER_ECHO")

        # 3. Clicking "Send Test Rich HTML Email" uses saved SSM settings
        sent_calls = []

        def fake_smtp(**kwargs):
            sent_calls.append(kwargs)

        resp_test = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "POST"}},
                "cookies": [cookie_pair],
                "body": "form_section=smtp_test",
            },
            ssm_client=ssm,
            now=1030,
            smtp_send=fake_smtp,
        )
        self.assertEqual(resp_test["statusCode"], 200)
        self.assertEqual(len(sent_calls), 1)
        self.assertEqual(sent_calls[0]["host"], "smtp.163.com")
        self.assertEqual(sent_calls[0]["port"], 465)
        self.assertEqual(sent_calls[0]["from_email"], "sender@163.com")
        self.assertEqual(sent_calls[0]["to_emails"], ["family1@outlook.com", "family2@gmail.com"])
        self.assertIn("SMTP Rich HTML Email Connected", sent_calls[0]["html_body"])

    def test_smtp_rich_html_delivery_inline_photos_and_sns_fallback(self):
        os.environ["ESCALATION_CONFIG_SSM_PARAM"] = "/openfallguard/escalation-config"
        os.environ["ESCALATION_SECRETS_SSM_PARAM"] = "/openfallguard/escalation-secrets"
        os.environ["VOICE_PROVIDER"] = "none"
        os.environ["EMERGENCY_PHONE_NUMBER"] = ""

        ssm_values = {
            "/openfallguard/escalation-config": json.dumps(
                {
                    "escalation_wait_seconds": 60,
                    "backup_escalation_wait_seconds": 120,
                    "voice_provider": "none",
                    "email_provider": "smtp",
                    "smtp_host": "smtp.163.com",
                    "smtp_port": 465,
                    "smtp_username": "sender@163.com",
                    "smtp_from_email": "",
                    "smtp_to_emails": "you@outlook.com",
                    "smtp_inline_photos": True,
                    "weekly_digest_template": "concise",
                }
            ),
            "/openfallguard/escalation-secrets": json.dumps(
                {"smtp_password": "SECRET_163_AUTH_CODE"}
            ),
        }
        ssm = MagicMock()
        ssm.get_parameter.side_effect = lambda Name, WithDecryption=False: {
            "Parameter": {"Value": ssm_values[Name]}
        }

        # 1. VerifyFunction sends rich HTML + inline CID photo via SMTP and skips duplicate SNS
        s3 = MagicMock()
        s3.get_object.side_effect = lambda Bucket, Key: (
            {"Body": io.BytesIO(b"fake-jpg-bytes")}
            if Key.startswith("events/")
            else (_ for _ in ()).throw(KeyError(Key))
        )
        s3.list_objects_v2.return_value = {"Contents": []}
        ddb = MagicMock()
        ddb.Table.return_value.get_item.return_value = {"Item": {"device_id": "lr-1", "room_name": "Living Room"}}
        bedrock = MagicMock()
        bedrock.converse.return_value = {
            "output": {"message": {"content": [{"text": json.dumps({"reason": "Person on floor", "is_fall": True, "confidence": 0.94})}]}}
        }
        sns = MagicMock()
        sfn = MagicMock()
        smtp_sent_calls = []

        res = verify_app.process_s3_event(
            "my-bucket",
            "events/lr-1/1700.jpg",
            clients=(s3, ddb, bedrock, sns, sfn, ssm),
            smtp_send=lambda **kw: smtp_sent_calls.append(kw),
        )
        self.assertTrue(res["smtp_sent"])
        self.assertEqual(len(smtp_sent_calls), 1)
        self.assertEqual(len(smtp_sent_calls[0]["inline_images"]), 1)
        self.assertIn("cid:frame1", smtp_sent_calls[0]["html_body"])
        self.assertIn("Open Confirmation Page", smtp_sent_calls[0]["html_body"])
        sns.publish.assert_not_called()

        # 2. If SMTP fails, VerifyFunction automatically falls back to AWS SNS
        def failing_smtp(**kw):
            raise RuntimeError("SMTP connection refused")

        res_fb = verify_app.process_s3_event(
            "my-bucket",
            "events/lr-1/1701.jpg",
            clients=(s3, ddb, bedrock, sns, sfn, ssm),
            smtp_send=failing_smtp,
        )
        self.assertFalse(res_fb["smtp_sent"])
        sns.publish.assert_called_once()

        # 3. HeartbeatFunction sends rich HTML weekly digest via SMTP
        hb_ddb = MagicMock()
        hb_ddb.Table.return_value.scan.return_value = {"Items": []}
        hb_sns = MagicMock()
        hb_smtp_calls = []
        hb_res = heartbeat_app.send_weekly_digest(
            clients=(hb_ddb, hb_sns, s3, ssm),
            smtp_send=lambda **kw: hb_smtp_calls.append(kw),
            now=1700000000,
        )
        self.assertTrue(hb_res["smtp_sent"])
        self.assertEqual(len(hb_smtp_calls), 1)
        self.assertIn("OpenFallGuard Weekly Health Digest", hb_smtp_calls[0]["html_body"])
        hb_sns.publish.assert_not_called()

        # 4. EscalateFunction fallback sends rich HTML via SMTP when voice/Pushover disabled
        esc_ddb = MagicMock()
        esc_ddb.Table.return_value.get_item.return_value = {
            "Item": {"event_id": "evt-smtp-esc", "status": "PENDING", "room_name": "Living Room", "reason": "On floor", "ack_token": "tok"}
        }
        esc_sns = MagicMock()
        esc_smtp_calls = []
        esc_res = escalate_app.check_and_escalate(
            "evt-smtp-esc",
            stage="primary",
            clients=(esc_ddb, MagicMock(), esc_sns, s3, ssm),
            smtp_send=lambda **kw: esc_smtp_calls.append(kw),
        )
        self.assertTrue(esc_res["smtp_sent"])
        self.assertEqual(len(esc_smtp_calls), 1)
        self.assertIn("Escalated Fall Alert", esc_smtp_calls[0]["html_body"])
        esc_sns.publish.assert_not_called()

    def test_staged_ui_exclusive_escalation_channel_and_alert_email_default(self):
        import urllib.parse

        os.environ["ADMIN_PASSWORD"] = "family-secret-pass"
        os.environ["ALERT_EMAIL"] = "default-owner@outlook.com"
        os.environ["ESCALATION_CONFIG_SSM_PARAM"] = "/openfallguard/escalation-config"
        os.environ["ESCALATION_SECRETS_SSM_PARAM"] = "/openfallguard/escalation-secrets"

        resp_login = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai/login",
                "requestContext": {"http": {"method": "POST"}},
                "body": "password=family-secret-pass",
            },
            now=1000,
        )
        cookie_pair = resp_login["cookies"][0].split(";", 1)[0]

        ssm_store = {}
        ssm = MagicMock()
        ssm.get_parameter.side_effect = lambda Name, WithDecryption=False: (
            {"Parameter": {"Value": ssm_store[Name]["Value"]}}
            if Name in ssm_store
            else (_ for _ in ()).throw(KeyError(Name))
        )
        ssm.put_parameter.side_effect = lambda Name, Value, Type="String", Overwrite=True: ssm_store.__setitem__(
            Name, {"Value": Value, "Type": Type}
        )

        # 1. GET page shows 2. Channels (Channel 1 / Channel 2), SMTP host/port presets, 3. Weekly Health Digest dropdown
        resp_get = config_app.handle_config_request(
            {"rawPath": "/prod/admin/ai", "requestContext": {"http": {"method": "GET"}}, "cookies": [cookie_pair]},
            ssm_client=ssm,
            now=1005,
        )
        self.assertEqual(resp_get["statusCode"], 200)
        self.assertIn("2. Channels", resp_get["body"])
        self.assertIn("Channel 1", resp_get["body"])
        self.assertIn("Channel 2", resp_get["body"])
        self.assertIn("3. Weekly Health Digest", resp_get["body"])
        self.assertIn("name='initial_channel'", resp_get["body"])
        self.assertIn("id='ch1-sns-note'", resp_get["body"])
        self.assertIn("Confirm subscription", resp_get["body"])
        self.assertIn("fallback", resp_get["body"])
        self.assertIn("name='smtp_host_preset'", resp_get["body"])
        self.assertIn("smtp.163.com", resp_get["body"])
        self.assertIn("smtp.gmail.com", resp_get["body"])
        self.assertIn("smtp.mail.me.com", resp_get["body"])
        self.assertIn("<select id='weekly_digest_template'", resp_get["body"])
        self.assertNotIn("name='escalation_wait_seconds'", resp_get["body"])
        self.assertNotIn("name='email_provider'", resp_get["body"])
        self.assertNotIn("name='smtp_inline_photos'", resp_get["body"])
        self.assertIn("default-owner@outlook.com", resp_get["body"])

        # 2. Saving SMTP with blank smtp_to_emails succeeds using ALERT_EMAIL default, and Stage 2 = pushover
        form_body = urllib.parse.urlencode(
            {
                "form_section": "escalation",
                "smtp_host": "smtp.163.com",
                "smtp_port": "465",
                "smtp_username": "sender@163.com",
                "smtp_password": "AUTH_CODE_SECRET",
                "smtp_to_emails": "",
                "smtp_inline_photos": "1",
                "escalation_channel": "pushover",
                "emergency_phone_number": "+14165550199",
                "twilio_from_number": "+19025550100",
                "twilio_account_sid": "ACtestaccountsid000001",
                "twilio_auth_token": "TWILIO_TOK_SECRET",
                "pushover_app_token": "PO_APP_TOK",
                "pushover_user_key": "PO_USER_KEY",
                "weekly_digest_template": "concise",
            }
        )
        resp_save = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "POST"}},
                "cookies": [cookie_pair],
                "body": form_body,
            },
            ssm_client=ssm,
            now=1010,
        )
        self.assertEqual(resp_save["statusCode"], 200)
        saved_cfg = json.loads(ssm_store["/openfallguard/escalation-config"]["Value"])
        self.assertEqual(saved_cfg["email_provider"], "smtp")
        self.assertEqual(saved_cfg["escalation_channel"], "pushover")
        self.assertEqual(saved_cfg["escalation_wait_seconds"], 120)

        # 3. EscalateFunction respects exclusive escalation_channel="pushover" (does NOT place Twilio call!)
        escalate_app._SSM_CACHE.clear()
        esc_ddb = MagicMock()
        esc_ddb.Table.return_value.get_item.return_value = {
            "Item": {"event_id": "evt-excl", "status": "PENDING", "room_name": "Living Room", "reason": "On floor", "ack_token": "tok"}
        }
        posts = []
        res_po = escalate_app.check_and_escalate(
            "evt-excl",
            stage="primary",
            clients=(esc_ddb, MagicMock(), MagicMock(), MagicMock(), ssm),
            http_post=lambda url, data, headers=None: (posts.append(url) or 200, "{}"),
        )
        self.assertEqual(res_po["action"], "pushover_emergency_sent")
        self.assertTrue(all("api.pushover.net" in u for u in posts))
        self.assertFalse(any("twilio.com" in u for u in posts))

        # 4. Switching escalation_channel="twilio" fires ONLY Twilio (does NOT fire Pushover!)
        saved_cfg["escalation_channel"] = "twilio"
        saved_cfg["voice_provider"] = "twilio"
        ssm_store["/openfallguard/escalation-config"]["Value"] = json.dumps(saved_cfg)
        escalate_app._SSM_CACHE.clear()
        posts2 = []
        res_tw = escalate_app.check_and_escalate(
            "evt-excl",
            stage="primary",
            clients=(esc_ddb, MagicMock(), MagicMock(), MagicMock(), ssm),
            http_post=lambda url, data, headers=None: (posts2.append(url) or 200, "{}"),
        )
        self.assertEqual(res_tw["action"], "twilio_voice_call_placed")
        self.assertTrue(all("twilio.com" in u for u in posts2))
        self.assertFalse(any("api.pushover.net" in u for u in posts2))

        # 5. One-click Pushover Test button calls Pushover API with saved keys
        po_test_calls = []
        resp_po_test = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "POST"}},
                "cookies": [cookie_pair],
                "body": "form_section=pushover_test",
            },
            ssm_client=ssm,
            now=1020,
            http_post=lambda url, data, headers=None: (po_test_calls.append((url, data)) or 200, '{"status":1}'),
        )
        self.assertEqual(resp_po_test["statusCode"], 200)
        self.assertEqual(len(po_test_calls), 1)
        self.assertIn("api.pushover.net", po_test_calls[0][0])
        self.assertEqual(po_test_calls[0][1]["priority"], "2")

        # 6. One-click Twilio Test Call button places call (and falls back cleanly on Trial HTTP 400)
        import urllib.error

        tw_test_calls = []

        def fake_tw_trial(url, data, headers=None):
            tw_test_calls.append((url, data))
            if "Twiml" in data:
                raise urllib.error.HTTPError(url, 400, "Bad Request", hdrs=None, fp=None)
            return 201, '{"sid":"CA123"}'

        resp_tw_test = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "POST"}},
                "cookies": [cookie_pair],
                "body": "form_section=twilio_test",
            },
            ssm_client=ssm,
            now=1025,
            http_post=fake_tw_trial,
        )
        self.assertEqual(resp_tw_test["statusCode"], 200)
        self.assertEqual(len(tw_test_calls), 2)
        self.assertIn("Url", tw_test_calls[1][1])
        self.assertIn("Trial fallback", resp_tw_test["body"])

        # 7. Section 3 Weekly Health Digest dropdown saves independently without overwriting Channel 1/2
        resp_digest = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "POST"}},
                "cookies": [cookie_pair],
                "body": "form_section=digest&weekly_digest_template=warm_family",
            },
            ssm_client=ssm,
            now=1030,
        )
        self.assertEqual(resp_digest["statusCode"], 200)
        after_digest = json.loads(ssm_store["/openfallguard/escalation-config"]["Value"])
        self.assertEqual(after_digest["weekly_digest_template"], "warm_family")
        self.assertEqual(after_digest["smtp_host"], "smtp.163.com")
        self.assertEqual(after_digest["escalation_channel"], "twilio")

    def test_bedrock_ui_hides_url_key_and_pushover_normal_fires_in_channel1(self):
        import urllib.parse

        os.environ["ADMIN_PASSWORD"] = "family-secret-pass"
        os.environ["AI_CONFIG_SSM_PARAM"] = "/openfallguard/ai-config"
        os.environ["ESCALATION_CONFIG_SSM_PARAM"] = "/openfallguard/escalation-config"
        os.environ["ESCALATION_SECRETS_SSM_PARAM"] = "/openfallguard/escalation-secrets"
        os.environ["PRIMARY_AI_MODEL_ID"] = ""
        os.environ["PRIMARY_AI_BASE_URL"] = ""
        os.environ["BACKUP_AI_MODEL_ID"] = ""
        os.environ["BACKUP_AI_BASE_URL"] = ""

        resp_login = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai/login",
                "requestContext": {"http": {"method": "POST"}},
                "body": "password=family-secret-pass",
            },
            now=1000,
        )
        cookie_pair = resp_login["cookies"][0].split(";", 1)[0]

        ssm_store = {}
        ssm = MagicMock()
        ssm.get_parameter.side_effect = lambda Name, WithDecryption=False: (
            {"Parameter": {"Value": ssm_store[Name]["Value"]}}
            if Name in ssm_store
            else (_ for _ in ()).throw(KeyError(Name))
        )
        ssm.put_parameter.side_effect = lambda Name, Value, Type="String", Overwrite=True: ssm_store.__setitem__(
            Name, {"Value": Value, "Type": Type}
        )

        # 1. GET page shows Model Name, Bedrock notice (no hardcoded model dropdown), Pushover Normal checkbox, and NO SMS option
        resp_get = config_app.handle_config_request(
            {"rawPath": "/prod/admin/ai", "requestContext": {"http": {"method": "GET"}}, "cookies": [cookie_pair]},
            ssm_client=ssm,
            now=1005,
        )
        self.assertEqual(resp_get["statusCode"], 200)
        self.assertIn("Model Name", resp_get["body"])
        self.assertIn("Provider Mode", resp_get["body"])
        self.assertIn("Amazon Bedrock Notice", resp_get["body"])
        self.assertIn("AWS Support ticket", resp_get["body"])
        self.assertNotIn("primary_bedrock_model_preset", resp_get["body"])
        self.assertNotIn("amazon.nova-lite-v1:0", resp_get["body"])
        self.assertIn("Also send the Pushover Normal Alert in Channel 1", resp_get["body"])
        self.assertIn("cb.checked=true", resp_get["body"])
        self.assertNotIn("twilio_sms", resp_get["body"])

        # 2. Saving Bedrock primary via user-entered Model Name stores model cleanly with blank base_url
        resp_br = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "POST"}},
                "cookies": [cookie_pair],
                "body": urllib.parse.urlencode(
                    {
                        "form_section": "ai",
                        "primary_provider": "bedrock",
                        "primary_model_id": "global.amazon.nova-2-lite-v1:0",
                        "backup_provider": "none",
                    }
                ),
            },
            ssm_client=ssm,
            now=1010,
        )
        self.assertEqual(resp_br["statusCode"], 200)
        saved_ai = json.loads(ssm_store["/openfallguard/ai-config"]["Value"])
        self.assertEqual(saved_ai["primary"]["provider"], "bedrock")
        self.assertEqual(saved_ai["primary"]["model_id"], "global.amazon.nova-2-lite-v1:0")
        self.assertEqual(saved_ai["primary"]["base_url"], "")

        # 3. Saving Channel 2 = Pushover with pushover_channel1_normal checked triggers priority=0 Pushover in VerifyFunction
        resp_po = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "requestContext": {"http": {"method": "POST"}},
                "cookies": [cookie_pair],
                "body": urllib.parse.urlencode(
                    {
                        "form_section": "escalation",
                        "initial_channel": "sns",
                        "escalation_channel": "pushover",
                        "pushover_app_token": "PO_APP_CH1_TEST",
                        "pushover_user_key": "PO_USER_CH1_TEST",
                        "pushover_channel1_normal": "1",
                    }
                ),
            },
            ssm_client=ssm,
            now=1015,
        )
        self.assertEqual(resp_po["statusCode"], 200)
        saved_esc = json.loads(ssm_store["/openfallguard/escalation-config"]["Value"])
        self.assertTrue(saved_esc["pushover_channel1_normal"])

        verify_app._SSM_CONFIG_CACHE.clear()
        s3 = MagicMock()
        s3.get_object.side_effect = lambda Bucket, Key: (
            {"Body": io.BytesIO(b"\xff\xd8\xff\xe0jpgdata")}
            if Key.startswith("events/")
            else (_ for _ in ()).throw(KeyError(Key))
        )
        s3.list_objects_v2.return_value = {"Contents": []}
        ddb = MagicMock()
        ddb.Table.return_value.get_item.return_value = {"Item": {"device_id": "lr-1", "room_name": "Living Room"}}
        bedrock = MagicMock()
        bedrock.converse.return_value = {
            "output": {"message": {"content": [{"text": json.dumps({"reason": "Person on floor", "is_fall": True, "confidence": 0.93})}]}}
        }
        sns = MagicMock()
        sfn = MagicMock()
        po_calls = []

        def fake_http(url, body, content_type, headers=None):
            po_calls.append((url, urllib.parse.parse_qs(body.decode("utf-8"))))
            return 200, '{"status":1}'

        v_res = verify_app.process_s3_event(
            "my-bucket",
            "events/lr-1/1700.jpg",
            clients=(s3, ddb, bedrock, sns, sfn, ssm),
            http_request=fake_http,
        )
        self.assertTrue(v_res["pushover_normal_sent"])
        self.assertEqual(len(po_calls), 1)
        self.assertIn("api.pushover.net", po_calls[0][0])
        self.assertEqual(po_calls[0][1]["priority"], ["0"])
        self.assertIn("attachment_base64", po_calls[0][1])
        sns.publish.assert_called_once()

    def test_weekly_digest_includes_admin_settings_link_and_no_reply_notice(self):
        os.environ["ADMIN_AI_CONFIG_URL"] = "https://example.execute-api.ca-central-1.amazonaws.com/prod/admin/ai"
        os.environ["WEEKLY_DIGEST_TEMPLATE"] = "concise"
        os.environ["ESCALATION_CONFIG_SSM_PARAM"] = "/openfallguard/escalation-config"
        os.environ["ESCALATION_SECRETS_SSM_PARAM"] = "/openfallguard/escalation-secrets"
        heartbeat_app._SSM_CACHE.clear()

        ddb = MagicMock()
        ddb.Table.return_value.scan.return_value = {"Items": []}
        sns = MagicMock()
        s3 = MagicMock()
        s3.get_object.side_effect = Exception("use builtin")
        ssm = MagicMock()
        ssm.get_parameter.side_effect = lambda Name, WithDecryption=False: {
            "/openfallguard/escalation-config": {
                "Parameter": {
                    "Value": json.dumps(
                        {
                            "initial_channel": "smtp",
                            "smtp_host": "smtp.163.com",
                            "smtp_port": 465,
                            "smtp_username": "sender@163.com",
                            "smtp_to_emails": "family@example.com",
                        }
                    )
                }
            },
            "/openfallguard/escalation-secrets": {
                "Parameter": {"Value": json.dumps({"smtp_password": "smtp-test-secret"})}
            },
        }[Name]

        sent_emails = []

        def fake_smtp(**kwargs):
            sent_emails.append(kwargs)

        res = heartbeat_app.send_weekly_digest(
            clients=(ddb, sns, s3, ssm),
            smtp_send=fake_smtp,
            now=1700000000,
        )
        self.assertTrue(res["smtp_sent"])
        self.assertIn("https://example.execute-api.ca-central-1.amazonaws.com/prod/admin/ai", res["message"])
        self.assertIn("please do not reply to this email", res["message"])
        self.assertEqual(len(sent_emails), 1)
        self.assertIn("Open Settings Page", sent_emails[0]["html_body"])
        self.assertIn("https://example.execute-api.ca-central-1.amazonaws.com/prod/admin/ai", sent_emails[0]["html_body"])
        self.assertIn("please do not reply to this email", sent_emails[0]["html_body"])

        # Also verify SSM-persisted admin_ai_url works when ADMIN_AI_CONFIG_URL env var is unset
        # (and that ConfigFunction captures & persists admin_ai_url from request host + path).
        os.environ.pop("ADMIN_AI_CONFIG_URL", None)
        os.environ["ADMIN_PASSWORD"] = "test-admin-pw"
        os.environ["ESCALATION_CONFIG_SSM_PARAM"] = "/openfallguard/escalation-config"
        os.environ["ESCALATION_SECRETS_SSM_PARAM"] = "/openfallguard/escalation-secrets"

        saved_ssm = {}

        def fake_put_param(Name, Value, Type="String", Overwrite=True):
            saved_ssm[Name] = Value
            return {}

        def fake_get_param(Name, WithDecryption=False):
            if Name in saved_ssm:
                return {"Parameter": {"Value": saved_ssm[Name]}}
            raise RuntimeError("ParameterNotFound")

        cfg_ssm = MagicMock()
        cfg_ssm.put_parameter.side_effect = fake_put_param
        cfg_ssm.get_parameter.side_effect = fake_get_param
        login_resp = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai/login",
                "requestContext": {"http": {"method": "POST", "path": "/prod/admin/ai/login"}},
                "body": "password=test-admin-pw",
            },
            ssm_client=cfg_ssm,
            now=1700000000,
        )
        cookie_hdr = login_resp["cookies"][0].split(";", 1)[0]
        digest_save = config_app.handle_config_request(
            {
                "rawPath": "/prod/admin/ai",
                "headers": {"host": "abc123.execute-api.ca-central-1.amazonaws.com", "cookie": cookie_hdr},
                "requestContext": {"http": {"method": "POST", "path": "/prod/admin/ai"}},
                "body": "form_section=digest&weekly_digest_template=concise",
            },
            ssm_client=cfg_ssm,
            now=1700000010,
        )
        self.assertEqual(digest_save["statusCode"], 200)
        persisted = json.loads(saved_ssm["/openfallguard/escalation-config"])
        self.assertEqual(
            persisted["admin_ai_url"],
            "https://abc123.execute-api.ca-central-1.amazonaws.com/prod/admin/ai",
        )

        heartbeat_app._SSM_CACHE.clear()
        res_from_ssm = heartbeat_app.send_weekly_digest(
            clients=(ddb, sns, s3, cfg_ssm),
            now=1700000100,
        )
        self.assertIn(
            "https://abc123.execute-api.ca-central-1.amazonaws.com/prod/admin/ai",
            res_from_ssm["message"],
        )


if __name__ == "__main__":
    unittest.main()
