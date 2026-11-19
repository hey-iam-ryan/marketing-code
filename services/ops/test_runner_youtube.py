"""Test T053: nối YouTube Publisher vào vòng lặp Ops.

Transport giả, đồng hồ giả và SQLite/temp dir: không gọi mạng, không có token thật.
Phủ: đủ cấu hình → binding YouTube cạnh Telegram, thiếu từng bí mật → một dòng log nêu
tên, thiếu hàng đợi/trùng DB của bất kỳ tài khoản khác/public khi chưa cho phép/sai
privacy/hai giới hạn sai → không binding + một dòng log; access token được cache, làm mới
gần hạn, lỗi tạm thời khác lỗi hẳn, token không lộ ra `str`/`repr`/log/thông điệp lỗi;
401 của API làm mới token và thử lại một lần (401 thứ hai vẫn hẳn, khóa bằng test định
dạng thông điệp của `YoutubeChannel`); tra cứu cùng khóa bị giãn 300 giây và lỗi token
khi tra cứu là lỗi tạm thời; heartbeat được touch trong lúc gọi và thôi sau khi gọi
xong/treo quá trần; trần dung lượng + timeout từ env đi vào client; đọc `video.mp4` +
`captions/youtube.txt` thật (kể cả traversal/symlink/rỗng/hỏng UTF-8/caption chứa dấu
khóa) và nhãn AI từ `manifest.ai_disclosure`; đăng qua wrapper gửi đúng `privacyStatus`
và `containsSyntheticMedia`; job `sending` sau khi chết giữa upload được đối chiếu thấy
video đã đăng nên **không** tải lên lần hai.
"""
import json
import logging
import pathlib
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import package
from ops_queue import OpsQueue, PermanentError, State, TransientError
import runner as runner_module
from runner import build_approvals, build_youtube_channel, youtube_load_video
from youtube_channel import Video, YoutubeChannel

