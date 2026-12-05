import importlib.util
import io
from pathlib import Path
import unittest
from unittest.mock import MagicMock
import zipfile

ROOT = Path(__file__).resolve().parents[2]


def _load_builder():
    spec = importlib.util.spec_from_file_location("build_cfn", ROOT / "scripts/build_cloudformation.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_inline_lifecycle(code_str: str) -> dict:
    ns = {}
    exec(compile(code_str, "<StackLifecycleFunction>", "exec"), ns)
    return ns


def _make_fake_repo_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for fn in ("verify", "ack", "config", "escalate", "heartbeat"):
            zf.writestr(f"open-fall-guard-main/cloud/src/{fn}/app.py", f"# {fn} code\ndef lambda_handler(e,c): return '{fn}'\n")
        zf.writestr("open-fall-guard-main/artifacts/templates/prompts/verify_system.txt", "prompt text")
        zf.writestr("open-fall-guard-main/artifacts/templates/emails/fall_alert.html", "<html>alert</html>")
        zf.writestr("open-fall-guard-main/artifacts/rules/local_screening.json", '{"defaults":{}}')
        zf.writestr("open-fall-guard-main/artifacts/README.md", "# should not sync")
    return buf.getvalue()


class _FakeHttpResp:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestSingleFileCloudFormation(unittest.TestCase):
    def test_generated_cloudformation_stays_in_sync_and_under_inline_limit(self):
        builder = _load_builder()
        code_bytes = len(builder.STACK_LIFECYCLE_CODE.encode("utf-8"))
        self.assertLessEqual(code_bytes, builder.MAX_INLINE_BYTES)

        sam_text = (ROOT / "cloud/template.yaml").read_text(encoding="utf-8")
        expected_cfn = builder.generate_cloudformation_yaml(sam_text)
        actual_cfn = (ROOT / "cloud/cloudformation.yaml").read_text(encoding="utf-8")
        self.assertEqual(actual_cfn, expected_cfn)

        # Must have zero local CodeUri references left
        self.assertNotIn("CodeUri: src/", actual_cfn)
        # Must use index.lambda_handler on the inline lifecycle function
        self.assertIn("Handler: index.lambda_handler", actual_cfn)
        # Outputs must contain ONLY the 5 streamlined user-facing entries (no internal tables/ARNs/PENDING)
        outputs_section = actual_cfn.split("\nOutputs:\n", 1)[1]
        output_keys = [
            line.strip().rstrip(":")
            for line in outputs_section.splitlines()
            if line.startswith("  ") and not line.startswith("    ") and line.strip().endswith(":")
        ]
        self.assertEqual(output_keys, ["AdminAiConfigUrl", "EventsBucketName", "Step1", "Step2", "Step3"])
        self.assertIn("HomeDeviceUser:", actual_cfn)
        self.assertIn("Spam/Junk", outputs_section)
        self.assertIn("credential", outputs_section)
        self.assertNotIn("S3 bucket", builder.CFN_OUTPUTS_BLOCK)
        self.assertNotIn("access key", builder.CFN_OUTPUTS_BLOCK.lower())

    def test_lifecycle_create_confirmed_syncs_all_functions_and_sends_welcome_email(self):
        builder = _load_builder()
        ns = _load_inline_lifecycle(builder.STACK_LIFECYCLE_CODE)

        lmb = MagicMock()
        s3 = MagicMock()
        ssm = MagicMock()
        sns = MagicMock()
        sns.list_subscriptions_by_topic.return_value = {
            "Subscriptions": [
                {
                    "Protocol": "email",
                    "Endpoint": "family@example.com",
                    "SubscriptionArn": "arn:aws:sns:ca-central-1:111122223333:topic:sub-123",
                }
            ]
        }

        repo_zip = _make_fake_repo_zip()
        cfn_responses = []
        welcome_msg = (
            "Welcome! Open https://example.com/prod/admin/ai\n"
            "Create your home box upload credential yourself so it is never shared in plain text."
        )

        event = {
            "RequestType": "Create",
            "ResponseURL": "https://cfn.example.com/callback",
            "ResourceProperties": {
                "SourceRepoUrl": "https://github.com/superafei/open-fall-guard",
                "SourceRef": "main",
                "EventsBucketName": "my-events-bucket",
                "AlertTopicArn": "arn:aws:sns:ca-central-1:111122223333:topic",
                "AlertEmail": "family@example.com",
                "WelcomeMessage": welcome_msg,
                "Functions": {
                    "verify": "fn-verify",
                    "ack": "fn-ack",
                    "config": "fn-config",
                    "escalate": "fn-escalate",
                    "heartbeat": "fn-heartbeat",
                },
            },
        }

        res = ns["handle_lifecycle"](
            event,
            None,
            clients=(lmb, s3, ssm, sns),
            opener=lambda req, timeout=45: _FakeHttpResp(repo_zip),
            responder=lambda ev, ctx, st, data=None, rsn="": cfn_responses.append((st, data, rsn)),
        )

        self.assertEqual(res["FunctionsUpdated"], "5")
        self.assertEqual(res["TemplatesSynced"], "3")
        self.assertEqual(res["WelcomeEmail"], "sent")
        self.assertEqual(lmb.update_function_code.call_count, 5)
        # Verify each uploaded Lambda zip contains app.py
        for call in lmb.update_function_code.call_args_list:
            zbytes = call.kwargs["ZipFile"]
            with zipfile.ZipFile(io.BytesIO(zbytes)) as zf:
                self.assertEqual(zf.namelist(), ["app.py"])
        # README.md excluded, 3 templates/rules synced
        self.assertEqual(s3.put_object.call_count, 3)
        uploaded_keys = {c.kwargs["Key"] for c in s3.put_object.call_args_list}
        self.assertNotIn("artifacts/README.md", uploaded_keys)
        self.assertIn("artifacts/templates/emails/fall_alert.html", uploaded_keys)
        self.assertIn("artifacts/rules/local_screening.json", uploaded_keys)

        # Welcome email published with credential note
        sns.publish.assert_called_once()
        self.assertIn("credential", sns.publish.call_args.kwargs["Message"])
        self.assertEqual(cfn_responses[0][0], "SUCCESS")

    def test_lifecycle_create_pending_email_succeeds_with_clear_pending_status(self):
        builder = _load_builder()
        ns = _load_inline_lifecycle(builder.STACK_LIFECYCLE_CODE)

        lmb, s3, ssm, sns = MagicMock(), MagicMock(), MagicMock(), MagicMock()
        sns.list_subscriptions_by_topic.return_value = {
            "Subscriptions": [
                {
                    "Protocol": "email",
                    "Endpoint": "family@example.com",
                    "SubscriptionArn": "PendingConfirmation",
                }
            ]
        }
        repo_zip = _make_fake_repo_zip()
        cfn_responses = []

        event = {
            "RequestType": "Create",
            "ResponseURL": "https://cfn.example.com/callback",
            "ResourceProperties": {
                "SourceRepoUrl": "https://github.com/superafei/open-fall-guard",
                "SourceRef": "main",
                "EventsBucketName": "my-events-bucket",
                "AlertTopicArn": "arn:aws:sns:ca-central-1:111122223333:topic",
                "AlertEmail": "family@example.com",
                "WelcomeMessage": "Welcome!",
                "Functions": {"verify": "fn-v", "ack": "fn-a", "config": "fn-c", "escalate": "fn-e", "heartbeat": "fn-h"},
            },
        }
        res = ns["handle_lifecycle"](
            event,
            None,
            clients=(lmb, s3, ssm, sns),
            opener=lambda req, timeout=45: _FakeHttpResp(repo_zip),
            responder=lambda ev, ctx, st, data=None, rsn="": cfn_responses.append((st, data, rsn)),
        )
        self.assertEqual(cfn_responses[0][0], "SUCCESS")
        self.assertEqual(res["WelcomeEmail"], "not_confirmed_yet")
        sns.publish.assert_not_called()

    def test_lifecycle_delete_empties_storage_and_removes_ssm_params(self):
        builder = _load_builder()
        ns = _load_inline_lifecycle(builder.STACK_LIFECYCLE_CODE)

        lmb, s3, ssm, sns, iam = MagicMock(), MagicMock(), MagicMock(), MagicMock(), MagicMock()
        # Simulate paginated S3 objects
        s3.list_objects_v2.side_effect = [
            {"Contents": [{"Key": "events/lr/1.jpg"}, {"Key": "artifacts/templates/alerts/fall_alert.txt"}], "NextContinuationToken": "t2"},
            {"Contents": [{"Key": "events/lr/2.jpg"}]},
        ]
        # Simulate 12 SSM parameters under /openfallguard (requires 2 delete_parameters batches of 10 + 2)
        ssm.get_parameters_by_path.return_value = {
            "Parameters": [{"Name": f"/openfallguard/p{i}"} for i in range(12)]
        }
        # Simulate 1 user-created credential on HomeDeviceUser that must be deleted before CFN removes the IAM user
        iam.list_access_keys.return_value = {
            "AccessKeyMetadata": [{"AccessKeyId": "AKIAEXAMPLE123456789"}]
        }

        cfn_responses = []
        event = {
            "RequestType": "Delete",
            "ResponseURL": "https://cfn.example.com/callback",
            "ResourceProperties": {
                "EventsBucketName": "my-events-bucket",
                "HomeBoxUserName": "open-fall-guard-HomeDeviceUser-ABC",
            },
        }
        res = ns["handle_lifecycle"](
            event,
            None,
            clients=(lmb, s3, ssm, sns, iam),
            responder=lambda ev, ctx, st, data=None, rsn="": cfn_responses.append((st, data, rsn)),
        )
        self.assertEqual(res["status"], "deleted")
        self.assertEqual(cfn_responses[0][0], "SUCCESS")
        s3.delete_objects.assert_called_once()
        deleted_keys = [o["Key"] for o in s3.delete_objects.call_args.kwargs["Delete"]["Objects"]]
        self.assertEqual(deleted_keys, ["events/lr/1.jpg", "artifacts/templates/alerts/fall_alert.txt", "events/lr/2.jpg"])
        self.assertEqual(ssm.delete_parameters.call_count, 2)
        self.assertEqual(len(ssm.delete_parameters.call_args_list[0].kwargs["Names"]), 10)
        self.assertEqual(len(ssm.delete_parameters.call_args_list[1].kwargs["Names"]), 2)
        iam.list_access_keys.assert_called_once_with(UserName="open-fall-guard-HomeDeviceUser-ABC")
        iam.delete_access_key.assert_called_once_with(
            UserName="open-fall-guard-HomeDeviceUser-ABC",
            AccessKeyId="AKIAEXAMPLE123456789",
        )

    def test_httpapi_attached_lambdas_do_not_cycle_on_ack_http_api(self):
        """Guard against SAM HttpApi <-> Lambda circular dependencies."""
        import re

        for rel_path in ("cloud/template.yaml", "cloud/cloudformation.yaml"):
            text = (ROOT / rel_path).read_text(encoding="utf-8")
            for fn_name in ("AckFunction", "ConfigFunction", "HeartbeatFunction"):
                m = re.search(
                    rf"^  {fn_name}:\n(.*?)(?=^  [A-Za-z0-9]+:\n|^Outputs:\n|\Z)",
                    text,
                    flags=re.MULTILINE | re.DOTALL,
                )
                self.assertIsNotNone(m, f"{fn_name} missing in {rel_path}")
                block = m.group(1)
                before_events = block.split("\n      Events:\n", 1)[0]
                self.assertNotIn(
                    "AckHttpApi",
                    before_events,
                    f"{fn_name} in {rel_path} must not reference AckHttpApi outside Events (causes CFN cycle)",
                )

    def test_builder_supports_tag_pinned_source_ref_and_custom_output(self):
        import tempfile

        builder = _load_builder()
        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "openfallguard-cloudformation.yaml"
            rc = builder.main(["--source-ref", "v0.1.0", "--output", str(out_file)])
            self.assertEqual(rc, 0)
            rendered = out_file.read_text(encoding="utf-8")
            self.assertIn("  SourceRef:\n    Type: String\n    Default: v0.1.0\n", rendered)
            # Check --check passes on the matching file
            self.assertEqual(builder.main(["--check", "--source-ref", "v0.1.0", "--output", str(out_file)]), 0)


if __name__ == "__main__":
    unittest.main()
