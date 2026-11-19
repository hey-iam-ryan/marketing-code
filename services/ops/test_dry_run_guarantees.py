"""Kiểm thử cam kết dry-run T019: một gói một lần đăng, khôi phục sau tắt máy,
báo cáo sáng đúng hẹn theo múi giờ cấu hình, và mã Ops không có chuỗi giống bí mật.

Chạy: python3.13 -m unittest test_dry_run_guarantees
Mọi thứ chạy cục bộ với SQLite tạm, transport giả và thời gian tiêm; không gọi mạng,
không dùng token thật.
"""
import datetime as dt
import json
import pathlib
import sys
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import package  # noqa: E402
from ops_queue import OpsQueue, PermanentError, State, TransientError, job_key  # noqa: E402
from reports import (  # noqa: E402
    ReportKind,
    ReportRunner,
    ReportSchedule,
    ReportSettings,
    ReportStateStore,
    report_settings_from_env,
)
from runner import build_approvals, build_telegram_channel  # noqa: E402

CONTENT_ID = 'vn-9001'
ACCOUNT = 'telegram-channel'
CHAT_ID = '-1001234567890'
THREAD_ID = 42
OWNER_ID = 111
TOKEN = '123456:fake-token'
HASH = 'sha256:' + 'a' * 64
NOW = 1_800_000_000.0
TOKYO = 'Asia/Tokyo'


def write_text_package(root: Path, content_id: str = CONTENT_ID) -> dict:
    """Gói chỉ chữ, đủ cho luồng duyệt -> hàng đợi -> đăng Telegram."""
    directory = root / content_id
    (directory / 'captions').mkdir(parents=True, exist_ok=True)
    (directory / 'script.yaml').write_text('version: 1\n', encoding='utf-8')
    (directory / 'captions' / 'telegram.txt').write_text(
        'Bài thử dry-run T019.\n#bietthem\n', encoding='utf-8'
    )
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
            'ai_disclosure': {'synthetic_voice': False, 'synthetic_images': False},
            'brand_guard': {'score': 4, 'passed': True},
            'targets': [ACCOUNT],
        },
    )
    return package.read_manifest(root, content_id)


class RecordingPlatform:
    """Nền tảng giả: ghi lời gọi, có thể chết trước/sau khi nhận bài và lỗi tra cứu."""

    def __init__(self) -> None:
        self.remote: dict[str, str] = {}
        self.publish_calls = 0
        self.lookup_calls = 0
        self.lookup_error: Exception | None = None
        self.crash_before_accept = False
        self.crash_after_accept = False

    def find_by_key(self, key: str) -> str | None:
        self.lookup_calls += 1
        if self.lookup_error is not None:
            raise self.lookup_error
        return self.remote.get(key)

    def publish(self, key: str, payload) -> str:
        self.publish_calls += 1
        if self.crash_before_accept:
            raise RuntimeError('tiến trình chết trước khi nền tảng nhận bài')
        remote_id = f'remote-{self.publish_calls}'
        self.remote[key] = remote_id
        if self.crash_after_accept:
            raise RuntimeError('tiến trình chết sau khi nền tảng nhận bài')
        return remote_id


class QueueFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = str(Path(self.tmp.name) / 'ops.db')
        self.queue = OpsQueue(self.db_path)
        self.addCleanup(self.queue.close)
        self.platform = RecordingPlatform()

    def reopen(self) -> None:
        self.queue.close()
        self.queue = OpsQueue(self.db_path)
        self.addCleanup(self.queue.close)

    def current_hash(self, _content_id: str) -> str:
        return HASH