CONTENT_ID = 'vn-0001'
ACCOUNT = 'youtube-main'
TELEGRAM_ACCOUNT = 'telegram-channel'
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
    """Ghi lại lời gọi; trả phản hồi cố định cho token endpoint, tra cứu và hai bước upload.

    ``found_key`` giả lập video đã đăng có dấu ``[ops-key: <khóa>]`` (đường chống trùng);
    ``unauthorized_attempts`` trả 401 cho N lời gọi API đầu tiên; ``raise_on_upload`` làm
    hỏng bước PUT (tiến trình "chết" giữa lúc tải).
    """

    def __init__(
        self,
        *,
        token_status: int = 200,
        token_body: bytes | None = None,
        video_id: str = VIDEO_ID,
        found_key: str | None = None,
        unauthorized_attempts: int = 0,
        raise_on_upload: BaseException | None = None,
    ) -> None:
        self.calls: list[dict] = []
        self.token_status = token_status
        self.token_body = (
            json.dumps({'access_token': ACCESS_TOKEN, 'expires_in': 3600}).encode('utf-8')
            if token_body is None
            else token_body
        )
        self.video_id = video_id
        self.found_key = found_key
        self.unauthorized_attempts = unauthorized_attempts
        self.raise_on_upload = raise_on_upload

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
            return self._unauthorized_or(
                200, {'Location': UPLOAD_SESSION}, b''
            )
        if url.startswith(UPLOAD_SESSION):
            if self.raise_on_upload is not None:
                raise self.raise_on_upload
            return 200, {}, json.dumps({'id': self.video_id}).encode('utf-8')
        if parsed.path.endswith('/youtube/v3/search'):
            return self._unauthorized_or(200, {}, self._search_body())
        if parsed.path.endswith('/youtube/v3/videos'):
            if method == 'DELETE':
                return self._unauthorized_or(204, {}, b'')
            return 200, {}, self._videos_body()
        raise AssertionError(f'không có phản hồi cho {url}')

    def _unauthorized_or(self, status: int, headers: dict, body: bytes):
        if self.unauthorized_attempts > 0:
            self.unauthorized_attempts -= 1
            return (
                401,
                {},
                b'{"error": {"message": "Unauthorized",'
                b' "errors": [{"reason": "authError"}]}}',
            )
        return status, headers, body

    def _search_body(self) -> bytes:
        if self.found_key is None:
            return b'{"items": []}'
        return json.dumps(
            {'items': [{'id': {'videoId': self.video_id}}]}
        ).encode('utf-8')

    def _videos_body(self) -> bytes:
        if self.found_key is None:
            return b'{"items": [{"id": "%s", "snippet": {"description": ""}}]}' % (
                self.video_id.encode('utf-8')
            )
        return json.dumps(
            {
                'items': [
                    {
                        'id': self.video_id,
                        'snippet': {'description': f'[ops-key: {self.found_key}]'},
                    }
                ]
            }
        ).encode('utf-8')

    @property
    def token_calls(self) -> list[dict]:
        return [call for call in self.calls if 'oauth2.googleapis.com' in call['url']]

    @property
    def search_calls(self) -> list[dict]:
        return [
            call
            for call in self.calls
            if urllib.parse.urlsplit(call['url']).path.endswith('/youtube/v3/search')
        ]

    @property
    def session_calls(self) -> list[dict]:
        return [call for call in self.calls if 'uploadType=resumable' in call['url']]

    @property
    def upload_calls(self) -> list[dict]:
        return [call for call in self.calls if call['url'].startswith(UPLOAD_SESSION)]

    @property
    def delete_calls(self) -> list[dict]:
        return [
            call
            for call in self.calls
            if call['method'] == 'DELETE'
            and urllib.parse.urlsplit(call['url']).path.endswith('/youtube/v3/videos')
        ]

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

    def build(
        self,
        transport=None,
        token_provider=None,
        clock=None,
        heartbeat=None,
        **overrides,
    ):
        approvals = self.approvals(**overrides)
        self.assertIsNotNone(approvals)
        return build_youtube_channel(
            self.env(**overrides),
            approvals=approvals,
            transport=transport or FakeTransport(),
            token_provider=token_provider,
            clock=clock or Clock(),
            heartbeat=heartbeat,
        )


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
        self.assertIn(TELEGRAM_ACCOUNT, logs.output[0])
        self.assertNotIn(str(shared), logs.output[0])

    def test_same_db_as_any_other_account_is_refused(self):
        shared = self.root / 'shared-youtube.db'
        env = self.env(
            APPROVAL_TARGET_QUEUES=(
                f'{TELEGRAM_ACCOUNT}={self.root / "telegram.db"},'
                f'{ACCOUNT}={shared},youtube-second={shared}'
            )
        )
        approvals = build_approvals(env, transport=no_network)
        self.assertIsNotNone(approvals)
        self.addCleanup(approvals.close)

        with self.assertLogs(level=logging.WARNING) as logs:
            built = build_youtube_channel(env, approvals=approvals)

        self.assertIsNone(built)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('youtube-second', logs.output[0])
        self.assertNotIn(str(shared), logs.output[0])

    def test_invalid_max_upload_bytes_is_refused(self):
        for value in ('0', '-1', 'abc', '1.5', '128MiB'):
            with self.subTest(value=value):
                with self.assertLogs(level=logging.WARNING) as logs:
                    built = self.build(YOUTUBE_MAX_UPLOAD_BYTES=value)
                self.assertIsNone(built)
                self.assertEqual(len(logs.records), 1)
                self.assertIn('YOUTUBE_MAX_UPLOAD_BYTES', logs.output[0])

    def test_invalid_upload_timeout_is_refused(self):
        for value in ('0', '-5', 'nhanh', '10s'):
            with self.subTest(value=value):
                with self.assertLogs(level=logging.WARNING) as logs:
                    built = self.build(YOUTUBE_UPLOAD_TIMEOUT_SECONDS=value)
                self.assertIsNone(built)
                self.assertEqual(len(logs.records), 1)
                self.assertIn('YOUTUBE_UPLOAD_TIMEOUT_SECONDS', logs.output[0])

    def test_upload_size_cap_from_config_fails_the_job_before_the_network(self):
        transport = FakeTransport()
        built = self.build(transport=transport, YOUTUBE_MAX_UPLOAD_BYTES='8')
        built.queue.approve(
            CONTENT_ID, ACCOUNT, self.manifest['package_hash'], run_at=0
        )

        built.queue.publish_due(1.0, built.platform, built.current_hash_of)

        job = built.queue.get(CONTENT_ID, ACCOUNT)
        self.assertEqual(job.state, State.FAILED)
        self.assertIn('lớn hơn giới hạn', job.last_error)
        self.assertEqual(transport.session_calls, [])

    def test_upload_timeout_from_config_is_used(self):
        transport = FakeTransport()
        built = self.build(transport=transport, YOUTUBE_UPLOAD_TIMEOUT_SECONDS='45')
        built.queue.approve(
            CONTENT_ID, ACCOUNT, self.manifest['package_hash'], run_at=0
        )

        built.queue.publish_due(1.0, built.platform, built.current_hash_of)

        self.assertEqual(transport.session_calls[0]['timeout'], 45.0)
        self.assertEqual(transport.upload_calls[0]['timeout'], 45.0)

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

    def test_caption_not_declared_in_manifest_raises(self):
        write_package(self.packages, 'vn-0002')
        manifest = package.read_manifest(self.packages, 'vn-0002')
        declared = dict(manifest)
        declared['files'] = {
            path: digest
            for path, digest in manifest['files'].items()
            if path != 'captions/youtube.txt'
        }
        package.write_manifest(self.packages, 'vn-0002', declared)

        with self.assertRaises(PermanentError) as caught:
            self.loader()('vn-0002')
        self.assertIn('captions/youtube.txt', str(caught.exception))

    def test_caption_containing_the_dedupe_marker_is_rejected(self):
        for caption in (
            'Tiêu đề\n\nMô tả [ops-key: youtube-main::vn-0009]\n',
            'Tiêu đề\n[ops-key:abc]\n',
        ):
            with self.subTest(caption=caption):
                write_package(self.packages, 'vn-0002', caption)
                with self.assertRaises(PermanentError) as caught:
                    self.loader()('vn-0002')
                self.assertIn('ops-key', str(caught.exception))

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


