"""Test tài nguyên nhân vật/Lottie: manifest, khoá build, checker, kit và report."""
import hashlib
import json
import pathlib
import re
import tempfile
import unittest

from tests import support

import check_media
import illustrations
import presets
import static_check
from scene_gate import load_scene_script
from worker import RenderWorker

KIT = support.VIDEO_FACTORY / "kit"
MANIFEST_PATH = KIT / "media-manifest.json"
DOCKERFILE = support.VIDEO_FACTORY / "Dockerfile"
CHARACTER_SCENE = KIT / "scenes" / "character-reaction.html"
STYLES = KIT / "styles.css"
SCRIPT = support.script_doc()
DURATIONS = support.planned_durations(SCRIPT)
ASSETS = ["assets/s2-news.jpg"]


def load_manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def codes(findings):
    return [finding.code for finding in findings]


def shell(body: str) -> str:
    return presets.build_shell(
        support.scene_section("s1", 4, 0)
        + "\n"
        + support.scene_section("s2", 5, 4, body),
        9,
    )


class ManifestTest(unittest.TestCase):
    def setUp(self):
        self.manifest = load_manifest()
        self.sources = {source["id"]: source for source in self.manifest["sources"]}

    def test_sources_are_pinned_and_licensed(self):
        self.assertEqual(self.manifest["version"], 1)
        self.assertGreaterEqual(len(self.sources), 3)
        for source in self.manifest["sources"]:
            with self.subTest(source=source["id"]):
                for key in (
                    "name",
                    "url",
                    "revision",
                    "license",
                    "license_path",
                    "license_url",
                    "license_file",
                    "license_sha256",
                    "attribution",
                ):
                    self.assertTrue(source.get(key), f"thiếu {key}")
                self.assertRegex(source["revision"], r"^[0-9a-f]{40}$")
                self.assertRegex(source["license_sha256"], r"^[0-9a-f]{64}$")
                self.assertIn(source["revision"], source["license_url"])
                self.assertTrue(source["license_file"].startswith("kit/illustrations/licenses/"))
                self.assertTrue(source["license_url"].startswith("https://raw.githubusercontent.com/"))

    def test_files_are_covered_by_a_source_and_pinned(self):
        seen = set()
        for item in self.manifest["files"]:
            with self.subTest(item=item.get("id")):
                for key in ("id", "kind", "css_class", "path", "source", "description", "use_when"):
                    self.assertTrue(item.get(key), f"thiếu {key}")
                self.assertNotIn(item["id"], seen)
                seen.add(item["id"])
                if item["source"] != illustrations.LOCAL_SOURCE:
                    self.assertIn(item["source"], self.sources)
                self.assertTrue(item["path"].startswith("kit/"))
                self.assertNotIn("..", pathlib.PurePosixPath(item["path"]).parts)
                if item["kind"] == "character":
                    self.assertTrue(item["path"].endswith(".svg"))
                    self.assertTrue(item["path"].startswith("kit/illustrations/"))
                elif item["kind"] == "reaction":
                    self.assertTrue(item["path"].endswith(".svg"))
                    self.assertTrue(item["path"].startswith("kit/illustrations/"))
                else:
                    self.assertEqual(item["kind"], "lottie")
                    self.assertTrue(item["path"].endswith(".json"))
                    self.assertTrue(item["path"].startswith("kit/animations/"))
                if item["source"] == "marketing-code":
                    self.assertNotIn("download_url", item)
                else:
                    self.assertRegex(item.get("download_url", ""), r"^https://")
                    self.assertIn(self.sources[item["source"]]["revision"], item["download_url"])
                    self.assertRegex(item.get("sha256", ""), r"^[0-9a-f]{64}$")

    def test_all_three_kinds_are_available(self):
        kinds = {item["kind"] for item in self.manifest["files"]}
        self.assertEqual(kinds, {"character", "reaction", "lottie"})
        characters = [item for item in self.manifest["files"] if item["kind"] == "character"]
        reactions = [item for item in self.manifest["files"] if item["kind"] == "reaction"]
        self.assertGreaterEqual(len(characters), 4)
        self.assertGreaterEqual(len(reactions), 3)

    def test_player_is_pinned_and_booted_locally(self):
        player = self.manifest["player"]
        dockerfile = DOCKERFILE.read_text(encoding="utf-8").replace(
            "${LOTTIE_WEB_COMMIT}", self.sources["lottie-web"]["revision"]
        )
        self.assertEqual(player["path"], "kit/vendor/lottie.min.js")
        self.assertEqual(player["source"], "lottie-web")
        self.assertIn(player["sha256"], dockerfile)
        self.assertIn(player["download_url"], dockerfile)
        self.assertEqual(player["boot"], "services/video-factory/lottie/boot.js")

    def test_dockerfile_downloads_every_pinned_file_and_licence(self):
        dockerfile = DOCKERFILE.read_text(encoding="utf-8")
        replacements = {
            "humaaans": ("${HUMAAANS_COMMIT}", self.sources["humaaans"]["revision"]),
            "openmoji": ("${OPENMOJI_COMMIT}", self.sources["openmoji"]["revision"]),
            "lottie-web": ("${LOTTIE_WEB_COMMIT}", self.sources["lottie-web"]["revision"]),
        }
        for _, (variable, revision) in replacements.items():
            dockerfile = dockerfile.replace(variable, revision)
        for item in self.manifest["files"]:
            if "download_url" not in item:
                continue
            with self.subTest(file=item["path"]):
                self.assertIn(item["download_url"], dockerfile)
                self.assertIn(item["sha256"], dockerfile)
        for source in self.manifest["sources"]:
            if source["id"] == "marketing-code":
                continue
            with self.subTest(licence=source["license_file"]):
                self.assertIn(source["license_url"], dockerfile)
                self.assertIn(source["license_sha256"], dockerfile)

    def test_repo_does_not_commit_downloaded_illustrations(self):
        self.assertEqual(list(KIT.rglob("*.svg")), [])
        self.assertFalse((KIT / "vendor" / "lottie.min.js").exists())
        self.assertFalse((KIT / "illustrations" / "licenses").exists())

    def test_lottie_animations_are_small_local_json(self):
        for item in self.manifest["files"]:
            if item["kind"] != "lottie":
                continue
            path = support.VIDEO_FACTORY / item["path"]
            with self.subTest(animation=item["id"]):
                self.assertTrue(path.is_file())
                self.assertLess(path.stat().st_size, 20_000)
                doc = json.loads(path.read_text(encoding="utf-8"))
                for key in ("v", "fr", "ip", "op", "w", "h", "layers"):
                    self.assertIn(key, doc)
                self.assertIsInstance(doc["layers"], list)
                self.assertTrue(doc["layers"])


