"""Test T053: nối YouTube Publisher vào vòng lặp Ops.

Transport giả, đồng hồ giả và SQLite/temp dir: không gọi mạng, không có token thật.
Phủ: đủ cấu hình → binding YouTube cạnh Telegram, thiếu từng bí mật → một dòng log nêu
tên, thiếu hàng đợi/trùng DB Telegram/public khi chưa cho phép/sai privacy → không
binding + một dòng log; access token được cache, làm mới gần hạn, lỗi tạm thời khác lỗi
hẳn, token không lộ ra `str`/`repr`/log/thông điệp lỗi; đọc `video.mp4` +
`captions/youtube.txt` thật (kể cả traversal/symlink/rỗng/hỏng UTF-8) và nhãn AI từ
`manifest.ai_disclosure`; đăng qua wrapper gửi đúng `privacyStatus` và
`containsSyntheticMedia`.
"""
import json
import logging
import pathlib
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import package
from ops_queue import PermanentError, State, TransientError
import runner as runner_module
from runner import build_approvals, build_youtube_channel, youtube_load_video
from youtube_channel import Video

CONTENT_ID = 'vn-0001'
ACCOUNT = 'youtube-main'
TELEGRAM_ACCOUNT = 'telegram-main'
CHAT_ID = '@kenh_thu_nghiem'
BOT_TOKEN = '123456:fake-token'
CLIENT_ID = 'client-id.apps.googleusercontent.test'
CLIENT_SECRET = 'client-secret-value'
REFRESH_TOKEN = 'refresh-token-value'
ACCESS_TOKEN = 'ya29.access-token-value'
VIDEO_ID = 'yt-video-1'
CAPTION = 'Tiêu đề video thử\n\nMô tả chi tiết của video.\n\n#bietthem #thunghiem\n'
VIDEO_BYTES = b'\x00\x00\x00\x18ftypmp42fake-video-bytes'
TOKEN_URI = 'https://oauth2.googleapis.com/token'
UPLOAD_SESSION = 'https://upload.example.test/session/abc'


def no_network(*_args, **_kwargs):
    raise AssertionError('test không được gọi mạng')


def write_package(
    root: Path,
    content_id: str = CONTENT_ID,
    caption: str = CAPTION,
    *,
    video: bytes = VIDEO_BYTES,
    include_video: bool = True,
    synthetic_voice: bool = True,
    synthetic_images: bool = False,
) -> dict:
    """Dựng gói thật bằng helper của ``package.py``; trả manifest đã đọc lại."""
    directory = root / content_id
    (directory / 'captions').mkdir(parents=True, exist_ok=True)
    (directory / 'captions' / 'youtube.txt').write_text(caption, encoding='utf-8')
    relpaths = ['captions/youtube.txt']
    if include_video:
        (directory / 'video.mp4').write_bytes(video)
        relpaths.insert(0, 'video.mp4')
    files = package.collect_file_hashes(root, content_id, relpaths)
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
            'ai_disclosure': {
                'synthetic_voice': synthetic_voice,
                'synthetic_images': synthetic_images,
            },
            'brand_guard': {},
            'targets': [ACCOUNT],
        },
    )
    return package.read_manifest(root, content_id)