class RefreshingYoutubeTest(YoutubeEnvTest):
    """Lớp bọc: cấu hình hợp lệ, 401 làm mới token, giãn nhịp tra cứu, lỗi token khi tra."""

    KEY = f'{ACCOUNT}::{CONTENT_ID}'

    def wrapper(self, transport, **kwargs):
        return runner_module._RefreshingYoutube(
            runner_module._YoutubeTokens(
                REFRESH_TOKEN, CLIENT_ID, CLIENT_SECRET, transport=transport
            ),
            youtube_load_video(self.packages),
            transport=transport,
            **kwargs,
        )

    def publish_due(self, built):
        built.queue.approve(
            CONTENT_ID, ACCOUNT, self.manifest['package_hash'], run_at=0
        )
        return built.queue.publish_due(1.0, built.platform, built.current_hash_of)

    def test_constructor_rejects_unknown_privacy_status(self):
        with self.assertRaises(ValueError):
            self.wrapper(FakeTransport(), privacy_status='friends')

    def test_constructor_rejects_public_without_allow_public(self):
        with self.assertRaises(ValueError):
            self.wrapper(FakeTransport(), privacy_status='public')

        allowed = self.wrapper(
            FakeTransport(), privacy_status='public', allow_public=True
        )
        self.assertEqual(allowed.privacy_status, 'public')
        self.assertTrue(allowed.allow_public)

    def test_401_during_upload_refreshes_the_token_and_retries_once(self):
        transport = FakeTransport(unauthorized_attempts=1)
        built = self.build(transport=transport)

        self.publish_due(built)

        job = built.queue.get(CONTENT_ID, ACCOUNT)
        self.assertEqual((job.state, job.remote_id), (State.SENT, VIDEO_ID))
        # Token đầu bị 401 -> bỏ cache, làm mới, thử lại đúng một lần.
        self.assertEqual(len(transport.token_calls), 2)
        self.assertEqual(len(transport.session_calls), 2)
        self.assertEqual(len(transport.upload_calls), 1)

    def test_second_401_stays_permanent(self):
        transport = FakeTransport(unauthorized_attempts=2)
        built = self.build(transport=transport)

        self.publish_due(built)

        job = built.queue.get(CONTENT_ID, ACCOUNT)
        self.assertEqual(job.state, State.FAILED)
        self.assertIn('HTTP 401', job.last_error)
        self.assertEqual(len(transport.token_calls), 2)
        self.assertEqual(len(transport.session_calls), 2)
        self.assertEqual(transport.upload_calls, [])

    def test_401_during_lookup_refreshes_the_token_and_retries_once(self):
        transport = FakeTransport(found_key=self.KEY, unauthorized_attempts=1)
        built = self.build(transport=transport)

        self.assertEqual(built.platform.find_by_key(self.KEY), VIDEO_ID)
        self.assertEqual(len(transport.token_calls), 2)
        self.assertEqual(len(transport.search_calls), 2)

    def test_lookup_is_rate_limited_per_key(self):
        transport = FakeTransport()
        clock = Clock()
        built = self.build(transport=transport, clock=clock)

        self.assertIsNone(built.platform.find_by_key(self.KEY))
        self.assertEqual(len(transport.search_calls), 1)

        # Chưa đủ 300 giây: không gọi search.list lần nữa (chỉ 100 lượt/ngày).
        with self.assertRaises(TransientError) as caught:
            built.platform.find_by_key(self.KEY)
        self.assertEqual(len(transport.search_calls), 1)
        self.assertIn(self.KEY, str(caught.exception))

        clock.now = runner_module.YOUTUBE_LOOKUP_MIN_INTERVAL_SECONDS
        self.assertIsNone(built.platform.find_by_key(self.KEY))
        self.assertEqual(len(transport.search_calls), 2)

    def test_lookup_rate_limit_does_not_block_another_key(self):
        transport = FakeTransport()
        built = self.build(transport=transport, clock=Clock())

        built.platform.find_by_key(self.KEY)
        built.platform.find_by_key(f'{ACCOUNT}::vn-0002')

        self.assertEqual(len(transport.search_calls), 2)

    def test_token_refresh_failure_during_lookup_is_transient(self):
        built = self.build(transport=FakeTransport(token_status=400))

        with self.assertRaises(TransientError) as caught:
            built.platform.find_by_key(self.KEY)

        # Chưa biết video có tồn tại hay không: giữ job để lần sau kiểm tra, không `failed`.
        self.assertIn('HTTP 400', str(caught.exception))

    def test_permanent_api_error_during_lookup_stays_permanent(self):
        class ForbiddenSearch(FakeTransport):
            def __call__(self, method, url, headers, body, timeout):
                if urllib.parse.urlsplit(url).path.endswith('/youtube/v3/search'):
                    self.calls.append({'method': method, 'url': url, 'headers': {},
                                       'body': body, 'timeout': timeout})
                    return (
                        403,
                        {},
                        b'{"error": {"errors": [{"reason": "forbidden"}]}}',
                    )
                return super().__call__(method, url, headers, body, timeout)

        built = self.build(transport=ForbiddenSearch())

        with self.assertRaises(PermanentError):
            built.platform.find_by_key(self.KEY)

    def test_401_detection_matches_the_channel_message_format(self):
        channel = YoutubeChannel(
            ACCESS_TOKEN,
            youtube_load_video(self.packages),
            transport=FakeTransport(unauthorized_attempts=1),
        )
        with self.assertRaises(PermanentError) as caught:
            channel.find_by_key(self.KEY)

        self.assertTrue(runner_module._is_http_401(caught.exception))
        self.assertFalse(
            runner_module._is_http_401(PermanentError('không phải lỗi HTTP'))
        )
        self.assertFalse(
            runner_module._is_http_401(
                PermanentError('refresh token: HTTP 401; cần cấp lại quyền')
            )
        )


