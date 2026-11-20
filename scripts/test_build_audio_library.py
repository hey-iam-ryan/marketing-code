"""Kiểm thử scripts/build-audio-library.py: dựng manifest audio từ Commons, không gọi mạng.

Chạy: python3 -m unittest discover -s scripts -p 'test_*.py'
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import pathlib
import sys
import tempfile
import unittest
import urllib.parse

SCRIPTS = pathlib.Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS.parent
SCRIPT = SCRIPTS / "build-audio-library.py"

sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(REPO_ROOT / "services" / "ops"))
sys.path.insert(0, str(REPO_ROOT / "services" / "video-factory"))

_spec = importlib.util.spec_from_file_location("build_audio_library", SCRIPT)
assert _spec is not None and _spec.loader is not None
build_audio_library = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = build_audio_library
_spec.loader.exec_module(build_audio_library)

import audio_mixer  # noqa: E402

MUSIC_ROLES = ("calm", "curious", "dramatic", "funny", "mysterious", "tense", "warm", "default")
EFFECT_ROLES = ("whoosh", "pop", "hit", "transition")


def full_catalog() -> dict:
    return {
        "version": 1,
        "checked": "2026-11-20",
        "music": [
            {"title": f"File:Music {role}.ogg", "role": role, "reason": "test track"}
            for role in MUSIC_ROLES
        ],
        "effects": [
            {"title": f"File:Effect {role}.ogg", "role": role, "reason": "test effect"}
            for role in EFFECT_ROLES
        ],
    }


def catalog_entries(catalog: dict):
    return [*catalog["music"], *catalog["effects"]]


def download_url(title: str, *, suffix: str = ".ogg", host: str = "upload.wikimedia.org") -> str:
    name = urllib.parse.quote(title.partition(":")[2].replace(" ", "_"), safe="")
    stem = name.rsplit(".", 1)[0] if "." in name else name
    return f"https://{host}/wikipedia/commons/0/00/{stem}{suffix}"


def commons_page(
    title: str,
    *,
    url: str | None = None,
    license_name: str = "CC BY 4.0",
    artist: str = "Test Artist",
    mime: str = "application/ogg",
    size: int | None = None,
    descriptionurl: str | None = None,
) -> dict:
    if url is None:
        url = download_url(title)
    if descriptionurl is None:
        descriptionurl = "https://commons.wikimedia.org/wiki/" + urllib.parse.quote(
            title.replace(" ", "_"), safe=":/"
        )
    info = {
        "url": url,
        "descriptionurl": descriptionurl,
        "mime": mime,
        "size": size if size is not None else 4096,
        "extmetadata": {
            "LicenseShortName": {"value": license_name},
            "Artist": {"value": artist},
        },
    }
    return {"title": title, "imageinfo": [info]}


def fake_pages(catalog: dict, *, overrides: dict[str, dict] | None = None) -> dict[str, dict]:
    pages = {entry["title"]: commons_page(entry["title"]) for entry in catalog_entries(catalog)}
    pages.update(overrides or {})
    return pages


def fake_files(pages: dict[str, dict], *, overrides: dict[str, bytes] | None = None) -> dict[str, bytes]:
    files = {
        page["imageinfo"][0]["url"]: b"OggS" + b"\x00" * 64
        for page in pages.values()
    }
    files.update(overrides or {})
    return files


class FakeTransport:
    """Transport giả: phục vụ Commons API theo tiêu đề và file tải theo URL."""

    def __init__(
        self,
        pages: dict[str, dict],
        files: dict[str, bytes],
        *,
        api_errors: set[str] | None = None,
        download_errors: set[str] | None = None,
    ):
        self.pages = pages
        self.files = files
        self.api_errors = api_errors or set()
        self.download_errors = download_errors or set()
        self.api_titles: list[str] = []
        self.downloads: list[str] = []

    def __call__(self, method, url, headers, data, timeout, max_bytes):  # noqa: ANN001
        parsed = urllib.parse.urlparse(url)
        if parsed.path.endswith("/w/api.php"):
            params = urllib.parse.parse_qs(parsed.query)
            title = params.get("titles", [""])[0]
            self.api_titles.append(title)
            if title in self.api_errors:
                raise RuntimeError("network down")
            page = self.pages.get(title) or {"title": title, "missing": True}
            return 200, json.dumps({"query": {"pages": [page]}}).encode("utf-8")
        self.downloads.append(url)
        if url in self.download_errors:
            raise RuntimeError("network down")
        blob = self.files.get(url)
        if blob is None:
            return 404, b"not found"
        return 200, blob


class BuildLibraryTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self.out = self.root / "library"

    def write_catalog(self, catalog: dict) -> pathlib.Path:
        path = self.root / "catalog.json"
        path.write_text(json.dumps(catalog), encoding="utf-8")
        return path

    def build(self, catalog: dict, transport: FakeTransport, **kwargs):
        path = self.write_catalog(catalog)
        return build_audio_library.build_library(
            build_audio_library.load_catalog(path),
            self.out,
            transport=transport,
            **kwargs,
        )

    def test_manifest_is_accepted_by_audio_mixer(self):
        catalog = full_catalog()
        pages = fake_pages(catalog)
        transport = FakeTransport(pages, fake_files(pages))

        result = self.build(catalog, transport)

        self.assertEqual([rejected.title for rejected in result.rejected], [])
        manifest = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], 1)
        self.assertEqual([entry["mood"] for entry in manifest["music"]], list(MUSIC_ROLES))
        self.assertEqual([entry["kind"] for entry in manifest["effects"]], list(EFFECT_ROLES))
        for entry in [*manifest["music"], *manifest["effects"]]:
            self.assertTrue(entry["source"].startswith("https://commons.wikimedia.org/wiki/File:"))
            self.assertTrue(entry["title"])
            self.assertTrue(entry["attribution"])
            self.assertTrue(entry["license_name"])
            self.assertEqual(len(entry["sha256"]), 64)
            self.assertTrue((self.out / entry["file"]).is_file())

        music, effects, warnings = audio_mixer._read_library(self.out)
        self.assertEqual(warnings, [])
        self.assertEqual([asset.category for asset in music], list(MUSIC_ROLES))
        self.assertEqual([asset.category for asset in effects], list(EFFECT_ROLES))
        for asset in [*music, *effects]:
            self.assertIn(asset.license, audio_mixer.AUDIO_LICENSES)

    def test_internet_metadata_is_sanitized_and_source_is_built_by_code(self):
        catalog = full_catalog()
        hostile = "evil by Bob https://evil.example @everyone #ad <b>bold</b> \u202e"
        catalog["music"][0]["title"] = f"File:{hostile}.ogg"
        title = catalog["music"][0]["title"]
        pages = fake_pages(
            catalog,
            overrides={
                title: commons_page(
                    title,
                    artist="Bob https://evil.example @everyone #ad <i>x</i>",
                    license_name="CC BY 4.0 see http://evil.example/x",
                    descriptionurl="https://evil.example/File:X",
                )
            },
        )
        transport = FakeTransport(pages, fake_files(pages))

        result = self.build(catalog, transport)

        self.assertEqual(result.rejected, ())
        manifest = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))
        calm = next(entry for entry in manifest["music"] if entry["mood"] == "calm")
        for field in ("title", "attribution", "license_name", "source"):
            value = calm[field]
            for banned in (
                "https://evil.example",
                "http://evil.example",
                "@everyone",
                "#ad",
                "<",
                ">",
                "\u202e",
            ):
                self.assertNotIn(banned, value, field)
        self.assertLessEqual(len(calm["title"]), 80)
        self.assertLessEqual(len(calm["attribution"]), 80)
        self.assertEqual(calm["license_name"], "CC BY 4.0")
        self.assertTrue(calm["source"].startswith("https://commons.wikimedia.org/wiki/File:"))

    def test_credit_metadata_is_capped_at_eighty_characters(self):
        catalog = full_catalog()
        catalog["music"][0]["title"] = "File:" + "t" * 200 + ".ogg"
        title = catalog["music"][0]["title"]
        pages = fake_pages(
            catalog,
            overrides={title: commons_page(title, artist="a" * 200)},
        )
        transport = FakeTransport(pages, fake_files(pages))

        result = self.build(catalog, transport)

        self.assertEqual(result.rejected, ())
        manifest = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))
        calm = next(entry for entry in manifest["music"] if entry["mood"] == "calm")
        self.assertLessEqual(len(calm["title"]), 80)
        self.assertLessEqual(len(calm["attribution"]), 80)

    def test_cc_by_with_invalid_author_is_rejected(self):
        catalog = full_catalog()
        title = catalog["music"][0]["title"]
        pages = fake_pages(
            catalog,
            overrides={
                title: commons_page(
                    title,
                    artist="https://evil.example @everyone #ad <b></b>",
                )
            },
        )
        transport = FakeTransport(pages, fake_files(pages))

        result = self.build(catalog, transport)

        self.assertEqual([rejected.role for rejected in result.rejected], ["calm"])
        self.assertIn("tác giả", result.rejected[0].reason)

    def test_cc_by_with_unknown_author_is_rejected(self):
        catalog = full_catalog()
        title = catalog["music"][0]["title"]
        pages = fake_pages(
            catalog,
            overrides={title: commons_page(title, artist="Unknown")},
        )
        transport = FakeTransport(pages, fake_files(pages))

        result = self.build(catalog, transport)

        self.assertEqual([rejected.role for rejected in result.rejected], ["calm"])
        self.assertIn("tác giả", result.rejected[0].reason)

    def test_entry_without_usable_title_is_rejected(self):
        catalog = full_catalog()
        catalog["music"][0]["title"] = "File:https://evil.example @everyone #ad.ogg"
        title = catalog["music"][0]["title"]
        pages = fake_pages(catalog)
        transport = FakeTransport(pages, fake_files(pages))

        result = self.build(catalog, transport)

        self.assertEqual([rejected.role for rejected in result.rejected], ["calm"])
        self.assertIn("tiêu đề", result.rejected[0].reason)

    def test_all_rejected_removes_the_stale_manifest(self):
        catalog = full_catalog()
        pages = fake_pages(catalog)
        transport = FakeTransport(pages, fake_files(pages))
        self.build(catalog, transport)
        self.assertTrue((self.out / "manifest.json").is_file())

        rejected_pages = {
            title: commons_page(title, license_name="CC BY-NC 4.0")
            for title in pages
        }
        transport = FakeTransport(rejected_pages, fake_files(pages))
        result = self.build(catalog, transport)

        self.assertEqual(len(result.rejected), len(MUSIC_ROLES) + len(EFFECT_ROLES))
        self.assertFalse((self.out / "manifest.json").exists())

    def test_transient_api_error_keeps_the_previous_file_for_that_role(self):
        catalog = full_catalog()
        pages = fake_pages(catalog)
        transport = FakeTransport(pages, fake_files(pages))
        self.build(catalog, transport)
        calm = self.out / "music" / "calm.ogg"
        previous = calm.read_bytes()
        manifest_before = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))

        title = catalog["music"][0]["title"]
        transport = FakeTransport(
            pages, fake_files(pages), api_errors={title}
        )
        result = self.build(catalog, transport)

        self.assertEqual(result.rejected, ())
        self.assertEqual(len(result.accepted), len(MUSIC_ROLES) + len(EFFECT_ROLES))
        self.assertTrue(result.warnings)
        self.assertIn("calm", result.warnings[0])
        self.assertEqual(calm.read_bytes(), previous)
        manifest = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest, manifest_before)

    def test_transient_download_error_keeps_the_previous_file_for_that_role(self):
        catalog = full_catalog()
        pages = fake_pages(catalog)
        transport = FakeTransport(pages, fake_files(pages))
        self.build(catalog, transport)
        calm = self.out / "music" / "calm.ogg"
        previous = calm.read_bytes()
        title = catalog["music"][0]["title"]
        url = download_url(title)

        transport = FakeTransport(
            pages, fake_files(pages), download_errors={url}
        )
        result = self.build(catalog, transport)

        self.assertEqual(result.rejected, ())
        self.assertTrue(any("calm" in warning for warning in result.warnings))
        self.assertEqual(calm.read_bytes(), previous)

    def test_cc_by_sa_effect_is_rejected(self):
        catalog = full_catalog()
        title = catalog["effects"][0]["title"]
        pages = fake_pages(
            catalog,
            overrides={title: commons_page(title, license_name="CC BY-SA 4.0")},
        )
        transport = FakeTransport(pages, fake_files(pages))

        result = self.build(catalog, transport)

        self.assertEqual([rejected.role for rejected in result.rejected], ["whoosh"])
        self.assertIn("nhạc nền", result.rejected[0].reason)

    def test_unsupported_license_is_rejected(self):
        catalog = full_catalog()
        title = catalog["music"][0]["title"]
        pages = fake_pages(
            catalog,
            overrides={title: commons_page(title, license_name="CC BY-NC 4.0")},
        )
        transport = FakeTransport(pages, fake_files(pages))

        result = self.build(catalog, transport)

        self.assertEqual([rejected.role for rejected in result.rejected], ["calm"])
        self.assertIn("CC BY-NC 4.0", result.rejected[0].reason)
        self.assertNotIn(download_url(title), transport.downloads)
        manifest = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))
        self.assertNotIn("calm", [entry["mood"] for entry in manifest["music"]])
        self.assertFalse((self.out / "music" / "calm.ogg").exists())

    def test_cc_by_without_author_is_rejected(self):
        catalog = full_catalog()
        title = catalog["music"][1]["title"]
        pages = fake_pages(
            catalog,
            overrides={title: commons_page(title, license_name="CC BY-SA 4.0", artist="")},
        )
        transport = FakeTransport(pages, fake_files(pages))

        result = self.build(catalog, transport)

        self.assertEqual([rejected.role for rejected in result.rejected], ["curious"])
        self.assertIn("tác giả", result.rejected[0].reason)

    def test_non_wikimedia_download_host_is_rejected(self):
        catalog = full_catalog()
        title = catalog["music"][2]["title"]
        pages = fake_pages(
            catalog,
            overrides={title: commons_page(title, url="https://example.com/dramatic.ogg")},
        )
        transport = FakeTransport(pages, fake_files(pages))

        result = self.build(catalog, transport)

        self.assertEqual([rejected.role for rejected in result.rejected], ["dramatic"])
        self.assertIn("example.com", result.rejected[0].reason)
        self.assertNotIn("https://example.com/dramatic.ogg", transport.downloads)

    def test_unsupported_suffix_is_rejected(self):
        catalog = full_catalog()
        title = catalog["effects"][0]["title"]
        url = download_url(title, suffix=".oga")
        pages = fake_pages(catalog, overrides={title: commons_page(title, url=url)})
        transport = FakeTransport(pages, fake_files(pages))

        result = self.build(catalog, transport)

        self.assertEqual([rejected.role for rejected in result.rejected], ["whoosh"])
        self.assertIn(".oga", result.rejected[0].reason)

    def test_declared_oversize_is_rejected(self):
        catalog = full_catalog()
        title = catalog["effects"][1]["title"]
        pages = fake_pages(
            catalog,
            overrides={title: commons_page(title, size=build_audio_library.MAX_AUDIO_BYTES + 1)},
        )
        transport = FakeTransport(pages, fake_files(pages))

        result = self.build(catalog, transport)

        self.assertEqual([rejected.role for rejected in result.rejected], ["pop"])
        self.assertIn("vượt giới hạn", result.rejected[0].reason)
        self.assertNotIn(download_url(title), transport.downloads)

    def test_downloaded_oversize_is_rejected(self):
        catalog = full_catalog()
        title = catalog["effects"][2]["title"]
        url = download_url(title)
        pages = fake_pages(catalog, overrides={title: commons_page(title, url=url, size=4)})
        transport = FakeTransport(pages, fake_files(pages, overrides={url: b"OggS" + b"\x00" * 8200}))

        result = self.build(catalog, transport, max_bytes=8192)

        self.assertEqual([rejected.role for rejected in result.rejected], ["hit"])
        self.assertIn("vượt giới hạn", result.rejected[0].reason)
        self.assertFalse((self.out / "effects" / "hit.ogg").exists())

    def test_dry_run_prints_plan_without_writing_or_downloading(self):
        catalog = full_catalog()
        pages = fake_pages(catalog)
        transport = FakeTransport(pages, fake_files(pages))
        path = self.write_catalog(catalog)
        output = io.StringIO()

        with contextlib.redirect_stdout(output):
            code = build_audio_library.main(
                ["--catalog", str(path), "--out", str(self.out), "--dry-run"],
                transport=transport,
            )

        self.assertEqual(code, 0)
        self.assertIn("KẾ HOẠCH music/calm.ogg", output.getvalue())
        self.assertIn("bỏ qua 0", output.getvalue())
        self.assertEqual(transport.downloads, [])
        self.assertFalse(self.out.exists())

    def test_rerun_keeps_files_with_the_same_sha256(self):
        catalog = full_catalog()
        pages = fake_pages(catalog)
        transport = FakeTransport(pages, fake_files(pages))

        first = self.build(catalog, transport)
        manifest_first = (self.out / "manifest.json").read_text(encoding="utf-8")
        stamps = {
            path.relative_to(self.out).as_posix(): path.stat().st_mtime_ns
            for path in self.out.rglob("*")
            if path.is_file()
        }
        downloads_after_first = len(transport.downloads)
        self.assertEqual(downloads_after_first, len(MUSIC_ROLES) + len(EFFECT_ROLES))

        second = self.build(catalog, transport)

        self.assertEqual(first.accepted, second.accepted)
        self.assertEqual((self.out / "manifest.json").read_text(encoding="utf-8"), manifest_first)
        self.assertEqual(
            {
                path.relative_to(self.out).as_posix(): path.stat().st_mtime_ns
                for path in self.out.rglob("*")
                if path.is_file()
            },
            stamps,
        )
        self.assertFalse((self.out / "manifest.json.tmp").exists())

    def test_manifest_is_replaced_when_content_changes(self):
        catalog = full_catalog()
        pages = fake_pages(catalog)
        transport = FakeTransport(pages, fake_files(pages))
        first = self.build(catalog, transport)
        downloads_after_first = len(transport.downloads)
        first_sha = next(
            entry["sha256"] for entry in first.manifest["music"] if entry["mood"] == "calm"
        )

        title = catalog["music"][0]["title"]
        changed = download_url(title)
        transport.files[changed] = b"OggS" + b"\x01" * 64
        second = self.build(catalog, transport)

        self.assertEqual(second.rejected, ())
        self.assertEqual(
            len(transport.downloads),
            downloads_after_first + len(MUSIC_ROLES) + len(EFFECT_ROLES),
        )
        manifest = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))
        calm = next(entry for entry in manifest["music"] if entry["mood"] == "calm")
        self.assertNotEqual(calm["sha256"], first_sha)
        self.assertEqual((self.out / "music" / "calm.ogg").read_bytes(), transport.files[changed])

    def test_committed_catalog_covers_every_role(self):
        catalog = build_audio_library.load_catalog(
            REPO_ROOT / "templates" / "audio-library.catalog.json"
        )

        self.assertEqual({entry.role for entry in catalog.music}, set(MUSIC_ROLES))
        self.assertEqual({entry.role for entry in catalog.effects}, set(EFFECT_ROLES))
        self.assertEqual(catalog.checked, "2026-11-20")

    def test_catalog_rejects_unknown_mood(self):
        catalog = full_catalog()
        catalog["music"][0]["role"] = "epic"

        with self.assertRaises(build_audio_library.CatalogError):
            build_audio_library.load_catalog(self.write_catalog(catalog))

    def test_catalog_rejects_unknown_effect_kind(self):
        catalog = full_catalog()
        catalog["effects"][0]["role"] = "none"

        with self.assertRaises(build_audio_library.CatalogError):
            build_audio_library.load_catalog(self.write_catalog(catalog))

    def test_catalog_requires_a_track_for_every_mood_and_effect(self):
        catalog = full_catalog()
        del catalog["music"][2]

        with self.assertRaises(build_audio_library.CatalogError):
            build_audio_library.load_catalog(self.write_catalog(catalog))

    def test_catalog_rejects_duplicate_roles(self):
        catalog = full_catalog()
        catalog["effects"][1]["role"] = "whoosh"

        with self.assertRaises(build_audio_library.CatalogError):
            build_audio_library.load_catalog(self.write_catalog(catalog))

    def test_cli_returns_nonzero_when_an_entry_is_rejected(self):
        catalog = full_catalog()
        title = catalog["music"][0]["title"]
        pages = fake_pages(
            catalog,
            overrides={title: commons_page(title, license_name="CC BY-ND 4.0")},
        )
        transport = FakeTransport(pages, fake_files(pages))
        path = self.write_catalog(catalog)

        with contextlib.redirect_stdout(io.StringIO()):
            code = build_audio_library.main(
                [
                    "--catalog",
                    str(path),
                    "--out",
                    str(self.out),
                ],
                transport=transport,
            )

        self.assertEqual(code, 1)
        self.assertTrue((self.out / "manifest.json").is_file())


if __name__ == "__main__":
    unittest.main()
