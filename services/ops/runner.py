"""Vòng lặp Ops; cấu hình nền tảng chỉ được thêm khi có nguồn nội dung thật.

T038 gắn nền tảng đầu tiên: Telegram Channel (chỉ chữ). Hàng đợi Telegram dùng **chung**
``OpsQueue`` với phần duyệt (``APPROVAL_TARGET_QUEUES``) để một gói đã duyệt đi trọn tới
``sent`` mà không mở kết nối thứ hai trên cùng DB.
"""
from __future__ import annotations

import logging
import os
import shutil
import signal
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping, Protocol

import package
from ops_queue import OpsQueue, PermanentError, Platform
from approvals import ApprovalService, ApprovalStore, approval_settings_from_env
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
from package import ensure_shared_store
from reports import (
    ReportRunner,
    ReportSettings,
    ReportStateStore,
    dev_progress_section_from_env,
    pipeline_section_from_env,
    report_settings_from_env,
)
from telegram_channel import TelegramChannel, TelegramSender, Transport

HEARTBEAT = Path('/tmp/ops-heartbeat')
INTERVAL_SECONDS = 10
# Gửi báo cáo không được giữ vòng lặp/heartbeat quá lâu khi mạng chậm.
REPORT_SEND_TIMEOUT_SECONDS = 5.0

TELEGRAM_BOT_TOKEN_ENV = 'TELEGRAM_CHANNEL_BOT_TOKEN'
TELEGRAM_CHAT_ID_ENV = 'TELEGRAM_CHANNEL_CHAT_ID'
TELEGRAM_TARGET_ENV = 'TELEGRAM_CHANNEL_TARGET'
DEFAULT_TELEGRAM_TARGET = 'telegram-main'
# Tệp caption do content.run_package ghi; đọc thẳng, không import content.captions.
TELEGRAM_CAPTION_RELPATH = 'captions/telegram.txt'
# Telegram Bot API không có tra cứu theo khóa. Không có chỉ mục thật thì phải fail closed:
# không đăng lại mù quáng một job có thể đã được Telegram nhận.
UNVERIFIABLE_LOOKUP_MESSAGE = (
    'khong the xac minh bai da dang chua; kiem tra kenh va dang tay neu can'
)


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
) -> None:
    """Mỗi hàng đợi chỉ gắn một nền tảng: publish_due chưa lọc theo tài khoản.

    ``report_tick``, ``approval_tick`` và ``dispatcher_tick`` (nếu có) chạy sau mỗi lượt
    đăng, cùng một mốc ``clock``. Lỗi từng phần không dừng vòng lặp đăng bài; Dispatcher
    tự chặn nhịp 60–120 giây và chạy bước trong thread nền.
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
        if dispatcher_tick is not None and not stop.is_set():
            try:
                dispatcher_tick(now)
            except Exception:
                # Không ghi chi tiết: thông điệp mạng có thể chứa URL nội bộ.
                logging.error('Lượt Dispatcher thất bại; sẽ thử lại')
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


@dataclass
class _Approvals:
    """Phần duyệt Telegram đã dựng: một hàm tick và hàm đóng tài nguyên."""

    service: ApprovalService
    queues: tuple[OpsQueue, ...]
    # Tài khoản đích -> hàng đợi của nền tảng tương ứng; binding đăng bài dùng lại đúng
    # đối tượng này thay vì mở kết nối thứ hai trên cùng DB.
    account_queues: Mapping[str, OpsQueue]

    def tick(self, now: float) -> object:
        return self.service.tick(now)

    def close(self) -> None:
        self.service.close()
        for queue in self.queues:
            queue.close()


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
        return None
    if settings is None:
        logging.info('Duyệt Telegram tắt: APPROVAL_ENABLED chưa bật')
        return None

    token = env.get('TELEGRAM_CHANNEL_BOT_TOKEN', '')
    if not isinstance(token, str) or not token.strip():
        logging.warning('Duyệt Telegram tắt: thiếu TELEGRAM_CHANNEL_BOT_TOKEN')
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

    service = ApprovalService(
        settings,
        store,
        account_queues,
        bot_token=token.strip(),
        transport=transport,
        packages_root=root,
        clock=clock,
    )
    return _Approvals(
        service=service, queues=tuple(by_path.values()), account_queues=account_queues
    )


def telegram_load_text(
    root: str | os.PathLike[str] | None = None,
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

    def load(content_id: str) -> str:
        try:
            package.validate_content_id(content_id)
        except package.PackageError as exc:
            raise PermanentError(str(exc)) from exc

        directory = base / content_id
        caption_dir = directory / 'captions'
        caption = caption_dir / 'telegram.txt'
        try:
            root_resolved = base.resolve()
            resolved = caption.resolve(strict=True)
        except FileNotFoundError as exc:
            raise PermanentError(
                f'thiếu caption Telegram của gói {content_id}: {TELEGRAM_CAPTION_RELPATH}'
            ) from exc
        except OSError as exc:
            raise PermanentError(
                f'không đọc được caption Telegram của gói {content_id}:'
                f' {TELEGRAM_CAPTION_RELPATH}'
            ) from exc

        if (
            directory.is_symlink()
            or caption_dir.is_symlink()
            or caption.is_symlink()
            or root_resolved not in resolved.parents
        ):
            raise PermanentError(
                f'caption Telegram của gói {content_id} thoát khỏi kho gói:'
                f' {TELEGRAM_CAPTION_RELPATH}'
            )
        try:
            text = caption.read_text(encoding='utf-8')
        except FileNotFoundError as exc:
            raise PermanentError(
                f'thiếu caption Telegram của gói {content_id}: {TELEGRAM_CAPTION_RELPATH}'
            ) from exc
        except UnicodeDecodeError as exc:
            raise PermanentError(
                f'caption Telegram của gói {content_id} không phải UTF-8:'
                f' {TELEGRAM_CAPTION_RELPATH}'
            ) from exc
        except OSError as exc:
            raise PermanentError(
                f'không đọc được caption Telegram của gói {content_id}:'
                f' {TELEGRAM_CAPTION_RELPATH}'
            ) from exc
        if not text.strip():
            raise PermanentError(
                f'caption Telegram của gói {content_id} rỗng; không đăng'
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
    tên tài khoản đích (mặc định ``telegram-main``) trong ``APPROVAL_TARGET_QUEUES``.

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

    store: DispatcherStore | None = None
    try:
        store = DispatcherStore(settings.state_db, clock=clock)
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
    dispatcher = build_dispatcher(settings_env, approvals=approvals)
    bindings = () if telegram is None else (telegram.binding,)
    if telegram is None:
        logging.info(
            'Ops bắt đầu; chưa gắn nền tảng đăng nào (Telegram Channel chưa đủ cấu hình)'
        )
    else:
        logging.info(
            'Ops bắt đầu; đã gắn Telegram Channel qua tài khoản %s', telegram.account
        )
    try:
        run_loop(
            bindings,
            stop,
            heartbeat,
            report_tick=None if reports is None else reports.tick,
            approval_tick=None if approvals is None else approvals.tick,
            dispatcher_tick=None if dispatcher is None else dispatcher.tick,
        )
    finally:
        if dispatcher is not None:
            dispatcher.close()
        if approvals is not None:
            approvals.close()
        if reports is not None:
            reports.close()
    logging.info('Ops đã dừng')


if __name__ == '__main__':
    main()