class OnePackageOnePublishTest(QueueFixture):
    """Tiêu chí 1: một gói đi trọn từ lệnh đăng tới đã đăng, không trùng."""

    def test_approved_package_is_published_once_and_then_stays_sent(self):
        self.queue.approve(CONTENT_ID, ACCOUNT, HASH, run_at=0)

        first = self.queue.publish_due(1.0, self.platform, self.current_hash)
        second = self.queue.publish_due(2.0, self.platform, self.current_hash)

        job = self.queue.get(CONTENT_ID, ACCOUNT)
        self.assertEqual([item.state for item in first], [State.SENT])
        self.assertEqual(second, [])
        self.assertEqual((job.state, job.remote_id), (State.SENT, 'remote-1'))
        self.assertEqual(self.platform.publish_calls, 1)

    def test_same_package_and_target_approved_twice_yields_one_publish(self):
        self.queue.approve(CONTENT_ID, ACCOUNT, HASH, run_at=0)
        self.queue.approve(CONTENT_ID, ACCOUNT, HASH, run_at=0)
        self.assertEqual(len(self.queue.list_jobs()), 1)

        self.queue.publish_due(1.0, self.platform, self.current_hash)

        self.assertEqual(len(self.queue.list_jobs()), 1)
        self.assertEqual(self.platform.publish_calls, 1)
        self.assertEqual(self.queue.get(CONTENT_ID, ACCOUNT).state, State.SENT)

    def test_approval_after_publish_never_republishes(self):
        self.queue.approve(CONTENT_ID, ACCOUNT, HASH, run_at=0)
        self.queue.publish_due(1.0, self.platform, self.current_hash)

        self.queue.approve(CONTENT_ID, ACCOUNT, HASH, run_at=0)
        self.queue.publish_due(2.0, self.platform, self.current_hash)

        self.assertEqual(len(self.queue.list_jobs()), 1)
        self.assertEqual(self.platform.publish_calls, 1)

    def test_restart_with_a_queued_job_publishes_once(self):
        self.queue.approve(CONTENT_ID, ACCOUNT, HASH, run_at=0)
        self.reopen()

        self.queue.publish_due(1.0, self.platform, self.current_hash)
        self.queue.publish_due(2.0, self.platform, self.current_hash)

        self.assertEqual(self.platform.publish_calls, 1)
        self.assertEqual(self.queue.get(CONTENT_ID, ACCOUNT).state, State.SENT)

    def test_second_approval_while_sending_does_not_queue_another_publish(self):
        self.queue.approve(CONTENT_ID, ACCOUNT, HASH, run_at=0)
        self.platform.crash_before_accept = True
        with self.assertRaises(RuntimeError):
            self.queue.publish_due(1.0, self.platform, self.current_hash)
        self.assertEqual(self.queue.get(CONTENT_ID, ACCOUNT).state, State.SENDING)

        self.queue.approve(CONTENT_ID, ACCOUNT, HASH, run_at=0)
        self.assertEqual(self.queue.get(CONTENT_ID, ACCOUNT).state, State.SENDING)

        self.platform.crash_before_accept = False
        self.queue.publish_due(2.0, self.platform, self.current_hash)
        self.queue.publish_due(3.0, self.platform, self.current_hash)

        self.assertEqual(len(self.queue.list_jobs()), 1)
        self.assertEqual(self.platform.publish_calls, 2)
        self.assertEqual(self.queue.get(CONTENT_ID, ACCOUNT).state, State.SENT)

    def test_dedupe_is_per_content_and_account(self):
        self.queue.approve(CONTENT_ID, ACCOUNT, HASH, run_at=0)
        self.queue.approve(CONTENT_ID, 'telegram-main', HASH, run_at=0)

        self.queue.publish_due(1.0, self.platform, self.current_hash)

        self.assertEqual(self.platform.publish_calls, 2)
        self.assertEqual(
            {job.account for job in self.queue.list_jobs()}, {ACCOUNT, 'telegram-main'}
        )
        # Khóa chống trùng phải gồm tài khoản: nếu chỉ theo nội dung, lúc khôi phục sau
        # khi máy tắt, tài khoản thứ hai sẽ nhận nhầm remote_id của tài khoản thứ nhất.
        self.assertNotEqual(
            job_key(CONTENT_ID, ACCOUNT),
            job_key(CONTENT_ID, 'telegram-main'),
        )
        self.assertEqual(
            len({job_key(job.content_id, job.account) for job in self.queue.list_jobs()}), 2
        )


class ApprovalTransport:
    """Bot API giả cho phần duyệt: getUpdates, sendMessage, callback, edit."""

    def __init__(self) -> None:
        self.updates: list[dict] = []
        self.calls: list[tuple[str, dict]] = []
        self._message_id = 100

    def __call__(self, url: str, data: bytes, _timeout: float):
        method = url.rsplit('/', 1)[-1]
        body = json.loads(data.decode('utf-8'))
        self.calls.append((method, body))
        if method == 'getUpdates':
            offset = body.get('offset', 0)
            result = [u for u in self.updates if u['update_id'] >= offset]
            return 200, json.dumps({'ok': True, 'result': result}).encode('utf-8')
        if method in ('sendMessage', 'sendVideo'):
            self._message_id += 1
            return 200, json.dumps(
                {'ok': True, 'result': {'message_id': self._message_id}}
            ).encode('utf-8')
        if method == 'getMe':
            return 200, json.dumps(
                {'ok': True, 'result': {'id': 1, 'is_bot': True}}
            ).encode('utf-8')
        return 200, json.dumps({'ok': True, 'result': True}).encode('utf-8')

    def press_approve(self, request, update_id: int) -> None:
        self.updates.append(
            {
                'update_id': update_id,
                'callback_query': {
                    'id': f'callback-{update_id}',
                    'from': {'id': OWNER_ID},
                    'data': f'approve:package:{request.short_id}',
                    'message': {
                        'message_id': int(request.message_id),
                        'chat': {'id': int(CHAT_ID)},
                        'message_thread_id': THREAD_ID,
                    },
                },
            }
        )


