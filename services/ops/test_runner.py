import datetime as dt
import json
import logging
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from approvals import (
    ApprovalStore,
    delegated_jobs_left_without_service,
)
from dispatcher import DispatcherStore, InlineExecutor
from ops_queue import OpsQueue, State
from reports import ReportKind
import runner as runner_module
from runner import (
    REPORT_SEND_TIMEOUT_SECONDS,
    build_approvals,
    build_dispatcher,
    build_reports,
    run_loop,
)

TZ = ZoneInfo('Asia/Saigon')


def at(year, month, day, hour, minute=0):
    return dt.datetime(year, month, day, hour, minute, tzinfo=TZ).timestamp()

NOW = 1_800_000_000.0


class FakePlatform:
    def __init__(self, fail=False):
        self.fail = fail
        self.sent = []

    def find_by_key(self, key):
        return None

    def publish(self, key, payload):
        if self.fail:
            raise RuntimeError('sensitive value')
        self.sent.append((key, payload))
        return 'remote-id'


class LoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.heartbeat = Path(self.tmp.name) / 'heartbeat'

    def run_once(self, bindings):
        stop = threading.Event()
        stop.wait = lambda _seconds: stop.set()
        run_loop(bindings, stop, self.heartbeat, clock=lambda: 100.0)

    def test_heartbeat_with_no_platform(self):
        self.run_once(())
        self.assertTrue(self.heartbeat.is_file())
        self.assertLess(time.time() - self.heartbeat.stat().st_mtime, 5)

    def test_publishes_approved_due_job(self):
        queue = OpsQueue(':memory:')
        self.addCleanup(queue.close)
        queue.approve('content', 'account', 'hash', 99)
        platform = FakePlatform()
        self.run_once([(queue, platform, lambda _: 'hash')])
        self.assertEqual(queue.get('content', 'account').state, State.SENT)
        self.assertEqual(len(platform.sent), 1)

    def test_platform_failure_does_not_stop_loop_or_other_platforms(self):
        first, second = OpsQueue(':memory:'), OpsQueue(':memory:')
        self.addCleanup(first.close)
        self.addCleanup(second.close)
        first.approve('first', 'a', 'hash', 0)
        second.approve('second', 'b', 'hash', 0)
        good = FakePlatform()
        with self.assertLogs(level=logging.ERROR) as logs:
            self.run_once([(first, FakePlatform(fail=True), lambda _: 'hash'),
                           (second, good, lambda _: 'hash')])
        self.assertEqual(second.get('second', 'b').state, State.SENT)
        self.assertNotIn('sensitive value', str(logs.output))

    def test_stop_event_interrupts_wait(self):
        stop = threading.Event()
        thread = threading.Thread(target=run_loop, args=((), stop, self.heartbeat, 60))
        thread.start()
        self.addCleanup(lambda: (stop.set(), thread.join(2)))
        deadline = time.monotonic() + 2
        while not self.heartbeat.exists() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(self.heartbeat.exists())
        stop.set()
        thread.join(2)
        self.assertFalse(thread.is_alive())

    @unittest.skipUnless(os.name == "posix", "chỉ chạy trên POSIX (uid/gid, quyền nhóm, tín hiệu); CI Linux vẫn chạy")
    def test_sigterm_exits_cleanly(self):
        proc = subprocess.Popen([sys.executable, '-u', '-c',
                                 'import sys; from pathlib import Path; from runner import main; main(Path(sys.argv[1]))',
                                 str(self.heartbeat)], cwd=Path(__file__).parent,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.addCleanup(lambda: proc.kill() if proc.poll() is None else None)
        self.assertIn(b'INFO', proc.stderr.readline())
        os.kill(proc.pid, signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=3), 0)
        proc.stderr.close()


    def test_report_tick_uses_the_loop_clock(self):
        seen = []
        stop = threading.Event()
        stop.wait = lambda _seconds: stop.set()

        run_loop(
            (),
            stop,
            self.heartbeat,
            clock=lambda: 123.0,
            report_tick=seen.append,
        )

        self.assertEqual(seen, [123.0])

    def test_report_tick_failure_does_not_stop_publishing(self):
        queue = OpsQueue(':memory:')
        self.addCleanup(queue.close)
        queue.approve('content', 'account', 'hash', 99)
        platform = FakePlatform()
        stop = threading.Event()
        stop.wait = lambda _seconds: stop.set()

        def failing_tick(_now):
            raise RuntimeError('sensitive value')

        with self.assertLogs(level=logging.ERROR) as logs:
            run_loop(
                [(queue, platform, lambda _: 'hash')],
                stop,
                self.heartbeat,
                clock=lambda: 100.0,
                report_tick=failing_tick,
            )

        self.assertEqual(queue.get('content', 'account').state, State.SENT)
        self.assertNotIn('sensitive value', str(logs.output))

    def test_approval_tick_uses_the_loop_clock(self):
        seen = []
        stop = threading.Event()
        stop.wait = lambda _seconds: stop.set()

        run_loop(
            (),
            stop,
            self.heartbeat,
            clock=lambda: 456.0,
            approval_tick=seen.append,
        )

        self.assertEqual(seen, [456.0])

    def test_approval_tick_failure_does_not_stop_publishing(self):
        queue = OpsQueue(':memory:')
        self.addCleanup(queue.close)
        queue.approve('content', 'account', 'hash', 99)
        platform = FakePlatform()
        stop = threading.Event()
        stop.wait = lambda _seconds: stop.set()

        def failing_tick(_now):
            raise RuntimeError('sensitive value')

        with self.assertLogs(level=logging.ERROR) as logs:
            run_loop(
                [(queue, platform, lambda _: 'hash')],
                stop,
                self.heartbeat,
                clock=lambda: 100.0,
                approval_tick=failing_tick,
            )

        self.assertEqual(queue.get('content', 'account').state, State.SENT)
        self.assertNotIn('sensitive value', str(logs.output))

    def test_dispatcher_tick_uses_the_loop_clock(self):
        seen = []
        stop = threading.Event()
        stop.wait = lambda _seconds: stop.set()

        run_loop(
            (),
            stop,
            self.heartbeat,
            clock=lambda: 789.0,
            dispatcher_tick=seen.append,
        )

        self.assertEqual(seen, [789.0])

    def test_dispatcher_tick_failure_does_not_stop_publishing(self):
        queue = OpsQueue(':memory:')
        self.addCleanup(queue.close)
        queue.approve('content', 'account', 'hash', 99)
        platform = FakePlatform()
        stop = threading.Event()
        stop.wait = lambda _seconds: stop.set()

        def failing_tick(_now):
            raise RuntimeError('sensitive value')

        with self.assertLogs(level=logging.ERROR) as logs:
            run_loop(
                [(queue, platform, lambda _: 'hash')],
                stop,
                self.heartbeat,
                clock=lambda: 100.0,
                dispatcher_tick=failing_tick,
            )

        self.assertEqual(queue.get('content', 'account').state, State.SENT)
        self.assertNotIn('sensitive value', str(logs.output))



    def test_bottleneck_tick_uses_the_loop_clock(self):
        seen = []
        stop = threading.Event()
        stop.wait = lambda _seconds: stop.set()

        run_loop(
            (),
            stop,
            self.heartbeat,
            clock=lambda: 321.0,
            bottleneck_tick=seen.append,
        )

        self.assertEqual(seen, [321.0])

    def test_bottleneck_tick_failure_does_not_stop_publishing(self):
        queue = OpsQueue(':memory:')
        self.addCleanup(queue.close)
        queue.approve('content', 'account', 'hash', 99)
        platform = FakePlatform()
        stop = threading.Event()
        stop.wait = lambda _seconds: stop.set()

        def failing_tick(_now):
            raise RuntimeError('sensitive value')

        with self.assertLogs(level=logging.ERROR) as logs:
            run_loop(
                [(queue, platform, lambda _: 'hash')],
                stop,
                self.heartbeat,
                clock=lambda: 100.0,
                bottleneck_tick=failing_tick,
            )

        self.assertEqual(queue.get('content', 'account').state, State.SENT)
        self.assertNotIn('sensitive value', str(logs.output))


