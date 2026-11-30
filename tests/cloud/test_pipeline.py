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
escalate_app = _load_module("escalate_app", "cloud/src/escalate/app.py")
heartbeat_app = _load_module("heartbeat_app", "cloud/src/heartbeat/app.py")


class TestOpenFallGuardPipeline(unittest.TestCase):
    def setUp(self):
        self._env_backup = os.environ.copy()
        os.environ["DEVICES_TABLE"] = "TestDevices"
        os.environ["EVENTS_TABLE"] = "TestEvents"
        os.environ["EVENTS_BUCKET"] = "my-bucket"
        os.environ["ALERT_TOPIC_ARN"] = "arn:aws:sns:ca-central-1:123456789012:TestAlerts"
        os.environ["ESCALATION_STATE_MACHINE_ARN"] = "arn:aws:states:ca-central-1:123456789012:stateMachine:TestEsc"
        os.environ["ESCALATION_WAIT_SECONDS"] = "120"
        os.environ["BACKUP_ESCALATION_WAIT_SECONDS"] = "120"
        os.environ["ACK_API_BASE_URL"] = "https://example.execute-api.ca-central-1.amazonaws.com/prod"
        os.environ["BEDROCK_MODEL_ID"] = "amazon.nova-lite-v1:0"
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
        self.assertIn("Basic ", http_post.call_args.kwargs["headers"]["Authorization"])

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
            ("artifacts/templates/alerts/fall_alert.txt", verify_app.DEFAULT_FALL_ALERT_TEMPLATE),
            ("artifacts/templates/alerts/escalation_voice.txt", escalate_app.DEFAULT_VOICE_TEMPLATE),
            ("artifacts/templates/alerts/escalation_fallback.txt", escalate_app.DEFAULT_FALLBACK_TEMPLATE),
            ("artifacts/templates/alerts/offline_alert.txt", heartbeat_app.DEFAULT_OFFLINE_TEMPLATE),
            ("artifacts/templates/alerts/recovery_alert.txt", heartbeat_app.DEFAULT_RECOVERY_TEMPLATE),
            ("artifacts/templates/weekly_digest/concise.txt", heartbeat_app.WEEKLY_DIGEST_TEMPLATES["concise"]),
            ("artifacts/templates/weekly_digest/warm_family.txt", heartbeat_app.WEEKLY_DIGEST_TEMPLATES["warm_family"]),
            ("artifacts/templates/weekly_digest/detailed_metrics.txt", heartbeat_app.WEEKLY_DIGEST_TEMPLATES["detailed_metrics"]),
        ]
        for rel_path, builtin_text in pairs:
            file_text = (ROOT / rel_path).read_text(encoding="utf-8").strip()
            self.assertEqual(file_text, builtin_text.strip(), f"Template mismatch for {rel_path}")


if __name__ == "__main__":
    unittest.main()
