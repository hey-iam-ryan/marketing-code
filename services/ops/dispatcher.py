"""Dispatcher T033: thẻ Ready → kịch bản → duyệt → dựng → gói → duyệt → hàng đợi đăng.

Máy trạng thái bền trên SQLite, mỗi bước **idempotent**:

```text
new → text_done → script_review ──✅──> rendering → rendered → packaged
  → package_review ──✅──> queued
  ❌ ở script_review/package_review → rejected (ghi lý do lên thẻ)
  kịch bản đổi sau ✅ hoặc yêu cầu duyệt mất/hết hiệu lực → text_done
    (gửi yêu cầu duyệt mới)
  gói đổi/hết hiệu lực khi chờ → packaged (gửi yêu cầu duyệt mới)
```

AI không nằm trong đường đăng: Dispatcher **không** gọi ``OpsQueue.approve`` hay
publisher. Chỉ yêu cầu duyệt ``package`` của T021 mới tạo job đăng, sau khi Giám đốc bấm
✅ trên Telegram. ✅ cho ``script`` chỉ ghi quyết định để Dispatcher chuyển sang dựng.

Mọi phụ thuộc ngoài (đọc/ghi thẻ GitHub, chạy dây chuyền chữ, ghi yêu cầu dựng, đóng gói,
gửi yêu cầu duyệt) đi qua Protocol và được tiêm vào, nên test dùng bản giả: không mạng,
không model, không key. Mô-đun chỉ dùng thư viện chuẩn; không đọc tệp key.

Bước lỗi **không** đổi trạng thái: giữ nguyên bước hiện tại, ghi ``last_error`` và báo 🔴
lên thẻ; lượt sau thử lại. Khởi động lại ở bất kỳ trạng thái nào không lặp bước đã xong vì
kết quả/id của bước được ghi trước khi chuyển trạng thái, và quyết định duyệt được đọc
theo **mã ngắn đã lưu trên job** cùng hash đã chốt — không tra "yêu cầu mới nhất theo
content_id".

Bảng ``job_events`` chỉ ghi thêm (append-only) mỗi lần tạo job hoặc chuyển trạng thái,
trong **cùng giao dịch** với UPDATE job; lệnh chỉ đọc ``ops_status timeline`` dùng bảng
này để dựng thời gian từng bước của video (T036).
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import logging
import math
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import Any, Protocol

import package
from approval_resend import EXPIRE_REASON_DIRECTOR_RESEND
from approvals import KIND_PACKAGE, KIND_SCRIPT
from planner.github import validate_repo
from planner.labels import (
    CONTENT_LABEL,
    DEFAULT_CONTENT_REPO,
    TT_BI_CHAN,
    TT_CHO_DUYET,
    TT_DANG_LAM,
    TT_LABELS,
    TT_READY,
    TT_XONG,
)

ENABLED_ENV = "DISPATCHER_ENABLED"
# Lượt hình AI (image-factory, T045): tắt mặc định để cảnh ai_image không chờ container chưa chạy.
IMAGE_FACTORY_ENABLED_ENV = "IMAGE_FACTORY_ENABLED"
REPO_ENV = "DISPATCHER_GITHUB_REPO"
INTERVAL_ENV = "DISPATCHER_INTERVAL_SECONDS"
STATE_DB_ENV = "DISPATCHER_STATE_DB"
STATUS_FILE_ENV = "DISPATCHER_STATUS_FILE"
ACTIVITY_FILE_ENV = "DISPATCHER_ACTIVITY_FILE"
REPO_ROOT_ENV = "DISPATCHER_REPO_ROOT"
VIDEO_FACTORY_DIR_ENV = "VIDEO_FACTORY_DIR"
GITHUB_TOKEN_ENV = "PLANNER_GITHUB_TOKEN"
RENDER_TIMEOUT_ENV = "DISPATCHER_RENDER_TIMEOUT_SECONDS"
MAX_STEP_ATTEMPTS_ENV = "DISPATCHER_MAX_STEP_ATTEMPTS"
DEFAULT_STATE_DB = "/data/ops-dispatcher.db"
# Bản trạng thái JSON chỉ đọc cho ops-mcp: Dispatcher (người ghi duy nhất) ghi vào
# volume ops-status; ops-mcp mount volume đó chỉ đọc, không thấy DB duyệt/ops-data.
DEFAULT_STATUS_FILE = "/ops-status/dispatcher-status.json"
# Dòng thời gian đầy đủ cho service phản chiếu Kanban: cùng volume ops-status, cùng
# người ghi (Dispatcher), nhưng là tệp riêng để bản trạng thái nhỏ của ops-mcp không
# phình theo lịch sử 7 ngày.
DEFAULT_ACTIVITY_FILE = "/ops-status/dispatcher-activity.json"
STATUS_SNAPSHOT_VERSION = 1
STATUS_SNAPSHOT_MAX_AGE_SECONDS = 300
# Bản của dispatcher-activity.json. Bản 2 (T078) thêm bước con, cổng, hash, vai và
# videoId/publishAt **theo kiểu cộng thêm**: mọi trường của bản 1 giữ nguyên nghĩa, nên
# consumer cũ bỏ qua trường lạ vẫn đọc được; reader kiểm tra `>= 1` (kanban-mirror,
# plugin) nhận cả bản 2. Xem docstring ``build_activity_feed`` để biết từng bản.
ACTIVITY_FEED_VERSION = 2
ACTIVITY_WINDOW_SECONDS = 7 * 24 * 60 * 60
ACTIVITY_MAX_JOBS = 200
ACTIVITY_MAX_EVENTS_PER_JOB = 50
# Dòng thời gian chỉ cần đủ tươi để người xem board thấy tiến độ; ghi mỗi nhịp
# (90 giây) làm đọc manifest và fsync trên volume chậm chặn cả Dispatcher.
ACTIVITY_MIN_INTERVAL_SECONDS = 30.0
# Plugin chỉ đọc tệp ≤ 2 MiB (MAX_FILE_BYTES); vượt là bỏ **cả** nguồn, nên feed tự
# giữ dưới ngân sách này: cắt bước con trước, rồi sự kiện, cuối cùng bỏ job cũ.
ACTIVITY_FEED_MAX_BYTES = 1_500_000
MAX_MANIFEST_CACHE_ENTRIES = 256
MAX_CARD_TITLE_CHARS = 200
MAX_FEED_TITLE_CHARS = 80
MAX_FEED_NOTE_CHARS = 200
MAX_FEED_LINK_CHARS = 200
DEFAULT_INTERVAL_SECONDS = 90
MIN_INTERVAL_SECONDS = 60
MAX_INTERVAL_SECONDS = 120
DEFAULT_RENDER_TIMEOUT_SECONDS = 3600
MIN_RENDER_TIMEOUT_SECONDS = 300
MAX_RENDER_TIMEOUT_SECONDS = 86400
DEFAULT_MAX_STEP_ATTEMPTS = 5
MAX_BACKOFF_SECONDS = 3600.0
MAX_ERROR_CHARS = 600
MAX_CARD_ERROR_CHARS = 200
MAX_SUMMARY_CHARS = 3500

# Bước con của một job (T078). Ghi vào bảng riêng ``job_step_events``, **không** vào
# ``job_events``: mọi reader cũ của ``job_events`` (reports.py, department_narrator.py,
# kanban-mirror qua feed) coi mỗi dòng là một lần chuyển trạng thái, nên thêm dòng
# cùng trạng thái sẽ làm hỏng số liệu nút thắt và bắn tin thừa lên Telegram.
STEP_VOICE = "voice"
STEP_MOTION = "motion"
STEP_FRAME_REVIEW = "frame_review"
STEP_RENDER_DIRECTOR = "render_director"
STEP_RENDER = "render"
STEP_FACTCHECK = "factcheck"
STEP_PACKAGE_QA = "package_qa"
STEP_NAMES = frozenset(
    {
        STEP_VOICE,
        STEP_MOTION,
        STEP_FRAME_REVIEW,
        STEP_RENDER_DIRECTOR,
        STEP_RENDER,
        STEP_FACTCHECK,
        STEP_PACKAGE_QA,
    }
)
STEP_OUTCOME_STARTED = "started"
STEP_OUTCOME_OK = "ok"
STEP_OUTCOME_FAILED = "failed"
STEP_OUTCOME_SKIPPED = "skipped"
STEP_OUTCOMES = frozenset(
    {
        STEP_OUTCOME_STARTED,
        STEP_OUTCOME_OK,
        STEP_OUTCOME_FAILED,
        STEP_OUTCOME_SKIPPED,
    }
)
MAX_STEP_DETAIL_CHARS = 200
MAX_FEED_STEPS_PER_JOB = 40

# T084: khối ``director`` của feed, đọc từ ``director.json`` trong thư mục gói (T070).
# Tệp nhỏ và do Ops ghi; feed chỉ lấy trường cần cho dashboard, không lấy ``scenes``
# hay hash. Thiếu/hỏng/quá lớn thì job không có khối, feed vẫn nguyên.
DIRECTOR_FEED_NAME = "director.json"
DIRECTOR_FILE_MAX_BYTES = 256 * 1024
MAX_DIRECTOR_REASON_CHARS = 120
MAX_DIRECTOR_IDENT_CHARS = 60
MAX_DIRECTOR_COUNT = 1000
MAX_DIRECTOR_ISSUE_ROWS = 6
DIRECTOR_FEED_STATUSES = frozenset({"ok", "changed", "skipped", "reverted"})
# Bản sao danh mục nhãn ĐÓNG của ``content.render_director.ISSUE_LABELS``; test đối
# chiếu hai tập bằng nhau, nên thêm/bớt nhãn ở một nơi là test đỏ ngay.
DIRECTOR_ISSUE_LABELS = frozenset(
    {
        "hien_som",
        "lo_cau_sau",
        "canh_dung_yen",
        "chuyen_canh_gay",
        "chu_de_hinh",
        "khac",
    }
)

_RENDER_TIMEOUT_ERROR = "video-factory chưa trả kết quả sau "
_ENABLED_VALUES = frozenset({"1", "true", "yes", "on"})
_BRIEF_FENCE_RE = re.compile(
    r"^```(?:yaml|yml|brief|json)[ \t]*\n(.*?)\n```[ \t]*$",
    re.MULTILINE | re.DOTALL,
)
_URL_RE = re.compile(r"\b(?:https?|ftp)://[^\s<>'\"]+", re.IGNORECASE)
_PATH_RE = re.compile(r"(?<![\w.])/(?:[^\s/]+/)*[^\s/]*")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_+/=:-]{24,}")
_CHAT_ID_RE = re.compile(r"(?<![\d-])(?:-100\d{6,}|[1-9]\d{7,11})(?!\d)")
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_HTML_TAG_RE = re.compile(r"<[^>]{0,300}>")
_FEED_SAFE_CHARS = frozenset(" .,:;!?'\"()[]-–—…«»&%+")

NEW = "new"
TEXT_DONE = "text_done"
SCRIPT_REVIEW = "script_review"
RENDERING = "rendering"
RENDERED = "rendered"
PACKAGED = "packaged"
PACKAGE_REVIEW = "package_review"
QUEUED = "queued"
REJECTED = "rejected"

STATES = (
    NEW,
    TEXT_DONE,
    SCRIPT_REVIEW,
    RENDERING,
    RENDERED,
    PACKAGED,
    PACKAGE_REVIEW,
    QUEUED,
    REJECTED,
)
TERMINAL_STATES = frozenset({QUEUED, REJECTED})
ALLOWED_TRANSITIONS: Mapping[str, frozenset[str]] = {
    NEW: frozenset({TEXT_DONE, REJECTED}),
    TEXT_DONE: frozenset({SCRIPT_REVIEW, REJECTED}),
    SCRIPT_REVIEW: frozenset({RENDERING, TEXT_DONE, REJECTED}),
    RENDERING: frozenset({RENDERED, TEXT_DONE, REJECTED}),
    RENDERED: frozenset({PACKAGED, TEXT_DONE, REJECTED}),
    PACKAGED: frozenset({PACKAGE_REVIEW, TEXT_DONE, REJECTED}),
    PACKAGE_REVIEW: frozenset({QUEUED, PACKAGED, TEXT_DONE, REJECTED}),
    QUEUED: frozenset(),
    REJECTED: frozenset(),
}
_STATUS_BY_STATE = {
    NEW: TT_DANG_LAM,
    TEXT_DONE: TT_DANG_LAM,
    SCRIPT_REVIEW: TT_CHO_DUYET,
    RENDERING: TT_DANG_LAM,
    RENDERED: TT_DANG_LAM,
    PACKAGED: TT_DANG_LAM,
    PACKAGE_REVIEW: TT_CHO_DUYET,
    QUEUED: TT_XONG,
    REJECTED: TT_BI_CHAN,
}

PACKAGE_RESET_PACKAGE_CHANGED = "package_changed"
PACKAGE_RESET_TARGETS_CHANGED = "targets_changed"
PACKAGE_RESET_REQUEST_EXPIRED = "request_expired"
PACKAGE_RESET_REQUEST_MISSING = "request_missing"
PACKAGE_RESET_NEEDS_VIDEO = "needs_video_preview"
PACKAGE_RESET_DIRECTOR_RESEND = EXPIRE_REASON_DIRECTOR_RESEND
DIRECTOR_RESEND_EVENT = "Giám đốc yêu cầu gửi lại yêu cầu duyệt; duyệt lại"
DIRECTOR_RESEND_COMMENT = (
    "Gửi lại yêu cầu duyệt theo yêu cầu của Giám đốc."
)

# Lý do hủy yêu cầu duyệt gói cũ → (event, bình luận thẻ) để Giám đốc thấy
# đúng nguyên nhân thay vì luôn báo "gói đã đổi".
_PACKAGE_RESET_MESSAGES: Mapping[str, tuple[str, str]] = {
    PACKAGE_RESET_PACKAGE_CHANGED: (
        "gói đổi sau khi gửi duyệt; duyệt lại",
        "Gói đã đổi sau khi gửi duyệt; gửi yêu cầu duyệt mới.",
    ),
    PACKAGE_RESET_TARGETS_CHANGED: (
        "danh sách tài khoản đăng đổi sau khi gửi duyệt; duyệt lại",
        "Danh sách tài khoản đăng đã đổi sau khi gửi duyệt;"
        " gửi yêu cầu duyệt mới.",
    ),
    PACKAGE_RESET_REQUEST_EXPIRED: (
        "yêu cầu duyệt gói đã hết hiệu lực; duyệt lại",
        "Yêu cầu duyệt cũ đã hết hiệu lực; gửi yêu cầu duyệt mới.",
    ),
    PACKAGE_RESET_REQUEST_MISSING: (
        "không còn bản ghi yêu cầu duyệt gói; duyệt lại",
        "Yêu cầu duyệt cũ đã hết hiệu lực; gửi yêu cầu duyệt mới.",
    ),
    PACKAGE_RESET_NEEDS_VIDEO: (
        "yêu cầu duyệt gói chưa có video xem trước; duyệt lại",
        "Yêu cầu duyệt cũ chưa có video xem trước;"
        " gửi yêu cầu mới kèm video.",
    ),
    PACKAGE_RESET_DIRECTOR_RESEND: (
        DIRECTOR_RESEND_EVENT,
        DIRECTOR_RESEND_COMMENT,
    ),
}

_JOB_FIELDS = frozenset(
    {
        "reason",
        "script_hash",
        "script_summary",
        "script_request",
        "render_token",
        "render_requested_at",
        "package_hash",
        "package_request",
        "last_error",
        "card_status",
        "card_comment",
        "step_comment",
        "alert_marker",
        "step_attempts",
        "step_key",
        "next_attempt_at",
        "package_fingerprint",
    }
)


class DispatcherError(Exception):
    """Lỗi cấu hình hoặc trạng thái Dispatcher không dùng tiếp được."""


class StepError(Exception):
    """Một bước không hoàn tất; Dispatcher giữ trạng thái và thử lại lượt sau."""


class CardBriefError(StepError):
    """Thân thẻ không có khối brief YAML/JSON hợp lệ."""


@dataclass(frozen=True)
class DispatcherSettings:
    """Cấu hình không bí mật của Dispatcher; token GitHub do nơi gọi đọc riêng."""

    repo: str
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS
    state_db: str = DEFAULT_STATE_DB
    status_file: str = DEFAULT_STATUS_FILE
    activity_file: str = DEFAULT_ACTIVITY_FILE
    packages_root: str | None = None
    render_timeout_seconds: int = DEFAULT_RENDER_TIMEOUT_SECONDS
    max_step_attempts: int = DEFAULT_MAX_STEP_ATTEMPTS


@dataclass(frozen=True)
class ContentCard:
    """Một thẻ nội dung đang Ready trên repo nội dung."""

    number: int
    title: str
    body: str
    labels: tuple[str, ...] = ()
    closed: bool = False


@dataclass(frozen=True)
class CardBrief:
    """Brief đã đọc từ thân thẻ cùng ``content_id`` của gói sẽ tạo."""

    content_id: str
    brief: object


@dataclass(frozen=True)
class TextResult:
    """Kết quả bước chữ: digest ``script.yaml`` đã chốt và tóm tắt gửi Giám đốc."""

    script_hash: str
    summary: str


@dataclass(frozen=True)
class PackageResult:
    """Kết quả bước đóng gói: hash gói ``state: packaged``.

    ``qa``/``frame_review`` là báo cáo cổng của chính lượt đóng gói này (T078); bước
    giả hoặc đường chạy lại sau khi chết có thể để trống, feed khi đó ghi "chưa có".
    """

    package_hash: str
    qa: Mapping[str, Any] | None = None
    frame_review: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class RenderStatus:
    """Trạng thái một yêu cầu dựng: ``pending``/``done``/``failed``.

    ``reason`` là mã lý do máy đọc từ ``voice.failed``/``render.failed`` (ví dụ
    ``too_long``, ``static_check``, ``script_changed``); ``total_s``/``limit_s`` chỉ có
    khi worker đo được giọng thật vượt giới hạn định dạng.
    """

    state: str
    detail: str | None = None
    reason: str | None = None
    total_s: float | None = None
    limit_s: float | None = None


class CardSource(Protocol):
    def ready_cards(self) -> Sequence[ContentCard]:
        """Trả các thẻ đang Ready; lỗi mạng được nơi gọi bắt và bỏ lượt."""

    def get_card(self, number: int) -> ContentCard | None:
        """Đọc lại một thẻ theo số, kể cả khi thẻ đã rời cột Ready."""


class CardUpdater(Protocol):
    def update(
        self, card: ContentCard, *, status: str, comment: str | None = None
    ) -> None:
        """Đặt đúng một label ``tt:*`` và (tuỳ chọn) bình luận lên thẻ."""


class TextStep(Protocol):
    def run(
        self,
        card: ContentCard,
        brief: object,
        now: float,
        *,
        revision_hint: str | None = None,
    ) -> TextResult:
        """Chạy dây chuyền chữ; lỗi thì ném ``StepError``/``Exception``.

        ``revision_hint`` là ghi chú dữ liệu (ví dụ giọng thật quá dài) để bước chữ viết
        kịch bản mới ngắn hơn; không sửa ``script.yaml`` đã duyệt tại chỗ.
        """


class RenderStep(Protocol):
    def approve_script(self, content_id: str) -> None:
        """Chuyển manifest ``draft`` → ``script_approved`` sau khi Giám đốc duyệt."""

    def start(self, content_id: str, script_hash: str, now: float) -> str:
        """Ghi yêu cầu dựng ghim digest ``script_hash``; trả token ổn định.

        Chỉ tái dùng yêu cầu đang có khi payload của nó ghim đúng ``script_hash``;
        kết quả dựng cũ không bao giờ được dùng cho kịch bản đã đổi.
        """

    def reset(self, content_id: str) -> None:
        """Bỏ yêu cầu dựng và kết quả cũ của gói sau khi kịch bản bị reset."""

    def status(self, content_id: str, token: str) -> RenderStatus:
        """Đọc trạng thái yêu cầu dựng theo token đã trả."""


class PackageStep(Protocol):
    def run(self, content_id: str, now: float) -> PackageResult:
        """Chạy caption + QA + đóng gói; lỗi thì ném ``StepError``."""


class ApprovalChannel(Protocol):
    def post_script(
        self, content_id: str, summary: str, script_hash: str, now: float
    ) -> str:
        """Gửi (hoặc trả lại) yêu cầu duyệt kịch bản; trả mã ngắn.

        ``script_hash`` là digest ``script.yaml`` đã chốt; yêu cầu mới phải ghim đúng
        digest này để ✅ sau đó chỉ dựng bản đã duyệt.
        """

    def post_package(self, content_id: str, package_hash: str, now: float) -> str:
        """Gửi (hoặc trả lại) yêu cầu duyệt gói; trả mã ngắn.

        Chỉ tái dùng yêu cầu đã gửi khi nó còn ``pending`` và ghim đúng
        ``package_hash`` hiện tại; gói đổi hoặc yêu cầu cũ đã hết hiệu lực thì gửi
        yêu cầu mới.
        """

    def script_status(self, short_id: str, expected_hash: str) -> str | None:
        """Trạng thái yêu cầu đã lưu trên job; ``None`` nếu không có/lệch hash."""

    def package_status(self, short_id: str, expected_hash: str) -> str | None:
        """Trạng thái yêu cầu đã lưu trên job; ``None`` nếu không có/lệch hash."""

    def pinned_targets(self, short_id: str) -> tuple[str, ...] | None:
        """Danh sách tài khoản đích đã ghim trong yêu cầu; ``None`` nếu không rõ.

        Dispatcher so danh sách này với ``targets`` hiện tại của manifest để phát hiện
        đích đổi trong lúc chờ duyệt (hash gói không đổi khi chỉ ``targets`` đổi). Kênh
        cũ không có phương thức này hoặc trả ``None`` thì giữ hành vi cũ: chỉ so hash.
        """

    def expire(self, short_id: str) -> None:
        """Đánh dấu yêu cầu đang chờ là hết hiệu lực; không có thì bỏ qua."""


def _enabled(value: object) -> bool:
    return isinstance(value, str) and value.strip().casefold() in _ENABLED_VALUES


def _env_text(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError(f"{name} phải là chuỗi")
    return value.strip()


def dispatcher_settings_from_env(
    env: Mapping[str, str],
) -> DispatcherSettings | None:
    """Đọc cấu hình; ``None`` khi ``DISPATCHER_ENABLED`` tắt (mặc định).

    Khi bật, bắt buộc ``DISPATCHER_GITHUB_REPO`` dạng ``owner/repo``; khoảng chạy bị kẹp
    trong 60–120 giây. Cấu hình sai ném ``ValueError`` để nơi gọi tắt Dispatcher với một
    dòng log, Ops vẫn chạy.
    """
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    if not _enabled(env.get(ENABLED_ENV)):
        return None

    try:
        repo = validate_repo(_env_text(env, REPO_ENV) or DEFAULT_CONTENT_REPO)
    except ValueError as exc:
        # ``validate_repo`` dùng tên biến của Planner; Dispatcher đọc biến riêng.
        raise ValueError(str(exc).replace("PLANNER_REPO", REPO_ENV)) from None
    raw_interval = _env_text(env, INTERVAL_ENV)
    if raw_interval:
        try:
            interval = int(raw_interval)
        except ValueError as exc:
            raise ValueError(
                f"{INTERVAL_ENV} phải là số nguyên giây trong"
                f" {MIN_INTERVAL_SECONDS}–{MAX_INTERVAL_SECONDS}"
            ) from exc
    else:
        interval = DEFAULT_INTERVAL_SECONDS
    interval = max(MIN_INTERVAL_SECONDS, min(MAX_INTERVAL_SECONDS, interval))

    raw_timeout = _env_text(env, RENDER_TIMEOUT_ENV)
    timeout_error = (
        f"{RENDER_TIMEOUT_ENV} phải là số nguyên giây trong"
        f" {MIN_RENDER_TIMEOUT_SECONDS}–{MAX_RENDER_TIMEOUT_SECONDS}"
    )
    if raw_timeout:
        try:
            render_timeout = int(raw_timeout)
        except ValueError as exc:
            raise ValueError(timeout_error) from exc
        clamped = max(
            MIN_RENDER_TIMEOUT_SECONDS,
            min(MAX_RENDER_TIMEOUT_SECONDS, render_timeout),
        )
        if clamped != render_timeout:
            logging.getLogger(__name__).warning(
                "%s=%s nằm ngoài %s–%s; dùng %s",
                RENDER_TIMEOUT_ENV,
                render_timeout,
                MIN_RENDER_TIMEOUT_SECONDS,
                MAX_RENDER_TIMEOUT_SECONDS,
                clamped,
            )
        render_timeout = clamped
    else:
        render_timeout = DEFAULT_RENDER_TIMEOUT_SECONDS

    raw_attempts = _env_text(env, MAX_STEP_ATTEMPTS_ENV)
    attempts_error = f"{MAX_STEP_ATTEMPTS_ENV} phải là số nguyên >= 1"
    if raw_attempts:
        try:
            max_step_attempts = int(raw_attempts)
        except ValueError as exc:
            raise ValueError(attempts_error) from exc
        if max_step_attempts < 1:
            raise ValueError(attempts_error)
    else:
        max_step_attempts = DEFAULT_MAX_STEP_ATTEMPTS

    root = _env_text(env, package.PACKAGES_ROOT_ENV)
    return DispatcherSettings(
        repo=repo,
        interval_seconds=interval,
        state_db=_env_text(env, STATE_DB_ENV) or DEFAULT_STATE_DB,
        status_file=_env_text(env, STATUS_FILE_ENV) or DEFAULT_STATUS_FILE,
        activity_file=(
            _env_text(env, ACTIVITY_FILE_ENV) or DEFAULT_ACTIVITY_FILE
        ),
        packages_root=root or None,
        render_timeout_seconds=render_timeout,
        max_step_attempts=max_step_attempts,
    )


@dataclass(frozen=True)
class JobEvent:
    """Một dòng append-only của ``job_events``: mốc chuyển trạng thái của job.

    ``from_state`` là ``None`` khi job được tạo. Bảng chỉ ghi thêm, không sửa/xóa,
    để lệnh ``ops_status timeline`` dựng lại thời gian từng bước của video (T036).
    """

    content_id: str
    at: float
    from_state: str | None
    to_state: str
    note: str | None = None
    # Khóa tăng của ``job_events``; service phản chiếu dùng để không bình luận trùng.
    id: int = 0


@dataclass(frozen=True)
class StepEvent:
    """Một dòng append-only của ``job_step_events``: một lần quan sát bước con.

    Bảng riêng để ``job_events`` vẫn chỉ là chuỗi chuyển trạng thái; reader cũ
    (reports, department_narrator, kanban-mirror) không đọc bảng này. ``ref`` là mốc
    của lần quan sát (mtime marker, digest giọng/kịch bản) để nhịp sau không ghi trùng.
    """

    content_id: str
    at: float
    state: str
    step: str
    outcome: str
    attempt: int = 1
    detail: str | None = None
    ref: str | None = None
    id: int = 0


@dataclass(frozen=True)
class DispatcherJob:
    content_id: str
    card_number: int
    state: str
    reason: str | None = None
    script_hash: str | None = None
    script_summary: str | None = None
    script_request: str | None = None
    render_token: str | None = None
    render_requested_at: float | None = None
    package_hash: str | None = None
    package_request: str | None = None
    last_error: str | None = None
    card_status: str | None = None
    card_comment: str | None = None
    step_comment: str | None = None
    alert_marker: str | None = None
    step_attempts: int = 0
    step_key: str | None = None
    next_attempt_at: float | None = None
    package_fingerprint: str | None = None
    # Tiêu đề thẻ nội dung, đã lọc sơ bộ; dòng thời gian lọc lại như người kể chuyện.
    card_title: str | None = None
    created_at: float = 0.0
    updated_at: float = 0.0


_SCHEMA = """
CREATE TABLE IF NOT EXISTS dispatcher_jobs (
    content_id      TEXT PRIMARY KEY,
    card_number     INTEGER NOT NULL UNIQUE,
    state           TEXT NOT NULL,
    reason          TEXT,
    script_hash     TEXT,
    script_summary  TEXT,
    script_request  TEXT,
    render_token    TEXT,
    render_requested_at REAL,
    package_hash    TEXT,
    package_request TEXT,
    last_error      TEXT,
    card_status     TEXT,
    card_comment    TEXT,
    step_comment    TEXT,
    alert_marker    TEXT,
    step_attempts   INTEGER NOT NULL DEFAULT 0,
    step_key        TEXT,
    next_attempt_at REAL,
    package_fingerprint TEXT,
    card_title      TEXT,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS dispatcher_cards (
    card_number INTEGER PRIMARY KEY,
    problem     TEXT,
    updated_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS dispatcher_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dispatcher_motion_requests (
    content_id   TEXT NOT NULL,
    script_hash  TEXT NOT NULL,
    voice_digest TEXT NOT NULL,
    attempts     INTEGER NOT NULL DEFAULT 0,
    updated_at   REAL NOT NULL,
    PRIMARY KEY (content_id, script_hash, voice_digest)
);

CREATE TABLE IF NOT EXISTS job_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    content_id  TEXT NOT NULL,
    at          REAL NOT NULL,
    from_state  TEXT,
    to_state    TEXT NOT NULL,
    note        TEXT
);

CREATE TABLE IF NOT EXISTS job_step_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    content_id  TEXT NOT NULL,
    at          REAL NOT NULL,
    state       TEXT NOT NULL,
    step        TEXT NOT NULL,
    outcome     TEXT NOT NULL,
    attempt     INTEGER NOT NULL DEFAULT 1,
    detail      TEXT,
    ref         TEXT
);

