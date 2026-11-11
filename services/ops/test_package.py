"""Kiểm thử hợp đồng gói nội dung: manifest, package_hash, duyệt và hạn giữ.

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
"""
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import package  # noqa: E402
from ops_queue import OpsQueue, State  # noqa: E402
from package import (  # noqa: E402
    ManifestError,
    PackageFileMissing,
    PackageNotFound,
    PackageStore,
    approve_package,
    package_hash_of_files,
    retention_days_from_env,
    validate_manifest,
)

CONTENT = "vn-0001"
ACCOUNT = "youtube-main"
VIDEO = b"video-bytes-1"
CAPTIONS = b"1\n00:00:01 --> 00:00:02\nxin chao\n"


class FakePlatform:
    def __init__(self):
        self.published = []

    def find_by_key(self, key):
        return None

    def publish(self, key, payload):
        self.published.append((key, payload))
        return f"remote-{len(self.published)}"


class BaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.store = PackageStore(self.root)
        self.queue = None

    def tearDown(self):
        if self.queue is not None:
            self.queue.close()
        self.tmp.cleanup()

    def make_package(
        self,
        content_id=CONTENT,
        channel="vn",
        state="packaged",
        files=None,
    ):
        directory = self.root / content_id
        directory.mkdir(parents=True)
        contents = files or {"video.mp4": VIDEO, "captions.srt": CAPTIONS}
        for rel, data in contents.items():
            path = directory / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return self.store.create_manifest(
            content_id,
            channel=channel,
            files=list(contents),
            state=state,
        )

    def base_manifest(self, **overrides):
        manifest = {
            "version": 1,
            "content_id": CONTENT,
            "channel": "vn",
            "format": "short",
            "state": "packaged",
            "files": {"video.mp4": package.hash_bytes(VIDEO)},
        }
        manifest.update(overrides)
        manifest["package_hash"] = package_hash_of_files(manifest["files"])
        return manifest


class HashTest(BaseTest):
    def test_hash_is_stable_and_independent_of_file_order(self):
        manifest = self.make_package()

        first = self.store.current_hash_of(CONTENT)
        second = self.store.current_hash_of(CONTENT)

        self.assertEqual(first, second)
        self.assertEqual(first, manifest["package_hash"])
        reversed_files = dict(reversed(list(manifest["files"].items())))
        self.assertEqual(package_hash_of_files(reversed_files), manifest["package_hash"])

    def test_one_byte_change_gives_a_different_hash(self):
        self.make_package()
        before = self.store.current_hash_of(CONTENT)

        video = self.root / CONTENT / "video.mp4"
        data = bytearray(video.read_bytes())
        data[0] ^= 0xFF
        video.write_bytes(bytes(data))

        self.assertNotEqual(self.store.current_hash_of(CONTENT), before)

    def test_missing_listed_file_raises_clear_error(self):
        self.make_package()
        (self.root / CONTENT / "captions.srt").unlink()

        with self.assertRaises(PackageFileMissing) as raised:
            self.store.current_hash_of(CONTENT)
        self.assertIn("captions.srt", str(raised.exception))
        self.assertIn("thiếu file", str(raised.exception))

    def test_missing_package_is_none_for_queue_and_error_for_approval(self):
        self.assertIsNone(self.store.current_hash_of("vn-9999"))
        with self.assertRaises(PackageNotFound):
            self.store.require_hash_of("vn-9999")

    def test_manifest_hash_must_match_files_list(self):
        manifest = self.base_manifest()
        manifest["package_hash"] = package_hash_of_files({})
        with self.assertRaises(ManifestError):
            validate_manifest(manifest)


class ManifestTest(BaseTest):
    def test_channel_en_is_valid_without_code_change(self):
        manifest = self.make_package("en-0001", channel="en")

        self.assertEqual(manifest["channel"], "en")
        self.assertEqual(self.store.read_manifest("en-0001")["channel"], "en")

    def test_other_channel_tags_need_no_allowlist(self):
        manifest = self.make_package("pt-br-0001", channel="pt-br")
        self.assertEqual(manifest["channel"], "pt-br")

    def test_rejects_unknown_state(self):
        with self.assertRaises(ManifestError):
            validate_manifest(self.base_manifest(state="published"))

    def test_rejects_unsafe_paths_and_bad_hashes(self):
        with self.assertRaises(ManifestError):
            validate_manifest(self.base_manifest(files={"../video.mp4": package.hash_bytes(VIDEO)}))
        with self.assertRaises(ManifestError):
            validate_manifest(self.base_manifest(files={"video.mp4": "sha256:abc"}))

    def test_write_manifest_recomputes_file_hashes(self):
        manifest = self.make_package()
        old_hash = manifest["files"]["video.mp4"]

        (self.root / CONTENT / "video.mp4").write_bytes(b"video-bytes-2")
        written = self.store.write_manifest(CONTENT, manifest)

        self.assertNotEqual(written["files"]["video.mp4"], old_hash)
        self.assertEqual(written["package_hash"], self.store.current_hash_of(CONTENT))

    def test_draft_package_may_have_no_files(self):
        directory = self.root / "vn-0002"
        directory.mkdir(parents=True)
        manifest = self.store.create_manifest(
            "vn-0002", channel="vn", state="draft", files=[]
        )
        self.assertEqual(manifest["files"], {})
        self.assertEqual(self.store.read_manifest("vn-0002")["state"], "draft")


