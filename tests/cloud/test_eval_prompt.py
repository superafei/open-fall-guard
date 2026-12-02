import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("eval_prompt", ROOT / "scripts" / "eval_prompt.py")
eval_prompt = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(eval_prompt)


class TestEvalPrompt(unittest.TestCase):
    def test_detect_image_mime_from_magic_bytes_and_extensions(self):
        self.assertEqual(eval_prompt.detect_image_mime(Path("a.jpg"), b"\x89PNG\r\n\x1a\n123"), "image/png")
        self.assertEqual(eval_prompt.detect_image_mime(Path("a.png"), b"\xff\xd8\xff\xe0123"), "image/jpeg")
        self.assertEqual(eval_prompt.detect_image_mime(Path("a.bin"), b"RIFF0000WEBP123"), "image/webp")
        self.assertEqual(eval_prompt.detect_image_mime(Path("a.webp"), b"unknown"), "image/webp")

    def test_parse_json_verdict_supports_reason_first_and_markdown_fences(self):
        raw = '```json\n{"reason": "Person lying motionless on tile floor", "is_fall": true, "confidence": 0.91}\n```'
        v = eval_prompt.parse_json_verdict(raw)
        self.assertTrue(v["is_fall"])
        self.assertAlmostEqual(v["confidence"], 0.91)
        self.assertEqual(v["reason"], "Person lying motionless on tile floor")

    def test_run_evaluation_computes_flip_rate_recall_fnr_fpr_and_multiformat(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pos_dir = root / "pos"
            neg_dir = root / "neg"
            ref_dir = root / "refs"
            pos_dir.mkdir()
            neg_dir.mkdir()
            ref_dir.mkdir()

            (pos_dir / "fall_1.jpg").write_bytes(b"\xff\xd8\xff\xe0fakejpg")
            (neg_dir / "pushup_1.png").write_bytes(b"\x89PNG\r\n\x1a\nfakepng")
            (neg_dir / "sofa_1.webp").write_bytes(b"RIFF0000WEBPfake")
            (ref_dir / "fp_ref.png").write_bytes(b"\x89PNG\r\n\x1a\nrefpng")

            samples = eval_prompt.discover_eval_samples(dataset_dir=str(root))
            self.assertEqual(len(samples), 3)

            # Sequence of 3 runs x 3 images:
            # 1) fall_1.jpg (pos): 3/3 alert -> STABLE, TP=3
            # 2) pushup_1.png (neg): 1/3 alert, 2/3 ok -> FLAKY!, FP=1, TN=2
            # 3) sofa_1.webp (neg): 0/3 alert -> STABLE, TN=3
            responses = [
                {"reason": "On floor", "is_fall": True, "confidence": 0.92},
                {"reason": "On floor", "is_fall": True, "confidence": 0.90},
                {"reason": "On floor", "is_fall": True, "confidence": 0.95},
                {"reason": "Looks like fall", "is_fall": True, "confidence": 0.80},
                {"reason": "Doing push-up", "is_fall": False, "confidence": 0.85},
                {"reason": "Plank pose", "is_fall": False, "confidence": 0.88},
                {"reason": "On sofa", "is_fall": False, "confidence": 0.96},
                {"reason": "On sofa", "is_fall": False, "confidence": 0.97},
                {"reason": "On sofa", "is_fall": False, "confidence": 0.98},
            ]
            seen_mimes = []

            def fake_http(url, body, content_type, headers=None):
                payload = json.loads(body.decode("utf-8"))
                user_blocks = payload["messages"][1]["content"]
                img_urls = [b["image_url"]["url"] for b in user_blocks if b.get("type") == "image_url"]
                # Last image is the sample; first image is the reference
                self.assertEqual(len(img_urls), 2)
                seen_mimes.append(img_urls[-1].split(";", 1)[0])
                verdict = responses.pop(0)
                return 200, json.dumps({"choices": [{"message": {"content": json.dumps(verdict)}}]})

            res = eval_prompt.run_evaluation(
                samples=samples,
                base_url="https://api.example.com/v1",
                model_id="test-vision",
                api_key="sk-never-printed",
                system_prompt="Return JSON",
                runs=3,
                min_confidence=0.75,
                delay_seconds=0.0,
                fp_ref_paths=[ref_dir / "fp_ref.png"],
                http_request=fake_http,
            )

            m = res["metrics"]
            self.assertEqual(m["total_images"], 3)
            self.assertEqual(m["flipped_images"], 1)
            self.assertAlmostEqual(m["flip_rate"], round(1 / 3, 4))
            self.assertAlmostEqual(m["recall"], 1.0)
            self.assertAlmostEqual(m["fnr"], 0.0)
            self.assertAlmostEqual(m["fpr"], round(1 / 6, 4))
            self.assertEqual(seen_mimes[0], "data:image/jpeg")
            self.assertEqual(seen_mimes[3], "data:image/png")
            self.assertEqual(seen_mimes[6], "data:image/webp")

            report_text = eval_prompt.format_report(res)
            self.assertIn("FLAKY!", report_text)
            self.assertIn("STABLE", report_text)
            self.assertNotIn("sk-never-printed", report_text)


if __name__ == "__main__":
    unittest.main()
