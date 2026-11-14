"""Test tài nguyên: chặn tên miền, tải Commons có giấy phép, sidecar thủ công."""
import json
import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content import assets  # noqa: E402
from content.http import USER_AGENT  # noqa: E402
from content.test_support import FakeTransport  # noqa: E402

try:
    import yaml  # noqa: F401
except ImportError:  # pragma: no cover - CI và repo đều dùng PyYAML
    yaml = None

COMMONS_QUERY = "https://commons.wikimedia.org/w/api.php"
UPLOAD_URL = "https://upload.wikimedia.org/wikipedia/commons/a/ab/Example.jpg"
FILE_PAGE = "https://commons.wikimedia.org/wiki/File:Example.jpg"

COMMONS_OK = {
    "query": {
        "pages": [
            {
                "pageid": 1,
                "index": 0,
                "title": "File:Example.jpg",
                "imageinfo": [
                    {
                        "url": UPLOAD_URL,
                        "descriptionurl": FILE_PAGE,
                        "mime": "image/jpeg",
                        "size": 11,
                        "extmetadata": {
                            "LicenseShortName": {"value": "CC BY-SA 4.0"},
                            "Artist": {"value": "<a href='#'>Tác giả A</a>"},
                            "ImageDescription": {"value": "<p>Mô tả ảnh</p>"},
                        },
                    }
                ],
            }
        ]
    }
}


def commons_json(
    license_name: str,
    *,
    url: str = UPLOAD_URL,
    size: int = 11,
    artist: str = "Tác giả A",
):
    payload = json.loads(json.dumps(COMMONS_OK))
    info = payload["query"]["pages"][0]["imageinfo"][0]
    info["extmetadata"]["LicenseShortName"]["value"] = license_name
    info["extmetadata"]["Artist"]["value"] = artist
    info["url"] = url
    info["size"] = size
    return payload


class BlocklistTest(unittest.TestCase):
    def test_blocks_required_platforms_and_subdomains(self):
        blocked = [
            "https://www.youtube.com/watch?v=abc",
            "https://m.youtube.com/watch?v=abc",
            "https://youtu.be/abc",
            "https://www.tiktok.com/@user/video/1",
            "https://vm.tiktok.com/abc",
            "https://facebook.com/post/1",
            "https://m.facebook.com/post/1",
            "https://fb.watch/abc",
            "https://x.com/user/status/1",
            "https://mobile.twitter.com/user/status/1",
            "https://t.co/abc",
            "youtu.be/abc",
            "https://YOUTUBE.COM/watch?v=abc",
            "https://youtube.com.:443/watch?v=abc",
        ]
        for url in blocked:
            with self.subTest(url=url):
                self.assertTrue(assets.is_blocked_domain(url))
                with self.assertRaises(assets.BlockedSourceError):
                    assets.require_downloadable(url)

    def test_does_not_block_lookalikes_or_unrelated_domains(self):
        allowed = [
            "https://notyoutube.com/watch",
            "https://youtube.com.evil.example/watch",
            "https://example.org/youtube.com",
            "https://upload.wikimedia.org/wikipedia/commons/a/ab/Example.jpg",
        ]
        for url in allowed:
            with self.subTest(url=url):
                self.assertFalse(assets.is_blocked_domain(url))
                assets.require_downloadable(url)

    def test_empty_url_rejected(self):
        with self.assertRaises(assets.AssetError):
            assets.require_downloadable("   ")

    def test_download_requires_https(self):
        with self.assertRaises(assets.AssetError):
            assets.require_downloadable(UPLOAD_URL.replace("https:", "http:"))
        self.assertEqual(assets.require_downloadable(UPLOAD_URL), "upload.wikimedia.org")


class CommonsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.destination = pathlib.Path(self.tmp.name) / "assets"

    def test_downloads_and_records_license(self):
        transport = FakeTransport()
        transport.add(COMMONS_QUERY, 200, COMMONS_OK)
        transport.add(UPLOAD_URL, 200, b"image-bytes")

        asset = assets.fetch_commons_asset(transport, self.destination, "Example")

        self.assertEqual(asset.license, "cc-by-sa")
        self.assertEqual(asset.license_name, "CC BY-SA 4.0")
        self.assertEqual(asset.author, "Tác giả A")
        self.assertEqual(asset.source, FILE_PAGE)
        downloaded = self.destination / asset.file
        self.assertTrue(downloaded.is_file())
        self.assertEqual(downloaded.read_bytes(), b"image-bytes")

    def test_refuses_non_free_license(self):
        transport = FakeTransport()
        transport.add(COMMONS_QUERY, 200, commons_json("All rights reserved"))
        with self.assertRaises(assets.LicenseError):
            assets.fetch_commons_asset(transport, self.destination, "Example")
        self.assertFalse(self.destination.exists())

    def test_refuses_download_host_outside_wikimedia(self):
        transport = FakeTransport()
        transport.add(COMMONS_QUERY, 200, commons_json("CC BY 4.0", url="https://example.org/a.jpg"))
        with self.assertRaises(assets.LicenseError):
            assets.fetch_commons_asset(transport, self.destination, "Example")

    def test_refuses_insecure_commons_download_without_fetching_it(self):
        url = UPLOAD_URL.replace("https:", "http:")
        transport = FakeTransport().add(COMMONS_QUERY, 200, commons_json("CC BY 4.0", url=url))
        with self.assertRaises(assets.AssetError):
            assets.fetch_commons_asset(transport, self.destination, "Example")
        self.assertFalse(any(call["url"] == url for call in transport.calls))

    def test_size_check_uses_actual_download_not_original_size(self):
        transport = FakeTransport()
        transport.add(COMMONS_QUERY, 200, commons_json("CC BY 4.0", size=999999))
        transport.add(UPLOAD_URL, 200, b"small-thumb")
        asset = assets.fetch_commons_asset(
            transport, self.destination, "Example", max_bytes=100
        )
        self.assertTrue((self.destination / asset.file).is_file())

    def test_refuses_oversized_downloaded_bytes(self):
        transport = FakeTransport()
        transport.add(COMMONS_QUERY, 200, commons_json("CC BY 4.0"))
        transport.add(UPLOAD_URL, 200, b"x" * 101)
        with self.assertRaises(assets.AssetError):
            assets.fetch_commons_asset(
                transport, self.destination, "Example", max_bytes=100
            )
        self.assertFalse(self.destination.exists())

    def test_cc_by_without_author_is_skipped(self):
        transport = FakeTransport()
        transport.add(COMMONS_QUERY, 200, commons_json("CC BY 4.0", artist=""))
        with self.assertRaises(assets.LicenseError):
            assets.fetch_commons_asset(transport, self.destination, "Example")
        self.assertFalse(
            any(call["url"] == UPLOAD_URL for call in transport.calls)
        )

    def test_same_user_agent_for_api_and_download(self):
        transport = FakeTransport()
        transport.add(COMMONS_QUERY, 200, commons_json("CC BY 4.0"))
        transport.add(UPLOAD_URL, 200, b"image-bytes")
        assets.fetch_commons_asset(transport, self.destination, "Example")
        api_call = next(call for call in transport.calls if call["url"].startswith(COMMONS_QUERY))
        file_call = next(call for call in transport.calls if call["url"] == UPLOAD_URL)
        self.assertEqual(api_call["headers"].get("User-Agent"), USER_AGENT)
        self.assertEqual(file_call["headers"].get("User-Agent"), USER_AGENT)

    def test_license_mapping(self):
        cases = {
            "Public domain": "public-domain",
            "CC0": "public-domain",
            "CC BY 4.0": "cc-by",
            "CC BY-SA 4.0": "cc-by-sa",
            "CC BY-NC 4.0": None,
            "CC BY-ND 4.0": None,
            "CC BY-NC-SA 4.0": None,
            "CC BY-NC-ND 4.0": None,
            "BY-SA-NC": None,
            "NonCommercial": None,
            "NoDerivs": None,
            "non commercial": None,
            "cc by nc": None,
            "cc-by-nd": None,
            "All rights reserved": None,
            "": None,
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(assets.map_commons_license(raw), expected)


@unittest.skipUnless(yaml is not None, "cần PyYAML để đọc sidecar YAML")
class SidecarTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.package = pathlib.Path(self.tmp.name) / "vn-0001"
        self.assets_dir = self.package / "assets"
        self.assets_dir.mkdir(parents=True)
        (self.assets_dir / "photo.jpg").write_bytes(b"photo")

    def write_sidecar(self, payload):
        (self.assets_dir / "assets.yaml").write_text(
            yaml.safe_dump(payload, allow_unicode=True, sort_keys=False), encoding="utf-8"
        )

    def valid_entry(self, **overrides):
        entry = {
            "file": "photo.jpg",
            "source": "https://example.org/article",
            "license": "cc by 4.0",
            "credit": "Tác giả",
        }
        entry.update(overrides)
        return entry

    def test_accepts_valid_sidecar_and_normalizes_license(self):
        self.write_sidecar({"assets": [self.valid_entry()]})
        report = assets.validate_assets(self.package)
        self.assertTrue(report.ok, report.errors)
        self.assertEqual(report.assets[0]["license"], "cc-by")

    def test_missing_source_and_license_are_errors(self):
        self.write_sidecar(
            {"assets": [{"file": "photo.jpg", "source": "", "license": ""}]}
        )
        report = assets.validate_assets(self.package)
        self.assertFalse(report.ok)
        self.assertTrue(any("source" in error for error in report.errors))
        self.assertTrue(any("license" in error for error in report.errors))

    def test_unknown_license_is_error(self):
        self.write_sidecar({"assets": [self.valid_entry(license="all-rights-reserved")]})
        report = assets.validate_assets(self.package)
        self.assertFalse(report.ok)

    def test_missing_file_is_error(self):
        self.write_sidecar({"assets": [self.valid_entry(file="missing.jpg")]})
        report = assets.validate_assets(self.package)
        self.assertFalse(report.ok)
        self.assertTrue(any("thiếu file" in error for error in report.errors))

    def test_path_traversal_is_error(self):
        self.write_sidecar({"assets": [self.valid_entry(file="../secret.jpg")]})
        report = assets.validate_assets(self.package)
        self.assertFalse(report.ok)

    def test_symlink_escape_is_error(self):
        outside = pathlib.Path(self.tmp.name) / "outside.jpg"
        outside.write_bytes(b"outside")
        link = self.assets_dir / "link.jpg"
        os.symlink(outside, link)
        self.write_sidecar({"assets": [self.valid_entry(file="link.jpg")]})
        report = assets.validate_assets(self.package)
        self.assertFalse(report.ok)
        self.assertTrue(any("thoát khỏi" in error for error in report.errors))

    def test_cc_by_requires_credit(self):
        self.write_sidecar(
            {"assets": [self.valid_entry(license="cc-by", credit="")]}
        )
        report = assets.validate_assets(self.package)
        self.assertFalse(report.ok)
        self.assertTrue(any("credit bắt buộc" in error for error in report.errors))

    def test_public_domain_does_not_require_credit(self):
        self.write_sidecar(
            {"assets": [self.valid_entry(license="public-domain", credit="")]}
        )
        report = assets.validate_assets(self.package)
        self.assertTrue(report.ok, report.errors)

    def test_both_sidecars_is_error(self):
        self.write_sidecar({"assets": [self.valid_entry()]})
        (self.assets_dir / "assets.json").write_text(
            json.dumps({"assets": [self.valid_entry()]}), encoding="utf-8"
        )
        report = assets.validate_assets(self.package)
        self.assertFalse(report.ok)
        self.assertTrue(any("cả assets.yaml và assets.json" in error for error in report.errors))

    def test_duplicate_file_is_error(self):
        self.write_sidecar({"assets": [self.valid_entry(), self.valid_entry()]})
        report = assets.validate_assets(self.package)
        self.assertFalse(report.ok)
        self.assertTrue(any("trùng" in error for error in report.errors))

    def test_blocked_source_is_warning_not_error(self):
        self.write_sidecar(
            {"assets": [self.valid_entry(source="https://youtu.be/abc")]}
        )
        report = assets.validate_assets(self.package)
        self.assertTrue(report.ok, report.errors)
        self.assertTrue(any("bị chặn" in warning for warning in report.warnings))

    def test_fair_use_is_warning(self):
        self.write_sidecar({"assets": [self.valid_entry(license="fair-use-claim")]})
        report = assets.validate_assets(self.package)
        self.assertTrue(report.ok)
        self.assertTrue(any("sử dụng hợp lý" in warning for warning in report.warnings))

    def test_missing_sidecar_is_error(self):
        report = assets.validate_assets(self.package)
        self.assertFalse(report.ok)

    def test_json_sidecar_is_supported(self):
        (self.assets_dir / "assets.json").write_text(
            json.dumps({"assets": [self.valid_entry()]}), encoding="utf-8"
        )
        report = assets.validate_assets(self.package)
        self.assertTrue(report.ok, report.errors)
        self.assertTrue(report.sidecar.endswith("assets.json"))

    def test_record_auto_asset_updates_json_only(self):
        (self.assets_dir / "existing.jpg").write_bytes(b"existing")
        existing = self.valid_entry(file="existing.jpg")
        (self.assets_dir / "assets.json").write_text(
            json.dumps({"assets": [existing]}), encoding="utf-8"
        )
        asset = assets.CommonsAsset(
            file="photo.jpg",
            source=FILE_PAGE,
            license="cc-by-sa",
            license_name="CC BY-SA 4.0",
            author="Tác giả A",
            download_url=UPLOAD_URL,
        )
        sidecar = assets.record_auto_asset(self.package, asset)
        self.assertEqual(sidecar.name, "assets.json")
        self.assertFalse((self.assets_dir / "assets.yaml").exists())
        report = assets.validate_assets(self.package)
        self.assertTrue(report.ok, report.errors)
        self.assertEqual(len(report.assets), 2)

    def test_record_auto_asset_refuses_both_sidecars(self):
        self.write_sidecar({"assets": [self.valid_entry()]})
        (self.assets_dir / "assets.json").write_text(
            json.dumps({"assets": [self.valid_entry()]}), encoding="utf-8"
        )
        asset = assets.CommonsAsset(
            file="photo.jpg",
            source=FILE_PAGE,
            license="cc-by-sa",
            license_name="CC BY-SA 4.0",
            author="Tác giả A",
            download_url=UPLOAD_URL,
        )
        with self.assertRaises(assets.AssetError):
            assets.record_auto_asset(self.package, asset)

    def test_record_auto_asset_round_trip(self):
        asset = assets.CommonsAsset(
            file="photo.jpg",
            source=FILE_PAGE,
            license="cc-by-sa",
            license_name="CC BY-SA 4.0",
            author="Tác giả A",
            download_url=UPLOAD_URL,
        )
        sidecar = assets.record_auto_asset(self.package, asset)
        self.assertTrue(sidecar.is_file())
        report = assets.validate_assets(self.package)
        self.assertTrue(report.ok, report.errors)
        self.assertEqual(report.assets[0]["license"], "cc-by-sa")
        # Ghi lần hai không nhân đôi mục.
        assets.record_auto_asset(self.package, asset)
        report = assets.validate_assets(self.package)
        self.assertEqual(len(report.assets), 1)


if __name__ == "__main__":
    unittest.main()