CREATE INDEX IF NOT EXISTS idx_dispatcher_jobs_state ON dispatcher_jobs(state);

CREATE INDEX IF NOT EXISTS idx_job_events_content ON job_events(content_id, id);

CREATE INDEX IF NOT EXISTS idx_job_step_events_content
    ON job_step_events(content_id, id);
"""

_LAST_TICK_KEY = "last_tick"


class DispatcherStore:
    """SQLite bền cho job và thẻ đã xử lý; một tiến trình ghi (giả định Phase 3)."""

    def __init__(
        self,
        db_path: str,
        *,
        clock: Callable[[], float] = time.time,
        max_step_attempts: int = DEFAULT_MAX_STEP_ATTEMPTS,
    ) -> None:
        if not isinstance(db_path, str) or not db_path.strip():
            raise ValueError("db_path phải là chuỗi không rỗng")
        if not callable(clock):
            raise TypeError("clock phải là hàm gọi được")
        self._path = db_path
        self._max_step_attempts = max_step_attempts
        self._closed = False
        self._lock = threading.RLock()
        # Sự kiện bước ghi lúc chuyển trạng thái thật, không dùng mốc đầu nhịp.
        self._clock = clock
        # Bước chạy trong thread nền của runner; khóa tuần tự hóa thao tác SQLite.
        self._conn = sqlite3.connect(
            db_path, isolation_level=None, check_same_thread=False
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA busy_timeout = 5000")
        try:
            self._conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.DatabaseError:
            pass
        self._conn.executescript(_SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Thêm cột mới vào DB tạo bằng schema cũ mà không mất job đang có.

        Toàn bộ chạy trong một giao dịch: lỗi giữa chừng hoàn tác cả cột ``alert_marker``
        lẫn bước điền mốc, nên lần mở sau không bao giờ thấy cột trống rồi báo bù hàng loạt.
        """
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._add_missing_columns()
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def _add_missing_columns(self) -> None:
        columns = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(dispatcher_jobs)")
        }
        for name, ddl in (
            ("render_requested_at", "REAL"),
            ("step_comment", "TEXT"),
            ("step_attempts", "INTEGER NOT NULL DEFAULT 0"),
            ("step_key", "TEXT"),
            ("next_attempt_at", "REAL"),
            ("package_fingerprint", "TEXT"),
        ):
            if name not in columns:
                self._conn.execute(
                    f"ALTER TABLE dispatcher_jobs ADD COLUMN {name} {ddl}"
                )
        if "card_title" not in columns:
            self._conn.execute(
                "ALTER TABLE dispatcher_jobs ADD COLUMN card_title TEXT"
            )
        if "alert_marker" not in columns:
            self._conn.execute("ALTER TABLE dispatcher_jobs ADD COLUMN alert_marker TEXT")
            self._backfill_alert_markers()

    def _backfill_alert_markers(self) -> None:
        """Đặt mốc theo tình trạng hiện tại để sự cố đã báo không báo lại.

        Job đang chạy chưa kẹt để mốc trống, nên nếu sau này kẹt hay bị từ chối vẫn được báo.
        """
        self._conn.execute(
            "UPDATE dispatcher_jobs SET alert_marker = CASE"
            " WHEN state = ? THEN 'rejected'"
            " WHEN step_key IS NOT NULL AND step_attempts >= ?"
            " THEN 'stopped:' || step_key"
            " ELSE NULL END",
            (REJECTED, self._max_step_attempts),
        )

    def __repr__(self) -> str:
        return f"DispatcherStore(path={self._path!r})"

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True

    # ------------------------------------------------------------------ job

    def get(self, content_id: str) -> DispatcherJob | None:
        if not isinstance(content_id, str) or not content_id:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM dispatcher_jobs WHERE content_id = ?", (content_id,)
            ).fetchone()
        return None if row is None else _job_from_row(row)

    def get_by_card(self, card_number: int) -> DispatcherJob | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM dispatcher_jobs WHERE card_number = ?", (int(card_number),)
            ).fetchone()
        return None if row is None else _job_from_row(row)

    def create(
        self, *, content_id: str, card_number: int, now: float
    ) -> DispatcherJob:
        """Tạo job ``new``; đã có cùng thẻ/nội dung thì trả job hiện có (không trùng)."""
        package.validate_content_id(content_id)
        if isinstance(card_number, bool) or not isinstance(card_number, int) or card_number < 1:
            raise ValueError("card_number phải là số nguyên >= 1")
        with self._lock, self._tx() as conn:
            inserted = conn.execute(
                "INSERT INTO dispatcher_jobs"
                " (content_id, card_number, state, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT DO NOTHING",
                (content_id, card_number, NEW, float(now), float(now)),
            ).rowcount
            if inserted == 1:
                conn.execute(
                    "INSERT INTO job_events"
                    " (content_id, at, from_state, to_state, note)"
                    " VALUES (?, ?, NULL, ?, ?)",
                    (content_id, float(self._clock()), NEW, "tạo job"),
                )
            row = conn.execute(
                "SELECT * FROM dispatcher_jobs WHERE content_id = ? OR card_number = ?",
                (content_id, card_number),
            ).fetchone()
        assert row is not None
        return _job_from_row(row)

    def list_jobs(self, state: str | None = None) -> list[DispatcherJob]:
        with self._lock:
            if state is None:
                rows = self._conn.execute(
                    "SELECT * FROM dispatcher_jobs ORDER BY created_at, content_id"
                ).fetchall()
            else:
                if state not in STATES:
                    raise ValueError(f"trạng thái không hợp lệ: {state!r}")
                rows = self._conn.execute(
                    "SELECT * FROM dispatcher_jobs WHERE state = ?"
                    " ORDER BY created_at, content_id",
                    (state,),
                ).fetchall()
        return [_job_from_row(row) for row in rows]

    def active_jobs(self) -> list[DispatcherJob]:
        placeholders = ",".join("?" for _ in TERMINAL_STATES)
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM dispatcher_jobs"
                f" WHERE state NOT IN ({placeholders})"
                " ORDER BY created_at, content_id",
                tuple(sorted(TERMINAL_STATES)),
            ).fetchall()
        return [_job_from_row(row) for row in rows]

    def state_entered_at(
        self, content_id: str, state: str, fallback: float
    ) -> float:
        """Mốc job vào ``state`` theo ``job_events``; DB cũ/thiếu bảng dùng ``fallback``."""
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT at, to_state FROM job_events WHERE content_id = ?"
                    " ORDER BY id DESC LIMIT 1",
                    (content_id,),
                ).fetchone()
        except sqlite3.Error:
            return float(fallback)
        if row is None or str(row["to_state"]) != state:
            return float(fallback)
        try:
            return float(row["at"])
        except (TypeError, ValueError):
            return float(fallback)

    def update(
        self,
        content_id: str,
        *,
        expected_state: str,
        new_state: str | None = None,
        now: float,
        **fields: object,
    ) -> bool:
        """Cập nhật nguyên tử khi trạng thái hiện tại vẫn là ``expected_state``.

        Chuyển trạng thái phải nằm trong ``ALLOWED_TRANSITIONS``; ``new_state`` bằng
        trạng thái hiện tại được phép để ghi kết quả/id của bước mà không đổi bước.
        ``updated_at`` giữ mốc ``now`` của nhịp, còn sự kiện ``job_events`` ghi
        ``clock`` của store tại đúng lúc chuyển (bước dài không bị 0 giây).
        """
        if expected_state not in STATES:
            raise ValueError(f"trạng thái không hợp lệ: {expected_state!r}")
        unknown = set(fields) - _JOB_FIELDS
        if unknown:
            raise ValueError("trường job không hợp lệ: " + ", ".join(sorted(unknown)))
        if new_state is not None:
            if new_state not in STATES:
                raise ValueError(f"trạng thái không hợp lệ: {new_state!r}")
            if new_state != expected_state and new_state not in ALLOWED_TRANSITIONS[
                expected_state
            ]:
                raise ValueError(
                    f"không thể chuyển {expected_state!r} → {new_state!r}"
                )
        assignments = ["updated_at = ?"]
        values: list[object] = [float(now)]
        if new_state is not None:
            assignments.append("state = ?")
            values.append(new_state)
        for name, value in fields.items():
            assignments.append(f"{name} = ?")
            values.append(value)
        values.extend([content_id, expected_state])
        with self._lock, self._tx() as conn:
            cur = conn.execute(
                f"UPDATE dispatcher_jobs SET {', '.join(assignments)}"
                " WHERE content_id = ? AND state = ?",
                tuple(values),
            )
            changed = cur.rowcount == 1
            if changed and new_state is not None and new_state != expected_state:
                # Cùng giao dịch với UPDATE job: trạng thái và sự kiện không lệch nhau.
                conn.execute(
                    "INSERT INTO job_events"
                    " (content_id, at, from_state, to_state, note)"
                    " VALUES (?, ?, ?, ?, NULL)",
                    (content_id, float(self._clock()), expected_state, new_state),
                )
            return changed

    def events(
        self, content_id: str, limit: int | None = None
    ) -> list[JobEvent]:
        """Sự kiện của một job theo thứ tự ghi (append-only, cũ → mới).

        ``limit`` giới hạn số sự kiện **mới nhất** đọc từ SQLite, để dòng thời gian
        không quét cả lịch sử của job dài trên volume chậm.
        """
        if not isinstance(content_id, str) or not content_id:
            return []
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int):
                raise TypeError("limit phải là số nguyên hoặc None")
            if limit <= 0:
                return []
            with self._lock:
                rows = self._conn.execute(
                    "SELECT id, content_id, at, from_state, to_state, note"
                    " FROM job_events WHERE content_id = ?"
                    " ORDER BY id DESC LIMIT ?",
                    (content_id, limit),
                ).fetchall()
            rows = list(reversed(rows))
        else:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT id, content_id, at, from_state, to_state, note"
                    " FROM job_events WHERE content_id = ? ORDER BY id",
                    (content_id,),
                ).fetchall()
        return [
            JobEvent(
                content_id=row["content_id"],
                at=float(row["at"]),
                from_state=row["from_state"],
                to_state=row["to_state"],
                note=row["note"],
                id=int(row["id"]),
            )
            for row in rows
        ]

    def record_step_event(
        self,
        content_id: str,
        *,
        step: str,
        outcome: str,
        detail: object = None,
        ref: object = None,
    ) -> bool:
        """Ghi một lần quan sát bước con (append-only, bảng ``job_step_events``).

        ``attempt`` là **lần thử** của bước: ``dispatcher_jobs.step_attempts + 1``, nên
        lần đầu là 1 và mỗi lần Dispatcher thử lại sau lỗi là 2, 3… Trả ``False`` khi
        job chưa tồn tại hoặc đúng lần thử đó đã ghi cùng ``step``/``outcome``/``ref``
        (nhịp sau chỉ đọc lại, không sinh dòng trùng). ``detail`` được làm sạch bằng
        cùng bộ lọc của feed trước khi lưu: không URL, đường dẫn tuyệt đối, token hay
        chat id.
        """
        if not isinstance(content_id, str) or not content_id:
            raise ValueError("content_id phải là chuỗi không rỗng")
        if step not in STEP_NAMES:
            raise ValueError(f"bước con không hợp lệ: {step!r}")
        if outcome not in STEP_OUTCOMES:
            raise ValueError(f"kết quả bước con không hợp lệ: {outcome!r}")
        if ref is not None and not isinstance(ref, str):
            raise TypeError("ref phải là chuỗi hoặc None")
        text = (
            None
            if detail is None
            else _sanitize_feed_text(detail, limit=MAX_STEP_DETAIL_CHARS) or None
        )
        with self._lock, self._tx() as conn:
            row = conn.execute(
                "SELECT state, step_attempts FROM dispatcher_jobs"
                " WHERE content_id = ?",
                (content_id,),
            ).fetchone()
            if row is None:
                return False
            state = str(row["state"])
            # Lần thử của bước theo bộ đếm Dispatcher: lần đầu là 1, sau mỗi lần
            # ``_hold`` là 2, 3… nên 5 lần lỗi giống nhau vẫn hiện 5 lần thử.
            attempt = max(1, int(row["step_attempts"] or 0) + 1)
            last = conn.execute(
                "SELECT outcome, ref, attempt FROM job_step_events"
                " WHERE content_id = ? AND step = ? ORDER BY id DESC LIMIT 1",
                (content_id, step),
            ).fetchone()
            if (
                last is not None
                and str(last["outcome"]) == outcome
                and ref is not None
                and last["ref"] == ref
                and int(last["attempt"] or 0) == attempt
            ):
                # Cùng một lần thử, cùng mốc: nhịp sau chỉ đọc lại, không ghi trùng.
                return False
            conn.execute(
                "INSERT INTO job_step_events"
                " (content_id, at, state, step, outcome, attempt, detail, ref)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    content_id,
                    float(self._clock()),
                    state,
                    step,
                    outcome,
                    attempt,
                    text,
                    ref,
                ),
            )
            return True

    def step_events(
        self, content_id: str, limit: int | None = None
    ) -> list[StepEvent]:
        """Bước con của một job theo thứ tự ghi; ``limit`` giới hạn số **mới nhất**."""
        if not isinstance(content_id, str) or not content_id:
            return []
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int):
                raise TypeError("limit phải là số nguyên hoặc None")
            if limit <= 0:
                return []
            with self._lock:
                rows = self._conn.execute(
                    "SELECT id, content_id, at, state, step, outcome, attempt,"
                    " detail, ref FROM job_step_events WHERE content_id = ?"
                    " ORDER BY id DESC LIMIT ?",
                    (content_id, limit),
                ).fetchall()
            rows = list(reversed(rows))
        else:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT id, content_id, at, state, step, outcome, attempt,"
                    " detail, ref FROM job_step_events WHERE content_id = ?"
                    " ORDER BY id",
                    (content_id,),
                ).fetchall()
        return [
            StepEvent(
                content_id=str(row["content_id"]),
                at=float(row["at"]),
                state=str(row["state"]),
                step=str(row["step"]),
                outcome=str(row["outcome"]),
                attempt=int(row["attempt"] or 0),
                detail=row["detail"],
                ref=row["ref"],
                id=int(row["id"]),
            )
            for row in rows
        ]

    def latest_step_events(self, content_id: str) -> list[StepEvent]:
        """Lần quan sát **mới nhất của mỗi bước** (tối đa 7 dòng), dựng sáu cổng.

        Tách khỏi danh sách ``steps`` bị cắt theo số lượng: cổng fact check của job
        dài vẫn đọc được dù danh sách bước con chỉ giữ 40 dòng mới nhất.
        """
        if not isinstance(content_id, str) or not content_id:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, content_id, at, state, step, outcome, attempt,"
                " detail, ref FROM job_step_events WHERE content_id = ?"
                " AND id IN (SELECT MAX(id) FROM job_step_events"
                " WHERE content_id = ? GROUP BY step) ORDER BY id",
                (content_id, content_id),
            ).fetchall()
        return [
            StepEvent(
                content_id=str(row["content_id"]),
                at=float(row["at"]),
                state=str(row["state"]),
                step=str(row["step"]),
                outcome=str(row["outcome"]),
                attempt=int(row["attempt"] or 0),
                detail=row["detail"],
                ref=row["ref"],
                id=int(row["id"]),
            )
            for row in rows
        ]

    def set_card_title(self, content_id: str, title: str) -> bool:
        """Lưu tiêu đề thẻ nội dung mà không đổi mốc ``updated_at`` của job.

        Dòng thời gian lấy tiêu đề này để đặt tên video; cập nhật tiêu đề không phải
        là một bước của dây chuyền nên không được làm trẻ ``updated_at``.
        """
        if not isinstance(content_id, str) or not content_id:
            return False
        text = _card_title(title)
        if not text:
            return False
        with self._lock:
            changed = self._conn.execute(
                "UPDATE dispatcher_jobs SET card_title = ?"
                " WHERE content_id = ? AND COALESCE(card_title, '') != ?",
                (text, content_id, text),
            ).rowcount
        return changed == 1

    def set_error(self, content_id: str, message: str, now: float) -> None:
        text = _truncate(message, MAX_ERROR_CHARS)
        with self._lock, self._tx() as conn:
            conn.execute(
                "UPDATE dispatcher_jobs SET last_error = ?, updated_at = ?"
                " WHERE content_id = ?",
                (text, float(now), content_id),
            )

    def clear_error(self, content_id: str, now: float) -> None:
        with self._lock, self._tx() as conn:
            conn.execute(
                "UPDATE dispatcher_jobs SET last_error = NULL, updated_at = ?"
                " WHERE content_id = ?",
                (float(now), content_id),
            )

    # ------------------------------------------------------------------ thẻ

    def card_problem(self, card_number: int) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT problem FROM dispatcher_cards WHERE card_number = ?",
                (int(card_number),),
            ).fetchone()
        return None if row is None else row["problem"]

    def set_card_problem(self, card_number: int, problem: str, now: float) -> bool:
        """Ghi lỗi đọc thẻ; trả ``True`` khi thông điệp đổi (cần bình luận mới)."""
        text = _truncate(problem, MAX_ERROR_CHARS)
        with self._lock, self._tx() as conn:
            row = conn.execute(
                "SELECT problem FROM dispatcher_cards WHERE card_number = ?",
                (int(card_number),),
            ).fetchone()
            if row is not None and row["problem"] == text:
                return False
            conn.execute(
                "INSERT INTO dispatcher_cards (card_number, problem, updated_at)"
                " VALUES (?, ?, ?)"
                " ON CONFLICT(card_number) DO UPDATE SET"
                " problem = excluded.problem, updated_at = excluded.updated_at",
                (int(card_number), text, float(now)),
            )
            return True

    def clear_card_problem(self, card_number: int) -> None:
        with self._lock, self._tx() as conn:
            conn.execute(
                "DELETE FROM dispatcher_cards WHERE card_number = ?",
                (int(card_number),),
            )

    # ------------------------------------------------------------------ nhịp

    def last_tick(self) -> float | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM dispatcher_meta WHERE key = ?", (_LAST_TICK_KEY,)
            ).fetchone()
        if row is None:
            return None
        try:
            return float(row["value"])
        except (TypeError, ValueError):
            return None

    def set_last_tick(self, now: float) -> None:
        with self._lock, self._tx() as conn:
            conn.execute(
                "INSERT INTO dispatcher_meta (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (_LAST_TICK_KEY, str(float(now))),
            )

    # ------------------------------------------------------------ motion

    def motion_attempts(
        self, content_id: str, script_hash: str, voice_digest: str
    ) -> int:
        """Số lần gọi model ``motion`` đã dùng cho cặp (kịch bản, giọng)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT attempts FROM dispatcher_motion_requests"
                " WHERE content_id = ? AND script_hash = ? AND voice_digest = ?",
                (content_id, script_hash, voice_digest),
            ).fetchone()
        return 0 if row is None else int(row["attempts"] or 0)

    def record_motion_attempt(
        self,
        content_id: str,
        script_hash: str,
        voice_digest: str,
        now: float,
        *,
        count: int = 1,
    ) -> int:
        """Ghi ``count`` request model ``motion`` đã dùng; trả tổng sau khi tăng."""
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise ValueError("count phải là số nguyên >= 1")
        with self._lock, self._tx() as conn:
            conn.execute(
                "INSERT INTO dispatcher_motion_requests"
                " (content_id, script_hash, voice_digest, attempts, updated_at)"
                " VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT(content_id, script_hash, voice_digest) DO UPDATE SET"
                " attempts = attempts + excluded.attempts,"
                " updated_at = excluded.updated_at",
                (content_id, script_hash, voice_digest, count, float(now)),
            )
            row = conn.execute(
                "SELECT attempts FROM dispatcher_motion_requests"
                " WHERE content_id = ? AND script_hash = ? AND voice_digest = ?",
                (content_id, script_hash, voice_digest),
            ).fetchone()
        assert row is not None
        return int(row["attempts"] or 0)

    def clear_motion_attempts(self, content_id: str) -> None:
        """Xóa bộ đếm motion của gói khi kịch bản/giọng bị reset hẳn."""
        with self._lock, self._tx() as conn:
            conn.execute(
                "DELETE FROM dispatcher_motion_requests WHERE content_id = ?",
                (content_id,),
            )

    # ------------------------------------------------------------------ nội bộ

    @contextlib.contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        else:
            self._conn.execute("COMMIT")


def _job_from_row(row: sqlite3.Row) -> DispatcherJob:
    return DispatcherJob(
        content_id=row["content_id"],
        card_number=int(row["card_number"]),
        state=row["state"],
        reason=row["reason"],
        script_hash=row["script_hash"],
        script_summary=row["script_summary"],
        script_request=row["script_request"],
        render_token=row["render_token"],
        render_requested_at=row["render_requested_at"],
        package_hash=row["package_hash"],
        package_request=row["package_request"],
        last_error=row["last_error"],
        card_status=row["card_status"],
        card_comment=row["card_comment"],
        step_comment=row["step_comment"],
        alert_marker=row["alert_marker"],
        step_attempts=int(row["step_attempts"] or 0),
        step_key=row["step_key"],
        next_attempt_at=row["next_attempt_at"],
        package_fingerprint=row["package_fingerprint"],
        card_title=row["card_title"],
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
    )


def build_status_snapshot(
    store: DispatcherStore,
    now: float,
    *,
    max_step_attempts: int = DEFAULT_MAX_STEP_ATTEMPTS,
) -> dict[str, Any]:
    """Bản trạng thái nhỏ cho ops-mcp: job đang chạy hoặc có lỗi, đã làm sạch.

    Dispatcher là **người ghi duy nhất** của bản này. Chỉ chứa dữ liệu vận hành của
    ``dispatcher_jobs`` (không có nguyên văn tin nhắn duyệt hay user id), nên volume
    chia sẻ với ops-mcp không lộ DB duyệt.
    """
    moment = float(now)
    counts = {state: 0 for state in STATES}
    jobs: list[dict[str, Any]] = []
    for job in store.list_jobs():
        counts[job.state] = counts.get(job.state, 0) + 1
        has_error = bool((job.last_error or "").strip())
        if job.state in TERMINAL_STATES and not has_error:
            continue
        entered = store.state_entered_at(job.content_id, job.state, job.updated_at)
        jobs.append(
            {
                "content_id": job.content_id,
                "card_number": job.card_number,
                "state": job.state,
                "active": job.state not in TERMINAL_STATES,
                "minutes_in_state": int(max(0.0, moment - entered) // 60),
                "step_attempts": job.step_attempts,
                "stopped": job.step_attempts >= max_step_attempts,
                "last_error": (
                    _sanitize_error_detail(job.last_error) if has_error else None
                ),
                "updated_at": job.updated_at,
            }
        )
    return {
        "version": STATUS_SNAPSHOT_VERSION,
        "generated_at": moment,
        "counts": counts,
        "jobs": jobs,
    }


def _card_title(value: object, *, limit: int = MAX_CARD_TITLE_CHARS) -> str:
    text = value if isinstance(value, str) else ""
    return _truncate(" ".join(text.split()), limit)


def _feed_epoch(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _sanitize_feed_text(value: object, *, limit: int) -> str:
    """Làm sạch một chuỗi trước khi đưa lên board: bỏ link, path, token, chat id."""
    text = value if isinstance(value, str) else str(value)
    text = unicodedata.normalize("NFC", text)
    text = _MARKDOWN_LINK_RE.sub(r"\1", text)
    text = _URL_RE.sub("[url]", text)
    text = _PATH_RE.sub("[path]", text)
    text = _TOKEN_RE.sub("[token]", text)
    text = _CHAT_ID_RE.sub("[chat]", text)
    return _truncate(" ".join(text.split()), limit)


def _sanitize_feed_link(value: object, *, limit: int = MAX_FEED_LINK_CHARS) -> str:
    """Link/mã đăng: giữ URL công khai, bỏ chat id, path tuyệt đối và token."""
    text = value if isinstance(value, str) else str(value)
    text = unicodedata.normalize("NFC", text)
    if not re.match(r"^https?://", text.strip(), re.IGNORECASE):
        text = _PATH_RE.sub("[path]", text)
    text = _TOKEN_RE.sub("[token]", text)
    text = _CHAT_ID_RE.sub("[chat]", text)
    return _truncate(" ".join(text.split()), limit)


def _feed_title(value: object) -> str:
    """Tiêu đề an toàn như người kể chuyện (T054): không link/markdown, tối đa 80 ký tự."""
    text = _sanitize_feed_text(value, limit=400)
    text = _HTML_TAG_RE.sub(" ", text)
    safe: list[str] = []
    for char in text:
        if char.isprintable() and unicodedata.category(char)[0] != "C":
            safe.append(char if char.isalnum() or char in _FEED_SAFE_CHARS else " ")
    return _truncate(" ".join("".join(safe).split()), MAX_FEED_TITLE_CHARS)


def _feed_brand_guard(
    packages_root: str | None,
    content_id: str,
    cache: dict[str, tuple[tuple[int, int], dict[str, Any] | None]] | None = None,
) -> dict[str, Any] | None:
    """Điểm Brand Guard từ ``manifest.json`` của gói; thiếu/hỏng thì bỏ qua.

    Kết quả được cache theo ``(mtime_ns, size)`` để nhịp sau không đọc lại manifest
    trên volume chậm; tệp đổi thì đọc lại.
    """
    try:
        path = package.packages_root(packages_root) / content_id / package.MANIFEST_NAME
        stat = path.stat()
    except (OSError, TypeError, ValueError):
        return None
    cache_key = str(path)
    stamp = (stat.st_mtime_ns, stat.st_size)
    if cache is not None:
        cached = cache.get(cache_key)
        if isinstance(cached, tuple) and cached[0] == stamp:
            return cached[1]
    try:
        manifest = package.read_manifest(packages_root, content_id)
    except (package.PackageError, OSError, TypeError, ValueError):
        if cache is not None:
            if len(cache) >= MAX_MANIFEST_CACHE_ENTRIES:
                cache.clear()
            cache[cache_key] = (stamp, None)
        return None
    guard = manifest.get("brand_guard")
    if not isinstance(guard, Mapping):
        return None
    score = guard.get("score")
    if isinstance(score, bool) or not isinstance(score, int) or not 1 <= score <= 5:
        score = None
    threshold = guard.get("threshold")
    if (
        isinstance(threshold, bool)
        or not isinstance(threshold, int)
        or not 1 <= threshold <= 5
    ):
        threshold = None
    passed = guard.get("passed")
    if not isinstance(passed, bool):
        passed = None
    if score is None and threshold is None and passed is None:
        result = None
    else:
        result = {"score": score, "threshold": threshold, "passed": passed}
    if cache is not None:
        if len(cache) >= MAX_MANIFEST_CACHE_ENTRIES:
            cache.clear()
        cache[cache_key] = (stamp, result)
    return result


def _director_count(value: object) -> int | None:
    """Số đếm của Đạo diễn: số nguyên ``0…MAX_DIRECTOR_COUNT``, còn lại là ``None``."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 <= value <= MAX_DIRECTOR_COUNT else None


