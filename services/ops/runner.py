"""Vòng lặp Ops; cấu hình nền tảng chỉ được thêm khi có nguồn nội dung thật.

T038 gắn nền tảng đầu tiên: Telegram Channel (chỉ chữ). Hàng đợi Telegram dùng **chung**
``OpsQueue`` với phần duyệt (``APPROVAL_TARGET_QUEUES``) để một gói đã duyệt đi trọn tới
``sent`` mà không mở kết nối thứ hai trên cùng DB.

T053 gắn nền tảng thứ hai: YouTube Publisher. ``YoutubeChannel`` giữ access token tĩnh,
nên binding bọc nó trong ``_RefreshingYoutube`` để lấy token từ ``_YoutubeTokens`` (cache
tới gần hạn, làm mới bằng refresh token OAuth dùng chung với Analyst). Video, tiêu đề, mô
tả và nhãn AI đọc từ gói thật theo ``content_id``.
"""
from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import signal
import sqlite3
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Callable, Iterable, Mapping, Protocol

import oauth_refresh
import package
import telegram_topics
import x_intent
from department_narrator import (
    DepartmentNarrator,
    NarratorStore,
    department_narrator_settings_from_env,
    persona_send_from_env,
)
from ops_queue import OpsQueue, PermanentError, Platform, TransientError, parse_queue_map
from approvals import (
    ApprovalService,
    ApprovalSettings,
    ApprovalStore,
    approval_settings_from_env,
    cancel_delegated_jobs_without_service,
    delegated_jobs_left_without_service,
    dispatcher_job_reader,
)
from dispatcher import (
    GitHubCardSource,
    GitHubCardUpdater,
    PackagePipelineStep,
    GITHUB_TOKEN_ENV,
    REPO_ROOT_ENV,
    VIDEO_FACTORY_DIR_ENV,
    Dispatcher,
    DispatcherSettings,
    DispatcherStore,
    TelegramApprovalChannel,
    TextPipelineStep,
    ThreadExecutor,
    VideoFactoryRenderStep,
    dispatcher_settings_from_env,
)
from kanban_intake import build_kanban_intake
from package import ensure_shared_store
from reports import (
    BottleneckSnapshotWriter,
    ReportRunner,
    ReportSettings,
    ReportStateStore,
    bottleneck_section_from_env,
    dev_progress_section_from_env,
    pipeline_section_from_env,
    report_settings_from_env,
)
from telegram_channel import (
    MAX_TEXT_LENGTH as TELEGRAM_MAX_TEXT_LENGTH,
    TelegramChannel, TelegramSender, Transport, utf16_length,
)
from youtube_channel import (
    Transport as YoutubeTransport,
    Video,
    YoutubeChannel,
)

HEARTBEAT = Path('/tmp/ops-heartbeat')
INTERVAL_SECONDS = 10
# Gửi báo cáo không được giữ vòng lặp/heartbeat quá lâu khi mạng chậm.
REPORT_SEND_TIMEOUT_SECONDS = 5.0

TELEGRAM_BOT_TOKEN_ENV = 'TELEGRAM_CHANNEL_BOT_TOKEN'
TELEGRAM_CHAT_ID_ENV = 'TELEGRAM_CHANNEL_CHAT_ID'
TELEGRAM_TARGET_ENV = 'TELEGRAM_CHANNEL_TARGET'
DEFAULT_TELEGRAM_TARGET = 'telegram-channel'
# Tệp caption do content.run_package ghi; đọc thẳng, không import content.captions.
TELEGRAM_CAPTION_RELPATH = 'captions/telegram.txt'
# Telegram Bot API không có tra cứu theo khóa. Không có chỉ mục thật thì phải fail closed:
# không đăng lại mù quáng một job có thể đã được Telegram nhận.
UNVERIFIABLE_LOOKUP_MESSAGE = (
    'khong the xac minh bai da dang chua; kiem tra kenh va dang tay neu can'
)

YOUTUBE_CLIENT_ID_ENV = 'YOUTUBE_CLIENT_ID'
YOUTUBE_CLIENT_SECRET_ENV = 'YOUTUBE_CLIENT_SECRET'
YOUTUBE_REFRESH_TOKEN_ENV = 'YOUTUBE_REFRESH_TOKEN'
YOUTUBE_TARGET_ENV = 'YOUTUBE_TARGET'
YOUTUBE_PRIVACY_STATUS_ENV = 'YOUTUBE_PRIVACY_STATUS'
YOUTUBE_ALLOW_PUBLIC_ENV = 'YOUTUBE_ALLOW_PUBLIC'
YOUTUBE_MAX_UPLOAD_BYTES_ENV = 'YOUTUBE_MAX_UPLOAD_BYTES'
YOUTUBE_UPLOAD_TIMEOUT_SECONDS_ENV = 'YOUTUBE_UPLOAD_TIMEOUT_SECONDS'
DEFAULT_YOUTUBE_TARGET = 'youtube-main'
# POC T004 (Q5) chưa có kết luận: public phải được bật rõ ràng, mặc định chỉ private.
DEFAULT_YOUTUBE_PRIVACY_STATUS = 'private'
ALLOWED_YOUTUBE_PRIVACY_STATUS = ('private', 'unlisted', 'public')
# Hai tệp của gói mà Publisher YouTube cần (content.run_package ghi caption).
YOUTUBE_CAPTION_RELPATH = 'captions/youtube.txt'
YOUTUBE_VIDEO_RELPATH = 'video.mp4'
# Dấu khóa chống trùng của YoutubeChannel; caption đã chứa dấu này sẽ làm find_by_key của
# job khác khớp nhầm.
YOUTUBE_KEY_MARKER_PREFIX = '[ops-key:'
# Access token Google sống ~1 giờ; làm mới sớm 5 phút để một lần tải video dài không dùng
# phải token vừa hết hạn giữa phiên upload.
YOUTUBE_TOKEN_EXPIRY_MARGIN_SECONDS = 300.0
# Ops chạy mem_limit 512m và YoutubeChannel đọc cả file vào RAM; 128 MiB là trần an toàn
# cho một lần đọc (dưới mặc định 256 MiB của client).
YOUTUBE_DEFAULT_MAX_UPLOAD_BYTES = 128 * 1024 * 1024
YOUTUBE_DEFAULT_UPLOAD_TIMEOUT_SECONDS = 120.0
# Xóa video đã hẹn là lời gọi ngắn; đường hủy không được giữ khóa/luồng 120 giây.
YOUTUBE_DELETE_TIMEOUT_SECONDS = 15.0
# search.list chỉ có 100 lượt/ngày mà recover_inflight hỏi lại mỗi 10 giây: giãn nhịp tra
# cứu trên cùng một khóa để một job kẹt không đốt hết hạn mức.
YOUTUBE_LOOKUP_MIN_INTERVAL_SECONDS = 300.0
# Healthcheck của compose đòi heartbeat trẻ hơn 45 giây: giữ nhịp trong lúc tải video.
YOUTUBE_HEARTBEAT_INTERVAL_SECONDS = 10.0
# Sau trần này thì thôi touch để một lời gọi treo thật vẫn làm container unhealthy.
YOUTUBE_HEARTBEAT_MAX_SECONDS = 900.0
_TRUTHY = frozenset({'1', 'true', 'yes', 'on'})


class StopCondition(Protocol):
    def is_set(self) -> bool: ...
    def wait(self, timeout: float) -> object: ...


class SignalStop:
    """Signal handler chỉ đổi cờ; không lấy khóa có thể gây deadlock."""
    def __init__(self) -> None:
        self.stopped = False

    def is_set(self) -> bool:
        return self.stopped

    def wait(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while not self.stopped:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(remaining, 0.1))

    def request_stop(self, _signum: int, _frame: object) -> None:
        self.stopped = True


def run_loop(
    bindings: Iterable[tuple[OpsQueue, Platform, Callable[[str], str | None]]],
    stop: StopCondition,
    heartbeat: Path = HEARTBEAT,
    interval: float = INTERVAL_SECONDS,
    clock: Callable[[], float] = time.time,
    report_tick: Callable[[float], object] | None = None,
    approval_tick: Callable[[float], object] | None = None,
    dispatcher_tick: Callable[[float], object] | None = None,
    kanban_intake_tick: Callable[[float], object] | None = None,
    bottleneck_tick: Callable[[float], object] | None = None,
) -> None:
    """Mỗi hàng đợi chỉ gắn một nền tảng: publish_due chưa lọc theo tài khoản.

    ``report_tick``, ``approval_tick``, ``dispatcher_tick``, ``kanban_intake_tick`` và
    ``bottleneck_tick`` (nếu có) chạy sau mỗi lượt đăng, cùng một mốc ``clock``. Lỗi
    từng phần không dừng vòng lặp đăng bài; Dispatcher tự chặn nhịp 60–120 giây và chạy
    bước trong thread nền. ``bottleneck_tick`` tự giới hạn 15 phút/lần ghi.
    """
    bindings = tuple(bindings)
    while not stop.is_set():
        heartbeat.touch()
        now = clock()
        for queue, platform, current_hash_of in bindings:
            if stop.is_set():
                break
            try:
                queue.publish_due(now, platform, current_hash_of)
            except Exception:
                # Ngoại lệ từ client có thể chứa token hoặc nội dung: không ghi chi tiết.
                logging.error('Lượt xử lý nền tảng thất bại; sẽ thử lại')
        if report_tick is not None and not stop.is_set():
            try:
                report_tick(now)
            except Exception:
                # Không ghi chi tiết: cấu hình/DB có thể chứa đường dẫn nội bộ.
                logging.error('Lượt báo cáo định kỳ thất bại; sẽ thử lại')
        if approval_tick is not None and not stop.is_set():
            try:
                approval_tick(now)
            except Exception:
                # Không ghi chi tiết: cấu hình/DB có thể chứa đường dẫn nội bộ.
                logging.error('Lượt duyệt Telegram thất bại; sẽ thử lại')
        if kanban_intake_tick is not None and not stop.is_set():
            try:
                kanban_intake_tick(now)
            except Exception:
                # Không ghi chi tiết: tệp yêu cầu có thể chứa nội dung thẻ.
                logging.error('Lượt nhận yêu cầu Kanban thất bại; sẽ thử lại')
        if dispatcher_tick is not None and not stop.is_set():
            try:
                dispatcher_tick(now)
            except Exception:
                # Không ghi chi tiết: thông điệp mạng có thể chứa URL nội bộ.
                logging.error('Lượt Dispatcher thất bại; sẽ thử lại')
        if bottleneck_tick is not None and not stop.is_set():
            try:
                bottleneck_tick(now)
            except Exception:
                # Không ghi chi tiết: DB có thể chứa đường dẫn nội bộ.
                logging.error('Lượt ghi nút thắt Kanban thất bại; sẽ thử lại')
        stop.wait(interval)


