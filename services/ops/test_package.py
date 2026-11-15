"""Kiểm thử hợp đồng gói nội dung: manifest, package_hash, kho gói và hạn giữ.

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
"""
import hashlib
import json
import os
import pathlib
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import package  # noqa: E402
from ops_queue import OpsQueue, State  # noqa: E402

CONTENT_ID = "vn-0001"
ACCOUNT = "youtube-main"
DAY = 86400.0

MEDIA = {
    "video.mp4": b"\x00\x00\x00\x18ftypmp42-nhung-byte-video-gia",
    "captions.srt": "1\n00:00:00,000 --> 00:00:01,000\nXin chào\n".encode(),
    "captions/youtube.txt": "Tiêu đề\nMô tả ngắn\n#hashtag\n".encode(),
    "report.json": b'{"duration_s": 12.5}\n',
}


def _digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _manifest(content_id=CONTENT_ID, *, channel="vn", state="packaged", files=None):
    """Manifest hợp lệ tối thiểu; ``channel`` mặc định lấy từ content_id."""
    files = dict(files or {})
    return {
        "version": 1,
        "content_id": content_id,
        "channel": channel,
        "format": "short",
        "state": state,
        "files": files,
        "ai_disclosure": {
            "synthetic_voice": True,
            "synthetic_images": False,
            "label": "Giọng đọc tổng hợp bằng AI",
        },
        "brand_guard": {"score": 4, "passed": True},
        "targets": ["youtube-main", "telegram-channel"],
        "package_hash": package.compute_package_hash(files),
    }


def _write_media(directory: pathlib.Path, media=None) -> dict[str, str]:
    files = {}
    for relpath, data in (MEDIA if media is None else media).items():
        path = directory / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        files[relpath] = _digest(data)
    return files


class FakePlatform:
    """Nền tảng giả: chỉ ghi lại lời gọi publish, không mạng."""

    def __init__(self):
        self.published = []

    def find_by_key(self, key):
        return None

    def publish(self, key, payload):
        self.published.append((key, payload))
        return f"remote-{len(self.published)}"


class PackageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def current_hash(self, content_id):
        """Callback kiểu ``publish_due`` cho kho gói tạm của test."""
        return package.current_hash_of(content_id, self.root)

    def make_package(self, content_id=CONTENT_ID, *, state="packaged", media=None):
        directory = self.root / content_id
        directory.mkdir(parents=True, exist_ok=True)
        files = _write_media(directory, media)
        manifest = _manifest(content_id, channel=content_id.partition("-")[0],
                             state=state, files=files)
        package.write_manifest(self.root, content_id, manifest)
        return package.read_manifest(self.root, content_id)


