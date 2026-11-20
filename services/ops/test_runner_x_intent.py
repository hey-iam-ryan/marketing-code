"""Test X binding with a fake transport and package files."""
import pathlib
import logging
import tempfile
import unittest
from unittest import mock

import package
import runner
from ops_queue import OpsQueue, PermanentError
from test_runner_telegram import FakeTransport, TOKEN, UnauthorizedTransport


class XIntentBindingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        self.packages = root / 'packages'
        directory = self.packages / 'vn-0001'
        (directory / 'captions').mkdir(parents=True)
        (directory / 'captions/x.txt').write_text('Nội dung đã duyệt', encoding='utf-8')
        (directory / 'video.mp4').write_bytes(b'video')
        files = package.collect_file_hashes(self.packages, 'vn-0001', ['captions/x.txt', 'video.mp4'])
        package.write_manifest(self.packages, 'vn-0001', {
            'version': 1, 'content_id': 'vn-0001', 'channel': 'vn', 'format': 'short',
            'state': 'packaged', 'files': files, 'ai_disclosure': {}, 'brand_guard': {}, 'targets': ['x'],
        })
        self.queue = OpsQueue(str(root / 'x.db'))
        self.addCleanup(self.queue.close)
        self.approvals = mock.Mock(account_queues={'x': self.queue})
        self.config = {'TELEGRAM_CHANNEL_BOT_TOKEN': TOKEN, 'APPROVAL_TELEGRAM_CHAT_ID': '-123',
                       'APPROVAL_TELEGRAM_THREAD_ID': '42', 'PACKAGES_ROOT': str(self.packages),
                       'APPROVAL_ENABLED': '1', 'TELEGRAM_OWNER_ID': '1',
                       'APPROVAL_TARGET_QUEUES': f'x={root / "x.db"}'}
        self.transport = FakeTransport()

    def build(self):
        return runner.build_x_intent(self.config, approvals=self.approvals, transport=self.transport)

    def update_caption_hash(self):
        manifest = package.read_manifest(self.packages, 'vn-0001')
        manifest['files'] = package.collect_file_hashes(
            self.packages, 'vn-0001', ['captions/x.txt', 'video.mp4']
        )
        package.write_manifest(self.packages, 'vn-0001', manifest)

    def test_no_job_before_approval_means_no_link(self):
        binding = self.build()
        self.queue.publish_due(100, binding.platform, binding.current_hash_of)
        self.assertIsNone(self.queue.get('vn-0001', 'x'))
        self.assertEqual(self.transport.calls, [])

    def test_approved_job_sends_plain_text_with_intent_and_media_once(self):
        binding = self.build()
        digest = package.current_hash_of('vn-0001', self.packages)
        self.queue.approve('vn-0001', 'x', digest, 10)
        self.queue.publish_due(9, binding.platform, binding.current_hash_of)
        self.assertEqual(self.transport.calls, [])
        self.queue.publish_due(10, binding.platform, binding.current_hash_of)
        self.queue.publish_due(11, binding.platform, binding.current_hash_of)
        self.assertEqual(len(self.transport.calls), 1)
        body = self.transport.calls[0]['body']
        self.assertEqual(body['message_thread_id'], 42)
        self.assertEqual(body['chat_id'], '-123')
        self.assertNotIn('parse_mode', body)
        for value in ('https://x.com/intent/post?text=', 'Nội dung đã duyệt', 'video.mp4', 'bài không đặt link', runner.x_intent.MEDIA_NOTE):
            self.assertIn(value, body['text'])
        self.assertNotIn(str(self.packages), body['text'])
        self.assertEqual(self.queue.get('vn-0001', 'x').remote_id, '9')
        with self.assertRaises(PermanentError):
            binding.platform.find_by_key('unknown')

    def test_caption_symlink_rejected(self):
        caption = self.packages / 'vn-0001/captions/x.txt'
        caption.unlink()
        caption.symlink_to(self.packages / 'vn-0001/video.mp4')
        with self.assertRaises(PermanentError):
            self.build().platform.publish('key', {'content_id': 'vn-0001'})
        self.assertFalse(self.transport.calls)

    def test_missing_and_invalid_utf8_caption_fail_without_leaking_path(self):
        caption = self.packages / 'vn-0001/captions/x.txt'
        for invalid in ('missing', 'invalid-utf8'):
            with self.subTest(invalid=invalid):
                if invalid == 'missing':
                    caption.unlink()
                else:
                    caption.write_bytes(b'\xff')
                with self.assertRaises(PermanentError) as error:
                    self.build().platform.publish('key', {'content_id': 'vn-0001'})
                self.assertNotIn(str(self.packages), str(error.exception))
                self.assertNotIn(TOKEN, str(error.exception))
                self.assertEqual(self.transport.calls, [])

    def test_caption_with_url_fails_job_without_sending(self):
        caption = self.packages / 'vn-0001/captions/x.txt'
        caption.write_text('Xem https://example.test', encoding='utf-8')
        self.update_caption_hash()
        binding = self.build()
        self.queue.approve('vn-0001', 'x', binding.current_hash_of('vn-0001'), 1)
        self.queue.publish_due(1, binding.platform, binding.current_hash_of)
        job = self.queue.get('vn-0001', 'x')
        self.assertEqual(job.state.value, 'failed')
        self.assertNotIn('example.test', job.last_error)
        self.assertNotIn(str(self.packages), job.last_error)
        self.assertEqual(self.transport.calls, [])

    def test_failed_send_does_not_log_token_or_package_path(self):
        transport = UnauthorizedTransport()
        binding = runner.build_x_intent(self.config, approvals=self.approvals, transport=transport)
        self.queue.approve('vn-0001', 'x', binding.current_hash_of('vn-0001'), 1)
        records = []

        class Capture(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        handler = Capture()
        logging.getLogger().addHandler(handler)
        try:
            self.queue.publish_due(1, binding.platform, binding.current_hash_of)
        finally:
            logging.getLogger().removeHandler(handler)
        job = self.queue.get('vn-0001', 'x')
        self.assertEqual(job.state.value, 'failed')
        self.assertEqual(transport.calls, 1)
        for output in [job.last_error, *records]:
            self.assertNotIn(TOKEN, output)
            self.assertNotIn(str(self.packages), output)

    def test_caption_missing_from_approved_manifest_is_not_sent(self):
        manifest = package.read_manifest(self.packages, 'vn-0001')
        del manifest['files']['captions/x.txt']
        package.write_manifest(self.packages, 'vn-0001', manifest)
        binding = self.build()
        self.queue.approve('vn-0001', 'x', binding.current_hash_of('vn-0001'), 1)
        (self.packages / 'vn-0001/captions/x.txt').write_text(
            'Nội dung bị đổi sau duyệt', encoding='utf-8'
        )
        self.queue.publish_due(1, binding.platform, binding.current_hash_of)
        job = self.queue.get('vn-0001', 'x')
        self.assertEqual(job.state.value, 'failed')
        self.assertNotIn('Nội dung bị đổi sau duyệt', job.last_error)
        self.assertNotIn(str(self.packages), job.last_error)
        self.assertEqual(self.transport.calls, [])

    def test_missing_or_shared_queue_disables_binding(self):
        with self.assertLogs(level='WARNING') as logs:
            self.assertIsNone(runner.build_x_intent(self.config, approvals=mock.Mock(account_queues={})))
        self.assertEqual(len(logs.output), 1)
        self.config['APPROVAL_TARGET_QUEUES'] += ',' + 'other=' + str(pathlib.Path(self.tmp.name) / 'x.db')
        with self.assertLogs(level='WARNING'):
            self.assertIsNone(self.build())

    def test_approval_service_disables_x_for_shared_database(self):
        self.config['APPROVAL_STATE_DB'] = str(pathlib.Path(self.tmp.name) / 'approvals.db')
        self.config['APPROVAL_TARGET_QUEUES'] += ',other=' + str(pathlib.Path(self.tmp.name) / 'x.db')
        approvals = runner.build_approvals(self.config, transport=self.transport)
        self.assertIsNotNone(approvals)
        self.addCleanup(approvals.close)
        self.assertFalse(approvals.service._is_x_intent('x'))

    def test_approval_service_enables_x_with_valid_binding(self):
        self.config['APPROVAL_STATE_DB'] = str(pathlib.Path(self.tmp.name) / 'approvals.db')
        approvals = runner.build_approvals(self.config, transport=self.transport)
        self.assertIsNotNone(approvals)
        self.addCleanup(approvals.close)
        self.assertTrue(approvals.service._is_x_intent('x'))

    def test_weighted_length_error_preserves_reason_without_caption(self):
        caption = self.packages / 'vn-0001/captions/x.txt'
        caption.write_text('ệ' * 141, encoding='utf-8')
        self.update_caption_hash()
        with self.assertRaises(PermanentError) as error:
            self.build().platform.publish('key', {'content_id': 'vn-0001'})
        self.assertIn('282', str(error.exception))
        self.assertNotIn('ệ', str(error.exception))
        self.assertFalse(self.transport.calls)

    def test_crash_after_send_fails_closed(self):
        calls = []
        def crash(url, data, timeout):
            calls.append(1)
            raise RuntimeError('mất phản hồi')
        binding = runner.build_x_intent(self.config, approvals=self.approvals, transport=crash)
        digest = package.current_hash_of('vn-0001', self.packages)
        self.queue.approve('vn-0001', 'x', digest, 1)
        with self.assertRaises(RuntimeError):
            self.queue.publish_due(1, binding.platform, binding.current_hash_of)
        self.queue.publish_due(2, binding.platform, binding.current_hash_of)
        self.assertEqual(self.queue.get('vn-0001', 'x').state.value, 'failed')
        self.assertEqual(len(calls), 1)

    def test_changed_hash_never_sends(self):
        binding = self.build()
        self.queue.approve('vn-0001', 'x', 'wrong-hash', 1)
        self.queue.publish_due(1, binding.platform, binding.current_hash_of)
        self.assertEqual(self.queue.get('vn-0001', 'x').state.value, 'failed')
        self.assertEqual(self.transport.calls, [])

    def test_optional_thread_and_configurable_target(self):
        self.config.pop('APPROVAL_TELEGRAM_THREAD_ID')
        self.config['X_INTENT_TARGET'] = 'x-en'
        self.config['APPROVAL_TARGET_QUEUES'] = f'x-en={pathlib.Path(self.tmp.name) / "x.db"}'
        self.approvals.account_queues = {'x-en': self.queue}
        binding = self.build()
        self.assertIsNotNone(binding)
        binding.platform.publish('key', {'content_id': 'vn-0001'})
        self.assertNotIn('message_thread_id', self.transport.calls[0]['body'])

    def test_single_topic_routes_the_x_intent_message(self):
        self.config.update(
            {
                'TELEGRAM_SINGLE_TOPIC_CHAT_ID': '-1007777777777',
                'TELEGRAM_SINGLE_TOPIC_THREAD_ID': '77',
                'APPROVAL_TELEGRAM_CHAT_ID': '',
                'APPROVAL_TELEGRAM_THREAD_ID': '',
            }
        )
        binding = self.build()

        self.assertIsNotNone(binding)
        binding.platform.publish('key', {'content_id': 'vn-0001'})
        body = self.transport.calls[0]['body']
        self.assertEqual(body['chat_id'], '-1007777777777')
        self.assertEqual(body['message_thread_id'], 77)

    def test_malformed_single_topic_fails_closed(self):
        self.config['TELEGRAM_SINGLE_TOPIC_CHAT_ID'] = '-1007777777777'

        with self.assertLogs(level='WARNING') as logs:
            self.assertIsNone(self.build())

        self.assertIn('TELEGRAM_SINGLE_TOPIC', '\n'.join(logs.output))
        self.assertEqual(self.transport.calls, [])

    def test_shared_x_queue_is_never_attached_to_telegram_channel(self):
        self.config['TELEGRAM_CHANNEL_CHAT_ID'] = '@channel'
        self.config['APPROVAL_TARGET_QUEUES'] += ',telegram-channel=' + str(pathlib.Path(self.tmp.name) / 'x.db')
        self.approvals.account_queues = {'x': self.queue, 'telegram-channel': self.queue}
        with self.assertLogs(level='WARNING'):
            self.assertIsNone(runner.build_telegram_channel(self.config, approvals=self.approvals))

    def test_main_attaches_x_and_announces_it(self):
        self.approvals.start = mock.Mock()
        self.approvals.close = mock.Mock()
        with mock.patch.object(runner, 'ensure_shared_store'), \
             mock.patch.object(runner, 'build_reports', return_value=None), \
             mock.patch.object(runner, 'build_approvals', return_value=self.approvals), \
             mock.patch.object(runner, 'build_telegram_channel', return_value=None), \
             mock.patch.object(runner, 'build_youtube_channel', return_value=None), \
             mock.patch.object(runner, 'build_dispatcher', return_value=None), \
             mock.patch.object(runner, 'build_kanban_intake', return_value=None), \
             mock.patch.object(runner, 'build_bottleneck_writer', return_value=None), \
             mock.patch.object(runner, 'build_department_narrator', return_value=None), \
             mock.patch.object(runner, 'run_loop') as loop, \
             self.assertLogs(level='INFO') as logs:
            runner.main(pathlib.Path(self.tmp.name) / 'heartbeat', env=self.config)
        bindings = loop.call_args.args[0]
        self.assertEqual(len(bindings), 1)
        self.assertIs(bindings[0][0], self.queue)
        self.assertTrue(any('X Web Intent' in line for line in logs.output))
        self.assertTrue(all(TOKEN not in line for line in logs.output))

    def test_main_preserves_telegram_and_youtube_bindings_without_x(self):
        self.approvals.account_queues = {'telegram-channel': mock.Mock(), 'youtube-main': mock.Mock()}
        self.approvals.start = mock.Mock()
        self.approvals.close = mock.Mock()
        self.config['APPROVAL_TARGET_QUEUES'] = (
            f'telegram-channel={self.tmp.name}/telegram.db,youtube-main={self.tmp.name}/youtube.db'
        )
        telegram = mock.Mock(account='telegram-channel', binding=('telegram',))
        youtube = mock.Mock(account='youtube-main', binding=('youtube',))
        with mock.patch.object(runner, 'ensure_shared_store'), \
             mock.patch.object(runner, 'build_reports', return_value=None), \
             mock.patch.object(runner, 'build_approvals', return_value=self.approvals), \
             mock.patch.object(runner, 'build_telegram_channel', return_value=telegram), \
             mock.patch.object(runner, 'build_youtube_channel', return_value=youtube), \
             mock.patch.object(runner, 'build_dispatcher', return_value=None), \
             mock.patch.object(runner, 'build_kanban_intake', return_value=None), \
             mock.patch.object(runner, 'build_bottleneck_writer', return_value=None), \
             mock.patch.object(runner, 'build_department_narrator', return_value=None), \
             mock.patch.object(runner, 'run_loop') as loop, \
             self.assertLogs(level='WARNING') as logs:
            runner.main(pathlib.Path(self.tmp.name) / 'heartbeat', env=self.config)
        self.assertEqual(loop.call_args.args[0], (telegram.binding, youtube.binding))
        self.assertEqual(len(logs.output), 1)
        self.assertNotIn(TOKEN, logs.output[0])
        self.assertNotIn(self.tmp.name, logs.output[0])

    def test_x_target_cannot_reuse_youtube_or_telegram_account(self):
        for target in ('youtube-main', 'telegram-channel'):
            with self.subTest(target=target):
                self.config['X_INTENT_TARGET'] = target
                self.config['APPROVAL_TARGET_QUEUES'] = f'{target}={pathlib.Path(self.tmp.name) / "x.db"}'
                self.approvals.account_queues = {target: self.queue}
                with self.assertLogs(level='WARNING'):
                    self.assertIsNone(self.build())

    def test_approval_poller_starts_after_bindings_are_ready(self):
        self.approvals.start = mock.Mock()
        self.approvals.close = mock.Mock()
        def build_youtube(*args, **kwargs):
            self.approvals.start.assert_not_called()
            return None
        with mock.patch.object(runner, 'ensure_shared_store'), \
             mock.patch.object(runner, 'build_reports', return_value=None), \
             mock.patch.object(runner, 'build_approvals', return_value=self.approvals), \
             mock.patch.object(runner, 'build_telegram_channel', return_value=None), \
             mock.patch.object(runner, 'build_youtube_channel', side_effect=build_youtube), \
             mock.patch.object(runner, 'build_dispatcher', return_value=None), \
             mock.patch.object(runner, 'build_kanban_intake', return_value=None), \
             mock.patch.object(runner, 'build_bottleneck_writer', return_value=None), \
             mock.patch.object(runner, 'build_department_narrator', return_value=None), \
             mock.patch.object(runner, 'run_loop'):
            runner.main(pathlib.Path(self.tmp.name) / 'heartbeat', env=self.config)
        self.approvals.start.assert_called_once()

    def test_telegram_refuses_aliased_path_to_x_database(self):
        root = pathlib.Path(self.tmp.name)
        self.config['TELEGRAM_CHANNEL_CHAT_ID'] = '@channel'
        self.config['APPROVAL_TARGET_QUEUES'] += ',telegram-channel=' + str(root / 'subdir' / '..' / 'x.db')
        self.approvals.account_queues = {'x': self.queue, 'telegram-channel': mock.Mock()}
        with self.assertLogs(level='WARNING'):
            self.assertIsNone(runner.build_telegram_channel(self.config, approvals=self.approvals))

    def test_long_intent_fails_with_length_and_content_id_without_sending(self):
        caption = self.packages / 'vn-0001/captions/x.txt'
        caption.write_text('👨‍👩‍👧‍👦' * 140, encoding='utf-8')
        manifest = package.read_manifest(self.packages, 'vn-0001')
        manifest['files'] = package.collect_file_hashes(
            self.packages, 'vn-0001', ['captions/x.txt', 'video.mp4']
        )
        package.write_manifest(self.packages, 'vn-0001', manifest)
        digest = package.current_hash_of('vn-0001', self.packages)
        binding = self.build()
        self.queue.approve('vn-0001', 'x', digest, 1)
        self.queue.publish_due(1, binding.platform, binding.current_hash_of)
        job = self.queue.get('vn-0001', 'x')
        self.assertEqual(job.state.value, 'failed')
        self.assertIn('vn-0001', job.last_error)
        self.assertIn('UTF-16', job.last_error)
        self.assertRegex(job.last_error, r'\d+.*4096')
        self.assertNotIn('👨', job.last_error)
        self.assertNotIn(str(self.packages), job.last_error)
        self.assertEqual(self.transport.calls, [])
