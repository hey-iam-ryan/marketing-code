"""Tests for the deterministic, project-owned Lottie subset in the kit."""
import hashlib
import json
import re
import subprocess
import unittest

from tests import support

import static_check
import worker as worker_module

KIT = support.VIDEO_FACTORY / "kit"
EMBEDDED_PREFIX = worker_module.KIT_EMBEDDED_PREFIX


def source_digest(path) -> str:
    """SHA-256 của file nguồn, bỏ dòng dữ liệu do build image nhúng vào runner."""
    data = path.read_bytes()
    if data.startswith(EMBEDDED_PREFIX):
        newline = data.find(b"\n")
        data = b"" if newline == -1 else data[newline + 1:]
    return hashlib.sha256(data).hexdigest()


def manifest_entries() -> dict[str, dict[str, str]]:
    manifest = json.loads((KIT / "asset-manifest.json").read_text(encoding="utf-8"))
    return {item["path"]: item for item in manifest["assets"]}


class LottieKitTest(unittest.TestCase):
    def test_animation_is_a_single_linear_lottie_shape_layer(self):
        animation = json.loads(
            (KIT / "animations" / "mood-sparkle.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(animation["layers"]), 1)
        layer = animation["layers"][0]
        self.assertEqual(len(layer["shapes"]), 1)
        shape_group = layer["shapes"][0]
        self.assertEqual(shape_group["ty"], "gr")
        self.assertEqual(
            {item["ty"] for item in shape_group["it"]},
            {"sr", "fl", "tr"},
        )

        for property_name in ("o", "r", "s"):
            keyframes = layer["ks"][property_name]["k"]
            for keyframe in keyframes[:-1]:
                self.assertEqual(keyframe["o"]["y"], keyframe["o"]["x"])
                self.assertEqual(keyframe["i"]["y"], keyframe["i"]["x"])

    def test_runner_is_seekable_and_has_no_wall_clock_or_network_api(self):
        source = (KIT / "lottie-runner.js").read_text(encoding="utf-8")
        forbidden = re.compile(
            r"Date\.now|Math\.random|requestAnimationFrame|setInterval|setTimeout|"
            r"\bfetch\s*\(|XMLHttpRequest",
            re.IGNORECASE,
        )
        self.assertIsNone(forbidden.search(source))
        self.assertIn("window.__VIDEO_FACTORY_LOTTIE_DATA__", source)
        self.assertIn('"kit/animations/mood-sparkle.json"', source)

    def test_build_and_shipped_runner_share_the_worker_embedded_contract(self):
        prefix = worker_module.KIT_EMBEDDED_PREFIX.decode("utf-8")
        build = (KIT / "build-lottie-runner.js").read_text(encoding="utf-8")
        runner = (KIT / "lottie-runner.js").read_text(encoding="utf-8")

        build_prefix = re.search(
            r'const embeddedPrefix = Buffer\.from\("([^"]+)", "utf8"\);', build
        )
        self.assertIsNotNone(build_prefix, "build script must declare the embedded prefix")
        self.assertEqual(build_prefix.group(1), prefix)
        self.assertIn(prefix.split(" = ", 1)[0], runner)

        build_key = re.search(r'const assetPath = "([^"]+)";', build)
        runner_key = re.search(r'var animationPath = "([^"]+)";', runner)
        self.assertIsNotNone(build_key, "build script must declare the embedded key")
        self.assertIsNotNone(runner_key, "runner must declare the embedded key")
        self.assertEqual(build_key.group(1), runner_key.group(1))
        self.assertEqual(build_key.group(1), static_check.TRUSTED_LOTTIE_ANIMATION)
        self.assertIn(build_key.group(1), manifest_entries())

    def test_asset_manifest_has_source_and_license_for_character_and_runner(self):
        entries = manifest_entries()
        self.assertEqual(
            entries["kit/characters/peep-37.svg"]["license"], "CC0 1.0 Universal"
        )
        self.assertEqual(entries["kit/lottie-runner.js"]["license"], "Project-authored")
        self.assertEqual(
            entries["kit/animations/mood-sparkle.json"]["license"], "Project-authored"
        )
        self.assertTrue((KIT / "licenses" / "OPEN_PEEPS-CC0-1.0.txt").is_file())

    def test_manifest_checksums_match_the_committed_sources(self):
        for path, entry in manifest_entries().items():
            with self.subTest(path=path):
                source = support.VIDEO_FACTORY / path
                if not source.is_file():
                    # Hình Open Peeps chỉ có trong image build; Dockerfile ghim hash.
                    continue
                self.assertEqual(source_digest(source), entry["source_sha256"])

    def test_dockerfile_pins_the_downloaded_artwork_and_its_license(self):
        dockerfile = (support.VIDEO_FACTORY / "Dockerfile").read_text(encoding="utf-8")
        entry = manifest_entries()["kit/characters/peep-37.svg"]
        self.assertIn(entry["source_sha256"], dockerfile)
        self.assertIn(entry["version"].removeprefix("asset revision "), dockerfile)
        license_sha256 = source_digest(KIT / "licenses" / "OPEN_PEEPS-CC0-1.0.txt")
        self.assertIn(license_sha256, dockerfile)
        self.assertIn("${OPEN_PEEPS_ASSET_REVISION}_peep-37.svg", dockerfile)

    def test_downloaded_artwork_is_not_committed(self):
        try:
            tracked = subprocess.run(
                ["git", "ls-files", "--", "services/video-factory/kit/characters"],
                cwd=support.REPO_ROOT,
                check=True,
                capture_output=True,
                text=True,
            ).stdout
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("git không khả dụng để kiểm tra file đã commit")
        self.assertEqual(tracked.strip(), "")


if __name__ == "__main__":
    unittest.main()