class PublishTransport:
    """Transport giả của Publisher: mỗi sendMessage trả một message_id mới."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self._message_id = 900

    def __call__(self, url: str, data: bytes, _timeout: float):
        self.calls.append(
            {'method': url.rsplit('/', 1)[-1], 'body': json.loads(data.decode('utf-8'))}
        )
        if url.endswith('/sendMessage'):
            self._message_id += 1
            return 200, json.dumps(
                {'ok': True, 'result': {'message_id': self._message_id}}
            ).encode('utf-8')
        return 200, json.dumps({'ok': True, 'result': True}).encode('utf-8')


class ApprovalToPublishedTest(unittest.TestCase):
    """Tiêu chí 1, đường thật: post_request -> bấm ✅ -> OpsQueue -> Publisher."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.packages = self.root / 'packages'
        self.packages.mkdir()
        self.manifest = write_text_package(self.packages)
        self.approval_transport = ApprovalTransport()
        self.env = {
            'APPROVAL_ENABLED': '1',
            'APPROVAL_TELEGRAM_CHAT_ID': CHAT_ID,
            'APPROVAL_TELEGRAM_THREAD_ID': str(THREAD_ID),
            'TELEGRAM_OWNER_ID': str(OWNER_ID),
            'TELEGRAM_CHANNEL_BOT_TOKEN': TOKEN,
            'TELEGRAM_CHANNEL_CHAT_ID': '@kenh_thu_nghiem',
            'APPROVAL_STATE_DB': str(self.root / 'approvals.db'),
            'APPROVAL_TARGET_QUEUES': f'{ACCOUNT}={self.root / "ops.db"}',
            'PACKAGES_ROOT': str(self.packages),
        }

    def build(self):
        approvals = build_approvals(
            self.env, transport=self.approval_transport, clock=lambda: NOW
        )
        self.assertIsNotNone(approvals)
        self.addCleanup(approvals.close)
        publish_transport = PublishTransport()
        built = build_telegram_channel(
            self.env, approvals=approvals, transport=publish_transport
        )
        self.assertIsNotNone(built)
        return approvals, built, publish_transport

    def test_package_goes_from_post_request_to_one_published_message(self):
        approvals, built, publish = self.build()
        request = approvals.service.post_request(CONTENT_ID)

        self.approval_transport.press_approve(request, update_id=1)
        outcomes = approvals.tick(NOW)
        self.assertEqual([outcome.accounts for outcome in outcomes], [(ACCOUNT,)])
        queued = built.queue.get(CONTENT_ID, ACCOUNT)
        self.assertEqual(queued.state, State.QUEUED)
        self.assertEqual(queued.approved_hash, self.manifest['package_hash'])

        built.queue.publish_due(NOW + 1, built.platform, built.current_hash_of)
        self.assertEqual(
            [call['method'] for call in publish.calls], ['sendMessage']
        )
        sent = built.queue.get(CONTENT_ID, ACCOUNT)
        self.assertEqual(sent.state, State.SENT)
        self.assertEqual(sent.remote_id, '901')

        # Bấm ✅ lần hai (nút cũ / người duyệt thứ hai) không tạo job mới và không
        # đăng lại lần nữa.
        self.approval_transport.press_approve(request, update_id=2)
        approvals.tick(NOW + 2)
        built.queue.publish_due(NOW + 3, built.platform, built.current_hash_of)

        self.assertEqual(len(built.queue.list_jobs()), 1)
        self.assertEqual(len(publish.calls), 1)
        self.assertEqual(built.queue.get(CONTENT_ID, ACCOUNT).remote_id, '901')