def _director_ident(value: object) -> str | None:
    """Model/prompt version đã làm sạch và cắt ngắn; trống thì ``None``."""
    if not isinstance(value, str) or not value.strip():
        return None
    return _sanitize_feed_text(value, limit=MAX_DIRECTOR_IDENT_CHARS) or None


def _director_epoch(value: object) -> float | None:
    """``checked_at`` ISO-8601 trong ``director.json`` → epoch giây cho feed.

    ``DirectorOutcome.as_record`` ghi ISO có múi giờ UTC; giá trị thiếu múi giờ được
    coi là UTC. Giá trị lạ thành ``None`` thay vì làm hỏng cả khối.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    try:
        epoch = moment.timestamp()
    except (OverflowError, OSError, ValueError):
        return None
    return epoch if math.isfinite(epoch) else None


def _director_issue_rows(value: object) -> list[dict[str, Any]]:
    """Nhãn lỗi Đạo diễn đã gộp: chỉ nhãn trong danh mục đóng, nhiều lần đứng trước."""
    counts: dict[str, int] = {}
    rows = value if isinstance(value, list) else []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        labels = row.get("labels")
        if not isinstance(labels, (list, tuple)):
            continue
        for label in labels:
            if not isinstance(label, str) or label not in DIRECTOR_ISSUE_LABELS:
                continue
            counts[label] = min(counts.get(label, 0) + 1, MAX_DIRECTOR_COUNT)
    ordered = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    return [
        {"label": label, "count": count}
        for label, count in ordered[:MAX_DIRECTOR_ISSUE_ROWS]
    ]


def _feed_director(
    packages_root: str | None, content_id: str
) -> dict[str, Any] | None:
    """Khối ``director`` của job từ ``director.json`` trong gói; thiếu/hỏng thì ``None``.

    Chỉ đọc tệp nhỏ (trần :data:`DIRECTOR_FILE_MAX_BYTES`, chặn **trước** khi parse) và
    chỉ lấy trường dashboard cần: trạng thái lượt, số cảnh, nhãn lỗi đã gộp trong danh
    mục đóng, model/prompt, lý do đã làm sạch và mốc kiểm. Không có ``scenes``, hash hay
    đường dẫn. Symlink bị bỏ (không đọc tệp đích). Mọi lỗi đọc/parse đều thành ``None``
    (tối đa một dòng WARNING), không bao giờ ném: Đạo diễn không được làm hỏng feed.
    """
    try:
        path = (
            package.packages_root(packages_root) / content_id / DIRECTOR_FEED_NAME
        )
        if path.is_symlink():
            # Cùng ý với ``_read_json_object``: không đọc tệp đích của symlink.
            return None
        # ``O_NOFOLLOW`` chặn thêm trường hợp symlink xuất hiện sau bước kiểm trên.
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as handle:
            raw = handle.read(DIRECTOR_FILE_MAX_BYTES + 1)
    except (OSError, TypeError, ValueError):
        return None
    if len(raw) > DIRECTOR_FILE_MAX_BYTES:
        logging.getLogger(__name__).warning(
            "Đạo diễn dựng %s: bỏ khối feed, %s quá lớn",
            content_id,
            DIRECTOR_FEED_NAME,
        )
        return None
    try:
        record = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(record, Mapping):
        return None
    version = record.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        return None
    status = record.get("status")
    if not isinstance(status, str) or status not in DIRECTOR_FEED_STATUSES:
        return None
    reason = record.get("reason")
    return {
        "status": status,
        "model": _director_ident(record.get("model")),
        "prompt_version": _director_ident(record.get("prompt_version")),
        "requests": _director_count(record.get("requests")),
        "scenes_reviewed": _director_count(record.get("scenes_reviewed")),
        "scenes_changed": _director_count(record.get("scenes_changed")),
        "issues": _director_issue_rows(record.get("issues")),
        "reason": (
            _sanitize_feed_text(reason, limit=MAX_DIRECTOR_REASON_CHARS)
            if isinstance(reason, str) and reason.strip()
            else None
        ),
        "checked_at": _director_epoch(record.get("checked_at")),
    }


def _feed_approvals(
    content_id: str,
    reader: Callable[[str, str], Mapping[str, Any] | None] | None,
) -> list[dict[str, Any]]:
    """Hai lần chờ duyệt do chính Ops đưa vào; không mở DB của tiến trình khác."""
    waits: list[dict[str, Any]] = []
    for kind in (KIND_SCRIPT, KIND_PACKAGE):
        item: dict[str, Any] = {
            "kind": kind,
            "state": None,
            "sent_at": None,
            "decided_at": None,
            "wait_seconds": None,
        }
        raw: object = None
        if reader is not None:
            try:
                raw = reader(kind, content_id)
            except Exception:  # noqa: BLE001 - dòng thời gian không được làm hỏng nhịp
                raw = None
        if isinstance(raw, Mapping):
            state = raw.get("state")
            if isinstance(state, str) and state.strip():
                item["state"] = _sanitize_feed_text(state, limit=40)
            sent = _feed_epoch(raw.get("sent_at"))
            decided = _feed_epoch(raw.get("decided_at"))
            item["sent_at"] = sent
            item["decided_at"] = decided
            if sent is not None and decided is not None:
                item["wait_seconds"] = max(0.0, decided - sent)
        waits.append(item)
    return waits


# Vai thực hiện theo bước con và theo trạng thái job (T078). Nhãn chuỗi cố định,
# không chứa user id hay tên người; UI tự dịch sang nhãn hiển thị.
_STEP_ACTORS: Mapping[str, str] = {
    STEP_VOICE: "video-factory",
    STEP_MOTION: "video-factory",
    STEP_FRAME_REVIEW: "ops",
    STEP_RENDER_DIRECTOR: "video-factory",
    STEP_RENDER: "video-factory",
    STEP_FACTCHECK: "ops",
    STEP_PACKAGE_QA: "ops",
}
_JOB_ACTORS: Mapping[str, str | None] = {
    NEW: "copywriter",
    TEXT_DONE: "ops",
    SCRIPT_REVIEW: "director",
    RENDERING: "video-factory",
    RENDERED: "ops",
    PACKAGED: "ops",
    PACKAGE_REVIEW: "director",
    QUEUED: "publisher",
    REJECTED: None,
}
_TRANSITION_ACTORS: Mapping[tuple[str | None, str], str] = {
    (None, NEW): "hermes",
    (NEW, TEXT_DONE): "copywriter",
    (NEW, REJECTED): "ops",
    (TEXT_DONE, SCRIPT_REVIEW): "ops",
    (TEXT_DONE, REJECTED): "ops",
    (SCRIPT_REVIEW, RENDERING): "director",
    (SCRIPT_REVIEW, TEXT_DONE): "director",
    (SCRIPT_REVIEW, REJECTED): "director",
    (RENDERING, RENDERED): "video-factory",
    (RENDERING, TEXT_DONE): "ops",
    (RENDERING, REJECTED): "ops",
    (RENDERED, PACKAGED): "ops",
    (RENDERED, TEXT_DONE): "ops",
    (RENDERED, REJECTED): "ops",
    (PACKAGED, PACKAGE_REVIEW): "ops",
    (PACKAGED, TEXT_DONE): "ops",
    (PACKAGED, REJECTED): "ops",
    (PACKAGE_REVIEW, QUEUED): "publisher",
    (PACKAGE_REVIEW, PACKAGED): "ops",
    (PACKAGE_REVIEW, TEXT_DONE): "ops",
    (PACKAGE_REVIEW, REJECTED): "director",
}
_GATE_STEP_OUTCOMES: Mapping[str, str] = {
    STEP_OUTCOME_OK: "passed",
    STEP_OUTCOME_FAILED: "failed",
    STEP_OUTCOME_SKIPPED: "skipped",
}


def _feed_events(events: Sequence[JobEvent]) -> list[dict[str, Any]]:
    """Chuyển ``job_events`` thành các bước kèm số giây của bước liền trước."""
    records: list[dict[str, Any]] = []
    previous: JobEvent | None = None
    for event in events:
        seconds = None
        if previous is not None and event.from_state == previous.to_state:
            seconds = max(0.0, float(event.at) - float(previous.at))
        records.append(
            {
                "id": int(event.id),
                "at": float(event.at),
                "from": event.from_state,
                "to": event.to_state,
                "note": (
                    _sanitize_feed_text(event.note, limit=MAX_FEED_NOTE_CHARS)
                    if event.note
                    else None
                ),
                "seconds": seconds,
                "actor": _TRANSITION_ACTORS.get(
                    (event.from_state, event.to_state), "ops"
                ),
            }
        )
        previous = event
    return records


def _feed_steps(events: Sequence[StepEvent]) -> list[dict[str, Any]]:
    """Bước con đã làm sạch cho tab Steps/Audit; chi tiết lọc lại khi đọc."""
    return [
        {
            "id": int(event.id),
            "at": float(event.at),
            "step": event.step,
            "outcome": event.outcome,
            "attempt": int(event.attempt),
            "detail": (
                _sanitize_feed_text(event.detail, limit=MAX_STEP_DETAIL_CHARS)
                if event.detail
                else None
            ),
            "actor": _STEP_ACTORS.get(event.step, "ops"),
        }
        for event in events
    ]


def _latest_step(
    steps: Sequence[Mapping[str, Any]], step: str
) -> Mapping[str, Any] | None:
    latest: Mapping[str, Any] | None = None
    for item in steps:
        if item.get("step") == step:
            latest = item
    return latest


def _gate_from_step(
    steps: Sequence[Mapping[str, Any]], step: str
) -> dict[str, Any]:
    """Một cổng dựng từ lần quan sát mới nhất của bước; thiếu thì ``recorded: false``."""
    latest = _latest_step(steps, step)
    gate: dict[str, Any] = {
        "recorded": latest is not None,
        "outcome": (
            _GATE_STEP_OUTCOMES.get(str(latest.get("outcome")))
            if latest is not None
            else None
        ),
        "attempt": None if latest is None else latest.get("attempt"),
        "detail": None if latest is None else latest.get("detail"),
        "actor": _STEP_ACTORS.get(step, "ops"),
        "at": None if latest is None else latest.get("at"),
    }
    return gate


def _gate_from_guard(guard: Mapping[str, Any] | None) -> dict[str, Any]:
    """Cổng Brand Guard từ manifest; điểm 1–5, ``passed`` do bước chữ chấm."""
    gate: dict[str, Any] = {
        "recorded": isinstance(guard, Mapping),
        "outcome": None,
        "attempt": None,
        "detail": None,
        "actor": "ops",
        "at": None,
        "score": None,
        "threshold": None,
    }
    if not isinstance(guard, Mapping):
        return gate
    gate["score"] = guard.get("score")
    gate["threshold"] = guard.get("threshold")
    passed = guard.get("passed")
    if isinstance(passed, bool):
        gate["outcome"] = "passed" if passed else "failed"
    else:
        score = guard.get("score")
        threshold = guard.get("threshold")
        if (
            isinstance(score, int)
            and not isinstance(score, bool)
            and isinstance(threshold, int)
            and not isinstance(threshold, bool)
        ):
            gate["outcome"] = "passed" if score >= threshold else "failed"
    return gate


def _gate_from_approval(approval: Mapping[str, Any]) -> dict[str, Any]:
    """Cổng duyệt của Giám đốc từ ``_feed_approvals`` (không có nguyên văn tin nhắn)."""
    state = approval.get("state")
    decided = approval.get("decided_at")
    sent = approval.get("sent_at")
    return {
        "recorded": state is not None,
        "outcome": state,
        "attempt": None,
        "detail": None,
        "actor": "director",
        "at": decided if decided is not None else sent,
        "wait_seconds": approval.get("wait_seconds"),
    }


def _feed_gates(
    steps: Sequence[Mapping[str, Any]],
    brand_guard: Mapping[str, Any] | None,
    approvals: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Sáu cổng của tab Checks: fact check, Brand Guard, frame review, package QA, 2 duyệt."""
    by_kind = {
        str(item.get("kind")): item for item in approvals if item.get("kind")
    }
    return {
        "fact_check": _gate_from_step(steps, STEP_FACTCHECK),
        "brand_guard": _gate_from_guard(brand_guard),
        "frame_review": _gate_from_step(steps, STEP_FRAME_REVIEW),
        "package_qa": _gate_from_step(steps, STEP_PACKAGE_QA),
        "script_approval": _gate_from_approval(
            by_kind.get(KIND_SCRIPT, {"kind": KIND_SCRIPT})
        ),
        "package_approval": _gate_from_approval(
            by_kind.get(KIND_PACKAGE, {"kind": KIND_PACKAGE})
        ),
    }


def _feed_publish(raw: object) -> dict[str, Any]:
    """Link/mã video/thời điểm đăng từ giá trị reader trả về.

    Reader cũ trả chuỗi ``remote_id`` (YouTube: mã video 11 ký tự). Hợp đồng mới cho
    phép mapping ``{link, video_id, published_at, account, remote_id}``; cả hai đều được
    nhận. ``remote_id`` là giá trị cũ dùng cho ``publish_link`` (bằng chứng đã đăng trên
    thẻ Kanban) khi mapping không có ``link`` http(s); nhờ vậy ``runner.py`` trả mapping
    để có ``publishAt`` mà không mất dòng "Published link" của bản cũ. Link chỉ nhận URL
    ``http(s)`` — chuỗi khác (``javascript:``, ``ftp:``) bị bỏ, không đưa lên dashboard.
    """
    result: dict[str, Any] = {
        "link": None,
        "video_id": None,
        "published_at": None,
        "account": None,
        "remote_id": None,
    }
    if isinstance(raw, Mapping):
        link = raw.get("link")
        if isinstance(link, str) and re.match(
            r"^https?://", link.strip(), re.IGNORECASE
        ):
            result["link"] = _sanitize_feed_link(link)
        video = raw.get("video_id", raw.get("videoId"))
        if isinstance(video, str) and video.strip():
            result["video_id"] = _sanitize_feed_link(video, limit=64)
        remote = raw.get("remote_id")
        if isinstance(remote, str) and remote.strip():
            result["remote_id"] = _sanitize_feed_link(remote, limit=64)
        published = _feed_epoch(raw.get("published_at", raw.get("publishAt")))
        result["published_at"] = published
        account = raw.get("account")
        if isinstance(account, str) and account.strip():
            result["account"] = _sanitize_feed_text(account, limit=40)
        return result
    if isinstance(raw, str) and raw.strip():
        text = raw.strip()
        if re.match(r"^https?://", text, re.IGNORECASE):
            result["link"] = _sanitize_feed_link(text)
        else:
            result["video_id"] = _sanitize_feed_link(text, limit=64)
    return result


def _activity_job(
    job: DispatcherJob,
    store: DispatcherStore,
    *,
    max_events: int,
    max_steps: int,
    max_step_attempts: int,
    approval_reader: Callable[[str, str], Mapping[str, Any] | None] | None,
    publish_reader: Callable[[str], object] | None,
    packages_root: str | None,
    manifest_cache: dict[
        str, tuple[tuple[int, int], dict[str, Any] | None]
    ] | None,
) -> dict[str, Any]:
    has_error = bool((job.last_error or "").strip())
    limit = max(0, int(max_events))
    events = _feed_events(store.events(job.content_id, limit=limit + 1))
    truncated = len(events) > limit
    events = events[-limit:] if limit else []
    step_limit = max(0, int(max_steps))
    steps = _feed_steps(
        store.step_events(job.content_id, limit=step_limit + 1)
    )
    steps_truncated = len(steps) > step_limit
    steps = steps[-step_limit:] if step_limit else []
    gate_steps = _feed_steps(store.latest_step_events(job.content_id))
    publish = {
        "link": None,
        "video_id": None,
        "published_at": None,
        "account": None,
        "remote_id": None,
    }
    raw_publish: object = None
    if publish_reader is not None:
        try:
            raw_publish = publish_reader(job.content_id)
        except Exception:  # noqa: BLE001
            raw_publish = None
        publish = _feed_publish(raw_publish)
    publish_link = None
    if isinstance(raw_publish, str) and raw_publish.strip():
        # Giữ nguyên hợp đồng cũ: chuỗi reader trả về chính là "link đăng" đã làm sạch.
        publish_link = _sanitize_feed_link(raw_publish)
    elif publish["link"] is not None:
        publish_link = publish["link"]
    elif publish["remote_id"] is not None:
        # Mapping của runner giữ ``remote_id`` cho dòng "Published link" như hợp đồng
        # chuỗi cũ, còn ``link`` chỉ dành cho URL http(s) thật.
        publish_link = publish["remote_id"]
    brand_guard = _feed_brand_guard(
        packages_root, job.content_id, manifest_cache
    )
    approvals = _feed_approvals(job.content_id, approval_reader)
    return {
        "content_id": job.content_id,
        "card_number": job.card_number,
        "title": _feed_title(job.card_title) or job.content_id,
        "state": job.state,
        "active": job.state not in TERMINAL_STATES,
        "stopped": job.step_attempts >= max_step_attempts,
        "step_attempts": int(job.step_attempts),
        "actor": _JOB_ACTORS.get(job.state),
        "last_error": (
            _sanitize_feed_text(
                _sanitize_error_detail(job.last_error), limit=MAX_ERROR_CHARS
            )
            if has_error
            else None
        ),
        "state_since": store.state_entered_at(
            job.content_id, job.state, job.updated_at
        ),
        "created_at": float(job.created_at),
        "updated_at": float(job.updated_at),
        "script_hash": job.script_hash,
        "package_hash": job.package_hash,
        "brand_guard": brand_guard,
        "director": _feed_director(packages_root, job.content_id),
        "gates": _feed_gates(gate_steps, brand_guard, approvals),
        "approvals": approvals,
        "publish_link": publish_link,
        "videoId": publish["video_id"],
        "publishAt": publish["published_at"],
        "publish_account": publish["account"],
        "steps": steps,
        "steps_truncated": steps_truncated,
        "events": events,
        "events_truncated": truncated,
    }


def _feed_json_bytes(value: object) -> int:
    """Số byte UTF-8 của payload khi ghi đúng như ``_write_json_atomic``."""
    return len(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
    )


def _trim_feed_to_budget(
    payload: dict[str, Any], max_bytes: int
) -> dict[str, Any]:
    """Giữ tệp feed dưới ngân sách byte: cắt bước con/khối Đạo diễn (job cũ trước), rồi sự kiện.

    Job cũ bị cắt trước để job mới — thứ Giám đốc đang xem — giữ đủ chi tiết. Khối
    ``director`` nhỏ nhưng đi cùng bước con của job cũ (cùng là chi tiết của một lượt
    đã xong); hết bước con mới tới sự kiện. Nếu vẫn vượt sau khi bỏ hết (dữ liệu cực
    đoan), bỏ cả job cũ nhất và đặt ``truncated``; nhờ vậy tệp không bao giờ vượt ngân
    sách và plugin không bỏ toàn bộ nguồn vì quá 2 MiB.
    """
    if (
        isinstance(max_bytes, bool)
        or not isinstance(max_bytes, int)
        or max_bytes <= 0
    ):
        raise ValueError("max_bytes phải là số nguyên dương")
    jobs = payload.get("jobs")
    if not isinstance(jobs, list) or not jobs:
        return payload
    size = _feed_json_bytes(payload)
    if size <= max_bytes:
        return payload
    for job in reversed(jobs):  # danh sách xếp job mới trước; cũ nhất ở cuối
        if size <= max_bytes:
            break
        dropped = False
        steps = job.get("steps")
        if isinstance(steps, list) and steps:
            # Trừ dư một chút cho ``steps_truncated`` và dấu ngoặc; cắt dư thì vô hại.
            size -= max(0, _feed_json_bytes(steps) - 48)
            job["steps"] = []
            job["steps_truncated"] = True
            dropped = True
        director = job.get("director")
        if isinstance(director, Mapping):
            size -= max(0, _feed_json_bytes(director) - 40)
            job["director"] = None
            dropped = True
        if not dropped:
            continue
    size = _feed_json_bytes(payload)
    for job in reversed(jobs):
        if size <= max_bytes:
            break
        events = job.get("events")
        if not isinstance(events, list) or not events:
            continue
        size -= max(0, _feed_json_bytes(events) - 48)
        job["events"] = []
        job["events_truncated"] = True
    while _feed_json_bytes(payload) > max_bytes and jobs:
        jobs.pop()
        payload["truncated"] = True
    return payload


def build_activity_feed(
    store: DispatcherStore,
    now: float,
    *,
    window_seconds: float = ACTIVITY_WINDOW_SECONDS,
    max_jobs: int = ACTIVITY_MAX_JOBS,
    max_events: int = ACTIVITY_MAX_EVENTS_PER_JOB,
    max_steps: int = MAX_FEED_STEPS_PER_JOB,
    max_bytes: int = ACTIVITY_FEED_MAX_BYTES,
    max_step_attempts: int = DEFAULT_MAX_STEP_ATTEMPTS,
    approval_reader: Callable[[str, str], Mapping[str, Any] | None] | None = None,
    publish_reader: Callable[[str], object] | None = None,
    packages_root: str | None = None,
    manifest_cache: dict[
        str, tuple[tuple[int, int], dict[str, Any] | None]
    ] | None = None,
) -> dict[str, Any]:
    """Dòng thời gian job cho service phản chiếu Kanban (7 ngày, có giới hạn).

    Dispatcher là **người ghi duy nhất**. Mỗi job còn chạy hoặc kết thúc trong cửa sổ
    thời gian có danh sách sự kiện (id, lúc, từ bước, sang bước, ghi chú đã làm sạch,
    số giây), lần thử, lỗi cuối đã làm sạch, điểm Brand Guard, thời điểm gửi/duyệt của
    hai yêu cầu duyệt và link đăng nếu Ops biết. Không có chat id, đường dẫn tuyệt đối
    hay nguyên văn nội dung Internet.

    **Bản 2** (:data:`ACTIVITY_FEED_VERSION`) là bản 1 cộng thêm, không đổi nghĩa trường
    cũ: mỗi job thêm ``gates`` (sáu cổng), ``steps`` (bước con voice/motion/frame_review/
    render_director/render/factcheck/package_qa, tối đa 40, ``steps_truncated`` khi cắt),
    ``script_hash``, ``package_hash``, ``actor`` (vai đang giữ job), ``videoId``,
    ``publishAt``, ``publish_account`` và ``director`` (kết quả Đạo diễn dựng, T084);
    mỗi sự kiện chuyển trạng thái thêm ``actor``. Reader cũ bỏ qua trường lạ; reader
    kiểm tra phiên bản bằng ``>= 1`` (kanban-mirror, plugin) đọc được cả bản 1 và 2, nên
    Ops nâng version không phải chờ service khác.

    Tệp luôn nằm dưới ``max_bytes`` (mặc định :data:`ACTIVITY_FEED_MAX_BYTES`): quá
    ngân sách thì cắt bước con của job cũ trước, rồi sự kiện, cuối cùng bỏ job cũ —
    plugin bỏ **toàn bộ** nguồn khi tệp vượt 2 MiB.
    """
    moment = float(now)
    cutoff = moment - max(0.0, float(window_seconds))
    selected = [
        job
        for job in store.list_jobs()
        if job.state not in TERMINAL_STATES or float(job.updated_at) >= cutoff
    ]
    selected.sort(key=lambda item: (-float(item.updated_at), item.content_id))
    truncated = len(selected) > max_jobs
    jobs = [
        _activity_job(
            job,
            store,
            max_events=max_events,
            max_steps=max_steps,
            max_step_attempts=max_step_attempts,
            approval_reader=approval_reader,
            publish_reader=publish_reader,
            packages_root=packages_root,
            manifest_cache=manifest_cache,
        )
        for job in selected[:max_jobs]
    ]
    payload = {
        "version": ACTIVITY_FEED_VERSION,
        "generated_at": moment,
        "window_seconds": float(window_seconds),
        "truncated": truncated,
        "jobs": jobs,
    }
    return _trim_feed_to_budget(payload, max_bytes)


def _write_json_atomic(path: str, payload: Mapping[str, Any], *, prefix: str) -> None:
    """Ghi JSON nguyên tử: tệp tạm cùng thư mục rồi ``os.replace``.

    Người đọc không bao giờ thấy JSON dở dang, kể cả khi Ops bị dừng giữa lúc ghi.
    """
    target = os.fspath(path)
    directory = os.path.dirname(target) or "."
    os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, 0o644)
        os.replace(temp_path, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp_path)
        raise


def write_status_snapshot(path: str, payload: Mapping[str, Any]) -> None:
    """Ghi bản trạng thái nguyên tử cho ops-mcp."""
    _write_json_atomic(path, payload, prefix=".dispatcher-status-")


def write_activity_feed(path: str, payload: Mapping[str, Any]) -> None:
    """Ghi dòng thời gian nguyên tử cho service phản chiếu Kanban."""
    _write_json_atomic(path, payload, prefix=".dispatcher-activity-")


class InlineExecutor:
    """Chạy bước ngay trong lượt gọi; dùng cho test và lúc tắt chạy nền."""

    def submit(self, function: Callable[[], object]) -> None:
        function()