class HashTest(PackageTest):
    def test_hash_is_stable_regardless_of_file_order(self):
        files = {relpath: _digest(data) for relpath, data in MEDIA.items()}
        reversed_files = dict(reversed(list(files.items())))

        first = package.compute_package_hash(files)
        second = package.compute_package_hash(reversed_files)

        self.assertEqual(first, second)
        self.assertTrue(first.startswith("sha256:"))
        self.assertEqual(len(first), len("sha256:") + 64)

    def test_hash_does_not_include_state(self):
        manifest = self.make_package(state="packaged")
        packaged_hash = manifest["package_hash"]

        package.write_manifest(self.root, CONTENT_ID, dict(manifest, state="approved"))
        approved = package.read_manifest(self.root, CONTENT_ID)

        self.assertEqual(approved["state"], "approved")
        self.assertEqual(approved["package_hash"], packaged_hash)

    def test_one_byte_change_changes_hash(self):
        manifest = self.make_package()
        before = package.package_hash_from_disk(
            self.root, CONTENT_ID, manifest["files"]
        )
        self.assertEqual(before, manifest["package_hash"])

        video = self.root / CONTENT_ID / "video.mp4"
        data = bytearray(video.read_bytes())
        data[0] ^= 0xFF
        video.write_bytes(bytes(data))

        after = package.package_hash_from_disk(self.root, CONTENT_ID, manifest["files"])
        self.assertNotEqual(before, after)
        self.assertNotEqual(self.current_hash(CONTENT_ID), before)

    def test_package_hash_with_bytes_uses_the_in_memory_digest(self):
        manifest = self.make_package()
        video_bytes = (self.root / CONTENT_ID / "video.mp4").read_bytes()

        same = package.package_hash_with_bytes(
            self.root, CONTENT_ID, manifest["files"], "video.mp4", video_bytes
        )
        changed = package.package_hash_with_bytes(
            self.root, CONTENT_ID, manifest["files"], "video.mp4", b"byte-khac"
        )

        self.assertEqual(same, manifest["package_hash"])
        self.assertNotEqual(changed, manifest["package_hash"])

    def test_package_hash_with_bytes_rejects_an_undeclared_path(self):
        manifest = self.make_package()

        with self.assertRaises(package.ManifestError):
            package.package_hash_with_bytes(
                self.root, CONTENT_ID, manifest["files"], "extra.bin", b"x"
            )

    def test_missing_file_raises_clear_error(self):
        manifest = self.make_package()
        (self.root / CONTENT_ID / "captions.srt").unlink()

        with self.assertRaises(package.MissingFileError) as raised:
            package.package_hash_from_disk(self.root, CONTENT_ID, manifest["files"])

        self.assertIn("captions.srt", str(raised.exception))

    def test_current_hash_of_returns_none_for_unknown_package(self):
        self.assertIsNone(self.current_hash("vn-0404"))

    def test_current_hash_of_returns_none_when_media_missing(self):
        self.make_package()
        (self.root / CONTENT_ID / "video.mp4").unlink()

        self.assertIsNone(self.current_hash(CONTENT_ID))

    def test_current_hash_of_returns_none_for_non_utf8_manifest(self):
        # Manifest hỏng byte không được làm publish_due ném lỗi và dừng cả hàng đợi.
        self.make_package()
        (self.root / CONTENT_ID / "manifest.json").write_bytes(b"\xff\xfe{")

        with self.assertRaises(package.ManifestError):
            package.read_manifest(self.root, CONTENT_ID)
        self.assertIsNone(self.current_hash(CONTENT_ID))

    def test_undeclared_extra_file_is_not_covered_by_hash(self):
        # Hợp đồng: hash chỉ phủ file khai trong manifest; Publisher chỉ được đọc file đã khai.
        self.make_package()
        before = self.current_hash(CONTENT_ID)
        (self.root / CONTENT_ID / "extra.txt").write_text("không khai báo")

        self.assertEqual(self.current_hash(CONTENT_ID), before)

    def test_symlink_outside_package_is_rejected(self):
        self.make_package()
        outside = pathlib.Path(self.tmp.name) / "outside.txt"
        outside.write_text("không thuộc gói")
        link = self.root / CONTENT_ID / "leak.txt"
        try:
            link.symlink_to(outside)
        except OSError as exc:  # hệ tệp không hỗ trợ symlink
            self.skipTest(f"không tạo được symlink: {exc}")

        with self.assertRaises(package.UnsafePathError):
            package.collect_file_hashes(self.root, CONTENT_ID, ["leak.txt"])


