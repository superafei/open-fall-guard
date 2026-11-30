import importlib.util
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[2]


def _load_local_module():
    spec = importlib.util.spec_from_file_location("local_app", ROOT / "local/app.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


local_app = _load_local_module()


class _FakeHttpResponse:
    def __init__(self, status=200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestHomeBoxWatcher(unittest.TestCase):
    def test_select_burst_frames_picks_chronological_spaced_frames(self):
        history = [
            (96.0, b"f_96"),
            (97.0, b"f_97"),
            (97.5, b"f_97_5"),
            (98.5, b"f_98_5"),
            (99.5, b"f_99_5"),
        ]
        selected = local_app.select_burst_frames(
            history,
            latest_ts=100.0,
            latest_jpeg=b"f_100",
            burst_frames=3,
            burst_interval_seconds=1.5,
        )
        # Targets: 97.0, 98.5, 100.0
        self.assertEqual(selected, [b"f_97", b"f_98_5", b"f_100"])

    def test_select_burst_frames_single_or_empty_history(self):
        self.assertEqual(
            local_app.select_burst_frames([], latest_ts=10.0, latest_jpeg=b"only", burst_frames=3),
            [b"only"],
        )
        self.assertEqual(
            local_app.select_burst_frames([(8.0, b"old")], latest_ts=10.0, latest_jpeg=b"now", burst_frames=1),
            [b"now"],
        )

    def test_upload_burst_uploads_earlier_jpeg_before_final_jpg_trigger(self):
        s3 = MagicMock()
        keys = local_app.upload_burst(
            s3,
            bucket="my-bucket",
            device_id="lr-1",
            jpeg_frames=[b"img1", b"img2", b"img3"],
            burst_interval_seconds=1.5,
            ts=1700,
        )
        self.assertEqual(
            keys,
            ["events/lr-1/1700_1.jpeg", "events/lr-1/1700_2.jpeg", "events/lr-1/1700_3.jpg"],
        )
        self.assertEqual(s3.put_object.call_count, 3)

        # Earlier frames use .jpeg (no S3 .jpg trigger), final frame uses .jpg with burst-keys metadata
        calls = s3.put_object.call_args_list
        self.assertEqual(calls[0].kwargs["Key"], "events/lr-1/1700_1.jpeg")
        self.assertEqual(calls[1].kwargs["Key"], "events/lr-1/1700_2.jpeg")
        self.assertEqual(calls[2].kwargs["Key"], "events/lr-1/1700_3.jpg")
        self.assertEqual(
            calls[2].kwargs["Metadata"],
            {
                "burst-keys": "events/lr-1/1700_1.jpeg,events/lr-1/1700_2.jpeg",
                "burst-interval-seconds": "1.5",
            },
        )

    def test_upload_burst_single_frame_stays_backward_compatible(self):
        s3 = MagicMock()
        keys = local_app.upload_burst(s3, bucket="my-bucket", device_id="lr-1", jpeg_frames=[b"img1"], ts=1700)
        self.assertEqual(keys, ["events/lr-1/1700.jpg"])
        s3.put_object.assert_called_once()
        self.assertNotIn("Metadata", s3.put_object.call_args.kwargs)

    def test_send_heartbeat_sends_header_and_handles_failure(self):
        captured = {}

        def fake_opener(req, timeout=5.0):
            captured["url"] = req.full_url
            captured["method"] = req.get_method()
            captured["key"] = req.get_header("X-heartbeat-key")
            return _FakeHttpResponse(status=200)

        ok = local_app.send_heartbeat(
            "https://api.example.com/prod/heartbeat",
            "secret-hb-key",
            "lr-1",
            opener=fake_opener,
        )
        self.assertTrue(ok)
        self.assertEqual(captured["url"], "https://api.example.com/prod/heartbeat/lr-1")
        self.assertEqual(captured["method"], "POST")
        self.assertEqual(captured["key"], "secret-hb-key")

        # Network errors must not raise
        def failing_opener(req, timeout=5.0):
            raise OSError("network down")

        self.assertFalse(
            local_app.send_heartbeat("https://api.example.com/prod/heartbeat", "secret-hb-key", "lr-1", opener=failing_opener)
        )

    def test_mask_rtsp_url_hides_credentials(self):
        self.assertEqual(
            local_app.mask_rtsp_url("rtsp://admin:SuperSecret@192.168.1.50:554/stream1"),
            "rtsp://***@192.168.1.50:554/stream1",
        )
        self.assertEqual(local_app.mask_rtsp_url("0"), "0")

    def test_load_dotenv_file_handles_bom_quotes_and_preserves_existing_env(self):
        import os
        import tempfile

        env_backup = os.environ.copy()
        try:
            os.environ["DEVICE_ID"] = "already-set-in-shell"
            os.environ.pop("S3_BUCKET", None)
            os.environ.pop("RTSP_URL", None)
            os.environ.pop("HEARTBEAT_API_KEY", None)

            with tempfile.TemporaryDirectory() as tmpdir:
                env_file = Path(tmpdir) / ".env"
                # Include UTF-8 BOM (Windows Notepad), CRLF, comments, quotes, export prefix, and '=' in value
                env_file.write_bytes(
                    b"\xef\xbb\xbf# Comment line\r\n"
                    b"\r\n"
                    b"S3_BUCKET=my-fall-bucket\r\n"
                    b'RTSP_URL="rtsp://user:p=ss@192.168.1.50:554/stream1"\r\n'
                    b"export HEARTBEAT_API_KEY='hb-secret-123'\r\n"
                    b"DEVICE_ID=from-dotenv-should-not-override\r\n"
                )
                count = local_app.load_dotenv_file(env_file)
                self.assertEqual(count, 3)
                self.assertEqual(os.environ["S3_BUCKET"], "my-fall-bucket")
                self.assertEqual(os.environ["RTSP_URL"], "rtsp://user:p=ss@192.168.1.50:554/stream1")
                self.assertEqual(os.environ["HEARTBEAT_API_KEY"], "hb-secret-123")
                self.assertEqual(os.environ["DEVICE_ID"], "already-set-in-shell")
        finally:
            os.environ.clear()
            os.environ.update(env_backup)


if __name__ == "__main__":
    unittest.main()