class FakeTransport:
    def __init__(self):
        self.calls = []

    def __call__(self, url, data, timeout):
        self.calls.append(
            {'url': url, 'body': json.loads(data.decode('utf-8')), 'timeout': timeout}
        )
        return 200, b'{"ok": true, "result": {"message_id": 9}}'


class BuildReportsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def env(self, **overrides):
        env = {
            'TELEGRAM_CHANNEL_BOT_TOKEN': '123456:fake-token',
            'REPORT_MORNING_TIME': '07:30',
            'REPORT_WEEKLY_DAY': 'mon',
            'REPORT_WEEKLY_TIME': '18:00',
            'REPORT_TELEGRAM_CHAT_ID': '-1001234567890',
            'REPORT_TELEGRAM_THREAD_ID': '17',
            'REPORT_STATE_DB': str(self.root / 'reports.db'),
            'OPS_REPORT_QUEUES': f'telegram={self.root / "telegram.db"}',
        }
        env.update(overrides)
        return env

    def test_disabled_without_schedule_or_token(self):
        self.assertIsNone(build_reports({}))
        with self.assertLogs(level=logging.WARNING):
            self.assertIsNone(
                build_reports(self.env(TELEGRAM_CHANNEL_BOT_TOKEN=''))
            )

    def test_disabled_without_topic_thread_id_and_logs_one_line(self):
        transport = FakeTransport()
        with self.assertLogs(level=logging.ERROR) as logs:
            self.assertIsNone(
                build_reports(
                    self.env(REPORT_TELEGRAM_THREAD_ID=''), transport=transport
                )
            )
        self.assertEqual(transport.calls, [])
        self.assertEqual(len(logs.records), 1)

    def test_invalid_config_disables_reports_without_raising(self):
        with self.assertLogs(level=logging.ERROR):
            self.assertIsNone(
                build_reports(self.env(REPORT_MORNING_TIME='25:00'))
            )

    def test_reports_send_once_through_the_fake_transport(self):
        transport = FakeTransport()
        reports = build_reports(self.env(), transport=transport)
        self.assertIsNotNone(reports)
        self.addCleanup(reports.close)

        self.assertEqual(reports.tick(at(2026, 11, 11, 7, 29)), [])
        self.assertEqual(transport.calls, [])
        self.assertEqual(reports.tick(at(2026, 11, 11, 7, 30)), [ReportKind.MORNING])
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(transport.calls[0]['body']['message_thread_id'], 17)
        self.assertEqual(transport.calls[0]['timeout'], REPORT_SEND_TIMEOUT_SECONDS)
        self.assertEqual(REPORT_SEND_TIMEOUT_SECONDS, 5.0)
        self.assertIn('Ops morning report', transport.calls[0]['body']['text'])
        self.assertEqual(reports.tick(at(2026, 11, 11, 7, 31)), [])
        self.assertEqual(len(transport.calls), 1)

    def test_report_includes_pipeline_section_from_env_databases(self):
        dispatcher_db = str(self.root / 'dispatcher.db')
        store = DispatcherStore(dispatcher_db)
        try:
            store.create(content_id='vn-0001', card_number=1, now=NOW - 100)
            self.assertTrue(
                store.update(
                    'vn-0001',
                    expected_state='new',
                    now=NOW - 50,
                    last_error='lỗi tạm thời',
                )
            )
        finally:
            store.close()
        transport = FakeTransport()
        reports = build_reports(
            self.env(
                DISPATCHER_STATE_DB=dispatcher_db,
                APPROVAL_STATE_DB=str(self.root / 'missing-approvals.db'),
            ),
            transport=transport,
        )
        self.assertIsNotNone(reports)
        self.addCleanup(reports.close)

        reports.tick(at(2026, 11, 11, 7, 30))

        text = transport.calls[0]['body']['text']
        self.assertIn('Content pipeline:', text)
        self.assertIn('vn-0001 · card #1', text)
        self.assertIn('lỗi tạm thời', text)
        self.assertNotIn(dispatcher_db, text)
        self.assertNotIn('missing-approvals.db', text)


class BuildApprovalsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def env(self, **overrides):
        env = {
            'APPROVAL_ENABLED': '1',
            'APPROVAL_TELEGRAM_CHAT_ID': '-1001234567890',
            'APPROVAL_TELEGRAM_THREAD_ID': '42',
            'TELEGRAM_OWNER_ID': '111',
            'TELEGRAM_CHANNEL_BOT_TOKEN': '123456:fake-token',
            'APPROVAL_STATE_DB': str(self.root / 'approvals.db'),
            'APPROVAL_TARGET_QUEUES': (
                f'telegram-main={self.root / "telegram.db"},'
                f'facebook-page={self.root / "facebook.db"}'
            ),
            'PACKAGES_ROOT': str(self.root / 'packages'),
        }
        env.update(overrides)
        return env

    def test_disabled_by_default_and_without_token(self):
        self.assertIsNone(build_approvals({}))
        with self.assertLogs(level=logging.WARNING):
            self.assertIsNone(build_approvals(self.env(TELEGRAM_CHANNEL_BOT_TOKEN='')))

    def test_invalid_config_disables_without_raising(self):
        with self.assertLogs(level=logging.ERROR):
            self.assertIsNone(build_approvals(self.env(TELEGRAM_OWNER_ID='')))
        with self.assertLogs(level=logging.ERROR):
            self.assertIsNone(build_approvals(self.env(APPROVAL_TARGET_QUEUES='')))

    def test_disabled_approval_cancels_queued_delegated_jobs(self):
        state_db = str(self.root / 'approvals.db')
        queue_path = str(self.root / 'telegram.db')
        queue = OpsQueue(queue_path)
        self.addCleanup(queue.close)
        store = ApprovalStore(state_db)
        self.addCleanup(store.close)
        digest = 'sha256:' + 'a' * 64
        store.create_request(
            short_id='abcdefgh',
            kind='package',
            content_id='vn-0001',
            created_at=1.0,
            package_hash=digest,
            targets=('telegram-main',),
        )
        store.set_message_id('abcdefgh', '99', 'Duyệt gói')
        delegation = store.grant_delegation(
            granted_at=1.0,
            expires_at=100.0,
            max_videos_per_day=3,
            granted_by=111,
        )
        store.decide_auto('abcdefgh', delegation.id, 111, 2.0)
        store.record_job(
            short_id='abcdefgh',
            content_id='vn-0001',
            account='telegram-main',
            approved_hash=digest,
            run_at=2.0,
            created_at=2.0,
        )
        queue.approve('vn-0001', 'telegram-main', digest, 2.0)
        self.assertEqual(len(store.pending_notifications()), 1)

        env = {
            'APPROVAL_STATE_DB': state_db,
            'APPROVAL_TARGET_QUEUES': f'telegram-main={queue_path}',
        }
        with self.assertLogs(level=logging.WARNING):
            self.assertIsNone(build_approvals(env))

        self.assertEqual(
            {job.state for job in queue.list_jobs()}, {State.CANCELLED}
        )
        request = store.get_request('abcdefgh')
        assert request is not None
        self.assertEqual(request.state, 'expired')
        # Thông báo tự duyệt còn chờ được đóng luôn: bật lại Telegram sau nhiều
        # giờ không sửa lại thẻ cũ.
        self.assertEqual(store.pending_notifications(), ())
        self.assertEqual(delegated_jobs_left_without_service(env), ())

        # Lần khởi động sau không đọc lại job đã hủy.
        with self.assertLogs(level=logging.INFO):
            self.assertIsNone(build_approvals(env))
        self.assertEqual(
            {job.state for job in queue.list_jobs()}, {State.CANCELLED}
        )

    def test_disabled_approval_settles_a_pending_script_notice(self):
        state_db = str(self.root / 'approvals.db')
        queue_path = str(self.root / 'telegram.db')
        queue = OpsQueue(queue_path)
        self.addCleanup(queue.close)
        store = ApprovalStore(state_db)
        self.addCleanup(store.close)
        digest = 'sha256:' + 'b' * 64
        store.create_request(
            short_id='script01',
            kind='script',
            content_id='vn-0002',
            created_at=1.0,
            package_hash=digest,
        )
        store.set_message_id('script01', '101', 'Duyệt kịch bản')
        delegation = store.grant_delegation(
            granted_at=1.0,
            expires_at=100.0,
            max_videos_per_day=3,
            granted_by=111,
        )
        store.decide_auto(
            'script01', delegation.id, 111, 2.0, notify_accounts=()
        )
        self.assertEqual(len(store.pending_notifications()), 1)

        env = {
            'APPROVAL_STATE_DB': state_db,
            'APPROVAL_TARGET_QUEUES': f'telegram-main={queue_path}',
        }
        with self.assertLogs(level=logging.WARNING):
            self.assertIsNone(build_approvals(env))

        request = store.get_request('script01')
        assert request is not None
        self.assertEqual(request.state, 'expired')
        self.assertEqual(store.pending_notifications(), ())

    def test_sqlite_error_while_building_the_service_keeps_ops_running(self):
        with mock.patch.object(
            runner_module,
            'ApprovalService',
            side_effect=sqlite3.OperationalError('database is locked'),
        ):
            with self.assertLogs(level=logging.ERROR):
                self.assertIsNone(
                    build_approvals(self.env(), transport=FakeTransport())
                )

    def test_complete_config_polls_callbacks_through_fake_transport(self):
        transport = FakeTransport()
        approvals = build_approvals(self.env(), transport=transport, clock=lambda: 10.0)
        self.assertIsNotNone(approvals)
        self.addCleanup(approvals.close)

        self.assertEqual(approvals.tick(10.0), [])
        self.assertEqual(transport.calls[0]['url'].rsplit('/', 1)[-1], 'getUpdates')
        self.assertEqual(transport.calls[0]['body']['timeout'], 0)
        self.assertEqual(transport.calls[0]['body']['limit'], 10)

    def test_resend_reader_uses_the_configured_dispatcher_db(self):
        dispatcher_db = str(self.root / 'dispatcher.db')
        with_reader = build_approvals(
            self.env(DISPATCHER_STATE_DB=dispatcher_db),
            transport=FakeTransport(),
        )
        self.addCleanup(with_reader.close)
        self.assertIsNotNone(with_reader.service._job_state_reader)
        self.assertIsNone(with_reader.service._job_state_reader('vn-0001'))

        without = build_approvals(self.env(), transport=FakeTransport())
        self.addCleanup(without.close)
        self.assertIsNone(without.service._job_state_reader)

    def test_targets_share_and_split_queue_connections(self):
        shared = self.root / 'shared.db'
        approvals = build_approvals(
            self.env(APPROVAL_TARGET_QUEUES=f'a={shared},b={shared},c={self.root / "c.db"}'),
            transport=FakeTransport(),
        )
        self.assertIsNotNone(approvals)
        self.addCleanup(approvals.close)

        self.assertEqual(len(approvals.queues), 2)


class BuildDispatcherTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def env(self, **overrides):
        env = {
            'DISPATCHER_ENABLED': '1',
            'DISPATCHER_GITHUB_REPO': 'acme/marketing-code',
            'PLANNER_GITHUB_TOKEN': 'fake-token',
            'DISPATCHER_STATE_DB': str(self.root / 'dispatcher.db'),
            'PACKAGES_ROOT': str(self.root / 'packages'),
        }
        env.update(overrides)
        return env

    def test_disabled_by_default(self):
        with self.assertLogs(level=logging.INFO):
            self.assertIsNone(build_dispatcher({}, approvals=None))

    def test_missing_token_disables_without_raising(self):
        with self.assertLogs(level=logging.WARNING):
            self.assertIsNone(
                build_dispatcher(self.env(PLANNER_GITHUB_TOKEN=''), approvals=None)
            )

    def test_missing_approvals_disables_without_raising(self):
        with self.assertLogs(level=logging.WARNING):
            self.assertIsNone(build_dispatcher(self.env(), approvals=None))

    def test_invalid_config_disables_without_raising(self):
        with self.assertLogs(level=logging.ERROR):
            self.assertIsNone(
                build_dispatcher(
                    self.env(DISPATCHER_GITHUB_REPO='khong-co-dau-gach'),
                    approvals=mock.Mock(service=mock.Mock()),
                )
            )

    def test_missing_video_factory_protocol_disables_with_one_warning(self):
        video_factory = self.root / 'video-factory'
        video_factory.mkdir()
        with mock.patch.object(
                runner_module.shutil, 'which', return_value='/usr/bin/ffprobe'
        ), self.assertLogs(level=logging.WARNING) as logs:
            built = build_dispatcher(
                self.env(VIDEO_FACTORY_DIR=str(video_factory)),
                approvals=mock.Mock(service=mock.Mock()),
                executor=InlineExecutor(),
            )
        self.assertIsNone(built)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('VIDEO_FACTORY_DIR', logs.output[0])
        self.assertNotIn(str(video_factory), logs.output[0])

    def test_missing_ffprobe_disables_with_one_warning(self):
        video_factory = self.root / 'video-factory'
        video_factory.mkdir()
        (video_factory / 'protocol.py').write_text('# test\n', encoding='utf-8')
        with mock.patch.object(
                runner_module.shutil, 'which', return_value=None
        ), self.assertLogs(level=logging.WARNING) as logs:
            built = build_dispatcher(
                self.env(VIDEO_FACTORY_DIR=str(video_factory)),
                approvals=mock.Mock(service=mock.Mock()),
                executor=InlineExecutor(),
            )
        self.assertIsNone(built)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('ffprobe', logs.output[0])
        self.assertNotIn(str(video_factory), logs.output[0])

    def test_shallow_file_without_defaults_disables_with_one_warning(self):
        with mock.patch.object(
                runner_module, '__file__', '/app/runner.py'
        ), mock.patch.object(
                runner_module.shutil, 'which', return_value='/usr/bin/ffprobe'
        ), self.assertLogs(level=logging.WARNING) as logs:
            built = build_dispatcher(
                self.env(),
                approvals=mock.Mock(service=mock.Mock()),
                executor=InlineExecutor(),
            )
        self.assertIsNone(built)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('DISPATCHER_REPO_ROOT', logs.output[0])
        self.assertNotIn('/app/runner.py', logs.output[0])

    def test_shallow_file_without_video_factory_dir_disables_with_one_warning(self):
        with mock.patch.object(
                runner_module, '__file__', '/app/runner.py'
        ), mock.patch.object(
                runner_module.shutil, 'which', return_value='/usr/bin/ffprobe'
        ), self.assertLogs(level=logging.WARNING) as logs:
            built = build_dispatcher(
                self.env(DISPATCHER_REPO_ROOT=str(self.root)),
                approvals=mock.Mock(service=mock.Mock()),
                executor=InlineExecutor(),
            )
        self.assertIsNone(built)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('VIDEO_FACTORY_DIR', logs.output[0])
        self.assertNotIn('/app/runner.py', logs.output[0])

    def test_complete_config_builds_the_optional_tick(self):
        video_factory = self.root / 'video-factory'
        video_factory.mkdir()
        (video_factory / 'protocol.py').write_text('# test\n', encoding='utf-8')
        approvals = mock.Mock(service=mock.Mock())
        with mock.patch.object(
                runner_module.shutil, 'which', return_value='/usr/bin/ffprobe'
        ):
            built = build_dispatcher(
                self.env(VIDEO_FACTORY_DIR=str(video_factory)),
                approvals=approvals,
                executor=InlineExecutor(),
            )
        self.assertIsNotNone(built)
        self.addCleanup(built.close)
        self.assertEqual(built.settings.repo, 'acme/marketing-code')
        self.assertEqual(built.settings.interval_seconds, 90)
        self.assertTrue(Path(built.settings.state_db).is_file())