@dataclass
class _Reports:
    """Báo cáo định kỳ đã dựng: một hàm tick và hàm đóng tài nguyên."""

    settings: ReportSettings
    runner: ReportRunner
    queues: dict[str, OpsQueue]

    def tick(self, now: float) -> object:
        return self.runner.tick(now)

    def close(self) -> None:
        self.runner.close()
        for queue in self.queues.values():
            queue.close()


def build_reports(
    env: Mapping[str, str],
    *,
    transport: Transport | None = None,
    clock: Callable[[], float] = time.time,
) -> _Reports | None:
    """Dựng báo cáo định kỳ từ biến môi trường; ``None`` khi tắt hoặc thiếu key.

    Chỉ đọc tên biến, không in giá trị. Báo cáo tắt khi không đặt giờ nào, hoặc khi
    thiếu ``TELEGRAM_CHANNEL_BOT_TOKEN``. Cấu hình sai hoặc mở DB lỗi được ghi log
    (không có bí mật) và trả ``None`` để vòng lặp vẫn chạy.
    """
    try:
        settings = report_settings_from_env(env)
    except ValueError as exc:
        logging.error('Cấu hình báo cáo định kỳ không hợp lệ: %s', exc)
        return None
    if settings is None:
        logging.info(
            'Báo cáo định kỳ tắt: thiếu REPORT_MORNING_TIME/REPORT_WEEKLY_DAY/REPORT_WEEKLY_TIME'
        )
        return None

    token = env.get('TELEGRAM_CHANNEL_BOT_TOKEN', '')
    if not isinstance(token, str) or not token.strip():
        logging.warning('Báo cáo định kỳ tắt: thiếu TELEGRAM_CHANNEL_BOT_TOKEN')
        return None

    state: ReportStateStore | None = None
    queues: dict[str, OpsQueue] = {}
    try:
        sender = TelegramSender(
            token.strip(),
            settings.chat_id,
            message_thread_id=settings.message_thread_id,
            timeout_seconds=REPORT_SEND_TIMEOUT_SECONDS,
            transport=transport,
        )
        state = ReportStateStore(settings.state_db)
        for name, path in settings.queues.items():
            queues[name] = OpsQueue(path)
        report_runner = ReportRunner(
            settings,
            state,
            send=sender.send,
            source=lambda: {name: queue.list_jobs() for name, queue in queues.items()},
            clock=clock,
            pipeline_source=lambda now: pipeline_section_from_env(env, now),
            dev_progress_source=lambda: dev_progress_section_from_env(env),
            bottleneck_source=lambda now: bottleneck_section_from_env(env, now),
        )
    except (OSError, sqlite3.Error):
        if state is not None:
            state.close()
        for queue in queues.values():
            queue.close()
        logging.error(
            'Báo cáo định kỳ tắt: không mở được REPORT_STATE_DB hoặc OPS_REPORT_QUEUES'
        )
        return None

    return _Reports(settings=settings, runner=report_runner, queues=queues)


def build_bottleneck_writer(
    env: Mapping[str, str],
) -> BottleneckSnapshotWriter | None:
    """Dựng bộ ghi nút thắt cho Kanban; cấu hình sai chỉ ghi log và tắt phần này."""
    try:
        return BottleneckSnapshotWriter(env)
    except (TypeError, ValueError):
        logging.error(
            'Tắt phần ghi nút thắt Kanban: cấu hình KANBAN_BOTTLENECK_FILE không hợp lệ'
        )
        return None


@dataclass
class _Approvals:
    """Phần duyệt Telegram đã dựng: một hàm tick và hàm đóng tài nguyên."""

    service: ApprovalService
    queues: tuple[OpsQueue, ...]
    # Tài khoản đích -> hàng đợi của nền tảng tương ứng; binding đăng bài dùng lại đúng
    # đối tượng này thay vì mở kết nối thứ hai trên cùng DB.
    account_queues: Mapping[str, OpsQueue]

    def start(self) -> None:
        """Chạy vòng nhận callback riêng, không phụ thuộc nhịp vòng lặp đăng."""
        self.service.start_polling()

    def tick(self, now: float) -> object:
        return self.service.tick(now)

    def close(self) -> None:
        # Dừng thread callback trước khi đóng store/queue để không đóng dưới chân nó.
        self.service.close()
        for queue in self.queues:
            queue.close()


def _single_topic_thread_root(
    env: Mapping[str, str],
    settings: ApprovalSettings,
) -> Callable[[str], str | None] | None:
    """Hàm tra tin gốc của video khi topic phòng ban **trùng đúng** topic duyệt (T055).

    Chỉ có ở chế độ một topic **và** khi người kể chuyện đang bật với cùng chat/thread:
    tin duyệt trả lời tin gốc của chuỗi video thay vì đứng rời. Trả ``None`` khi chưa
    bật một topic, khi người kể chuyện tắt/hỏng, hoặc khi chat/topic khác — trả lời vào
    tin của topic khác sẽ bị Telegram từ chối hoặc nối nhầm chuỗi. Đọc ``narrator_roots``
    ở chế độ chỉ đọc; thiếu DB thì mỗi lần tra trả ``None``.
    """
    try:
        single = telegram_topics.single_topic_from_env(env)
        narrator = department_narrator_settings_from_env(env)
    except (TypeError, ValueError):
        return None
    if single is None or narrator is None:
        return None
    if single.thread_id != settings.message_thread_id:
        return None
    if (narrator.chat_id, narrator.thread_id) != (
        settings.chat_id,
        settings.message_thread_id,
    ):
        return None
    return lambda content_id: telegram_topics.narrator_root_message(
        narrator.state_db,
        content_id,
        chat_id=settings.chat_id,
        thread_id=settings.message_thread_id,
    )


def build_approvals(
    env: Mapping[str, str],
    *,
    transport: Transport | None = None,
    clock: Callable[[], float] = time.time,
    packages_root: str | None = None,
) -> _Approvals | None:
    """Dựng phần duyệt Telegram từ biến môi trường; ``None`` khi tắt/thiếu cấu hình.

    Chỉ đọc tên biến, không in giá trị. Tắt khi ``APPROVAL_ENABLED`` chưa bật, thiếu
    ``TELEGRAM_CHANNEL_BOT_TOKEN`` hoặc cấu hình sai (fail closed); lỗi mở SQLite cũng
    chỉ tắt phần duyệt và ghi một dòng log, vòng lặp Ops vẫn chạy. Mỗi tài khoản đích có
    hàng đợi riêng theo ``APPROVAL_TARGET_QUEUES`` (nhiều tài khoản cùng nền tảng có thể
    dùng chung một DB, chỉ mở một kết nối).
    """
    try:
        settings = approval_settings_from_env(env)
    except ValueError as exc:
        logging.error('Cấu hình duyệt Telegram không hợp lệ: %s', exc)
        cancel_delegated_jobs_without_service(env, clock=clock)
        return None
    if settings is None:
        cancel_delegated_jobs_without_service(env, clock=clock)
        pending = delegated_jobs_left_without_service(env)
        if pending:
            logging.warning(
                'APPROVAL_ENABLED đang tắt nhưng còn %d job tự duyệt chờ đăng'
                ' (%s); không có dịch vụ duyệt nào chạy nên không thể quét/hủy.'
                ' Bật lại APPROVAL_ENABLED hoặc hủy các job này.',
                len(pending),
                ', '.join(pending),
            )
        else:
            logging.info('Duyệt Telegram tắt: APPROVAL_ENABLED chưa bật')
        return None

    token = env.get('TELEGRAM_CHANNEL_BOT_TOKEN', '')
    if not isinstance(token, str) or not token.strip():
        logging.warning('Duyệt Telegram tắt: thiếu TELEGRAM_CHANNEL_BOT_TOKEN')
        cancel_delegated_jobs_without_service(env, clock=clock)
        return None

    configured_root = packages_root if packages_root is not None else env.get('PACKAGES_ROOT')
    root = str(configured_root) if configured_root else None

    by_path: dict[str, OpsQueue] = {}
    account_queues: dict[str, OpsQueue] = {}
    store: ApprovalStore | None = None
    try:
        store = ApprovalStore(settings.state_db)
        for account, path in settings.target_queues.items():
            queue = by_path.get(path)
            if queue is None:
                queue = OpsQueue(path)
                by_path[path] = queue
            account_queues[account] = queue
    except (OSError, sqlite3.Error):
        if store is not None:
            store.close()
        for queue in by_path.values():
            queue.close()
        logging.error(
            'Duyệt Telegram tắt: không mở được APPROVAL_STATE_DB hoặc'
            ' APPROVAL_TARGET_QUEUES'
        )
        return None

    # Kiểm tra binding trước khi dịch vụ duyệt quét và khôi phục job.
    x_binding = build_x_intent(
        env, approvals=SimpleNamespace(account_queues=account_queues),
        transport=transport, packages_root=root, log_disabled=False,
    )
    if x_binding is None:
        settings = replace(settings, x_intent_target="")

    try:
        service = ApprovalService(
            settings,
            store,
            account_queues,
            bot_token=token.strip(),
            transport=transport,
            packages_root=root,
            clock=clock,
            resend_dir=(env.get('APPROVAL_RESEND_DIR') or '').strip() or None,
            job_state_reader=dispatcher_job_reader(
                (env.get('DISPATCHER_STATE_DB') or '').strip() or None
            ),
            telegram_username=(env.get('TELEGRAM_CHANNEL_CHAT_ID') or '').strip()
            or None,
            thread_root=_single_topic_thread_root(env, settings),
        )
    except (OSError, sqlite3.Error):
        # Quét khởi động lỗi DB không được làm Ops chết; tắt phần duyệt và để
        # vòng lặp chính tiếp tục chạy (các job còn lại không tự đăng qua đây).
        store.close()
        for queue in by_path.values():
            queue.close()
        logging.error(
            'Duyệt Telegram tắt: không dựng được dịch vụ duyệt do lỗi DB'
        )
        cancel_delegated_jobs_without_service(env, clock=clock)
        return None
    return _Approvals(
        service=service, queues=tuple(by_path.values()), account_queues=account_queues
    )


