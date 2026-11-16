"""Test T038: nối Telegram Channel vào vòng lặp Ops.

Transport giả và SQLite/temp dir, không gọi mạng. Phủ: binding duy nhất khi đủ cấu hình,
một dòng log khi thiếu token/chat id, đăng đúng một lần, hash lệch thì `failed` và không
gọi mạng, đọc `captions/telegram.txt` thật (kể cả traversal/symlink/rỗng/hỏng UTF-8),
khởi động lại khi job `sending` không đăng trùng, và token không xuất hiện trong log.
"""
import json
import logging
import pathlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import package
from ops_queue import OpsQueue, PermanentError, State, job_key
import runner as runner_module
from runner import (
    build_approvals,
    build_telegram_channel,
    telegram_load_text,
)
from telegram_channel import TelegramChannel

CONTENT_ID = 'vn-0001'
ACCOUNT = 'telegram-channel'
CHAT_ID = '@kenh_thu_nghiem'
TOKEN = '123456:fake-token'
CAPTION = 'Một chuyện có thật.\n#bietthem\n'


def write_package(root: Path, content_id: str = CONTENT_ID, caption: str = CAPTION) -> dict:
    """Dựng gói thật bằng helper của ``package.py``; trả manifest đã đọc lại."""
    directory = root / content_id
    (directory / 'captions').mkdir(parents=True, exist_ok=True)
    (directory / 'script.yaml').write_text('version: 1\n', encoding='utf-8')
    (directory / 'captions' / 'telegram.txt').write_text(caption, encoding='utf-8')
    files = package.collect_file_hashes(
        root, content_id, ['script.yaml', 'captions/telegram.txt']
    )
    package.write_manifest(
        root,
        content_id,
        {
            'version': 1,
            'content_id': content_id,
            'channel': content_id.partition('-')[0],
            'format': 'short',
            'state': 'packaged',
            'files': files,
            'ai_disclosure': {'synthetic_voice': True, 'synthetic_images': False},
            'brand_guard': {},
            'targets': [ACCOUNT],
        },
    )
    return package.read_manifest(root, content_id)


class FakeTransport:
    """Ghi lại lời gọi và trả ``message_id``; không chạm mạng."""

    def __init__(self, message_id: int | str = 9) -> None:
        self.calls: list[dict] = []
        self.message_id = message_id

    def __call__(self, url: str, data: bytes, timeout: float):
        self.calls.append(
            {'url': url, 'body': json.loads(data.decode('utf-8')), 'timeout': timeout}
        )
        return 200, json.dumps(
            {'ok': True, 'result': {'message_id': self.message_id}}
        ).encode('utf-8')


class CrashAfterPostTransport:
    """Nền tảng đã nhận bài nhưng phản hồi mất: chỉ ghi ``remote`` rồi ném."""

    def __init__(self, remote: dict) -> None:
        self.remote = remote
        self.calls = 0

    def __call__(self, url: str, data: bytes, timeout: float):
        self.calls += 1
        self.remote[job_key(CONTENT_ID, ACCOUNT)] = '42'
        raise RuntimeError('mất phản hồi sau khi Telegram đã nhận bài')


class UnauthorizedTransport:
    """4xx: lỗi hẳn, thông điệp không được chứa token (channel tự thay bằng nhãn)."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, url: str, data: bytes, timeout: float):
        self.calls += 1
        return 401, b'{"ok": false, "description": "Unauthorized"}'


class TelegramEnvTest(unittest.TestCase):
    """Khung dựng môi trường đầy đủ: gói thật + phần duyệt thật trong temp dir."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.packages = self.root / 'packages'
        self.packages.mkdir()
        self.manifest = write_package(self.packages)

    def env(self, **overrides) -> dict:
        env = {
            'APPROVAL_ENABLED': '1',
            'APPROVAL_TELEGRAM_CHAT_ID': '-1001234567890',
            'APPROVAL_TELEGRAM_THREAD_ID': '42',
            'TELEGRAM_OWNER_ID': '111',
            'TELEGRAM_CHANNEL_BOT_TOKEN': TOKEN,
            'TELEGRAM_CHANNEL_CHAT_ID': CHAT_ID,
            'APPROVAL_STATE_DB': str(self.root / 'approvals.db'),
            'APPROVAL_TARGET_QUEUES': f'{ACCOUNT}={self.root / "telegram.db"}',
            'PACKAGES_ROOT': str(self.packages),
        }
        env.update(overrides)
        return env

    def approvals(self, **overrides):
        built = build_approvals(self.env(**overrides), transport=FakeTransport())
        if built is not None:
            self.addCleanup(built.close)
        return built