class BusyHeartbeatTest(unittest.TestCase):
    """Thread giữ heartbeat: touch đều, dừng theo tín hiệu, dừng sau trần busy."""

    def counter(self, **kwargs):
        class Counting(runner_module._BusyHeartbeat):
            def __init__(self, **inner):
                super().__init__('/tmp/khong-dung-heartbeat', **inner)
                self.touches = 0

            def _touch(self) -> None:
                self.touches += 1

        return Counting(**kwargs)

    def test_touches_every_interval_and_stops_at_the_busy_cap(self):
        class FakeClock:
            now = 0.0

            def __call__(self) -> float:
                return self.now

        clock = FakeClock()

        def wait(_event, timeout):
            clock.now += timeout
            return False

        beat = self.counter(
            interval=10.0, max_seconds=30.0, clock=clock, wait=wait
        )
        beat._run(threading.Event())

        # 10s, 20s, 30s: touch ba lần rồi dừng vì chạm trần 30 giây.
        self.assertEqual(beat.touches, 3)

    def test_stop_event_wins_over_the_interval(self):
        event = threading.Event()

        def wait(target, _timeout):
            target.set()
            return True

        beat = self.counter(
            interval=1.0, max_seconds=60.0, clock=lambda: 0.0, wait=wait
        )
        beat._run(event)

        self.assertEqual(beat.touches, 0)

    def test_rejects_non_positive_interval_or_cap(self):
        with self.assertRaises(ValueError):
            runner_module._BusyHeartbeat('/tmp/khong-dung-heartbeat', interval=0)
        with self.assertRaises(ValueError):
            runner_module._BusyHeartbeat('/tmp/khong-dung-heartbeat', max_seconds=0)


