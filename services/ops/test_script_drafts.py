import pathlib
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from content.test_text_pipeline import REPO_ROOT, SAMPLE_BRIEF, FakeRole, WRITER_MODEL, REVIEWER_MODEL, script_text, guard_response
from script_drafts import DraftError, ScriptDrafts
from test_telegram_channel import FakeTransport


class DraftTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.briefs = self.root / 'briefs'
        self.briefs.mkdir()
        shutil.copy(SAMPLE_BRIEF, self.briefs / 'brief.yaml')
        self.transport = FakeTransport()
        self.clients = {'writer-vn': FakeRole(WRITER_MODEL, [script_text()], 'writer-vn'),
                        'reviewer': FakeRole(REVIEWER_MODEL, [guard_response()], 'reviewer')}
        self.config = {'BRIEFS_DIR': str(self.briefs), 'OPS_REPO_ROOT': str(REPO_ROOT),
                       'PACKAGES_ROOT': str(self.root / 'packages'), 'SCRIPT_DRAFT_STATE_DB': str(self.root / 'state.db'),
                       'SCRIPT_DRAFT_DAILY_LIMIT': '1', 'TELEGRAM_BOT_TOKEN': 'test',
                       'SCRIPT_REVIEW_TELEGRAM_CHAT_ID': 'test-chat', 'SCRIPT_REVIEW_TELEGRAM_THREAD_ID': '12'}
        self.service = ScriptDrafts(self.config, clients=self.clients, telegram_transport=self.transport)

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_send_and_limit(self):
        # Sample brief's ID is overridden in the fixture to match the generated script.
        content = (self.briefs / 'brief.yaml').read_text().replace('vn-0000', 'vn-0001')
        import yaml
        data = yaml.safe_load(content)
        data['content_id'] = 'vn-0001'
        (self.briefs / 'brief.yaml').write_text(yaml.safe_dump(data, allow_unicode=True))
        result = self.service.create_script_draft('brief')
        self.assertEqual(result['content_id'], 'vn-0001')
        self.assertEqual(result['remaining_today'], 0)
        body = self.transport.calls[0]['body']
        self.assertEqual(body['chat_id'], 'test-chat')
        self.assertEqual(body['message_thread_id'], 12)
        self.assertIn('BẢN NHÁP CHƯA DUYỆT', body['text'])
        self.assertNotIn('parse_mode', body)
        self.assertEqual(self.service.list_script_drafts()['drafts'][0]['score'], 4)
        self.service.send_script_draft('vn-0001')
        with self.assertRaisesRegex(DraftError, 'hết lượt'):
            self.service.create_script_draft('brief')

    def test_below_threshold_still_sent(self):
        import yaml
        path = self.briefs / 'brief.yaml'
        data = yaml.safe_load(path.read_text())
        data['content_id'] = 'vn-0001'
        path.write_text(yaml.safe_dump(data, allow_unicode=True))
        self.clients['writer-vn']._responses = [script_text(), script_text()]
        self.clients['reviewer']._responses = [guard_response(3), guard_response(3)]
        result = self.service.create_script_draft('brief')
        self.assertEqual(result['status'], 'needs_director')
        self.assertFalse(result['passed'])
        self.assertGreater(len(self.transport.calls), 0)

    def test_rejects_unsafe_and_missing_config_and_busy(self):
        for value in ('../bad', 'bad/name', 'a..b'):
            with self.assertRaises(DraftError):
                self.service.create_script_draft(value)
        outside = self.root / 'outside.yaml'
        shutil.copy(SAMPLE_BRIEF, outside)
        (self.briefs / 'link.yaml').symlink_to(outside)
        with self.assertRaises(DraftError):
            self.service.create_script_draft('link')
        for value in ('../bad', 'a/b'):
            with self.assertRaises(DraftError):
                self.service.send_script_draft(value)
        self.service.lock.acquire()
        try:
            with self.assertRaisesRegex(DraftError, 'job'):
                self.service.create_script_draft('brief')
        finally:
            self.service.lock.release()
        for field in ('TELEGRAM_BOT_TOKEN', 'SCRIPT_REVIEW_TELEGRAM_CHAT_ID'):
            config = dict(self.config)
            config.pop(field)
            service = ScriptDrafts(config, clients=self.clients, telegram_transport=self.transport)
            with self.assertRaisesRegex(DraftError, 'Thiếu cấu hình'):
                service.create_script_draft('brief')
        self.assertEqual(self.clients['writer-vn'].requests_used, 0)

    def test_job_does_not_wait_for_another_job(self):
        started, release = threading.Event(), threading.Event()
        failures = []
        def run_blocking(**kwargs):
            started.set()
            release.wait(5)
            raise ValueError('stop')
        def job():
            try:
                self.service.create_script_draft('brief')
            except DraftError as exc:
                failures.append(str(exc))
        with mock.patch('script_drafts.run_text', side_effect=run_blocking):
            worker = threading.Thread(target=job)
            worker.start()
            try:
                self.assertTrue(started.wait(5))
                with self.assertRaisesRegex(DraftError, 'job'):
                    self.service.create_script_draft('brief')
            finally:
                release.set()
                worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(len(failures), 1)

    def test_failure_before_first_request_refunds_and_after_request_counts(self):
        from content.llm import QuotaExhausted
        with mock.patch('script_drafts.run_text', side_effect=ValueError('bad input')):
            with self.assertRaises(DraftError):
                self.service.create_script_draft('brief')
        self.clients['writer-vn']._responses = [QuotaExhausted('secret')]
        with self.assertRaisesRegex(DraftError, 'hết hạn mức model'):
            self.service.create_script_draft('brief')
        with self.assertRaisesRegex(DraftError, 'hết lượt'):
            self.service.create_script_draft('brief')

    def test_rejects_package_symlink(self):
        root = self.root / 'packages'
        root.mkdir()
        target = self.root / 'external'
        target.mkdir()
        (target / 'manifest.json').write_text('{}')
        (root / 'vn-0001').symlink_to(target, target_is_directory=True)
        with self.assertRaises(DraftError):
            self.service.send_script_draft('vn-0001')