class ThreadExecutor:
    """Chạy bước trong thread nền để vòng 10 giây của Ops không bị giữ lâu."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def submit(self, function: Callable[[], object]) -> None:
        thread = threading.Thread(
            target=function, name="ops-dispatcher", daemon=True
        )
        with self._lock:
            self._thread = thread
        thread.start()

    def join(self, timeout: float | None = None) -> bool:
        """Chờ thread hiện tại; trả ``False`` nếu nó vẫn còn chạy sau ``timeout``."""
        with self._lock:
            thread = self._thread
        if thread is None:
            return True
        thread.join(timeout)
        return not thread.is_alive()


class Dispatcher:
    """Máy trạng thái job; mọi phụ thuộc ngoài đều được tiêm."""

    def __init__(
        self,
        settings: DispatcherSettings,
        store: DispatcherStore,
        *,
        cards: CardSource,
        updater: CardUpdater,
        text: TextStep,
        render: RenderStep,
        package_step: PackageStep,
        approvals: ApprovalChannel,
        parse_card: Callable[[ContentCard], CardBrief] | None = None,
        script_digest_of: Callable[[str], str | None] | None = None,
        approval_reader: Callable[[str, str], Mapping[str, Any] | None]
        | None = None,
        publish_reader: Callable[[str], object] | None = None,
        max_total_seconds: Callable[[str], float | None] | None = None,
        notifier: Callable[[str], object] | None = None,
        executor: object | None = None,
        clock: Callable[[], float] = time.time,
        close_timeout: float = 60.0,
    ) -> None:
        if not isinstance(settings, DispatcherSettings):
            raise TypeError("settings phải là DispatcherSettings")
        if not isinstance(store, DispatcherStore):
            raise TypeError("store phải là DispatcherStore")
        if not callable(clock):
            raise TypeError("clock phải là hàm gọi được")
        if close_timeout <= 0:
            raise ValueError("close_timeout phải > 0")
        self._settings = settings
        self._store = store
        self._cards = cards
        self._updater = updater
        self._text = text
        self._render = render
        self._package = package_step
        self._approvals = approvals
        self._parse_card = parse_card or parse_card_brief
        self._script_digest_of = script_digest_of
        self._approval_reader = approval_reader
        self._publish_reader = publish_reader
        self._max_total_seconds = max_total_seconds
        self._notifier = notifier
        self._executor = executor
        self._clock = clock
        self._close_timeout = float(close_timeout)
        self._manifest_cache: dict[
            str, tuple[tuple[int, int], dict[str, Any] | None]
        ] = {}
        self._activity_written_at: float | None = None
        self._lock = threading.RLock()
        self._busy = False
        self._stopping = False
        self._log = logging.getLogger(__name__)

    def __repr__(self) -> str:
        return (
            f"Dispatcher(repo={self._settings.repo!r},"
            f" interval_seconds={self._settings.interval_seconds!r})"
        )

    def close(self) -> None:
        """Dừng giữa các bước, chờ bước đang chạy rồi mới đóng SQLite.

        Không đóng store khi bước vẫn còn chạy sau ``close_timeout`` (mặc định 60
        giây): đóng SQLite dưới chân bước đang chạy sẽ làm mất kết quả. Lần gọi
        ``close`` sau (sau khi bước xong) sẽ đóng thật.
        """
        self._stopping = True
        join = getattr(self._executor, "join", None)
        if callable(join):
            finished = join(self._close_timeout)
            if finished is False or self._busy:
                self._log.warning(
                    "Dispatcher: bước đang chạy chưa xong sau %.0f giây;"
                    " chưa đóng SQLite",
                    self._close_timeout,
                )
                return
        self._store.close()

    # ------------------------------------------------------------------ vòng

    def tick(self, now: float | None = None) -> list[str]:
        """Một nhịp dispatcher; trả danh sách sự kiện ngắn (cho test/log).

        Nhịp bị chặn bởi ``interval_seconds`` (60–120). Với executor nền, hàm trả ngay;
        không chạy hai lượt chồng nhau. Mọi lỗi bước được ghi vào job và báo thẻ, không
        làm hỏng vòng lặp Ops.
        """
        moment = self._clock() if now is None else float(now)
        with self._lock:
            if self._busy:
                # Bước dài đang chạy: vẫn làm mới bản trạng thái để tool MCP không
                # báo "Ops chưa cập nhật" nhầm trong lúc dựng/đóng gói.
                self._write_status_snapshot(moment)
                return []
            last = self._store.last_tick()
            if last is not None and moment - last < self._settings.interval_seconds:
                return []
            self._store.set_last_tick(moment)
            if self._executor is None:
                return self._tick_once(moment)
            self._busy = True

        def run() -> None:
            try:
                self._tick_once(moment)
            except Exception as exc:
                # Chỉ ghi tên loại lỗi: thông điệp có thể chứa URL nội bộ hoặc token.
                self._log.error(
                    "Dispatcher: nhịp nền lỗi %s; bỏ lượt này", type(exc).__name__
                )
            finally:
                with self._lock:
                    self._busy = False

        try:
            self._executor.submit(run)  # type: ignore[attr-defined]
        except Exception:
            with self._lock:
                self._busy = False
            raise
        return []

    def _tick_once(self, now: float) -> list[str]:
        events: list[str] = []
        try:
            if self._stopping:
                return events
            try:
                self._discover(now, events)
            except Exception:
                # Không log chi tiết: thông điệp mạng có thể chứa URL nội bộ.
                self._log.warning("Dispatcher: không đọc được thẻ Ready; bỏ lượt này")
            if self._stopping:
                return events
            self._reject_closed_cards(now, events)
            self._settle_reviews(now, events)
            if self._stopping:
                return events
            failed_render = self._advance_render_checks(now, events)
            # Lỗi dựng của một job chỉ chặn ghi yêu cầu mới cho chính job đó trong lượt này;
            # job khác vẫn chạy bước của mình.
            self._advance_one_work_step(now, events, skip=failed_render)
            if self._stopping:
                return events
            self._sync_cards(now)
            self._alert_blocked(now)
            return events
        finally:
            # Bản trạng thái cho ops-mcp được làm mới mỗi nhịp, kể cả khi một bước lỗi;
            # lỗi ghi tệp chỉ là cảnh báo, không làm hỏng vòng Ops.
            self._write_status_snapshot(now)

    def _write_status_snapshot(self, now: float) -> None:
        path = self._settings.status_file
        if path:
            try:
                payload = build_status_snapshot(
                    self._store,
                    now,
                    max_step_attempts=self._settings.max_step_attempts,
                )
                write_status_snapshot(path, payload)
            except Exception:
                self._log.warning(
                    "Dispatcher: không ghi được bản trạng thái %s; thử lượt sau",
                    path,
                )
        activity_path = self._settings.activity_file
        if not activity_path:
            return
        if (
            self._activity_written_at is not None
            and 0
            <= float(now) - self._activity_written_at
            < ACTIVITY_MIN_INTERVAL_SECONDS
        ):
            return
        try:
            feed = build_activity_feed(
                self._store,
                now,
                max_step_attempts=self._settings.max_step_attempts,
                approval_reader=self._approval_reader,
                publish_reader=self._publish_reader,
                packages_root=self._settings.packages_root,
                manifest_cache=self._manifest_cache,
            )
            write_activity_feed(activity_path, feed)
            self._activity_written_at = float(now)
        except Exception:
            self._log.warning(
                "Dispatcher: không ghi được dòng thời gian %s; thử lượt sau",
                activity_path,
            )

    # ------------------------------------------------------------------ nhận thẻ

    def _discover(self, now: float, events: list[str]) -> None:
        for card in self._cards.ready_cards():
            if not isinstance(card, ContentCard):
                continue
            try:
                parsed = self._parse_card(card)
            except Exception as exc:
                problem = f"🔴 Không đọc được brief trên thẻ: {_error_text(exc)}"
                if self._report_card_problem(card, problem, now):
                    events.append(f"card {card.number}: brief lỗi")
                continue
            existing = self._store.get_by_card(card.number)
            if existing is None:
                scope = card_scope_problem(card, self._max_total_seconds)
                if scope:
                    # Chặn trước khi tạo job: không có bước chữ/LLM nào được chạy.
                    if self._report_card_problem(card, f"🔴 {scope}", now):
                        events.append(f"card {card.number}: ngoài năng lực")
                    continue
            self._store.clear_card_problem(card.number)
            job = existing or self._store.create(
                content_id=parsed.content_id,
                card_number=card.number,
                now=now,
            )
            title = _card_title(card.title)
            if title and job.card_title != title:
                with contextlib.suppress(sqlite3.Error):
                    self._store.set_card_title(job.content_id, title)
            if job.card_number != card.number:
                problem = (
                    f"🔴 content_id {parsed.content_id} đã thuộc thẻ"
                    f" #{job.card_number}; không tạo job trùng."
                )
                self._report_card_problem(card, problem, now)
                continue
            if job.content_id != parsed.content_id:
                problem = (
                    f"🔴 thẻ #{card.number} đang gắn content_id"
                    f" {job.content_id}; không đổi sang {parsed.content_id}."
                )
                self._report_card_problem(card, problem, now)
                continue
            if existing is None:
                events.append(f"card {card.number}: nhận {parsed.content_id}")
            else:
                self._resume_if_stopped(existing, now)

    def _resume_if_stopped(self, job: DispatcherJob, now: float) -> None:
        """Thẻ được đánh dấu Ready lại sau khi hết lượt thử: mở lại đúng bước đó.

        Chỉ áp dụng cho job đã chạm ``max_step_attempts``; job đang chờ bình thường
        không bị ảnh hưởng. Bước hiện tại và mọi kết quả đã ghi vẫn giữ nguyên.
        """
        if job.step_attempts < self._settings.max_step_attempts:
            return
        if self._store.update(
            job.content_id,
            expected_state=job.state,
            now=now,
            last_error=None,
            alert_marker=None,
            step_attempts=0,
            step_key=None,
            next_attempt_at=None,
        ):
            self._log.info(
                "Dispatcher: thẻ #%s được đánh dấu Ready lại; tiếp tục %s",
                job.card_number,
                job.content_id,
            )

    # ------------------------------------------------------------------ duyệt

    def _reject_closed_cards(self, now: float, events: list[str]) -> None:
        """Thẻ đã đóng thì dừng job trước khi duyệt/gọi model/đóng gói/xếp hàng."""
        for job in self._store.active_jobs():
            if self._stopping:
                break
            try:
                card = self._card_for(job)
            except Exception:
                continue
            if card.closed:
                self._reject(job, "Thẻ đã đóng", now, events)

    def _settle_reviews(self, now: float, events: list[str]) -> None:
        for job in self._store.active_jobs():
            if self._stopping:
                break
            if job.state == SCRIPT_REVIEW:
                readable, status = self._approval_status(
                    self._approvals.script_status,
                    job.script_request,
                    job.script_hash,
                )
                if not readable:
                    continue
                if self._step_blocked(job, "script:check", now):
                    continue
                if self._script_review_invalidated(job, status, now, events):
                    continue
                if self._step_blocked(job, "approve:script", now):
                    continue
                if status == "approved":
                    current = self._current_script_digest(job.content_id)
                    if current is None:
                        if self._script_digest_of is not None:
                            self._hold(
                                job,
                                "kiểm tra kịch bản",
                                StepError(
                                    "không đọc được digest kịch bản hiện tại"
                                ),
                                now,
                                step_key="script:check",
                            )
                            continue
                    elif job.script_hash and current != job.script_hash:
                        # Không chốt manifest cho bản chưa được duyệt.
                        self._reset_script_review(job, now, events, current)
                        continue
                    try:
                        self._render.approve_script(job.content_id)
                    except Exception as exc:
                        self._hold(
                            job,
                            "chốt duyệt kịch bản",
                            exc,
                            now,
                            step_key="approve:script",
                        )
                        continue
                    if self._store.update(
                        job.content_id,
                        expected_state=SCRIPT_REVIEW,
                        new_state=RENDERING,
                        now=now,
                        last_error=None,
                        step_attempts=0,
                        step_key=None,
                        next_attempt_at=None,
                    ):
                        events.append(f"{job.content_id}: duyệt kịch bản")
                elif status == "rejected":
                    self._reject(
                        job,
                        "Giám đốc đã từ chối kịch bản trên Telegram.",
                        now,
                        events,
                    )
            elif job.state == PACKAGE_REVIEW:
                readable, status = self._approval_status(
                    self._approvals.package_status,
                    job.package_request,
                    job.package_hash,
                )
                if not readable:
                    continue
                if self._step_blocked(job, "package:check", now):
                    continue
                if self._package_review_invalidated(job, status, now, events):
                    continue
                if status == "approved":
                    script_digest = self._current_script_digest(job.content_id)
                    if script_digest is None:
                        if self._script_digest_of is not None:
                            self._hold(
                                job,
                                "kiểm tra kịch bản",
                                StepError(
                                    "không đọc được digest kịch bản hiện tại"
                                ),
                                now,
                                step_key="script:check",
                            )
                            continue
                    elif job.script_hash and script_digest != job.script_hash:
                        self._reset_after_script_change(
                            job, script_digest, now, events
                        )
                        continue
                    fingerprint = self._package_fingerprint(job.content_id)
                    current = self._current_package_hash(job)
                    if current is None:
                        self._hold(
                            job,
                            "kiểm tra gói",
                            StepError("không tính được hash gói hiện tại"),
                            now,
                            step_key="package:check",
                        )
                        continue
                    if current != job.package_hash:
                        # Gói đổi sau khi bấm ✅: chưa xếp hàng, duyệt lại bản mới.
                        self._reset_package_request(
                            job,
                            now,
                            events,
                            current,
                            fingerprint,
                            reason=PACKAGE_RESET_PACKAGE_CHANGED,
                        )
                        continue
                    if self._store.update(
                        job.content_id,
                        expected_state=PACKAGE_REVIEW,
                        new_state=QUEUED,
                        now=now,
                        last_error=None,
                        step_attempts=0,
                        step_key=None,
                        next_attempt_at=None,
                    ):
                        events.append(f"{job.content_id}: duyệt gói → queued")
                elif status == "rejected":
                    self._reject(
                        job,
                        "Giám đốc đã từ chối gói trên Telegram; không xếp hàng đăng.",
                        now,
                        events,
                    )

    def _script_review_invalidated(
        self,
        job: DispatcherJob,
        status: str | None,
        now: float,
        events: list[str],
    ) -> bool:
        """Phát hiện yêu cầu duyệt kịch bản không còn dùng được; về ``text_done``.

        Yêu cầu đã hết hiệu lực, mất bản ghi (DB duyệt bị tạo lại), hoặc không có
        quyết định khớp digest của job thì hủy yêu cầu cũ và để bước sau gửi yêu cầu
        mới ghim digest hiện tại. Lỗi đọc tạm thời không vào đây.
        """
        if status == "expired":
            return self._reset_script_review(
                job,
                now,
                events,
                director_resend=self._director_resend(job.script_request),
            )
        if status is None and job.script_request:
            return self._reset_script_review(job, now, events)
        if status != "pending":
            return False
        current = self._current_script_digest(job.content_id)
        if current is None:
            self._hold(
                job,
                "kiểm tra kịch bản",
                StepError("không đọc được digest kịch bản hiện tại"),
                now,
                step_key="script:check",
            )
            return True
        if current == job.script_hash:
            self._clear_step_hold(job, now)
            return False
        return self._reset_script_review(job, now, events, current)

    def _reset_after_script_change(
        self,
        job: DispatcherJob,
        script_hash: str,
        now: float,
        events: list[str],
    ) -> bool:
        """Kịch bản đổi sau khi đã dựng/đóng gói: bỏ kết quả cũ, duyệt lại từ đầu.

        Hủy yêu cầu script/package còn chờ (để nút cũ không xếp hàng đăng), bỏ
        ``render.request``/kết quả dựng cũ và đưa job về ``text_done`` với digest mới.
        """
        try:
            self._approvals.expire(job.script_request)
            self._approvals.expire(job.package_request)
            self._render.reset(job.content_id)
        except Exception as exc:
            self._hold(
                job,
                "hết hiệu lực yêu cầu duyệt",
                exc,
                now,
                step_key=self._work_step_key(job),
            )
            return True
        if not self._store.update(
            job.content_id,
            expected_state=job.state,
            new_state=TEXT_DONE,
            now=now,
            script_hash=script_hash,
            script_summary=self._current_script_summary(
                job.content_id, job.script_summary
            ),
            script_request=None,
            package_request=None,
            package_hash=None,
            render_token=None,
            render_requested_at=None,
            last_error=None,
            step_attempts=0,
            step_key=None,
            next_attempt_at=None,
        ):
            return True
        events.append(f"{job.content_id}: kịch bản đổi sau khi dựng; duyệt lại")
        self._comment_card(
            job,
            "Kịch bản đã đổi sau khi dựng; gửi yêu cầu duyệt mới.",
            TEXT_DONE,
        )
        return True

    def _reset_script_review(
        self,
        job: DispatcherJob,
        now: float,
        events: list[str],
        script_hash: str | None = None,
        *,
        director_resend: bool = False,
    ) -> bool:
        """Hủy yêu cầu duyệt kịch bản cũ và đưa job về ``text_done`` với digest hiện tại.

        ``director_resend`` chọn câu event/bình luận riêng khi Giám đốc chủ động xin
        gửi lại; các lý do khác giữ câu "không còn hiệu lực" như trước.
        """
        if script_hash is None:
            script_hash = self._current_script_digest(job.content_id)
        if script_hash is None:
            self._hold(
                job,
                "kiểm tra kịch bản",
                StepError("không đọc được digest kịch bản hiện tại"),
                now,
                step_key="script:check",
            )
            return True
        try:
            self._approvals.expire(job.script_request)
            self._render.reset(job.content_id)
        except Exception as exc:
            self._hold(
                job,
                "hết hiệu lực yêu cầu duyệt kịch bản",
                exc,
                now,
                step_key="script:check",
            )
            return True
        if not self._store.update(
            job.content_id,
            expected_state=SCRIPT_REVIEW,
            new_state=TEXT_DONE,
            now=now,
            script_hash=script_hash,
            script_summary=self._current_script_summary(
                job.content_id, job.script_summary
            ),
            script_request=None,
            render_token=None,
            render_requested_at=None,
            last_error=None,
            step_attempts=0,
            step_key=None,
            next_attempt_at=None,
        ):
            return True
        event_text = (
            DIRECTOR_RESEND_EVENT
            if director_resend
            else "yêu cầu duyệt kịch bản không còn hiệu lực; duyệt lại"
        )
        events.append(f"{job.content_id}: {event_text}")
        self._comment_card(
            job,
            (
                DIRECTOR_RESEND_COMMENT
                if director_resend
                else "Yêu cầu duyệt kịch bản không còn hiệu lực;"
                " gửi yêu cầu duyệt mới."
            ),
            TEXT_DONE,
        )
        return True

    def _current_script_digest(self, content_id: str) -> str | None:
        """Digest ``script.yaml`` hiện tại; ``None`` khi không đọc được."""
        if self._script_digest_of is not None:
            try:
                return self._script_digest_of(content_id)
            except Exception:
                return None
        return _script_digest(self._settings.packages_root, content_id)

    def _package_review_invalidated(
        self,
        job: DispatcherJob,
        status: str | None,
        now: float,
        events: list[str],
    ) -> bool:
        """Phát hiện yêu cầu duyệt gói không còn dùng được; đưa job về ``packaged``.

        Gói đổi trong lúc chờ (cùng logic hash của T021/``package.py``), danh sách
        ``targets`` đổi trong lúc chờ (hash không đổi khi chỉ đích đổi), yêu cầu đã hết
        hiệu lực, hoặc yêu cầu đã lưu không có quyết định khớp hash của job (lệch hash do
        gói đổi giữa bước đóng gói và bước gửi duyệt, hoặc mất bản ghi) thì hủy yêu cầu
        cũ, ghi hash mới và để bước sau gửi yêu cầu mới. Lỗi đọc tạm thời không vào đây.
        """
        if status == "expired":
            return self._reset_package_request(
                job,
                now,
                events,
                reason=(
                    PACKAGE_RESET_DIRECTOR_RESEND
                    if self._director_resend(job.package_request)
                    else PACKAGE_RESET_REQUEST_EXPIRED
                ),
            )
        if status is None and job.package_request:
            return self._reset_package_request(
                job, now, events, reason=PACKAGE_RESET_REQUEST_MISSING
            )
        if status != "pending":
            return False
        if self._package_request_needs_video(job):
            # Yêu cầu tạo trước bản có video: Giám đốc chưa xem video nên không thể
            # duyệt yêu cầu này; expire và về packaged để gửi yêu cầu mới kèm video.
            return self._reset_package_request(
                job, now, events, reason=PACKAGE_RESET_NEEDS_VIDEO
            )
        fingerprint = self._package_fingerprint(job.content_id)
        current = self._current_package_hash(job)
        if current is None:
            self._hold(
                job,
                "kiểm tra gói",
                StepError("không tính được hash gói hiện tại"),
                now,
                step_key="package:check",
            )
            return True
        if current == job.package_hash:
            if self._package_targets_changed(job):
                return self._reset_package_request(
                    job,
                    now,
                    events,
                    current,
                    fingerprint,
                    reason=PACKAGE_RESET_TARGETS_CHANGED,
                )
            self._clear_step_hold(job, now)
            return False
        return self._reset_package_request(
            job,
            now,
            events,
            current,
            fingerprint,
            reason=PACKAGE_RESET_PACKAGE_CHANGED,
        )

    def _director_resend(self, short_id: str | None) -> bool:
        """Yêu cầu vừa hết hiệu lực vì Giám đốc xin gửi lại (không phải gói đổi)."""
        if not isinstance(short_id, str) or not short_id.strip():
            return False
        reader = getattr(self._approvals, "expire_reason", None)
        if not callable(reader):
            return False
        try:
            return reader(short_id) == PACKAGE_RESET_DIRECTOR_RESEND
        except Exception:
            self._log.debug(
                "Dispatcher: không đọc được lý do hết hiệu lực của yêu cầu duyệt",
                exc_info=True,
            )
            return False

    def _package_request_needs_video(self, job: DispatcherJob) -> bool:
        """Yêu cầu đang chờ là gói video nhưng chưa có tin video (tạo trước bản này)."""
        if not job.package_request:
            return False
        reader = getattr(self._approvals, "needs_video_preview", None)
        if not callable(reader):
            return False
        try:
            return bool(reader(job.package_request))
        except Exception:
            self._log.debug(
                "Dispatcher: không đọc được trạng thái video của yêu cầu duyệt gói",
                exc_info=True,
            )
            return False

    def _package_targets_changed(self, job: DispatcherJob) -> bool:
        """``targets`` hiện tại khác danh sách đã ghim trong yêu cầu duyệt gói.

        ``package_hash`` chỉ tính từ ``files`` nên đổi mỗi ``targets`` không làm hash
        đổi; nếu không so đích, ✅ sẽ bị T021 từ chối mãi mà không có đường gửi yêu cầu
        mới. Kênh duyệt cũ không báo được danh sách đã ghim thì trả ``False`` để giữ
        hành vi chỉ-so-hash (không chặn job).
        """
        pinned = self._pinned_package_targets(job.package_request)
        if not pinned:
            return False
        current = self._current_package_targets(job.content_id)
        if current is None:
            return False
        return current != pinned

    def _pinned_package_targets(
        self, short_id: str | None
    ) -> tuple[str, ...] | None:
        """Đọc ``targets`` đã ghim của yêu cầu; ``None`` khi không rõ/không hỗ trợ."""
        if not isinstance(short_id, str) or not short_id.strip():
            return None
        reader = getattr(self._approvals, "pinned_targets", None)
        if not callable(reader):
            return None
        try:
            pinned = reader(short_id)
        except Exception:
            self._log.debug(
                "Dispatcher: không đọc được targets đã ghim của yêu cầu duyệt gói",
                exc_info=True,
            )
            return None
        if not isinstance(pinned, (tuple, list)):
            return None
        values = tuple(
            target for target in pinned if isinstance(target, str) and target.strip()
        )
        return values or None

    def _current_package_targets(self, content_id: str) -> tuple[str, ...] | None:
        """``targets`` hiện tại của manifest; ``None`` khi không đọc được manifest."""
        try:
            manifest = package.read_manifest(self._settings.packages_root, content_id)
        except Exception:
            return None
        targets = manifest.get("targets")
        if not isinstance(targets, list):
            return ()
        return tuple(
            target for target in targets if isinstance(target, str) and target.strip()
        )

    def _reset_package_request(
        self,
        job: DispatcherJob,
        now: float,
        events: list[str],
        current: str | None = None,
        fingerprint: str | None = None,
        *,
        reason: str,
    ) -> bool:
        """Hủy yêu cầu duyệt gói cũ và về ``packaged`` với hash hiện tại.

        ``reason`` là một trong các hằng ``PACKAGE_RESET_*`` do nơi gọi xác định;
        thẻ và event nêu đúng nguyên nhân thay vì luôn báo gói đổi.
        """
        if fingerprint is None:
            fingerprint = self._package_fingerprint(job.content_id)
        if current is None:
            current = self._current_package_hash(job)
        if current is None:
            self._hold(
                job,
                "kiểm tra gói",
                StepError("không tính được hash gói hiện tại"),
                now,
                step_key="package:check",
            )
            return True
        try:
            self._approvals.expire(job.package_request)
        except Exception as exc:
            self._hold(
                job,
                "hết hiệu lực yêu cầu duyệt gói",
                exc,
                now,
                step_key="package:check",
            )
            return True
        if not self._store.update(
            job.content_id,
            expected_state=PACKAGE_REVIEW,
            new_state=PACKAGED,
            now=now,
            package_hash=current,
            package_fingerprint=fingerprint,
            package_request=None,
            last_error=None,
            step_attempts=0,
            step_key=None,
            next_attempt_at=None,
        ):
            return True
        event_text, comment = _PACKAGE_RESET_MESSAGES[reason]
        events.append(f"{job.content_id}: {event_text}")
        self._comment_card(job, comment, PACKAGED)
        return True

    def _current_package_hash(self, job: DispatcherJob) -> str | None:
        """Hash gói hiện tại; dùng lại hash đã lưu khi fingerprint chưa đổi.

        Fingerprint chỉ gồm size + mtime_ns của manifest và các file được khai, nên
        mỗi nhịp không phải đọc lại toàn bộ ``video.mp4``. Khi file đổi (kể cả đổi
        nội dung giữ nguyên kích thước, vì mtime đổi) mới tính hash thật. Cặp
        (hash, fingerprint) chỉ được ghim khi fingerprint chụp **trước** lần đọc hash,
        nên file đổi trong lúc tính hash làm fingerprint lệch ở nhịp sau và buộc tính
        lại thay vì ghép hash cũ với gói mới.
        """
        fingerprint = self._package_fingerprint(job.content_id)
        if (
            fingerprint is not None
            and job.package_fingerprint == fingerprint
            and job.package_hash
        ):
            return job.package_hash
        return self._package_hash_from_disk(job.content_id)

    def _package_hash_from_disk(self, content_id: str) -> str | None:
        """Đọc hash gói thẳng từ đĩa (bỏ qua cache); ``None`` khi không tính được."""
        try:
            return package.current_hash_of(content_id, self._settings.packages_root)
        except Exception:
            return None

    def _package_fingerprint(self, content_id: str) -> str | None:
        """Fingerprint rẻ của gói: manifest + size/mtime_ns các file đã khai."""
        base = package.packages_root(self._settings.packages_root) / content_id
        try:
            manifest = package.read_manifest(self._settings.packages_root, content_id)
        except Exception:
            return None
        files = manifest.get("files")
        if not isinstance(files, Mapping):
            return None
        parts = [f"hash:{manifest.get('package_hash')}"]
        for name in sorted(files):
            try:
                info = (base / name).stat()
            except OSError:
                return None
            parts.append(f"{name}:{info.st_size}:{info.st_mtime_ns}")
        try:
            manifest_info = (base / package.MANIFEST_NAME).stat()
        except OSError:
            return None
        parts.append(
            f"manifest:{manifest_info.st_size}:{manifest_info.st_mtime_ns}"
        )
        return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()

    def _approval_status(
        self,
        lookup: Callable[[str, str], str | None],
        short_id: str | None,
        expected_hash: str | None,
    ) -> tuple[bool, str | None]:
        """Đọc quyết định của đúng yêu cầu đã lưu trên job.

        Mã ngắn hoặc hash thiếu/lệch nghĩa là **chưa có quyết định** cho vòng đời này:
        yêu cầu đã ✅ ở vòng đời khác (DB trạng thái tạo lại, post tay cùng content_id)
        không được tiến job. Trả ``(False, None)`` khi **không đọc được** (lỗi tạm thời)
        để nơi gọi thử lại thay vì coi yêu cầu là không hợp lệ.
        """
        if not isinstance(short_id, str) or not short_id:
            return True, None
        if not isinstance(expected_hash, str) or not expected_hash:
            return True, None
        try:
            return True, lookup(short_id, expected_hash)
        except Exception:
            self._log.warning(
                "Dispatcher: không đọc được quyết định duyệt của %s; thử lượt sau",
                short_id,
            )
            return False, None

    def _reject(
        self,
        job: DispatcherJob,
        reason: str,
        now: float,
        events: list[str],
    ) -> None:
        try:
            self._approvals.expire(job.script_request)
            self._approvals.expire(job.package_request)
        except Exception as exc:
            # Chưa vô hiệu hóa được nút cũ thì chưa chốt rejected: thử lại lượt sau.
            self._hold(
                job,
                "hết hiệu lực yêu cầu duyệt",
                exc,
                now,
                step_key="reject",
            )
            return
        if self._store.update(
            job.content_id,
            expected_state=job.state,
            new_state=REJECTED,
            now=now,
            reason=reason,
            last_error=None,
            step_attempts=0,
            step_key=None,
            next_attempt_at=None,
        ):
            events.append(f"{job.content_id}: bị từ chối")

    # ------------------------------------------------------------------ dựng

    def _advance_render_checks(self, now: float, events: list[str]) -> set[str]:
        """Theo dõi yêu cầu dựng; trả ``content_id`` của các job bị lỗi trong lượt này.

        ``pending`` là trạng thái bình thường: job giữ nguyên nhãn đang làm và không bị
        báo 🔴, trừ khi đã chờ quá ``render_timeout_seconds``. Chỉ lỗi đọc trạng thái,
        ``failed`` hoặc trạng thái lạ mới là lỗi; khi đó job được giữ và không xin dựng
        lại trong cùng lượt.
        """
        failed: set[str] = set()
        for job in self._store.active_jobs():
            if self._stopping:
                break
            if job.state != RENDERING or not job.render_token:
                continue
            if self._step_blocked(job, "render", now):
                continue
            try:
                status = self._render.status(job.content_id, job.render_token)
            except Exception as exc:
                self._hold(job, "dựng", exc, now, step_key="render")
                failed.add(job.content_id)
                continue
            if status.state == "done":
                actual = self._current_script_digest(job.content_id)
                if actual is None:
                    if self._script_digest_of is not None:
                        self._hold(
                            job,
                            "dựng",
                            StepError("không đọc được digest kịch bản hiện tại"),
                            now,
                            step_key="render",
                        )
                        failed.add(job.content_id)
                        continue
                elif job.script_hash and actual != job.script_hash:
                    # Video dựng từ bản chưa được duyệt: bỏ kết quả, duyệt lại.
                    try:
                        self._reset_script_request(job, actual, now, events)
                    except Exception as exc:
                        self._hold(
                            job, "dựng", exc, now, step_key="render"
                        )
                        failed.add(job.content_id)
                    continue
                if self._store.update(
                    job.content_id,
                    expected_state=RENDERING,
                    new_state=RENDERED,
                    now=now,
                    last_error=None,
                    step_attempts=0,
                    step_key=None,
                    next_attempt_at=None,
                ):
                    events.append(f"{job.content_id}: dựng xong")
                    requested_at = job.render_requested_at or job.updated_at
                    self._log.info(
                        "Dispatcher: %s dựng video xong sau %.1f giây"
                        " (%s → %s)",
                        job.content_id,
                        max(0.0, now - requested_at),
                        RENDERING,
                        RENDERED,
                    )
            elif status.state == "failed":
                if status.reason == "too_long":
                    # Giọng thật vượt giới hạn định dạng: viết lại kịch bản, không thử
                    # lại TTS của cùng bản đã duyệt (sẽ luôn dài như cũ).
                    self._voice_too_long(job, status, now, events)
                    failed.add(job.content_id)
                    continue
                if status.reason == "script_changed":
                    actual = self._current_script_digest(job.content_id)
                    if actual is not None and actual != job.script_hash:
                        try:
                            self._reset_script_request(job, actual, now, events)
                        except Exception as exc:
                            self._hold(
                                job, "dựng", exc, now, step_key="render"
                            )
                        failed.add(job.content_id)
                        continue
                # Giữ bước hiện tại và xoá token để lượt sau ghi yêu cầu dựng mới.
                self._store.update(
                    job.content_id,
                    expected_state=RENDERING,
                    now=now,
                    render_token=None,
                    render_requested_at=None,
                )
                self._hold(
                    job,
                    "dựng",
                    StepError(status.detail or "video-factory báo lỗi"),
                    now,
                    step_key="render",
                )
                failed.add(job.content_id)
            elif status.state == "pending":
                # Yêu cầu mới đang chạy: xóa lỗi dựng cũ (kể cả khóa của bản trước)
                # nhưng giữ bộ đếm để job lỗi lặp lại vẫn dừng đúng hạn.
                if job.step_key in ("render:status", "render:done"):
                    self._store.update(
                        job.content_id,
                        expected_state=RENDERING,
                        now=now,
                        last_error=None,
                        step_attempts=0,
                        step_key=None,
                        next_attempt_at=None,
                    )
                elif job.last_error and job.last_error.startswith("dựng:"):
                    self._store.update(
                        job.content_id,
                        expected_state=RENDERING,
                        now=now,
                        last_error=None,
                    )
                self._note_render_timeout(job, now)
            else:
                self._hold(
                    job,
                    "dựng",
                    StepError(f"trạng thái dựng không hợp lệ: {status.state!r}"),
                    now,
                    step_key="render",
                )
                failed.add(job.content_id)
        return failed

    def _voice_too_long(
        self,
        job: DispatcherJob,
        status: RenderStatus,
        now: float,
        events: list[str],
    ) -> None:
        """Giọng thật quá dài là lỗi **không thử lại**: về ``text_done`` để viết lại.

        TTS của đúng bản kịch bản đã duyệt luôn cho cùng độ dài, nên thử lại chỉ lặp
        vô ích. Ghi lý do kèm số giây đo được vào ``reason`` để bước chữ nhận làm ghi
        chú viết ngắn hơn; bỏ mọi artifact giọng/dựng cũ bằng ``reset``.
        """
        message = _voice_too_long_message(status)
        try:
            self._approvals.expire(job.script_request)
            self._approvals.expire(job.package_request)
            self._render.reset(job.content_id)
        except Exception as exc:
            self._hold(job, "dựng", exc, now, step_key="render")
            return
        if not self._store.update(
            job.content_id,
            expected_state=RENDERING,
            new_state=TEXT_DONE,
            now=now,
            reason=message,
            script_request=None,
            package_request=None,
            render_token=None,
            render_requested_at=None,
            last_error=None,
            step_attempts=0,
            step_key=None,
            next_attempt_at=None,
        ):
            return
        events.append(f"{job.content_id}: giọng quá dài; viết lại kịch bản")
        self._comment_card(job, message, TEXT_DONE)

    # ------------------------------------------------------------------ bước

    def _advance_one_work_step(
        self,
        now: float,
        events: list[str],
        *,
        skip: set[str] | None = None,
    ) -> None:
        blocked = skip or set()
        for job in self._store.active_jobs():
            if self._stopping:
                break
            if job.content_id in blocked:
                continue
            key = self._work_step_key(job)
            if self._step_blocked(job, key, now):
                continue
            if job.state == NEW:
                label, action = "bước chữ", self._step_text
            elif job.state == TEXT_DONE:
                if job.reason:
                    # Ghi chú viết lại (ví dụ giọng quá dài): chạy lại bước chữ để
                    # tạo kịch bản mới, không sửa bản đã duyệt tại chỗ.
                    label, action = "bước chữ", self._step_text
                else:
                    label, action = "gửi duyệt kịch bản", self._step_post_script
            elif job.state == RENDERING and not job.render_token:
                label, action = "ghi yêu cầu dựng", self._step_start_render
            elif job.state == RENDERED:
                label, action = "đóng gói", self._step_package
            elif job.state == PACKAGED:
                label, action = "gửi duyệt gói", self._step_post_package
            else:
                continue
            started = time.monotonic()
            self._log.info(
                "Dispatcher: %s bắt đầu %s (trạng thái %s)",
                job.content_id,
                label,
                job.state,
            )
            try:
                action(job, now, events)
            except Exception as exc:
                self._hold(
                    job,
                    label,
                    exc,
                    now,
                    step_key=key,
                )
                # Job lỗi không được chặn job phía sau; vẫn tối đa một bước thành
                # công mỗi nhịp vì nhánh thành công ở trên trả về ngay.
                continue
            try:
                after = self._store.get(job.content_id)
            except Exception:
                # Lỗi đọc lại trạng thái chỉ làm mất dòng log chuyển trạng thái; bước đã
                # xong vẫn phải trả lượt để nhịp sau tiếp tục job khác.
                after = None
                self._log.warning(
                    "Dispatcher: không đọc lại được trạng thái %s sau %s",
                    job.content_id,
                    label,
                )
            self._log.info(
                "Dispatcher: %s xong %s sau %.1f giây (%s → %s)",
                job.content_id,
                label,
                time.monotonic() - started,
                job.state,
                after.state if after is not None else "không rõ",
            )
            return

    def _work_step_key(self, job: DispatcherJob) -> str:
        """Khóa đếm thử của bước công việc; cả chu kỳ dựng dùng chung ``render``.

        Ghi yêu cầu dựng, đọc trạng thái dựng và kết quả dựng là cùng một bước lỗi:
        lần dựng lại sau lỗi không được xóa bộ đếm, nếu không job lỗi mãi sẽ không
        bao giờ chạm giới hạn thử.
        """
        return "render" if job.state == RENDERING else job.state

    def _clear_step_hold(self, job: DispatcherJob, now: float) -> None:
        """Xóa lỗi/bộ đếm thử của bước khi điều kiện lỗi cũ đã hết."""
        if (
            not job.last_error
            and not job.step_attempts
            and job.next_attempt_at is None
        ):
            return
        self._store.update(
            job.content_id,
            expected_state=job.state,
            now=now,
            last_error=None,
            step_attempts=0,
            step_key=None,
            next_attempt_at=None,
        )

    def _step_blocked(self, job: DispatcherJob, key: str, now: float) -> bool:
        """Job đã hết lượt thử hoặc còn trong thời gian chờ backoff của đúng bước này."""
        if job.step_key != key:
            return False
        if job.step_attempts >= self._settings.max_step_attempts:
            return True
        return job.next_attempt_at is not None and now < job.next_attempt_at

    def _step_text(self, job: DispatcherJob, now: float, events: list[str]) -> None:
        card = self._card_for(job)
        parsed = self._parse_card(card)
        if parsed.content_id != job.content_id:
            raise StepError(
                f"thẻ #{job.card_number} đã đổi content_id sang"
                f" {parsed.content_id}; không chạy bước chữ cho {job.content_id}"
            )
        self._record_factcheck(job, parsed.brief)
        hint = job.reason if job.state == TEXT_DONE else None
        if hint:
            result = self._text.run(
                card, parsed.brief, now, revision_hint=hint
            )
        else:
            result = self._text.run(card, parsed.brief, now)
        if not isinstance(result, TextResult) or not result.script_hash:
            raise StepError("bước chữ không trả digest script.yaml")
        if not self._store.update(
            job.content_id,
            expected_state=job.state,
            new_state=TEXT_DONE,
            now=now,
            script_hash=result.script_hash,
            script_summary=_truncate(result.summary, MAX_SUMMARY_CHARS),
            reason=None,
            last_error=None,
            step_attempts=0,
            step_key=None,
            next_attempt_at=None,
        ):
            raise StepError("trạng thái job đã đổi trong lúc chạy bước chữ")
        events.append(f"{job.content_id}: kịch bản xong")

    def _step_post_script(
        self, job: DispatcherJob, now: float, events: list[str]
    ) -> None:
        if not job.script_hash:
            raise StepError("job chưa có digest kịch bản; không gửi duyệt")
        short_id = self._approvals.post_script(
            job.content_id,
            job.script_summary or "",
            job.script_hash,
            now,
        )
        if not isinstance(short_id, str) or not short_id:
            raise StepError("không gửi được yêu cầu duyệt kịch bản")
        if not self._store.update(
            job.content_id,
            expected_state=TEXT_DONE,
            new_state=SCRIPT_REVIEW,
            now=now,
            script_request=short_id,
            last_error=None,
            step_attempts=0,
            step_key=None,
            next_attempt_at=None,
        ):
            raise StepError("trạng thái job đã đổi trong lúc gửi duyệt kịch bản")
        events.append(f"{job.content_id}: chờ duyệt kịch bản")

    def _step_start_render(
        self, job: DispatcherJob, now: float, events: list[str]
    ) -> None:
        if not job.script_hash:
            raise StepError("job chưa có digest kịch bản; không dựng")
        actual = self._current_script_digest(job.content_id)
        if actual is None and self._script_digest_of is not None:
            # Không đọc được file có thể chỉ là lỗi tạm thời; giữ bước và thử lại,
            # không dựng khi chưa xác nhận đúng digest đã duyệt.
            raise StepError("không đọc được digest kịch bản hiện tại; không dựng")
        if actual is not None and actual != job.script_hash:
            self._reset_script_request(job, actual, now, events)
            return
        self._comment_step_once(
            job,
            step="render",
            message="🎬 Bắt đầu dựng video",
            now=now,
        )
        token = self._render.start(job.content_id, job.script_hash, now)
        if not isinstance(token, str) or not token:
            raise StepError("bước dựng không trả token yêu cầu")
        attempts = job.step_attempts if job.step_key == "render" else 0
        step_key = "render" if attempts else None
        if not self._store.update(
            job.content_id,
            expected_state=RENDERING,
            now=now,
            render_token=token,
            render_requested_at=now,
            last_error=None,
            step_attempts=attempts,
            step_key=step_key,
            next_attempt_at=None,
        ):
            raise StepError("trạng thái job đã đổi trong lúc ghi yêu cầu dựng")
        self._record_step(job, STEP_RENDER, STEP_OUTCOME_STARTED, ref=token)
        events.append(f"{job.content_id}: gửi yêu cầu dựng")

    def _reset_script_request(
        self,
        job: DispatcherJob,
        script_hash: str,
        now: float,
        events: list[str],
    ) -> None:
        """Kịch bản đổi sau ✅: về ``text_done`` với digest mới để duyệt lại.

        Không dựng bản chưa được duyệt và không giữ job kẹt ở ``rendering``; bước sau
        gửi yêu cầu duyệt mới ghim digest mới. Yêu cầu cũ được đánh dấu hết hiệu lực
        (no-op nếu đã có quyết định) để nút trên tin cũ không còn tác dụng.
        """
        try:
            self._approvals.expire(job.script_request)
            self._render.reset(job.content_id)
        except Exception as exc:
            raise StepError(
                "không hết hiệu lực/bỏ được yêu cầu dựng cũ"
            ) from exc
        if not self._store.update(
            job.content_id,
            expected_state=RENDERING,
            new_state=TEXT_DONE,
            now=now,
            script_hash=script_hash,
            script_summary=self._current_script_summary(
                job.content_id, job.script_summary
            ),
            script_request=None,
            render_token=None,
            render_requested_at=None,
            last_error=None,
            step_attempts=0,
            step_key=None,
            next_attempt_at=None,
        ):
            raise StepError("trạng thái job đã đổi trong lúc chốt lại kịch bản")
        events.append(f"{job.content_id}: kịch bản đổi sau khi duyệt; duyệt lại")
        self._comment_card(
            job,
            "Kịch bản đã đổi sau khi duyệt; gửi yêu cầu duyệt mới.",
            TEXT_DONE,
        )

    def _current_script_summary(
        self, content_id: str, fallback: str | None
    ) -> str:
        """Tóm tắt mới của ``script.yaml`` hiện tại bằng helper có sẵn."""
        root = self._settings.packages_root
        try:
            manifest = package.read_manifest(root, content_id)
        except package.PackageError:
            manifest = {}
        guard = manifest.get("brand_guard") if isinstance(manifest, Mapping) else None
        summary = _script_summary(
            package.packages_root(root) / content_id,
            content_id,
            guard if isinstance(guard, Mapping) else {},
        )
        return _truncate(
            summary or fallback or f"Duyệt kịch bản {content_id}",
            MAX_SUMMARY_CHARS,
        )

    def _step_package(self, job: DispatcherJob, now: float, events: list[str]) -> None:
        current = self._current_script_digest(job.content_id)
        if current is None and self._script_digest_of is not None:
            raise StepError("không đọc được digest kịch bản hiện tại")
        if current is not None and job.script_hash and current != job.script_hash:
            self._reset_after_script_change(job, current, now, events)
            return
        self._comment_step_once(
            job,
            step="package",
            message="📦 Bắt đầu đóng gói",
            now=now,
        )
        try:
            result = self._package.run(job.content_id, now)
        except Exception as exc:
            self._record_step(
                job,
                STEP_PACKAGE_QA,
                STEP_OUTCOME_FAILED,
                detail=_error_text(exc),
                ref=job.script_hash,
            )
            raise
        if not isinstance(result, PackageResult) or not result.package_hash:
            self._record_step(
                job,
                STEP_PACKAGE_QA,
                STEP_OUTCOME_FAILED,
                detail="bước đóng gói không trả package_hash",
                ref=job.script_hash,
            )
            raise StepError("bước đóng gói không trả package_hash")
        try:
            self._record_package_gates(job, result)
        except Exception:
            self._log.warning(
                "Dispatcher: không ghi được cổng đóng gói của %s; bỏ qua",
                job.content_id,
            )
        # Bước thật ghi manifest.json và thêm file kết quả, nên fingerprint phải chụp
        # SAU khi chạy: fingerprint của gói trước khi chạy không bao giờ khớp gói đã
        # đóng và làm cache hash trượt ở mọi nhịp chờ duyệt. Hash được đọc lại từ đĩa
        # sau fingerprint, rồi chụp fingerprint lần nữa: file đổi trong lúc tính hash
        # thì cặp (hash, fingerprint) không được ghim, nhịp sau tính lại.
        fingerprint = self._package_fingerprint(job.content_id)
        current_hash = self._package_hash_from_disk(job.content_id)
        if current_hash is None:
            # Không đọc lại được gói ngay sau khi đóng gói: vẫn ghi hash bước trả về
            # nhưng không ghim fingerprint, để nhịp sau tính lại thay vì tin cache.
            current_hash = result.package_hash
            fingerprint = None
        elif self._package_fingerprint(job.content_id) != fingerprint:
            # File đổi trong lúc tính hash: không ghim cặp (hash, fingerprint).
            fingerprint = None
        if current_hash != result.package_hash:
            # Gói đổi trong lúc đóng gói: ghim hash thật trên đĩa, không dùng hash cũ.
            events.append(
                f"{job.content_id}: gói đổi trong lúc đóng gói; dùng hash hiện tại"
            )
        if not self._store.update(
            job.content_id,
            expected_state=RENDERED,
            new_state=PACKAGED,
            now=now,
            package_hash=current_hash,
            package_fingerprint=fingerprint,
            last_error=None,
            step_attempts=0,
            step_key=None,
            next_attempt_at=None,
        ):
            raise StepError("trạng thái job đã đổi trong lúc đóng gói")
        events.append(f"{job.content_id}: đóng gói xong")

    def _step_post_package(
        self, job: DispatcherJob, now: float, events: list[str]
    ) -> None:
        if not job.package_hash:
            raise StepError("job chưa có hash gói; không gửi duyệt")
        current_digest = self._current_script_digest(job.content_id)
        if current_digest is None and self._script_digest_of is not None:
            raise StepError("không đọc được digest kịch bản hiện tại")
        if (
            current_digest is not None
            and job.script_hash
            and current_digest != job.script_hash
        ):
            self._reset_after_script_change(job, current_digest, now, events)
            return
        package_hash = job.package_hash
        fingerprint = self._package_fingerprint(job.content_id)
        current = self._current_package_hash(job)
        if current is not None and current != package_hash:
            # Gói đổi giữa bước đóng gói và bước gửi duyệt: ghi hash hiện tại vào
            # job trước để yêu cầu ghim đúng hash job đang giữ.
            if not self._store.update(
                job.content_id,
                expected_state=PACKAGED,
                now=now,
                package_hash=current,
                package_fingerprint=fingerprint,
            ):
                raise StepError("trạng thái job đã đổi trong lúc cập nhật hash gói")
            package_hash = current
        elif (
            current == package_hash
            and fingerprint is not None
            and job.package_fingerprint != fingerprint
        ):
            # Hash không đổi nhưng fingerprint vừa trượt (ví dụ chỉ mtime đổi): ghim
            # fingerprint mới, lấy trước lần đọc hash, để nhịp chờ duyệt không đọc lại
            # toàn bộ gói mỗi 60–120 giây.
            if not self._store.update(
                job.content_id,
                expected_state=PACKAGED,
                now=now,
                package_fingerprint=fingerprint,
            ):
                raise StepError(
                    "trạng thái job đã đổi trong lúc cập nhật fingerprint gói"
                )
        short_id = self._approvals.post_package(
            job.content_id, package_hash, now
        )
        if not isinstance(short_id, str) or not short_id:
            raise StepError("không gửi được yêu cầu duyệt gói")
        if not self._store.update(
            job.content_id,
            expected_state=PACKAGED,
            new_state=PACKAGE_REVIEW,
            now=now,
            package_request=short_id,
            last_error=None,
            step_attempts=0,
            step_key=None,
            next_attempt_at=None,
        ):
            raise StepError("trạng thái job đã đổi trong lúc gửi duyệt gói")
        events.append(f"{job.content_id}: chờ duyệt gói")

    # ------------------------------------------------------------------ lỗi

    def _note_render_timeout(self, job: DispatcherJob, now: float) -> None:
        """Báo 🔴 khi yêu cầu dựng chờ quá lâu; giữ nguyên trạng thái và token.

        Chỉ ghi một lần cho mỗi lần quá hạn để bình luận trên thẻ không đổi mỗi phút.
        Job tạo trước khi có cột ``render_requested_at`` dùng ``updated_at`` làm mốc.
        """
        requested_at = job.render_requested_at
        if requested_at is None:
            requested_at = job.updated_at
        elapsed = now - requested_at
        if elapsed <= self._settings.render_timeout_seconds:
            return
        if job.last_error and job.last_error.startswith(_RENDER_TIMEOUT_ERROR):
            return
        minutes = max(1, int(elapsed // 60))
        self._log.warning(
            "Dispatcher: %s dựng video chờ quá %s phút; giữ trạng thái và chờ tiếp",
            job.content_id,
            minutes,
        )
        self._hold_message(job, f"{_RENDER_TIMEOUT_ERROR}{minutes} phút", now)

    def _hold(
        self,
        job: DispatcherJob,
        step: str,
        error: BaseException,
        now: float,
        *,
        step_key: str | None = None,
    ) -> None:
        """Giữ trạng thái hiện tại, ghi lỗi và báo 🔴 một lần cho mỗi thông điệp.

        Mỗi bước đếm số lần lỗi liên tiếp và lùi thời điểm thử lại theo cấp số nhân
        (nhịp hiện tại × 2, trần 1 giờ). Chạm ``max_step_attempts`` thì giữ nguyên
        trạng thái, không thử lại nữa và ghi 🔴 "cần người xử lý"; thẻ được đánh dấu
        Ready lại sẽ mở lại bước đó.
        """
        key = step_key or job.state
        attempts = (job.step_attempts if job.step_key == key else 0) + 1
        if attempts >= self._settings.max_step_attempts:
            message = f"{step}: đã thử {attempts} lần; cần người xử lý"
            next_attempt_at = None
            self._log.warning(
                "Dispatcher: %s %s: đã thử %s lần; cần người xử lý (%s)",
                job.content_id,
                step,
                attempts,
                _error_text(error),
            )
        else:
            message = f"{step}: {_error_text(error)}"
            self._log.warning(
                "Dispatcher: %s %s lỗi lần %s/%s: %s",
                job.content_id,
                step,
                attempts,
                self._settings.max_step_attempts,
                _error_text(error),
            )
            delay = min(
                MAX_BACKOFF_SECONDS,
                self._settings.interval_seconds * 2 ** (attempts - 1),
            )
            next_attempt_at = now + delay
        try:
            self._store.update(
                job.content_id,
                expected_state=job.state,
                now=now,
                last_error=_truncate(message, MAX_ERROR_CHARS),
                step_attempts=attempts,
                step_key=key,
                next_attempt_at=next_attempt_at,
            )
        except Exception:
            self._log.error(
                "Dispatcher: không ghi được lỗi của %s; thử lượt sau", job.content_id
            )

    def _record_step(
        self,
        job: DispatcherJob,
        step: str,
        outcome: str,
        *,
        detail: object = None,
        ref: str | None = None,
    ) -> None:
        """Ghi một bước con best-effort: lỗi ghi chỉ là WARNING, không đổi bước chính."""
        try:
            self._store.record_step_event(
                job.content_id,
                step=step,
                outcome=outcome,
                detail=detail,
                ref=ref,
            )
        except Exception:
            self._log.warning(
                "Dispatcher: không ghi được bước con %s của %s; bỏ qua",
                step,
                job.content_id,
            )

    def _record_factcheck(self, job: DispatcherJob, brief: object) -> None:
        """Cổng fact check của thẻ: mỗi tình tiết cần ≥2 tên miền nguồn độc lập.

        Chỉ **ghi nhận** (T078); kết quả không chặn bước chữ vì thẻ đã qua kiểm ở
        khâu tạo thẻ. Không đọc được ``content.factcheck`` thì bỏ qua, không báo lỗi.
        """
        try:
            outcome, detail, ref = _factcheck_observation(brief)
        except Exception:
            self._log.warning(
                "Dispatcher: không chấm được fact check của %s; bỏ qua cổng",
                job.content_id,
            )
            return
        self._record_step(job, STEP_FACTCHECK, outcome, detail=detail, ref=ref)

    def _record_package_gates(
        self, job: DispatcherJob, result: PackageResult
    ) -> None:
        """Hai cổng của bước đóng gói: package QA và frame review (T078)."""
        qa = getattr(result, "qa", None)
        if isinstance(qa, Mapping):
            rules = qa.get("rules")
            count = len(rules) if isinstance(rules, (list, tuple)) else 0
            findings = qa.get("findings")
            errors = warnings = 0
            if isinstance(findings, list):
                for item in findings:
                    if not isinstance(item, Mapping):
                        continue
                    if item.get("level") == "error":
                        errors += 1
                    elif item.get("level") == "warning":
                        warnings += 1
            detail = f"{count} rules"
            if isinstance(findings, list):
                detail += f" · {errors} errors · {warnings} warnings"
            passed = qa.get("ok", qa.get("passed"))
            outcome = (
                STEP_OUTCOME_FAILED
                if passed is False
                else STEP_OUTCOME_OK
            )
            self._record_step(
                job, STEP_PACKAGE_QA, outcome, detail=detail, ref=job.script_hash
            )
        frame = getattr(result, "frame_review", None)
        if isinstance(frame, Mapping):
            status = frame.get("status")
            if status in ("review_skipped", "unreviewed"):
                reason = frame.get("reason") or "not recorded"
                self._record_step(
                    job,
                    STEP_FRAME_REVIEW,
                    STEP_OUTCOME_SKIPPED,
                    detail=f"skipped: {reason}",
                    ref=job.script_hash,
                )
            else:
                covered = frame.get("scenes_covered", 0)
                total = frame.get("scenes_total", 0)
                detail = (
                    f"{frame.get('frames_reviewed', 0)} frames"
                    f" · {covered}/{total} scenes"
                )
                average = frame.get("avg_score")
                if isinstance(average, (int, float)) and not isinstance(
                    average, bool
                ):
                    detail += f" · avg {average:g}"
                if status == "partial":
                    detail += " · partial"
                self._record_step(
                    job,
                    STEP_FRAME_REVIEW,
                    STEP_OUTCOME_OK,
                    detail=detail,
                    ref=job.script_hash,
                )

    def _alert_blocked(self, now: float) -> None:
        """Báo Giám đốc đúng một lần mỗi sự cố: bước hết lượt thử hoặc job bị từ chối.

        Mốc ``alert_marker`` chỉ được lưu sau khi gửi thành công, nên gửi lỗi sẽ được
        thử lại ở nhịp sau (at-least-once, không bao giờ mất tin).
        """
        if self._notifier is None:
            return
        try:
            jobs = self._store.list_jobs()
        except Exception:
            return
        for job in jobs:
            if job.state == REJECTED:
                marker = "rejected"
                text = (
                    f"🔴 {job.content_id} (thẻ #{job.card_number}) bị từ chối/dừng:"
                    f" {_truncate(job.reason or 'không rõ lý do', 300)}"
                )
            elif (
                job.step_key
                and job.step_attempts >= self._settings.max_step_attempts
            ):
                marker = f"stopped:{job.step_key}"
                text = (
                    f"🔴 {job.content_id} (thẻ #{job.card_number}) kẹt ở bước"
                    f" {job.step_key}: đã thử {job.step_attempts} lần; cần người xử lý."
                    " Đánh dấu thẻ tt:ready lại sau khi xử lý."
                )
            else:
                continue
            if job.alert_marker == marker:
                continue
            try:
                self._notifier(text)
            except Exception:
                self._log.warning(
                    "Dispatcher: không gửi được tin báo kẹt của %s; thử lượt sau",
                    job.content_id,
                )
                return  # Telegram đang lỗi: không thử tiếp các job còn lại trong nhịp này
            try:
                self._store.update(
                    job.content_id,
                    expected_state=job.state,
                    now=now,
                    alert_marker=marker,
                )
            except Exception:
                self._log.warning(
                    "Dispatcher: không lưu được mốc tin báo kẹt của %s", job.content_id
                )

    def _hold_message(self, job: DispatcherJob, message: str, now: float) -> None:
        try:
            self._store.set_error(job.content_id, message, now)
        except Exception:
            self._log.error(
                "Dispatcher: không ghi được lỗi của %s; thử lượt sau", job.content_id
            )

    # ------------------------------------------------------------------ thẻ

    def _card_for(self, job: DispatcherJob) -> ContentCard:
        getter = getattr(self._cards, "get_card", None)
        if callable(getter):
            card = getter(job.card_number)
            if isinstance(card, ContentCard):
                return card
        for card in self._cards.ready_cards():
            if isinstance(card, ContentCard) and card.number == job.card_number:
                return card
        raise StepError(f"không đọc được thẻ #{job.card_number}")

    def _sync_cards(self, now: float) -> None:
        for job in self._store.list_jobs():
            status, comment = _card_status_for(job)
            if job.card_status == status and job.card_comment == comment:
                continue
            try:
                card = self._card_for(job)
            except Exception:
                continue
            try:
                self._updater.update(card, status=status, comment=comment)
            except Exception:
                self._log.warning(
                    "Dispatcher: không cập nhật được thẻ #%s; thử lượt sau",
                    job.card_number,
                )
                continue
            self._store.update(
                job.content_id,
                expected_state=job.state,
                now=now,
                card_status=status,
                card_comment=comment,
            )

    def _comment_card(
        self, job: DispatcherJob, message: str, state: str | None = None
    ) -> bool:
        """Bình luận một lần lên thẻ (best effort); trả ``False`` khi không gửi được."""
        try:
            card = self._card_for(job)
        except Exception:
            return False
        status = _STATUS_BY_STATE.get(state or job.state, TT_DANG_LAM)
        try:
            self._updater.update(card, status=status, comment=message)
        except Exception:
            self._log.warning(
                "Dispatcher: không bình luận được thẻ #%s; thử lượt sau",
                job.card_number,
            )
            return False
        return True

    def _comment_step_once(
        self, job: DispatcherJob, *, step: str, message: str, now: float
    ) -> None:
        """Bình luận bắt đầu bước dài đúng một lần cho mỗi job/bước/thế hệ.

        Mốc không gồm số lần thử: lần thử lại trong cùng thế hệ không đăng lại bình
        luận. Ghi mốc là **at-least-once**: nếu tiến trình chết sau khi đăng bình luận
        nhưng trước khi lưu ``step_comment``, lượt sau đăng lại (có thể trùng một lần),
        không bao giờ mất bình luận.
        """
        try:
            generation = sum(
                1
                for event in self._store.events(job.content_id)
                if event.to_state == job.state
            )
        except Exception:
            generation = 0
        marker = f"{step}:{generation}"
        if job.step_comment == marker:
            return
        if not self._comment_card(job, message):
            return
        try:
            self._store.update(
                job.content_id,
                expected_state=job.state,
                now=now,
                step_comment=marker,
            )
        except Exception:
            self._log.warning(
                "Dispatcher: không lưu được mốc bình luận bước của %s",
                job.content_id,
            )

    def _report_card_problem(
        self, card: ContentCard, problem: str, now: float
    ) -> bool:
        """Chỉ ghi nhận lỗi thẻ sau khi cập nhật thẻ thành công.

        Nếu lần cập nhật lỗi mạng, lỗi không được lưu vào ``dispatcher_cards`` để lượt
        sau còn thử lại thay vì im lặng mãi.
        """
        text = _truncate(problem, MAX_CARD_ERROR_CHARS)
        if self._store.card_problem(card.number) == text:
            return False
        if not self._safe_card_update(card, TT_BI_CHAN, text):
            return False
        self._store.set_card_problem(card.number, text, now)
        return True

    def _safe_card_update(
        self, card: ContentCard, status: str, comment: str
    ) -> bool:
        try:
            self._updater.update(card, status=status, comment=comment)
            return True
        except Exception:
            self._log.warning(
                "Dispatcher: không cập nhật được thẻ #%s; thử lượt sau", card.number
            )
            return False


def _card_status_for(job: DispatcherJob) -> tuple[str, str | None]:
    # Trạng thái cuối thắng lỗi cũ: job đã xếp hàng không được hiện 🔴, job bị từ
    # chối phải hiện lý do thay vì lỗi của bước trước đó.
    if job.state == QUEUED:
        return TT_XONG, "Đã duyệt gói; Ops xếp hàng đăng."
    if job.state == REJECTED:
        return TT_BI_CHAN, job.reason or "Bị từ chối."
    if job.last_error:
        comment = _sanitize_error_detail(
            f"🔴 {job.last_error}", limit=MAX_CARD_ERROR_CHARS
        )
        return TT_BI_CHAN, comment
    if job.state == SCRIPT_REVIEW:
        return TT_CHO_DUYET, "Chờ Giám đốc duyệt kịch bản trên Telegram."
    if job.state == PACKAGE_REVIEW:
        return TT_CHO_DUYET, "Chờ Giám đốc duyệt gói trên Telegram."
    return _STATUS_BY_STATE.get(job.state, TT_DANG_LAM), None


def _truncate(value: str, limit: int) -> str:
    text = value if isinstance(value, str) else str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _sanitize_error_detail(value: object, *, limit: int = MAX_ERROR_CHARS) -> str:
    """Bỏ URL, đường dẫn tuyệt đối và chuỗi giống token khỏi chi tiết lỗi."""
    text = value if isinstance(value, str) else str(value)
    text = _URL_RE.sub("[url]", text)
    text = _PATH_RE.sub("[path]", text)
    text = _TOKEN_RE.sub("[token]", text)
    return _truncate(" ".join(text.split()), limit)


def _error_text(error: BaseException) -> str:
    """Mô tả lỗi ngắn, không lấy traceback và không chứa giá trị bí mật."""
    message = _sanitize_error_detail(str(error).strip(), limit=MAX_ERROR_CHARS)
    if not message:
        return type(error).__name__
    return _truncate(f"{type(error).__name__}: {message}", MAX_ERROR_CHARS)


# ---------------------------------------------------------------------- thẻ GitHub


_NON_SHORT_FORMAT_MARKERS = (
    "long-form",
    "longform",
    "long form",
    "video dài",
    "landscape",
    "horizontal",
    "16:9",
)
_FORMAT_LINE_RE = re.compile(
    r"(?:\*\*)?[ \t]*Định[ \t]+dạng[ \t]*(?:\*\*)?[ \t]*:"
    r"[ \t]*(?:\*\*)?[ \t]*(.*)$",
    re.IGNORECASE | re.MULTILINE,
)
_DURATION_WITH_UNIT_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:[–—\-]\s*(\d+(?:[.,]\d+)?))?\s*"
    r"(giây|giay|seconds?|secs?|s|phút|phut|minutes?|mins?|m)\b",
    re.IGNORECASE,
)
_DURATION_BARE_RE = re.compile(
    r"^\s*(\d+(?:[.,]\d+)?)\s*(?:[–—\-]\s*(\d+(?:[.,]\d+)?))?\s*$"
)
_MINUTE_UNITS = frozenset({"phút", "phut", "minute", "minutes", "min", "mins", "m"})


def _is_non_short_format(name: str) -> bool:
    """Chặn định dạng chứa dấu hiệu không phải Shorts; có 'short' luôn qua."""
    lowered = name.strip().lower()
    if "short" in lowered:
        return False
    return any(marker in lowered for marker in _NON_SHORT_FORMAT_MARKERS)


def _format_problem(declared: str) -> str:
    return (
        f"Thẻ khai định dạng '{declared}'; hệ thống chỉ làm Shorts dọc 9:16."
        " Hermes hỏi lại Giám đốc phương án trong năng lực."
    )


def _duration_problem(seconds: float, limit: float) -> str:
    return (
        f"Thẻ khai thời lượng {seconds:g} giây, vượt giới hạn Shorts"
        f" {limit:g} giây. Hermes hỏi lại Giám đốc phương án trong năng lực."
    )


def _duration_number(value: str) -> float:
    return float(value.replace(",", "."))


def _duration_seconds(value: Any, default_factor: float | None) -> float | None:
    """Đọc thời lượng từ số hoặc chuỗi; khoảng lấy cận trên.

    Chuỗi có đơn vị tự quy đổi theo đơn vị ghi trong chuỗi; chuỗi không đơn vị
    chỉ đọc được khi nơi gọi cho ``default_factor`` (theo khóa YAML).
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) * default_factor if default_factor is not None else float(value)
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if not text:
        return None
    match = _DURATION_WITH_UNIT_RE.search(text)
    if match:
        upper = _duration_number(match.group(2) or match.group(1))
        factor = 60.0 if match.group(3) in _MINUTE_UNITS else 1.0
        return upper * factor
    if default_factor is None:
        return None
    match = _DURATION_BARE_RE.match(text)
    if match is None:
        return None
    return _duration_number(match.group(2) or match.group(1)) * default_factor