class Clock:
    """Đồng hồ giả: test tự quyết định thời điểm để kiểm tra cache token."""

    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeTransport:
    """Ghi lại lời gọi; trả phản hồi cố định cho token endpoint và hai bước upload."""

    def __init__(
        self,
        *,
        token_status: int = 200,
        token_body: bytes | None = None,
        video_id: str = VIDEO_ID,
    ) -> None:
        self.calls: list[dict] = []
        self.token_status = token_status
        self.token_body = (
            json.dumps({'access_token': ACCESS_TOKEN, 'expires_in': 3600}).encode('utf-8')
            if token_body is None
            else token_body
        )
        self.video_id = video_id

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append(
            {
                'method': method,
                'url': url,
                'headers': dict(headers),
                'body': body,
                'timeout': timeout,
            }
        )
        parsed = urllib.parse.urlsplit(url)
        if parsed.netloc == 'oauth2.googleapis.com':
            return self.token_status, {}, self.token_body
        if 'uploadType=resumable' in parsed.query:
            return 200, {'Location': UPLOAD_SESSION}, b''
        if url.startswith(UPLOAD_SESSION):
            return 200, {}, json.dumps({'id': self.video_id}).encode('utf-8')
        if parsed.path.endswith('/youtube/v3/search'):
            return 200, {}, b'{"items": []}'
        if parsed.path.endswith('/youtube/v3/videos'):
            return 200, {}, b'{"items": []}'
        raise AssertionError(f'không có phản hồi cho {url}')

    @property
    def token_calls(self) -> list[dict]:
        return [call for call in self.calls if 'oauth2.googleapis.com' in call['url']]

    @property
    def session_calls(self) -> list[dict]:
        return [call for call in self.calls if 'uploadType=resumable' in call['url']]

    @property
    def upload_calls(self) -> list[dict]:
        return [call for call in self.calls if call['url'].startswith(UPLOAD_SESSION)]

    def metadata(self) -> dict:
        return json.loads(self.session_calls[0]['body'].decode('utf-8'))


class YoutubeEnvTest(unittest.TestCase):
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
            'TELEGRAM_CHANNEL_BOT_TOKEN': BOT_TOKEN,
            'TELEGRAM_CHANNEL_CHAT_ID': CHAT_ID,
            'APPROVAL_STATE_DB': str(self.root / 'approvals.db'),
            'APPROVAL_TARGET_QUEUES': (
                f'{TELEGRAM_ACCOUNT}={self.root / "telegram.db"},'
                f'{ACCOUNT}={self.root / "youtube.db"}'
            ),
            'PACKAGES_ROOT': str(self.packages),
            'YOUTUBE_CLIENT_ID': CLIENT_ID,
            'YOUTUBE_CLIENT_SECRET': CLIENT_SECRET,
            'YOUTUBE_REFRESH_TOKEN': REFRESH_TOKEN,
        }
        env.update(overrides)
        return env

    def approvals(self, **overrides):
        built = build_approvals(self.env(**overrides), transport=no_network)
        if built is not None:
            self.addCleanup(built.close)
        return built

    def build(self, transport=None, token_provider=None, clock=None, **overrides):
        approvals = self.approvals(**overrides)
        self.assertIsNotNone(approvals)
        built = build_youtube_channel(
            self.env(**overrides),
            approvals=approvals,
            transport=transport or FakeTransport(),
            token_provider=token_provider,
            clock=clock or Clock(),
        )
        return built


