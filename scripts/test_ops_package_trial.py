"""Kiểm thử scripts/ops-package-trial.py: dựng một gói thử chỉ có chữ cho T019.

Chạy: python3 -m unittest discover -s scripts -p 'test_*.py'
Mọi thứ chạy cục bộ trong thư mục tạm: không mạng, không token thật, không Telegram.
"""
import hashlib
import importlib.util
import io
import json
import pathlib
import sys
import tempfile
import unittest

SCRIPTS = pathlib.Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS.parent
SCRIPT = SCRIPTS / "ops-package-trial.py"

sys.path.insert(0, str(REPO_ROOT / "services" / "ops"))

_spec = importlib.util.spec_from_file_location("ops_package_trial", SCRIPT)
assert _spec is not None and _spec.loader is not None
package_trial = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = package_trial
_spec.loader.exec_module(package_trial)

import package  # noqa: E402
from approvals import ApprovalService, ApprovalSettings, ApprovalStore  # noqa: E402
from ops_queue import OpsQueue, State  # noqa: E402

CONTENT_ID = "vn-9001"
TEXT = "Bài thử trên kênh Telegram thử nghiệm — giữ nguyên Unicode."
TOKEN = "123456:fake-token-for-test"
CHAT_ID = "-1001234567890"
THREAD_ID = 42
OWNER = 111
NOW = 1_800_000_000.0
CAPTION_RELPATH = "captions/telegram.txt"


class FakeTelegram:
    """Transport giả: trả message_id tăng dần và update do test xếp sẵn."""

    def __init__(self):
        self.updates = []
        self.calls = []
        self._message_id = 100

    def __call__(self, url, data, timeout):
        method = url.rsplit("/", 1)[-1]
        body = json.loads(data.decode("utf-8"))
        self.calls.append({"method": method, "body": body})
        if method == "getUpdates":
            offset = body.get("offset", 0)
            return (
                200,
                json.dumps(
                    {
                        "ok": True,
                        "result": [
                            update
                            for update in self.updates
                            if update["update_id"] >= offset
                        ],
                    }
                ).encode("utf-8"),
            )
        if method == "sendMessage":
            self._message_id += 1
            return (
                200,
                json.dumps(
                    {"ok": True, "result": {"message_id": self._message_id}}
                ).encode("utf-8"),
            )
        if method == "answerCallbackQuery":
            return 200, json.dumps({"ok": True, "result": True}).encode("utf-8")
        return 200, json.dumps({"ok": True, "result": {}}).encode("utf-8")


def caption_digest(text):
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def expected_package_hash(text, relpath=CAPTION_RELPATH):
    return package.compute_package_hash({relpath: caption_digest(text)})


def callback_update(update_id, data, *, message_id=101):
    return {
        "update_id": update_id,
        "callback_query": {
            "id": f"callback-{update_id}",
            "from": {"id": OWNER},
            "data": data,
            "message": {
                "message_id": int(message_id),
                "chat": {"id": int(CHAT_ID)},
                "message_thread_id": THREAD_ID,
            },
        },
    }


class PackageTrialTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = pathlib.Path(self.tmp.name)
        self.root = self.base / "packages"
        self.root.mkdir()

    # ------------------------------------------------------------------ tiện ích

    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        code = package_trial.main(argv, out=out, err=err)
        return code, out.getvalue(), err.getvalue()

    def argv(self, *extra, text=TEXT, content_id=CONTENT_ID):
        return [
            "--root",
            str(self.root),
            "--content-id",
            content_id,
            "--text",
            text,
            *extra,
        ]

    def write_package(self, text=TEXT):
        code, out, err = self.run_cli(self.argv("--yes", text=text))
        self.assertEqual(code, 0, msg=err)
        return out

    # ------------------------------------------------------------------ dry-run

    def test_check_mode_writes_nothing_and_prints_the_hash_it_would_get(self):
        code, out, err = self.run_cli(self.argv())

        self.assertEqual(code, 0, msg=err)
        self.assertEqual(err, "")
        self.assertIn("DRY-RUN", out)
        self.assertIn(expected_package_hash(TEXT), out)
        self.assertIn("--yes", out)
        self.assertFalse((self.root / CONTENT_ID).exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_check_mode_refuses_an_existing_package_without_writing(self):
        (self.root / CONTENT_ID).mkdir()

        code, _, err = self.run_cli(self.argv())

        self.assertEqual(code, 2)
        self.assertIn("đã tồn tại", err)
        self.assertFalse((self.root / CONTENT_ID / "manifest.json").exists())

    # ------------------------------------------------------------------ ghi thật

    def test_yes_writes_caption_and_manifest_with_matching_hash(self):
        dry_code, dry_out, _ = self.run_cli(self.argv())
        self.assertEqual(dry_code, 0)
        package_hash = expected_package_hash(TEXT)
        self.assertIn(package_hash, dry_out)

        self.write_package()

        caption = self.root / CONTENT_ID / CAPTION_RELPATH
        self.assertEqual(caption.read_text(encoding="utf-8"), TEXT)
        self.assertEqual(caption.read_bytes(), TEXT.encode("utf-8"))

        manifest = package.read_manifest(self.root, CONTENT_ID)
        self.assertEqual(manifest["state"], "packaged")
        self.assertEqual(manifest["content_id"], CONTENT_ID)
        self.assertEqual(manifest["channel"], "vn")
        self.assertEqual(manifest["targets"], ["telegram-channel"])
        self.assertEqual(
            manifest["files"], {CAPTION_RELPATH: caption_digest(TEXT)}
        )
        self.assertEqual(manifest["package_hash"], package_hash)
        self.assertEqual(package.current_hash_of(CONTENT_ID, self.root), package_hash)
        self.assertEqual(manifest["trial"]["qa"], "skipped")

    def test_yes_reads_a_multiline_caption_from_a_utf8_file(self):
        text = "Dòng một\nDòng hai — tiếng Việt\n\n#thử"
        text_file = self.base / "caption.txt"
        text_file.write_text(text, encoding="utf-8")

        code, _, err = self.run_cli(
            [
                "--root",
                str(self.root),
                "--content-id",
                CONTENT_ID,
                "--text-file",
                str(text_file),
                "--yes",
            ]
        )

        self.assertEqual(code, 0, msg=err)
        caption = self.root / CONTENT_ID / CAPTION_RELPATH
        self.assertEqual(caption.read_text(encoding="utf-8"), text)
        self.assertEqual(
            package.current_hash_of(CONTENT_ID, self.root),
            expected_package_hash(text),
        )

    def test_custom_target_is_written_and_deduplicated(self):
        code, _, err = self.run_cli(
            self.argv("--yes", "--target", "telegram-thu")
        )

        self.assertEqual(code, 0, msg=err)
        manifest = package.read_manifest(self.root, CONTENT_ID)
        self.assertEqual(manifest["targets"], ["telegram-thu"])

    def test_second_write_is_refused(self):
        self.write_package()
        before = (self.root / CONTENT_ID / CAPTION_RELPATH).read_bytes()

        code, _, err = self.run_cli(self.argv("--yes", text="Nội dung khác"))

        self.assertEqual(code, 2)
        self.assertIn("không ghi đè", err)
        self.assertEqual(
            (self.root / CONTENT_ID / CAPTION_RELPATH).read_bytes(), before
        )

    # ------------------------------------------------------------------ từ chối

    def test_existing_package_directory_is_refused(self):
        directory = self.root / CONTENT_ID
        directory.mkdir()

        code, _, err = self.run_cli(self.argv("--yes"))

        self.assertEqual(code, 2)
        self.assertIn("đã tồn tại", err)
        self.assertEqual(list(directory.iterdir()), [])

    def test_symlink_package_directory_is_refused(self):
        outside = self.base / "outside"
        outside.mkdir()
        (self.root / CONTENT_ID).symlink_to(outside, target_is_directory=True)

        code, _, err = self.run_cli(self.argv("--yes"))

        self.assertEqual(code, 2)
        self.assertIn("symlink", err)
        self.assertTrue((self.root / CONTENT_ID).is_symlink())
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual([entry.name for entry in self.root.iterdir()], [CONTENT_ID])

    def test_invalid_content_id_is_refused(self):
        for content_id in (
            "VN-9001",
            "vn_9001",
            "vn-",
            "-9001",
            "vn-9001/x",
            "../vn-1",
            "vn-1234567890",
            "",
        ):
            with self.subTest(content_id=content_id):
                code, _, err = self.run_cli(
                    self.argv("--yes", content_id=content_id)
                )
                self.assertEqual(code, 2)
                self.assertTrue(err.strip())
                self.assertEqual(list(self.root.iterdir()), [])

    def test_empty_or_whitespace_caption_is_refused(self):
        for text in ("", "   ", "\n\t \n"):
            with self.subTest(text=text):
                code, _, err = self.run_cli(self.argv("--yes", text=text))
                self.assertEqual(code, 2)
                self.assertIn("rỗng", err)
                self.assertFalse((self.root / CONTENT_ID).exists())

    def test_caption_over_the_telegram_limit_is_refused(self):
        code, _, err = self.run_cli(self.argv("--yes", text="a" * 4097))

        self.assertEqual(code, 2)
        self.assertIn("4096", err)
        self.assertFalse((self.root / CONTENT_ID).exists())

    def test_caption_over_the_limit_by_utf16_units_is_refused(self):
        # 2049 emoji: 2049 ký tự nhưng 4098 đơn vị UTF-16 — Telegram đếm UTF-16.
        text = "😀" * 2049
        self.assertLessEqual(len(text), 4096)

        code, _, err = self.run_cli(self.argv("--yes", text=text))

        self.assertEqual(code, 2)
        self.assertIn("UTF-16", err)
        self.assertFalse((self.root / CONTENT_ID).exists())

    def test_caption_exactly_at_the_limit_is_accepted(self):
        text = "a" * 4096

        code, _, err = self.run_cli(self.argv("--yes", text=text))

        self.assertEqual(code, 0, msg=err)
        self.assertEqual(
            package.current_hash_of(CONTENT_ID, self.root),
            expected_package_hash(text),
        )

    def test_non_utf8_text_file_is_refused(self):
        text_file = self.base / "caption.bin"
        text_file.write_bytes(b"\xff\xfe\x00abc")

        code, _, err = self.run_cli(
            [
                "--root",
                str(self.root),
                "--content-id",
                CONTENT_ID,
                "--text-file",
                str(text_file),
                "--yes",
            ]
        )

        self.assertEqual(code, 2)
        self.assertIn("UTF-8", err)
        self.assertFalse((self.root / CONTENT_ID).exists())

    def test_missing_root_directory_is_refused_and_not_created(self):
        missing = self.base / "khong-co"

        code, _, err = self.run_cli(
            [
                "--root",
                str(missing),
                "--content-id",
                CONTENT_ID,
                "--text",
                TEXT,
                "--yes",
            ]
        )

        self.assertEqual(code, 2)
        self.assertIn("thư mục", err)
        self.assertFalse(missing.exists())

    def test_invalid_targets_are_refused(self):
        for extra in (
            ("--target", ""),
            ("--target", "telegram main"),
            ("--target", "telegram-channel", "--target", "telegram-channel"),
            ("--target", "a=b"),
        ):
            with self.subTest(extra=extra):
                code, _, err = self.run_cli(self.argv("--yes", *extra))
                self.assertEqual(code, 2)
                self.assertIn("--target", err)
                self.assertFalse((self.root / CONTENT_ID).exists())

    # ------------------------------------------------------------------ đường duyệt/đăng

    def make_approval_service(self):
        fake = FakeTelegram()
        queue_path = str(self.base / "ops.db")
        queue = OpsQueue(queue_path)
        self.addCleanup(queue.close)
        store = ApprovalStore(str(self.base / "approvals.db"))
        self.addCleanup(store.close)
        settings = ApprovalSettings(
            chat_id=CHAT_ID,
            message_thread_id=THREAD_ID,
            owner_id=OWNER,
            target_queues={"telegram-channel": queue_path},
            state_db=str(self.base / "approvals.db"),
        )
        service = ApprovalService(
            settings,
            store,
            {"telegram-channel": queue},
            bot_token=TOKEN,
            transport=fake,
            packages_root=str(self.root),
            clock=lambda: NOW,
        )
        return service, fake, queue

    def test_produced_package_is_accepted_by_approval_and_runner(self):
        from runner import TELEGRAM_CAPTION_RELPATH, telegram_load_text

        self.assertEqual(CAPTION_RELPATH, TELEGRAM_CAPTION_RELPATH)
        self.write_package()
        expected_hash = package.current_hash_of(CONTENT_ID, self.root)
        self.assertIsNotNone(expected_hash)

        service, fake, queue = self.make_approval_service()
        request = service.post_request(CONTENT_ID, now=NOW)
        self.assertEqual(request.package_hash, expected_hash)
        self.assertEqual(request.targets, ("telegram-channel",))
        # Gói thử chỉ có chữ: không có video để xem, nhưng tin duyệt vẫn gửi như cũ.
        self.assertIsNone(request.video_message_id)
        self.assertEqual(
            [call["method"] for call in fake.calls if call["method"] == "sendVideo"],
            [],
        )
        self.assertNotIn("reply_parameters", fake.calls[-1]["body"])

        fake.updates.append(
            callback_update(
                11,
                f"approve:package:{request.short_id}",
                message_id=int(request.message_id),
            )
        )
        outcomes = service.tick(now=NOW + 1)

        self.assertEqual(len(outcomes), 1)
        self.assertTrue(outcomes[0].authorized)
        self.assertEqual(outcomes[0].accounts, ("telegram-channel",))
        job = queue.get(CONTENT_ID, "telegram-channel")
        self.assertIsNotNone(job)
        self.assertEqual(job.state, State.QUEUED)
        self.assertEqual(job.approved_hash, expected_hash)
        self.assertEqual(telegram_load_text(self.root)(CONTENT_ID), TEXT)


if __name__ == "__main__":
    unittest.main()