def card_scope_problem(
    card: ContentCard,
    max_total_seconds: Callable[[str], float | None] | None,
) -> str | None:
    """Lý do thẻ khai định dạng/thời lượng ngoài năng lực Shorts; ``None`` nếu ổn.

    Đọc dòng markdown ``Định dạng:`` trong thân thẻ và khóa có cấu trúc trong khối
    brief: ``format`` (hoặc ``video_format``), ``duration_seconds`` và
    ``duration_minutes``. Định dạng khớp theo chuỗi con; thời lượng dạng chuỗi lấy
    cận trên của khoảng. Giới hạn lấy từ ``scene_script.max_total_seconds`` do nơi
    gọi truyền vào, không chép số ở đây. Giá trị không đọc được thì bỏ qua.
    """
    body = card.body.replace("\r\n", "\n").replace("\r", "\n")
    limit = max_total_seconds("short") if max_total_seconds else None
    for match in _FORMAT_LINE_RE.finditer(body):
        declared = match.group(1).strip()
        if not declared:
            continue
        if _is_non_short_format(declared):
            return _format_problem(declared)
        if limit is None:
            continue
        seconds = _duration_seconds(declared, None)
        if seconds is not None and seconds > limit:
            return _duration_problem(seconds, limit)
    for match in _BRIEF_FENCE_RE.finditer(body):
        text = match.group(1)
        if "content_id" not in text:
            continue
        try:
            import yaml

            data = yaml.safe_load(text)
        except Exception:
            return None  # lỗi brief do parse_card_brief báo
        if not isinstance(data, Mapping):
            return None
        declared = data.get("format", data.get("video_format"))
        if isinstance(declared, str) and declared.strip():
            declared = declared.strip()
            if _is_non_short_format(declared):
                return _format_problem(declared)
            if limit is not None:
                seconds = _duration_seconds(declared, None)
                if seconds is not None and seconds > limit:
                    return _duration_problem(seconds, limit)
        if limit is None:
            return None
        seconds = _declared_seconds(data)
        if seconds is not None and seconds > limit:
            return _duration_problem(seconds, limit)
        return None
    return None