class FeedReaderTest(unittest.TestCase):
    def test_approval_reader_returns_the_latest_request_times(self):
        request = mock.Mock(
            state='approved', created_at=100.0, decided_at=160.0
        )
        approvals = mock.Mock(
            service=mock.Mock(latest_request=mock.Mock(return_value=request))
        )

        reader = runner_module._approval_feed_reader(approvals)

        self.assertEqual(
            reader('script', 'vn-0001'),
            {'state': 'approved', 'sent_at': 100.0, 'decided_at': 160.0},
        )

    def test_approval_reader_is_none_without_a_service_reader(self):
        self.assertIsNone(runner_module._approval_feed_reader(None))
        self.assertIsNone(
            runner_module._approval_feed_reader(mock.Mock(service=object()))
        )

    def test_approval_reader_swallows_a_broken_store(self):
        latest = mock.Mock(side_effect=RuntimeError('boom'))
        reader = runner_module._approval_feed_reader(
            mock.Mock(service=mock.Mock(latest_request=latest))
        )

        self.assertIsNone(reader('script', 'vn-0001'))

    def test_publish_reader_returns_the_first_remote_id_with_its_account(self):
        empty = mock.Mock()
        empty.get.return_value = None
        sent = mock.Mock(remote_id='yt-123', publish_at=None)
        queue = mock.Mock()
        queue.get.return_value = sent
        approvals = mock.Mock(
            account_queues={'telegram-channel': empty, 'youtube-main': queue}
        )

        reader = runner_module._publish_feed_reader(approvals)

        self.assertEqual(
            reader('vn-0001'),
            {'remote_id': 'yt-123', 'video_id': 'yt-123', 'account': 'youtube-main'},
        )
        queue.get.assert_called_once_with('vn-0001', 'youtube-main')

    def test_publish_reader_sets_video_id_only_for_the_youtube_account(self):
        telegram = mock.Mock(
            remote_id='msg-42', publish_at=None, state='sent'
        )
        empty = mock.Mock()
        empty.get.return_value = None
        approvals = mock.Mock(
            account_queues={
                'telegram-channel': mock.Mock(get=mock.Mock(return_value=telegram)),
                'youtube-main': empty,
            }
        )

        reader = runner_module._publish_feed_reader(approvals)

        # remote_id của Telegram là mã tin nhắn; nó không được thành videoId.
        self.assertEqual(
            reader('vn-0001'),
            {'remote_id': 'msg-42', 'account': 'telegram-channel'},
        )

    def test_publish_reader_uses_the_configured_youtube_account(self):
        sent = mock.Mock(remote_id='yt-123', publish_at=None, state='sent')
        approvals = mock.Mock(
            account_queues={'yt-test': mock.Mock(get=mock.Mock(return_value=sent))}
        )

        reader = runner_module._publish_feed_reader(approvals, 'yt-test')

        self.assertEqual(reader('vn-0001')['video_id'], 'yt-123')

        # Với mặc định youtube-main, cùng tài khoản đó chỉ còn remote_id.
        default_reader = runner_module._publish_feed_reader(approvals)
        self.assertNotIn('video_id', default_reader('vn-0001'))

    def test_publish_reader_adds_the_scheduled_publish_time(self):
        sent = mock.Mock(remote_id='yt-123', publish_at=1_800_000_000.0)
        queue = mock.Mock()
        queue.get.return_value = sent
        approvals = mock.Mock(account_queues={'youtube-main': queue})

        reader = runner_module._publish_feed_reader(approvals)

        self.assertEqual(
            reader('vn-0001'),
            {
                'remote_id': 'yt-123',
                'video_id': 'yt-123',
                'published_at': 1_800_000_000.0,
                'account': 'youtube-main',
            },
        )

    def test_publish_reader_reports_a_schedule_before_the_upload(self):
        sending = mock.Mock(remote_id=None, publish_at=1_800_000_000.0)
        queue = mock.Mock()
        queue.get.return_value = sending
        reader = runner_module._publish_feed_reader(
            mock.Mock(account_queues={'youtube-main': queue})
        )

        self.assertEqual(
            reader('vn-0001'),
            {'published_at': 1_800_000_000.0, 'account': 'youtube-main'},
        )

    def test_publish_reader_hides_the_schedule_and_account_of_a_cancelled_job(self):
        cancelled = mock.Mock(
            remote_id='yt-123', publish_at=1_800_000_000.0, state='cancelled'
        )
        reader = runner_module._publish_feed_reader(
            mock.Mock(
                account_queues={'youtube-main': mock.Mock(get=mock.Mock(return_value=cancelled))}
            )
        )

        # Video đã hủy không còn giờ hẹn/tài khoản; remote_id vẫn là bằng chứng cũ.
        self.assertEqual(
            reader('vn-0001'),
            {'remote_id': 'yt-123', 'video_id': 'yt-123'},
        )

    def test_publish_reader_ignores_a_cancelled_job_without_remote_id(self):
        cancelled = mock.Mock(remote_id=None, publish_at=1_800_000_000.0, state='cancelled')
        reader = runner_module._publish_feed_reader(
            mock.Mock(
                account_queues={'youtube-main': mock.Mock(get=mock.Mock(return_value=cancelled))}
            )
        )

        self.assertIsNone(reader('vn-0001'))

    def test_publish_reader_prefers_a_live_job_over_a_cancelled_one(self):
        cancelled = mock.Mock(
            remote_id='old-1', publish_at=None, state='cancelled'
        )
        sent = mock.Mock(remote_id='yt-123', publish_at=None, state='sent')
        approvals = mock.Mock(
            account_queues={
                'telegram-channel': mock.Mock(get=mock.Mock(return_value=cancelled)),
                'youtube-main': mock.Mock(get=mock.Mock(return_value=sent)),
            }
        )

        reader = runner_module._publish_feed_reader(approvals)

        self.assertEqual(reader('vn-0001')['remote_id'], 'yt-123')

    def test_publish_reader_prefers_a_remote_id_over_a_bare_schedule(self):
        scheduled = mock.Mock(remote_id=None, publish_at=1_800_000_000.0)
        sent = mock.Mock(remote_id='yt-123', publish_at=1_800_000_000.0)
        approvals = mock.Mock(
            account_queues={
                'telegram-channel': mock.Mock(get=mock.Mock(return_value=scheduled)),
                'youtube-main': mock.Mock(get=mock.Mock(return_value=sent)),
            }
        )

        reader = runner_module._publish_feed_reader(approvals)

        self.assertEqual(reader('vn-0001')['remote_id'], 'yt-123')

    def test_publish_reader_ignores_bool_and_non_positive_publish_times(self):
        for publish_at in (True, False, 0, -1, '1800000000', None):
            with self.subTest(publish_at=repr(publish_at)):
                job = mock.Mock(remote_id='', publish_at=publish_at)
                reader = runner_module._publish_feed_reader(
                    mock.Mock(
                        account_queues={'youtube-main': mock.Mock(get=mock.Mock(return_value=job))}
                    )
                )
                self.assertIsNone(reader('vn-0001'))

    def test_publish_reader_is_none_without_queues(self):
        self.assertIsNone(runner_module._publish_feed_reader(None))
        self.assertIsNone(
            runner_module._publish_feed_reader(mock.Mock(account_queues=object()))
        )


class SharedStoreStartupTest(unittest.TestCase):
    def test_main_repairs_shared_store_before_starting_loop(self):
        calls = []
        env = {'PACKAGES_ROOT': '/packages'}
        with mock.patch.object(
                runner_module, 'ensure_shared_store',
                side_effect=lambda **kwargs: calls.append('ensure')) as ensure, \
                mock.patch.object(runner_module, 'build_reports', return_value=None), \
                mock.patch.object(
                    runner_module, 'run_loop',
                    side_effect=lambda *args, **kwargs: calls.append('loop')):
            runner_module.main(Path('heartbeat'), env=env)

        ensure.assert_called_once_with(environ=env)
        self.assertEqual(calls, ['ensure', 'loop'])


if __name__ == '__main__':
    unittest.main()