class QueueIntegrationTest(BaseTest):
    def setUp(self):
        super().setUp()
        self.queue = OpsQueue(":memory:")
        self.platform = FakePlatform()

    def test_approve_package_uses_package_hash_and_publishes(self):
        manifest = self.make_package()

        approve_package(self.queue, CONTENT, ACCOUNT, run_at=0, store=self.store)
        self.assertEqual(
            self.queue.get(CONTENT, ACCOUNT).approved_hash, manifest["package_hash"]
        )

        self.queue.publish_due(1, self.platform, self.store.current_hash_of)

        self.assertEqual(len(self.platform.published), 1)
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.SENT)

    def test_file_changed_after_approve_blocks_publish(self):
        self.make_package()
        approve_package(self.queue, CONTENT, ACCOUNT, run_at=0, store=self.store)

        video = self.root / CONTENT / "video.mp4"
        video.write_bytes(video.read_bytes() + b"x")

        self.queue.publish_due(1, self.platform, self.store.current_hash_of)

        self.assertEqual(self.platform.published, [])
        job = self.queue.get(CONTENT, ACCOUNT)
        self.assertEqual(job.state, State.FAILED)
        self.assertIn("không khớp", job.last_error.lower())

    def test_approve_twice_keeps_unique_pair(self):
        self.make_package()
        approve_package(self.queue, CONTENT, ACCOUNT, run_at=0, store=self.store)
        approve_package(self.queue, CONTENT, ACCOUNT, run_at=0, store=self.store)

        self.assertEqual(len(self.queue.list_jobs()), 1)

    def test_missing_file_after_approve_never_publishes(self):
        self.make_package()
        approve_package(self.queue, CONTENT, ACCOUNT, run_at=0, store=self.store)
        (self.root / CONTENT / "video.mp4").unlink()

        with self.assertRaises(PackageFileMissing):
            self.queue.publish_due(1, self.platform, self.store.current_hash_of)

        self.assertEqual(self.platform.published, [])
        self.assertEqual(self.queue.get(CONTENT, ACCOUNT).state, State.QUEUED)


class RetentionTest(BaseTest):
    def test_prunes_media_after_retention_and_keeps_manifest_and_report(self):
        self.make_package()
        directory = self.root / CONTENT
        (directory / "report.json").write_text("{}", encoding="utf-8")

        pruned = self.store.prune_published(
            lambda content_id: 1000.0,
            now=1000.0 + 30 * 86400 + 1,
            retention_days=30,
        )

        self.assertEqual(pruned, [CONTENT])
        self.assertFalse((directory / "video.mp4").exists())
        self.assertFalse((directory / "captions.srt").exists())
        self.assertTrue((directory / "manifest.json").exists())
        self.assertTrue((directory / "report.json").exists())

    def test_does_not_prune_before_retention_or_with_pending_jobs(self):
        self.make_package()

        self.assertEqual(
            self.store.prune_published(
                lambda content_id: 1000.0,
                now=1000.0 + 29 * 86400,
                retention_days=30,
            ),
            [],
        )
        self.assertEqual(
            self.store.prune_published(
                lambda content_id: None,
                now=10_000_000.0,
                retention_days=0,
            ),
            [],
        )
        self.assertTrue((self.root / CONTENT / "video.mp4").exists())

    def test_queue_sent_at_requires_every_job_sent(self):
        self.make_package()
        self.queue = OpsQueue(":memory:")
        approve_package(self.queue, CONTENT, "youtube-main", 0, store=self.store)

        self.queue.publish_due(1, FakePlatform(), self.store.current_hash_of)
        self.assertIsNotNone(self.queue.sent_at_of(CONTENT))

        digest = self.store.require_hash_of(CONTENT)
        self.queue.approve(CONTENT, "telegram-main", digest, run_at=100)
        self.assertIsNone(self.queue.sent_at_of(CONTENT))

    def test_retention_days_from_env(self):
        self.assertEqual(retention_days_from_env({}), 30)
        self.assertEqual(retention_days_from_env({"PACKAGE_RETENTION_DAYS": "7"}), 7)
        with self.assertRaises(ValueError):
            retention_days_from_env({"PACKAGE_RETENTION_DAYS": "abc"})
        with self.assertRaises(ValueError):
            retention_days_from_env({"PACKAGE_RETENTION_DAYS": "-1"})


if __name__ == "__main__":
    unittest.main()