class LottieStaticCheckTest(unittest.TestCase):
    def assert_allowed(self, body: str) -> None:
        findings = static_check.check_html(shell(body), [("s1", 4), ("s2", 5)])
        self.assertEqual(findings, [], msg=f"{body!r} -> {findings}")

    def assert_blocked(self, body: str, code: str) -> None:
        findings = static_check.check_html(shell(body), [("s1", 4), ("s2", 5)])
        self.assertIn(code, codes(findings), msg=f"{body!r} -> {findings}")

    def test_exact_player_path_is_allowed(self):
        for src in (
            "kit/vendor/lottie.min.js",
            "/opt/video-factory/kit/vendor/lottie.min.js",
        ):
            with self.subTest(src=src):
                self.assert_allowed(f'<script src="{src}"></script>')

    def test_other_scripts_are_blocked(self):
        self.assert_blocked('<script src="kit/vendor/other.js"></script>', "SCRIPT_NOT_ALLOWED")
        self.assert_blocked('<script src="kit/lottie.js"></script>', "SCRIPT_NOT_ALLOWED")
        self.assert_blocked(
            '<script src="https://cdn.example/lottie.min.js"></script>', "EXTERNAL_SCRIPT"
        )
        self.assert_blocked("<script>lottie.loadAnimation({})</script>", "SCRIPT_INLINE")

    def test_local_animation_json_is_allowed(self):
        self.assert_allowed(
            '<div class="lottie lottie--pulse" data-lottie="kit/animations/pulse-ring.json" '
            'data-lottie-loop data-lottie-speed="1"></div>'
        )
        self.assert_allowed(
            '<div data-lottie="/opt/video-factory/kit/animations/sparkle.json"></div>'
        )

    def test_remote_or_foreign_animation_json_is_blocked(self):
        for body in (
            '<div data-lottie="https://example.com/a.json"></div>',
            '<div data-lottie="//example.com/a.json"></div>',
            '<div data-lottie="assets/a.json"></div>',
            '<div data-lottie="kit/animations/../../a.json"></div>',
            '<div data-lottie="kit/animations/a.svg"></div>',
            '<div data-lottie=""></div>',
        ):
            with self.subTest(body=body):
                self.assert_blocked(body, "LOTTIE_SOURCE")

    def test_lottie_attributes_are_only_allowed_on_div(self):
        self.assert_blocked(
            '<img src="assets/ok.png" data-lottie="kit/animations/pulse-ring.json">',
            "ATTR_NOT_ALLOWED",
        )

    def test_lottie_loop_is_boolean_and_speed_is_positive(self):
        self.assert_blocked(
            '<div data-lottie="kit/animations/pulse-ring.json" data-lottie-loop="yes"></div>',
            "BOOLEAN_ATTR",
        )
        for value in ("0", "-1", "nan", "fast"):
            with self.subTest(value=value):
                self.assert_blocked(
                    f'<div data-lottie="kit/animations/pulse-ring.json" '
                    f'data-lottie-speed="{value}"></div>',
                    "LOTTIE_SPEED",
                )