class BuildYoutubeChannelTest(YoutubeEnvTest):
    def test_full_config_returns_one_binding_on_the_approvals_queue(self):
        approvals = self.approvals()
        built = build_youtube_channel(
            self.env(),
            approvals=approvals,
            transport=FakeTransport(),
            clock=Clock(),
        )

        self.assertIsNotNone(built)
        self.assertEqual(built.account, ACCOUNT)
        # Dùng lại đúng đối tượng OpsQueue của phần duyệt: không mở kết nối thứ hai.
        self.assertIs(built.queue, approvals.account_queues[ACCOUNT])
        self.assertIsInstance(built.platform, runner_module._RefreshingYoutube)
        self.assertEqual(len(built.binding), 3)
        self.assertIs(built.binding[0], built.queue)
        self.assertEqual(built.current_hash_of(CONTENT_ID), self.manifest['package_hash'])

    def test_missing_each_secret_logs_one_line_naming_it(self):
        approvals = self.approvals()
        for name in ('YOUTUBE_CLIENT_ID', 'YOUTUBE_CLIENT_SECRET', 'YOUTUBE_REFRESH_TOKEN'):
            with self.subTest(name=name):
                with self.assertLogs(level=logging.WARNING) as logs:
                    built = build_youtube_channel(
                        self.env(**{name: ''}), approvals=approvals
                    )
                self.assertIsNone(built)
                self.assertEqual(len(logs.records), 1)
                self.assertIn(name, logs.output[0])
                for secret in (CLIENT_SECRET, REFRESH_TOKEN):
                    self.assertNotIn(secret, logs.output[0])

    def test_target_must_have_a_queue_in_approval_target_queues(self):
        with self.assertLogs(level=logging.WARNING) as logs:
            built = self.build(YOUTUBE_TARGET='youtube-khac')
        self.assertIsNone(built)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('APPROVAL_TARGET_QUEUES', logs.output[0])

    def test_without_approvals_disables_with_one_line(self):
        with self.assertLogs(level=logging.WARNING) as logs:
            built = build_youtube_channel(self.env(), approvals=None)
        self.assertIsNone(built)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('APPROVAL_ENABLED', logs.output[0])

    def test_same_db_as_telegram_is_refused(self):
        shared = self.root / 'shared.db'
        env = self.env(
            APPROVAL_TARGET_QUEUES=(
                f'{TELEGRAM_ACCOUNT}={shared},{ACCOUNT}={shared}'
            )
        )
        approvals = build_approvals(env, transport=no_network)
        self.assertIsNotNone(approvals)
        self.addCleanup(approvals.close)

        with self.assertLogs(level=logging.WARNING) as logs:
            built = build_youtube_channel(env, approvals=approvals)

        self.assertIsNone(built)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('TELEGRAM_CHANNEL_TARGET', logs.output[0])

    def test_public_without_allow_public_is_refused(self):
        with self.assertLogs(level=logging.WARNING) as logs:
            built = self.build(YOUTUBE_PRIVACY_STATUS='public')
        self.assertIsNone(built)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('YOUTUBE_ALLOW_PUBLIC', logs.output[0])

    def test_public_with_allow_public_attaches(self):
        built = self.build(YOUTUBE_PRIVACY_STATUS='public', YOUTUBE_ALLOW_PUBLIC='1')
        self.assertIsNotNone(built)
        self.assertEqual(built.platform.privacy_status, 'public')

    def test_invalid_privacy_status_is_refused(self):
        with self.assertLogs(level=logging.WARNING) as logs:
            built = self.build(YOUTUBE_PRIVACY_STATUS='friends')
        self.assertIsNone(built)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('YOUTUBE_PRIVACY_STATUS', logs.output[0])

    def test_default_privacy_is_private_and_allow_public_off(self):
        built = self.build()
        self.assertEqual(built.platform.privacy_status, 'private')
        self.assertFalse(built.platform.allow_public)


class YoutubeTokensTest(unittest.TestCase):
    """Access token: cache tới gần hạn, lỗi mạng/5xx là tạm thời, 400 là lỗi hẳn."""

    def tokens(self, transport, clock) -> runner_module._YoutubeTokens:
        return runner_module._YoutubeTokens(
            REFRESH_TOKEN, CLIENT_ID, CLIENT_SECRET, transport=transport, clock=clock
        )

    def test_caches_token_until_five_minutes_before_expiry(self):
        transport = FakeTransport()
        clock = Clock()
        tokens = self.tokens(transport, clock)

        self.assertEqual(tokens.access_token(), ACCESS_TOKEN)
        self.assertEqual(len(transport.token_calls), 1)

        clock.now = 3299.0  # expires_in=3600, biên 300 giây: còn hạn
        self.assertEqual(tokens.access_token(), ACCESS_TOKEN)
        self.assertEqual(len(transport.token_calls), 1)

        clock.now = 3300.0  # chạm biên: làm mới
        self.assertEqual(tokens.access_token(), ACCESS_TOKEN)
        self.assertEqual(len(transport.token_calls), 2)

    def test_missing_expires_in_refreshes_every_call(self):
        transport = FakeTransport(
            token_body=json.dumps({'access_token': ACCESS_TOKEN}).encode('utf-8')
        )
        clock = Clock()
        tokens = self.tokens(transport, clock)

        tokens.access_token()
        tokens.access_token()

        self.assertEqual(len(transport.token_calls), 2)

    def test_transient_refresh_failure_is_transient(self):
        for status in (429, 500, 503):
            with self.subTest(status=status):
                transport = FakeTransport(token_status=status)
                tokens = self.tokens(transport, Clock())
                with self.assertRaises(TransientError):
                    tokens.access_token()

    def test_network_failure_is_transient(self):
        def broken(*_args):
            raise ConnectionError('mất mạng')

        tokens = self.tokens(broken, Clock())
        with self.assertRaises(TransientError):
            tokens.access_token()

    def test_invalid_grant_is_permanent(self):
        for status in (400, 401):
            with self.subTest(status=status):
                transport = FakeTransport(
                    token_status=status,
                    token_body=(
                        b'{"error": "invalid_grant", "refresh_token": "'
                        + REFRESH_TOKEN.encode('utf-8')
                        + b'", "client_secret": "'
                        + CLIENT_SECRET.encode('utf-8')
                        + b'"}'
                    ),
                )
                tokens = self.tokens(transport, Clock())
                with self.assertRaises(PermanentError) as caught:
                    tokens.access_token()
                message = str(caught.exception)
                self.assertIn(str(status), message)
                for secret in (REFRESH_TOKEN, CLIENT_SECRET, ACCESS_TOKEN):
                    self.assertNotIn(secret, message)

    def test_token_never_appears_in_str_repr_or_logs(self):
        transport = FakeTransport()
        tokens = self.tokens(transport, Clock())
        self.assertEqual(tokens.access_token(), ACCESS_TOKEN)

        for text in (str(tokens), repr(tokens)):
            for secret in (ACCESS_TOKEN, REFRESH_TOKEN, CLIENT_SECRET):
                self.assertNotIn(secret, text)
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.debug('token đã lấy: %s', tokens)
        for secret in (ACCESS_TOKEN, REFRESH_TOKEN, CLIENT_SECRET):
            self.assertNotIn(secret, '\n'.join(logs.output))


