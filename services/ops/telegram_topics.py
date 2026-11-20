"""Topic Telegram hiệu lực (T055): một topic "Phòng Marketing" hoặc hai topic cũ.

Mọi phần gửi tin của Ops (duyệt, báo cáo sáng, người kể chuyện phòng ban, nháp kịch
bản) đều đọc chat/thread của mình từ biến môi trường riêng. Hai biến tùy chọn dưới đây
gom các phần đó về **một** topic khi Giám đốc muốn cả phòng ban trao đổi ở một chỗ:

- ``TELEGRAM_SINGLE_TOPIC_CHAT_ID``: chat/group của topic chung (tùy chọn; bỏ trống thì
  mỗi phần giữ chat id đang cấu hình — đúng khi mọi topic nằm trong cùng một group).
- ``TELEGRAM_SINGLE_TOPIC_THREAD_ID``: id topic chung (topic con, > 1). **Đặt biến
  này là bật** chế độ một topic; bỏ trống thì hai topic cũ chạy y như trước (tương thích
  ngược). Id 1 (General) bị từ chối vì Telegram không gắn ``message_thread_id`` cho tin
  đến ở General, làm mọi nút duyệt và lệnh ủy quyền bị từ chối.

Chỉ dùng thư viện chuẩn. Mô-đun này không giữ token, không gọi mạng và không tự đọc
``os.environ``: nơi gọi truyền mapping vào, như mọi mô-đun cấu hình khác của Ops.

An toàn: giá trị hiệu lực được chốt **một lần lúc đọc cấu hình**, rồi các phép kiểm
callback/ủy quyền vẫn so với chính giá trị đó. Vì vậy bật một topic không nới lỏng bất
kỳ phép kiểm chat/topic nào; nút bấm hoặc lệnh ủy quyền từ topic cũ chỉ bị từ chối.

Cũng tại đây: đọc **chỉ đọc** id tin gốc của một ``content_id`` trong SQLite của người
kể chuyện (``narrator_roots``), để yêu cầu duyệt trả lời đúng chuỗi của video đó khi cả
phòng ban dùng chung một topic.
"""
from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

SINGLE_TOPIC_CHAT_ID_ENV = "TELEGRAM_SINGLE_TOPIC_CHAT_ID"
SINGLE_TOPIC_THREAD_ID_ENV = "TELEGRAM_SINGLE_TOPIC_THREAD_ID"

# Cùng dạng với ``content_id`` của gói; chặn chuỗi lạ trước khi mở SQLite.
_CONTENT_ID_RE = re.compile(r"^[a-z][a-z0-9]*-[a-z0-9][a-z0-9-]*$", re.ASCII)
_MESSAGE_ID_RE = re.compile(r"[0-9]{1,20}")
# Cùng dạng chat id với phần duyệt: topic chỉ có trong group, và nút duyệt đòi ID số.
_CHAT_ID_RE = re.compile(r"^-?[0-9]{1,20}$", re.ASCII)


class SingleTopicError(ValueError):
    """Cấu hình một topic sai dạng; nơi gọi tắt phần đó và giữ Ops chạy."""


@dataclass(frozen=True)
class SingleTopic:
    """Topic chung đang bật: thread id luôn có, chat id tùy chọn."""

    thread_id: int
    chat_id: str | None = None


def _env_text(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError(f"{name} phải là chuỗi")
    return value.strip()


def single_topic_from_env(env: Mapping[str, str]) -> SingleTopic | None:
    """Đọc cặp biến một topic; ``None`` khi chưa đặt (hai topic cũ).

    Đặt chat id mà thiếu thread id là lỗi cấu hình (không đoán topic). Thread id phải
    là số nguyên **> 1**: id 1 là topic General, nơi Telegram không gắn
    ``message_thread_id`` cho tin đến, nên mọi callback/ủy quyền sẽ bị từ chối; bắt ở
    lúc đọc cấu hình rẻ hơn nhiều so với phát hiện trên server.
    """
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    raw_thread = _env_text(env, SINGLE_TOPIC_THREAD_ID_ENV)
    raw_chat = _env_text(env, SINGLE_TOPIC_CHAT_ID_ENV)
    if not raw_thread:
        if raw_chat:
            raise SingleTopicError(
                f"{SINGLE_TOPIC_THREAD_ID_ENV} phải được đặt khi đặt"
                f" {SINGLE_TOPIC_CHAT_ID_ENV} (hoặc xóa chat id đi)"
            )
        return None
    if not raw_thread.isdigit() or int(raw_thread) <= 1:
        raise SingleTopicError(
            f"{SINGLE_TOPIC_THREAD_ID_ENV} phải là số nguyên > 1"
            " (topic con, không dùng General)"
        )
    if raw_chat and not _CHAT_ID_RE.fullmatch(raw_chat):
        raise SingleTopicError(
            f"{SINGLE_TOPIC_CHAT_ID_ENV} phải là ID số của chat/group"
            " (ví dụ -1001234567890)"
        )
    return SingleTopic(thread_id=int(raw_thread), chat_id=raw_chat or None)


def resolved_chat(
    env: Mapping[str, str],
    chat_env: str,
    single: SingleTopic | None,
) -> str:
    """Chat id hiệu lực: chat của topic chung nếu có, nếu không chat đang cấu hình."""
    if single is not None and single.chat_id:
        return single.chat_id
    return _env_text(env, chat_env)


def narrator_root_message(
    state_db: str,
    content_id: str,
    *,
    chat_id: str,
    thread_id: int,
) -> str | None:
    """Id tin gốc của ``content_id`` **trong đúng chat/topic** hiệu lực; ``None`` nếu không.

    ``narrator_roots`` lưu chat/thread lúc tạo tin gốc. Chỉ trả id khi cả hai trùng
    topic đang dùng: trả lời vào tin của topic khác bị Telegram từ chối (400) và làm
    mất cả yêu cầu duyệt, nên hàng cũ/khác topic bị coi như không có (chỉ mất phần nối
    chuỗi, nút duyệt vẫn gửi).

    Mở SQLite của người kể chuyện ở ``mode=ro`` và không bao giờ ném: thiếu tệp, thiếu
    bảng, DB hỏng hay ``content_id`` sai dạng đều trả ``None``. Không có đường nào ghi
    vào DB của người kể chuyện từ đây. Timeout ngắn (0,5 giây) để người kể chuyện đang
    giữ khóa ghi không giữ luôn đường gửi duyệt.
    """
    if not isinstance(state_db, str) or not state_db.strip():
        return None
    if not isinstance(content_id, str) or not _CONTENT_ID_RE.fullmatch(content_id):
        return None
    if not isinstance(chat_id, str) or not chat_id.strip():
        return None
    if isinstance(thread_id, bool) or not isinstance(thread_id, int) or thread_id <= 0:
        return None
    path = state_db.strip()
    if path == ":memory:" or not Path(path).exists():
        return None
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(
            f"file:{quote(path, safe='/')}?mode=ro", uri=True, timeout=0.5
        )
        row = conn.execute(
            "SELECT message_id FROM narrator_roots"
            " WHERE content_id = ? AND chat_id = ? AND thread_id = ?",
            (content_id, chat_id.strip(), thread_id),
        ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        if conn is not None:
            conn.close()
    if row is None:
        return None
    message_id = str(row[0]).strip()
    return message_id if _MESSAGE_ID_RE.fullmatch(message_id) else None