def _declared_seconds(data: Mapping[str, Any]) -> float | None:
    for key, factor in (("duration_seconds", 1.0), ("duration_minutes", 60.0)):
        if key not in data:
            continue
        seconds = _duration_seconds(data.get(key), factor)
        if seconds is not None:
            return seconds
    return None


def parse_card_brief(card: ContentCard) -> CardBrief:
    """Đọc khối YAML/JSON brief trong thân thẻ Ready.

    Thẻ phải có đúng một khối mã có ``content_id``; nội dung khối theo
    ``templates/brief.example.yaml`` và được kiểm bằng ``content.brief``.
    """
    if not isinstance(card, ContentCard):
        raise TypeError("card phải là ContentCard")
    body = card.body.replace("\r\n", "\n").replace("\r", "\n")
    for match in _BRIEF_FENCE_RE.finditer(body):
        text = match.group(1)
        if "content_id" not in text:
            continue
        try:
            from content.brief import BriefError, parse_brief_text
        except ImportError as exc:  # pragma: no cover - image thiếu PyYAML/content
            raise CardBriefError(
                "chưa có content.brief/PyYAML trong image Ops"
            ) from exc
        try:
            brief = parse_brief_text(
                text, source=f"khối brief trên thẻ #{card.number}"
            )
        except (BriefError, package.PackageError, ValueError) as exc:
            raise CardBriefError(str(exc)) from None
        return CardBrief(content_id=brief.content_id, brief=brief)
    raise CardBriefError(
        "thân thẻ thiếu khối ```yaml brief có 'content_id'"
        " (xem templates/brief.example.yaml)"
    )