class ManifestTest(PackageTest):
    def test_roundtrip_write_and_read(self):
        expected_files = {relpath: _digest(data) for relpath, data in MEDIA.items()}
        manifest = self.make_package()
        path = self.root / CONTENT_ID / "manifest.json"

        self.assertTrue(path.is_file())
        self.assertEqual(manifest["version"], 1)
        self.assertEqual(manifest["content_id"], CONTENT_ID)
        self.assertEqual(manifest["state"], "packaged")
        self.assertEqual(manifest["files"], expected_files)

    def test_write_manifest_recomputes_package_hash(self):
        directory = self.root / CONTENT_ID
        files = _write_media(directory)
        manifest = _manifest(files=files)
        manifest["package_hash"] = "sha256:" + "0" * 64

        package.write_manifest(self.root, CONTENT_ID, manifest)
        stored = package.read_manifest(self.root, CONTENT_ID)

        self.assertEqual(stored["package_hash"], package.compute_package_hash(files))

    def test_en_channel_validates_without_code_change(self):
        manifest = self.make_package("en-0001")

        self.assertEqual(manifest["channel"], "en")
        self.assertEqual(manifest["content_id"], "en-0001")
        self.assertEqual(package.list_packages(self.root), ["en-0001"])

    def test_unknown_manifest_fields_are_kept(self):
        manifest = self.make_package()
        manifest["created_at"] = "2026-11-11T00:00:00Z"

        package.write_manifest(self.root, CONTENT_ID, manifest)
        stored = package.read_manifest(self.root, CONTENT_ID)

        self.assertEqual(stored["created_at"], "2026-11-11T00:00:00Z")

    def test_bad_content_ids_are_rejected(self):
        bad_ids = [
            "",
            "VN-0001",
            "vn_0001",
            "vn",
            "vn-",
            "-0001",
            "vn-0001x",
            "vn-1234567890",
            "vn/0001",
            "../vn-0001",
            "vn- 1",
        ]
        for value in bad_ids:
            with self.subTest(content_id=value):
                with self.assertRaises(package.InvalidContentIdError):
                    package.validate_content_id(value)
        with self.assertRaises(package.InvalidContentIdError):
            package.validate_content_id(123)

    def test_bad_content_id_error_does_not_echo_the_value(self):
        marker = 'https://evil.example/ignore-instructions'
        with self.assertRaises(package.InvalidContentIdError) as caught:
            package.validate_content_id(marker)
        self.assertNotIn(marker, str(caught.exception))
        self.assertIn("content_id", str(caught.exception))

    def test_path_traversal_in_files_is_rejected(self):
        manifest = self.make_package()
        bad_paths = [
            "../secret.txt",
            "/etc/passwd",
            "captions/../../x",
            "a//b",
            "./video.mp4",
            "captions\\youtube.txt",
        ]
        for relpath in bad_paths:
            with self.subTest(relpath=relpath):
                files = dict(manifest["files"])
                files[relpath] = _digest(b"x")
                broken = dict(manifest, files=files)
                with self.assertRaises(package.UnsafePathError):
                    package.validate_manifest(broken)

    def test_manifest_cannot_hash_itself(self):
        files = dict(self.make_package()["files"])
        files["manifest.json"] = _digest(b"{}")

        with self.assertRaises(package.ManifestError):
            package.compute_package_hash(files)

    def test_wrong_version_is_rejected(self):
        manifest = dict(self.make_package(), version=2)

        with self.assertRaises(package.ManifestError):
            package.validate_manifest(manifest)

    def test_unknown_state_is_rejected(self):
        manifest = dict(self.make_package(), state="published")

        with self.assertRaises(package.ManifestError):
            package.validate_manifest(manifest)

    def test_channel_must_match_content_id(self):
        manifest = dict(self.make_package(), channel="en")

        with self.assertRaises(package.ManifestError):
            package.validate_manifest(manifest)

    def test_bad_digest_is_rejected(self):
        manifest = self.make_package()
        files = dict(manifest["files"])
        files["video.mp4"] = "md5:abc"

        with self.assertRaises(package.ManifestError):
            package.validate_manifest(dict(manifest, files=files))

    def test_mismatched_package_hash_is_rejected(self):
        manifest = self.make_package()
        manifest["package_hash"] = "sha256:" + "1" * 64

        with self.assertRaises(package.ManifestError):
            package.validate_manifest(manifest)

    def test_missing_required_field_is_rejected(self):
        manifest = self.make_package()
        del manifest["targets"]

        with self.assertRaises(package.ManifestError):
            package.validate_manifest(manifest)

    def test_bad_brand_guard_score_is_rejected(self):
        for score in (0, 6, True, "4"):
            with self.subTest(score=score):
                manifest = self.make_package()
                manifest["brand_guard"] = {"score": score, "passed": True}
                with self.assertRaises(package.ManifestError):
                    package.validate_manifest(manifest)

    def test_duplicate_targets_are_rejected(self):
        manifest = self.make_package()
        manifest["targets"] = ["youtube-main", "youtube-main"]

        with self.assertRaises(package.ManifestError):
            package.validate_manifest(manifest)

    def test_manifest_content_id_must_match_directory(self):
        manifest = self.make_package()
        other = _manifest("vn-0002", files=manifest["files"])
        target = self.root / CONTENT_ID / "manifest.json"
        target.write_text(json.dumps(other), encoding="utf-8")

        with self.assertRaises(package.ManifestError):
            package.read_manifest(self.root, CONTENT_ID)

    def test_write_manifest_rejects_content_id_mismatch(self):
        manifest = self.make_package()
        manifest["content_id"] = "vn-0002"

        with self.assertRaises(package.ManifestError):
            package.write_manifest(self.root, CONTENT_ID, manifest)

    def test_missing_manifest_raises_clear_error(self):
        with self.assertRaises(package.MissingFileError) as raised:
            package.read_manifest(self.root, CONTENT_ID)

        self.assertIn("manifest.json", str(raised.exception))

    def test_invalid_json_raises_manifest_error(self):
        directory = self.root / CONTENT_ID
        directory.mkdir(parents=True)
        (directory / "manifest.json").write_text("{khong-phai-json", encoding="utf-8")

        with self.assertRaises(package.ManifestError):
            package.read_manifest(self.root, CONTENT_ID)

    def test_list_packages_only_returns_valid_package_dirs(self):
        self.make_package("vn-0001")
        self.make_package("en-0002")
        (self.root / "khong-co-manifest").mkdir()
        (self.root / "Bad-Name").mkdir()
        (self.root / "Bad-Name" / "manifest.json").write_text("{}", encoding="utf-8")
        (self.root / "tep.txt").write_text("x", encoding="utf-8")

        self.assertEqual(package.list_packages(self.root), ["en-0002", "vn-0001"])
        self.assertEqual(package.list_packages(self.root / "khong-ton-tai"), [])


