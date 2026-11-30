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


class TestOpenFallGuardPipeline(unittest.TestCase):
    def setUp(self):
        os.environ["DEVICES_TABLE"] = "TestDevices"
        os.environ["EVENTS_TABLE"] = "TestEvents"
        os.environ["EVENTS_BUCKET"] = "my-bucket"
        os.environ["ALERT_TOPIC_ARN"] = "arn:aws:sns:ca-central-1:123456789012:TestAlerts"
        os.environ["ESCALATION_STATE_MACHINE_ARN"] = "arn:aws:states:ca-central-1:123456789012:stateMachine:TestEsc"
        os.environ["ESCALATION_WAIT_SECONDS"] = "120"
        os.environ["ACK_API_BASE_URL"] = "https://example.execute-api.ca-central-1.amazonaws.com/prod"
        os.environ["BEDROCK_MODEL_ID"] = "amazon.nova-lite-v1:0"
        os.environ["MIN_CONFIDENCE"] = "0.75"
        os.environ["EMERGENCY_PHONE_NUMBER"] = "+19025550199"
        os.environ["VOICE_ORIGINATION_NUMBER"] = "+19025550100"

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
        events_tbl.put_item.assert_called_once()
        sns.publish.assert_called_once()
        sfn.start_execution.assert_called_once()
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

    def test_ack_get_does_not_cancel_call_but_post_does(self):
        ddb = MagicMock()
        tbl = MagicMock()
        tbl.get_item.return_value = {
            "Item": {
                "event_id": "evt123",
                "room_name": "Living Room",
                "s3_key": "events/lr-1/1700.jpg",
                "ack_token": "secret-tok",
                "status": "PENDING",
                "reason": "On floor",
            }
        }
        ddb.Table.return_value = tbl
        s3 = MagicMock()
        s3.generate_presigned_url.return_value = "https://s3.example.com/img"

        # 1. GET (e.g., email security bot or user viewing page) must NOT update DynamoDB
        get_resp = ack_app.handle_ack_request("GET", "evt123", "secret-tok", clients=(ddb, s3))
        self.assertEqual(get_resp["statusCode"], 200)
        tbl.update_item.assert_not_called()

        # 2. Invalid token must be rejected
        bad_resp = ack_app.handle_ack_request("POST", "evt123", "wrong-tok", clients=(ddb, s3))
        self.assertEqual(bad_resp["statusCode"], 403)
        tbl.update_item.assert_not_called()

        # 3. Valid POST (human clicked cancel button) MUST mark ACKED
        post_resp = ack_app.handle_ack_request("POST", "evt123", "secret-tok", clients=(ddb, s3))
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
        voice.send_voice_message.assert_not_called()

        # Case B: Still PENDING -> places outbound voice call
        tbl.get_item.return_value = {
            "Item": {"event_id": "evt2", "status": "PENDING", "room_name": "Bedroom", "reason": "Person on floor"}
        }
        res_pending = escalate_app.check_and_escalate("evt2", clients=(ddb, voice, sns))
        self.assertEqual(res_pending["action"], "voice_call_placed")
        voice.send_voice_message.assert_called_once()


if __name__ == "__main__":
    unittest.main()