class LoadVideoTest(YoutubeEnvTest):
    def loader(self):
        return youtube_load_video(self.packages)

    def test_reads_title_description_and_ai_label_from_the_package(self):
        video = self.loader()(CONTENT_ID)

        self.assertIsInstance(video, Video)
        self.assertEqual(video.title, 'Tiêu đề video thử')
        self.assertEqual(
            video.description, 'Mô tả chi tiết của video.\n\n#bietthem #thunghiem'
        )
        self.assertTrue(video.contains_synthetic_media)
        self.assertEqual(Path(video.file_path), self.packages / CONTENT_ID / 'video.mp4')

    def test_synthetic_images_also_sets_the_ai_label(self):
        write_package(
            self.packages,
            'vn-0002',
            synthetic_voice=False,
            synthetic_images=True,
        )
        self.assertTrue(self.loader()('vn-0002').contains_synthetic_media)

    def test_package_without_synthetic_media_has_no_ai_label(self):
        write_package(
            self.packages,
            'vn-0002',
            synthetic_voice=False,
            synthetic_images=False,
        )
        self.assertFalse(self.loader()('vn-0002').contains_synthetic_media)

    def test_missing_caption_raises(self):
        (self.packages / CONTENT_ID / 'captions' / 'youtube.txt').unlink()
        with self.assertRaises(PermanentError):
            self.loader()(CONTENT_ID)

    def test_missing_video_file_raises(self):
        (self.packages / CONTENT_ID / 'video.mp4').unlink()
        with self.assertRaises(PermanentError):
            self.loader()(CONTENT_ID)

    def test_video_not_declared_in_manifest_raises(self):
        write_package(self.packages, 'vn-0002', include_video=False)
        (self.packages / 'vn-0002' / 'video.mp4').write_bytes(VIDEO_BYTES)
        with self.assertRaises(PermanentError) as caught:
            self.loader()('vn-0002')
        self.assertIn('video.mp4', str(caught.exception))

    def test_empty_caption_or_empty_title_raises(self):
        for caption in ('', '   \n\n', '\n\nMô tả không có tiêu đề\n'):
            with self.subTest(caption=caption):
                write_package(self.packages, 'vn-0002', caption)
                with self.assertRaises(PermanentError):
                    self.loader()('vn-0002')

    def test_non_utf8_caption_raises(self):
        (self.packages / CONTENT_ID / 'captions' / 'youtube.txt').write_bytes(
            b'\xff\xfe\x00'
        )
        with self.assertRaises(PermanentError):
            self.loader()(CONTENT_ID)

    def test_unsafe_content_ids_are_rejected(self):
        for content_id in ('../etc/passwd', 'vn-1/../../x', '.', '', 'VN-0001'):
            with self.subTest(content_id=content_id):
                with self.assertRaises(PermanentError):
                    self.loader()(content_id)

    def test_missing_manifest_raises(self):
        with self.assertRaises(PermanentError):
            self.loader()('vn-0009')

    def test_symlinked_caption_is_rejected(self):
        outside = self.root / 'outside.txt'
        outside.write_text('Nội dung ngoài kho gói.\n', encoding='utf-8')
        caption = self.packages / CONTENT_ID / 'captions' / 'youtube.txt'
        caption.unlink()
        caption.symlink_to(outside)

        with self.assertRaises(PermanentError):
            self.loader()(CONTENT_ID)

    def test_symlinked_video_is_rejected(self):
        outside = self.root / 'outside.mp4'
        outside.write_bytes(VIDEO_BYTES)
        video = self.packages / CONTENT_ID / 'video.mp4'
        video.unlink()
        video.symlink_to(outside)

        with self.assertRaises(PermanentError):
            self.loader()(CONTENT_ID)

    def test_symlinked_captions_directory_is_rejected(self):
        directory = self.packages / CONTENT_ID / 'captions'
        outside = self.root / 'captions-outside'
        outside.mkdir()
        (outside / 'youtube.txt').write_text(CAPTION, encoding='utf-8')
        (directory / 'youtube.txt').unlink()
        directory.rmdir()
        directory.symlink_to(outside, target_is_directory=True)

        with self.assertRaises(PermanentError):
            self.loader()(CONTENT_ID)


