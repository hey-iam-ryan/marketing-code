"""Cấu hình Analyst đọc từ **tên** biến môi trường; không chứa token.

Token YouTube chỉ được đọc qua ``access_token_from_env`` và chỉ dùng trong header
``Authorization`` của ``metrics``. Không hàm nào in giá trị token.

Tham chiếu: ``docs/credentials.md`` (tên key) và ``infra/settings.env.example``
(cấu hình không bí mật).
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_DB = "/data/analyst.db"
DEFAULT_QUEUES = "ops=/data/ops.db"
DEFAULT_TIMEZONE = "Asia/Saigon"

ENV_ENABLED = "ANALYST_ENABLED"
ENV_DB = "ANALYST_DB"
ENV_QUEUES = "ANALYST_QUEUES"
ENV_PROPOSALS_DIR = "ANALYST_PROPOSALS_DIR"
ENV_TIMEZONE = "REPORT_TIMEZONE"
ENV_TOKEN = "YOUTUBE_ANALYST_ACCESS_TOKEN"

_TRUTHY = frozenset({"1", "true", "yes", "on"})


@dataclass(frozen=True)
class AnalystSettings:
    """Cấu hình không bí mật của Analyst.

    ``queues`` ánh xạ tên nền tảng -> đường dẫn SQLite của Ops (cùng định dạng
    ``OPS_REPORT_QUEUES``). ``proposals_dir`` là nơi ghi JSON + văn bản tiếng Việt cho
    Giám đốc duyệt; không phải nơi tự sửa Channel Bible.
    """

    db_path: str
    queues: Mapping[str, str]
    proposals_dir: str
    timezone: str = DEFAULT_TIMEZONE

    def __post_init__(self) -> None:
        for name in ("db_path", "proposals_dir"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} phải là chuỗi không rỗng")
        if not isinstance(self.queues, Mapping) or not self.queues:
            raise ValueError("queues phải có ít nhất một nền tảng")
        for name, path in self.queues.items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError("tên nền tảng trong queues phải là chuỗi không rỗng")
            if not isinstance(path, str) or not path.strip():
                raise ValueError(f"đường dẫn DB của {name!r} phải là chuỗi không rỗng")
        require_timezone(self.timezone)

    def __repr__(self) -> str:
        return (
            f"AnalystSettings(db_path={self.db_path!r},"
            f" queues={sorted(self.queues)!r}, proposals_dir={self.proposals_dir!r},"
            f" timezone={self.timezone!r})"
        )


def analyst_settings_from_env(env: Mapping[str, str]) -> Optional[AnalystSettings]:
    """Đọc cấu hình; trả ``None`` khi ``ANALYST_ENABLED`` không bật (báo cáo tắt).

    Bật bằng ``ANALYST_ENABLED=1``. ``ANALYST_DB`` mặc định ``/data/analyst.db``.
    ``ANALYST_QUEUES`` mặc định lấy ``OPS_REPORT_QUEUES`` rồi tới ``ops=/data/ops.db``.
    Cấu hình sai ném ``ValueError`` để nơi gọi fail closed.
    """
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    enabled = _env_text(env, ENV_ENABLED).casefold()
    if enabled not in _TRUTHY:
        return None
    db_path = _env_text(env, ENV_DB) or DEFAULT_DB
    queues_raw = (
        _env_text(env, ENV_QUEUES)
        or _env_text(env, "OPS_REPORT_QUEUES")
        or DEFAULT_QUEUES
    )
    proposals_dir = _env_text(env, ENV_PROPOSALS_DIR) or _default_proposals_dir(db_path)
    timezone = _env_text(env, ENV_TIMEZONE) or DEFAULT_TIMEZONE
    return AnalystSettings(
        db_path=db_path,
        queues=parse_queues(queues_raw),
        proposals_dir=proposals_dir,
        timezone=timezone,
    )


def cli_settings_from_env(env: Mapping[str, str]) -> AnalystSettings:
    """Cấu hình cho CLI chạy tay: không cần ``ANALYST_ENABLED``.

    Lệnh chạy tay là hành động có chủ đích của người vận hành, nên dùng cùng đường dẫn
    mặc định; bật/tắt phần tự động trong báo cáo vẫn do ``ANALYST_ENABLED`` quyết định.
    """
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    db_path = _env_text(env, ENV_DB) or DEFAULT_DB
    queues_raw = (
        _env_text(env, ENV_QUEUES)
        or _env_text(env, "OPS_REPORT_QUEUES")
        or DEFAULT_QUEUES
    )
    proposals_dir = _env_text(env, ENV_PROPOSALS_DIR) or _default_proposals_dir(db_path)
    timezone = _env_text(env, ENV_TIMEZONE) or DEFAULT_TIMEZONE
    return AnalystSettings(
        db_path=db_path,
        queues=parse_queues(queues_raw),
        proposals_dir=proposals_dir,
        timezone=timezone,
    )


def access_token_from_env(env: Mapping[str, str]) -> str:
    """Đọc access token YouTube theo **tên** biến; trả chuỗi rỗng khi thiếu.

    Không ghi log, không đưa token vào ``repr`` của bất kỳ đối tượng nào.
    """
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    return _env_text(env, ENV_TOKEN)


def require_timezone(value: str) -> ZoneInfo:
    """Trả ``ZoneInfo`` hợp lệ hoặc ném ``ValueError`` nêu tên biến."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timezone phải là chuỗi IANA không rỗng")
    try:
        return ZoneInfo(value.strip())
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"timezone không hợp lệ: {value!r}") from exc


def parse_queues(value: str) -> dict[str, str]:
    """Đọc ``tên=đường_dẫn`` cách nhau bằng dấu phẩy (giống ``OPS_REPORT_QUEUES``)."""
    if not isinstance(value, str):
        raise TypeError("queues phải là chuỗi tên=đường_dẫn")
    queues: dict[str, str] = {}
    for item in value.split(","):
        part = item.strip()
        if not part:
            continue
        name, separator, path = part.partition("=")
        name, path = name.strip(), path.strip()
        if not separator or not name or not path:
            raise ValueError(
                "queues phải có dạng tên=đường_dẫn, cách nhau bằng dấu phẩy"
            )
        if name in queues:
            raise ValueError(f"queues bị trùng tên nền tảng: {name!r}")
        queues[name] = path
    if not queues:
        raise ValueError("queues không có mục nào hợp lệ")
    return queues


def _default_proposals_dir(db_path: str) -> str:
    directory = os.path.dirname(db_path) or "."
    return os.path.join(directory, "analyst-proposals")


def _env_text(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError(f"{name} phải là chuỗi")
    return value.strip()