class HeartbeatDuringCallsTest(YoutubeEnvTest):
    """Heartbeat phải tươi trong lúc tải video, và thread phải dừng khi lời gọi trả về."""

    def wrapper(self, transport, heartbeat):
        return runner_module._RefreshingYoutube(
            runner_module._YoutubeTokens(
                REFRESH_TOKEN, CLIENT_ID, CLIENT_SECRET, transport=transport
            ),
            youtube_load_video(self.packages),
            transport=transport,
            heartbeat=heartbeat,
            heartbeat_interval_seconds=0.01,
        )

    def test_a_heartbeat_context_wraps_each_call(self):
        events: list[str] = []

        class Recording(runner_module._BusyHeartbeat):
            def __enter__(inner):
                events.append('enter')
                return inner

            def __exit__(inner, *_exc):
                events.append('exit')
                return False

        class RecordingTransport(FakeTransport):
            def __call__(self, method, url, headers, body, timeout):
                if 'oauth2.googleapis.com' not in url:
                    events.append('call')
                return super().__call__(method, url, headers, body, timeout)

        built = self.wrapper(RecordingTransport(), self.root / 'ops-heartbeat')
        with mock.patch.object(runner_module, '_BusyHeartbeat', Recording):
            self.assertIsNone(built.find_by_key(f'{ACCOUNT}::{CONTENT_ID}'))

        self.assertEqual(events, ['enter', 'call', 'exit'])

    def test_a_real_heartbeat_thread_creates_the_file_during_the_call_and_stops(self):
        heartbeat = self.root / 'ops-heartbeat'  # run_loop chưa touch lần nào
        seen: list[bool] = []

        class SlowTransport(FakeTransport):
            def __call__(self, method, url, headers, body, timeout):
                time.sleep(0.12)
                seen.append(heartbeat.exists())
                return super().__call__(method, url, headers, body, timeout)

        built = self.wrapper(SlowTransport(), heartbeat)
        self.assertIsNone(built.find_by_key(f'{ACCOUNT}::{CONTENT_ID}'))

        # Thread đã touch file trong lúc lời gọi chạy, rồi dừng khi lời gọi trả về.
        self.assertTrue(seen)
        self.assertTrue(all(seen))
        after = heartbeat.stat().st_mtime_ns
        time.sleep(0.08)
        self.assertEqual(heartbeat.stat().st_mtime_ns, after)

    def test_heartbeat_thread_stops_when_the_call_raises(self):
        heartbeat = self.root / 'ops-heartbeat'

        class FailingTransport(FakeTransport):
            def __call__(self, method, url, headers, body, timeout):
                time.sleep(0.05)
                raise ConnectionError('mất mạng')

        built = self.wrapper(FailingTransport(), heartbeat)
        with self.assertRaises(TransientError):
            built.find_by_key(f'{ACCOUNT}::{CONTENT_ID}')

        after = heartbeat.stat().st_mtime_ns
        time.sleep(0.06)
        self.assertEqual(heartbeat.stat().st_mtime_ns, after)

    def test_no_heartbeat_path_means_no_thread(self):
        built = self.wrapper(FakeTransport(), None)
        self.assertIsNone(built.find_by_key(f'{ACCOUNT}::{CONTENT_ID}'))


