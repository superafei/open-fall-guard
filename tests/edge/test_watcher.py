import importlib.util
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[2]


def _load_local_module():
    spec = importlib.util.spec_from_file_location("edge_python_app", ROOT / "edge/python/app.py")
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
                    b"AWS_ACCESS_KEY_ID=\r\n"
                    b"DEVICE_ID=from-dotenv-should-not-override\r\n"
                )
                os.environ.pop("AWS_ACCESS_KEY_ID", None)
                count = local_app.load_dotenv_file(env_file)
                self.assertEqual(count, 3)
                self.assertNotIn("AWS_ACCESS_KEY_ID", os.environ)
                self.assertEqual(os.environ["S3_BUCKET"], "my-fall-bucket")
                self.assertEqual(os.environ["RTSP_URL"], "rtsp://user:p=ss@192.168.1.50:554/stream1")
                self.assertEqual(os.environ["HEARTBEAT_API_KEY"], "hb-secret-123")
                self.assertEqual(os.environ["DEVICE_ID"], "already-set-in-shell")
        finally:
            os.environ.clear()
            os.environ.update(env_backup)

    def test_parse_yolo_onnx_output_yolov10_end_to_end_and_aspect_ratio(self):
        # Simulate [1, 4, 6] end-to-end YOLOv10 output in 640x640 letterbox space (orig 720x1280, ratio=0.5, pad=(0, 140))
        raw = [[
            # Horizontal person (lying down): width=240, height=100 -> w/h = 2.40
            [100.0, 240.0, 340.0, 340.0, 0.88, 0.0],
            # Standing person: width=60, height=180 -> w/h = 0.33
            [400.0, 180.0, 460.0, 360.0, 0.92, 0.0],
            # Dog (class 16) lying down -> must be ignored
            [50.0, 300.0, 300.0, 380.0, 0.95, 16.0],
            # Low confidence person -> must be ignored
            [10.0, 200.0, 250.0, 260.0, 0.20, 0.0],
        ]]
        dets = local_app.parse_yolo_onnx_output(
            raw,
            orig_shape=(720, 1280),
            input_shape=(640, 640),
            ratio=0.5,
            pad=(0.0, 140.0),
            conf_threshold=0.45,
        )
        self.assertEqual(len(dets), 2)
        # Sorted by confidence descending: standing (0.92) then lying (0.88)
        self.assertAlmostEqual(dets[0]["conf"], 0.92, places=2)
        self.assertAlmostEqual(dets[0]["aspect_ratio"], 60.0 / 180.0, places=2)
        self.assertAlmostEqual(dets[1]["conf"], 0.88, places=2)
        self.assertAlmostEqual(dets[1]["aspect_ratio"], 2.4, places=2)
        # Coordinates mapped back to original 1280x720 image
        self.assertEqual(dets[1]["xyxy"], (200.0, 200.0, 680.0, 400.0))

        self.assertTrue(local_app.has_horizontal_person(dets, 1.15))
        self.assertFalse(local_app.has_horizontal_person([dets[0]], 1.15))

    def test_parse_yolo_onnx_output_yolov8_raw_layout_with_nms(self):
        # Simulate [1, 6, 8] raw anchor output (4+C < N, matching real [1, 84, 8400] YOLOv8/11 ONNX)
        # Anchor 0 & 1 are overlapping horizontal persons (should NMS down to higher conf 0.91)
        # Anchor 2 is class 1 (bicycle) -> ignored
        # Anchors 3..7 are low confidence background -> ignored
        anchors = [
            [300.0, 300.0, 200.0, 100.0, 0.91, 0.05],
            [305.0, 302.0, 198.0, 98.0, 0.72, 0.04],
            [100.0, 100.0, 150.0, 80.0, 0.50, 0.85],
            [400.0, 400.0, 180.0, 90.0, 0.30, 0.01],
            [200.0, 200.0, 50.0, 50.0, 0.05, 0.02],
            [220.0, 220.0, 50.0, 50.0, 0.03, 0.01],
            [240.0, 240.0, 50.0, 50.0, 0.02, 0.01],
            [260.0, 260.0, 50.0, 50.0, 0.01, 0.01],
        ]
        # Transpose to [1, 6, 8] matching Ultralytics YOLOv8/11 ONNX shape [1, 4+C, N]
        transposed = [[[anchors[n][r] for n in range(len(anchors))] for r in range(6)]]
        dets = local_app.parse_yolo_onnx_output(
            transposed,
            orig_shape=(640, 640),
            input_shape=(640, 640),
            ratio=1.0,
            pad=(0.0, 0.0),
            conf_threshold=0.45,
            iou_threshold=0.45,
        )
        self.assertEqual(len(dets), 1)
        self.assertAlmostEqual(dets[0]["conf"], 0.91, places=2)
        self.assertAlmostEqual(dets[0]["aspect_ratio"], 2.0, places=2)
        self.assertTrue(local_app.has_horizontal_person(dets, 1.15))

    def test_ensure_onnx_model_downloads_atomically_reuses_and_rejects_pt(self):
        import io
        import tempfile

        with self.assertRaises(ValueError):
            local_app.ensure_onnx_model("yolo11n.pt")

        downloads = []

        class _FakeStream:
            def __init__(self, payload: bytes):
                self._buf = io.BytesIO(payload)

            def read(self, n=-1):
                return self._buf.read(n)

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        def fake_opener(req, timeout=60.0):
            downloads.append(req.full_url)
            return _FakeStream(b"ONNX_FAKE_MODEL_BYTES")

        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "yolov10n.onnx"
            # First call downloads atomically
            out1 = local_app.ensure_onnx_model(str(target), model_url="https://example.com/model.onnx", opener=fake_opener)
            self.assertEqual(out1, target)
            self.assertEqual(target.read_bytes(), b"ONNX_FAKE_MODEL_BYTES")
            self.assertEqual(len(downloads), 1)
            self.assertFalse(target.with_suffix(".onnx.part").exists())

            # Second call reuses existing file without downloading
            out2 = local_app.ensure_onnx_model(str(target), model_url="https://example.com/model.onnx", opener=fake_opener)
            self.assertEqual(out2, target)
            self.assertEqual(len(downloads), 1)

    def test_dwell_tracker_tolerates_brief_jitter_and_resets_after_grace(self):
        tracker = local_app.DwellTracker(dwell_seconds=3.0, grace_seconds=1.0, cooldown_seconds=30.0)
        # Isolated brief blip at t=0.3s followed by >1.0s standing must reset and NOT trigger
        self.assertEqual(tracker.update(0.3, True), (False, 0.0))
        self.assertEqual(tracker.update(0.6, False)[0], False)
        self.assertEqual(tracker.update(1.5, False), (False, 0.0))  # >1.0s grace -> reset

        # Real 3.5s fall with brief 1-frame dips at t=5.4s and t=7.4s (<=1.0s grace) -> triggers at t=7.7s
        sequence = [
            (4.5, True),
            (4.8, True),
            (5.1, True),
            (5.4, False),  # 0.3s dip within 1.0s grace
            (5.8, True),
            (6.1, True),
            (6.4, True),
            (6.7, True),
            (7.0, True),
            (7.4, False),  # 0.4s dip within 1.0s grace
            (7.7, True),   # 3.2s >= 3.0s -> TRIGGER!
            (8.0, True),   # cooldown active -> no immediate re-trigger
        ]
        triggers = []
        for ts, horiz in sequence:
            fired, _ = tracker.update(ts, horiz)
            if fired:
                triggers.append(ts)
        self.assertEqual(triggers, [7.7])

    def test_save_debug_trigger_writes_burst_files(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            saved = local_app.save_debug_trigger(tmpdir, "clip_trig1_t7.7s", [b"f1", b"f2", b"f3"])
            self.assertEqual(len(saved), 3)
            self.assertEqual([p.name for p in saved], ["clip_trig1_t7.7s_1.jpg", "clip_trig1_t7.7s_2.jpg", "clip_trig1_t7.7s_3.jpg"])
            self.assertEqual(saved[2].read_bytes(), b"f3")

    def test_artifact_screening_rules_stay_in_sync_and_support_device_and_env_overrides(self):
        import json
        import os
        import tempfile

        # 1. Checked-in artifacts/rules/local_screening.json defaults must match DEFAULT_SCREENING_RULES 1:1
        artifact_rules_path = ROOT / "artifacts" / "rules" / "local_screening.json"
        self.assertTrue(artifact_rules_path.is_file())
        parsed = json.loads(artifact_rules_path.read_text(encoding="utf-8"))
        self.assertEqual(parsed["defaults"], local_app.DEFAULT_SCREENING_RULES)

        # 2. Precedence: env var > device override > file defaults > built-in defaults
        env_backup = os.environ.copy()
        try:
            for k in (
                "DEVICE_ID",
                "RULES_FILE",
                "YOLO_CONF_THRESHOLD",
                "ASPECT_RATIO_THRESHOLD",
                "DWELL_SECONDS",
                "DWELL_GRACE_SECONDS",
            ):
                os.environ.pop(k, None)

            with tempfile.TemporaryDirectory() as tmpdir:
                rules_file = Path(tmpdir) / "local_screening.json"
                rules_file.write_text(
                    json.dumps(
                        {
                            "defaults": {"conf_threshold": 0.35, "dwell_seconds": 4.0},
                            "devices": {"bedroom-01": {"aspect_ratio_threshold": 1.30, "dwell_seconds": 5.0}},
                        }
                    ),
                    encoding="utf-8",
                )
                os.environ["DEVICE_ID"] = "bedroom-01"
                os.environ["YOLO_CONF_THRESHOLD"] = "0.25"  # env overrides file default (0.35)
                cfg = local_app.load_config(dotenv_path=Path(tmpdir) / "nonexistent.env", rules_path=rules_file)
                self.assertAlmostEqual(cfg["conf_threshold"], 0.25)
                self.assertAlmostEqual(cfg["aspect_ratio_threshold"], 1.30)
                self.assertAlmostEqual(cfg["dwell_seconds"], 5.0)
                self.assertAlmostEqual(cfg["dwell_grace_seconds"], 1.0)  # falls back to built-in

                # 3. Missing rules file falls back cleanly to built-in defaults (standalone Docker)
                os.environ.pop("YOLO_CONF_THRESHOLD", None)
                cfg_fallback = local_app.load_config(
                    dotenv_path=Path(tmpdir) / "nonexistent.env",
                    rules_path=Path(tmpdir) / "missing.json",
                )
                self.assertEqual(cfg_fallback["rules_source"], "builtin")
                self.assertAlmostEqual(cfg_fallback["conf_threshold"], local_app.DEFAULT_SCREENING_RULES["conf_threshold"])
        finally:
            os.environ.clear()
            os.environ.update(env_backup)


if __name__ == "__main__":
    unittest.main()