def telegram_load_text(
    root: str | os.PathLike[str] | None = None,
) -> Callable[[str], str]:
    return _caption_loader(root, "telegram")


def _caption_loader(
    root: str | os.PathLike[str] | None, platform: str,
) -> Callable[[str], str]:
    """Trả hàm đọc ``captions/telegram.txt`` của một gói trong kho ``root``.

    Đọc thẳng tệp mà ``content.run_package`` ghi (UTF-8, cùng đường dẫn tương đối)
    thay vì import mô-đun caption: vòng lặp chỉ cần file, không thêm phụ thuộc.
    Mọi lỗi gói — sai ``content_id``, thiếu/thư mục symlink/thoát kho, không phải
    UTF-8, rỗng — đều ném ``PermanentError``: ``publish_due`` đánh job ``failed`` và
    **không** gọi nền tảng, thay vì treo job ở ``sending`` hay đăng tin rỗng. Thông
    điệp lỗi chỉ có ``content_id``/đường dẫn tương đối, không chứa nội dung hay bí mật.
    """
    base = package.packages_root(root)
    relpath = f'captions/{platform}.txt'
    label = 'Telegram' if platform == 'telegram' else 'X'

    def load(content_id: str) -> str:
        try:
            package.validate_content_id(content_id)
        except package.PackageError as exc:
            raise PermanentError(str(exc)) from exc

        directory = base / content_id
        caption_dir = directory / 'captions'
        caption = caption_dir / f'{platform}.txt'
        try:
            root_resolved = base.resolve()
            resolved = caption.resolve(strict=True)
        except FileNotFoundError as exc:
            raise PermanentError(
                f'thiếu caption {label} của gói {content_id}: {relpath}'
            ) from exc
        except OSError as exc:
            raise PermanentError(
                f'không đọc được caption {label} của gói {content_id}:'
                f' {relpath}'
            ) from exc

        if (
            directory.is_symlink()
            or caption_dir.is_symlink()
            or caption.is_symlink()
            or root_resolved not in resolved.parents
        ):
            raise PermanentError(
                f'caption {label} của gói {content_id} thoát khỏi kho gói:'
                f' {relpath}'
            )
        try:
            text = caption.read_text(encoding='utf-8')
        except FileNotFoundError as exc:
            raise PermanentError(
                f'thiếu caption {label} của gói {content_id}: {relpath}'
            ) from exc
        except UnicodeDecodeError as exc:
            raise PermanentError(
                f'caption {label} của gói {content_id} không phải UTF-8:'
                f' {relpath}'
            ) from exc
        except OSError as exc:
            raise PermanentError(
                f'không đọc được caption {label} của gói {content_id}:'
                f' {relpath}'
            ) from exc
        if not text.strip():
            raise PermanentError(
                f'caption {label} của gói {content_id} rỗng; không đăng'
            )
        return text

    return load


@dataclass
class _Telegram:
    """Binding Telegram Channel đã dựng; hàng đợi thuộc sở hữu của ``_Approvals``."""

    account: str
    queue: OpsQueue
    platform: TelegramChannel
    current_hash_of: Callable[[str], str | None]

    @property
    def binding(self) -> tuple[OpsQueue, Platform, Callable[[str], str | None]]:
        return (self.queue, self.platform, self.current_hash_of)


def _unverifiable_lookup(_key: str) -> str | None:
    """Lookup mặc định khi chưa có chỉ mục thật: fail closed, không đăng lại.

    ``OpsQueue.recover_inflight`` gọi ``find_by_key`` cho job còn ``sending`` và biến
    ``PermanentError`` thành ``failed`` (không xếp lại ``queued``). Nhờ vậy tiến trình
    chết giữa lúc gửi không đăng lặp; người vận hành kiểm tra kênh và đăng tay nếu cần.
    Hàm cũng được ``publish_due`` dùng trước khi thử lại job đã lỗi tạm thời, nên không
    có chỉ mục thật thì lần thử lại cũng dừng hẳn thay vì có thể đăng trùng.
    """
    raise PermanentError(UNVERIFIABLE_LOOKUP_MESSAGE)


def build_telegram_channel(
    env: Mapping[str, str],
    *,
    approvals: _Approvals | None = None,
    transport: Transport | None = None,
    lookup: Callable[[str], str | None] | None = None,
    packages_root: str | None = None,
) -> _Telegram | None:
    """Dựng binding Telegram Channel từ biến môi trường; ``None`` khi thiếu cấu hình.

    Chỉ đọc **tên** biến, không in giá trị. Cần ``TELEGRAM_CHANNEL_BOT_TOKEN`` (bí mật,
    trong ``ops.env``), ``TELEGRAM_CHANNEL_CHAT_ID`` (chat/kênh đích, không bí mật) và
    phần duyệt T021 đã dựng (``APPROVAL_ENABLED`` + ``APPROVAL_TARGET_QUEUES``) để dùng
    **chung** một ``OpsQueue`` với các job đã duyệt. ``TELEGRAM_CHANNEL_TARGET`` chọn
    tên tài khoản đích (mặc định ``telegram-channel``) trong ``APPROVAL_TARGET_QUEUES``.

    Thiếu token/chat id thì ghi **một dòng log** nêu tên biến thiếu rồi trả ``None``;
    hàng đợi, báo cáo, duyệt Telegram và Dispatcher vẫn chạy. ``lookup`` chỉ dùng khi
    nơi gọi có chỉ mục ``khóa -> message_id`` thật; bỏ trống thì binding gắn lookup
    **fail closed** (``PermanentError``) để job còn ``sending`` sau khi chết giữa lúc gửi
    thành ``failed``, không tự đăng lại. ``current_hash_of`` luôn tính ``package_hash``
    từ file thật trong ``PACKAGES_ROOT``.
    """
    def configured(name: str) -> str:
        value = env.get(name)
        return value if isinstance(value, str) else ''

    values = {
        name: configured(name)
        for name in (TELEGRAM_BOT_TOKEN_ENV, TELEGRAM_CHAT_ID_ENV)
    }
    missing = [name for name, value in values.items() if not value.strip()]
    if missing:
        logging.warning('Đăng Telegram tắt: thiếu %s', ', '.join(missing))
        return None

    if approvals is None:
        logging.warning(
            'Đăng Telegram tắt: cần APPROVAL_ENABLED và APPROVAL_TARGET_QUEUES'
        )
        return None

    target = (env.get(TELEGRAM_TARGET_ENV) or '').strip() or DEFAULT_TELEGRAM_TARGET
    queue = approvals.account_queues.get(target)
    if queue is None:
        logging.warning(
            'Đăng Telegram tắt: không có hàng đợi cho tài khoản %s trong'
            ' APPROVAL_TARGET_QUEUES',
            target,
        )
        return None

    x_target = (env.get('X_INTENT_TARGET') or '').strip() or 'x'
    if x_target != target and x_target in approvals.account_queues:
        try:
            queue_paths = parse_queue_map(
                'APPROVAL_TARGET_QUEUES', env.get('APPROVAL_TARGET_QUEUES') or ''
            )
            shared_x_db = (
                approvals.account_queues[x_target] is queue
                or Path(queue_paths[x_target]).resolve() == Path(queue_paths[target]).resolve()
            )
        except (KeyError, TypeError, ValueError, OSError):
            shared_x_db = True
        if shared_x_db:
            logging.warning(
                'Đăng Telegram tắt: DB dùng chung với X trong APPROVAL_TARGET_QUEUES'
            )
            return None

    configured_root = (
        packages_root
        if packages_root is not None
        else env.get(package.PACKAGES_ROOT_ENV)
    )
    root = str(configured_root) if configured_root else None
    platform = TelegramChannel(
        values[TELEGRAM_BOT_TOKEN_ENV].strip(),
        values[TELEGRAM_CHAT_ID_ENV].strip(),
        telegram_load_text(root),
        transport=transport,
        # Không có chỉ mục thật thì fail closed thay vì đăng lại sau khi chết giữa lúc gửi.
        lookup=lookup if lookup is not None else _unverifiable_lookup,
    )
    return _Telegram(
        account=target,
        queue=queue,
        platform=platform,
        current_hash_of=lambda content_id: package.current_hash_of(content_id, root),
    )


class _XIntent:
    """Gửi link X cho người duyệt qua Telegram sau khi job đến hạn."""

    def __init__(self, sender: TelegramSender, root: str | None) -> None:
        self._sender = sender
        self._root = root
        self._load_text = _caption_loader(root, 'x')

    def find_by_key(self, key: str) -> str | None:
        return _unverifiable_lookup(key)

    def publish(self, key: str, payload: Mapping[str, str]) -> str:
        content_id = payload.get('content_id', '')
        try:
            manifest = package.read_manifest(self._root, content_id)
        except package.PackageError as exc:
            raise PermanentError(f'manifest của gói {content_id} không dùng được') from exc
        if 'captions/x.txt' not in manifest['files']:
            raise PermanentError(f'manifest của gói {content_id} không khai captions/x.txt')
        text = self._load_text(content_id)
        try:
            link = x_intent.build_intent_url(text)
        except x_intent.IntentError as exc:
            raise PermanentError(f'Không dựng được link X cho gói {content_id}: {exc}') from exc
        extensions = {'.mp4', '.mov', '.webm', '.jpg', '.jpeg', '.png', '.gif', '.webp'}
        media = sorted(path for path in manifest['files'] if PurePosixPath(path).suffix.lower() in extensions)
        message = (f'X: {content_id}\n{link}\n\n{text}\n\n'
                   f'Media: {", ".join(media) if media else "không có"}\n'
                   f'{x_intent.MEDIA_NOTE}\nNhắc: bài không đặt link.')
        length = utf16_length(message)
        if length > TELEGRAM_MAX_TEXT_LENGTH:
            raise PermanentError(
                f'Tin X của gói {content_id} dài {length} đơn vị UTF-16,'
                f' vượt giới hạn Telegram {TELEGRAM_MAX_TEXT_LENGTH}'
            )
        return self._sender.send(message)


