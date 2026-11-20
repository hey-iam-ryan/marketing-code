"""Test QA gói bằng code: mỗi luật có ca đạt và ca trượt, probe giả (T034)."""
import json
import pathlib
import sys
import tempfile
import types
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content.captions import (  # noqa: E402
    TELEGRAM_FILE,
    X_FILE,
    YOUTUBE_FILE,
    audio_credit_lines,
)
from content.package_qa import (  # noqa: E402
    MAX_SHORT_SECONDS,
    SUBTITLE_COVERAGE_TOLERANCE_SECONDS,
    TARGET_HEIGHT,
    TARGET_WIDTH,
    VideoFacts,
    check_ai_disclosure,
    check_aspect,
    check_assets,
    check_audio,
    check_audio_credits,
    check_captions,
    check_clip_length,
    check_duration,
    check_subtitles,
    check_third_party,
    ffprobe_video,
    parse_ffprobe_payload,
    run_qa,
    srt_end_seconds,
)
from content.text_pipeline import load_repo_tools  # noqa: E402

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
CONTENT_ID = "vn-0001"
DISCLOSURE = {
    "synthetic_voice": True,
    "synthetic_images": False,
    "label": "Giọng đọc tạo bằng AI",
}


def facts(
    *,
    duration=30.0,
    width=TARGET_WIDTH,
    height=TARGET_HEIGHT,
    has_video=True,
    has_audio=True,
):
    return VideoFacts(
        duration_s=duration,
        width=width,
        height=height,
        has_video=has_video,
        has_audio=has_audio,
    )


def scene(scene_id, duration, visual_type, *, narration="Lời kể đè lên hình."):
    visual = {"type": visual_type, "description": "Mô tả cảnh"}
    if visual_type in {"stock", "news_image", "news_clip"}:
        visual["asset"] = {"source": "https://nguon.example/a", "license": "cc-by"}
    return {
        "id": scene_id,
        "duration_s": duration,
        "narration": narration,
        "visual": visual,
    }


def script_doc(scenes=None, disclosure=None):
    return {
        "version": 1,
        "video": {
            "id": CONTENT_ID,
            "title": "Một chuyện có thật",
            "hook": "Hóa ra lại khác.",
            "channel": "vn",
            "format": "short",
            "frame": "giai-thich",
            "unique_value": "Góc nhìn riêng",
            "ai_disclosure": dict(disclosure or DISCLOSURE),
        },
        "scenes": scenes
        or [
            scene("s1", 4, "text_card"),
            scene("s2", 3, "stock"),
            scene("s3", 3, "timeline_code"),
        ],
    }


def report(
    scenes=None,
    assets=None,
    video_file="video.mp4",
    subtitles="captions.srt",
    disclosure=None,
):
    data = {
        "video": {"file": video_file},
        "subtitles": {"file": subtitles},
        "scenes": scenes or [],
        "assets": assets if assets is not None else [],
    }
    if disclosure is not None:
        data["ai_disclosure"] = dict(disclosure)
    return data


def manifest(disclosure=None):
    return {
        "version": 1,
        "content_id": CONTENT_ID,
        "channel": "vn",
        "format": "short",
        "state": "script_approved",
        "files": {},
        "ai_disclosure": dict(disclosure or DISCLOSURE),
        "brand_guard": {},
        "targets": ["youtube"],
    }


def captions(x="Một đoạn ngắn cho X."):
    return {
        YOUTUBE_FILE: "Tiêu đề ngắn\n\nMô tả ngắn cho video.\n\n#bietthem #chuyenla\n",
        TELEGRAM_FILE: "Một đoạn ngắn cho Telegram.\n",
        X_FILE: f"{x}\n",
    }


def srt_body(last_end_seconds):
    minutes, seconds = divmod(int(last_end_seconds), 60)
    return (
        "1\n"
        f"00:00:00,000 --> 00:{minutes:02d}:{seconds:02d},000\n"
        "Lời phụ đề.\n"
    )


class QaRuleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scene_script = load_repo_tools(REPO_ROOT).scene_script

    def test_duration_pass_and_fail(self):
        self.assertEqual(check_duration(facts(duration=110)), [])
        self.assertEqual(check_duration(facts(duration=180)), [])
        self.assertEqual(len(check_duration(facts(duration=180.01))), 1)
        self.assertEqual(len(check_duration(facts(duration=181))), 1)
        self.assertEqual(check_duration(facts(duration=MAX_SHORT_SECONDS)), [])
        self.assertEqual(len(check_duration(facts(duration=MAX_SHORT_SECONDS + 0.1))), 1)
        self.assertEqual(len(check_duration(None, probe_error="thiếu ffprobe")), 1)
        self.assertEqual(len(check_duration(facts(duration=None))), 1)

    def test_duration_allows_three_minute_shorts(self):
        self.assertEqual(MAX_SHORT_SECONDS, 180.0)
        self.assertEqual(check_duration(facts(duration=116.167)), [])
        self.assertEqual(check_duration(facts(duration=180.0)), [])
        findings = check_duration(facts(duration=181.0))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].code, "QA-DURATION")
        self.assertIn("tối đa 180 giây", findings[0].message)

    def test_aspect_pass_and_fail(self):
        self.assertEqual(check_aspect(facts()), [])
        self.assertEqual(len(check_aspect(facts(width=1920, height=1080))), 1)
        self.assertEqual(len(check_aspect(facts(width=1079))), 1)
        self.assertEqual(len(check_aspect(None)), 1)

    def test_audio_pass_and_fail(self):
        self.assertEqual(check_audio(facts(has_audio=True)), [])
        self.assertEqual(len(check_audio(facts(has_audio=False))), 1)
        self.assertEqual(len(check_audio(None)), 1)

    def test_subtitles_pass_fail_and_tolerance(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = pathlib.Path(tmp)
            (directory / "captions.srt").write_text(
                srt_body(30 - SUBTITLE_COVERAGE_TOLERANCE_SECONDS), encoding="utf-8"
            )
            self.assertEqual(check_subtitles(directory, facts(duration=30)), [])
            (directory / "captions.srt").write_text(srt_body(20), encoding="utf-8")
            self.assertEqual(len(check_subtitles(directory, facts(duration=30))), 1)
            (directory / "captions.srt").write_text("không phải SRT", encoding="utf-8")
            self.assertEqual(len(check_subtitles(directory, facts(duration=30))), 1)
            (directory / "captions.srt").unlink()
            self.assertEqual(len(check_subtitles(directory, facts(duration=30))), 1)

    def test_srt_end_seconds_reads_all_cue_ends(self):
        text = "1\n00:00:01,500 --> 00:00:02,250\nA\n\n2\n00:00:03.000 --> 00:00:04.750\nB\n"
        self.assertEqual(srt_end_seconds(text), 4.75)

    def test_third_party_pass_and_fail(self):
        passing = script_doc(
            [scene("s1", 4, "stock"), scene("s2", 6, "text_card")]
        )
        failing = script_doc(
            [scene("s1", 6, "stock"), scene("s2", 4, "text_card")]
        )
        self.assertEqual(check_third_party(self.scene_script, passing, report()), [])
        self.assertEqual(len(check_third_party(self.scene_script, failing, report())), 1)

    def test_third_party_uses_rendered_durations_from_report(self):
        doc = script_doc([scene("s1", 2, "stock"), scene("s2", 8, "text_card")])
        self.assertEqual(check_third_party(self.scene_script, doc, report()), [])
        rendered = report(scenes=[{"id": "s1", "duration_s": 20.0}])
        self.assertEqual(len(check_third_party(self.scene_script, doc, rendered)), 1)

    def test_clip_length_pass_and_fail(self):
        passing = script_doc([scene("s1", 5, "news_clip"), scene("s2", 5, "text_card")])
        failing = script_doc([scene("s1", 6, "news_clip"), scene("s2", 6, "text_card")])
        self.assertEqual(check_clip_length(self.scene_script, passing, report()), [])
        self.assertEqual(len(check_clip_length(self.scene_script, failing, report())), 1)

    def test_normalized_license_delegates_to_scene_script(self):
        from content.package_qa import normalized_license

        calls = []

        class FakeSceneScript:
            LICENSES = {"cc-by"}

            @staticmethod
            def _license_key(value):
                calls.append(value)
                return "cc-by"

        self.assertEqual(normalized_license(FakeSceneScript, "CC BY 4.0"), "cc-by")
        self.assertEqual(calls, ["CC BY 4.0"])

    def test_assets_pass_and_fail(self):
        good = report(
            assets=[{"file": "a.jpg", "source": "https://nguon.example/a", "license": "cc-by"}]
        )
        alias = report(
            assets=[{"file": "a.jpg", "source": "https://nguon.example/a", "license": "CC BY 4.0"}]
        )
        missing_source = report(assets=[{"license": "cc-by"}])
        bad_license = report(
            assets=[{"source": "https://nguon.example/a", "license": "all-rights-reserved"}]
        )
        self.assertEqual(check_assets(self.scene_script, good), [])
        self.assertEqual(check_assets(self.scene_script, alias), [])
        self.assertEqual(len(check_assets(self.scene_script, missing_source)), 1)
        self.assertEqual(len(check_assets(self.scene_script, bad_license)), 1)
        self.assertEqual(len(check_assets(self.scene_script, {"assets": "sai"})), 1)

    def test_audio_files_share_asset_license_qa(self):
        good = report()
        good["audio"] = {
            "files": [
                {
                    "file": "music/track.wav",
                    "source": "https://audio.example/track",
                    "license": "CC0-1.0",
                }
            ]
        }
        unknown_license = report()
        unknown_license["audio"] = {
            "files": [
                {
                    "file": "effects/whoosh.wav",
                    "source": "https://audio.example/whoosh",
                    "license": "All rights reserved",
                }
            ]
        }
        malformed = report()
        malformed["audio"] = {"files": "not-a-list"}

        self.assertEqual(check_assets(self.scene_script, good), [])
        invalid = check_assets(self.scene_script, unknown_license)
        self.assertEqual(len(invalid), 1)
        self.assertIn("$.audio.files[0].license", invalid[0].message)
        self.assertEqual(len(check_assets(self.scene_script, malformed)), 1)

    def test_audio_credit_metadata_is_required_for_cc_by_and_cc_by_sa(self):
        entry = {
            "kind": "music",
            "file": "music/calm.ogg",
            "source": "https://commons.wikimedia.org/wiki/File:Calm",
            "license": "CC BY-SA 4.0",
            "title": "Calm",
        }
        report_doc = report()
        report_doc["audio"] = {"files": [entry]}
        present = captions()
        credit = audio_credit_lines(
            [dict(entry, attribution="An Artist")]
        )[0]
        present[YOUTUBE_FILE] = (
            "Tiêu đề ngắn\n\nMô tả ngắn cho video.\n\n"
            f"{credit}\n\n#bietthem #chuyenla\n"
        )
        present[TELEGRAM_FILE] = f"Một đoạn ngắn cho Telegram.\n\n{credit}\n"

        missing = check_audio_credits(report_doc, captions=present)
        self.assertEqual([finding.code for finding in missing], ["QA-AUDIO-CREDIT"])
        self.assertIn("attribution", missing[0].message)

        no_title = check_audio_credits(
            {
                "audio": {
                    "files": [dict(entry, attribution="An Artist", title="")]
                }
            },
            captions=present,
        )
        self.assertEqual([finding.code for finding in no_title], ["QA-AUDIO-CREDIT"])
        self.assertIn("title", no_title[0].message)

        self.assertEqual(
            check_audio_credits(
                {"audio": {"files": [dict(entry, attribution="An Artist")]}},
                captions=present,
            ),
            [],
        )

    def test_audio_credits_are_required_for_cc_by_and_cc_by_sa_only(self):
        entry = {
            "kind": "music",
            "file": "music/calm.ogg",
            "source": "https://commons.wikimedia.org/wiki/File:Calm",
            "license": "cc-by",
            "license_name": "CC BY 4.0",
            "title": "Calm",
            "attribution": "An Artist",
        }
        credit = audio_credit_lines([entry])[0]
        report_doc = report()
        report_doc["audio"] = {"files": [entry]}
        missing = captions()
        present = captions()
        present[YOUTUBE_FILE] = (
            "Tiêu đề ngắn\n\nMô tả ngắn cho video.\n\n"
            f"{credit}\n\n#bietthem #chuyenla\n"
        )
        present[TELEGRAM_FILE] = f"Một đoạn ngắn cho Telegram.\n\n{credit}\n"
        cc0 = dict(entry, license="CC0-1.0", license_name="CC0")

        failed = check_audio_credits(report_doc, captions=missing)
        self.assertEqual([finding.code for finding in failed], ["QA-AUDIO-CREDIT"])
        self.assertIn(credit, failed[0].message)
        self.assertEqual(check_audio_credits(report_doc, captions=present), [])
        youtube_only = captions()
        youtube_only[YOUTUBE_FILE] = (
            "Tiêu đề ngắn\n\nMô tả ngắn cho video.\n\n"
            f"{credit}\n\n#bietthem #chuyenla\n"
        )
        telegram_missing = check_audio_credits(report_doc, captions=youtube_only)
        self.assertEqual([finding.code for finding in telegram_missing], ["QA-AUDIO-CREDIT"])
        self.assertIn(TELEGRAM_FILE, telegram_missing[0].message)
        self.assertEqual(
            check_audio_credits(
                {"audio": {"files": [cc0]}}, captions=missing
            ),
            [],
        )

    def test_captions_pass_and_fail(self):
        self.assertEqual(check_captions(captions()), [])
        self.assertEqual(len(check_captions(captions(x="từ " * 200))), 1)
        long_title = captions()
        long_title[YOUTUBE_FILE] = "t" * 101 + "\n\nMô tả"
        self.assertEqual(len(check_captions(long_title)), 1)
        long_description = captions()
        long_description[YOUTUBE_FILE] = "Tiêu đề\n\n" + "t" * 5001
        self.assertEqual(len(check_captions(long_description)), 1)
        missing = captions()
        del missing[YOUTUBE_FILE]
        self.assertEqual(len(check_captions(missing)), 1)
        long_telegram = captions()
        long_telegram[TELEGRAM_FILE] = "từ " * 3000
        self.assertEqual(len(check_captions(long_telegram)), 1)

    def test_ai_disclosure_pass_and_fail(self):
        doc = script_doc()
        self.assertEqual(check_ai_disclosure(doc, manifest()), [])
        wrong_voice = dict(DISCLOSURE, synthetic_voice=False)
        self.assertEqual(len(check_ai_disclosure(doc, manifest(wrong_voice))), 1)
        wrong_label = dict(DISCLOSURE, label="Nhãn khác")
        self.assertEqual(len(check_ai_disclosure(doc, manifest(wrong_label))), 1)
        self.assertEqual(len(check_ai_disclosure({}, manifest())), 1)

    def test_report_true_script_false_fails(self):
        disclosure = {"synthetic_voice": False, "synthetic_images": False, "label": ""}
        doc = script_doc(disclosure=disclosure)
        findings = check_ai_disclosure(
            doc,
            manifest(disclosure),
            report(disclosure={"synthetic_voice": True, "synthetic_images": False}),
        )
        self.assertTrue(any(item.level == "error" for item in findings))
        self.assertIn("synthetic_voice", findings[0].message)

    def test_report_and_script_true_with_label_pass(self):
        doc = script_doc(disclosure={"synthetic_voice": True, "synthetic_images": True,
                                     "label": "Giọng và hình tạo bằng AI"})
        self.assertEqual(
            check_ai_disclosure(
                doc,
                manifest({"synthetic_voice": True, "synthetic_images": True,
                          "label": "Giọng và hình tạo bằng AI"}),
                report(disclosure={"synthetic_voice": True, "synthetic_images": True}),
            ),
            [],
        )

    def test_missing_report_disclosure_is_only_a_warning(self):
        findings = check_ai_disclosure(script_doc(), manifest(), report())
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].level, "warning")
        self.assertEqual(findings[0].code, "QA-AI-DISCLOSURE")

    def test_true_flags_require_non_empty_label(self):
        disclosure = {"synthetic_voice": True, "synthetic_images": False}
        findings = check_ai_disclosure(
            script_doc(disclosure=disclosure),
            manifest(disclosure),
            report(disclosure=disclosure),
        )
        self.assertTrue(any("label" in item.message for item in findings))


class RunQaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scene_script = load_repo_tools(REPO_ROOT).scene_script

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.directory = pathlib.Path(self.tmp.name)
        (self.directory / "video.mp4").write_bytes(b"fake-video")
        (self.directory / "captions.srt").write_text(srt_body(29.5), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_gate(self, *, probe=None, script=None, report_doc=None, caption_map=None):
        return run_qa(
            content_id=CONTENT_ID,
            package_dir=self.directory,
            script_doc=script if script is not None else script_doc(),
            report=report_doc if report_doc is not None else report(disclosure=DISCLOSURE),
            manifest=manifest(),
            scene_script=self.scene_script,
            probe=probe if probe is not None else (lambda path: facts()),
            captions=caption_map if caption_map is not None else captions(),
        )

    def test_all_rules_pass(self):
        result = self.run_gate()
        self.assertTrue(result.ok, result.findings)
        self.assertEqual(result.findings, ())
        self.assertEqual(result.facts.duration_s, 30.0)
        self.assertEqual(len(result.rules), 10)

    def test_cc_by_audio_without_credit_fails_gate(self):
        report_doc = report(disclosure=DISCLOSURE)
        report_doc["audio"] = {
            "files": [
                {
                    "kind": "music",
                    "file": "music/calm.ogg",
                    "source": "https://commons.wikimedia.org/wiki/File:Calm",
                    "license": "CC BY 4.0",
                    "title": "Calm",
                    "attribution": "An Artist",
                }
            ]
        }

        result = self.run_gate(report_doc=report_doc)

        self.assertFalse(result.ok)
        self.assertEqual([item.code for item in result.errors], ["QA-AUDIO-CREDIT"])

    def test_cc_by_audio_with_credit_passes_gate(self):
        entry = {
            "kind": "music",
            "file": "music/calm.ogg",
            "source": "https://commons.wikimedia.org/wiki/File:Calm",
            "license": "CC BY 4.0",
            "title": "Calm",
            "attribution": "An Artist",
        }
        credit = audio_credit_lines([entry])[0]
        caption_map = captions()
        caption_map[YOUTUBE_FILE] = (
            "Tiêu đề ngắn\n\nMô tả ngắn cho video.\n\n"
            f"{credit}\n\n#bietthem #chuyenla\n"
        )
        caption_map[TELEGRAM_FILE] = f"Một đoạn ngắn cho Telegram.\n\n{credit}\n"
        report_doc = report(disclosure=DISCLOSURE)
        report_doc["audio"] = {"files": [entry]}

        result = self.run_gate(report_doc=report_doc, caption_map=caption_map)

        self.assertTrue(result.ok, result.findings)

    def test_any_rule_failure_fails_gate(self):
        result = self.run_gate(probe=lambda path: facts(has_audio=False))
        self.assertFalse(result.ok)
        self.assertEqual([item.code for item in result.errors], ["QA-AUDIO"])

    def test_probe_error_fails_closed(self):
        def broken(path):
            raise ValueError("probe hỏng")

        with self.assertRaises(ValueError):
            self.run_gate(probe=broken)

        def probe_error(path):
            from content.package_qa import ProbeError

            raise ProbeError("không chạy được ffprobe")

        result = self.run_gate(probe=probe_error)
        self.assertFalse(result.ok)
        self.assertEqual(len(result.errors), 4)

    def test_missing_video_fails_closed(self):
        (self.directory / "video.mp4").unlink()
        result = self.run_gate()
        self.assertFalse(result.ok)
        self.assertEqual(len(result.errors), 4)

    def test_report_can_point_to_other_video_file(self):
        (self.directory / "final.mp4").write_bytes(b"fake-video")
        (self.directory / "video.mp4").unlink()
        result = self.run_gate(report_doc=report(video_file="final.mp4"))
        self.assertTrue(result.ok, result.findings)

    def test_ai_disclosure_manifest_mismatch_fails_gate(self):
        result = run_qa(
            content_id=CONTENT_ID,
            package_dir=self.directory,
            script_doc=script_doc(),
            report=report(),
            manifest=manifest(dict(DISCLOSURE, synthetic_images=True)),
            scene_script=self.scene_script,
            probe=lambda path: facts(),
            captions=captions(),
        )
        self.assertFalse(result.ok)
        self.assertEqual([item.code for item in result.errors], ["QA-AI-DISCLOSURE"])

    def test_symlinked_subtitle_is_refused(self):
        outside = pathlib.Path(self.tmp.name) / "outside.srt"
        outside.write_text(srt_body(29.5), encoding="utf-8")
        (self.directory / "captions.srt").unlink()
        (self.directory / "captions.srt").symlink_to(outside)
        result = self.run_gate()
        self.assertFalse(result.ok)
        self.assertIn("QA-SUBTITLES", [item.code for item in result.errors])


class FfprobeTest(unittest.TestCase):
    def test_parse_payload(self):
        facts_value = parse_ffprobe_payload(
            {
                "streams": [
                    {"codec_type": "video", "width": 1080, "height": 1920},
                    {"codec_type": "audio"},
                ],
                "format": {"duration": "12.5"},
            }
        )
        self.assertEqual(facts_value.duration_s, 12.5)
        self.assertEqual((facts_value.width, facts_value.height), (1080, 1920))
        self.assertTrue(facts_value.has_video)
        self.assertTrue(facts_value.has_audio)

    def test_parse_payload_swaps_rotated_video(self):
        facts_value = parse_ffprobe_payload(
            {"streams": [{"codec_type": "video", "width": 1920, "height": 1080, "rotation": 90}]}
        )
        self.assertEqual((facts_value.width, facts_value.height), (1080, 1920))

    def test_injectable_runner_uses_no_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = pathlib.Path(tmp) / "video.mp4"
            video.write_bytes(b"fake")
            calls = []

            def runner(args, **kwargs):
                calls.append((args, kwargs))
                return types.SimpleNamespace(
                    returncode=0,
                    stdout=json.dumps(
                        {
                            "streams": [
                                {"codec_type": "video", "width": 1080, "height": 1920},
                                {"codec_type": "audio"},
                            ],
                            "format": {"duration": "9.0"},
                        }
                    ).encode("utf-8"),
                    stderr=b"",
                )

            result = ffprobe_video(video, runner=runner)
            self.assertEqual(result.duration_s, 9.0)
            args, kwargs = calls[0]
            self.assertIsInstance(args, list)
            self.assertNotIn("shell", kwargs)
            self.assertEqual(kwargs.get("timeout"), 30.0)

    def test_missing_file_and_bad_json_are_probe_errors(self):
        from content.package_qa import ProbeError

        with tempfile.TemporaryDirectory() as tmp:
            video = pathlib.Path(tmp) / "video.mp4"
            with self.assertRaises(ProbeError):
                ffprobe_video(video)
            video.write_bytes(b"fake")

            def bad_runner(args, **kwargs):
                return types.SimpleNamespace(returncode=0, stdout=b"not-json", stderr=b"")

            with self.assertRaises(ProbeError):
                ffprobe_video(video, runner=bad_runner)