class KitCharacterTest(unittest.TestCase):
    def test_character_scene_passes_checker(self):
        text = CHARACTER_SCENE.read_text(encoding="utf-8")
        scenes = static_check.extract_scenes(text)
        expected = [(scene.scene_id, scene.duration) for scene in scenes]
        self.assertEqual(static_check.check_html(text, expected), [])

    def test_character_scene_uses_manifest_files_and_the_bundled_player(self):
        text = CHARACTER_SCENE.read_text(encoding="utf-8")
        manifest = load_manifest()
        self.assertIn('class="character', text)
        self.assertIn("kit/illustrations/humaaans/", text)
        self.assertIn('data-lottie="kit/animations/', text)
        self.assertIn('<script src="kit/vendor/lottie.min.js"></script>', text)
        self.assertIn("scenes/character-reaction.html", text + (KIT / "README.md").read_text(encoding="utf-8"))
        paths = {item["path"] for item in manifest["files"]}
        for ref in re.findall(r'"(kit/(?:illustrations|animations)/[^"]+)"', text):
            self.assertIn(ref, paths)

    def test_css_recolours_characters_with_brand_tokens(self):
        css = STYLES.read_text(encoding="utf-8")
        for token in (".character", ".reaction", ".lottie"):
            self.assertIn(token, css)
        self.assertIn("var(--brand-accent)", css)
        self.assertIn("var(--brand-accent-2)", css)
        self.assertIn("hue-rotate(var(--char-hue", css)
        self.assertIn("--char-glow", css)


class MediaReportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_report_lists_used_illustrations_animations_and_player(self):
        body = (
            '<img class="character character--narrator" '
            'src="kit/illustrations/humaaans/standing-3.svg" alt="Người kể chuyện">'
            '<img class="reaction reaction--thinking" '
            'src="kit/illustrations/openmoji/1F914.svg" alt="Đang suy nghĩ">'
            '<div class="lottie lottie--pulse" data-lottie="kit/animations/pulse-ring.json"></div>'
            '<script src="kit/vendor/lottie.min.js"></script>'
        )
        html = presets.build_shell(
            support.scene_section("s1", 4, 0)
            + "\n"
            + support.scene_section("s2", 5, 4, body)
            + "\n"
            + support.scene_section("s3", 4, 9),
            13,
        )
        package = support.make_package(self.root / "packages", html=html)
        worker = RenderWorker(
            self.root / "packages",
            tts=support.RecordingTTS(SCRIPT, package / "tts"),
            renderer=support.FakeRenderer(),
            scene_script=load_scene_script(),
        )
        outcome = worker.run_once()
        self.assertTrue(outcome.ok, outcome.as_dict())
        report = json.loads((package / "report.json").read_text(encoding="utf-8"))
        items = report["illustrations"]
        by_id = {item["id"]: item for item in items}
        self.assertEqual(set(by_id), {"narrator", "thinking", "pulse-ring", "lottie-player"})
        narrator = by_id["narrator"]
        self.assertEqual(narrator["file"], "kit/illustrations/humaaans/standing-3.svg")
        self.assertEqual(narrator["kind"], "character")
        self.assertEqual(narrator["source"], "Humaaans")
        self.assertEqual(narrator["license"], "CC-BY-4.0")
        self.assertTrue(narrator["license_file"].endswith("humaaans-LICENSE.md"))
        self.assertTrue(narrator["attribution"])
        self.assertEqual(by_id["thinking"]["license"], "CC-BY-SA-4.0")
        self.assertEqual(by_id["pulse-ring"]["source"], "Marketing Code")
        self.assertEqual(by_id["pulse-ring"]["license"], "project-owned")
        self.assertEqual(by_id["lottie-player"]["kind"], "lottie-player")
        self.assertEqual(by_id["lottie-player"]["license"], "MIT")

    def test_report_omits_unused_media(self):
        html = presets.build_shell(
            support.scene_section("s1", 4, 0)
            + "\n"
            + support.scene_section("s2", 5, 4)
            + "\n"
            + support.scene_section("s3", 4, 9),
            13,
        )
        package = support.make_package(self.root / "packages", html=html)
        worker = RenderWorker(
            self.root / "packages",
            tts=support.RecordingTTS(SCRIPT, package / "tts"),
            renderer=support.FakeRenderer(),
            scene_script=load_scene_script(),
        )
        self.assertTrue(worker.run_once().ok)
        report = json.loads((package / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["illustrations"], [])


class CheckMediaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.kit = pathlib.Path(self.tmp.name) / "media-kit"
        (self.kit / "illustrations" / "licenses").mkdir(parents=True)
        (self.kit / "illustrations" / "humaaans").mkdir()
        (self.kit / "animations").mkdir()
        (self.kit / "vendor").mkdir()
        self.svg = self.kit / "illustrations" / "humaaans" / "standing-3.svg"
        self.svg.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")
        self.animation = self.kit / "animations" / "pulse-ring.json"
        self.animation.write_text(
            json.dumps({"v": "5.7.4", "fr": 30, "ip": 0, "op": 30, "w": 100, "h": 100, "layers": [{"ty": 4}]}),
            encoding="utf-8",
        )
        self.player = self.kit / "vendor" / "lottie.min.js"
        self.player.write_text(
            "/* lottie */ window.lottie = {}; document.querySelectorAll('[data-lottie]');",
            encoding="utf-8",
        )
        self.licence = self.kit / "illustrations" / "licenses" / "humaaans-LICENSE.md"
        self.licence.write_text("Attribution 4.0 International", encoding="utf-8")
        self.manifest = self.make_manifest()

    def tearDown(self):
        self.tmp.cleanup()

    def sha(self, path: pathlib.Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def make_manifest(self) -> dict:
        return {
            "version": 1,
            "sources": [
                {
                    "id": "humaaans",
                    "name": "Humaaans",
                    "url": "https://example.test/humaaans",
                    "revision": "a" * 40,
                    "license": "CC-BY-4.0",
                    "license_path": "LICENSE.md",
                    "license_url": "https://example.test/LICENSE.md",
                    "license_file": "kit/illustrations/licenses/humaaans-LICENSE.md",
                    "license_sha256": self.sha(self.licence),
                    "attribution": "Humaaans",
                },
                {
                    "id": "marketing-code",
                    "name": "Marketing Code",
                    "url": "https://example.test/marketing-code",
                    "revision": "b" * 40,
                    "license": "project-owned",
                    "license_path": "README.md",
                    "license_url": "https://example.test/README.md",
                    "license_file": "kit/illustrations/licenses/humaaans-LICENSE.md",
                    "license_sha256": self.sha(self.licence),
                    "attribution": "Marketing Code",
                },
            ],
            "files": [
                {
                    "id": "narrator",
                    "kind": "character",
                    "css_class": "character--narrator",
                    "path": "kit/illustrations/humaaans/standing-3.svg",
                    "source": "humaaans",
                    "description": "Người kể chuyện",
                    "use_when": "Mở đầu",
                    "download_url": "https://example.test/standing-3.svg",
                    "sha256": self.sha(self.svg),
                },
                {
                    "id": "pulse-ring",
                    "kind": "lottie",
                    "css_class": "lottie--pulse",
                    "path": "kit/animations/pulse-ring.json",
                    "source": "marketing-code",
                    "license": "project-owned",
                    "description": "Vòng sáng",
                    "use_when": "Nhấn khoảnh khắc",
                },
            ],
            "player": {
                "id": "lottie-player",
                "path": "kit/vendor/lottie.min.js",
                "source": "humaaans",
                "download_url": "https://example.test/lottie.min.js",
                "sha256": self.sha(self.player),
                "boot": "services/video-factory/lottie/boot.js",
            },
        }

    def write_manifest(self) -> None:
        (self.kit / "media-manifest.json").write_text(
            json.dumps(self.manifest), encoding="utf-8"
        )

    def test_valid_kit_passes(self):
        self.write_manifest()
        self.assertEqual(check_media.check_kit(self.kit), [])

    def test_missing_licence_file_is_reported(self):
        self.write_manifest()
        self.licence.unlink()
        problems = check_media.check_kit(self.kit)
        self.assertTrue(any("license" in problem.lower() or "giấy phép" in problem for problem in problems))

    def test_checksum_mismatch_is_reported(self):
        self.write_manifest()
        self.svg.write_text("<svg>changed</svg>", encoding="utf-8")
        problems = check_media.check_kit(self.kit)
        self.assertTrue(any("sha256" in problem for problem in problems))

    def test_invalid_lottie_json_is_reported(self):
        self.write_manifest()
        self.animation.write_text("{}", encoding="utf-8")
        problems = check_media.check_kit(self.kit)
        self.assertTrue(any("lottie" in problem.lower() or "layers" in problem for problem in problems))


class IllustrationsModuleTest(unittest.TestCase):
    def test_manifest_loads_from_the_kit_directory(self):
        manifest = illustrations.load_manifest(KIT)
        self.assertIn("files", manifest)
        self.assertIn("sources", manifest)

    def test_every_manifest_character_and_reaction_has_a_css_class(self):
        manifest = illustrations.load_manifest(KIT)
        css = STYLES.read_text(encoding="utf-8")
        for item in manifest["files"]:
            if item["kind"] in {"character", "reaction"}:
                with self.subTest(item=item["id"]):
                    self.assertIn(item["css_class"], css)


if __name__ == "__main__":
    unittest.main()