def build_x_intent(
    env: Mapping[str, str], *, approvals: _Approvals | None = None,
    transport: Transport | None = None, packages_root: str | None = None,
    log_disabled: bool = True,
) -> _Telegram | None:
    def warn(message: str, *args: object) -> None:
        if log_disabled:
            logging.warning(message, *args)

    target = (env.get('X_INTENT_TARGET') or '').strip() or 'x'
    other_targets = {
        (env.get(TELEGRAM_TARGET_ENV) or '').strip() or DEFAULT_TELEGRAM_TARGET,
        (env.get(YOUTUBE_TARGET_ENV) or '').strip() or DEFAULT_YOUTUBE_TARGET,
    }
    if target in other_targets:
        warn('X Web Intent tắt: X_INTENT_TARGET trùng tài khoản Telegram/YouTube')
        return None
    token = (env.get('TELEGRAM_CHANNEL_BOT_TOKEN') or '').strip()
    chat = (env.get('APPROVAL_TELEGRAM_CHAT_ID') or '').strip()
    thread_raw = (env.get('APPROVAL_TELEGRAM_THREAD_ID') or '').strip()
    if approvals is None or target not in approvals.account_queues:
        warn(
            'X Web Intent tắt: cần APPROVAL_ENABLED và hàng đợi X trong'
            ' APPROVAL_TARGET_QUEUES'
        )
        return None
    # T055: topic chung thay chat/thread riêng của phần duyệt khi đã bật. Cấu hình một
    # topic sai thì tắt X-intent (fail closed) — không bao giờ gửi vào topic cũ.
    try:
        single = telegram_topics.single_topic_from_env(env)
    except (TypeError, ValueError):
        warn(
            'X Web Intent tắt: cấu hình TELEGRAM_SINGLE_TOPIC_THREAD_ID/'
            'TELEGRAM_SINGLE_TOPIC_CHAT_ID không hợp lệ'
        )
        return None
    if single is not None:
        chat = single.chat_id or chat
        thread_raw = str(single.thread_id)
    missing = [name for name, value in (
        ('TELEGRAM_CHANNEL_BOT_TOKEN', token),
        ('APPROVAL_TELEGRAM_CHAT_ID', chat),
    ) if not value]
    if missing:
        warn('X Web Intent tắt: thiếu %s', ', '.join(missing))
        return None
    try:
        thread = int(thread_raw) if thread_raw else None
        sender = TelegramSender(token, chat, message_thread_id=thread, transport=transport)
        queues = parse_queue_map('APPROVAL_TARGET_QUEUES', env.get('APPROVAL_TARGET_QUEUES') or '')
        target_path = Path(queues[target]).resolve()
        if any(name != target and Path(path).resolve() == target_path for name, path in queues.items()):
            raise ValueError('APPROVAL_TARGET_QUEUES')
    except (ValueError, TypeError, KeyError, OSError):
        warn('X Web Intent tắt: cấu hình APPROVAL_TELEGRAM_THREAD_ID hoặc APPROVAL_TARGET_QUEUES không hợp lệ')
        return None
    root = packages_root if packages_root is not None else env.get(package.PACKAGES_ROOT_ENV)
    platform = _XIntent(sender, root or None)
    return _Telegram(target, approvals.account_queues[target], platform,
                     lambda content_id: package.current_hash_of(content_id, root or None))


def _youtube_package_file(base: Path, content_id: str, relpath: str) -> Path:
    """Đường dẫn một tệp trong gói sau khi chặn symlink và thoát kho gói.

    Thông điệp lỗi chỉ có ``content_id`` và ``relpath`` (không có đường dẫn kho trên
    đĩa). File phải tồn tại, là file thường, không đi qua symlink và không thoát khỏi
    ``PACKAGES_ROOT`` — cùng mức chặt như ``telegram_load_text``.
    """
    directory = base / content_id
    path = directory / relpath
    try:
        root_resolved = base.resolve()
        resolved = path.resolve(strict=True)
    except FileNotFoundError as exc:
        raise PermanentError(f'thiếu {relpath} của gói {content_id}') from exc
    except OSError as exc:
        raise PermanentError(f'không đọc được {relpath} của gói {content_id}') from exc

    if directory.is_symlink() or root_resolved not in resolved.parents:
        raise PermanentError(f'{relpath} của gói {content_id} thoát khỏi kho gói')
    if any((directory / part).is_symlink() for part in PurePosixPath(relpath).parts):
        raise PermanentError(f'{relpath} của gói {content_id} thoát khỏi kho gói')
    if not resolved.is_file():
        raise PermanentError(f'{relpath} của gói {content_id} không phải file thường')
    return path


def _youtube_package_text(base: Path, content_id: str, relpath: str) -> str:
    """Đọc một tệp văn bản của gói: UTF-8, không rỗng; lỗi đều là ``PermanentError``."""
    path = _youtube_package_file(base, content_id, relpath)
    try:
        text = path.read_text(encoding='utf-8')
    except FileNotFoundError as exc:
        raise PermanentError(f'thiếu {relpath} của gói {content_id}') from exc
    except UnicodeDecodeError as exc:
        raise PermanentError(f'{relpath} của gói {content_id} không phải UTF-8') from exc
    except OSError as exc:
        raise PermanentError(f'không đọc được {relpath} của gói {content_id}') from exc
    if not text.strip():
        raise PermanentError(f'{relpath} của gói {content_id} rỗng; không đăng')
    return text


def _split_youtube_caption(content_id: str, text: str) -> tuple[str, str]:
    """Dòng đầu của caption là tiêu đề, phần còn lại (đã cắt khoảng trắng) là mô tả."""
    title, _, rest = text.partition('\n')
    title = title.strip()
    if not title:
        raise PermanentError(
            f'caption YouTube của gói {content_id} thiếu tiêu đề ở dòng đầu'
        )
    return title, rest.strip()


def youtube_load_video(
    root: str | os.PathLike[str] | None = None,
) -> Callable[[str], Video]:
    """Trả hàm đọc ``video.mp4`` + ``captions/youtube.txt`` của một gói trong kho ``root``.

    Đọc thẳng đúng hai tệp mà ``content.run_package`` ghi (không import
    ``content.captions``): dòng đầu caption là **tiêu đề**, phần còn lại là **mô tả**.
    Nhãn AI lấy từ ``manifest.ai_disclosure`` (``synthetic_voice`` **hoặc**
    ``synthetic_images``) nên hai video trong cùng một client có payload khác nhau.

    Mọi lỗi gói — sai ``content_id``, manifest sai/thiếu, ``video.mp4`` hoặc
    ``captions/youtube.txt`` không được khai trong ``files`` hay không có trên đĩa, caption
    thiếu/rỗng/hỏng UTF-8, caption đã chứa dấu khóa ``[ops-key:``, symlink hoặc thoát kho —
    đều ném ``PermanentError``: ``publish_due`` đánh job ``failed`` và **không** gọi
    YouTube. Thông điệp chỉ có ``content_id``/``relpath``.

    Caption phải nằm trong ``manifest.files`` vì tiêu đề/mô tả trở thành nội dung công
    khai: file xuất hiện *sau* khi duyệt mà không có trong hash sẽ không được đăng.
    """
    base = package.packages_root(root)

    def load(content_id: str) -> Video:
        try:
            package.validate_content_id(content_id)
        except package.PackageError as exc:
            raise PermanentError(str(exc)) from exc
        try:
            manifest = package.read_manifest(base, content_id)
        except package.PackageError as exc:
            # Không chép thông điệp gốc: nó có thể chứa đường dẫn kho trên đĩa.
            raise PermanentError(
                f'manifest của gói {content_id} không dùng được'
                f' ({type(exc).__name__})'
            ) from exc

        files = manifest['files']
        for relpath in (YOUTUBE_VIDEO_RELPATH, YOUTUBE_CAPTION_RELPATH):
            if relpath not in files:
                raise PermanentError(
                    f'manifest của gói {content_id} không khai {relpath}'
                )
        video_path = _youtube_package_file(base, content_id, YOUTUBE_VIDEO_RELPATH)
        caption = _youtube_package_text(base, content_id, YOUTUBE_CAPTION_RELPATH)
        if YOUTUBE_KEY_MARKER_PREFIX in caption:
            # Dấu khóa trong caption làm find_by_key của job khác khớp nhầm video này.
            raise PermanentError(
                f'caption YouTube của gói {content_id} chứa dấu khóa'
                f' {YOUTUBE_KEY_MARKER_PREFIX}…; không đăng'
            )
        title, description = _split_youtube_caption(content_id, caption)

        disclosure = manifest.get('ai_disclosure')
        disclosure = disclosure if isinstance(disclosure, Mapping) else {}
        return Video(
            file_path=str(video_path),
            title=title,
            description=description,
            contains_synthetic_media=bool(disclosure.get('synthetic_voice'))
            or bool(disclosure.get('synthetic_images')),
        )

    return load