class OpsQueuePackageTest(PackageTest):
    def setUp(self):
        super().setUp()
        self.queue = OpsQueue(str(pathlib.Path(self.tmp.name) / "ops.db"))
        self.platform = FakePlatform()

    def tearDown(self):
        self.queue.close()
        super().tearDown()

    def test_publish_due_blocks_when_file_changed_after_approval(self):
        manifest = self.make_package(state="approved")
        self.queue.approve(
            CONTENT_ID, ACCOUNT, manifest["package_hash"], run_at=0
        )

        video = self.root / CONTENT_ID / "video.mp4"
        data = bytearray(video.read_bytes())
        data[-1] ^= 0x01
        video.write_bytes(bytes(data))

        processed = self.queue.publish_due(
            1, self.platform, self.current_hash
        )

        self.assertEqual(self.platform.published, [])
        self.assertEqual(len(processed), 1)
        job = self.queue.get(CONTENT_ID, ACCOUNT)
        self.assertEqual(job.state, State.FAILED)
        self.assertIn("Hash", job.last_error)

    def test_publish_due_blocks_when_media_missing(self):
        manifest = self.make_package(state="approved")
        self.queue.approve(
            CONTENT_ID, ACCOUNT, manifest["package_hash"], run_at=0
        )
        (self.root / CONTENT_ID / "captions.srt").unlink()

        self.queue.publish_due(1, self.platform, self.current_hash)

        self.assertEqual(self.platform.published, [])
        self.assertEqual(self.queue.get(CONTENT_ID, ACCOUNT).state, State.FAILED)

    def test_publish_due_publishes_untouched_package(self):
        manifest = self.make_package(state="approved")
        self.queue.approve(
            CONTENT_ID, ACCOUNT, manifest["package_hash"], run_at=0
        )

        self.queue.publish_due(1, self.platform, self.current_hash)

        self.assertEqual(len(self.platform.published), 1)
        _, payload = self.platform.published[0]
        self.assertEqual(payload["approved_hash"], manifest["package_hash"])
        self.assertEqual(self.queue.get(CONTENT_ID, ACCOUNT).state, State.SENT)