class PublishTest(YoutubeEnvTest):
    def publish_due(self, built, now: float = 1.0):
        built.queue.approve(
            CONTENT_ID, ACCOUNT, self.manifest['package_hash'], run_at=0
        )
        return built.queue.publish_due(now, built.platform, built.current_hash_of)

    def test_approved_package_is_uploaded_with_privacy_and_ai_label(self):
        transport = FakeTransport()
        built = self.build(transport=transport)
        self.assertIsNotNone(built)

        processed = self.publish_due(built)

        job = built.queue.get(CONTENT_ID, ACCOUNT)
        self.assertEqual((job.state, job.remote_id), (State.SENT, VIDEO_ID))
        self.assertEqual(len(processed), 1)
        self.assertEqual(len(transport.token_calls), 1)
        self.assertEqual(len(transport.session_calls), 1)
        self.assertEqual(len(transport.upload_calls), 1)

        metadata = transport.metadata()
        self.assertEqual(metadata['status']['privacyStatus'], 'private')
        self.assertTrue(metadata['status']['containsSyntheticMedia'])
        self.assertEqual(metadata['snippet']['title'], 'Tiêu đề video thử')
        self.assertIn('Mô tả chi tiết của video.', metadata['snippet']['description'])
        # Token vừa làm mới đi trong header Authorization, không vào URL.
        self.assertEqual(
            transport.session_calls[0]['headers']['Authorization'],
            f'Bearer {ACCESS_TOKEN}',
        )
        self.assertNotIn(ACCESS_TOKEN, transport.session_calls[0]['url'])
        self.assertEqual(transport.upload_calls[0]['body'], VIDEO_BYTES)

    def test_unlisted_privacy_from_config_is_sent(self):
        transport = FakeTransport()
        built = self.build(transport=transport, YOUTUBE_PRIVACY_STATUS='unlisted')

        self.publish_due(built)

        self.assertEqual(
            transport.metadata()['status']['privacyStatus'], 'unlisted'
        )

    def test_package_without_synthetic_media_has_no_ai_label_in_payload(self):
        write_package(
            self.packages,
            'vn-0002',
            synthetic_voice=False,
            synthetic_images=False,
        )
        manifest = package.read_manifest(self.packages, 'vn-0002')
        transport = FakeTransport()
        built = self.build(transport=transport)

        built.queue.approve('vn-0002', ACCOUNT, manifest['package_hash'], run_at=0)
        built.queue.publish_due(1.0, built.platform, built.current_hash_of)

        self.assertNotIn(
            'containsSyntheticMedia', transport.metadata()['status']
        )

    def test_token_is_reused_across_publishes_until_near_expiry(self):
        transport = FakeTransport()
        clock = Clock()
        built = self.build(transport=transport, clock=clock)

        self.publish_due(built)
        write_package(self.packages, 'vn-0002')
        manifest = package.read_manifest(self.packages, 'vn-0002')
        built.queue.approve('vn-0002', ACCOUNT, manifest['package_hash'], run_at=0)
        built.queue.publish_due(2.0, built.platform, built.current_hash_of)

        self.assertEqual(len(transport.token_calls), 1)
        self.assertEqual(len(transport.upload_calls), 2)

    def test_refresh_failure_keeps_the_job_retryable_without_leaking_secrets(self):
        transport = FakeTransport(token_status=503)
        built = self.build(transport=transport)
        records: list[logging.LogRecord] = []

        class Capture(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records.append(record)

        handler = Capture()
        logging.getLogger().addHandler(handler)
        self.addCleanup(logging.getLogger().removeHandler, handler)

        self.publish_due(built)

        job = built.queue.get(CONTENT_ID, ACCOUNT)
        self.assertEqual(job.state, State.QUEUED)
        self.assertEqual(job.attempts, 1)
        logged = '\n'.join(record.getMessage() for record in records)
        for secret in (ACCESS_TOKEN, REFRESH_TOKEN, CLIENT_SECRET):
            self.assertNotIn(secret, logged)
            self.assertNotIn(secret, job.last_error or '')

    def test_find_by_key_returns_none_when_youtube_has_no_match(self):
        transport = FakeTransport()
        built = self.build(transport=transport)

        self.assertIsNone(
            built.platform.find_by_key(f'{ACCOUNT}::{CONTENT_ID}')
        )
        self.assertTrue(
            any('/youtube/v3/search' in call['url'] for call in transport.calls)
        )


class MainWiringTest(YoutubeEnvTest):
    def run_main(self, env: dict) -> tuple:
        approvals = build_approvals(env, transport=no_network)
        self.assertIsNotNone(approvals)
        self.addCleanup(approvals.close)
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

    def test_main_attaches_telegram_and_youtube_bindings(self):
        bindings, approvals = self.run_main(self.env())

        self.assertEqual(len(bindings), 2)
        telegram_queue, _telegram_platform, _hash = bindings[0]
        self.assertIs(telegram_queue, approvals.account_queues[TELEGRAM_ACCOUNT])
        youtube_queue, youtube_platform, current_hash_of = bindings[1]
        self.assertIs(youtube_queue, approvals.account_queues[ACCOUNT])
        self.assertIsInstance(youtube_platform, runner_module._RefreshingYoutube)
        self.assertEqual(current_hash_of(CONTENT_ID), self.manifest['package_hash'])

    def test_main_logs_attached_platforms_without_secrets(self):
        with self.assertLogs(level=logging.INFO) as logs:
            self.run_main(self.env())

        startup = [
            record.getMessage()
            for record in logs.records
            if record.getMessage().startswith('Ops bắt đầu')
        ]
        self.assertEqual(len(startup), 1)
        self.assertIn('Telegram', startup[0])
        self.assertIn('YouTube', startup[0])
        for secret in (BOT_TOKEN, CLIENT_SECRET, REFRESH_TOKEN, ACCESS_TOKEN):
            self.assertNotIn(secret, startup[0])

    def test_main_keeps_running_without_youtube_secrets(self):
        with self.assertLogs(level=logging.WARNING) as logs:
            bindings, _approvals = self.run_main(self.env(YOUTUBE_REFRESH_TOKEN=''))

        self.assertEqual(len(bindings), 1)
        named = [
            record
            for record in logs.records
            if 'YOUTUBE_REFRESH_TOKEN' in record.getMessage()
        ]
        self.assertEqual(len(named), 1)


if __name__ == '__main__':
    unittest.main()