class BuildTelegramChannelTest(TelegramEnvTest):
    def test_default_account_is_telegram_channel(self):
        self.assertEqual(runner_module.DEFAULT_TELEGRAM_TARGET, 'telegram-channel')

    def test_full_config_returns_exactly_one_binding_on_the_approvals_queue(self):
        approvals = self.approvals()
        self.assertIsNotNone(approvals)
        transport = FakeTransport()

        built = build_telegram_channel(
            self.env(), approvals=approvals, transport=transport
        )

        self.assertIsNotNone(built)
        self.assertEqual(built.account, ACCOUNT)
        # Dùng lại đúng đối tượng OpsQueue của phần duyệt: không mở kết nối thứ hai.
        self.assertIs(built.queue, approvals.account_queues[ACCOUNT])
        self.assertIsInstance(built.platform, TelegramChannel)
        self.assertEqual(len(built.binding), 3)
        self.assertIs(built.binding[0], built.queue)

    def test_missing_token_or_chat_id_logs_one_line_and_keeps_ops_running(self):
        approvals = self.approvals()
        for name in ('TELEGRAM_CHANNEL_BOT_TOKEN', 'TELEGRAM_CHANNEL_CHAT_ID'):
            with self.subTest(name=name):
                env = self.env(**{name: ''})
                with self.assertLogs(level=logging.WARNING) as logs:
                    built = build_telegram_channel(env, approvals=approvals)
                self.assertIsNone(built)
                self.assertEqual(len(logs.records), 1)
                self.assertIn(name, logs.output[0])
                self.assertNotIn(TOKEN, logs.output[0])

    def test_target_must_have_a_queue_in_approval_target_queues(self):
        approvals = self.approvals()
        with self.assertLogs(level=logging.WARNING) as logs:
            built = build_telegram_channel(
                self.env(TELEGRAM_CHANNEL_TARGET='telegram-khac'), approvals=approvals
            )
        self.assertIsNone(built)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('APPROVAL_TARGET_QUEUES', logs.output[0])

    def test_channel_without_approvals_disables_with_one_line(self):
        with self.assertLogs(level=logging.WARNING) as logs:
            built = build_telegram_channel(self.env(), approvals=None)
        self.assertIsNone(built)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('APPROVAL_ENABLED', logs.output[0])

    def test_token_never_appears_in_logs(self):
        approvals = self.approvals()
        transport = FakeTransport()
        records: list[logging.LogRecord] = []

        class Capture(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records.append(record)

        handler = Capture()
        root = logging.getLogger()
        root.addHandler(handler)
        self.addCleanup(root.removeHandler, handler)

        built = build_telegram_channel(
            self.env(), approvals=approvals, transport=transport
        )
        built.queue.approve(
            CONTENT_ID, ACCOUNT, self.manifest['package_hash'], run_at=0
        )
        built.queue.publish_due(1.0, built.platform, built.current_hash_of)

        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(built.queue.get(CONTENT_ID, ACCOUNT).state, State.SENT)
        logged = '\n'.join(record.getMessage() for record in records)
        self.assertNotIn(TOKEN, logged)

        # Nhánh lỗi hẳn: thông điệp lưu trong job cũng không được chứa token.
        write_package(self.packages, 'vn-0002', 'Caption thứ hai.\n')
        failing = build_telegram_channel(
            self.env(), approvals=approvals, transport=UnauthorizedTransport()
        )
        failing.queue.approve(
            'vn-0002', ACCOUNT, package.current_hash_of('vn-0002', self.packages), 0
        )
        failing.queue.publish_due(1.0, failing.platform, failing.current_hash_of)

        failed = failing.queue.get('vn-0002', ACCOUNT)
        self.assertEqual(failed.state, State.FAILED)
        self.assertNotIn(TOKEN, failed.last_error or '')
        self.assertNotIn(TOKEN, '\n'.join(record.getMessage() for record in records))


class MainWiringTest(TelegramEnvTest):
    def run_main(self, env: dict) -> tuple:
        approvals = build_approvals(env, transport=FakeTransport())
        self.assertIsNotNone(approvals)
        seen: dict = {}

        def fake_run_loop(bindings, *args, **kwargs):
            seen['bindings'] = tuple(bindings)

        with mock.patch.object(
            runner_module, 'build_approvals', return_value=approvals
        ), mock.patch.object(
            runner_module, 'build_reports', return_value=None
        ), mock.patch.object(
            runner_module, 'build_dispatcher', return_value=None
        ), mock.patch.object(
            runner_module, 'ensure_shared_store'
        ), mock.patch.object(
            runner_module, 'run_loop', side_effect=fake_run_loop
        ):
            runner_module.main(Path(self.tmp.name) / 'heartbeat', env=env)
        return seen['bindings'], approvals

    def test_main_passes_exactly_one_telegram_binding(self):
        bindings, approvals = self.run_main(self.env())

        self.assertEqual(len(bindings), 1)
        queue, platform, current_hash_of = bindings[0]
        self.assertIs(queue, approvals.account_queues[ACCOUNT])
        self.assertIsInstance(platform, TelegramChannel)
        self.assertEqual(current_hash_of(CONTENT_ID), self.manifest['package_hash'])

    def test_main_keeps_running_without_chat_id(self):
        with self.assertLogs(level=logging.WARNING) as logs:
            bindings, _approvals = self.run_main(self.env(TELEGRAM_CHANNEL_CHAT_ID=''))

        self.assertEqual(bindings, ())
        named = [
            record
            for record in logs.records
            if 'TELEGRAM_CHANNEL_CHAT_ID' in record.getMessage()
        ]
        self.assertEqual(len(named), 1)

    def test_main_keeps_running_without_token(self):
        env = self.env(TELEGRAM_CHANNEL_BOT_TOKEN='')
        seen: dict = {}

        def fake_run_loop(bindings, *args, **kwargs):
            seen['bindings'] = tuple(bindings)

        with mock.patch.object(
            runner_module, 'build_approvals', return_value=None
        ), mock.patch.object(
            runner_module, 'build_reports', return_value=None
        ), mock.patch.object(
            runner_module, 'build_dispatcher', return_value=None
        ), mock.patch.object(
            runner_module, 'ensure_shared_store'
        ), mock.patch.object(
            runner_module, 'run_loop', side_effect=fake_run_loop
        ), self.assertLogs(level=logging.WARNING) as logs:
            runner_module.main(Path(self.tmp.name) / 'heartbeat', env=env)

        self.assertEqual(seen['bindings'], ())
        named = [
            record
            for record in logs.records
            if 'TELEGRAM_CHANNEL_BOT_TOKEN' in record.getMessage()
        ]
        self.assertEqual(len(named), 1)


class PublishTest(TelegramEnvTest):
    def build(self, transport=None, lookup=None):
        approvals = self.approvals()
        built = build_telegram_channel(
            self.env(),
            approvals=approvals,
            transport=transport or FakeTransport(),
            lookup=lookup,
        )
        self.assertIsNotNone(built)
        return built

    def test_approved_package_is_posted_exactly_once(self):
        transport = FakeTransport()
        built = self.build(transport=transport)
        built.queue.approve(
            CONTENT_ID, ACCOUNT, self.manifest['package_hash'], run_at=0
        )

        processed = built.queue.publish_due(1.0, built.platform, built.current_hash_of)

        self.assertEqual(len(processed), 1)
        job = built.queue.get(CONTENT_ID, ACCOUNT)
        self.assertEqual((job.state, job.remote_id), (State.SENT, '9'))
        self.assertEqual(len(transport.calls), 1)
        call = transport.calls[0]
        self.assertTrue(call['url'].endswith('/sendMessage'))
        self.assertEqual(call['body']['chat_id'], CHAT_ID)
        self.assertEqual(call['body']['text'], CAPTION)

        self.assertEqual(
            built.queue.publish_due(2.0, built.platform, built.current_hash_of), []
        )
        self.assertEqual(len(transport.calls), 1)
        # Wiring production (không truyền lookup) là fail closed, nhưng job `queued` bình
        # thường không bị hỏi khoá: bài vẫn đăng một lần như trên.
        with self.assertRaises(PermanentError):
            built.platform.find_by_key(job_key(CONTENT_ID, ACCOUNT))

    def test_hash_mismatch_fails_the_job_without_calling_the_network(self):
        transport = FakeTransport()
        built = self.build(transport=transport)
        built.queue.approve(
            CONTENT_ID, ACCOUNT, self.manifest['package_hash'], run_at=0
        )
        (self.packages / CONTENT_ID / 'captions' / 'telegram.txt').write_text(
            'Nội dung bị đổi sau khi duyệt.\n', encoding='utf-8'
        )

        processed = built.queue.publish_due(1.0, built.platform, built.current_hash_of)

        job = built.queue.get(CONTENT_ID, ACCOUNT)
        self.assertEqual(job.state, State.FAILED)
        self.assertIn('Hash', job.last_error)
        self.assertEqual(processed[0].state, State.FAILED)
        self.assertEqual(transport.calls, [])

    def test_restart_while_sending_without_lookup_fails_closed(self):
        """Production không có chỉ mục: job `sending` -> `failed`, không đăng lại."""
        remote: dict = {}
        crash = CrashAfterPostTransport(remote)
        built = self.build(transport=crash)  # không truyền lookup
        built.queue.approve(
            CONTENT_ID, ACCOUNT, self.manifest['package_hash'], run_at=0
        )

        with self.assertRaises(RuntimeError):
            built.queue.publish_due(1.0, built.platform, built.current_hash_of)
        self.assertEqual(built.queue.get(CONTENT_ID, ACCOUNT).state, State.SENDING)
        with self.assertRaises(PermanentError):
            built.platform.find_by_key(job_key(CONTENT_ID, ACCOUNT))

        # "Khởi động lại": mở lại đúng DB đó, cùng kênh không có lookup.
        built.queue.close()
        restarted = OpsQueue(str(self.root / 'telegram.db'))
        self.addCleanup(restarted.close)

        processed = restarted.publish_due(2.0, built.platform, built.current_hash_of)

        job = restarted.get(CONTENT_ID, ACCOUNT)
        self.assertEqual(job.state, State.FAILED)
        self.assertIsNone(job.remote_id)
        self.assertIn('khong the xac minh', job.last_error)
        self.assertEqual(processed, [])
        self.assertEqual(crash.calls, 1)  # không đăng lần hai

    def test_restart_while_sending_with_lookup_does_not_post_twice(self):
        remote: dict = {}
        crash = CrashAfterPostTransport(remote)
        approvals = self.approvals()
        lookup_calls: list[str] = []

        def lookup(key: str):
            lookup_calls.append(key)
            return remote.get(key)

        built = build_telegram_channel(
            self.env(), approvals=approvals, transport=crash, lookup=lookup
        )
        self.assertIsNotNone(built)
        built.queue.approve(
            CONTENT_ID, ACCOUNT, self.manifest['package_hash'], run_at=0
        )

        # Tiến trình chết đúng sau khi nền tảng đã nhận bài (job còn 'sending').
        with self.assertRaises(RuntimeError):
            built.queue.publish_due(1.0, built.platform, built.current_hash_of)
        self.assertEqual(built.queue.get(CONTENT_ID, ACCOUNT).state, State.SENDING)

        # "Khởi động lại": đóng kết nối cũ rồi mở lại đúng DB đó, cùng kênh có lookup.
        built.queue.close()
        restarted = OpsQueue(str(self.root / 'telegram.db'))
        self.addCleanup(restarted.close)
        self.assertEqual(
            built.platform.find_by_key(job_key(CONTENT_ID, ACCOUNT)), '42'
        )

        processed = restarted.publish_due(2.0, built.platform, built.current_hash_of)

        job = restarted.get(CONTENT_ID, ACCOUNT)
        self.assertEqual((job.state, job.remote_id), (State.SENT, '42'))
        # `recover_inflight` chạy trước lượt đăng nên không có job nào cần gửi lại.
        self.assertEqual(processed, [])
        self.assertEqual(crash.calls, 1)
        self.assertIn(job_key(CONTENT_ID, ACCOUNT), lookup_calls)


class LoadTextTest(TelegramEnvTest):
    def loader(self):
        return telegram_load_text(self.packages)

    def test_reads_the_caption_written_by_run_package(self):
        self.assertEqual(self.loader()(CONTENT_ID), CAPTION)

    def test_current_hash_of_matches_the_package_hash_from_real_files(self):
        built = build_telegram_channel(self.env(), approvals=self.approvals())
        self.assertIsNotNone(built)
        self.assertEqual(
            built.current_hash_of(CONTENT_ID), self.manifest['package_hash']
        )

    def test_missing_caption_raises(self):
        (self.packages / CONTENT_ID / 'captions' / 'telegram.txt').unlink()
        with self.assertRaises(PermanentError):
            self.loader()(CONTENT_ID)

    def test_empty_caption_raises(self):
        (self.packages / CONTENT_ID / 'captions' / 'telegram.txt').write_text(
            '   \n', encoding='utf-8'
        )
        with self.assertRaises(PermanentError):
            self.loader()(CONTENT_ID)

    def test_non_utf8_caption_raises(self):
        (self.packages / CONTENT_ID / 'captions' / 'telegram.txt').write_bytes(
            b'\xff\xfe\x00'
        )
        with self.assertRaises(PermanentError):
            self.loader()(CONTENT_ID)

    def test_unsafe_content_ids_are_rejected(self):
        for content_id in ('../etc/passwd', 'vn-1/../../x', '.', '', 'VN-0001'):
            with self.subTest(content_id=content_id):
                with self.assertRaises(PermanentError):
                    self.loader()(content_id)

    def test_symlinked_caption_is_rejected(self):
        outside = self.root / 'outside.txt'
        outside.write_text('Nội dung ngoài kho gói.\n', encoding='utf-8')
        caption = self.packages / CONTENT_ID / 'captions' / 'telegram.txt'
        caption.unlink()
        caption.symlink_to(outside)

        with self.assertRaises(PermanentError):
            self.loader()(CONTENT_ID)


if __name__ == '__main__':
    unittest.main()