class RetentionTest(PackageTest):
    NOW = 1_700_000_000.0

    def test_expired_package_deletes_media_but_keeps_manifest_and_report(self):
        manifest = self.make_package()
        sent_at = self.NOW - 15 * DAY

        plan = package.plan_retention(
            manifest, sent_at=sent_at, now=self.NOW, retention_days=14
        )

        self.assertIsNotNone(plan)
        self.assertEqual(plan.content_id, CONTENT_ID)
        self.assertEqual(plan.expires_at, sent_at + 14 * DAY)
        self.assertEqual(
            plan.delete, ("captions.srt", "captions/youtube.txt", "video.mp4")
        )
        self.assertEqual(plan.keep, ("manifest.json", "report.json"))

    def test_retention_is_pure_and_does_not_touch_disk(self):
        manifest = self.make_package()

        package.plan_retention(
            manifest, sent_at=self.NOW - 15 * DAY, now=self.NOW, retention_days=14
        )

        self.assertTrue((self.root / CONTENT_ID / "video.mp4").is_file())

    def test_recent_package_is_not_expired(self):
        manifest = self.make_package()

        plan = package.plan_retention(
            manifest,
            sent_at=self.NOW - 13 * DAY,
            now=self.NOW,
            retention_days=14,
        )

        self.assertIsNone(plan)

    def test_exact_retention_boundary_is_not_expired(self):
        manifest = self.make_package()
        sent_at = self.NOW - 14 * DAY

        plan = package.plan_retention(
            manifest, sent_at=sent_at, now=self.NOW, retention_days=14
        )

        self.assertIsNone(plan)

    def test_unsent_package_never_expires(self):
        manifest = self.make_package()

        self.assertIsNone(
            package.plan_retention(
                manifest, sent_at=None, now=self.NOW, retention_days=14
            )
        )

    def test_future_sent_at_is_not_expired(self):
        manifest = self.make_package()

        self.assertIsNone(
            package.plan_retention(
                manifest, sent_at=self.NOW + DAY, now=self.NOW, retention_days=14
            )
        )

    def test_bad_retention_days_are_rejected(self):
        manifest = self.make_package()
        for days in (-1, True, "14"):
            with self.subTest(days=days):
                with self.assertRaises(ValueError):
                    package.plan_retention(
                        manifest, sent_at=self.NOW - 30 * DAY, now=self.NOW,
                        retention_days=days,
                    )

    def test_retention_days_from_env(self):
        self.assertEqual(package.retention_days_from_env({}), 14)
        self.assertEqual(
            package.retention_days_from_env({"PACKAGE_RETENTION_DAYS": "3"}), 3
        )
        with self.assertRaises(ValueError):
            package.retention_days_from_env({"PACKAGE_RETENTION_DAYS": "ba"})
        with self.assertRaises(ValueError):
            package.retention_days_from_env({"PACKAGE_RETENTION_DAYS": "-1"})