class _YoutubeTokens:
    """Access token OAuth có cache cho Publisher (refresh token đổi lấy token ngắn hạn).

    Google chỉ cấp access token sống ~1 giờ, còn ``YoutubeChannel`` giữ token tĩnh, nên
    binding xin token qua lớp này cho mỗi lượt đăng. Token được cache tới
    ``expires_in - YOUTUBE_TOKEN_EXPIRY_MARGIN_SECONDS`` giây; phản hồi không có
    ``expires_in`` thì lần gọi sau làm mới luôn (không cache mù).

    Lỗi làm mới được đổi sang lỗi của hàng đợi: mạng/408/429/5xx là ``TransientError``
    (job thử lại theo backoff), 400/401 ``invalid_grant`` và phản hồi sai là
    ``PermanentError`` (job dừng, người vận hành cấp lại quyền). Token, client secret và
    refresh token không vào ``repr``/``str``/log/thông điệp lỗi.
    """

    def __init__(
        self,
        refresh_token: str,
        client_id: str,
        client_secret: str,
        *,
        transport: YoutubeTransport | None = None,
        clock: Callable[[], float] = time.time,
        token_uri: str = oauth_refresh.DEFAULT_TOKEN_URI,
        timeout: float = oauth_refresh.DEFAULT_TIMEOUT_SECONDS,
        expiry_margin_seconds: float = YOUTUBE_TOKEN_EXPIRY_MARGIN_SECONDS,
    ) -> None:
        for name, value in (
            (YOUTUBE_REFRESH_TOKEN_ENV, refresh_token),
            (YOUTUBE_CLIENT_ID_ENV, client_id),
            (YOUTUBE_CLIENT_SECRET_ENV, client_secret),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f'{name} không được rỗng')
        if expiry_margin_seconds < 0:
            raise ValueError('expiry_margin_seconds phải >= 0')

        self._refresh_token = refresh_token.strip()
        self._client_id = client_id.strip()
        self._client_secret = client_secret.strip()
        self._transport = (
            transport if transport is not None else oauth_refresh.default_transport()
        )
        self._clock = clock
        self._token_uri = token_uri
        self._timeout = float(timeout)
        self._margin = float(expiry_margin_seconds)
        self._access_token = ''
        self._expires_at = 0.0

    def __repr__(self) -> str:
        return f'YoutubeTokens(cached={bool(self._access_token)})'

    __str__ = __repr__

    def invalidate(self) -> None:
        """Bỏ token đã cache để lần gọi sau làm mới (API trả 401 dù cache còn hạn)."""
        self._access_token = ''
        self._expires_at = 0.0

    def access_token(self) -> str:
        """Token còn hạn trong cache, hoặc token vừa làm mới; ném lỗi hàng đợi khi hỏng."""
        now = self._clock()
        if self._access_token and now < self._expires_at:
            return self._access_token

        try:
            refreshed = oauth_refresh.refresh_access_token(
                self._refresh_token,
                self._client_id,
                self._client_secret,
                transport=self._transport,
                token_uri=self._token_uri,
                timeout=self._timeout,
            )
        except oauth_refresh.OAuthRefreshTransientError as exc:
            raise TransientError(str(exc)) from None
        except oauth_refresh.OAuthRefreshError as exc:
            raise PermanentError(str(exc)) from None

        self._access_token = refreshed.access_token
        # Không có expires_in thì coi như hết hạn ngay: lần sau làm mới thay vì cache mù.
        lifetime = refreshed.expires_in if refreshed.expires_in else 0.0
        self._expires_at = now + max(lifetime - self._margin, 0.0)
        return self._access_token


def _is_http_401(exc: BaseException) -> bool:
    """Đúng khi ``exc`` là 401 của YouTube API (không tính 401 của token endpoint).

    ``YoutubeChannel._check`` sinh ``PermanentError(f"{stage}: HTTP 401…")`` cho mọi lời
    gọi API; ``oauth_refresh`` sinh ``"refresh token: HTTP 401; …"`` cho token endpoint.
    Chỉ lỗi thứ nhất mới đáng thử lại một lần sau khi làm mới token.
    """
    message = str(exc)
    if message.startswith('refresh token:'):
        return False
    return re.search(r'HTTP 401(?!\d)', message) is not None


class _BusyHeartbeat:
    """Giữ file heartbeat tươi trong một lời gọi nền tảng dài (tải video lên YouTube).

    ``run_loop`` chỉ touch heartbeat một lần mỗi vòng lặp, còn healthcheck của compose đòi
    tuổi < 45 giây; một lần tải video vài chục MB trên đường truyền chậm giữ vòng lặp lâu
    hơn thế và container báo unhealthy giữa mỗi lần đăng. Thread daemon touch mỗi
    ``interval`` giây trong lúc lời gọi chạy và dừng ở ``finally``. Sau ``max_seconds``
    thread tự dừng để một lời gọi treo thật vẫn làm container unhealthy (che giấu sự cố
    còn tệ hơn báo nhầm). ``clock``/``wait`` được tiêm để test không phải ngủ thật.
    """

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        interval: float = YOUTUBE_HEARTBEAT_INTERVAL_SECONDS,
        max_seconds: float = YOUTUBE_HEARTBEAT_MAX_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        wait: Callable[[object, float], bool] | None = None,
    ) -> None:
        if interval <= 0:
            raise ValueError('interval phải > 0')
        if max_seconds <= 0:
            raise ValueError('max_seconds phải > 0')
        self._path = Path(path)
        self._interval = float(interval)
        self._max_seconds = float(max_seconds)
        self._clock = clock
        self._wait = wait
        self._stop: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self._warned = False

    def __enter__(self) -> '_BusyHeartbeat':
        return self.start()

    def __exit__(self, *_exc: object) -> bool:
        self.stop()
        return False

    def start(self) -> '_BusyHeartbeat':
        stop = threading.Event()
        thread = threading.Thread(
            target=self._run, args=(stop,), name='ops-heartbeat', daemon=True
        )
        self._stop = stop
        self._thread = thread
        thread.start()
        return self

    def stop(self) -> None:
        """Dừng thread và chờ nó thoát (không để lại thread touch sau ``finally``)."""
        if self._stop is not None:
            self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=max(self._interval, 0.1))

    def _run(self, stop: threading.Event) -> None:
        started = self._clock()
        while not stop.is_set():
            if self._clock() - started >= self._max_seconds:
                return
            if self._wait is not None:
                if self._wait(stop, self._interval):
                    return
            elif stop.wait(self._interval):
                return
            if stop.is_set():
                return
            self._touch()

    def _touch(self) -> None:
        try:
            self._path.touch()
        except OSError:
            if not self._warned:
                self._warned = True
                logging.warning(
                    'Không cập nhật được heartbeat %s trong lúc tải video', self._path
                )