class GitHubCardSource:
    """Đọc thẻ ``tt:ready`` có label nội dung của repo qua helper Planner (T020)."""

    def __init__(
        self,
        transport,
        *,
        repo: str,
        token: str,
        label: str = TT_READY,
        timeout: float = 20.0,
    ) -> None:
        from planner.github import validate_repo

        self._transport = transport
        self._repo = validate_repo(repo)
        self._token = token
        self._label = label
        self._timeout = timeout

    def ready_cards(self) -> tuple[ContentCard, ...]:
        from planner import github

        issues = github.list_issues_by_label(
            self._transport,
            repo=self._repo,
            token=self._token,
            label=self._label,
            timeout=self._timeout,
        )
        return tuple(
            _content_card(issue)
            for issue in issues
            if issue.has_label(CONTENT_LABEL)
        )

    def get_card(self, number: int) -> ContentCard | None:
        from planner import github

        payload: Mapping[str, Any] | None = None

        # ``planner.github.GitHubIssue`` chưa mang ``state``; giữ lại payload của đúng
        # lần đọc này để biết Issue đã đóng mà không gọi GitHub lần hai.
        def capture(method, url, headers, data, timeout, max_bytes):
            nonlocal payload
            status, body = self._transport(
                method, url, headers, data, timeout, max_bytes
            )
            if method == "GET":
                try:
                    decoded = json.loads(body.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    decoded = None
                if isinstance(decoded, Mapping):
                    payload = decoded
            return status, body

        try:
            issue = github.get_issue(
                capture,
                repo=self._repo,
                token=self._token,
                number=number,
                timeout=self._timeout,
            )
        except github.PlannerGitHubError:
            return None
        if not issue.has_label(CONTENT_LABEL):
            return None
        card = _content_card(issue)
        if (
            isinstance(payload, Mapping)
            and str(payload.get("state", "")).casefold() == "closed"
        ):
            return ContentCard(
                number=card.number,
                title=card.title,
                body=card.body,
                labels=card.labels,
                closed=True,
            )
        return card


def _content_card(issue) -> ContentCard:
    state = getattr(issue, "state", None)
    return ContentCard(
        number=issue.number,
        title=issue.title,
        body=issue.body,
        labels=issue.labels,
        closed=bool(getattr(issue, "closed", False))
        or (isinstance(state, str) and state.casefold() == "closed"),
    )


class GitHubCardUpdater:
    """Đặt label trạng thái và bình luận lên thẻ, giữ nguyên ``nv:*``/``kenh:*``."""

    def __init__(
        self, transport, *, repo: str, token: str, timeout: float = 20.0
    ) -> None:
        from planner.github import validate_repo

        self._transport = transport
        self._repo = validate_repo(repo)
        self._token = token
        self._timeout = timeout

    def update(
        self, card: ContentCard, *, status: str, comment: str | None = None
    ) -> None:
        from planner import github

        if status not in TT_LABELS:
            raise ValueError(f"label trạng thái không hợp lệ: {status!r}")
        issue = github.get_issue(
            self._transport,
            repo=self._repo,
            token=self._token,
            number=card.number,
            timeout=self._timeout,
        )
        if not issue.has_label(CONTENT_LABEL):
            raise ValueError(
                f"Issue #{card.number} không có label {CONTENT_LABEL};"
                " Dispatcher không ghi lên thẻ dev"
            )
        kept = [label for label in issue.labels if not label.startswith("tt:")]
        labels = tuple([status, *kept])
        github.replace_issue_labels(
            self._transport,
            repo=self._repo,
            token=self._token,
            number=card.number,
            labels=labels,
            timeout=self._timeout,
        )
        if comment:
            github.comment_issue(
                self._transport,
                repo=self._repo,
                token=self._token,
                number=card.number,
                body=_truncate(comment, MAX_SUMMARY_CHARS),
                timeout=self._timeout,
            )


# ---------------------------------------------------------------------- duyệt


class TelegramApprovalChannel:
    """Bọc ``ApprovalService`` của T021; Dispatcher chỉ đọc/ghi quyết định."""

    def __init__(self, service) -> None:
        self._service = service

    def _latest(self, kind: str, content_id: str):
        # Chỉ coi yêu cầu đã có message_id là "đã gửi"; bỏ qua bản ghi mồ côi khi
        # tiến trình chết giữa lúc tạo yêu cầu và lúc gửi tin.
        return self._service.latest_request(kind, content_id, sent_only=True)

    def post_script(
        self, content_id: str, summary: str, script_hash: str, now: float
    ) -> str:
        if not isinstance(script_hash, str) or not script_hash.strip():
            raise ValueError("yêu cầu duyệt kịch bản phải có digest không rỗng")
        existing = self._latest(KIND_SCRIPT, content_id)
        if (
            existing is not None
            and existing.state == "pending"
            and existing.pinned_hash == script_hash
        ):
            return existing.short_id
        request = self._service.post_request(
            content_id,
            kind=KIND_SCRIPT,
            summary=summary,
            pinned_hash=script_hash,
            now=now,
        )
        return request.short_id

    def post_package(self, content_id: str, package_hash: str, now: float) -> str:
        if not isinstance(package_hash, str) or not package_hash.strip():
            raise ValueError("yêu cầu duyệt gói phải có hash không rỗng")
        existing = self._latest(KIND_PACKAGE, content_id)
        needs_video = self._service.package_needs_video(content_id)
        same_hash = existing is not None and existing.pinned_hash == package_hash
        if (
            existing is not None
            and existing.state == "pending"
            and same_hash
            and (existing.video_message_id is not None or not needs_video)
        ):
            # Gói video mà yêu cầu cũ chưa có video (DB trước bản này) thì không tái
            # dùng: Giám đốc phải xem được video trước khi duyệt. Gói chữ tái dùng
            # bình thường vì không có video để xem.
            short_id = existing.short_id
        else:
            short_id = self._service.post_request(
                content_id, kind=KIND_PACKAGE, now=now
            ).short_id
        # Idempotent và chạy lại mỗi lần gửi/tái dùng: nút của yêu cầu cũ (kể cả yêu
        # cầu không có video tạo trước bản này) mất hiệu lực, và nếu tiến trình chết
        # giữa lúc gửi yêu cầu mới và lúc expire thì lần sau vẫn bù được.
        self._service.expire_other_package_requests(content_id, short_id)
        return short_id

    def needs_video_preview(self, short_id: str) -> bool:
        """Yêu cầu duyệt gói cần video nhưng chưa có tin video (DB trước bản này)."""
        reader = getattr(self._service, "request_needs_video", None)
        if not callable(reader):
            return False
        return bool(reader(short_id))

    def expire(self, short_id: str) -> None:
        if not isinstance(short_id, str) or not short_id.strip():
            return None
        self._service.expire(short_id)

    def expire_reason(self, short_id: str) -> str | None:
        """Mã lý do hết hiệu lực đã lưu; ``None`` khi không có bản ghi."""
        if not isinstance(short_id, str) or not short_id.strip():
            return None
        request = self._service.get_request(short_id)
        if request is None:
            return None
        return getattr(request, "expire_reason", None)

    def script_status(self, short_id: str, expected_hash: str) -> str | None:
        return self._status(KIND_SCRIPT, short_id, expected_hash)

    def package_status(self, short_id: str, expected_hash: str) -> str | None:
        return self._status(KIND_PACKAGE, short_id, expected_hash)

    def pinned_targets(self, short_id: str) -> tuple[str, ...] | None:
        """Danh sách đích đã chốt lúc gửi yêu cầu; ``None`` khi thiếu bản ghi."""
        if not isinstance(short_id, str) or not short_id.strip():
            return None
        request = self._service.get_request(short_id)
        if request is None:
            return None
        return request.targets

    def _status(
        self, kind: str, short_id: str, expected_hash: str
    ) -> str | None:
        """Quyết định của đúng yêu cầu trên job; ``None`` khi thiếu hoặc lệch hash."""
        if not isinstance(short_id, str) or not short_id.strip():
            return None
        if not isinstance(expected_hash, str) or not expected_hash.strip():
            return None
        request = self._service.get_request(short_id)
        if (
            request is None
            or request.kind != kind
            or request.pinned_hash != expected_hash
        ):
            return None
        return request.state


# ---------------------------------------------------------------------- dây chuyền thật


class TextPipelineStep:
    """Bọc ``content.text_pipeline``; đọc Bible và gọi model theo vai trò từ env.

    Import ``content``/PyYAML diễn ra lúc chạy bước, nên ảnh Ops tối giản vẫn import
    Dispatcher được; thiếu thành phần thì bước báo lỗi 🔴 và thử lại, Ops không chết.
    """

    def __init__(
        self,
        *,
        out_root: str | Path,
        repo_root: str | Path,
        environ: Mapping[str, str],
        transport=None,
        threshold: int = 4,
    ) -> None:
        self._out_root = out_root
        self._repo_root = Path(repo_root)
        self._environ = dict(environ)
        self._transport = transport
        self._threshold = threshold

    def run(
        self,
        card: ContentCard,
        brief: object,
        now: float,
        *,
        revision_hint: str | None = None,
    ) -> TextResult:
        del card, now
        from content.brief import Brief
        from content.http import default_transport
        from content.llm import build_text_clients
        from content.text_pipeline import (
            DEFAULT_BIBLE,
            bible_info,
            load_repo_tools,
            run_text_pipeline,
        )

        if not isinstance(brief, Brief):
            raise StepError("brief không phải content.brief.Brief")
        existing = (
            self._existing_draft(brief.content_id) if revision_hint is None else None
        )
        if existing is not None:
            # Ghi gói xong nhưng chết trước khi lưu trạng thái: dùng lại bản draft,
            # không gọi model lần hai.
            guard = existing.get("brand_guard")
            digest = _script_digest(self._out_root, brief.content_id)
            if digest is None:
                raise StepError("không đọc được digest script.yaml của gói draft")
            return TextResult(
                script_hash=digest,
                summary=_script_summary(
                    package.packages_root(self._out_root) / brief.content_id,
                    brief.content_id,
                    guard if isinstance(guard, Mapping) else {},
                ),
            )
        bible_path = self._repo_root / DEFAULT_BIBLE
        try:
            bible_text = bible_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise StepError(f"không đọc được Channel Bible: {exc}") from None
        if not bible_text.strip():
            raise StepError(f"Channel Bible rỗng: {bible_path}")
        tools = load_repo_tools(self._repo_root)
        clients = build_text_clients(
            self._transport or default_transport(), environ=self._environ
        )
        result = run_text_pipeline(
            brief=brief,
            bible_text=bible_text,
            bible=bible_info(bible_text, bible_path, self._repo_root),
            history=None,
            tools=tools,
            writer=clients["writer-vn"],
            reviewer=clients["reviewer"],
            out_root=self._out_root,
            threshold=self._threshold,
            revision_hint=revision_hint,
        )
        guard = result.brand_guard if isinstance(result.brand_guard, Mapping) else {}
        summary = _script_summary(result.package_dir, result.content_id, guard)
        digest = _script_digest(self._out_root, brief.content_id)
        if digest is None:
            raise StepError("không đọc được digest script.yaml vừa ghi")
        return TextResult(script_hash=digest, summary=summary)

    def _existing_draft(self, content_id: str) -> Mapping[str, Any] | None:
        try:
            manifest = package.read_manifest(self._out_root, content_id)
        except package.MissingFileError:
            return None
        if manifest.get("state") != "draft":
            raise StepError(
                f"gói {content_id} đang ở state {manifest.get('state')!r};"
                " không chạy lại dây chuyền chữ"
            )
        return manifest


def _script_digest(root: str | Path, content_id: str) -> str | None:
    """Digest ``script.yaml`` trong gói; ``None`` khi thiếu/không đọc được."""
    try:
        files = package.collect_file_hashes(root, content_id, ["script.yaml"])
    except package.PackageError:
        return None
    return files.get("script.yaml")


def _script_summary(
    package_dir: Path, content_id: str, guard: Mapping[str, Any]
) -> str:
    hook = ""
    try:
        import yaml

        doc = yaml.safe_load((package_dir / "script.yaml").read_text(encoding="utf-8"))
        video = doc.get("video") if isinstance(doc, Mapping) else None
        if isinstance(video, Mapping) and isinstance(video.get("hook"), str):
            hook = video["hook"].strip()
    except Exception:
        hook = ""
    score = guard.get("score")
    threshold = guard.get("threshold")
    passed = bool(guard.get("passed"))
    verdict = "đạt" if passed else "chưa đạt, cần Giám đốc xem"
    lines = [f"Duyệt kịch bản {content_id}"]
    if hook:
        lines.append(f"Hook: {_truncate(hook, 400)}")
    if score is not None:
        lines.append(f"Brand Guard: {score}/5 (ngưỡng {threshold}) — {verdict}")
    else:
        lines.append("Brand Guard: chưa có điểm")
    # Nút ✅/❌ và footer do ApprovalService thêm khi gửi; không lặp ở đây.
    return "\n\n".join(lines)


def _factcheck_observation(brief: object) -> tuple[str, str, str]:
    """Cổng fact check của brief: ``(outcome, detail, ref)``, không đọc mạng.

    Dùng đúng luật của ``content.factcheck`` (≥2 tên miền độc lập, ưu tiên nguồn
    trùng tên miền ứng viên). ``ref`` là digest của các tình tiết để nhịp sau không
    ghi lại cùng một brief.
    """
    from content.factcheck import Fact, is_verified

    claims = tuple(getattr(brief, "claims", ()) or ())
    source = getattr(brief, "source", None)
    candidate = source.get("url") if isinstance(source, Mapping) else None
    if not isinstance(candidate, str) or not candidate.strip():
        candidate = None
    digest = hashlib.sha256()
    verified = 0
    for claim in claims:
        text = getattr(claim, "text", "")
        sources = tuple(getattr(claim, "sources", ()) or ())
        digest.update(str(text).encode("utf-8"))
        for item in sources:
            digest.update(str(item).encode("utf-8"))
        if is_verified(
            Fact(text=str(text), sources=tuple(str(item) for item in sources)),
            candidate_url=candidate,
        ):
            verified += 1
    total = len(claims)
    outcome = STEP_OUTCOME_OK if total and verified == total else STEP_OUTCOME_FAILED
    return (
        outcome,
        f"{verified}/{total} claims with two independent sources",
        digest.hexdigest()[:16],
    )


class PackagePipelineStep:
    """Bọc ``content.run_package`` (caption + QA + manifest ``packaged``)."""

    def __init__(
        self,
        *,
        out_root: str | Path,
        repo_root: str | Path,
        environ: Mapping[str, str],
        transport=None,
    ) -> None:
        self._out_root = Path(out_root)
        self._repo_root = Path(repo_root)
        self._environ = dict(environ)
        self._transport = transport

    def run(self, content_id: str, now: float) -> PackageResult:
        del now
        import io

        from content import run_package

        try:
            existing = package.read_manifest(self._out_root, content_id)
        except package.MissingFileError:
            existing = None
        if existing is not None and existing.get("state") in ("packaged", "approved"):
            # Đóng gói xong nhưng chết trước khi lưu trạng thái: không chạy lại LLM/QA.
            return PackageResult(package_hash=str(existing["package_hash"]))

        out, err = io.StringIO(), io.StringIO()
        code = run_package.main(
            [
                "--package",
                content_id,
                "--root",
                str(self._out_root),
                "--repo-root",
                str(self._repo_root),
                "--json",
            ],
            environ=self._environ,
            transport=self._transport,
            out=out,
            err=err,
        )
        if code != 0:
            detail = _qa_failure_detail(out.getvalue(), err.getvalue())
            raise StepError(f"đóng gói/QA thất bại (mã {code}): {detail}")
        manifest = package.read_manifest(self._out_root, content_id)
        if manifest.get("state") != "packaged":
            raise StepError(
                f"gói {content_id} không ở state 'packaged' sau khi đóng gói"
            )
        # T078: báo cáo hai cổng của chính lượt này. ``run_package --json`` in cảnh
        # báo QA trước khối JSON; đọc object cuối, thiếu thì lấy ``qa`` từ manifest
        # (manifest không ghi frame review, nên khi đó ghi "chưa có").
        payload = _json_object_from_output(out.getvalue())
        qa: Mapping[str, Any] | None = None
        frame: Mapping[str, Any] | None = None
        if isinstance(payload, Mapping):
            if isinstance(payload.get("qa"), Mapping):
                qa = payload["qa"]
            if isinstance(payload.get("frame_review"), Mapping):
                frame = payload["frame_review"]
            elif "frame_review" not in payload:
                # Công tắc FRAME_REVIEW_ENABLED tắt: review không chạy, không phải thiếu.
                frame = {"status": "review_skipped", "reason": "disabled"}
        if qa is None:
            manifest_qa = manifest.get("qa")
            qa = manifest_qa if isinstance(manifest_qa, Mapping) else None
        if frame is None:
            frame = {"status": "unreviewed", "reason": "not recorded"}
        return PackageResult(
            package_hash=str(manifest["package_hash"]),
            qa=qa,
            frame_review=frame,
        )


def _tail(text: str) -> str:
    cleaned = " ".join(text.split())
    return cleaned[-400:] if len(cleaned) > 400 else cleaned


def _json_object_from_output(text: str) -> Mapping[str, Any] | None:
    """Đọc object JSON cuối trong stdout của ``run_package --json``.

    CLI in cảnh báo QA (``⚠️ …``) trước khối JSON, nên bỏ mọi dòng trước dòng bắt
    đầu bằng ``{`` rồi parse phần còn lại (một dòng hoặc nhiều dòng); hỏng hay rỗng
    thì trả ``None``.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if not line.strip().startswith("{"):
            continue
        try:
            data = json.loads("\n".join(lines[index:]))
        except ValueError:
            try:
                data = json.loads(line.strip())
            except ValueError:
                continue
        return data if isinstance(data, Mapping) else None
    return None


def _qa_failure_detail(stdout: str, stderr: str) -> str:
    """Chi tiết lỗi đóng gói/QA cho ``last_error``, thẻ và feed.

    Với ``--json``, ``run_package`` in **cả object QA** khi QA trượt; cắt đuôi JSON
    sẽ mất tên luật, nên đọc object và ghép các finding lỗi thành ``[code] message``.
    Không đọc được object (lỗi model/hạn mức/cấu hình) thì lùi về đuôi stderr/stdout
    như trước.
    """
    payload = _json_object_from_output(stdout)
    if isinstance(payload, Mapping):
        findings = payload.get("findings")
        lines: list[str] = []
        if isinstance(findings, list):
            for item in findings:
                if not isinstance(item, Mapping) or item.get("level") != "error":
                    continue
                code = item.get("code")
                label = (
                    str(code).strip()
                    if isinstance(code, str) and code.strip()
                    else "qa"
                )
                message = item.get("message")
                text = str(message).strip() if isinstance(message, str) else ""
                lines.append(f"[{label}] {text}".strip())
        if lines:
            return _truncate("; ".join(lines), 400)
    return _truncate(_tail(stderr or stdout), 400)


# Tối đa số lần gọi model ``motion`` cho một cặp (digest kịch bản, digest voice.json).
MAX_MOTION_ATTEMPTS = 3
# Lỗi cho thấy composition đã viết không còn dùng được; các lỗi khác là lỗi lúc dựng.
_STALE_COMPOSITION_REASONS = frozenset({"static_check", "bad_script", "voice_stale"})


class _ScriptChangedError(StepError):
    """``script.yaml`` đổi giữa lúc ghim digest và lúc viết composition."""

    def __init__(self, expected: str, actual: str) -> None:
        super().__init__("kịch bản đã đổi trong lúc chờ giọng; bỏ kết quả cũ")
        self.expected = expected
        self.actual = actual


def _director_scene_rows(rows: object) -> list[dict[str, object]]:
    """Hàng cảnh của ``DirectorOutcome``/``director.json`` → hàng DB của T070 slice 3."""
    if not isinstance(rows, (list, tuple)):
        return []
    result: list[dict[str, object]] = []
    for item in rows:
        if not isinstance(item, Mapping):
            continue
        scene_id = item.get("scene_id")
        if not isinstance(scene_id, str) or not scene_id.strip():
            continue
        sequence_ok = item.get("sequence_ok")
        # Thiếu/sai kiểu thì bỏ cảnh: đoán ``False`` sẽ biến nhãn của nó thành lỗi trình
        # tự giả trong prompt motion của cả kênh suốt 30 ngày.
        if not isinstance(sequence_ok, bool):
            continue
        labels = item.get("labels")
        result.append(
            {
                "scene_id": scene_id.strip(),
                "sequence_ok": sequence_ok,
                "issues": [
                    label for label in labels if isinstance(label, str)
                ]
                if isinstance(labels, (list, tuple))
                else [],
                "beats_changed": item.get("status") == "changed",
            }
        )
    return result


class VideoFactoryRenderStep:
    """Bước dựng ba lượt qua file với worker Video Factory: giọng → motion → dựng.

    ``start`` ghi ``voice.request`` ghim digest kịch bản đã duyệt. ``status`` theo dõi:
    khi worker ghi ``voice.done``, bước này đọc thời lượng giọng thật trong ``voice.json``,
    gọi vai trò LLM ``motion`` viết ``composition.html`` (lỗi, hết hạn mức hoặc thiếu
    key thì dùng preset, D4) rồi ghi ``render.request``; sau đó đọc ``render.done`` /
    ``render.failed`` như trước. Nạp ``protocol.py`` động (không import package Video
    Factory) để Ops không phụ thuộc vào mã container.

    Lỗi **lúc dựng** (renderer, timeout, hết bộ nhớ) giữ nguyên ``composition.html`` +
    ``render.request`` để lần thử sau chỉ dựng lại, không gọi lại model ``motion``. Chỉ
    lỗi composition/script/giọng (``static_check``, ``bad_script``, ``voice_stale``) mới
    bỏ chúng. Số lần gọi model ``motion`` cho mỗi cặp (digest kịch bản, digest
    ``voice.json``) được đếm trong SQLite, tối đa :data:`MAX_MOTION_ATTEMPTS`; quá hạn
    thì dùng preset.
    """

    def __init__(
        self,
        root: str | Path | None = None,
        *,
        video_factory_dir: str | Path | None = None,
        voice: str = "vieneu-default",
        environ: Mapping[str, str] | None = None,
        transport=None,
        motion_client_factory: Callable[..., Any] | None = None,
        store: DispatcherStore | None = None,
        images_enabled: bool | None = None,
        director_client_factory: Callable[..., Any] | None = None,
        director_runner: Callable[..., Any] | None = None,
        director_clock: Callable[[], float] | None = None,
    ) -> None:
        self._root = package.packages_root(root)
        # Mặc định đọc IMAGE_FACTORY_ENABLED từ environ; tắt thì cảnh ai_image dùng preset như trước.
        if images_enabled is None:
            images_enabled = _enabled((environ or {}).get(IMAGE_FACTORY_ENABLED_ENV))
        self._images_enabled = bool(images_enabled)
        self._video_factory_dir = (
            Path(video_factory_dir) if video_factory_dir is not None else None
        )
        self._voice = voice
        self._environ = dict(environ) if environ is not None else None
        self._transport = transport
        self._motion_client_factory = motion_client_factory
        self._store = store
        self._protocol: ModuleType | None = None
        self._local_motion_attempts: dict[tuple[str, str, str], int] = {}
        # T070 slice 2: cặp (kịch bản, giọng) đã chạy Đạo diễn dựng trong tiến trình này.
        # Ghi **trước** khi chạy để một lần ghi ``director.json`` lỗi không làm lượt sau
        # gọi lại ffmpeg + model cho cùng cặp (hạn cứng một vòng).
        self._local_director_rounds: set[tuple[str, str, str]] = set()
        # T070 slice 2: Đạo diễn dựng dùng client/ffmpeg/đồng hồ tiêm được trong test.
        self._director_client_factory = director_client_factory
        self._director_runner = director_runner
        self._director_clock = director_clock or time.monotonic

    def _record_step(
        self,
        content_id: str,
        step: str,
        outcome: str,
        *,
        detail: object = None,
        ref: str | None = None,
    ) -> None:
        """Ghi bước con best-effort; không có store hoặc lỗi ghi thì chỉ WARNING.

        Bước dựng không bao giờ được đổi kết quả vì một dòng nhật ký: mọi lỗi ở đây
        bị nuốt và ghi log, đúng như ``_save_director_review``.
        """
        if self._store is None:
            return
        try:
            self._store.record_step_event(
                content_id,
                step=step,
                outcome=outcome,
                detail=detail,
                ref=ref,
            )
        except Exception:
            logging.warning(
                "Dựng %s: không ghi được bước con %s; bỏ qua", content_id, step
            )

    def _load_protocol(self) -> ModuleType:
        if self._protocol is not None:
            return self._protocol
        directory = self._video_factory_dir
        if directory is None:
            directory = Path(__file__).resolve().parents[2] / "services" / "video-factory"
        path = Path(directory) / "protocol.py"
        if not path.is_file():
            raise StepError(f"không thấy protocol.py của Video Factory: {path}")
        spec = importlib.util.spec_from_file_location(
            "_video_factory_protocol_dispatcher", path
        )
        if spec is None or spec.loader is None:
            raise StepError(f"không nạp được {path}")
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except Exception as exc:
            raise StepError(
                f"không nạp được protocol.py: {type(exc).__name__}"
            ) from None
        self._protocol = module
        return module

    def approve_script(self, content_id: str) -> None:
        try:
            manifest = package.read_manifest(self._root, content_id)
        except package.PackageError as exc:
            raise StepError(f"không đọc được manifest: {exc}") from None
        state = manifest.get("state")
        if state == "script_approved":
            return
        if state != "draft":
            raise StepError(
                f"gói {content_id} đang ở state {state!r};"
                " không chốt duyệt kịch bản"
            )
        manifest["state"] = "script_approved"
        try:
            package.write_manifest(self._root, content_id, manifest)
        except package.PackageError as exc:
            raise StepError(f"không ghi được manifest: {exc}") from None

    def start(self, content_id: str, script_hash: str, now: float) -> str:
        """Ghi ``voice.request`` ghim digest; trả token là mtime của yêu cầu giọng.

        Dùng lại yêu cầu giọng **cùng digest** đang chờ hoặc đã xong (Ops chết trước khi
        lưu token, hoặc thử lại sau khi lượt dựng lỗi). Lỗi lúc dựng giữ nguyên
        ``composition.html`` + ``render.request`` để lần sau chỉ dựng lại; lỗi
        composition/script/giọng bỏ chúng để ``status`` viết composition mới.
        ``voice_stale`` bỏ giọng đã lưu và ghi ``voice.request`` mới, không dùng lại.
        """
        if not isinstance(script_hash, str) or not script_hash.strip():
            raise StepError("yêu cầu dựng phải có digest kịch bản")
        pinned = script_hash.strip()
        protocol = self._load_protocol()
        try:
            directory = protocol.package_dir(self._root, content_id)
            voice_request = directory / protocol.VOICE_REQUEST_NAME
            if (
                voice_request.is_file()
                and not voice_request.is_symlink()
                and _request_script_hash(voice_request) == pinned
            ):
                voice_ns = voice_request.stat().st_mtime_ns
                voice_done_ns = _mtime_ns(directory / protocol.VOICE_DONE_NAME)
                if protocol.voice_request_is_pending(directory) or (
                    voice_done_ns is not None and voice_done_ns >= voice_ns
                ):
                    failure = _render_failure_reason(protocol, directory)
                    if failure == "voice_stale":
                        # Giọng đã lưu hỏng/khác bản: tạo lại giọng rồi mới dựng.
                        self._drop_render(protocol, directory)
                        self._drop_composition(protocol, directory)
                        self._drop_voice_artifacts(protocol, directory)
                    else:
                        if failure in _STALE_COMPOSITION_REASONS:
                            self._drop_render(protocol, directory)
                            self._drop_composition(protocol, directory)
                        elif failure is not None:
                            # Chỉ giữ composition + yêu cầu khi đúng cặp kịch bản/giọng.
                            if self._render_voice_matches(protocol, directory):
                                _unlink_quietly(directory / protocol.FAILED_NAME)
                            else:
                                self._drop_render(protocol, directory)
                                self._drop_composition(protocol, directory)
                        elif not self._render_reusable(protocol, directory, pinned):
                            self._drop_render(protocol, directory)
                        # Hình AI của cùng bản kịch bản: giữ nếu đã xong, ghi lại nếu lỗi/thiếu.
                        self._ensure_image_request(protocol, directory, pinned)
                        return str(voice_ns)
            protocol.safe_file(
                self._root, content_id, protocol.SCRIPT_NAME, must_exist=True
            )
            # Giọng/dựng của kịch bản khác hoặc đã lỗi: bỏ để token mới không bị coi là xong.
            self._drop_render(protocol, directory)
            self._drop_composition(protocol, directory)
            self._drop_voice_artifacts(protocol, directory)
            # Hình của đúng bản kịch bản này vẫn dùng được (vd lỗi chỉ ở giọng): giữ lại.
            self._drop_image_artifacts(protocol, directory, keep_hash=pinned)
            # Hình chạy song song với giọng; ghi trước yêu cầu giọng (token là mtime của giọng).
            self._ensure_image_request(protocol, directory, pinned)
            payload = {
                "version": protocol.REQUEST_VERSION,
                "content_id": content_id,
                "script": protocol.SCRIPT_NAME,
                "script_hash": pinned,
                "voice": self._voice,
                "created_at": datetime.now(timezone.utc).isoformat(
                    timespec="seconds"
                ),
                "dispatcher": {"requested_at": float(now)},
            }
            path = protocol.atomic_write_json(voice_request, payload)
            token = str(path.stat().st_mtime_ns)
            self._record_step(
                content_id, STEP_VOICE, STEP_OUTCOME_STARTED, ref=token
            )
            return token
        except StepError:
            raise
        except Exception as exc:
            raise StepError(f"không ghi được voice.request: {exc}") from None

    def reset(self, content_id: str) -> None:
        protocol = self._load_protocol()
        try:
            from content import package_paths

            directory = protocol.package_dir(self._root, content_id)
            for name in (
                protocol.REQUEST_NAME,
                protocol.DONE_NAME,
                protocol.FAILED_NAME,
                protocol.VOICE_REQUEST_NAME,
                protocol.VOICE_DONE_NAME,
                protocol.VOICE_FAILED_NAME,
                protocol.VOICE_MANIFEST_NAME,
                *sorted(package_paths.DIRECTOR_ARTIFACT_NAMES),
            ):
                _unlink_quietly(directory / name)
            voice_dir = directory / protocol.VOICE_DIR_NAME
            if voice_dir.is_symlink():
                voice_dir.unlink()
            elif voice_dir.is_dir():
                shutil.rmtree(voice_dir, ignore_errors=True)
            self._drop_image_artifacts(protocol, directory)
            if self._store is not None:
                self._store.clear_motion_attempts(content_id)
            for key in [key for key in self._local_motion_attempts if key[0] == content_id]:
                del self._local_motion_attempts[key]
            for key in [
                key for key in self._local_director_rounds if key[0] == content_id
            ]:
                self._local_director_rounds.discard(key)
        except StepError:
            raise
        except Exception as exc:
            raise StepError(f"không xóa được yêu cầu dựng cũ: {exc}") from None

    def status(self, content_id: str, token: str) -> RenderStatus:
        protocol = self._load_protocol()
        try:
            voice_ns = int(token)
        except (TypeError, ValueError):
            return RenderStatus("failed", "token yêu cầu dựng không hợp lệ")
        try:
            directory = protocol.package_dir(self._root, content_id)
            voice_request = directory / protocol.VOICE_REQUEST_NAME
            if voice_request.is_symlink() or not voice_request.is_file():
                return RenderStatus("failed", "voice.request bị xóa")
            pinned = _request_script_hash(voice_request)
            if pinned is None:
                return RenderStatus("failed", "voice.request thiếu digest kịch bản")

            request = directory / protocol.REQUEST_NAME
            request_ns = _mtime_ns(request)
            if (
                request_ns is not None
                and request_ns >= voice_ns
                and not request.is_symlink()
                and _request_script_hash(request) == pinned
            ):
                done_ns = _mtime_ns(directory / protocol.DONE_NAME)
                if done_ns is not None and done_ns >= request_ns:
                    # T070 slice 2: Đạo diễn dựng xem frame của bản dựng này; nếu nó đổi
                    # beat thì yêu cầu mới hơn ``render.done`` nên lần sau dựng lại.
                    if self._maybe_run_director(protocol, directory, request):
                        return RenderStatus("pending")
                    self._record_step(
                        content_id, STEP_RENDER, STEP_OUTCOME_OK, ref=str(done_ns)
                    )
                    return RenderStatus("done")
                failed_ns = _mtime_ns(directory / protocol.FAILED_NAME)
                if failed_ns is not None and failed_ns >= request_ns:
                    payload = _read_json_object(directory / protocol.FAILED_NAME)
                    # T070 slice 2: lượt dựng lại sau Đạo diễn lỗi thì trả bản dựng trước
                    # Đạo diễn về một lần (không vòng lặp), để một composition hỏng không
                    # làm hỏng cả job.
                    if self._maybe_revert_director(protocol, directory, request, payload):
                        return RenderStatus("pending")
                    self._record_step(
                        content_id,
                        STEP_RENDER,
                        STEP_OUTCOME_FAILED,
                        detail=_failure_detail(payload),
                        ref=str(failed_ns),
                    )
                    return RenderStatus(
                        "failed",
                        _failure_detail(payload),
                        reason=_failure_reason(payload),
                    )
                return RenderStatus("pending")

            voice_done_ns = _mtime_ns(directory / protocol.VOICE_DONE_NAME)
            voice_failed_ns = _mtime_ns(directory / protocol.VOICE_FAILED_NAME)
            if voice_failed_ns is not None and voice_failed_ns >= voice_ns and (
                voice_done_ns is None or voice_failed_ns >= voice_done_ns
            ):
                payload = _read_json_object(directory / protocol.VOICE_FAILED_NAME)
                self._record_step(
                    content_id,
                    STEP_VOICE,
                    STEP_OUTCOME_FAILED,
                    detail="giọng: " + _failure_detail(payload),
                    ref=str(voice_failed_ns),
                )
                return RenderStatus(
                    "failed",
                    "giọng: " + _failure_detail(payload),
                    reason=_failure_reason(payload),
                    total_s=_seconds_value(payload, "total_s"),
                    limit_s=_seconds_value(payload, "limit_s"),
                )
            images = (
                self._image_state(protocol, directory, pinned) if self._images_enabled else None
            )
            if images is not None and images[0] == "failed":
                payload = images[1]
                return RenderStatus(
                    "failed",
                    "hình AI: " + _failure_detail(payload),
                    reason=_failure_reason(payload),
                )
            images_ready = images is None or images[0] == "done"
            if images_ready and voice_done_ns is not None and voice_done_ns >= voice_ns:
                try:
                    self._compose(directory, pinned)
                except _ScriptChangedError as exc:
                    return RenderStatus(
                        "failed", str(exc), reason="script_changed"
                    )
            return RenderStatus("pending")
        except Exception as exc:
            return RenderStatus("failed", f"không đọc được kết quả dựng: {exc}")

    # -- lượt motion -------------------------------------------------------
    def _maybe_run_director(
        self, protocol: ModuleType, directory: Path, request: Path
    ) -> bool:
        """Chạy Đạo diễn dựng một vòng cho bản dựng vừa xong; trả True nếu ghi yêu cầu mới.

        Công tắc ``RENDER_DIRECTOR_ENABLED`` mặc định tắt: khi tắt, đường ``done`` giữ
        nguyên như trước (không đọc/ghi thêm file). Đã có khối ``director`` trong
        ``render.request`` hoặc ``director.json`` ghim đúng digest/cặp (kịch bản, giọng)
        thì không chạy lại — hạn cứng **một** vòng cho mỗi cặp, kể cả khi ghi
        ``director.json`` lỗi (cặp đã chạy được ghi trong tiến trình trước khi gọi model).
        Mọi lỗi đều bị nuốt và chỉ ghi WARNING: Đạo diễn không bao giờ làm hỏng hay chậm
        bước dựng. Lô ghi đổi beat mang thêm bản sao trước Đạo diễn
        (``*.pre-director.*``); ``status`` dùng chúng để trả bản cũ về khi lượt dựng lại
        lỗi (:meth:`_maybe_revert_director`).
        """
        try:
            from content import package_paths, render_director

            env = self._environ if self._environ is not None else os.environ
            if not render_director.director_enabled(env):
                self._record_step(
                    directory.name,
                    STEP_RENDER_DIRECTOR,
                    STEP_OUTCOME_SKIPPED,
                    detail="disabled",
                    ref=str(_mtime_ns(request)),
                )
                return False
            payload = dict(_read_json_object(request) or {})
            digest = _file_digest(request)
            if not payload or digest is None:
                return False
            record = _read_json_object(directory / render_director.DIRECTOR_NAME)
            if render_director.already_reviewed(record, payload, digest):
                return False
            script_hash = payload.get("script_hash")
            voice_digest = payload.get("voice_digest")
            round_key = (
                directory.name,
                script_hash if isinstance(script_hash, str) else "",
                voice_digest if isinstance(voice_digest, str) else "",
            )
            # Ghi trước khi chạy: ghi ``director.json`` lỗi không được làm lượt sau gọi
            # lại ffmpeg + model cho cùng cặp (hạn cứng một vòng).
            if round_key in self._local_director_rounds:
                return False
            plan = _read_json_object(directory / render_director.SCENE_PLAN_NAME)
            report = _read_json_object(directory / protocol.REPORT_NAME) or {}
            composition = _read_text_quietly(directory / protocol.COMPOSITION_NAME)
            raw_assets = payload.get("assets")
            assets = (
                [str(item) for item in raw_assets]
                if isinstance(raw_assets, list)
                else []
            )
            self._local_director_rounds.add(round_key)
            outcome = render_director.run(
                video_path=directory / protocol.VIDEO_NAME,
                report=report,
                scene_plan=plan,
                composition_html=composition,
                assets=assets,
                client_factory=self._director_client_factory,
                transport=self._transport,
                runner=self._director_runner,
                environ=env,
                clock=self._director_clock,
            )
            record = outcome.as_record(
                render_request_sha256=digest,
                script_hash=script_hash if isinstance(script_hash, str) else None,
                voice_digest=voice_digest if isinstance(voice_digest, str) else None,
            )
            files = {
                protocol.safe_file(
                    self._root, directory.name, render_director.DIRECTOR_NAME
                ): _json_bytes(record)
            }
            changed = (
                outcome.status == render_director.STATUS_CHANGED
                and isinstance(outcome.html, str)
                and isinstance(outcome.plan, Mapping)
            )
            if changed:
                new_request = dict(payload)
                new_request["created_at"] = datetime.now(timezone.utc).isoformat(
                    timespec="seconds"
                )
                new_request["director"] = outcome.as_request_block()
                # Bản sao trước Đạo diễn phải đọc trước khi ghi đè composition/plan.
                for source, backup in (
                    (
                        protocol.COMPOSITION_NAME,
                        package_paths.PRE_DIRECTOR_COMPOSITION_NAME,
                    ),
                    (
                        package_paths.SCENE_PLAN_NAME,
                        package_paths.PRE_DIRECTOR_SCENE_PLAN_NAME,
                    ),
                    (protocol.REQUEST_NAME, package_paths.PRE_DIRECTOR_REQUEST_NAME),
                ):
                    data = _read_bytes_quietly(directory / source)
                    if data is None:
                        raise StepError(f"thiếu {source} để sao lưu trước Đạo diễn")
                    files[
                        protocol.safe_file(self._root, directory.name, backup)
                    ] = data
                files[
                    protocol.safe_file(
                        self._root, directory.name, protocol.COMPOSITION_NAME
                    )
                ] = outcome.html.encode("utf-8")
                files[
                    protocol.safe_file(
                        self._root, directory.name, package_paths.SCENE_PLAN_NAME
                    )
                ] = _json_bytes(outcome.plan)
                files[
                    protocol.safe_file(self._root, directory.name, protocol.REQUEST_NAME)
                ] = _json_bytes(new_request)
                # Marker cũ không được sống qua lô ghi: một ``render.done`` cũ làm
                # ``status`` báo done cho composition chưa dựng (đồng hồ lùi, Ops chết).
                # Yêu cầu ghi cuối cùng nên mtime của nó mới nhất trong gói.
                _unlink_quietly(directory / protocol.DONE_NAME)
                _unlink_quietly(directory / protocol.FAILED_NAME)
                package_paths.write_files_atomically(files)
                # T070 slice 3: một vòng đổi beat cũng là một quan sát của Đạo diễn.
                self._save_director_review(
                    directory,
                    outcome.status,
                    model=outcome.model,
                    prompt_version=outcome.prompt_version,
                    reason=outcome.reason,
                    requests=outcome.requests,
                    scenes_reviewed=outcome.scenes_reviewed,
                    scenes_changed=outcome.scenes_changed,
                    scenes=outcome.scenes,
                )
                self._record_step(
                    directory.name,
                    STEP_RENDER_DIRECTOR,
                    STEP_OUTCOME_OK,
                    detail="beats changed; re-render requested",
                    ref=str(digest),
                )
                return True
            if outcome.status == render_director.STATUS_SKIPPED:
                logging.warning(
                    "Đạo diễn dựng %s: bỏ qua (%s)", directory.name, outcome.reason
                )
            package_paths.write_files_atomically(files)
            self._save_director_review(
                directory,
                outcome.status,
                model=outcome.model,
                prompt_version=outcome.prompt_version,
                reason=outcome.reason,
                requests=outcome.requests,
                scenes_reviewed=outcome.scenes_reviewed,
                scenes_changed=outcome.scenes_changed,
                scenes=outcome.scenes,
            )
            if outcome.status == render_director.STATUS_SKIPPED:
                self._record_step(
                    directory.name,
                    STEP_RENDER_DIRECTOR,
                    STEP_OUTCOME_SKIPPED,
                    detail=outcome.reason or "skipped",
                    ref=str(digest),
                )
            else:
                self._record_step(
                    directory.name,
                    STEP_RENDER_DIRECTOR,
                    STEP_OUTCOME_OK,
                    detail="composition accepted",
                    ref=str(digest),
                )
            return False
        except Exception as exc:
            logging.warning(
                "Đạo diễn dựng %s: bỏ qua (lỗi %s)",
                directory.name,
                type(exc).__name__,
            )
            failed_ref = _file_digest(request)
            self._record_step(
                directory.name,
                STEP_RENDER_DIRECTOR,
                STEP_OUTCOME_FAILED,
                detail=f"{type(exc).__name__}: {_tail(str(exc))}",
                ref=str(failed_ref) if failed_ref is not None else None,
            )
            return False

    def _save_director_review(
        self,
        directory: Path,
        status: str,
        *,
        model: str = "",
        prompt_version: str = "",
        reason: str | None = None,
        requests: int = 0,
        scenes_reviewed: int = 0,
        scenes_changed: int = 0,
        scenes: object = (),
    ) -> None:
        """Ghi một quan sát của Đạo diễn vào DB review của T063 (T070 slice 3).

        Chỉ gọi khi ``RENDER_DIRECTOR_ENABLED`` bật (tức Đạo diễn đã chạy); DB lấy cùng
        biến ``VIDEO_REVIEW_STATE_DB`` với bước review frame. Mọi lỗi (thiếu quyền, đĩa,
        DB hỏng) chỉ thành **một** dòng WARNING: quan sát không bao giờ được đổi
        ``RenderStatus`` và không có lần thử lại vì hạn một vòng của ``director.json`` đã
        chặn. Lần ghi chạy đồng bộ trong ``status``: DB đang bị tiến trình khác khoá có thể
        làm lượt này chờ tới ``busy_timeout`` của store (vài giây), không treo.
        """
        try:
            from video_reviews import (  # noqa: PLC0415
                VideoReviewStore,
                channel_from_content_id,
                db_path_from_env,
            )

            env = self._environ if self._environ is not None else os.environ
            store = VideoReviewStore(db_path_from_env(env))
            try:
                store.save_director_review(
                    content_id=directory.name,
                    channel=channel_from_content_id(directory.name),
                    model=model,
                    prompt_version=prompt_version,
                    status=status,
                    reason=reason,
                    requests=requests,
                    scenes_reviewed=scenes_reviewed,
                    scenes_changed=scenes_changed,
                    created_at=time.time(),
                    scenes=_director_scene_rows(scenes),
                )
            finally:
                store.close()
        except Exception as exc:
            logging.warning(
                "Đạo diễn dựng %s: không ghi được nhận xét vào DB review (%s)",
                directory.name,
                type(exc).__name__,
            )

    def _maybe_revert_director(
        self,
        protocol: ModuleType,
        directory: Path,
        request: Path,
        failure: Mapping[str, Any] | None,
    ) -> bool:
        """Trả bản dựng trước Đạo diễn về khi lượt dựng lại lỗi; True nếu đã khôi phục.

        Chỉ áp dụng khi ``render.request`` mang khối ``director`` (tức là lượt dựng lại
        sau Đạo diễn) và cả ba bản sao ``*.pre-director.*`` còn nguyên. Composition, kế
        hoạch và yêu cầu cũ được ghi lại nguyên tử, yêu cầu ghi **cuối** và mang
        ``director_reverted: {reason}`` để Đạo diễn không bao giờ xem lại bản đó; marker
        ``render.done``/``render.failed`` bị xoá trước khi ghi nên không còn trạng thái cũ.
        Bản sao bị xoá sau khi khôi phục: một lần lỗi nữa đi đường ``failed`` bình thường,
        không vòng lặp. Lỗi khôi phục thì trả False — ``status`` báo lỗi như trước.
        """
        try:
            from content import package_paths

            payload = _read_json_object(request)
            if payload is None or not isinstance(payload.get("director"), Mapping):
                return False
            failed_ref = _file_digest(request)
            backups: dict[str, bytes] = {}
            for name in (
                package_paths.PRE_DIRECTOR_COMPOSITION_NAME,
                package_paths.PRE_DIRECTOR_SCENE_PLAN_NAME,
                package_paths.PRE_DIRECTOR_REQUEST_NAME,
            ):
                data = _read_bytes_quietly(directory / name)
                if data is None:
                    return False
                backups[name] = data
            try:
                restored = json.loads(
                    backups[package_paths.PRE_DIRECTOR_REQUEST_NAME].decode("utf-8")
                )
            except (UnicodeDecodeError, json.JSONDecodeError):
                return False
            if not isinstance(restored, Mapping):
                return False
            if (
                restored.get("script_hash") != payload.get("script_hash")
                or restored.get("voice_digest") != payload.get("voice_digest")
            ):
                # Bản sao của bản dựng khác thì không trả về: ở lại đường failed như trước.
                return False
            reason = _failure_reason(failure) or "render_failed"
            restored_request = dict(restored)
            restored_request.pop("director", None)
            restored_request["created_at"] = datetime.now(timezone.utc).isoformat(
                timespec="seconds"
            )
            restored_request["director_reverted"] = {"reason": reason}
            record = dict(_read_json_object(directory / package_paths.DIRECTOR_NAME) or {})
            record.setdefault("version", 1)
            record["status"] = "reverted"
            record["reason"] = reason
            files = {
                protocol.safe_file(
                    self._root, directory.name, protocol.COMPOSITION_NAME
                ): backups[package_paths.PRE_DIRECTOR_COMPOSITION_NAME],
                protocol.safe_file(
                    self._root, directory.name, package_paths.SCENE_PLAN_NAME
                ): backups[package_paths.PRE_DIRECTOR_SCENE_PLAN_NAME],
                protocol.safe_file(
                    self._root, directory.name, package_paths.DIRECTOR_NAME
                ): _json_bytes(record),
                protocol.safe_file(
                    self._root, directory.name, protocol.REQUEST_NAME
                ): _json_bytes(restored_request),
            }
            _unlink_quietly(directory / protocol.DONE_NAME)
            _unlink_quietly(directory / protocol.FAILED_NAME)
            package_paths.write_files_atomically(files)
            for name in package_paths.PRE_DIRECTOR_BACKUP_NAMES:
                _unlink_quietly(directory / name)
            # T070 slice 3: hàng `reverted` chỉ là lịch sử; cảnh và số liệu của lượt
            # `changed` không bị chép lại (nhãn và tổng không bị đếm hai lần).
            self._save_director_review(
                directory,
                "reverted",
                model=str(record.get("model") or ""),
                prompt_version=str(record.get("prompt_version") or ""),
                reason=reason,
            )
            self._record_step(
                directory.name,
                STEP_RENDER_DIRECTOR,
                STEP_OUTCOME_FAILED,
                detail=f"reverted to the previous render: {reason}",
                ref=str(failed_ref) if failed_ref is not None else None,
            )
        except Exception as exc:
            logging.warning(
                "Đạo diễn dựng %s: không khôi phục được bản dựng trước (%s)",
                directory.name,
                type(exc).__name__,
            )
            return False
        logging.warning(
            "Đạo diễn dựng %s: lượt dựng lại lỗi (%s); trả bản dựng trước Đạo diễn về"
            " và dựng lại một lần",
            directory.name,
            reason,
        )
        return True

    def _compose(self, directory: Path, pinned: str) -> None:
        """Viết composition khớp giọng đã lưu và ghi ``render.request`` ghim ``pinned``.

        Model ``motion`` lỗi, hết hạn mức hoặc không dựng được client (thiếu key/model)
        thì dùng preset cho mọi cảnh để video vẫn xong (D4, 0 USD); lý do ghi trong yêu cầu.
        Số lần gọi model ``motion`` cho cặp (kịch bản, giọng) đếm trong DB; quá
        :data:`MAX_MOTION_ATTEMPTS` thì không gọi nữa mà dùng preset.
        """
        import yaml

        from content import motion

        protocol = self._load_protocol()
        manifest = _read_json_object(directory / protocol.VOICE_MANIFEST_NAME)
        if manifest is None:
            raise StepError("voice.done có nhưng thiếu voice.json hợp lệ")
        # Digest Ops và worker cùng dạng ``sha256:`` trên byte của script.yaml.
        if manifest.get("script_hash") != pinned:
            raise StepError("giọng đã lưu không thuộc bản kịch bản đã duyệt")
        durations = manifest.get("scene_durations")
        if not isinstance(durations, Mapping) or not durations:
            raise StepError("voice.json thiếu thời lượng từng cảnh")
        current_digest = _script_digest(self._root, directory.name)
        if current_digest is None:
            raise StepError("không đọc được digest script.yaml hiện tại")
        if current_digest != pinned:
            raise _ScriptChangedError(pinned, current_digest)
        voice_digest = _file_digest(directory / protocol.VOICE_MANIFEST_NAME)
        if voice_digest is None:
            raise StepError("không đọc được digest voice.json")
        # T078: giọng đã xong và đúng bản kịch bản đã duyệt — mốc bắt đầu lượt motion.
        self._record_step(
            directory.name, STEP_VOICE, STEP_OUTCOME_OK, ref=voice_digest
        )
        script_path = protocol.safe_file(
            self._root, directory.name, protocol.SCRIPT_NAME, must_exist=True
        )
        try:
            script = yaml.safe_load(script_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            raise StepError(f"không đọc được script.yaml: {exc}") from None
        common = {
            "package_dir": directory,
            "script": script,
            "scene_durations": durations,
            "voice": self._voice,
            "script_hash": pinned,
            "voice_digest": voice_digest,
        }
        sentence_durations = _voice_sentence_durations(manifest.get("sentences"))
        attempts = self._motion_attempts(directory.name, pinned, voice_digest)
        if attempts >= MAX_MOTION_ATTEMPTS:
            reason = (
                f"đã dùng {attempts} request motion cho bản kịch bản và giọng này;"
                " dùng preset"
            )
        else:
            try:
                client = self._motion_client(
                    max_requests=max(1, MAX_MOTION_ATTEMPTS - attempts)
                )
            except Exception as exc:
                reason = f"không có client motion: {exc}"
            else:
                # Ghi trước request đầu: Ops chết giữa lượt vẫn tính vào hạn mức.
                self._record_motion_attempt(directory.name, pinned, voice_digest)
                used_before = int(getattr(client, "requests_used", 0))
                try:
                    motion.run_motion(
                        client=client,
                        sentence_durations=sentence_durations,
                        **common,
                    )
                    self._record_step(
                        directory.name,
                        STEP_MOTION,
                        STEP_OUTCOME_OK,
                        ref=voice_digest,
                    )
                    return
                except Exception as exc:
                    reason = f"motion lỗi: {type(exc).__name__}: {_tail(str(exc))}"
                finally:
                    used = int(getattr(client, "requests_used", used_before)) - used_before
                    if used > 1:
                        self._record_motion_attempt(
                            directory.name,
                            pinned,
                            voice_digest,
                            count=min(used - 1, MAX_MOTION_ATTEMPTS),
                        )
        logging.warning("Dựng %s bằng preset: %s", directory.name, reason)
        self._record_step(
            directory.name,
            STEP_MOTION,
            STEP_OUTCOME_SKIPPED,
            detail=reason,
            ref=voice_digest,
        )
        motion.run_preset(reason=reason, **common)

    def _motion_client(self, *, max_requests: int | None = None):
        if self._motion_client_factory is not None:
            if max_requests is None:
                return self._motion_client_factory()
            return self._motion_client_factory(max_requests=max_requests)
        from content.http import default_transport
        from content.llm import role_client_from_env

        # Hạn mức còn lại của cặp (kịch bản, giọng) được truyền vào, không reset theo lần chạy.
        return role_client_from_env(
            "motion",
            self._transport or default_transport(),
            environ=self._environ if self._environ is not None else os.environ,
            max_requests=max_requests,
        )

    def _motion_attempts(
        self, content_id: str, script_hash: str, voice_digest: str
    ) -> int:
        if self._store is not None:
            return self._store.motion_attempts(
                content_id, script_hash, voice_digest
            )
        return self._local_motion_attempts.get(
            (content_id, script_hash, voice_digest), 0
        )

    def _record_motion_attempt(
        self,
        content_id: str,
        script_hash: str,
        voice_digest: str,
        *,
        count: int = 1,
    ) -> None:
        if self._store is not None:
            self._store.record_motion_attempt(
                content_id, script_hash, voice_digest, time.time(), count=count
            )
            return
        key = (content_id, script_hash, voice_digest)
        self._local_motion_attempts[key] = (
            self._local_motion_attempts.get(key, 0) + count
        )

    @staticmethod
    def _render_voice_matches(protocol: ModuleType, directory: Path) -> bool:
        request = directory / protocol.REQUEST_NAME
        if request.is_symlink() or not request.is_file():
            return False
        pinned = _request_voice_digest(request)
        current = _file_digest(directory / protocol.VOICE_MANIFEST_NAME)
        return pinned is not None and current is not None and pinned == current

    @staticmethod
    def _render_reusable(protocol: ModuleType, directory: Path, pinned: str) -> bool:
        request = directory / protocol.REQUEST_NAME
        if request.is_symlink() or not request.is_file():
            return False
        if _request_script_hash(request) != pinned:
            return False
        request_ns = request.stat().st_mtime_ns
        done_ns = _mtime_ns(directory / protocol.DONE_NAME)
        return protocol.request_is_pending(directory) or (
            done_ns is not None and done_ns >= request_ns
        )

    @staticmethod
    def _drop_render(protocol: ModuleType, directory: Path) -> None:
        for name in (protocol.REQUEST_NAME, protocol.DONE_NAME, protocol.FAILED_NAME):
            _unlink_quietly(directory / name)

    @staticmethod
    def _drop_composition(protocol: ModuleType, directory: Path) -> None:
        _unlink_quietly(directory / protocol.COMPOSITION_NAME)

    @staticmethod
    def _drop_voice_artifacts(protocol: ModuleType, directory: Path) -> None:
        for name in (
            protocol.VOICE_DONE_NAME,
            protocol.VOICE_FAILED_NAME,
            protocol.VOICE_MANIFEST_NAME,
        ):
            _unlink_quietly(directory / name)
        voice_dir = directory / protocol.VOICE_DIR_NAME
        if voice_dir.is_symlink():
            voice_dir.unlink()
        elif voice_dir.is_dir():
            shutil.rmtree(voice_dir, ignore_errors=True)

    # -- lượt hình AI (image-factory) ----------------------------------------
    def _ensure_image_request(
        self, protocol: ModuleType, directory: Path, pinned: str
    ) -> None:
        """Ghi ``image.request`` cho cảnh ``ai_image`` nếu chưa có yêu cầu dùng được.

        Kịch bản không có cảnh ``ai_image`` thì không ghi gì. Yêu cầu cùng digest đang chờ hoặc
        đã xong được giữ; lỗi (``images.failed`` mới hơn yêu cầu) hoặc digest khác thì ghi lại.
        """
        if not self._images_enabled:
            return
        jobs = _image_jobs(self._root, directory.name, protocol)
        if not jobs:
            return
        request = directory / protocol.IMAGE_REQUEST_NAME
        if (
            request.is_file()
            and not request.is_symlink()
            and _request_script_hash(request) == pinned
        ):
            request_ns = _mtime_ns(request)
            failed_ns = _mtime_ns(directory / protocol.IMAGE_FAILED_NAME)
            if request_ns is not None and (failed_ns is None or failed_ns < request_ns):
                return
        protocol.atomic_write_json(
            request,
            {
                "version": protocol.REQUEST_VERSION,
                "content_id": directory.name,
                "script_hash": pinned,
                "images": jobs,
                "budget_seconds": self._image_budget(),
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            },
        )

    def _image_budget(self) -> int:
        try:
            value = int((self._environ or {}).get("IMAGE_PASS_BUDGET_SECONDS", "600"))
            return value if 1 <= value <= 3600 else 600
        except (TypeError, ValueError):
            return 600

    @staticmethod
    def _image_state(
        protocol: ModuleType, directory: Path, pinned: str
    ) -> tuple[str, Mapping[str, Any] | None] | None:
        """``None`` nếu gói không cần hình AI; nếu có: ``("pending"|"done"|"failed", payload)``."""
        request = directory / protocol.IMAGE_REQUEST_NAME
        if request.is_symlink() or not request.is_file():
            return None
        if _request_script_hash(request) != pinned:
            return ("failed", {"reason": "image_stale", "message": "image.request không thuộc bản kịch bản đã duyệt"})
        request_ns = _mtime_ns(request) or 0
        failed_ns = _mtime_ns(directory / protocol.IMAGE_FAILED_NAME)
        done_ns = _mtime_ns(directory / protocol.IMAGE_DONE_NAME)
        if failed_ns is not None and failed_ns >= request_ns and (done_ns is None or failed_ns >= done_ns):
            return ("failed", _read_json_object(directory / protocol.IMAGE_FAILED_NAME))
        if done_ns is not None and done_ns >= request_ns:
            manifest = _read_json_object(directory / protocol.IMAGE_MANIFEST_NAME)
            if manifest is None or manifest.get("script_hash") != pinned:
                return ("failed", {"reason": "image_stale", "message": "images.json không khớp bản kịch bản đã duyệt"})
            return ("done", manifest)
        payload = _read_json_object(request)
        budget = payload.get("budget_seconds") if payload else None
        marker = directory / protocol.IMAGE_INPROGRESS_NAME
        heartbeat_ns = max(request_ns, _mtime_ns(marker) or 0)
        if (isinstance(budget, int) and not isinstance(budget, bool) and 1 <= budget <= 3600
                and time.time() - heartbeat_ns / 1_000_000_000 > budget + 300):
            with protocol._locked_directory(directory):
                # Recheck while holding the same lock as the worker's final publication.
                if not protocol.image_request_is_pending(directory):
                    reread = True
                elif (_mtime_ns(request) != request_ns or
                      time.time() - max(request_ns, _mtime_ns(marker) or 0) / 1_000_000_000 <= budget + 300):
                    return ("pending", None)
                else:
                    reread = False
                if not reread:
                    _unlink_quietly(marker)
                    assets = directory / protocol.ASSETS_DIR_NAME
                    if assets.is_dir() and not assets.is_symlink():
                        for path in assets.glob("ai-*.png"):
                            if path.is_file() and not path.is_symlink():
                                _unlink_quietly(path)
                    jobs = payload.get("images", [])
                    fallbacks = [{"scene_id": item["scene_id"], "reason": "image_timeout"}
                                 for item in jobs if isinstance(item, Mapping) and isinstance(item.get("scene_id"), str)]
                    protocol.atomic_write_json(directory / protocol.IMAGE_MANIFEST_NAME, {
                        "version": protocol.REQUEST_VERSION, "content_id": directory.name,
                        "script_hash": pinned, "images": [], "fallbacks": fallbacks,
                    })
                    protocol.atomic_write_json(directory / protocol.IMAGE_DONE_NAME, {
                        "version": protocol.REQUEST_VERSION, "content_id": directory.name, "status": "done", "images": 0,
                    })
                    return ("done", _read_json_object(directory / protocol.IMAGE_MANIFEST_NAME))
            if reread:
                return VideoFactoryRenderStep._image_state(protocol, directory, pinned)
        return ("pending", None)

    @staticmethod
    def _drop_image_artifacts(
        protocol: ModuleType, directory: Path, *, keep_hash: str | None = None
    ) -> None:
        """Bỏ yêu cầu và kết quả hình AI; giữ lại nếu thuộc đúng digest ``keep_hash``."""
        request = directory / protocol.IMAGE_REQUEST_NAME
        if keep_hash is not None and not request.is_symlink() and request.is_file():
            if _request_script_hash(request) == keep_hash:
                return
        for name in (
            protocol.IMAGE_REQUEST_NAME,
            protocol.IMAGE_DONE_NAME,
            protocol.IMAGE_FAILED_NAME,
            protocol.IMAGE_MANIFEST_NAME,
        ):
            _unlink_quietly(directory / name)
        assets = directory / protocol.ASSETS_DIR_NAME
        if assets.is_dir() and not assets.is_symlink():
            for path in assets.glob("ai-*.png"):
                if path.is_file() and not path.is_symlink():
                    _unlink_quietly(path)


def _image_jobs(
    root: Path, content_id: str, protocol: ModuleType
) -> list[dict[str, Any]]:
    """Yêu cầu hình cho mỗi cảnh ``ai_image`` của ``script.yaml``: prompt là ``visual.description``.

    Seed cố định theo ``content_id`` + cảnh để chạy lại ra cùng hình. Lỗi hợp đồng (thiếu mô tả,
    id cảnh sai) là ``StepError`` để Dispatcher báo lý do, không ghi yêu cầu hỏng.
    """
    import yaml

    path = protocol.safe_file(root, content_id, protocol.SCRIPT_NAME, must_exist=True)
    try:
        script = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise StepError(f"không đọc được script.yaml: {exc}") from None
    scenes = script.get("scenes") if isinstance(script, Mapping) else None
    jobs: list[dict[str, Any]] = []
    for scene in scenes if isinstance(scenes, list) else []:
        visual = scene.get("visual") if isinstance(scene, Mapping) else None
        if not isinstance(visual, Mapping) or visual.get("type") != "ai_image":
            continue
        if len(jobs) >= protocol.MAX_IMAGES_PER_REQUEST:
            break
        scene_id = str(scene.get("id") or "")
        prompt = visual.get("description")
        if not protocol.SCENE_ID_RE.fullmatch(scene_id):
            raise StepError(f"cảnh ai_image có id không hợp lệ cho hình AI: {scene_id!r}")
        if not isinstance(prompt, str) or not prompt.strip():
            raise StepError(f"cảnh ai_image {scene_id} thiếu visual.description")
        seed = int.from_bytes(
            hashlib.sha256(f"{content_id}:{scene_id}".encode("utf-8")).digest()[:4], "big"
        )
        jobs.append({
            "scene_id": scene_id,
            "prompt": prompt.strip()[: protocol.MAX_IMAGE_PROMPT_CHARS],
            "seed": seed,
        })
    return jobs


def _mtime_ns(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def _read_json_object(path: Path) -> Mapping[str, Any] | None:
    """Object JSON trong file gói; ``None`` nếu thiếu, là symlink hoặc hỏng."""
    if path.is_symlink():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, Mapping) else None


def _file_digest(path: Path) -> str | None:
    """Digest ``sha256:`` trên byte của file; ``None`` nếu thiếu/không đọc được."""
    if path.is_symlink():
        return None
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return None
    return "sha256:" + digest.hexdigest()


def _json_bytes(payload: Mapping[str, Any]) -> bytes:
    """Byte JSON ổn định cho file gói (cùng dạng ``atomic_write_json`` của protocol)."""
    return (
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def _read_text_quietly(path: Path) -> str | None:
    """Đọc UTF-8 của một file gói; ``None`` nếu thiếu, là symlink hoặc hỏng.

    Giải mã từ byte thay vì ``read_text``: chế độ text đổi CRLF thành LF, khi đó digest
    ``composition_sha256`` (tính trên byte đã ghi) không bao giờ khớp và Đạo diễn âm
    thầm bỏ qua với ``plan_stale``.
    """
    if path.is_symlink() or not path.is_file():
        return None
    try:
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _read_bytes_quietly(path: Path) -> bytes | None:
    """Đọc byte của một file gói; ``None`` nếu thiếu, là symlink hoặc hỏng."""
    if path.is_symlink() or not path.is_file():
        return None
    try:
        return path.read_bytes()
    except OSError:
        return None


def _render_failure_reason(
    protocol: ModuleType, directory: Path
) -> str | None:
    payload = _read_json_object(directory / protocol.FAILED_NAME)
    return _failure_reason(payload)


def _request_script_hash(path: Path) -> str | None:
    """Digest kịch bản đã ghim trong ``render.request``; ``None`` nếu thiếu/hỏng."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    value = payload.get("script_hash") if isinstance(payload, Mapping) else None
    return value if isinstance(value, str) and value.strip() else None


def _request_voice_digest(path: Path) -> str | None:
    """Digest ``voice.json`` đã ghim trong ``render.request``; ``None`` nếu thiếu/hỏng."""
    payload = _read_json_object(path)
    value = payload.get("voice_digest") if payload is not None else None
    return value if isinstance(value, str) and value.strip() else None


def _voice_sentence_durations(payload: object) -> dict[str, list[dict[str, object]]] | None:
    """Thời lượng và chữ từng câu theo cảnh từ ``sentences`` của ``voice.json``.

    Mỗi câu giữ ``duration_s`` và ``text`` để prompt motion chỉ đúng số câu cho model;
    ``text`` thiếu hoặc không phải chuỗi thành ``""`` (chỉ là gợi ý, không phải mốc thời
    gian). Giữ đúng thứ tự câu trong file; ``None`` khi thiếu, rỗng hoặc có phần tử
    hỏng — motion khi đó từ chối ``beats`` và dựng như trước T070. Không bao giờ ném.
    """
    if not isinstance(payload, (list, tuple)) or not payload:
        return None
    grouped: dict[str, list[dict[str, object]]] = {}
    for item in payload:
        if not isinstance(item, Mapping):
            return None
        scene_id = item.get("scene_id")
        duration = item.get("duration_s")
        if not isinstance(scene_id, str) or not scene_id.strip():
            return None
        if isinstance(duration, bool):
            return None
        try:
            value = float(duration)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
        if not math.isfinite(value) or value <= 0:
            return None
        text = item.get("text")
        grouped.setdefault(scene_id.strip(), []).append(
            {"duration_s": value, "text": text if isinstance(text, str) else ""}
        )
    return grouped or None


def _unlink_quietly(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _voice_too_long_message(status: RenderStatus) -> str:
    """Thông điệp thẻ khi giọng thật vượt giới hạn; kèm số giây đo được nếu có."""
    total = status.total_s
    limit = status.limit_s
    if (
        isinstance(total, (int, float))
        and not isinstance(total, bool)
        and isinstance(limit, (int, float))
        and not isinstance(limit, bool)
    ):
        return (
            f"Giọng thật {total:g} giây > {limit:g} giây;"
            " cần viết lại kịch bản ngắn hơn"
        )
    return "Giọng thật dài hơn giới hạn định dạng; cần viết lại kịch bản ngắn hơn"


def _failure_reason(payload: Mapping[str, Any] | None) -> str | None:
    value = payload.get("reason") if isinstance(payload, Mapping) else None
    return value.strip() if isinstance(value, str) and value.strip() else None


def _failure_message(payload: Mapping[str, Any] | None) -> str | None:
    if not isinstance(payload, Mapping):
        return None
    message = payload.get("message")
    if isinstance(message, str) and message.strip():
        return message
    errors = payload.get("errors")
    if isinstance(errors, list):
        for item in errors:
            value = item.get("message") if isinstance(item, Mapping) else item
            if isinstance(value, str) and value.strip():
                return value
    return None


def _seconds_value(
    payload: Mapping[str, Any] | None, name: str
) -> float | None:
    value = payload.get(name) if isinstance(payload, Mapping) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value >= 0 else None


def _failure_detail(payload: Mapping[str, Any] | None) -> str:
    reason = _failure_reason(payload)
    message = _failure_message(payload)
    if reason and message:
        return _truncate(f"{reason}: {message}", 400)
    if reason:
        return _truncate(reason, 400)
    if message:
        return _truncate(message, 400)
    return "video-factory báo lỗi dựng"


__all__ = [
    "ACTIVITY_FEED_VERSION",
    "ACTIVITY_FEED_MAX_BYTES",
    "ACTIVITY_FILE_ENV",
    "ACTIVITY_MAX_EVENTS_PER_JOB",
    "ACTIVITY_MAX_JOBS",
    "ACTIVITY_MIN_INTERVAL_SECONDS",
    "ACTIVITY_WINDOW_SECONDS",
    "ALLOWED_TRANSITIONS",
    "CardBrief",
    "CardBriefError",
    "CardSource",
    "CardUpdater",
    "ContentCard",
    "DEFAULT_ACTIVITY_FILE",
    "DEFAULT_INTERVAL_SECONDS",
    "DEFAULT_RENDER_TIMEOUT_SECONDS",
    "DEFAULT_STATE_DB",
    "DEFAULT_STATUS_FILE",
    "DIRECTOR_FEED_NAME",
    "DIRECTOR_FEED_STATUSES",
    "DIRECTOR_FILE_MAX_BYTES",
    "DIRECTOR_ISSUE_LABELS",
    "Dispatcher",
    "DispatcherError",
    "DispatcherJob",
    "DispatcherSettings",
    "DispatcherStore",
    "GITHUB_TOKEN_ENV",
    "GitHubCardSource",
    "GitHubCardUpdater",
    "InlineExecutor",
    "MAX_INTERVAL_SECONDS",
    "MAX_MOTION_ATTEMPTS",
    "MAX_RENDER_TIMEOUT_SECONDS",
    "MAX_FEED_STEPS_PER_JOB",
    "MAX_STEP_DETAIL_CHARS",
    "MAX_DIRECTOR_COUNT",
    "MAX_DIRECTOR_IDENT_CHARS",
    "MAX_DIRECTOR_ISSUE_ROWS",
    "MAX_DIRECTOR_REASON_CHARS",
    "MIN_INTERVAL_SECONDS",
    "MIN_RENDER_TIMEOUT_SECONDS",
    "PackagePipelineStep",
    "PackageResult",
    "PackageStep",
    "PACKAGE_REVIEW",
    "PACKAGED",
    "QUEUED",
    "REJECTED",
    "RENDERED",
    "RENDERING",
    "RenderStatus",
    "RenderStep",
    "SCRIPT_REVIEW",
    "STATES",
    "STATUS_FILE_ENV",
    "STATUS_SNAPSHOT_MAX_AGE_SECONDS",
    "STATUS_SNAPSHOT_VERSION",
    "STEP_FACTCHECK",
    "STEP_FRAME_REVIEW",
    "STEP_MOTION",
    "STEP_NAMES",
    "STEP_OUTCOME_FAILED",
    "STEP_OUTCOME_OK",
    "STEP_OUTCOME_SKIPPED",
    "STEP_OUTCOME_STARTED",
    "STEP_OUTCOMES",
    "STEP_PACKAGE_QA",
    "STEP_RENDER",
    "STEP_RENDER_DIRECTOR",
    "STEP_VOICE",
    "StepError",
    "StepEvent",
    "TEXT_DONE",
    "TelegramApprovalChannel",
    "TextPipelineStep",
    "TextResult",
    "TextStep",
    "ThreadExecutor",
    "VideoFactoryRenderStep",
    "build_activity_feed",
    "build_status_snapshot",
    "dispatcher_settings_from_env",
    "parse_card_brief",
    "write_activity_feed",
    "write_status_snapshot",
]