class RestartAfterCrashTest(QueueFixture):
    """Tiêu chí 2: tắt máy giữa chừng không đăng trùng.

    Hợp đồng hiện tại: job ``sending`` được đối chiếu với nền tảng (``find_by_key``)
    trước khi làm gì tiếp. Có bài -> ``sent``; chưa có -> thử lại đúng một lần; không
    tra cứu được (Telegram production) -> ``failed`` và không đăng lại mù quáng.
    """

    def crash(self, *, accepted: bool) -> None:
        self.queue.approve(CONTENT_ID, ACCOUNT, HASH, run_at=0)
        self.platform.crash_before_accept = not accepted
        self.platform.crash_after_accept = accepted
        with self.assertRaises(RuntimeError):
            self.queue.publish_due(1.0, self.platform, self.current_hash)
        self.assertEqual(self.queue.get(CONTENT_ID, ACCOUNT).state, State.SENDING)
        self.platform.crash_before_accept = False
        self.platform.crash_after_accept = False
        self.reopen()

    def test_existing_remote_is_reconciled_to_sent_without_republishing(self):
        self.crash(accepted=True)
        calls_before = self.platform.publish_calls

        self.queue.publish_due(2.0, self.platform, self.current_hash)

        job = self.queue.get(CONTENT_ID, ACCOUNT)
        self.assertEqual((job.state, job.remote_id), (State.SENT, 'remote-1'))
        self.assertEqual(self.platform.publish_calls, calls_before)

    def test_platform_confirming_no_post_retries_exactly_once(self):
        self.crash(accepted=False)
        calls_before = self.platform.publish_calls

        self.queue.publish_due(2.0, self.platform, self.current_hash)
        self.queue.publish_due(3.0, self.platform, self.current_hash)

        job = self.queue.get(CONTENT_ID, ACCOUNT)
        self.assertEqual(job.state, State.SENT)
        self.assertEqual(self.platform.publish_calls, calls_before + 1)

    def test_unverifiable_lookup_fails_closed_without_republishing(self):
        self.crash(accepted=False)
        calls_before = self.platform.publish_calls
        self.platform.lookup_error = PermanentError(
            'khong the xac minh bai da dang chua'
        )

        self.queue.publish_due(2.0, self.platform, self.current_hash)

        job = self.queue.get(CONTENT_ID, ACCOUNT)
        self.assertEqual(job.state, State.FAILED)
        self.assertIn('khong the xac minh', job.last_error)
        self.assertEqual(self.platform.publish_calls, calls_before)

    def test_transient_lookup_keeps_sending_until_reconciled(self):
        self.crash(accepted=False)
        calls_before = self.platform.publish_calls
        self.platform.lookup_error = TransientError('mạng lỗi')

        self.queue.publish_due(2.0, self.platform, self.current_hash)
        self.queue.publish_due(3.0, self.platform, self.current_hash)

        job = self.queue.get(CONTENT_ID, ACCOUNT)
        self.assertEqual(job.state, State.SENDING)
        self.assertEqual(self.platform.publish_calls, calls_before)

        self.platform.lookup_error = None
        self.queue.publish_due(4.0, self.platform, self.current_hash)
        self.queue.publish_due(5.0, self.platform, self.current_hash)

        job = self.queue.get(CONTENT_ID, ACCOUNT)
        self.assertEqual(job.state, State.SENT)
        self.assertEqual(self.platform.publish_calls, calls_before + 1)

    def test_crash_before_the_claim_leaves_the_job_for_the_next_run(self):
        self.queue.approve(CONTENT_ID, ACCOUNT, HASH, run_at=100.0)
        self.queue.publish_due(99.0, self.platform, self.current_hash)
        self.reopen()

        self.queue.publish_due(100.0, self.platform, self.current_hash)
        self.queue.publish_due(101.0, self.platform, self.current_hash)

        self.assertEqual(self.platform.publish_calls, 1)
        self.assertEqual(self.queue.get(CONTENT_ID, ACCOUNT).state, State.SENT)


def local_time(timezone: str, year: int, month: int, day: int, hour: int, minute: int = 0):
    return dt.datetime(
        year, month, day, hour, minute, tzinfo=ZoneInfo(timezone)
    ).timestamp()


