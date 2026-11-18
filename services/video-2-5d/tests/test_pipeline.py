import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from video25d import final, package, run, shots, words  # noqa: E402


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.pkg = self.root / "vn-1"
        self.pkg.mkdir()
        (self.pkg / "voice").mkdir()
        (self.pkg / "script.yaml").write_text("scenes:\n  - id: s1\n    narration: Xin chào\n", encoding="utf-8")
        (self.pkg / "voice.json").write_text(json.dumps({"sentences": [{"scene_id": "s1", "text": "Xin chào", "file": "sentence-01.wav", "duration_s": 1}]}), encoding="utf-8")
        (self.pkg / "voice" / "sentence-01.wav").write_bytes(b"wave")
        self.addCleanup(self.tmp.cleanup)

    def test_reads_package(self):
        _, _, _, sentences = package.load(self.root, "vn-1")
        self.assertEqual(sentences[0]["duration_s"], 1)

    def test_captions_use_script_narration(self):
        manifest = json.loads((self.pkg / "voice.json").read_text(encoding="utf-8"))
        manifest["sentences"][0]["text"] = "khác"
        (self.pkg / "voice.json").write_text(json.dumps(manifest), encoding="utf-8")
        _, _, _, sentences = package.load(self.root, "vn-1")
        self.assertEqual(sentences[0]["text"], "Xin chào")

    def test_rejects_mismatched_sentence_counts(self):
        (self.pkg / "script.yaml").write_text("scenes:\n  - id: s1\n    narration: Xin chào. Tạm biệt.\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "sentence counts differ"):
            package.load(self.root, "vn-1")

    def test_rejects_symlink_and_traversal(self):
        (self.pkg / "voice" / "sentence-01.wav").unlink()
        (self.pkg / "voice" / "sentence-01.wav").symlink_to(self.root / "outside")
        with self.assertRaises(ValueError):
            package.load(self.root, "vn-1")
        with self.assertRaises(ValueError):
            package.checked_dir(self.root, "../outside")

    def test_rejects_scene_without_string_id(self):
        for scene in ("  - text\n", "  - [1, 2]\n", "  - id: [1]\n", "  - id: s1\n  - id: s1\n"):
            with self.subTest(scene=scene):
                (self.pkg / "script.yaml").write_text("scenes:\n" + scene, encoding="utf-8")
                with self.assertRaises(ValueError):
                    package.load(self.root, "vn-1")

    def test_rejects_sentence_that_is_not_mapping(self):
        for item in ("[1]", "null", '"Xin chào"'):
            with self.subTest(item=item):
                (self.pkg / "voice.json").write_text(json.dumps({"sentences": [json.loads(item)]}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    package.load(self.root, "vn-1")


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out_root = Path(self.tmp.name) / "out"
        self.out_root.mkdir()
        self.output = self.out_root / "vn-1"
        self.output.mkdir()

    def test_failure_removes_partial_output(self):
        def render():
            (self.output / "work" / "frames").mkdir(parents=True)
            (self.output / "work" / "frames" / "f_0001.png").write_bytes(b"png")
            (self.output / "words.json").write_text("[]", encoding="utf-8")
            raise RuntimeError("render failed")

        with self.assertRaisesRegex(RuntimeError, "render failed"):
            run.execute(self.output, self.out_root, render)
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.out_root.iterdir()), [])

    def test_success_keeps_results_and_removes_work_and_intermediates(self):
        def render():
            (self.output / "work" / "frames").mkdir(parents=True)
            for name in ("work/frames/f_0001.png", "picture.mp4", "captions.ass",
                         "video-2-5d.mp4", "report.json", "words.json"):
                (self.output / name).write_bytes(b"x")

        run.execute(self.output, self.out_root, render)
        self.assertEqual(sorted(path.name for path in self.output.iterdir()),
                         ["report.json", "video-2-5d.mp4", "words.json"])

    def test_refuses_to_follow_symlink_out_of_output(self):
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep", encoding="utf-8")
        (self.output / "work").symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "symlink"):
            run.discard_tree(self.output / "work", self.output)
        self.assertTrue((outside / "keep.txt").is_file())
        with self.assertRaisesRegex(ValueError, "outside output"):
            run.discard_tree(outside, self.output)


class TimingTests(unittest.TestCase):
    def test_alignment_preserves_script_and_interpolates_missing_word(self):
        result = words.align("Xin chào Việt Nam", 4, [
            {"word": "Xin", "start": 0.1, "end": .5},
            {"word": "Việt", "start": 2.1, "end": 2.6},
            {"word": "Nam", "start": 3, "end": 3.7},
        ])
        self.assertEqual([w["text"] for w in result], ["Xin", "chào", "Việt", "Nam"])
        self.assertEqual((result[1]["start"], result[1]["end"]), (.5, 2.1))

    def test_fallback_divides_time_and_keeps_accents(self):
        result = words.align("Đường phố", 2, [])
        self.assertEqual([(x["text"], x["start"], x["end"]) for x in result], [("Đường", 0, 1), ("phố", 1, 2)])

    def test_shots_are_deterministic_and_cover_duration(self):
        sentences = [{"scene_id": "s1", "duration_s": 5.0}]
        script = {"video": {"mood": "curious"}, "scenes": [{"id": "s1", "visual": {"type": "text_card", "on_screen_text": "Chào"}}]}
        result = shots.make(sentences, script, "vn-1")
        self.assertEqual(result, shots.make(sentences, script, "vn-1"))
        self.assertEqual(len(result), 3)
        self.assertEqual(result[0]["start"], 0)
        self.assertEqual(result[-1]["end"], 5)
        self.assertLess(result[1]["start"], 5 / 3)

    def test_short_sentences_do_not_create_negative_shots(self):
        sentences = [{"scene_id": "s1", "duration_s": .02} for _ in range(5)]
        script = {"video": {}, "scenes": [{"id": "s1", "visual": {}}]}
        result = shots.make(sentences, script, "vn-1")
        self.assertTrue(all(shot["end"] >= shot["start"] for shot in result))
        self.assertEqual(result[-1]["end"], .1)

    def test_captions_escape_ass_controls(self):
        output = final.captions([{"text": "{xin}", "start": 0, "end": .5}, {"text": "chào\\N", "start": .5, "end": 1}])
        self.assertIn("xin", output)
        self.assertIn("chàoN", output)
        self.assertNotIn("{xin}", output)
        self.assertEqual(output.count("Dialogue:"), 1)


if __name__ == "__main__":
    unittest.main()
