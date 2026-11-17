"""Test quét file gói: bỏ voice artifact và mọi mục nằm trong thư mục tạm có dấu chấm."""
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content.package_paths import scan_package_relpaths  # noqa: E402


class ScanPackageRelpathsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = pathlib.Path(self.tmp.name) / "vn-0001"
        self.directory.mkdir()

    def write(self, relpath: str, data: bytes = b"x") -> None:
        path = self.directory / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def test_skips_voice_artifacts_and_dot_directories(self):
        self.write("script.yaml")
        self.write("captions/youtube.txt")
        for name in ("voice.request", "voice.done", "voice.failed", "voice.json"):
            self.write(name)
        self.write("voice/sentence-01.wav")
        self.write(".voice-work-abc/sentence-01.wav")
        self.write(".render-work-xyz/video.tmp")
        self.write(".hidden-file")
        self.write("nested/.cache/blob")
        self.write("manifest.json")

        relpaths = scan_package_relpaths(self.directory)

        self.assertEqual(relpaths, ["captions/youtube.txt", "script.yaml"])

    def test_skips_the_director_artifacts(self):
        """T070 slice 2: scene_plan.json/director.json là artifact, không vào package_hash."""
        self.write("script.yaml")
        self.write("render.request")
        self.write("scene_plan.json")
        self.write("director.json")

        self.assertEqual(
            scan_package_relpaths(self.directory),
            ["render.request", "script.yaml"],
        )

    def test_director_artifacts_do_not_change_the_manifest_files(self):
        import package as package_module  # noqa: PLC0415

        root = self.directory.parent
        self.write("script.yaml", b"version: 1\n")
        before = package_module.collect_file_hashes(
            root, self.directory.name, scan_package_relpaths(self.directory)
        )
        self.write("scene_plan.json", b'{"scenes": []}')
        self.write("director.json", b'{"status": "ok"}')
        for name in (
            "composition.pre-director.html",
            "scene_plan.pre-director.json",
            "render.request.pre-director",
        ):
            self.write(name, b"old")
        after = package_module.collect_file_hashes(
            root, self.directory.name, scan_package_relpaths(self.directory)
        )
        self.assertEqual(before, after)
        self.assertEqual(package_module.compute_package_hash(before),
                         package_module.compute_package_hash(after))

    def test_keeps_regular_nested_files(self):
        self.write("captions/x.txt")
        self.write("assets/anh.jpg")

        self.assertEqual(
            scan_package_relpaths(self.directory),
            ["assets/anh.jpg", "captions/x.txt"],
        )


if __name__ == "__main__":
    unittest.main()