class RecoverInflightTest(YoutubeEnvTest):
    """Job `sending` sau khi tiến trình chết: tra thấy video đã đăng thì không tải lại."""

    def test_sending_job_becomes_sent_without_a_second_upload(self):
        crashing = FakeTransport(
            raise_on_upload=RuntimeError('mất phản hồi sau khi YouTube đã nhận video')
        )
        built = self.build(transport=crashing)
        built.queue.approve(
            CONTENT_ID, ACCOUNT, self.manifest['package_hash'], run_at=0
        )

        with self.assertRaises(RuntimeError):
            built.queue.publish_due(1.0, built.platform, built.current_hash_of)
        self.assertEqual(built.queue.get(CONTENT_ID, ACCOUNT).state, State.SENDING)
        built.queue.close()

        # "Khởi động lại": cùng DB, binding mới, YouTube đã có video mang dấu khóa.
        restarted = OpsQueue(str(self.root / 'youtube.db'))
        self.addCleanup(restarted.close)
        finding = FakeTransport(found_key=f'{ACCOUNT}::{CONTENT_ID}')
        rebuilt = self.build(transport=finding)

        processed = restarted.publish_due(
            2.0, rebuilt.platform, rebuilt.current_hash_of
        )

        job = restarted.get(CONTENT_ID, ACCOUNT)
        self.assertEqual((job.state, job.remote_id), (State.SENT, VIDEO_ID))
        # recover_inflight chạy trước lượt đăng nên không còn job nào cần gửi lại.
        self.assertEqual(processed, [])
        # Không mở phiên tải lên lần hai: chỉ search.list + videos.list.
        self.assertEqual(finding.session_calls, [])
        self.assertEqual(finding.upload_calls, [])
        self.assertTrue(finding.search_calls)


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

    def test_main_passes_the_heartbeat_path_to_the_youtube_binding(self):
        approvals = build_approvals(self.env(), transport=no_network)
        self.assertIsNotNone(approvals)
        self.addCleanup(approvals.close)
        heartbeat = Path(self.tmp.name) / 'heartbeat'

        with mock.patch.object(
            runner_module, 'build_approvals', return_value=approvals
        ), mock.patch.object(
            runner_module, 'build_reports', return_value=None
        ), mock.patch.object(
            runner_module, 'build_dispatcher', return_value=None
        ), mock.patch.object(
            runner_module, 'ensure_shared_store'
        ), mock.patch.object(
            runner_module, 'run_loop'
        ), mock.patch.object(
            runner_module, 'build_youtube_channel', return_value=None
        ) as build_youtube:
            runner_module.main(heartbeat, env=self.env())

        self.assertEqual(build_youtube.call_args.kwargs['heartbeat'], heartbeat)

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


class CancelScheduledTest(YoutubeEnvTest):
    """T075: binding YouTube gắn vào hàng đợi để hủy trước giờ đăng xóa được video."""

    SLOT = 1_800_000_000.0
    NOW = SLOT - 3600

    def published_scheduled(self, transport):
        built = self.build(transport=transport)
        self.assertIsNotNone(built)
        return built

    def test_build_attaches_a_platform_that_can_delete(self):
        built = self.build(transport=FakeTransport())

        self.assertTrue(built.queue.can_publish_scheduled)

    def test_cancel_scheduled_deletes_the_video_on_youtube(self):
        transport = FakeTransport()
        built = self.build(transport=transport)
        built.queue.approve(
            CONTENT_ID, ACCOUNT, self.manifest['package_hash'], run_at=0,
            publish_at=self.SLOT,
        )
        built.queue.publish_due(1.0, built.platform, built.current_hash_of)
        self.assertEqual(built.queue.get(CONTENT_ID, ACCOUNT).state, State.SENT)

        job = built.queue.cancel_scheduled(CONTENT_ID, ACCOUNT, self.NOW)

        self.assertEqual(job.state, State.CANCELLED)
        (call,) = transport.delete_calls
        self.assertIn(f'id={VIDEO_ID}', call['url'])
        self.assertEqual(
            call['headers']['Authorization'], f'Bearer {ACCESS_TOKEN}'
        )
        # Timeout riêng cho xóa (15 giây), không phải timeout tải lên 120 giây.
        self.assertEqual(call['timeout'], 15.0)
        self.assertEqual(
            transport.metadata()['status'].get('publishAt'), '2027-01-15T08:00:00Z'
        )

    def test_cancel_scheduled_refreshes_the_token_once_on_401(self):
        transport = FakeTransport()
        built = self.build(transport=transport)
        built.queue.approve(
            CONTENT_ID, ACCOUNT, self.manifest['package_hash'], run_at=0,
            publish_at=self.SLOT,
        )
        built.queue.publish_due(1.0, built.platform, built.current_hash_of)
        tokens_before = len(transport.token_calls)
        # Token hết hạn ngay trước lời gọi xóa: lần xóa đầu nhận 401.
        transport.unauthorized_attempts = 1

        built.queue.cancel_scheduled(CONTENT_ID, ACCOUNT, self.NOW)

        self.assertGreater(len(transport.token_calls), tokens_before)
        self.assertEqual(len(transport.delete_calls), 2)
        self.assertEqual(
            built.queue.get(CONTENT_ID, ACCOUNT).state, State.CANCELLED
        )


if __name__ == '__main__':
    unittest.main()