class _RefreshingYoutube:
    """``Platform`` của YouTube: xin access token mới rồi giao cho ``YoutubeChannel``.

    ``YoutubeChannel`` nhận token tĩnh nên mỗi lượt ``find_by_key``/``publish`` dựng một
    client với token lấy từ cache (rẻ). Không giữ token trong ``repr``/``str``; nhãn AI là
    **theo từng video** (``Video.contains_synthetic_media`` từ manifest), không đặt mặc
    định theo kênh.

    Ba lớp bảo vệ quanh mỗi lời gọi:

    - **Heartbeat**: nếu có ``heartbeat``, ``_BusyHeartbeat`` giữ file tươi trong lúc chờ
      mạng/tải video (compose coi tuổi < 45 giây là healthy).
    - **401**: token có thể bị thu hồi/hết hạn sớm; bỏ cache, làm mới và thử lại **một**
      lần, 401 thứ hai vẫn là lỗi hẳn.
    - **Giãn nhịp tra cứu**: ``find_by_key`` trên cùng một khóa chỉ gọi ``search.list``
      mỗi ``lookup_interval_seconds`` giây (hạn mức 100 lượt/ngày); sớm hơn thì
      ``TransientError`` để job chờ lần sau.

    Lỗi token khi **tra cứu** là ``TransientError`` (chưa biết video có tồn tại hay không,
    không được đánh ``failed``); khi **đăng** giữ nguyên phân loại (lỗi hẳn thì dừng job).
    """

    def __init__(
        self,
        tokens: _YoutubeTokens,
        load_video: Callable[[str], Video],
        *,
        privacy_status: str = DEFAULT_YOUTUBE_PRIVACY_STATUS,
        allow_public: bool = False,
        transport: YoutubeTransport | None = None,
        max_upload_bytes: int = YOUTUBE_DEFAULT_MAX_UPLOAD_BYTES,
        timeout_seconds: float = YOUTUBE_DEFAULT_UPLOAD_TIMEOUT_SECONDS,
        delete_timeout_seconds: float = YOUTUBE_DELETE_TIMEOUT_SECONDS,
        heartbeat: str | os.PathLike[str] | None = None,
        heartbeat_interval_seconds: float = YOUTUBE_HEARTBEAT_INTERVAL_SECONDS,
        heartbeat_max_seconds: float = YOUTUBE_HEARTBEAT_MAX_SECONDS,
        lookup_interval_seconds: float = YOUTUBE_LOOKUP_MIN_INTERVAL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if privacy_status not in ALLOWED_YOUTUBE_PRIVACY_STATUS:
            raise ValueError(
                'privacy_status phải là một trong '
                + ', '.join(ALLOWED_YOUTUBE_PRIVACY_STATUS)
            )
        if privacy_status == 'public' and not allow_public:
            raise ValueError(
                "chưa đăng công khai: POC T004 (Q5) chưa có kết luận;"
                ' dùng private/unlisted hoặc allow_public=True có chủ đích'
            )
        if isinstance(max_upload_bytes, bool) or max_upload_bytes <= 0:
            raise ValueError('max_upload_bytes phải > 0')
        if timeout_seconds <= 0:
            raise ValueError('timeout_seconds phải > 0')
        if delete_timeout_seconds <= 0:
            raise ValueError('delete_timeout_seconds phải > 0')
        if lookup_interval_seconds < 0:
            raise ValueError('lookup_interval_seconds phải >= 0')
        if heartbeat_interval_seconds <= 0 or heartbeat_max_seconds <= 0:
            raise ValueError(
                'heartbeat_interval_seconds và heartbeat_max_seconds phải > 0'
            )
        self._tokens = tokens
        self._load_video = load_video
        self._privacy_status = privacy_status
        self._allow_public = bool(allow_public)
        self._transport = transport
        self._max_upload_bytes = int(max_upload_bytes)
        self._timeout_seconds = float(timeout_seconds)
        self._delete_timeout_seconds = float(delete_timeout_seconds)
        self._heartbeat = heartbeat
        self._heartbeat_interval = float(heartbeat_interval_seconds)
        self._heartbeat_max = float(heartbeat_max_seconds)
        self._lookup_interval = float(lookup_interval_seconds)
        self._lookups: dict[str, float] = {}
        self._clock = clock

    @property
    def privacy_status(self) -> str:
        """``private``/``unlisted``/``public`` đang cấu hình (không phải bí mật)."""
        return self._privacy_status

    @property
    def allow_public(self) -> bool:
        """Đã bật rõ ràng quyền đăng công khai hay chưa."""
        return self._allow_public

    def __repr__(self) -> str:
        return (
            f'RefreshingYoutubeChannel(privacy_status={self._privacy_status!r},'
            f' allow_public={self._allow_public!r})'
        )

    __str__ = __repr__

    def _channel(self) -> YoutubeChannel:
        return YoutubeChannel(
            self._tokens.access_token(),
            self._load_video,
            privacy_status=self._privacy_status,
            allow_public=self._allow_public,
            transport=self._transport,
            max_upload_bytes=self._max_upload_bytes,
            timeout_seconds=self._timeout_seconds,
            delete_timeout_seconds=self._delete_timeout_seconds,
            contains_synthetic_media=False,
        )

    def _busy(self) -> contextlib.AbstractContextManager[None]:
        """Context giữ heartbeat trong lúc gọi mạng; không cấu hình thì rỗng."""
        if self._heartbeat is None:
            return contextlib.nullcontext()
        return _BusyHeartbeat(
            self._heartbeat,
            interval=self._heartbeat_interval,
            max_seconds=self._heartbeat_max,
        )

    def find_by_key(self, key: str) -> str | None:
        self._throttle_lookup(key)
        with self._busy():
            try:
                return self._find_once(key)
            except PermanentError as exc:
                if not _is_http_401(exc):
                    raise
            # Token bị thu hồi/hết hạn sớm: làm mới rồi thử lại đúng một lần.
            self._tokens.invalidate()
            return self._find_once(key)

    def _find_once(self, key: str) -> str | None:
        try:
            channel = self._channel()
        except PermanentError as exc:
            # Không biết video đã tồn tại hay chưa: giữ job `sending`/`queued` để lần sau
            # kiểm tra, không đánh `failed` khi video có thể đã lên kênh.
            raise TransientError(str(exc)) from None
        return channel.find_by_key(key)

    def publish(self, key: str, payload: Mapping[str, str]) -> str:
        with self._busy():
            try:
                return self._channel().publish(key, payload)
            except PermanentError as exc:
                if not _is_http_401(exc):
                    raise
            self._tokens.invalidate()
            return self._channel().publish(key, payload)

    def cancel_scheduled(self, remote_id: str) -> None:
        """Xóa video đã hẹn giờ khi Giám đốc hủy trước giờ đăng (T075).

        Cùng cách chống 401 như ``publish``: token có thể bị thu hồi giữa chừng, làm mới
        rồi thử lại **một** lần. Lỗi vẫn còn thì ném nguyên để đường hủy không đánh dấu
        đã hủy khi video còn trên kênh.
        """
        with self._busy():
            try:
                self._channel().delete(remote_id)
                return
            except PermanentError as exc:
                if not _is_http_401(exc):
                    raise
            self._tokens.invalidate()
            self._channel().delete(remote_id)

    def _throttle_lookup(self, key: str) -> None:
        """Giãn nhịp tra cứu cùng một khóa (search.list chỉ 100 lượt/ngày)."""
        now = self._clock()
        last = self._lookups.get(key)
        if last is not None and now - last < self._lookup_interval:
            raise TransientError(
                f'chưa tới lượt tra lại khóa {key} trên YouTube'
                f' (giãn cách {int(self._lookup_interval)} giây); giữ job, lần sau kiểm tra'
            )
        self._lookups[key] = now


@dataclass
class _YouTube:
    """Binding YouTube đã dựng; hàng đợi thuộc sở hữu của ``_Approvals``."""

    account: str
    queue: OpsQueue
    platform: _RefreshingYoutube
    current_hash_of: Callable[[str], str | None]

    @property
    def binding(self) -> tuple[OpsQueue, Platform, Callable[[str], str | None]]:
        return (self.queue, self.platform, self.current_hash_of)


def _youtube_same_db_refusal(env: Mapping[str, str], target: str) -> str | None:
    """Thông điệp từ chối khi DB của YouTube dùng chung với tài khoản khác, ngược lại ``None``.

    ``publish_due`` không lọc job theo tài khoản, nên một DB chứa hai nền tảng (hoặc hai
    tài khoản YouTube khác nhau) sẽ đẩy job của tài khoản này qua client của tài khoản kia
    — có khi đăng cùng một gói hai lần dưới hai khóa. Đọc lại ``APPROVAL_TARGET_QUEUES``
    từ ``env`` — đúng nguồn ``build_approvals`` đã dùng — để so đường dẫn thật với **mọi**
    tài khoản khác. Thông điệp chỉ nêu tên tài khoản, không nêu đường dẫn.
    """
    try:
        settings = approval_settings_from_env(env)
    except (TypeError, ValueError):
        settings = None
    if settings is None:
        return (
            'Đăng YouTube tắt: không đọc lại được APPROVAL_TARGET_QUEUES để kiểm tra'
            ' DB dùng chung'
        )

    youtube_db = settings.target_queues.get(target)
    if youtube_db is None:
        return None
    resolved = Path(youtube_db).resolve()
    clashing = sorted(
        account
        for account, path in settings.target_queues.items()
        if account != target and Path(path).resolve() == resolved
    )
    if not clashing:
        return None
    return (
        f'Đăng YouTube tắt: DB hàng đợi của tài khoản {target} trùng DB của'
        f' {", ".join(clashing)}; mỗi DB chỉ thuộc một nền tảng'
    )


def _youtube_limits(env: Mapping[str, str]) -> tuple[int, float] | None:
    """Đọc ``(max_upload_bytes, upload_timeout_seconds)``; ``None`` khi giá trị sai.

    Mặc định 128 MiB (Ops chỉ có 512 MiB RAM và ``YoutubeChannel`` đọc cả file vào bộ nhớ)
    và 120 giây timeout mỗi thao tác mạng. Giá trị phải là số dương; sai thì ghi đúng một
    dòng log **chỉ nêu tên biến** và tắt binding (fail closed).
    """
    max_raw = (env.get(YOUTUBE_MAX_UPLOAD_BYTES_ENV) or '').strip()
    timeout_raw = (env.get(YOUTUBE_UPLOAD_TIMEOUT_SECONDS_ENV) or '').strip()

    max_bytes = YOUTUBE_DEFAULT_MAX_UPLOAD_BYTES
    if max_raw:
        try:
            max_bytes = int(max_raw)
        except ValueError:
            max_bytes = 0
        if max_bytes <= 0:
            logging.warning(
                'Đăng YouTube tắt: %s phải là số nguyên dương (byte)',
                YOUTUBE_MAX_UPLOAD_BYTES_ENV,
            )
            return None

    timeout = YOUTUBE_DEFAULT_UPLOAD_TIMEOUT_SECONDS
    if timeout_raw:
        try:
            timeout = float(timeout_raw)
        except ValueError:
            timeout = 0.0
        if timeout <= 0:
            logging.warning(
                'Đăng YouTube tắt: %s phải là số dương (giây)',
                YOUTUBE_UPLOAD_TIMEOUT_SECONDS_ENV,
            )
            return None
    return max_bytes, timeout


def build_youtube_channel(
    env: Mapping[str, str],
    *,
    approvals: _Approvals | None = None,
    transport: YoutubeTransport | None = None,
    token_provider: _YoutubeTokens | None = None,
    packages_root: str | None = None,
    clock: Callable[[], float] = time.time,
    heartbeat: str | os.PathLike[str] | None = None,
) -> _YouTube | None:
    """Dựng binding YouTube từ biến môi trường; ``None`` khi thiếu cấu hình.

    Chỉ đọc **tên** biến, không in giá trị. Cần ``YOUTUBE_CLIENT_ID``,
    ``YOUTUBE_CLIENT_SECRET`` và ``YOUTUBE_REFRESH_TOKEN`` (bí mật, trong ``ops.env``),
    phần duyệt T021 đã dựng (``APPROVAL_ENABLED`` + ``APPROVAL_TARGET_QUEUES``) để dùng
    **chung** một ``OpsQueue`` với các job đã duyệt, và ``YOUTUBE_TARGET`` (mặc định
    ``youtube-main``) có hàng đợi trong ``APPROVAL_TARGET_QUEUES``.

    ``YOUTUBE_PRIVACY_STATUS`` mặc định ``private``; ``public`` chỉ được chấp nhận khi
    ``YOUTUBE_ALLOW_PUBLIC=1`` (POC T004 chưa có kết luận), ngược lại tắt binding.
    ``YOUTUBE_MAX_UPLOAD_BYTES`` (mặc định 128 MiB) và ``YOUTUBE_UPLOAD_TIMEOUT_SECONDS``
    (mặc định 120) phải là số dương, sai thì tắt binding. Cũng từ chối khi DB của tài
    khoản YouTube trùng DB của **bất kỳ** tài khoản nào khác: ``publish_due`` không lọc
    theo tài khoản nên mỗi DB chỉ được thuộc một nền tảng. Mọi trường hợp thiếu/sai ghi
    **một dòng log** chỉ nêu tên biến (không có token/giá trị) rồi trả ``None``; hàng
    đợi, báo cáo, duyệt, Dispatcher và Telegram vẫn chạy.

    ``heartbeat`` là đường dẫn file heartbeat của ``run_loop``; binding giữ file đó tươi
    trong lúc tải video để healthcheck của compose không báo unhealthy giữa mỗi lần đăng.
    """
    def configured(name: str) -> str:
        value = env.get(name)
        return value if isinstance(value, str) else ''

    secrets = {
        name: configured(name)
        for name in (
            YOUTUBE_CLIENT_ID_ENV,
            YOUTUBE_CLIENT_SECRET_ENV,
            YOUTUBE_REFRESH_TOKEN_ENV,
        )
    }
    missing = [name for name, value in secrets.items() if not value.strip()]
    if missing:
        logging.warning('Đăng YouTube tắt: thiếu %s', ', '.join(missing))
        return None

    privacy_status = (
        env.get(YOUTUBE_PRIVACY_STATUS_ENV) or ''
    ).strip() or DEFAULT_YOUTUBE_PRIVACY_STATUS
    if privacy_status not in ALLOWED_YOUTUBE_PRIVACY_STATUS:
        logging.warning(
            'Đăng YouTube tắt: %s phải là private, unlisted hoặc public',
            YOUTUBE_PRIVACY_STATUS_ENV,
        )
        return None
    allow_public = (
        env.get(YOUTUBE_ALLOW_PUBLIC_ENV) or ''
    ).strip().lower() in _TRUTHY
    if privacy_status == 'public' and not allow_public:
        logging.warning(
            'Đăng YouTube tắt: %s=public cần %s=1 có chủ đích (POC T004 chưa có kết luận)',
            YOUTUBE_PRIVACY_STATUS_ENV,
            YOUTUBE_ALLOW_PUBLIC_ENV,
        )
        return None

    if approvals is None:
        logging.warning(
            'Đăng YouTube tắt: cần APPROVAL_ENABLED và APPROVAL_TARGET_QUEUES'
        )
        return None

    target = (env.get(YOUTUBE_TARGET_ENV) or '').strip() or DEFAULT_YOUTUBE_TARGET
    queue = approvals.account_queues.get(target)
    if queue is None:
        logging.warning(
            'Đăng YouTube tắt: không có hàng đợi cho tài khoản %s trong'
            ' APPROVAL_TARGET_QUEUES',
            target,
        )
        return None

    refusal = _youtube_same_db_refusal(env, target)
    if refusal is not None:
        logging.warning(refusal)
        return None

    limits = _youtube_limits(env)
    if limits is None:
        return None
    max_upload_bytes, upload_timeout = limits

    configured_root = (
        packages_root
        if packages_root is not None
        else env.get(package.PACKAGES_ROOT_ENV)
    )
    root = str(configured_root) if configured_root else None
    tokens = (
        token_provider
        if token_provider is not None
        else _YoutubeTokens(
            secrets[YOUTUBE_REFRESH_TOKEN_ENV],
            secrets[YOUTUBE_CLIENT_ID_ENV],
            secrets[YOUTUBE_CLIENT_SECRET_ENV],
            transport=transport,
            clock=clock,
        )
    )
    platform = _RefreshingYoutube(
        tokens,
        youtube_load_video(root),
        privacy_status=privacy_status,
        allow_public=allow_public,
        transport=transport,
        max_upload_bytes=max_upload_bytes,
        timeout_seconds=upload_timeout,
        heartbeat=heartbeat,
        clock=clock,
    )
    # Đường hủy chạy từ thread duyệt, không có lượt publish_due nào: gắn nền tảng vào
    # hàng đợi để hủy trước giờ đăng xóa được video đã hẹn (T075).
    queue.attach_platform(platform)
    return _YouTube(
        account=target,
        queue=queue,
        platform=platform,
        current_hash_of=lambda content_id: package.current_hash_of(content_id, root),
    )


@dataclass
class _Narrator:
    """Người kể chuyện phòng ban đã dựng: một hàm tick, thread riêng và hàm đóng."""

    narrator: DepartmentNarrator

    def start(self) -> None:
        self.narrator.start()

    def tick(self, now: float) -> object:
        return self.narrator.tick(now)

    @property
    def is_running(self) -> bool:
        return self.narrator.is_running

    def stop(self) -> None:
        self.narrator.stop()

    def close(self) -> None:
        self.narrator.close()


def build_department_narrator(
    env: Mapping[str, str],
    *,
    transport: Transport | None = None,
    clock: Callable[[], float] = time.time,
    packages_root: str | None = None,
) -> _Narrator | None:
    """Dựng người kể chuyện (T054) từ biến môi trường; ``None`` khi tắt/thiếu cấu hình.

    Chỉ đọc **tên** biến, không in giá trị. Dùng lại bot Ops
    (``TELEGRAM_CHANNEL_BOT_TOKEN``) và **chỉ gửi** ``sendMessage``, không mở
    ``getUpdates`` thứ hai; bot nhân viên tùy chọn cũng chỉ gửi
    (``persona_send_from_env``). Thiếu token/chat/topic hoặc cấu hình sai thì ghi một dòng
    log và tắt phần này; Dispatcher, đăng bài và báo cáo vẫn chạy.
    """
    try:
        settings = department_narrator_settings_from_env(env)
    except (TypeError, ValueError) as exc:
        logging.error('Người kể chuyện phòng ban tắt: %s', exc)
        return None
    if settings is None:
        logging.info('Người kể chuyện phòng ban tắt: DEPARTMENT_CHAT_ENABLED chưa bật')
        return None

    token = env.get(TELEGRAM_BOT_TOKEN_ENV, '')
    if not isinstance(token, str) or not token.strip():
        logging.warning(
            'Người kể chuyện phòng ban tắt: thiếu TELEGRAM_CHANNEL_BOT_TOKEN'
        )
        return None

    if packages_root is not None:
        settings = replace(settings, packages_root=packages_root)

    store: NarratorStore | None = None
    try:
        sender = TelegramSender(
            token.strip(),
            settings.chat_id,
            message_thread_id=settings.thread_id,
            timeout_seconds=REPORT_SEND_TIMEOUT_SECONDS,
            transport=transport,
        )
        store = NarratorStore(settings.state_db)
    except (OSError, sqlite3.Error) as exc:
        logging.error('Người kể chuyện phòng ban tắt: %s', type(exc).__name__)
        if store is not None:
            store.close()
        return None

    narrator = DepartmentNarrator(
        settings,
        store=store,
        send=persona_send_from_env(
            env,
            publisher=sender,
            make_sender=lambda staff_token: TelegramSender(
                staff_token,
                settings.chat_id,
                message_thread_id=settings.thread_id,
                timeout_seconds=REPORT_SEND_TIMEOUT_SECONDS,
                transport=transport,
            ),
        ),
        clock=clock,
    )
    return _Narrator(narrator=narrator)


@dataclass
class _Dispatcher:
    """Dispatcher đã dựng: một hàm tick và hàm đóng tài nguyên."""

    settings: DispatcherSettings
    dispatcher: Dispatcher
    store: DispatcherStore

    def tick(self, now: float) -> object:
        return self.dispatcher.tick(now)

    def close(self) -> None:
        self.dispatcher.close()


def _default_repo_root() -> Path | None:
    """Repo root suy ra từ vị trí ``runner.py``; ``None`` khi không đủ cấp.

    Trong image Ops, ``runner.py`` nằm ở ``/app/runner.py`` nên không có
    ``parents[2]``; compose đặt ``DISPATCHER_REPO_ROOT`` và ``VIDEO_FACTORY_DIR``.
    """
    try:
        return Path(__file__).resolve().parents[2]
    except IndexError:
        return None


def _approval_feed_reader(
    approvals: _Approvals | None,
) -> Callable[[str, str], dict[str, object] | None] | None:
    """Đọc mốc gửi/duyệt từ ApprovalService cùng tiến trình (không mở DB thứ hai)."""
    service = getattr(approvals, 'service', None)
    latest = getattr(service, 'latest_request', None)
    if not callable(latest):
        return None

    def read(kind: str, content_id: str) -> dict[str, object] | None:
        try:
            request = latest(kind, content_id)
        except Exception:  # noqa: BLE001 - dòng thời gian không được làm hỏng nhịp
            return None
        if request is None:
            return None
        return {
            'state': getattr(request, 'state', None),
            'sent_at': getattr(request, 'created_at', None),
            'decided_at': getattr(request, 'decided_at', None),
        }

    return read


def _publish_feed_reader(
    approvals: _Approvals | None,
    youtube_target: str = DEFAULT_YOUTUBE_TARGET,
) -> Callable[[str], dict[str, object] | None] | None:
    """Mã video, giờ hẹn và tài khoản đã biết từ hàng đợi đang dùng chung trong Ops.

    Trả mapping theo hợp đồng mới của feed (T078): ``remote_id`` giữ nguyên giá trị
    chuỗi cũ cho dòng "Published link" trên thẻ Kanban, ``video_id`` **chỉ** cho tài
    khoản YouTube (mã video 11 ký tự; ``remote_id`` của Telegram/X là mã tin nhắn, không
    phải video), ``published_at`` là **giờ đăng theo lịch** (``status.publishAt`` của
    YouTube, T075) và ``account`` là tài khoản đích. Job đã hủy trong hàng đợi không báo
    giờ hẹn hay tài khoản (video đã bị xóa/không còn đăng), chỉ còn ``remote_id`` làm
    bằng chứng cũ. Chỉ trả khi đã có ít nhất một giá trị, để job chưa đăng không tạo
    dòng rỗng.
    """
    queues = getattr(approvals, 'account_queues', None)
    if not isinstance(queues, Mapping) or not queues:
        return None
    youtube_account = (
        youtube_target.strip() if isinstance(youtube_target, str) else ''
    )

    def read(content_id: str) -> dict[str, object] | None:
        scheduled: dict[str, object] | None = None
        cancelled_entry: dict[str, object] | None = None
        for account in sorted(queues):
            queue = queues[account]
            get = getattr(queue, 'get', None)
            if not callable(get):
                continue
            try:
                job = get(content_id, account)
            except Exception:  # noqa: BLE001
                continue
            if job is None:
                continue
            cancelled = getattr(job, 'state', None) == 'cancelled'
            remote = getattr(job, 'remote_id', None)
            remote = remote.strip() if isinstance(remote, str) else ''
            publish_at = getattr(job, 'publish_at', None)
            entry: dict[str, object] = {}
            if remote:
                entry['remote_id'] = remote
                if account == youtube_account:
                    entry['video_id'] = remote
            if not cancelled and (
                isinstance(publish_at, (int, float))
                and not isinstance(publish_at, bool)
                and publish_at > 0
            ):
                entry['published_at'] = float(publish_at)
            if not entry:
                continue
            if not cancelled:
                entry['account'] = account
            if cancelled:
                # Job đã hủy không còn là nguồn "đang đăng"; giữ làm bằng chứng cuối.
                if cancelled_entry is None:
                    cancelled_entry = entry
                continue
            if remote:
                # Mã đăng là bằng chứng mạnh nhất; giữ thứ tự ưu tiên của bản cũ.
                return entry
            if scheduled is None:
                scheduled = entry
        return scheduled or cancelled_entry

    return read


def build_dispatcher(
    env: Mapping[str, str],
    *,
    approvals: _Approvals | None = None,
    transport: object | None = None,
    clock: Callable[[], float] = time.time,
    executor: object | None = None,
    packages_root: str | None = None,
) -> _Dispatcher | None:
    """Dựng Dispatcher (T033) từ biến môi trường; ``None`` khi tắt/thiếu cấu hình.

    Chỉ đọc **tên** biến, không in giá trị. Dispatcher cần cả ``APPROVAL_ENABLED`` (để
    gửi/nhận hai nút duyệt qua T021) và ``PLANNER_GITHUB_TOKEN`` (quyền Issues trên repo
    nội dung). Thiếu/sai bất kỳ phần nào thì ghi một dòng log và tắt Dispatcher; đăng bài,
    báo cáo và duyệt Telegram vẫn chạy. Bước chạy trong thread nền theo mặc định để vòng
    10 giây không bị giữ lâu; test truyền executor đồng bộ.

    Mặc định đường dẫn repo suy ra từ vị trí ``runner.py``; khi file nằm quá nông
    (image Ops đặt tại ``/app``), ``DISPATCHER_REPO_ROOT``/``VIDEO_FACTORY_DIR`` phải
    được đặt, nếu không Dispatcher tắt thay vì làm Ops dừng.
    """
    try:
        settings = dispatcher_settings_from_env(env)
    except (TypeError, ValueError) as exc:
        logging.error('Cấu hình Dispatcher không hợp lệ: %s', exc)
        return None
    if settings is None:
        logging.info('Dispatcher tắt: DISPATCHER_ENABLED chưa bật')
        return None

    token = env.get(GITHUB_TOKEN_ENV, '')
    if not isinstance(token, str) or not token.strip():
        logging.warning('Dispatcher tắt: thiếu PLANNER_GITHUB_TOKEN')
        return None
    if approvals is None:
        logging.warning(
            'Dispatcher tắt: cần APPROVAL_ENABLED và cấu hình duyệt Telegram'
        )
        return None

    try:
        from content.brief import parse_brief_text  # noqa: F401
        from content.http import default_transport
    except ImportError:
        logging.warning(
            'Dispatcher tắt: image Ops thiếu content.brief/content.http (PyYAML)'
        )
        return None

    default_repo_root = _default_repo_root()
    repo_root = env.get(REPO_ROOT_ENV) or (
        str(default_repo_root) if default_repo_root is not None else None
    )
    if not repo_root:
        logging.warning(
            'Dispatcher tắt: không suy ra được repo root (DISPATCHER_REPO_ROOT)'
        )
        return None

    video_factory_dir = env.get(VIDEO_FACTORY_DIR_ENV)
    if not video_factory_dir:
        video_factory_dir = (
            str(default_repo_root / 'services' / 'video-factory')
            if default_repo_root is not None
            else None
        )
    if video_factory_dir is None or not (
        Path(video_factory_dir) / 'protocol.py'
    ).is_file():
        logging.warning(
            'Dispatcher tắt: thiếu protocol.py của Video Factory (VIDEO_FACTORY_DIR)'
        )
        return None
    if shutil.which('ffprobe') is None:
        logging.warning(
            'Dispatcher tắt: thiếu ffprobe trên PATH (QA gói cần để đọc video)'
        )
        return None

    http_transport = transport if transport is not None else default_transport()
    configured_root = (
        packages_root
        if packages_root is not None
        else settings.packages_root
    )
    root = str(configured_root) if configured_root else None

    def script_digest_of(content_id: str) -> str | None:
        try:
            files = package.collect_file_hashes(
                root or '/packages', content_id, ['script.yaml']
            )
        except package.PackageError:
            return None
        return files.get('script.yaml')

    scene_script = None
    try:
        from content.text_pipeline import load_repo_tools

        scene_script = load_repo_tools(repo_root).scene_script
    except Exception:
        logging.warning(
            'Dispatcher: không nạp được scene_script; bỏ kiểm tra thời lượng thẻ'
        )

    # Tin báo kẹt đi vào topic duyệt bằng bot Ops sẵn có (chỉ sendMessage).
    notifier = None
    try:
        approval_settings = approval_settings_from_env(env)
        if approval_settings is not None:
            notifier = TelegramSender(
                env.get(TELEGRAM_BOT_TOKEN_ENV, '').strip(),
                approval_settings.chat_id,
                message_thread_id=approval_settings.message_thread_id,
                timeout_seconds=REPORT_SEND_TIMEOUT_SECONDS,
            ).send
    except (TypeError, ValueError):
        logging.warning('Dispatcher: tắt tin báo kẹt vì cấu hình topic duyệt sai')

    store: DispatcherStore | None = None
    try:
        store = DispatcherStore(
            settings.state_db,
            clock=clock,
            max_step_attempts=settings.max_step_attempts,
        )
        card_source = GitHubCardSource(
            http_transport,
            repo=settings.repo,
            token=token.strip(),
        )
        card_updater = GitHubCardUpdater(
            http_transport,
            repo=settings.repo,
            token=token.strip(),
        )
        dispatcher = Dispatcher(
            settings,
            store,
            cards=card_source,
            updater=card_updater,
            text=TextPipelineStep(
                out_root=root or '/packages',
                repo_root=repo_root,
                environ=env,
                transport=http_transport,
            ),
            # Bước dựng tự dựng client vai trò motion (MODEL_MOTION) cho mỗi video;
            # thiếu key/model thì dùng preset (D4).
            render=VideoFactoryRenderStep(
                root,
                video_factory_dir=video_factory_dir,
                environ=env,
                transport=http_transport,
                store=store,
            ),
            package_step=PackagePipelineStep(
                out_root=root or '/packages',
                repo_root=repo_root,
                environ=env,
                transport=http_transport,
            ),
            approvals=TelegramApprovalChannel(approvals.service),
            script_digest_of=script_digest_of,
            approval_reader=_approval_feed_reader(approvals),
            publish_reader=_publish_feed_reader(
                approvals,
                (env.get(YOUTUBE_TARGET_ENV) or '').strip()
                or DEFAULT_YOUTUBE_TARGET,
            ),
            max_total_seconds=(
                scene_script.max_total_seconds if scene_script is not None else None
            ),
            notifier=notifier,
            executor=ThreadExecutor() if executor is None else executor,
            clock=clock,
        )
    except (OSError, sqlite3.Error):
        if store is not None:
            store.close()
        logging.error('Dispatcher tắt: không mở được DISPATCHER_STATE_DB')
        return None

    return _Dispatcher(settings=settings, dispatcher=dispatcher, store=store)


def main(heartbeat: Path = HEARTBEAT, env: Mapping[str, str] | None = None) -> None:
    stop = SignalStop()
    signal.signal(signal.SIGTERM, stop.request_stop)
    signal.signal(signal.SIGINT, stop.request_stop)
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    settings_env = dict(os.environ) if env is None else env
    ensure_shared_store(environ=settings_env)
    reports = build_reports(settings_env)
    approvals = build_approvals(settings_env)
    telegram = build_telegram_channel(settings_env, approvals=approvals)
    youtube = build_youtube_channel(
        settings_env, approvals=approvals, heartbeat=heartbeat
    )
    x = build_x_intent(settings_env, approvals=approvals)
    if approvals is not None:
        # Gắn nền tảng trước khi nhận callback để chọn lịch với đúng khả năng YouTube.
        # Callback chạy thread riêng để không làm lỡ cửa sổ answerCallbackQuery.
        approvals.start()
    dispatcher = build_dispatcher(settings_env, approvals=approvals)
    kanban_intake = build_kanban_intake(settings_env)
    bottleneck_writer = build_bottleneck_writer(settings_env)
    narrator = build_department_narrator(settings_env)
    if narrator is not None:
        # Thread riêng: lời gọi Telegram chậm không giữ nhịp đăng bài/Dispatcher.
        narrator.start()
    bindings = tuple(
        built.binding
        for built in (telegram, youtube, x)
        if built is not None
    )
    attached: list[str] = []
    if telegram is not None:
        attached.append(f'Telegram Channel qua tài khoản {telegram.account}')
    if youtube is not None:
        attached.append(f'YouTube qua tài khoản {youtube.account}')
    if x is not None:
        attached.append(f'X Web Intent qua tài khoản {x.account}')
    if not attached:
        logging.info(
            'Ops bắt đầu; chưa gắn nền tảng đăng nào'
            ' (Telegram Channel/YouTube/X chưa đủ cấu hình)'
        )
    else:
        logging.info('Ops bắt đầu; đã gắn %s', ' và '.join(attached))
    try:
        run_loop(
            bindings,
            stop,
            heartbeat,
            report_tick=None if reports is None else reports.tick,
            # ``approvals.start()`` đã chạy poller riêng; không poll thêm ở vòng lặp.
            approval_tick=None,
            # Nhận thẻ board trước để Dispatcher thấy thẻ Ready mới trong cùng nhịp.
            kanban_intake_tick=None if kanban_intake is None else kanban_intake.tick,
            dispatcher_tick=None if dispatcher is None else dispatcher.tick,
            bottleneck_tick=(
                None if bottleneck_writer is None else bottleneck_writer.tick
            ),
        )
    finally:
        if narrator is not None:
            narrator.close()
        if dispatcher is not None:
            dispatcher.close()
        if kanban_intake is not None:
            kanban_intake.close()
        if approvals is not None:
            approvals.close()
        if reports is not None:
            reports.close()
    logging.info('Ops đã dừng')


if __name__ == '__main__':
    main()