class MorningReportScheduleTest(unittest.TestCase):
    """Tiêu chí 3 (T022): báo cáo sáng đúng giờ cấu hình, mỗi ngày một lần."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_db = str(Path(self.tmp.name) / 'reports.db')
        self.messages: list[str] = []

    def settings(self, timezone: str = TOKYO) -> ReportSettings:
        return ReportSettings(
            schedule=ReportSchedule(
                morning_time=dt.time(7, 30), timezone=timezone
            ),
            chat_id=CHAT_ID,
            message_thread_id=THREAD_ID,
            state_db=self.state_db,
            queues={'ops': ':memory:'},
        )

    def runner(self, timezone: str = TOKYO) -> ReportRunner:
        return ReportRunner(
            self.settings(timezone),
            ReportStateStore(self.state_db),
            send=self.messages.append,
            source=lambda: {'ops': []},
        )

    def test_morning_fires_once_per_local_day_in_the_configured_timezone(self):
        runner = self.runner()
        self.addCleanup(runner.close)

        self.assertEqual(runner.tick(local_time(TOKYO, 2026, 11, 11, 7, 29)), [])
        self.assertEqual(
            runner.tick(local_time(TOKYO, 2026, 11, 11, 7, 30)),
            [ReportKind.MORNING],
        )
        self.assertEqual(len(self.messages), 1)

        self.assertEqual(runner.tick(local_time(TOKYO, 2026, 11, 11, 7, 31)), [])
        self.assertEqual(runner.tick(local_time(TOKYO, 2026, 11, 11, 23, 59)), [])
        self.assertEqual(runner.tick(local_time(TOKYO, 2026, 11, 12, 7, 29)), [])
        self.assertEqual(
            runner.tick(local_time(TOKYO, 2026, 11, 12, 7, 30)),
            [ReportKind.MORNING],
        )
        self.assertEqual(len(self.messages), 2)

    def test_schedule_uses_configured_timezone_not_the_host_clock(self):
        runner = self.runner()
        self.addCleanup(runner.close)
        # 07:30 Asia/Tokyo = 22:30 UTC ngày hôm trước.
        before = dt.datetime(2026, 11, 10, 22, 29, tzinfo=dt.timezone.utc).timestamp()
        at_slot = dt.datetime(2026, 11, 10, 22, 30, tzinfo=dt.timezone.utc).timestamp()

        self.assertEqual(runner.tick(before), [])
        self.assertEqual(runner.tick(at_slot), [ReportKind.MORNING])
        self.assertEqual(len(self.messages), 1)

    def test_one_report_per_day_for_a_seven_day_dry_run_across_restarts(self):
        for offset in range(7):
            day = 11 + offset
            runner = self.runner()
            try:
                self.assertEqual(
                    runner.tick(local_time(TOKYO, 2026, 11, day, 7, 29)), []
                )
                self.assertEqual(
                    runner.tick(local_time(TOKYO, 2026, 11, day, 7, 30)),
                    [ReportKind.MORNING],
                )
                self.assertEqual(
                    runner.tick(local_time(TOKYO, 2026, 11, day, 7, 45)), []
                )
            finally:
                runner.close()

        self.assertEqual(len(self.messages), 7)

    def test_report_timezone_is_read_from_environment(self):
        settings = report_settings_from_env(
            {
                'REPORT_MORNING_TIME': '07:30',
                'REPORT_TIMEZONE': TOKYO,
                'REPORT_TELEGRAM_CHAT_ID': CHAT_ID,
                'REPORT_TELEGRAM_THREAD_ID': str(THREAD_ID),
            }
        )

        self.assertIsNotNone(settings)
        self.assertEqual(settings.schedule.timezone, TOKYO)


SECRET_PATTERNS = (
    r'github_pat_[A-Za-z0-9_]{20,}',
    r'gh[pousr]_[A-Za-z0-9]{30,}',
    r'sk-or-v1-[A-Za-z0-9]{20,}',
    r'sk-[A-Za-z0-9]{32,}',
    r'gsk_[A-Za-z0-9]{30,}',
    r'AIza[0-9A-Za-z\-_]{35}',
    r'\b\d{8,10}:[A-Za-z0-9_-]{35}\b',
)


class NoSecretsInOpsCodeTest(unittest.TestCase):
    """Tiêu chí 4: mã Ops không chứa chuỗi giống token/key thật.

    ``scripts/check_repo.py`` và gitleaks là kiểm tra toàn repo trong CI; test này giữ
    một chốt cục bộ cho riêng các mô-đun production của ``services/ops``.
    """

    def test_ops_production_modules_have_no_secret_like_literals(self):
        directory = Path(__file__).resolve().parent
        modules = sorted(
            path for path in directory.glob('*.py') if not path.name.startswith('test_')
        )
        self.assertTrue(modules)
        for path in modules:
            text = path.read_text(encoding='utf-8')
            for pattern in SECRET_PATTERNS:
                with self.subTest(module=path.name, pattern=pattern):
                    self.assertNotRegex(
                        text,
                        pattern,
                        f'{path.name} chứa chuỗi giống bí mật; xóa và thu hồi key',
                    )


if __name__ == '__main__':
    unittest.main()