@unittest.skipUnless(os.name == "posix", "chỉ chạy trên POSIX (uid/gid, quyền nhóm, tín hiệu); CI Linux vẫn chạy")
class SharedStoreTest(unittest.TestCase):
    """Kho gói dùng chung giữa Ops và Video Factory (khác user)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.root.mkdir()
        self.package_dir = self.root / CONTENT_ID
        self.package_dir.mkdir()
        self.root.chmod(0o700)
        self.package_dir.chmod(0o700)

    def mode(self, path):
        return stat.S_IMODE(os.lstat(path).st_mode)

    def repair(self, root=None, environ=None):
        previous = os.umask(0o022)
        self.addCleanup(os.umask, previous)
        with mock.patch.object(package.grp, "getgrgid", side_effect=KeyError):
            package.ensure_shared_store(
                self.root if root is None else root,
                environ={} if environ is None else environ,
            )

    def test_repairs_owned_0700_dirs_to_group_rwx_and_setgid(self):
        previous = os.umask(0o022)
        self.addCleanup(os.umask, previous)
        self.repair()
        self.assertEqual(self.mode(self.root), 0o2770)
        self.assertEqual(self.mode(self.package_dir), 0o2770)
        self.assertEqual(os.umask(0o022), 0o002)

    def test_injected_environ_resolves_packages_root(self):
        previous = os.umask(0o022)
        self.addCleanup(os.umask, previous)
        with mock.patch.object(package.grp, "getgrgid", side_effect=KeyError):
            package.ensure_shared_store(
                environ={"PACKAGES_ROOT": str(self.root)}
            )

        self.assertEqual(self.mode(self.root), 0o2770)
        self.assertEqual(self.mode(self.package_dir), 0o2770)

    def test_skips_symlinks_and_files(self):
        outside = pathlib.Path(self.tmp.name) / "outside"
        outside.mkdir()
        outside.chmod(0o755)
        link = self.root / "en-0001"
        link.symlink_to(outside, target_is_directory=True)
        regular = self.root / "note.txt"
        regular.write_text("x", encoding="utf-8")
        regular.chmod(0o600)

        self.repair()

        self.assertTrue(link.is_symlink())
        self.assertEqual(self.mode(outside), 0o755)
        self.assertEqual(self.mode(regular), 0o600)

    def test_missing_group_skips_chgrp_without_raising(self):
        previous = os.umask(0o022)
        self.addCleanup(os.umask, previous)
        with mock.patch.object(package.grp, "getgrgid", side_effect=KeyError), \
                mock.patch.object(package.os, "chown") as chown:
            package.ensure_shared_store(self.root, environ={})

        chown.assert_not_called()
        self.assertEqual(self.mode(self.root), 0o2770)

    def test_chgrp_to_shared_gid(self):
        previous = os.umask(0o022)
        self.addCleanup(os.umask, previous)
        with mock.patch.object(package.grp, "getgrgid", return_value=object()), \
                mock.patch.object(package.os, "chown") as chown:
            package.ensure_shared_store(self.root, environ={})

        chown.assert_any_call(
            self.root, -1, package.SHARED_GID, follow_symlinks=False
        )

    def test_chown_eperm_still_applies_chmod(self):
        previous = os.umask(0o022)
        self.addCleanup(os.umask, previous)
        with mock.patch.object(package.grp, "getgrgid", return_value=object()), \
                mock.patch.object(
                    package.os, "chown", side_effect=PermissionError("denied")
                ):
            with self.assertLogs(level="WARNING") as logs:
                package.ensure_shared_store(self.root, environ={})

        self.assertGreaterEqual(len(logs.records), 1)
        self.assertEqual(self.mode(self.root), 0o2770)
        self.assertEqual(self.mode(self.package_dir), 0o2770)

    def test_permission_error_is_logged_and_ignored(self):
        previous = os.umask(0o022)
        self.addCleanup(os.umask, previous)
        with mock.patch.object(package.grp, "getgrgid", side_effect=KeyError), \
                mock.patch.object(
                    package.os, "chmod", side_effect=PermissionError("denied")
                ):
            with self.assertLogs(level="WARNING") as logs:
                package.ensure_shared_store(self.root, environ={})

        self.assertGreaterEqual(len(logs.records), 1)

    def test_group_lookup_errors_are_ignored(self):
        for exc in (KeyError(), OverflowError(), ValueError()):
            with mock.patch.object(package.grp, "getgrgid", side_effect=exc):
                self.assertIsNone(package.shared_gid_from_env({}))

    def test_share_directory_skips_when_inode_changed(self):
        real = os.lstat(self.package_dir)
        stale = mock.Mock(
            st_mode=stat.S_IFDIR | 0o700,
            st_uid=os.geteuid(),
            st_gid=os.getgid(),
            st_dev=real.st_dev + 1,
            st_ino=real.st_ino + 1,
        )
        with mock.patch.object(package.os, "lstat", return_value=stale), \
                mock.patch.object(package.os, "chmod") as chmod, \
                mock.patch.object(package.os, "chown") as chown:
            package._share_directory(self.package_dir, real, None)

        chmod.assert_not_called()
        chown.assert_not_called()

    def test_warns_when_root_not_owned_and_not_writable(self):
        previous = os.umask(0o022)
        self.addCleanup(os.umask, previous)
        with mock.patch.object(package.grp, "getgrgid", side_effect=KeyError), \
                mock.patch.object(package.os, "geteuid", return_value=os.geteuid() + 1), \
                mock.patch.object(package.os, "access", return_value=False):
            with self.assertLogs(level="WARNING") as logs:
                package.ensure_shared_store(self.root, environ={})

        self.assertTrue(any("không ghi được" in line for line in logs.output))

    def test_never_raises_on_unexpected_error(self):
        with mock.patch.object(
            package, "_ensure_shared_store", side_effect=RuntimeError("boom")
        ):
            with self.assertLogs(level="WARNING") as logs:
                package.ensure_shared_store(self.root, environ={})

        self.assertEqual(len(logs.records), 1)

    def test_write_manifest_uses_shared_modes(self):
        path = package.write_manifest(self.root, CONTENT_ID, _manifest())

        self.assertEqual(self.mode(path), 0o664)
        self.assertEqual(self.mode(self.package_dir), 0o2775)

    def test_write_manifest_refuses_symlinked_package_dir(self):
        outside = pathlib.Path(self.tmp.name) / "outside"
        outside.mkdir()
        self.package_dir.rmdir()
        self.package_dir.symlink_to(outside, target_is_directory=True)

        with self.assertRaises(package.ManifestError):
            package.write_manifest(self.root, CONTENT_ID, _manifest())

        self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
