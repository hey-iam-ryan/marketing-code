"""Nút ✅ Duyệt trên Telegram gọi Ops xếp hàng đăng (T021).

Chỉ dùng thư viện chuẩn. Mô-đun **không** đọc tệp key: nơi gọi truyền bot token của
Ops (``TELEGRAM_CHANNEL_BOT_TOKEN``) và cấu hình không bí mật. Token không xuất hiện
trong ``repr``/log/thông điệp lỗi; khi từ chối chỉ log ID số của người bấm.

Luồng: với gói nội dung, Ops tải ``video.mp4`` lên đúng topic ``#duyệt`` bằng
``sendVideo`` (multipart, chỉ để xem) rồi gửi tin nhắn kèm inline keyboard trả lời tin
video đó; tin nhắn liệt kê caption từng nền tảng. Video phải đúng byte đã chốt trong
``package_hash``, không quá 50 MB và không phải symlink; gói thiếu video thì không gửi
phê duyệt chữ suông. ``callback_data``
chỉ chứa hành động + loại + mã ngắn (≤ 64 byte); nội dung thật tra trong SQLite, không
đưa đường dẫn vào nút. Người bấm duyệt là ``TELEGRAM_OWNER_ID`` cộng danh sách
``APPROVAL_APPROVER_IDS`` (tùy chọn); một người bất kỳ trong danh sách bấm được và
người bấm trước có hiệu lực. Hash gói **và danh sách tài
khoản đích** được chốt lúc gửi yêu cầu; ✅ tính lại hash, đọc lại ``targets`` và chỉ gọi
``OpsQueue.approve`` cho từng tài khoản khi cả hai vẫn khớp. Mỗi tài khoản đích có hàng
đợi riêng theo nền tảng (``APPROVAL_TARGET_QUEUES``); thiếu ánh xạ thì từ chối cả lượt.
Nếu xếp hàng lỗi giữa lượt, các job vừa tạo được hủy trước khi trả lời; ❌ cũng hủy job
chưa gửi **do chính yêu cầu đó xếp hàng**, nên ❌ một yêu cầu cũ không hủy job của yêu cầu
mới hơn cho cùng ``content_id``. Không có đường nào gọi publisher trực tiếp: AI và người
không nằm trong đường đăng, chỉ hàng đợi đã duyệt mới được ``publish_due`` gửi (kiểm tra
hash lần cuối trước khi gửi).

Phản hồi được ưu tiên trước bước chậm: callback chạy trong thread riêng và luôn được
``answerCallbackQuery`` trước khi đọc/hash gói hoặc xếp hàng. Sau mỗi kết quả cuối, tin
nhắn nút được sửa để bỏ nút và thêm một dòng ✅/❌/🔁 (giờ theo ``REPORT_TIMEZONE``, mặc
định ``Asia/Saigon``), kèm một dòng trả lời trong topic; lỗi Bot API chỉ ghi log và không
làm đổi quyết định. Mỗi callback ghi một dòng INFO ``action/content/short_id/authorized/
outcome``; lỗi ``getUpdates`` ghi WARNING kèm mã HTTP/description đã che token.

Khi ``APPROVAL_DELEGATION_ENABLED`` bật (T058), cùng một ``getUpdates`` còn nhận tin
nhắn nhóm; callback vẫn được xử lý trước. Chỉ tin của ``TELEGRAM_OWNER_ID`` trong đúng
chat và topic ``#duyệt`` mới cấp/thu hồi ủy quyền. Chuỗi được chuẩn hóa NFC và
``casefold``; allowlist cấp quyền so trên **chữ còn dấu** nên "chớ/chờ/chợ" không lọt
vào "cho", "dì" không lọt vào "đi"; chỉ các từ khóa thu hồi mới so bỏ dấu, và "ủy/uỷ"
được liệt kê thành hai biến thể tường minh.
Quyền chỉ được cấp khi **toàn bộ** câu khớp allowlist mệnh lệnh: tùy chọn địa chỉ/lịch
sự (``em``, ``hermes``, ``team``, ``anh``, ``cho``, ``nhé``, ``nha``, ``đi``, ``luôn``,
``từ giờ``) + cụm cấp quyền (``ủy quyền tự duyệt``, ``ủy quyền duyệt``,
``cho phép tự duyệt``, ``được tự duyệt``, ``tự duyệt``, ``ủy quyền``) + tùy chọn thời
hạn/hạn mức đọc trọn vẹn, không còn token nào khác. Mọi câu khác có nhắc từ khóa ủy
quyền chỉ nhận câu hỏi lại; stop word (``đừng``, ``ngưng``, ``hủy``, ``bỏ``, ``thôi``,
``dừng``, ``tắt``, ``thu hồi``, ``không``, ``stop``, ``cấm``, ``chớ``, ``ko``, ``k``) đi cùng
từ khóa ủy quyền luôn là thu hồi, không bao giờ cấp. Nhờ allowlist, câu phủ định kiểu
mới ("chẳng tự duyệt", "hổng ủy quyền") hay câu kể ("tôi sẽ ủy quyền sau") không thể
thành lệnh cấp quyền. Với **cấp quyền**, tin chuyển tiếp, tin qua bot khác, tin trả lời
trích nội dung khác, tin cũ hơn 2 phút và tin đã xử lý (khóa chat + message id lưu
trong DB) bị bỏ qua; chủ nhận một dòng trả lời ngắn cho tin cũ/chuyển tiếp. Trả lời
**một dòng do chính bot Ops gửi** trong cùng chat/topic (lời nhân viên, tin duyệt) được
chấp nhận: ở topic chung đó là cách nói tự nhiên, và người gửi vẫn phải đúng
``TELEGRAM_OWNER_ID``. Với **thu
hồi**, chỉ cần đúng chủ + chat + topic: tin cũ, tin trả lời thẻ hay tin chuyển tiếp vẫn
có hiệu lực, và dấu đã xử lý được ghi **sau** khi thu hồi commit nên chết giữa hai bước
không làm mất lệnh.
``reply_to_message`` trỏ đúng tin gốc của topic (``message_id`` bằng
``message_thread_id``) không bị coi là trích nội dung khác. Thời hạn và số video/kịch
bản mỗi ngày là tùy chọn (mặc định 24 giờ, 3; trần 7 ngày, 10); số thập phân như "0,5
ngày" được làm tròn giờ, còn "0 giờ"/"0,1 giờ"/"0 ngày" hỏi lại thay vì thành 1 giờ. Thời hạn/hạn mức có nhắc nhưng chưa đọc trọn
vẹn ("30 phút", "3h30", "1 gio", "đến 5pm", "2 tiếng rưỡi") nhận câu hỏi lại, không
bao giờ rơi về mặc định; chỉ tin không nhắc thời hạn nào mới dùng mặc định. Ủy quyền
được ghi ở trạng thái chờ, chỉ kích hoạt sau khi tin xác nhận gửi thành công; gửi lỗi
thì không bao giờ có quyền. Trong thời hạn, yêu cầu ``pending`` có thẻ đã gửi chỉ được
tự duyệt khi Brand Guard đạt, QA gói đạt đủ luật, có nhãn AI, mọi tài nguyên có
nguồn/giấy phép, không có cờ đỏ, hash đã ghim còn khớp và mọi tài khoản đích có hàng
đợi; thiếu một điều kiện thì giữ nút như cũ. Kiểm hạn mức, ghi quyết định và xếp hàng
chạy dưới một khóa chung của service, nên hai nhịp không thể vượt trần. Quyết định và
quyền sở hữu ``(content, account, hash)`` của job được ghi **cùng một giao dịch** trước
khi gọi hàng đợi; tiến trình chết giữa hai bước được khôi phục lúc khởi động/mỗi nhịp
(xếp hàng lại nếu quyền còn, trả về nút nếu quyền đã hết và chưa có job). Hạn mức ngày
đếm từ sổ quyết định tự duyệt chỉ thêm (``approval_auto_decisions``), nên thu hồi rồi
cấp lại trong cùng ngày không trả lại suất. Thời hạn và hạn mức dùng đồng hồ **mới tại
lúc ra quyết định**, không phải mốc tạo yêu cầu trước khi upload video. Mỗi lần tự
duyệt ghi sổ (ai cấp, khi nào, phạm vi), sửa tin thành "🤖 Tự duyệt theo ủy quyền
lúc …", và báo link khi hàng đợi đã đăng xong; thông báo được ghi cùng giao dịch với
quyết định, gửi sau khi nhả khóa, tuần tự hóa giữa các thread và chỉ đánh dấu xong khi
Telegram nhận đủ. Lỗi hẳn (400: tin bị xóa/mất quyền) dừng retry ngay; lỗi tạm thời
thử lại theo backoff, tôn trọng 429 ``retry_after`` và dừng sau 5 lần.
Telegram Channel dùng ``t.me/<username>/<message_id>`` khi biết username công khai,
không thì nói đã đăng lên kênh, không bao giờ in ``remote_id`` thô. Thu hồi/hết hạn có
hiệu lực ngay và được quét lại mỗi nhịp lẫn lúc khởi động: job ``queued``/``failed``
của các lần tự duyệt bị hủy, chỉ khi hủy xong mới đánh dấu yêu cầu ``expired``; job
``sending``/``sent`` không bị đụng và yêu cầu giữ ``approved`` để Dispatcher không gửi
thẻ mới/tua lại job đã đăng. Không chứng minh được job chưa gửi thuộc yêu cầu khác còn
hiệu lực thì hủy nó, không bao giờ rút yêu cầu khi còn job có thể đăng. Kịch bản chỉ bị
rút khi job Dispatcher còn đúng ``script_review`` của yêu cầu đó; job chưa có/ chưa
liên kết mã yêu cầu thì giữ chưa đóng để nhịp sau còn rút được, còn kịch bản đã được
dùng được đánh dấu xong và không bị sửa thẻ cũ. Yêu cầu đã xong (mọi job gửi/hủy và báo
link đủ, hoặc kịch bản đã dùng) được ``settled_at`` để bước quét không đọc lại mãi.
Tắt công tắc lúc khởi động thu hồi mọi ủy quyền cũ và cùng bước quét hủy job đã xếp,
nên bật lại không làm sống lại quyền trước đó; cấp quyền mới thay quyền cũ cũng quét
ngay. Khi ``APPROVAL_ENABLED`` tắt, ``runner`` mở đường quét tối thiểu (chỉ state DB + hàng
đợi, không Telegram) để hủy job ``queued``/``failed`` của các lần tự duyệt cũ; phần còn
sót mới được ghi WARNING. Lời gọi
Telegram được gửi sau khi nhả khóa quyết định, không chặn Dispatcher/callback khác.

T055: đặt ``TELEGRAM_SINGLE_TOPIC_THREAD_ID`` (tùy chọn ``TELEGRAM_SINGLE_TOPIC_CHAT_ID``)
thì chat/thread hiệu lực của phần duyệt là topic chung, và tin duyệt trả lời **tin gốc
của video** trong chuỗi phòng ban khi nơi gọi cấp hàm tra cứu. Hàm tra cứu chỉ trả tin
gốc lưu **đúng chat/thread** hiệu lực, nên tin gốc của topic cũ bị bỏ qua; nếu Telegram
vẫn từ chối trả lời, lần gửi được thử lại **một lần** không kèm ``reply_parameters`` —
mất phần nối chuỗi chứ không bao giờ mất nút duyệt. Phép kiểm callback và lệnh ủy quyền
vẫn so với đúng chat/thread hiệu lực này, nên nút hoặc lệnh từ topic cũ bị từ chối như
mọi chat/topic lạ.

Tham chiếu: ``docs/design-phong-marketing-ai.md`` mục 4.1 (topic ``#duyệt``), mục 7
(kiểm tra hash hai lần) và mục 9 Phase 4.

Ví dụ::

    settings = approval_settings_from_env(os.environ)   # None = tắt
    store = ApprovalStore(settings.state_db)
    queues = {name: OpsQueue(path) for name, path in settings.target_queues.items()}
    service = ApprovalService(settings, store, queues, bot_token=token)
    service.post_request("vn-0001")
    service.start_polling()    # nhận callback trong thread riêng; tick() nếu muốn tự lái
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import package
import publish_slots
import telegram_topics
from publish_slots import MIN_GAP_SECONDS
from approval_resend import (
    EXPIRE_REASON_DIRECTOR_RESEND,
    MIN_INTERVAL_SECONDS as RESEND_MIN_INTERVAL_SECONDS,
    PendingRequest as ResendRequest,
    ResendChannelError,
    cleanup_orphan_replies as cleanup_resend_replies,
    discard_request as discard_resend_request,
    is_stale as resend_request_is_stale,
    pending_requests as pending_resend_requests,
    read_request as read_resend_request,
    write_reply as write_resend_reply,
)
from ops_queue import (
    PUBLISH_CANCEL_GUARD_SECONDS,
    Job,
    OpsQueue,
    PermanentError,
    State,
    TransientError,
    parse_queue_map,
)
from telegram_channel import (
    DEFAULT_API_BASE,
    DEFAULT_TIMEOUT_SECONDS,
    MAX_MEDIA_CAPTION_LENGTH,
    MAX_TEXT_LENGTH,
    Transport,
    _post_bot_api,
    _post_bot_api_multipart,
    _urllib_transport,
    truncate_utf16,
    utf16_length,
)

ENABLED_ENV = "APPROVAL_ENABLED"
CHAT_ID_ENV = "APPROVAL_TELEGRAM_CHAT_ID"
THREAD_ID_ENV = "APPROVAL_TELEGRAM_THREAD_ID"
SINGLE_TOPIC_CHAT_ID_ENV = telegram_topics.SINGLE_TOPIC_CHAT_ID_ENV
OWNER_ID_ENV = "TELEGRAM_OWNER_ID"
APPROVER_IDS_ENV = "APPROVAL_APPROVER_IDS"
STATE_DB_ENV = "APPROVAL_STATE_DB"
TARGET_QUEUES_ENV = "APPROVAL_TARGET_QUEUES"
VIDEO_UPLOAD_TIMEOUT_ENV = "APPROVAL_VIDEO_UPLOAD_TIMEOUT_SECONDS"
DELEGATION_ENABLED_ENV = "APPROVAL_DELEGATION_ENABLED"
DEFAULT_STATE_DB = "/data/ops-approvals.db"
REPORT_TIMEZONE_ENV = "REPORT_TIMEZONE"
DEFAULT_TIMEZONE = "Asia/Saigon"
APPROVAL_POLL_INTERVAL_SECONDS = 1.0
# T055: getMe lỗi thì tạm dừng hỏi lại trong 5 phút, tránh chặn thread poll mỗi tin.
OWN_BOT_ID_RETRY_SECONDS = 300.0
PROCESSING_TEXT = "Đang xử lý…"
DEFAULT_DELEGATION_HOURS = 24.0
DEFAULT_DELEGATION_VIDEOS = 3
MAX_DELEGATION_HOURS = 7 * 24.0
MAX_DELEGATION_VIDEOS = 10
DELEGATION_GRANTED = "granted"
DELEGATION_REVOKED = "revoked"
DELEGATION_EXPIRED = "expired"
DELEGATION_SUPERSEDED = "superseded"
DELEGATION_CONFIRM_FAILED = "confirm_failed"
DELEGATION_AUTO_APPROVED = "auto_approved"
DELEGATION_WITHDRAWN = "withdrawn"
DELEGATION_DISABLED = "disabled"
NOTICE_AUTO_APPROVED = "auto_approved"
NOTICE_WITHDRAWN = "withdrawn"
_NOTIFICATION_PARTS = frozenset({"edited", "replied", "extra"})
EXPIRE_REASON_DELEGATION = "delegation_revoked"
DELEGATION_WITHDRAWN_STATUS = (
    "🔁 Ủy quyền đã thu hồi hoặc hết hạn; chờ Giám đốc duyệt bằng nút."
)
DELEGATION_MESSAGE_MAX_AGE_SECONDS = 120.0
_DELEGATION_EVENT_CHOICES = frozenset(
    {
        DELEGATION_GRANTED,
        DELEGATION_REVOKED,
        DELEGATION_EXPIRED,
        DELEGATION_SUPERSEDED,
        DELEGATION_CONFIRM_FAILED,
        DELEGATION_AUTO_APPROVED,
        DELEGATION_WITHDRAWN,
    }
)
# Khóa so khớp đã bỏ dấu: "ủy/uỷ" và "hủy/huỷ" cùng một dạng, nên mọi biến thể
# dấu thanh cũ/mới đều khớp mà không phải liệt kê từng cặp.
_DELEGATION_PHRASES = ("uy quyen", "tu duyet", "tu quyet")
# Chỉ các dạng mệnh lệnh rõ ràng dưới đây mới được cấp quyền. Địa chỉ/lịch sự chỉ
# được phép ở dạng nguyên token; mọi token lạ đều làm câu thành "hỏi lại" thay vì
# đoán ý, nên không phải chạy theo từng cách phủ định mới.
# So khớp trên chữ NFC còn dấu: "chớ/chờ/chợ" không được lọt vào "cho",
# "dì" không lọt vào "đi", "nhà" không lọt vào "nha", "nhẹ" không lọt vào "nhé",
# "ánh"/"êm" không lọt vào "anh"/"em". Chỉ giữ đúng các biến thể dấu thanh cũ/mới
# của "ủy/uỷ" bằng cách liệt kê tường minh.
_ADDRESS_PHRASES = (
    ("từ", "bây", "giờ"),
    ("từ", "giờ"),
    ("em",),
    ("hermes",),
    ("team",),
    ("anh",),
    ("cho",),
    ("nhé",),
    ("nha",),
    ("đi",),
    ("luôn",),
)
_GRANT_TOKEN_PHRASES = (
    ("ủy", "quyền", "tự", "duyệt"),
    ("uỷ", "quyền", "tự", "duyệt"),
    ("cho", "phép", "tự", "duyệt"),
    ("được", "tự", "duyệt"),
    ("ủy", "quyền", "duyệt"),
    ("uỷ", "quyền", "duyệt"),
    ("tự", "duyệt"),
    ("ủy", "quyền"),
    ("uỷ", "quyền"),
)
_DURATION_UNITS = {
    "giờ": 1.0,
    "tiếng": 1.0,
    "ngày": 24.0,
    "tuần": 24.0 * 7,
}
_DURATION_NUMBER_RE = re.compile(r"^\d{1,3}(?:[.,]\d{1,2})?$", re.ASCII)
_VIDEO_UNIT_RE = re.compile(r"^(?:video|vid)/ngay$", re.ASCII)
_STOP_WORDS = (
    "dung",
    "ngung",
    "huy",
    "bo",
    "thoi",
    "tat",
    "thu hoi",
    "khong",
    "stop",
    "cam",
    "ko",
    "k",
)
# Phủ định phải so trên chữ còn dấu vì "chớ" bỏ dấu trùng "cho" (địa chỉ hợp lệ).
_ACCENTED_STOP_WORDS = ("chớ",)
_QUESTION_MARKERS = (
    "?",
    "？",
    "khong",
    "chua",
    "ha",
    "nhi",
    "the nao",
    "gi",
)
# Tin chuyển tiếp, tin qua bot khác hoặc tin trả lời trích nội dung khác chỉ là dữ
# liệu: không bao giờ là nguồn ý định cấp/thu hồi quyền.
_UNTRUSTED_MESSAGE_KEYS = (
    "forward_origin",
    "forward_date",
    "forward_from",
    "forward_from_chat",
    "forward_from_message_id",
    "forward_signature",
    "forward_sender_name",
    "via_bot",
    "reply_to_message",
)
_DELEGATION_GRANT_HINT = (
    'Nhắn "tự duyệt trong 24 giờ, tối đa 3 video/ngày" để ủy quyền,'
    ' hoặc "dừng tự duyệt" để thu hồi.'
)
_PACKAGE_QA_REQUIRED_RULES = frozenset(
    {
        "duration",
        "aspect",
        "audio",
        "subtitles",
        "third_party",
        "clip_length",
        "assets",
        "captions",
        "ai_disclosure",
    }
)
REPLACED_STATUS = (
    "🔁 Yêu cầu này đã được thay bằng yêu cầu mới (gói vừa thay đổi);"
    " duyệt ở tin mới nhất."
)
REPLACED_RESEND_STATUS = (
    "🔁 Yêu cầu đã được gửi lại theo yêu cầu của Giám đốc;"
    " duyệt ở tin mới nhất."
)
RESENT_STATUS = REPLACED_RESEND_STATUS
RESEND_UNKNOWN_CONTENT_TEXT = (
    "Không có yêu cầu duyệt nào đang chờ cho {content_id};"
    " kiểm tra lại mã gói."
)
RESEND_JOB_UNKNOWN_TEXT = (
    "Ops chưa xác định được job của {content_id}; chưa gửi lại yêu cầu duyệt."
    " Kiểm tra lại sau."
)
RESEND_JOB_MISMATCH_TEXT = (
    "Job của {content_id} không còn ở bước duyệt tương ứng (hoặc đã có yêu cầu"
    " khác); chưa gửi lại. Kiểm tra trạng thái trên thẻ rồi thử lại."
)
JOB_STATE_TEXT_DONE = "text_done"
JOB_STATE_SCRIPT_REVIEW = "script_review"
JOB_STATE_PACKAGE_REVIEW = "package_review"

KIND_SCRIPT = "script"
KIND_PACKAGE = "package"
ACTION_APPROVE = "approve"
ACTION_REJECT = "reject"
# T075: Giám đốc hủy một video đã tải lên và đang hẹn giờ (không phải quyết định duyệt).
ACTION_CANCEL = "cancel"
ACTIONS = (ACTION_APPROVE, ACTION_REJECT, ACTION_CANCEL)
CANCEL_BUTTON_TEXT = "🛑 Hủy hẹn giờ"
# videos.delete cần scope youtube.force-ssl (hoặc youtube); upload+readonly không đủ.
DELETE_SCOPE_HINT = "cần scope youtube.force-ssl (hoặc youtube) cho videos.delete"
STATES = ("pending", "approved", "rejected", "expired")
FOOTER_SCRIPT = "Bấm ✅ để dựng video hoặc ❌ để từ chối."
FOOTER_PACKAGE = "Bấm ✅ để xếp hàng đăng hoặc ❌ để từ chối."
MAX_CALLBACK_BYTES = 64
MAX_CONTENT_ID_CHARS = 128
MAX_UPDATES_PER_TICK = 10
# Bỏ ghim lại tin duyệt: chỉ lỗi tạm thời mới thử lại, theo backoff mũ, tối đa 5 lần.
UNPIN_RETRY_MAX_ATTEMPTS = 5
UNPIN_RETRY_BASE_SECONDS = 1.0
UNPIN_RETRY_MAX_SECONDS = 60.0
# Thông báo ủy quyền: lỗi tạm thời thử lại theo backoff (tôn trọng 429 retry_after),
# lỗi hẳn dừng ngay; tối đa 5 lần để một lỗi kéo dài không gọi Telegram mỗi nhịp.
NOTIFICATION_RETRY_MAX_ATTEMPTS = 5
NOTIFICATION_RETRY_BASE_SECONDS = 1.0
NOTIFICATION_RETRY_MAX_SECONDS = 60.0
NOTICE_PUBLISHED = "published"


def _is_published_notice(kind: object) -> bool:
    """Thông báo link đăng bài (``published`` hoặc ``published:<nhóm>``)."""
    return isinstance(kind, str) and (
        kind == NOTICE_PUBLISHED or kind.startswith(NOTICE_PUBLISHED + ":")
    )
ORPHAN_PENDING_SECONDS = 300.0
# Telegram Bot API cho bot tải file lên tối đa 50 MB; kiểm trước khi đọc/upload.
MAX_VIDEO_BYTES = 50 * 1024 * 1024
# Upload media lâu hơn tin nhắn chữ: chờ cơ bản + dung lượng/tốc độ tối thiểu, có trần.
DEFAULT_VIDEO_UPLOAD_TIMEOUT_SECONDS = 60.0
MIN_VIDEO_UPLOAD_BYTES_PER_SECOND = 128 * 1024
MAX_VIDEO_UPLOAD_TIMEOUT_SECONDS = 600.0
VIDEO_BASENAME = "video.mp4"
VIDEO_MIME_TYPE = "video/mp4"
CAPTION_DIR = "captions/"
CAPTION_SUFFIX = ".txt"
CAPTION_PREVIEW_CHARS = 700
CAPTION_HEADER = "Caption:"
# Tài khoản đích của nền tảng chữ: không cần xem video trước khi duyệt. Đích lạ
# được coi là nền tảng video để không bao giờ phê duyệt chữ suông cho video.
_TEXT_TARGET_PREFIXES = frozenset(
    {
        "telegram",
        "x",
        "twitter",
        "facebook",
        "fb",
        "meta",
        "instagram",
        "threads",
        "linkedin",
    }
)
_SHORT_ID_BYTES = 9
_SHORT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,32}$", re.ASCII)
_KIND_RE = re.compile(r"^[a-z][a-z0-9_-]{0,15}$", re.ASCII)
_CHAT_ID_RE = re.compile(r"^-?[0-9]+$", re.ASCII)
_POSITIVE_INT_RE = re.compile(r"^[0-9]+$", re.ASCII)
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_APPROVER_NAME_MAX = 64
_ENABLED_VALUES = frozenset({"1", "true", "yes", "on"})


@dataclass(frozen=True)
class ApprovalSettings:
    """Cấu hình duyệt đọc từ biến môi trường; không chứa token.

    ``target_queues`` ánh xạ **tên tài khoản đích** (``targets`` trong manifest) sang
    đường dẫn SQLite của hàng đợi thuộc đúng nền tảng của tài khoản đó. Mỗi DB hàng đợi
    chỉ được gắn một nền tảng khi đăng, nên không dùng chung một DB cho mọi tài khoản.
    """

    chat_id: str
    message_thread_id: int
    owner_id: int
    target_queues: Mapping[str, str]
    state_db: str = DEFAULT_STATE_DB
    video_upload_timeout_seconds: float = DEFAULT_VIDEO_UPLOAD_TIMEOUT_SECONDS
    approver_ids: frozenset[int] = frozenset()
    delegation_enabled: bool = False
    # T075: lịch đăng YouTube; ``None`` = không đặt PUBLISH_SLOTS_VN, đăng ngay như cũ.
    publish_schedule: "publish_slots.PublishSchedule | None" = None
    x_intent_target: str = "x"

    @property
    def approvers(self) -> frozenset[int]:
        """Người được bấm nút duyệt; ``TELEGRAM_OWNER_ID`` luôn nằm trong đó."""
        return self.approver_ids | {self.owner_id}


@dataclass(frozen=True)
class ApprovalRequest:
    """Một yêu cầu duyệt đã gửi; mã ngắn là khóa tra trong SQLite.

    ``package_hash`` là hash đã chốt lúc gửi: hash gói với loại ``package`` hoặc digest
    ``script.yaml`` với loại ``script`` (cùng một cột, đọc qua ``pinned_hash``).
    ``video_message_id`` là tin nhắn video đã tải lên trước tin nút (chỉ loại
    ``package``); nó chỉ để hiển thị, callback chỉ hợp lệ từ ``message_id`` của nút.
    """

    short_id: str
    kind: str
    content_id: str
    state: str
    message_id: str | None
    created_at: float
    package_hash: str | None = None
    targets: tuple[str, ...] | None = None
    video_message_id: str | None = None
    decided_at: float | None = None
    decided_by: int | None = None
    message_text: str | None = None
    status_text: str | None = None
    expire_reason: str | None = None
    delegation_id: int | None = None
    settled_at: float | None = None
    cancel_button_until: float | None = None

    @property
    def pinned_hash(self) -> str | None:
        """Hash/digest đã chốt khi gửi yêu cầu, dùng chung cột với ``package_hash``."""
        return self.package_hash

    @property
    def auto_approved(self) -> bool:
        """Yêu cầu được duyệt bởi ủy quyền, không phải do Giám đốc bấm nút."""
        return self.delegation_id is not None


@dataclass(frozen=True)
class CallbackOutcome:
    """Kết quả xử lý một callback; dùng cho test và nơi gọi."""

    action: str | None
    content_id: str | None
    authorized: bool
    accounts: tuple[str, ...] = ()


@dataclass(frozen=True)
class RequestJob:
    """Job mà một yêu cầu duyệt đã xếp hàng, để ❌ chỉ hủy đúng job của mình.

    ``approved_hash`` và ``run_at`` là danh tính của lần xếp hàng: lần ✅ của yêu cầu
    khác (hoặc bấm lại sau đó) ghi đè cả hai, nên job không còn khớp thì không bị hủy.
    """

    content_id: str
    account: str
    approved_hash: str
    run_at: float
    notified_at: float | None = None


@dataclass
class _ScheduledDeletion:
    """Một video đã tải lên, đang hẹn giờ, cần xóa khi Giám đốc hủy (T075)."""

    account: str
    content_id: str
    remote_id: str
    publish_at: float


@dataclass
class _CancellationScan:
    """Kết quả quét hủy một yêu cầu: việc cục bộ xong, xóa trên nền tảng còn chờ.

    ``deletions`` được gom **trong khóa**, nhưng lời gọi mạng chỉ chạy sau khi nhả
    ``_delegation_lock`` (xem ``_execute_deletions``), đúng quy tắc không gọi mạng
    dưới khóa của dịch vụ.
    """

    cancelled: list[str] = field(default_factory=list)
    published: list[str] = field(default_factory=list)
    deletions: list["_ScheduledDeletion"] = field(default_factory=list)
    delete_failures: list["_ScheduledDeletion"] = field(default_factory=list)
    unresolved: bool = False


@dataclass(frozen=True)
class JobClaim:
    """Quyền sở hữu job đã ghi **cùng giao dịch** với quyết định tự duyệt.

    Dòng này tồn tại từ lúc quyết định commit tới khi job thật được ghi vào
    ``approval_jobs``; nhờ vậy tiến trình chết giữa hai bước vẫn biết job nào thuộc
    yêu cầu nào để xếp hàng lại hoặc hủy.
    """

    short_id: str
    content_id: str
    account: str
    approved_hash: str
    created_at: float


@dataclass(frozen=True)
class PendingNotification:
    """Thông báo ủy quyền đã ghi cùng quyết định, chờ gửi Telegram đúng một lần."""

    id: int
    short_id: str
    kind: str
    accounts: tuple[str, ...] | None
    detail: str | None
    created_at: float
    edited_at: float | None = None
    replied_at: float | None = None
    extra_replied_at: float | None = None
    sent_at: float | None = None
    attempts: int = 0
    next_attempt_at: float = 0.0
    failed_at: float | None = None


@dataclass(frozen=True)
class PublishNotice:
    """Một job do ủy quyền tự duyệt đã đăng, chờ báo link trong topic."""

    short_id: str
    content_id: str
    account: str
    approved_hash: str
    run_at: float


@dataclass(frozen=True)
class Delegation:
    """Một lần Giám đốc ủy quyền tự duyệt; chỉ dòng chưa thu hồi mới còn hiệu lực."""

    id: int
    granted_at: float
    expires_at: float
    max_videos_per_day: int
    granted_by: int
    source_message_id: str | None = None
    activated_at: float | None = None
    revoked_at: float | None = None
    revoke_reason: str | None = None


@dataclass(frozen=True)
class DelegationEvent:
    """Dòng sổ của ủy quyền: ai cấp/thu hồi, khi nào, phạm vi nào."""

    id: int
    at: float
    event: str
    delegation_id: int | None = None
    content_id: str | None = None
    short_id: str | None = None
    kind: str | None = None
    actor_id: int | None = None
    detail: str | None = None


@dataclass(frozen=True)
class DelegationIntent:
    """Ý định đọc bằng code từ tin nhắn tự nhiên của Giám đốc."""

    action: str
    hours: float | None = None
    videos: int | None = None
    reason: str | None = None


@dataclass(frozen=True)
class ResendOutcome:
    """Kết quả một yêu cầu gửi lại duyệt do ``ops-mcp`` gửi; dùng cho test."""

    content_id: str
    ok: bool
    error: str | None = None


@dataclass(frozen=True)
class DispatcherJobView:
    """Phần job Dispatcher mà Ops cần để biết yêu cầu còn đúng bước duyệt không.

    Chỉ đọc; ``script_request``/``package_request`` là mã yêu cầu job đang chờ.
    """

    state: str
    script_request: str | None = None
    package_request: str | None = None


def dispatcher_job_reader(
    db_path: str | None,
) -> Callable[[str], DispatcherJobView | None] | None:
    """Đọc job Dispatcher ở chế độ chỉ đọc để kiểm tra bước duyệt trước khi gửi lại.

    ``ops-mcp`` và Ops dùng hai DB khác nhau; Ops chỉ được đọc trạng thái job, không
    bao giờ ghi vào DB Dispatcher. DB chưa có, thiếu bảng/cột hoặc không mở được đều
    trả ``None`` (coi như không xác định), để nơi gọi từ chối gửi lại thay vì expire
    một yêu cầu mà Dispatcher sẽ không thay.
    """
    path = (db_path or "").strip()
    if not path or path == ":memory:":
        return None

    def read(content_id: str) -> DispatcherJobView | None:
        if not isinstance(content_id, str) or not content_id:
            return None
        try:
            connection = sqlite3.connect(
                f"file:{quote(path, safe='/')}?mode=ro", uri=True, timeout=1.0
            )
        except sqlite3.Error:
            return None
        try:
            connection.row_factory = sqlite3.Row
            try:
                row = connection.execute(
                    "SELECT state, script_request, package_request"
                    " FROM dispatcher_jobs WHERE content_id = ?",
                    (content_id,),
                ).fetchone()
            except sqlite3.Error:
                return None
        finally:
            connection.close()
        if row is None:
            return None
        return DispatcherJobView(
            state=str(row["state"]),
            script_request=row["script_request"],
            package_request=row["package_request"],
        )

    return read


def delegated_jobs_left_without_service(
    env: Mapping[str, str], *, limit: int = 10
) -> tuple[str, ...]:
    """Job tự duyệt còn ``queued``/``failed`` khi phần duyệt Telegram đang tắt.

    Không có ``ApprovalService`` thì không ai quét/hủy các job đã xếp theo ủy quyền
    cũ; hàm này chỉ **đọc** DB trạng thái và các DB hàng đợi để nơi khởi động cảnh
    báo rõ. DB thiếu/bảng cũ/không mở được đều trả rỗng, không bao giờ ném.
    """
    if not isinstance(env, Mapping):
        return ()
    state_db = _env_text(env, STATE_DB_ENV) or DEFAULT_STATE_DB
    rows: list[tuple[str, str]] = []
    try:
        connection = sqlite3.connect(
            f"file:{quote(state_db, safe='/')}?mode=ro", uri=True, timeout=1.0
        )
    except sqlite3.Error:
        return ()
    try:
        connection.row_factory = sqlite3.Row
        try:
            found = connection.execute(
                "SELECT j.content_id, j.account FROM approval_jobs j"
                " JOIN approval_requests r ON r.short_id = j.short_id"
                " WHERE r.delegation_id IS NOT NULL AND r.settled_at IS NULL"
                " AND j.notified_at IS NULL ORDER BY j.created_at"
            ).fetchall()
        except sqlite3.Error:
            try:
                found = connection.execute(
                    "SELECT j.content_id, j.account FROM approval_jobs j"
                    " JOIN approval_requests r ON r.short_id = j.short_id"
                    " WHERE r.delegation_id IS NOT NULL"
                    " AND j.notified_at IS NULL ORDER BY j.created_at"
                ).fetchall()
            except sqlite3.Error:
                return ()
        rows = [(str(row["content_id"]), str(row["account"])) for row in found]
    finally:
        connection.close()
    if not rows:
        return ()
    targets_raw = _env_text(env, TARGET_QUEUES_ENV)
    if not targets_raw:
        return ()
    try:
        queues = parse_queue_map(TARGET_QUEUES_ENV, targets_raw)
    except ValueError:
        return ()
    pending: list[str] = []
    for content_id, account in rows:
        path = queues.get(account)
        if path is None:
            continue
        if not _queue_has_pending_job(path, content_id, account):
            continue
        pending.append(f"{content_id}/{account}")
        if len(pending) >= max(1, int(limit)):
            break
    return tuple(pending)


def cancel_delegated_jobs_without_service(
    env: Mapping[str, str], *, clock: Callable[[], float] = time.time
) -> tuple[str, ...]:
    """Đường quét tối thiểu khi không có ``ApprovalService``: chỉ DB + hàng đợi.

    ``APPROVAL_ENABLED`` tắt thì không có vòng Telegram nào chạy, nhưng job đã xếp
    theo một lần tự duyệt cũ vẫn có thể đăng. Hàm này mở đúng state DB và các hàng
    đợi đã cấu hình, hủy mọi job ``queued``/``failed`` thuộc yêu cầu do ủy quyền
    duyệt và rút yêu cầu/kịch bản tương ứng — không gọi Telegram, không bật polling.
    Job ``sending``/``sent`` không bị đụng; lỗi DB/hàng đợi được log và lần khởi
    động sau thử lại. Trả các ``short_id`` đã xử lý xong.
    """
    logger = logging.getLogger(__name__)
    if not isinstance(env, Mapping):
        return ()
    try:
        state_db = _env_text(env, STATE_DB_ENV)
        targets_raw = _env_text(env, TARGET_QUEUES_ENV)
    except TypeError:
        return ()
    # Chỉ chạy khi cấu hình đã chỉ rõ DB; không tự tạo DB mặc định lúc tắt tính năng.
    if not state_db or not targets_raw or not os.path.exists(state_db):
        return ()
    try:
        target_queues = parse_queue_map(TARGET_QUEUES_ENV, targets_raw)
    except ValueError:
        return ()
    paths = sorted(
        {path for path in target_queues.values() if os.path.exists(path)}
    )
    if not paths:
        return ()
    store: ApprovalStore | None = None
    queues: dict[str, OpsQueue] = {}
    done: list[str] = []
    try:
        store = ApprovalStore(state_db)
        for path in paths:
            queues[path] = OpsQueue(path)
        now = float(clock())
        requests = store.delegated_requests_for_sweep(now)
    except (OSError, sqlite3.Error):
        logger.warning(
            "Không mở được DB để hủy job tự duyệt khi duyệt Telegram tắt; bỏ qua"
        )
        if store is not None:
            store.close()
        for queue in queues.values():
            queue.close()
        return ()
    try:
        for request in requests:
            try:
                if request.kind == KIND_SCRIPT:
                    if request.state == "approved":
                        store.withdraw_auto_approval(
                            request.short_id,
                            reason=DELEGATION_DISABLED,
                            at=now,
                            notify=False,
                        )
                    settled = store.settle_script_request(
                        request.short_id,
                        now,
                        settle_notifications=True,
                    )
                    if not settled:
                        # Đóng không trọn giao dịch (ví dụ còn job lạ): vẫn dọn
                        # thông báo để dịch vụ bật lại không sửa thẻ cũ.
                        store.settle_notifications(request.short_id, now)
                    done.append(request.short_id)
                    continue
                recorded = {
                    job.account: job
                    for job in store.jobs_for(request.short_id)
                }
                accounts = set(recorded)
                accounts.update(request.targets or ())
                cancelled: list[str] = []
                published = False
                unresolved = False
                for account in sorted(accounts):
                    path = target_queues.get(account)
                    queue = queues.get(path) if path is not None else None
                    if queue is None:
                        continue
                    current = queue.get(request.content_id, account)
                    if current is None:
                        continue
                    if current.state in (State.SENDING, State.SENT):
                        published = True
                        continue
                    if current.state not in (State.QUEUED, State.FAILED):
                        continue
                    try:
                        cancelled_job = queue.cancel(
                            request.content_id, account
                        )
                    except Exception:
                        unresolved = True
                        continue
                    if cancelled_job is not None:
                        cancelled.append(account)
                        continue
                    after = queue.get(request.content_id, account)
                    if after is not None and after.state in (
                        State.SENDING,
                        State.SENT,
                    ):
                        published = True
                    elif after is not None and after.state in (
                        State.QUEUED,
                        State.FAILED,
                    ):
                        unresolved = True
                for account in cancelled:
                    store.mark_job_notified(
                        request.short_id, account, now
                    )
                if published or unresolved:
                    # Còn job đã gửi hoặc chưa hủy được: giữ yêu cầu để lần sau
                    # quét tiếp, không bao giờ rút khi còn job có thể đăng. Thông
                    # báo cũ vẫn phải đóng: bật lại Telegram sau nhiều giờ không
                    # được sửa lại thẻ của lần tự duyệt đã cũ.
                    store.settle_notifications(request.short_id, now)
                    continue
                store.withdraw_auto_approval(
                    request.short_id,
                    reason=DELEGATION_DISABLED,
                    at=now,
                    notify=False,
                )
                settled = store.settle_delegated_request(
                    request.short_id,
                    now,
                    settle_notifications=True,
                )
                if not settled:
                    store.settle_notifications(request.short_id, now)
                done.append(request.short_id)
            except (OSError, sqlite3.Error):
                logger.warning(
                    "Không hủy được job tự duyệt %s khi duyệt Telegram tắt;"
                    " thử lại lần khởi động sau",
                    request.short_id,
                )
    finally:
        for queue in queues.values():
            queue.close()
        store.close()
    if done:
        logger.warning(
            "APPROVAL_ENABLED đang tắt: đã hủy %d yêu cầu tự duyệt còn chờ đăng",
            len(done),
        )
    return tuple(done)


def _queue_has_pending_job(db_path: str, content_id: str, account: str) -> bool:
    """Job trong hàng đợi còn ``queued``/``failed`` (đọc chỉ, lỗi coi như không)."""
    try:
        connection = sqlite3.connect(
            f"file:{quote(db_path, safe='/')}?mode=ro", uri=True, timeout=1.0
        )
    except sqlite3.Error:
        return False
    try:
        row = connection.execute(
            "SELECT state FROM jobs WHERE content_id = ? AND account = ?",
            (content_id, account),
        ).fetchone()
    except sqlite3.Error:
        return False
    finally:
        connection.close()
    return row is not None and str(row[0]) in ("queued", "failed")


def _enabled(value: object) -> bool:
    return isinstance(value, str) and value.strip().casefold() in _ENABLED_VALUES


def _env_text(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError(f"{name} phải là chuỗi")
    return value.strip()


def _positive_int(name: str, value: str) -> int:
    if not value.isdigit() or int(value) <= 0:
        raise ValueError(f"{name} phải là số nguyên > 0")
    return int(value)


def _positive_float(name: str, value: str) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} phải là số giây > 0") from exc
    if not math.isfinite(parsed) or parsed <= 0:
        raise ValueError(f"{name} phải là số giây > 0")
    return parsed


def _approver_ids(name: str, value: str, owner_id: int) -> frozenset[int]:
    """Đọc danh sách ID người duyệt; ``owner_id`` luôn nằm trong kết quả.

    Giá trị rỗng dùng hành vi cũ (chỉ ``owner_id``). Mỗi mục phải là ID số dương,
    cách nhau bằng dấu phẩy; khoảng trắng quanh mục được bỏ, trùng lặp bỏ qua. Mục
    rỗng, ``*`` hay ký tự khác chữ số là lỗi cấu hình (fail closed), không đoán.
    """
    ids = {owner_id}
    if not value:
        return frozenset(ids)
    for entry in value.split(","):
        part = entry.strip()
        if not part:
            raise ValueError(f"{name} không được có mục rỗng")
        if not _POSITIVE_INT_RE.fullmatch(part) or int(part) <= 0:
            raise ValueError(
                f"{name} chỉ nhận ID số dương, cách nhau bằng dấu phẩy"
            )
        ids.add(int(part))
    return frozenset(ids)


def video_upload_timeout(base_seconds: float, size_bytes: int) -> float:
    """Thời gian chờ upload video: chờ cơ bản cộng dung lượng/tốc độ tối thiểu, có trần.

    Upload 40–50 MB không bị cắt ở timeout 15 giây của tin nhắn chữ; trần tránh treo
    vòng lặp Ops nếu mạng chậm bất thường.
    """
    seconds = float(base_seconds) + max(int(size_bytes), 0) / (
        MIN_VIDEO_UPLOAD_BYTES_PER_SECOND
    )
    return min(seconds, MAX_VIDEO_UPLOAD_TIMEOUT_SECONDS)


def approval_settings_from_env(env: Mapping[str, str]) -> ApprovalSettings | None:
    """Đọc cấu hình duyệt; trả ``None`` khi ``APPROVAL_ENABLED`` tắt (mặc định).

    Khi bật, bắt buộc có chat id, thread id, ``TELEGRAM_OWNER_ID`` và
    ``APPROVAL_TARGET_QUEUES``; thiếu hoặc sai thì ném ``ValueError`` để nơi gọi tắt
    tính năng với một dòng log (fail closed). Token bot do nơi gọi đọc riêng.
    ``APPROVAL_VIDEO_UPLOAD_TIMEOUT_SECONDS``, ``APPROVAL_APPROVER_IDS`` và
    ``APPROVAL_DELEGATION_ENABLED`` là tùy chọn; bỏ trống dùng mặc định (chỉ
    ``TELEGRAM_OWNER_ID`` được duyệt, công tắc ủy quyền tự duyệt tắt).

    T055: đặt ``TELEGRAM_SINGLE_TOPIC_THREAD_ID`` (và tùy chọn
    ``TELEGRAM_SINGLE_TOPIC_CHAT_ID``) thì topic chung thay cho cặp
    ``APPROVAL_TELEGRAM_*``; cặp cũ được phép để trống. Giá trị hiệu lực vẫn được
    chốt ở đây, nên callback và lệnh ủy quyền chỉ được nhận từ đúng topic đã cấu
    hình — topic cũ bị từ chối như mọi chat/topic lạ.
    """
    if not isinstance(env, Mapping):
        raise TypeError("env phải là mapping")
    if not _enabled(env.get(ENABLED_ENV)):
        return None

    single = telegram_topics.single_topic_from_env(env)
    chat_id = telegram_topics.resolved_chat(env, CHAT_ID_ENV, single)
    if not chat_id:
        raise ValueError(
            f"{CHAT_ID_ENV} hoặc {SINGLE_TOPIC_CHAT_ID_ENV}"
            " phải được đặt khi bật duyệt Telegram"
        )
    if not _CHAT_ID_RE.fullmatch(chat_id):
        raise ValueError(
            f"{CHAT_ID_ENV} (hoặc {SINGLE_TOPIC_CHAT_ID_ENV})"
            " phải là ID số của chat/group (ví dụ -1001234567890)"
        )
    if single is not None:
        thread_id = single.thread_id
    else:
        thread_id = _positive_int(
            THREAD_ID_ENV, _env_text(env, THREAD_ID_ENV) or ""
        )
    owner_id = _positive_int(OWNER_ID_ENV, _env_text(env, OWNER_ID_ENV) or "")
    approver_ids = _approver_ids(
        APPROVER_IDS_ENV, _env_text(env, APPROVER_IDS_ENV), owner_id
    )
    targets_raw = _env_text(env, TARGET_QUEUES_ENV)
    if not targets_raw:
        raise ValueError(
            f"{TARGET_QUEUES_ENV} phải được đặt khi bật duyệt Telegram"
            " (dạng tài_khoản=đường_dẫn_db, cách nhau bằng dấu phẩy)"
        )
    upload_timeout_raw = _env_text(env, VIDEO_UPLOAD_TIMEOUT_ENV)
    x_target = _env_text(env, "X_INTENT_TARGET") or "x"
    other_targets = {
        _env_text(env, "TELEGRAM_CHANNEL_TARGET") or "telegram-channel",
        _env_text(env, "YOUTUBE_TARGET") or "youtube-main",
    }
    if x_target in other_targets:
        x_target = ""
    return ApprovalSettings(
        chat_id=chat_id,
        message_thread_id=thread_id,
        owner_id=owner_id,
        target_queues=parse_queue_map(TARGET_QUEUES_ENV, targets_raw),
        approver_ids=approver_ids,
        state_db=_env_text(env, STATE_DB_ENV) or DEFAULT_STATE_DB,
        video_upload_timeout_seconds=(
            _positive_float(VIDEO_UPLOAD_TIMEOUT_ENV, upload_timeout_raw)
            if upload_timeout_raw
            else DEFAULT_VIDEO_UPLOAD_TIMEOUT_SECONDS
        ),
        delegation_enabled=_enabled(env.get(DELEGATION_ENABLED_ENV)),
        publish_schedule=_publish_schedule_from_env(env),
        x_intent_target=x_target,
    )


def _publish_schedule_from_env(
    env: Mapping[str, str],
) -> "publish_slots.PublishSchedule | None":
    """Đọc ``PUBLISH_SLOTS_VN``/``PUBLISH_TIMEZONE_VN``; sai thì ``ValueError`` (fail closed).

    Tắt hẹn giờ mà vẫn đăng ngay sẽ phá đúng thứ cấu hình này hứa, nên cấu hình sai làm
    phần duyệt tắt hẳn thay vì lặng lẽ bỏ lịch.
    """
    try:
        return publish_slots.from_env(env)
    except publish_slots.ScheduleError as exc:
        raise ValueError(f"{publish_slots.SLOTS_ENV}: {exc}") from None


def callback_data(action: str, kind: str, short_id: str) -> str:
    """Dựng ``callback_data`` ngắn, có loại nội dung để sau này thêm ``script``."""
    if action not in ACTIONS:
        raise ValueError(f"action phải là {ACTIONS}")
    if not isinstance(kind, str) or not _KIND_RE.fullmatch(kind):
        raise ValueError("kind phải là chuỗi a-z/0-9 bắt đầu bằng chữ")
    if not isinstance(short_id, str) or not _SHORT_ID_RE.fullmatch(short_id):
        raise ValueError("short_id không hợp lệ")
    value = f"{action}:{kind}:{short_id}"
    if len(value.encode("utf-8")) > MAX_CALLBACK_BYTES:
        raise ValueError(f"callback_data vượt {MAX_CALLBACK_BYTES} byte")
    return value


def parse_callback_data(value: object) -> tuple[str, str, str] | None:
    """Đọc ``callback_data``; trả ``None`` nếu sai dạng (không bao giờ ném)."""
    if not isinstance(value, str) or len(value.encode("utf-8")) > MAX_CALLBACK_BYTES:
        return None
    parts = value.split(":")
    if len(parts) != 3:
        return None
    action, kind, short_id = parts
    if action not in ACTIONS or not _KIND_RE.fullmatch(kind):
        return None
    if not _SHORT_ID_RE.fullmatch(short_id):
        return None
    return action, kind, short_id


def parse_delegation_intent(text: object) -> DelegationIntent:
    """Đọc ý định ủy quyền bằng allowlist mệnh lệnh rõ ràng; không bao giờ đoán.

    Chỉ nhận chuỗi tin nhắn của ``TELEGRAM_OWNER_ID`` trong topic ``#duyệt``. Chuỗi
    được chuẩn hóa NFC, ``casefold`` và gộp khoảng trắng; địa chỉ, cụm cấp quyền và
    lịch sự so trên **chữ còn dấu** (chỉ "ủy/uỷ" được liệt kê thành hai biến thể),
    còn stop word thu hồi so bỏ dấu. Quyền **chỉ**
    được cấp khi toàn bộ câu khớp đúng dạng mệnh lệnh: tùy chọn địa chỉ/lịch sự
    ("em", "hermes", "team", "anh", "cho", "nhé", "nha", "đi", "luôn", "từ giờ") +
    cụm cấp quyền ("ủy quyền tự duyệt", "ủy quyền duyệt", "cho phép tự duyệt",
    "được tự duyệt", "tự duyệt", "ủy quyền") + tùy chọn thời hạn/hạn mức đọc trọn
    vẹn, không còn token nào khác. Mọi câu khác có nhắc từ khóa ủy quyền chỉ nhận
    ``clarify``; stop word đi cùng từ khóa ủy quyền là ``revoke``. Nhờ vậy câu phủ
    định, câu hỏi hay câu kể ("tôi sẽ ủy quyền sau", "chẳng tự duyệt") không bao
    giờ cấp quyền, kể cả khi có cách nói phủ định mới.
    """
    if not isinstance(text, str) or not text.strip():
        return DelegationIntent("ignore")
    normalized = _normalized_delegation_text(text)
    folded = _fold_spelling(normalized)
    has_stop = any(
        _contains_phrase(folded, word) for word in _STOP_WORDS
    ) or any(_contains_phrase(normalized, word) for word in _ACCENTED_STOP_WORDS)
    has_delegation = any(
        _contains_phrase(folded, phrase) for phrase in _DELEGATION_PHRASES
    )
    has_revoke = _contains_phrase(folded, "thu hoi")
    hard_question = "?" in normalized or "？" in normalized
    question = _question_like(folded, hard_question)
    if has_stop or has_revoke:
        if not has_delegation and not has_revoke:
            return DelegationIntent("ignore")
        # Câu hỏi về việc thu hồi vẫn là mơ hồ: hỏi lại thay vì đoán ý.
        if question:
            return DelegationIntent("clarify", reason="question")
        return DelegationIntent("revoke")
    if not question:
        tokens = _delegation_tokens(normalized)
        raw_tokens = [token[0] for token in tokens]
        folded_tokens = [token[1] for token in tokens]
        for start in _address_prefix_ends(raw_tokens):
            end = _match_grant_tokens(raw_tokens, start)
            if end is None:
                continue
            limits = _parse_grant_limits(tokens, folded_tokens, end)
            if limits is not None:
                hours, videos = limits
                return DelegationIntent("grant", hours=hours, videos=videos)
    if question:
        return DelegationIntent("clarify", reason="question")
    if has_delegation:
        return DelegationIntent("clarify", reason="ambiguous")
    return DelegationIntent("ignore")


def _normalized_delegation_text(text: str) -> str:
    """NFC, ``casefold`` và gộp khoảng trắng; giữ dấu để đọc đúng đơn vị thời hạn."""
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def _delegation_tokens(normalized: str) -> list[tuple[str, str]]:
    """Tách token (giữ dấu gốc, kèm dạng bỏ dấu) sau khi bỏ dấu câu ngoài số."""
    cleaned = re.sub(r"(?<!\d)[.,!?;:…]+|[.,!?;:…]+(?!\d)", " ", normalized)
    return [(raw, _fold_spelling(raw)) for raw in cleaned.split()]


def _match_address(tokens: list[str], start: int) -> int | None:
    """Khớp một cụm địa chỉ/lịch sự (còn dấu) tại ``start``."""
    for phrase in _ADDRESS_PHRASES:
        if tuple(tokens[start : start + len(phrase)]) == phrase:
            return start + len(phrase)
    return None


def _address_prefix_ends(tokens: list[str]) -> list[int]:
    """Mọi vị trí kết thúc hợp lệ của phần địa chỉ/lịch sự ở đầu câu."""
    reachable = {0}
    for index in range(len(tokens) + 1):
        if index not in reachable:
            continue
        end = _match_address(tokens, index)
        if end is not None:
            reachable.add(end)
    return sorted(reachable)


def _match_grant_tokens(tokens: list[str], start: int) -> int | None:
    """Khớp cụm cấp quyền dài nhất (còn dấu) tại ``start``."""
    for phrase in _GRANT_TOKEN_PHRASES:
        if tuple(tokens[start : start + len(phrase)]) == phrase:
            return start + len(phrase)
    return None


def _parse_grant_limits(
    tokens: list[tuple[str, str]], folded: list[str], start: int
) -> tuple[float | None, int | None] | None:
    """Đọc phần còn lại: tùy chọn thời hạn, hạn mức video và địa chỉ/lịch sự.

    Trả ``None`` nếu còn bất kỳ token nào không thuộc allowlist, nghĩa là câu không
    phải mệnh lệnh cấp quyền rõ ràng. Thời hạn/hạn mức chỉ nhận dạng đọc trọn vẹn;
    dạng mơ hồ như "30 phút", "3h30", "1 gio", "2 tiếng rưỡi" rơi khỏi allowlist.
    """
    index = start
    hours: float | None = None
    videos: int | None = None
    duration_seen = False
    quota_seen = False
    total = len(tokens)
    raw_tokens = [token[0] for token in tokens]
    while index < total:
        address_end = _match_address(raw_tokens, index)
        if address_end is not None:
            index = address_end
            continue
        if not duration_seen:
            parsed_duration = _duration_tokens_at(tokens, index)
            if parsed_duration is not None:
                hours, index = parsed_duration
                duration_seen = True
                continue
        if not quota_seen:
            parsed_quota = _quota_tokens_at(tokens, folded, index)
            if parsed_quota is not None:
                videos, index = parsed_quota
                quota_seen = True
                continue
        return None
    return hours, videos


def _duration_tokens_at(
    tokens: list[tuple[str, str]], index: int
) -> tuple[float, int] | None:
    """Đọc "trong 2 ngày"/"24h"/"1,5 giờ" tại ``index``; ``None`` nếu không khớp.

    Giá trị làm tròn về 0 giờ (ví dụ "0 giờ", "0,1 giờ", "0 ngày") trả ``None`` để
    câu thành hỏi lại, không bao giờ bị nâng thành một giờ.
    """
    total = len(tokens)
    if index < total and tokens[index][1] == "trong":
        index += 1
    if index >= total:
        return None
    original = tokens[index][0]
    attached = re.fullmatch(r"(\d{1,3}(?:[.,]\d{1,2})?)h", original)
    if attached is not None:
        value = float(attached.group(1).replace(",", "."))
        hours = float(math.floor(value + 0.5))
        if hours < 1:
            return None
        return hours, index + 1
    if not _DURATION_NUMBER_RE.fullmatch(original):
        return None
    if index + 1 >= total:
        return None
    unit = tokens[index + 1][0]
    if unit == "h":
        factor = 1.0
    elif unit in _DURATION_UNITS:
        factor = _DURATION_UNITS[unit]
    else:
        return None
    value = float(original.replace(",", "."))
    hours = float(math.floor(value * factor + 0.5))
    if hours < 1:
        # "0 giờ"/"0,1 giờ"/"0 ngày" không được làm tròn thành 1 giờ.
        return None
    return hours, index + 2


def _quota_tokens_at(
    tokens: list[tuple[str, str]], folded: list[str], index: int
) -> tuple[int, int] | None:
    """Đọc "tối đa 5 video/ngày"/"3 video"/"3 video mỗi ngày" tại ``index``."""
    total = len(tokens)
    if tuple(folded[index : index + 2]) == ("toi", "da"):
        index += 2
    elif tuple(folded[index : index + 2]) == ("moi", "ngay"):
        index += 2
    if index >= total:
        return None
    number = tokens[index][0]
    if not re.fullmatch(r"\d{1,3}", number, re.ASCII):
        return None
    value = int(number)
    if value <= 0:
        return None
    if index + 1 >= total:
        return None
    unit_folded = folded[index + 1]
    if unit_folded in ("video", "vid"):
        index += 2
    elif _VIDEO_UNIT_RE.fullmatch(unit_folded):
        index += 2
    else:
        return None
    if tuple(folded[index : index + 2]) == ("moi", "ngay"):
        index += 2
    return value, index


def _question_like(folded: str, hard_question: bool) -> bool:
    """Câu hỏi thật: dấu hỏi, hoặc từ để hỏi; "không" đầu câu là phủ định."""
    if hard_question:
        return True
    for marker in _QUESTION_MARKERS:
        if marker in ("?", "？"):
            continue
        if marker == "khong":
            # "ủy quyền không" là câu hỏi; "không ủy quyền" là thu hồi.
            if re.search(r"(?<!\w)khong$", folded) is not None:
                return True
            continue
        if _contains_phrase(folded, marker):
            return True
    return False


def _fold_spelling(text: str) -> str:
    """Bỏ dấu tiếng Việt để so khớp; giữ nguyên cấu trúc từ và khoảng trắng."""
    decomposed = unicodedata.normalize("NFD", text)
    without_marks = "".join(
        char for char in decomposed if unicodedata.category(char) != "Mn"
    )
    return without_marks.replace("đ", "d")


def _contains_phrase(text: str, phrase: str) -> bool:
    """Khớp nguyên từ/cụm từ đã bỏ dấu, không khớp bên trong một từ khác."""
    return re.search(
        r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text
    ) is not None


def _reply_is_topic_root(
    message: Mapping[str, Any], reply: object
) -> bool:
    """``reply_to_message`` là tin gốc của topic, không phải trích nội dung khác."""
    if not isinstance(reply, Mapping):
        return False
    if message.get("is_topic_message") is True and isinstance(
        reply.get("forum_topic_created"), Mapping
    ):
        return True
    reply_id = reply.get("message_id")
    thread_id = message.get("message_thread_id")
    if isinstance(reply_id, bool) or not isinstance(reply_id, int):
        return False
    if isinstance(thread_id, bool) or not isinstance(thread_id, int):
        return False
    return reply_id == thread_id


# Chỉ những lỗi 400 này nghĩa là **tin được trả lời** không còn/không cùng topic;
# gửi lại không kèm trả lời là an toàn. Lỗi 400 khác (sai chat, thiếu quyền…), 413,
# hay 2xx nhưng `ok:false`/không phải JSON thì **không** thử lại: gửi lặp tin duyệt
# hoặc tải video lần hai còn tệ hơn lỗi gốc.
_MISSING_REPLY_TARGET_HINTS = (
    "message to be replied not found",
    "message to reply not found",
    "replied message not found",
    "reply message not found",
    "thread not found",
)


def _missing_reply_target(exc: PermanentError) -> bool:
    """``PermanentError`` có phải HTTP 400 báo tin trả lời/chuỗi không tìm thấy."""
    text = str(exc).casefold()
    if "http 400" not in text:
        return False
    return any(hint in text for hint in _MISSING_REPLY_TARGET_HINTS)


def delegation_limits(
    hours: float | None, videos: int | None
) -> tuple[float, int]:
    """Áp mặc định 24 giờ/3 video và trần 7 ngày/10 video mỗi ngày."""
    chosen_hours = DEFAULT_DELEGATION_HOURS if hours is None else float(hours)
    chosen_videos = DEFAULT_DELEGATION_VIDEOS if videos is None else int(videos)
    return (
        min(max(chosen_hours, 1.0), MAX_DELEGATION_HOURS),
        min(max(chosen_videos, 1), MAX_DELEGATION_VIDEOS),
    )


_AUTO_DECISIONS_TABLE = """CREATE TABLE IF NOT EXISTS approval_auto_decisions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    short_id      TEXT NOT NULL,
    kind          TEXT NOT NULL,
    delegation_id INTEGER NOT NULL,
    decided_at    REAL NOT NULL,
    decided_by    INTEGER
);"""

_SCHEMA = """
CREATE TABLE IF NOT EXISTS approval_requests (
    short_id    TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,
    content_id  TEXT NOT NULL,
    state       TEXT NOT NULL CHECK (state IN ('pending','approved','rejected','expired')),
    message_id  TEXT,
    package_hash TEXT,
    targets     TEXT,
    video_message_id TEXT,
    message_text TEXT,
    status_text TEXT,
    expire_reason TEXT,
    created_at  REAL NOT NULL,
    decided_at  REAL,
    decided_by  INTEGER,
    delegation_id INTEGER,
    settled_at  REAL,
    cancel_button_until REAL
);

CREATE TABLE IF NOT EXISTS approval_delegations (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    granted_at        REAL NOT NULL,
    expires_at        REAL NOT NULL,
    max_videos_per_day INTEGER NOT NULL,
    granted_by        INTEGER NOT NULL,
    source_message_id TEXT,
    activated_at      REAL,
    revoked_at        REAL,
    revoke_reason     TEXT
);

CREATE TABLE IF NOT EXISTS approval_delegation_messages (
    chat_id    TEXT NOT NULL,
    message_id INTEGER NOT NULL,
    seen_at    REAL NOT NULL,
    PRIMARY KEY (chat_id, message_id)
);

CREATE TABLE IF NOT EXISTS approval_delegation_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    delegation_id INTEGER,
    at            REAL NOT NULL,
    event         TEXT NOT NULL,
    content_id    TEXT,
    short_id      TEXT,
    kind          TEXT,
    actor_id      INTEGER,
    detail        TEXT
);

CREATE TABLE IF NOT EXISTS approval_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approval_jobs (
    short_id      TEXT NOT NULL,
    content_id    TEXT NOT NULL,
    account       TEXT NOT NULL,
    approved_hash TEXT NOT NULL,
    run_at        REAL NOT NULL,
    publish_at    REAL,
    created_at    REAL NOT NULL,
    notified_at   REAL,
    PRIMARY KEY (short_id, account)
);

""" + _AUTO_DECISIONS_TABLE + """

CREATE TABLE IF NOT EXISTS approval_job_claims (
    short_id      TEXT NOT NULL,
    content_id    TEXT NOT NULL,
    account       TEXT NOT NULL,
    approved_hash TEXT NOT NULL,
    created_at    REAL NOT NULL,
    PRIMARY KEY (short_id, account)
);

CREATE TABLE IF NOT EXISTS approval_notifications (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    short_id         TEXT NOT NULL,
    kind             TEXT NOT NULL,
    accounts         TEXT,
    detail           TEXT,
    created_at       REAL NOT NULL,
    edited_at        REAL,
    replied_at       REAL,
    extra_replied_at REAL,
    sent_at          REAL,
    attempts         INTEGER NOT NULL DEFAULT 0,
    next_attempt_at  REAL NOT NULL DEFAULT 0,
    failed_at        REAL,
    last_error       TEXT,
    UNIQUE (short_id, kind)
);

CREATE TABLE IF NOT EXISTS approval_unpins (
    message_id TEXT PRIMARY KEY,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at REAL NOT NULL DEFAULT 0
);
"""

_REBUILD_REQUESTS_STATEMENTS = (
    "ALTER TABLE approval_requests RENAME TO approval_requests_old",
    """
CREATE TABLE approval_requests (
    short_id    TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,
    content_id  TEXT NOT NULL,
    state       TEXT NOT NULL CHECK (state IN ('pending','approved','rejected','expired')),
    message_id  TEXT,
    package_hash TEXT,
    targets     TEXT,
    video_message_id TEXT,
    message_text TEXT,
    status_text TEXT,
    expire_reason TEXT,
    created_at  REAL NOT NULL,
    decided_at  REAL,
    decided_by  INTEGER,
    delegation_id INTEGER,
    settled_at  REAL,
    cancel_button_until REAL
)
""",
    """
INSERT INTO approval_requests
    (rowid, short_id, kind, content_id, state, message_id, package_hash, targets,
     video_message_id, message_text, status_text, expire_reason, created_at,
     decided_at, decided_by, delegation_id, settled_at, cancel_button_until)
SELECT
    rowid, short_id, kind, content_id, state, message_id, package_hash, targets,
    video_message_id, message_text, status_text, expire_reason, created_at,
     decided_at, decided_by, delegation_id, settled_at, NULL
FROM approval_requests_old
""",
    "DROP TABLE approval_requests_old",
)

_OFFSET_KEY = "update_offset"


class _PinOutcome(Enum):
    """Kết quả một lời gọi ghim/bỏ ghim; lỗi tạm thời mới đáng thử lại."""

    DONE = "done"
    TRANSIENT = "transient"


class ApprovalStore:
    """SQLite nhỏ: mã ngắn → nội dung, trạng thái quyết định, job đã xếp và offset.

    Offset được ghi sau khi xử lý update, nên khởi động lại không xử lý lại update cũ;
    nếu tiến trình chết giữa xử lý và ghi offset, lần sau xử lý lại — ``approve`` của
    hàng đợi vốn idempotent nên không tạo job trùng. Bảng ``approval_jobs`` ghi lại job
    do từng yêu cầu xếp hàng, để ❌ chỉ hủy job của chính yêu cầu đó.
    """

    def __init__(self, db_path: str) -> None:
        if not isinstance(db_path, str) or not db_path.strip():
            raise ValueError("db_path phải là chuỗi không rỗng")
        self._path = db_path
        self._closed = False
        self._lock = threading.RLock()
        # Dispatcher T033 đọc/ghi yêu cầu từ thread nền; khóa dưới đây tuần tự hóa.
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
        try:
            self._migrate()
        except BaseException:
            self._conn.close()
            raise

    def __repr__(self) -> str:
        return f"ApprovalStore(path={self._path!r})"

    def _migrate(self) -> None:
        """Thêm cột mới và mở rộng trạng thái cho DB tạo trước bản này.

        Dựng lại bảng đổi CHECK phải chạy trong một giao dịch: SQLite không sửa được
        CHECK tại chỗ, còn đứt giữa chừng thì bảng cũ và dữ liệu phải còn nguyên.
        """
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            columns = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(approval_requests)")
            }
            if "package_hash" not in columns:
                self._conn.execute(
                    "ALTER TABLE approval_requests ADD COLUMN package_hash TEXT"
                )
            if "targets" not in columns:
                self._conn.execute(
                    "ALTER TABLE approval_requests ADD COLUMN targets TEXT"
                )
            if "video_message_id" not in columns:
                self._conn.execute(
                    "ALTER TABLE approval_requests ADD COLUMN video_message_id TEXT"
                )
            if "message_text" not in columns:
                self._conn.execute(
                    "ALTER TABLE approval_requests ADD COLUMN message_text TEXT"
                )
            if "status_text" not in columns:
                self._conn.execute(
                    "ALTER TABLE approval_requests ADD COLUMN status_text TEXT"
                )
            if "expire_reason" not in columns:
                self._conn.execute(
                    "ALTER TABLE approval_requests ADD COLUMN expire_reason TEXT"
                )
            if "delegation_id" not in columns:
                self._conn.execute(
                    "ALTER TABLE approval_requests ADD COLUMN delegation_id INTEGER"
                )
            if "settled_at" not in columns:
                self._conn.execute(
                    "ALTER TABLE approval_requests ADD COLUMN settled_at REAL"
                )
            if "cancel_button_until" not in columns:
                self._conn.execute(
                    "ALTER TABLE approval_requests ADD COLUMN"
                    " cancel_button_until REAL"
                )
            delegation_columns = {
                row["name"]
                for row in self._conn.execute(
                    "PRAGMA table_info(approval_delegations)"
                )
            }
            if "activated_at" not in delegation_columns:
                self._conn.execute(
                    "ALTER TABLE approval_delegations ADD COLUMN activated_at REAL"
                )
                # Dòng cũ đã có hiệu lực từ lúc cấp; chỉ dòng mới chờ xác nhận.
                self._conn.execute(
                    "UPDATE approval_delegations SET activated_at = granted_at"
                    " WHERE revoked_at IS NULL"
                )
            job_columns = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(approval_jobs)")
            }
            if "notified_at" not in job_columns:
                self._conn.execute(
                    "ALTER TABLE approval_jobs ADD COLUMN notified_at REAL"
                )
            if "publish_at" not in job_columns:
                self._conn.execute(
                    "ALTER TABLE approval_jobs ADD COLUMN publish_at REAL"
                )
            notification_columns = {
                row["name"]
                for row in self._conn.execute(
                    "PRAGMA table_info(approval_notifications)"
                )
            }
            if "attempts" not in notification_columns:
                self._conn.execute(
                    "ALTER TABLE approval_notifications ADD COLUMN"
                    " attempts INTEGER NOT NULL DEFAULT 0"
                )
            if "next_attempt_at" not in notification_columns:
                self._conn.execute(
                    "ALTER TABLE approval_notifications ADD COLUMN"
                    " next_attempt_at REAL NOT NULL DEFAULT 0"
                )
            if "failed_at" not in notification_columns:
                self._conn.execute(
                    "ALTER TABLE approval_notifications ADD COLUMN failed_at REAL"
                )
            if "last_error" not in notification_columns:
                self._conn.execute(
                    "ALTER TABLE approval_notifications ADD COLUMN last_error TEXT"
                )
            auto_columns = {
                row["name"]
                for row in self._conn.execute(
                    "PRAGMA table_info(approval_auto_decisions)"
                )
            }
            if "id" not in auto_columns:
                # Sổ cũ khóa theo short_id nên tự duyệt lại cùng yêu cầu không
                # tính thêm suất ngày. Dựng lại với khóa tự tăng, giữ nguyên dòng.
                self._conn.execute(
                    "ALTER TABLE approval_auto_decisions"
                    " RENAME TO approval_auto_decisions_old"
                )
                self._conn.execute(_AUTO_DECISIONS_TABLE)
                self._conn.execute(
                    "INSERT INTO approval_auto_decisions"
                    " (short_id, kind, delegation_id, decided_at, decided_by)"
                    " SELECT short_id, kind, delegation_id, decided_at,"
                    " decided_by FROM approval_auto_decisions_old ORDER BY rowid"
                )
                self._conn.execute("DROP TABLE approval_auto_decisions_old")
            unpin_columns = {
                row["name"]
                for row in self._conn.execute(
                    "PRAGMA table_info(approval_unpins)"
                )
            }
            if "attempts" not in unpin_columns:
                self._conn.execute(
                    "ALTER TABLE approval_unpins ADD COLUMN"
                    " attempts INTEGER NOT NULL DEFAULT 0"
                )
            if "next_attempt_at" not in unpin_columns:
                self._conn.execute(
                    "ALTER TABLE approval_unpins ADD COLUMN"
                    " next_attempt_at REAL NOT NULL DEFAULT 0"
                )
            row = self._conn.execute(
                "SELECT sql FROM sqlite_master"
                " WHERE type = 'table' AND name = 'approval_requests'"
            ).fetchone()
            table_sql = row["sql"] if row is not None else ""
            if "'expired'" not in (table_sql or ""):
                # SQLite không sửa được CHECK; dựng lại bảng để nhận 'expired'.
                for statement in _REBUILD_REQUESTS_STATEMENTS:
                    self._conn.execute(statement)
            # Sổ quyết định tự duyệt chỉ thêm, không xóa khi thu hồi. Nạp một lần
            # cho DB tạo trước bảng này để hạn mức ngày không bị reset.
            self._conn.execute(
                "INSERT INTO approval_auto_decisions"
                " (short_id, kind, delegation_id, decided_at, decided_by)"
                " SELECT r.short_id, r.kind, r.delegation_id, r.decided_at,"
                " r.decided_by FROM approval_requests r"
                " WHERE r.state = 'approved' AND r.delegation_id IS NOT NULL"
                " AND r.decided_at IS NOT NULL AND NOT EXISTS ("
                "  SELECT 1 FROM approval_auto_decisions d"
                "  WHERE d.short_id = r.short_id"
                "  AND d.decided_at = r.decided_at)"
            )
        except BaseException:
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
            raise
        else:
            self._conn.execute("COMMIT")

    def create_request(
        self,
        *,
        short_id: str,
        kind: str,
        content_id: str,
        created_at: float,
        package_hash: str | None = None,
        targets: Iterable[str] | None = None,
    ) -> ApprovalRequest:
        """Ghi yêu cầu ``pending``; ``short_id`` trùng thì ném ``sqlite3.IntegrityError``."""
        if not isinstance(short_id, str) or not _SHORT_ID_RE.fullmatch(short_id):
            raise ValueError("short_id không hợp lệ")
        if not isinstance(kind, str) or not _KIND_RE.fullmatch(kind):
            raise ValueError("kind không hợp lệ")
        if not isinstance(content_id, str) or not content_id.strip():
            raise ValueError("content_id phải là chuỗi không rỗng")
        if package_hash is not None and (
            not isinstance(package_hash, str) or not package_hash.strip()
        ):
            raise ValueError("package_hash phải là chuỗi không rỗng hoặc None")
        targets_json = _targets_json(targets)
        with self._lock:
            self._conn.execute(
                "INSERT INTO approval_requests"
                " (short_id, kind, content_id, state, message_id, package_hash, targets,"
                " created_at) VALUES (?, ?, ?, 'pending', NULL, ?, ?, ?)",
                (
                    short_id,
                    kind,
                    content_id,
                    package_hash,
                    targets_json,
                    float(created_at),
                ),
            )
            return self._get(short_id)

    def set_message_id(
        self, short_id: str, message_id: str, text: str | None = None
    ) -> None:
        """Lưu ID tin nút; kèm nguyên văn tin nhắn khi biết để sau này thêm trạng thái."""
        with self._lock:
            if text is None:
                self._conn.execute(
                    "UPDATE approval_requests SET message_id = ? WHERE short_id = ?",
                    (message_id, short_id),
                )
            else:
                self._conn.execute(
                    "UPDATE approval_requests SET message_id = ?, message_text = ?"
                    " WHERE short_id = ?",
                    (message_id, text, short_id),
                )

    def set_status_text(self, short_id: str, status_text: str) -> None:
        """Ghi dòng trạng thái đã áp lên tin nhắn để không sửa lặp khi bấm lại."""
        with self._lock:
            self._conn.execute(
                "UPDATE approval_requests SET status_text = ? WHERE short_id = ?",
                (status_text, short_id),
            )

    def set_cancel_button(self, short_id: str, until: float) -> None:
        """Ghi mốc còn hiện nút "Hủy hẹn giờ" trên tin duyệt (T075).

        Nhịp sau dùng mốc này để gỡ nút đúng lúc video tới giờ đăng, kể cả khi tiến
        trình khởi động lại giữa chừng.
        """
        with self._lock:
            self._conn.execute(
                "UPDATE approval_requests SET cancel_button_until = ?"
                " WHERE short_id = ?",
                (float(until), short_id),
            )

    def clear_cancel_button(self, short_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE approval_requests SET cancel_button_until = NULL"
                " WHERE short_id = ?",
                (short_id,),
            )

    def due_cancel_buttons(self, now: float) -> tuple[ApprovalRequest, ...]:
        """Yêu cầu đã tới giờ phải gỡ nút "Hủy hẹn giờ" khỏi tin duyệt."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM approval_requests"
                " WHERE cancel_button_until IS NOT NULL AND cancel_button_until <= ?"
                " ORDER BY cancel_button_until, rowid",
                (float(now),),
            ).fetchall()
        return tuple(self._request_from_row(row) for row in rows)

    def set_video_message_id(self, short_id: str, message_id: str) -> None:
        """Ghi ID tin nhắn video đã tải lên trước tin nút (chỉ để hiển thị)."""
        with self._lock:
            self._conn.execute(
                "UPDATE approval_requests SET video_message_id = ? WHERE short_id = ?",
                (message_id, short_id),
            )

    def expire_pending_except(
        self, kind: str, content_id: str, keep_short_id: str
    ) -> int:
        """Đánh dấu ``expired`` mọi yêu cầu ``pending`` khác của cùng nội dung.

        Idempotent: chạy lại không đổi gì thêm. Dùng khi gửi/tái dùng yêu cầu duyệt
        gói để nút của yêu cầu cũ (kể cả yêu cầu không có video tạo trước bản này)
        không còn hiệu lực. Trả số yêu cầu vừa chuyển trạng thái.
        """
        return len(
            self.expire_pending_except_requests(kind, content_id, keep_short_id)
        )

    def expire_pending_except_requests(
        self, kind: str, content_id: str, keep_short_id: str
    ) -> tuple[ApprovalRequest, ...]:
        """Như ``expire_pending_except`` nhưng trả bản ghi vừa ``expired``.

        Nơi gọi dùng danh sách này để sửa tin nhắn cũ; lần chạy sau không trả lại yêu
        cầu đã ``expired``.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM approval_requests"
                " WHERE kind = ? AND content_id = ? AND state = 'pending'"
                " AND short_id != ?",
                (kind, content_id, keep_short_id),
            ).fetchall()
            if not rows:
                return ()
            self._conn.execute(
                "UPDATE approval_requests SET state = 'expired'"
                " WHERE kind = ? AND content_id = ? AND state = 'pending'"
                " AND short_id != ?",
                (kind, content_id, keep_short_id),
            )
        return tuple(self._request_from_row(row) for row in rows)

    def delete_request(self, short_id: str) -> None:
        """Bỏ yêu cầu chưa gửi được (gửi tin nhắn lỗi); không đụng yêu cầu đã có."""
        with self._lock:
            self._conn.execute(
                "DELETE FROM approval_requests"
                " WHERE short_id = ? AND state = 'pending'",
                (short_id,),
            )

    def delete_orphan_pending(self, before: float) -> tuple[str, ...]:
        """Xóa yêu cầu ``pending`` chưa từng gửi, tạo trước ``before`` (epoch giây).

        Chỉ dùng lúc khởi động: tiến trình chết giữa lúc tạo yêu cầu và gửi tin để
        lại bản ghi không có ``message_id``; bản ghi mới hơn có thể đang được gửi.
        Trả các ``video_message_id`` đã biết của bản ghi bị xóa để nơi gọi xóa luôn
        tin video mồ côi trên Telegram (bản ghi không có video trả rỗng).
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT video_message_id FROM approval_requests"
                " WHERE state = 'pending' AND message_id IS NULL"
                " AND created_at < ?",
                (float(before),),
            ).fetchall()
            self._conn.execute(
                "DELETE FROM approval_requests"
                " WHERE state = 'pending' AND message_id IS NULL"
                " AND created_at < ?",
                (float(before),),
            )
        return tuple(
            row["video_message_id"]
            for row in rows
            if row["video_message_id"] is not None
        )

    def get_request(self, short_id: str) -> ApprovalRequest | None:
        if not isinstance(short_id, str) or not short_id:
            return None
        try:
            return self._get(short_id)
        except KeyError:
            return None

    def latest_request(
        self, kind: str, content_id: str, *, sent_only: bool = False
    ) -> ApprovalRequest | None:
        """Yêu cầu duyệt mới nhất của ``(loại, nội dung)``; ``None`` nếu chưa có.

        Dispatcher dùng để biết đã gửi yêu cầu hay chưa mà không gửi trùng sau khởi
        động lại. ``sent_only`` bỏ qua yêu cầu chưa có ``message_id`` (đang gửi hoặc
        tiến trình chết giữa lúc tạo và lúc gửi), tránh trả mã không có nút thật.
        ``kind``/``content_id`` sai dạng trả ``None`` thay vì ném.
        """
        if not isinstance(kind, str) or not _KIND_RE.fullmatch(kind):
            return None
        if not isinstance(content_id, str) or not content_id.strip():
            return None
        condition = " AND message_id IS NOT NULL" if sent_only else ""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM approval_requests"
                f" WHERE kind = ? AND content_id = ?{condition}"
                " ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (kind, content_id.strip()),
            ).fetchone()
        if row is None:
            return None
        return self._request_from_row(row)

    def latest_pending_request(
        self, content_id: str, *, sent_only: bool = True
    ) -> ApprovalRequest | None:
        """Yêu cầu ``pending`` mới nhất của ``content_id``, bất kể loại.

        Dùng cho yêu cầu gửi lại của Hermes: chỉ có yêu cầu đang chờ mới được gửi
        lại. ``sent_only`` bỏ qua bản ghi chưa có ``message_id`` (đang gửi hoặc mồ
        côi do tiến trình chết), tránh báo đã gửi lại khi không có nút thật.
        """
        if not isinstance(content_id, str) or not content_id.strip():
            return None
        condition = " AND message_id IS NOT NULL" if sent_only else ""
        with self._lock:
            row = self._conn.execute(
                f"SELECT * FROM approval_requests"
                f" WHERE content_id = ? AND state = 'pending'{condition}"
                " ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (content_id.strip(),),
            ).fetchone()
        if row is None:
            return None
        return self._request_from_row(row)

    def resend_requested_at(self, content_id: str) -> float | None:
        """Mốc gửi lại duyệt gần nhất của ``content_id``; ``None`` nếu chưa có."""
        key = _resend_key(content_id)
        if key is None:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM approval_meta WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        try:
            return float(row["value"])
        except (TypeError, ValueError):
            return None

    def record_resend_request(self, content_id: str, when: float) -> None:
        """Ghi mốc gửi lại duyệt để giới hạn một lần mỗi nội dung trong 2 phút."""
        key = _resend_key(content_id)
        if key is None:
            raise ValueError("content_id phải là chuỗi không rỗng")
        with self._lock:
            self._conn.execute(
                "INSERT INTO approval_meta (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(float(when))),
            )

    def grant_delegation(
        self,
        *,
        granted_at: float,
        expires_at: float,
        max_videos_per_day: int,
        granted_by: int,
        source_message_id: str | None = None,
        active: bool = True,
    ) -> Delegation:
        """Ghi một lần ủy quyền mới; dòng mới nhất đã kích hoạt mới có hiệu lực.

        Ops đặt ``active=False`` để chờ gửi tin xác nhận rồi mới gọi
        ``activate_delegation``; mặc định ``True`` giữ tương thích cho nơi gọi trực
        tiếp đã xác nhận trước khi ghi.
        """
        if expires_at <= granted_at:
            raise ValueError("expires_at phải sau granted_at")
        if not 1 <= int(max_videos_per_day) <= MAX_DELEGATION_VIDEOS:
            raise ValueError("max_videos_per_day ngoài giới hạn")
        activated_at = float(granted_at) if active else None
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO approval_delegations"
                " (granted_at, expires_at, max_videos_per_day, granted_by,"
                " source_message_id, activated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    float(granted_at),
                    float(expires_at),
                    int(max_videos_per_day),
                    int(granted_by),
                    source_message_id,
                    activated_at,
                ),
            )
            delegation_id = int(cursor.lastrowid)
        delegation = self.get_delegation(delegation_id)
        assert delegation is not None
        return delegation

    def activate_delegation(
        self, delegation_id: int, activated_at: float
    ) -> Delegation | None:
        """Kích hoạt dòng ủy quyền sau khi tin xác nhận đã gửi thành công.

        Chỉ đổi dòng chưa bị thu hồi và chưa kích hoạt; trả ``None`` nếu dòng đã đổi
        trạng thái trong lúc gửi xác nhận.
        """
        with self._lock:
            self._conn.execute(
                "UPDATE approval_delegations SET activated_at = ?"
                " WHERE id = ? AND revoked_at IS NULL AND activated_at IS NULL",
                (float(activated_at), int(delegation_id)),
            )
        return self.get_delegation(int(delegation_id))

    def get_delegation(self, delegation_id: int) -> Delegation | None:
        """Đọc một dòng ủy quyền theo khóa; ``None`` nếu không có."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM approval_delegations WHERE id = ?",
                (int(delegation_id),),
            ).fetchone()
        return None if row is None else self._delegation_from_row(row)

    def active_delegation(self, now: float) -> Delegation | None:
        """Ủy quyền còn hiệu lực tại ``now``; dòng mới nhất thắng."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM approval_delegations ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        delegation = self._delegation_from_row(row)
        if delegation.revoked_at is not None:
            return None
        if delegation.activated_at is None:
            return None
        if delegation.expires_at <= float(now):
            return None
        return delegation

    def revoke_delegation(
        self, now: float, *, reason: str, actor_id: int | None = None
    ) -> Delegation | None:
        """Thu hồi dòng ủy quyền mới nhất chưa thu hồi; trả dòng vừa đổi."""
        del actor_id  # người thu hồi ghi trong sổ sự kiện, không phải cột này
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("reason phải là chuỗi không rỗng")
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM approval_delegations"
                " WHERE revoked_at IS NULL ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            self._conn.execute(
                "UPDATE approval_delegations SET revoked_at = ?, revoke_reason = ?"
                " WHERE id = ? AND revoked_at IS NULL",
                (float(now), reason.strip(), int(row["id"])),
            )
        return self.get_delegation(int(row["id"]))

    def revoke_disabled_delegations(self, now: float) -> tuple[Delegation, ...]:
        """Thu hồi mọi dòng chưa thu hồi khi công tắc ủy quyền tắt lúc khởi động.

        Kể cả dòng đã hết hạn hoặc chưa kích hoạt: bật lại công tắc sau này không bao
        giờ làm sống lại quyền cũ.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM approval_delegations WHERE revoked_at IS NULL"
            ).fetchall()
            if not rows:
                return ()
            self._conn.execute(
                "UPDATE approval_delegations SET revoked_at = ?, revoke_reason = ?"
                " WHERE revoked_at IS NULL",
                (float(now), DELEGATION_DISABLED),
            )
        return tuple(self._delegation_from_row(row) for row in rows)

    def expire_delegations(self, now: float) -> tuple[Delegation, ...]:
        """Đánh dấu hết hạn các dòng đã quá ``expires_at``; trả các dòng vừa đổi."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM approval_delegations"
                " WHERE revoked_at IS NULL AND expires_at <= ?",
                (float(now),),
            ).fetchall()
            if not rows:
                return ()
            self._conn.execute(
                "UPDATE approval_delegations SET revoked_at = expires_at,"
                " revoke_reason = ? WHERE revoked_at IS NULL AND expires_at <= ?",
                (DELEGATION_EXPIRED, float(now)),
            )
        return tuple(self._delegation_from_row(row) for row in rows)

    def record_delegation_event(
        self,
        *,
        at: float,
        event: str,
        delegation_id: int | None = None,
        content_id: str | None = None,
        short_id: str | None = None,
        kind: str | None = None,
        actor_id: int | None = None,
        detail: str | None = None,
    ) -> None:
        """Ghi sổ cấp/thu hồi/tự duyệt; ``event`` là mã máy đọc cố định."""
        if event not in _DELEGATION_EVENT_CHOICES:
            raise ValueError(f"event phải là {sorted(_DELEGATION_EVENT_CHOICES)}")
        with self._lock:
            self._conn.execute(
                "INSERT INTO approval_delegation_events"
                " (delegation_id, at, event, content_id, short_id, kind, actor_id,"
                " detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    delegation_id,
                    float(at),
                    event,
                    content_id,
                    short_id,
                    kind,
                    actor_id,
                    detail,
                ),
            )

    def delegation_events(self, *, limit: int = 50) -> tuple[DelegationEvent, ...]:
        """Sổ ủy quyền mới nhất trước; dùng cho ops_status/báo cáo và test."""
        if limit <= 0:
            return ()
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM approval_delegation_events"
                " ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return tuple(
            DelegationEvent(
                id=int(row["id"]),
                at=float(row["at"]),
                event=str(row["event"]),
                delegation_id=row["delegation_id"],
                content_id=row["content_id"],
                short_id=row["short_id"],
                kind=row["kind"],
                actor_id=row["actor_id"],
                detail=row["detail"],
            )
            for row in rows
        )

    def count_auto_approved(
        self, kind: str, day_start: float, day_end: float
    ) -> int:
        """Số quyết định tự duyệt ``kind`` trong khoảng nửa mở ``[start, end)``.

        Đếm từ sổ ``approval_auto_decisions`` chỉ thêm: thu hồi/hết hạn đổi trạng
        thái yêu cầu nhưng không trả lại hạn mức trong ngày.
        """
        if not isinstance(kind, str) or not _KIND_RE.fullmatch(kind):
            raise ValueError("kind không hợp lệ")
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM approval_auto_decisions"
                " WHERE kind = ? AND decided_at >= ? AND decided_at < ?",
                (kind, float(day_start), float(day_end)),
            ).fetchone()
        return int(row[0])

    def delegation_is_active(self, delegation_id: int, now: float) -> bool:
        """Dòng ủy quyền còn hiệu lực tại ``now``; thiếu dòng coi như hết hiệu lực."""
        with self._lock:
            row = self._conn.execute(
                "SELECT activated_at, revoked_at, expires_at"
                " FROM approval_delegations WHERE id = ?",
                (int(delegation_id),),
            ).fetchone()
        if row is None:
            return False
        return (
            row["revoked_at"] is None
            and row["activated_at"] is not None
            and float(row["expires_at"]) > float(now)
        )

    def pending_requests(self) -> tuple[ApprovalRequest, ...]:
        """Mọi yêu cầu ``pending`` theo thứ tự gửi; dùng cho nhịp tự duyệt."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM approval_requests WHERE state = 'pending'"
                " ORDER BY created_at, rowid"
            ).fetchall()
        return tuple(self._request_from_row(row) for row in rows)

    def auto_approved_requests(self) -> tuple[ApprovalRequest, ...]:
        """Yêu cầu đã ``approved`` bởi ủy quyền; dùng khi cần thu hồi trước khi đăng."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM approval_requests"
                " WHERE state = 'approved' AND delegation_id IS NOT NULL"
                " ORDER BY created_at, rowid"
            ).fetchall()
        return tuple(self._request_from_row(row) for row in rows)

    def delegated_requests_for_sweep(self, now: float) -> tuple[ApprovalRequest, ...]:
        """Yêu cầu tự duyệt cần quét thu hồi/hết hạn tại ``now``.

        Gồm yêu cầu còn ``approved`` chưa đóng, yêu cầu đã ``expired`` mà job còn chờ
        báo link (dấu vết bản cũ đánh dấu hết hiệu lực trước khi hủy job), **và** yêu
        cầu đã ``settled_at`` nhưng còn job hẹn giờ trong tương lai: Giám đốc vẫn phải
        thu hồi được một video đã tải lên và đang chờ giờ đăng, kể cả sau khi đã báo
        link (T075). Yêu cầu đã đóng mà không còn job tương lai bị loại để bước quét
        không đọc lại mãi các dòng đã xong.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM approval_requests r"
                " WHERE r.delegation_id IS NOT NULL AND ("
                "  (r.state = 'approved' AND ("
                "     r.settled_at IS NULL OR EXISTS ("
                "       SELECT 1 FROM approval_jobs j WHERE j.short_id = r.short_id"
                "       AND j.publish_at > ?)))"
                "  OR (r.state = 'expired' AND r.settled_at IS NULL AND EXISTS ("
                "     SELECT 1 FROM approval_jobs j WHERE j.short_id = r.short_id"
                "     AND j.notified_at IS NULL)))"
                " ORDER BY r.created_at, r.rowid",
                (float(now),),
            ).fetchall()
        return tuple(self._request_from_row(row) for row in rows)

    def settle_script_request(
        self,
        short_id: str,
        at: float,
        *,
        settle_notifications: bool = False,
    ) -> bool:
        """Đóng yêu cầu kịch bản tự duyệt đã được Dispatcher dùng hoặc đã rút.

        Kịch bản không có job đăng, nên điều kiện "đã có job" của
        ``settle_delegated_request`` không áp dụng. Chỉ nhận trạng thái ``approved``
        (Dispatcher đã lấy kịch bản) hoặc ``expired`` (đã rút trước khi dùng).
        ``settle_notifications`` đánh dấu các thông báo còn chờ là đã xử lý trong
        cùng giao dịch, dùng khi đường gọi đã chốt yêu cầu mà không có Telegram.
        """
        if not isinstance(short_id, str) or not short_id:
            return False
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cursor = self._conn.execute(
                    "UPDATE approval_requests SET settled_at = ?"
                    " WHERE short_id = ? AND delegation_id IS NOT NULL"
                    " AND settled_at IS NULL AND kind = 'script'"
                    " AND state IN ('approved','expired')"
                    " AND NOT EXISTS (SELECT 1 FROM approval_job_claims"
                    "                 WHERE short_id = ?)",
                    (float(at), short_id, short_id),
                )
                settled = cursor.rowcount == 1
                if settled and settle_notifications:
                    self._settle_notifications_locked(short_id, at)
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")
            return settled

    def settle_delegated_request(
        self,
        short_id: str,
        at: float,
        *,
        settle_notifications: bool = False,
    ) -> bool:
        """Đánh dấu yêu cầu tự duyệt đã xong; ``True`` đúng lần đầu chuyển.

        Chỉ đóng khi không còn quyền sở hữu job chờ ghi và mọi job đã báo xong, và
        yêu cầu đã ``expired`` hoặc đã từng có job. Yêu cầu ``approved`` chưa có job
        nào không bị đóng: đó là quyết định còn dở, cần khôi phục/quét tiếp.
        ``settle_notifications`` đi kèm giao dịch đóng để yêu cầu đã chốt không còn
        dòng thông báo nào sửa lại thẻ cũ khi dịch vụ chạy lại.
        """
        if not isinstance(short_id, str) or not short_id:
            return False
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cursor = self._conn.execute(
                    "UPDATE approval_requests SET settled_at = ?"
                    " WHERE short_id = ? AND delegation_id IS NOT NULL"
                    " AND settled_at IS NULL"
                    " AND NOT EXISTS (SELECT 1 FROM approval_job_claims"
                    "                 WHERE short_id = ?)"
                    " AND NOT EXISTS (SELECT 1 FROM approval_jobs"
                    "                 WHERE short_id = ? AND notified_at IS NULL)"
                    " AND (state = 'expired' OR EXISTS ("
                    "      SELECT 1 FROM approval_jobs WHERE short_id = ?))",
                    (
                        float(at),
                        short_id,
                        short_id,
                        short_id,
                        short_id,
                    ),
                )
                settled = cursor.rowcount == 1
                if settled and settle_notifications:
                    self._settle_notifications_locked(short_id, at)
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")
            return settled

    def settle_notifications(self, short_id: str, at: float) -> int:
        """Đánh dấu mọi thông báo còn chờ của yêu cầu là đã xử lý, không gửi.

        Đường không có Telegram (ví dụ quét lúc ``APPROVAL_ENABLED`` tắt) vẫn chốt
        xong yêu cầu; dòng còn chờ không được sửa lại thẻ cũ khi dịch vụ bật lại
        sau nhiều giờ. Trả số dòng đã đổi.
        """
        if not isinstance(short_id, str) or not short_id:
            return 0
        with self._lock:
            return self._settle_notifications_locked(short_id, at)

    def _settle_notifications_locked(self, short_id: str, at: float) -> int:
        """Phần SQL chung của ``settle_notifications``, gọi khi đã giữ khóa."""
        cursor = self._conn.execute(
            "UPDATE approval_notifications SET sent_at = ?,"
            " edited_at = COALESCE(edited_at, ?),"
            " replied_at = COALESCE(replied_at, ?),"
            " extra_replied_at = COALESCE(extra_replied_at, ?)"
            " WHERE short_id = ? AND sent_at IS NULL AND failed_at IS NULL",
            (float(at), float(at), float(at), float(at), short_id),
        )
        return cursor.rowcount

    def add_pending_unpin(self, message_id: str, *, retry_at: float = 0.0) -> None:
        """Ghi tin cần bỏ ghim lại để nhịp sau thử tiếp; lỗi mạng không làm mất.

        ``retry_at`` là mốc sớm nhất được gọi Telegram lại; mặc định 0 để tin cũ
        trong DB (chưa có cột này) vẫn được thử ngay ở nhịp kế tiếp.
        """
        if not isinstance(message_id, str) or not message_id.strip():
            raise ValueError("message_id phải là chuỗi không rỗng")
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO approval_unpins"
                " (message_id, attempts, next_attempt_at) VALUES (?, 0, ?)",
                (message_id.strip(), float(retry_at)),
            )

    def pending_unpins(self) -> tuple[str, ...]:
        """Các tin chưa bỏ ghim được, theo thứ tự đã ghi."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT message_id FROM approval_unpins ORDER BY rowid"
            ).fetchall()
        return tuple(str(row["message_id"]) for row in rows)

    def due_pending_unpins(self, now: float) -> tuple[tuple[str, int], ...]:
        """Tin chờ bỏ ghim đã tới hạn, kèm số lần đã thử lại."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT message_id, attempts FROM approval_unpins"
                " WHERE next_attempt_at <= ? ORDER BY rowid",
                (float(now),),
            ).fetchall()
        return tuple(
            (str(row["message_id"]), int(row["attempts"])) for row in rows
        )

    def record_unpin_failure(
        self, message_id: str, *, attempts: int, next_attempt_at: float
    ) -> None:
        """Ghi số lần thử và mốc thử lại để backoff sống qua lần khởi động lại."""
        if not isinstance(message_id, str) or not message_id.strip():
            raise ValueError("message_id phải là chuỗi không rỗng")
        with self._lock:
            self._conn.execute(
                "UPDATE approval_unpins SET attempts = ?, next_attempt_at = ?"
                " WHERE message_id = ?",
                (int(attempts), float(next_attempt_at), message_id.strip()),
            )

    def remove_pending_unpin(self, message_id: str) -> None:
        """Bỏ tin khỏi danh sách chờ sau khi bỏ ghim thành công."""
        if not isinstance(message_id, str) or not message_id.strip():
            return
        with self._lock:
            self._conn.execute(
                "DELETE FROM approval_unpins WHERE message_id = ?",
                (message_id.strip(),),
            )

    def decide(
        self, short_id: str, state: str, decided_by: int, decided_at: float
    ) -> ApprovalRequest | None:
        """Ghi quyết định của người duyệt; chỉ đổi yêu cầu còn ``pending``.

        Trả yêu cầu sau khi xử lý (kể cả khi nó đã ở trạng thái khác do một quyết
        định/hết hiệu lực đến trước), hoặc ``None`` nếu không có mã này. Nhờ điều
        kiện ``state = 'pending'``, ✅ đua với ``expire`` của Dispatcher không thể
        biến ``expired`` thành ``approved``.
        """
        if state not in ("approved", "rejected"):
            raise ValueError("state phải là approved hoặc rejected")
        with self._lock:
            self._conn.execute(
                "UPDATE approval_requests SET state = ?, decided_at = ?, decided_by = ?"
                " WHERE short_id = ? AND state = 'pending'",
                (state, float(decided_at), int(decided_by), short_id),
            )
            try:
                return self._get(short_id)
            except KeyError:
                return None

    def decide_auto(
        self,
        short_id: str,
        delegation_id: int,
        decided_by: int,
        decided_at: float,
        *,
        claims: Iterable[tuple[str, str]] | None = None,
        notify_accounts: Iterable[str] | None = None,
    ) -> tuple[ApprovalRequest | None, bool]:
        """Ghi ✅ tự duyệt **chỉ khi** ủy quyền vẫn còn hiệu lực tại lúc ghi.

        Điều kiện ủy quyền nằm trong cùng câu UPDATE, nên một tin thu hồi đến sau
        bước kiểm nhưng trước bước ghi sẽ thắng: yêu cầu vẫn ``pending`` và job đã
        xếp (nếu có) bị ``_apply_approval`` hủy. Cùng giao dịch ghi một dòng sổ
        ``approval_auto_decisions`` chỉ thêm, để hạn mức ngày không reset khi thu hồi,
        và ghi trước quyền sở hữu ``(content, account, hash)`` của các job sắp xếp:
        tiến trình chết trước khi gọi hàng đợi vẫn khôi phục được ở lần khởi động sau.
        Trả ``(yêu cầu, đã_ghi)``; ``đã_ghi`` là ``False`` khi một quyết định khác
        (ví dụ Giám đốc bấm nút) đến trước.
        """
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cursor = self._conn.execute(
                    "UPDATE approval_requests SET state = 'approved', decided_at = ?,"
                    " decided_by = ?, delegation_id = ?"
                    " WHERE short_id = ? AND state = 'pending' AND EXISTS ("
                    " SELECT 1 FROM approval_delegations"
                    " WHERE id = ? AND revoked_at IS NULL"
                    " AND activated_at IS NOT NULL AND expires_at > ?)",
                    (
                        float(decided_at),
                        int(decided_by),
                        int(delegation_id),
                        short_id,
                        int(delegation_id),
                        float(decided_at),
                    ),
                )
                applied = cursor.rowcount == 1
                if applied:
                    # Chỉ thêm: một yêu cầu đã từng được tự duyệt không ghi đè
                    # lịch sử, nên quét/thu hồi không thể làm hạn mức ngày tăng lại.
                    self._conn.execute(
                        "INSERT INTO approval_auto_decisions"
                        " (short_id, kind, delegation_id, decided_at, decided_by)"
                        " SELECT short_id, kind, delegation_id, decided_at,"
                        " decided_by FROM approval_requests WHERE short_id = ?",
                        (short_id,),
                    )
                    for account, approved_hash in claims or ():
                        if (
                            not isinstance(account, str)
                            or not account.strip()
                            or not isinstance(approved_hash, str)
                            or not approved_hash.strip()
                        ):
                            raise ValueError("claim job không hợp lệ")
                        self._conn.execute(
                            "INSERT INTO approval_job_claims"
                            " (short_id, content_id, account, approved_hash,"
                            " created_at)"
                            " SELECT short_id, content_id, ?, ?, ?"
                            " FROM approval_requests WHERE short_id = ?"
                            " ON CONFLICT(short_id, account) DO UPDATE SET"
                            " approved_hash = excluded.approved_hash,"
                            " created_at = excluded.created_at",
                            (
                                account,
                                approved_hash,
                                float(decided_at),
                                short_id,
                            ),
                        )
                    # Thông báo nằm cùng giao dịch với quyết định: tiến trình chết
                    # trước khi gọi Telegram vẫn gửi lại được ở nhịp/khởi động sau.
                    accounts_json = (
                        json.dumps(list(notify_accounts), ensure_ascii=False)
                        if notify_accounts is not None
                        else None
                    )
                    self._conn.execute(
                        "INSERT OR IGNORE INTO approval_notifications"
                        " (short_id, kind, accounts, detail, created_at)"
                        " VALUES (?, ?, ?, NULL, ?)",
                        (
                            short_id,
                            NOTICE_AUTO_APPROVED,
                            accounts_json,
                            float(decided_at),
                        ),
                    )
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")
            try:
                return self._get(short_id), applied
            except KeyError:
                return None, False

    def expire(
        self, short_id: str, *, reason: str | None = None
    ) -> ApprovalRequest | None:
        """Chuyển yêu cầu ``pending`` sang ``expired``; trạng thái khác giữ nguyên.

        ``reason`` là mã máy đọc của lý do thay yêu cầu (ví dụ ``director_resend``);
        Dispatcher dùng để chọn đúng câu bình luận trên thẻ. Trả yêu cầu sau khi xử
        lý, hoặc ``None`` nếu không có mã này.
        """
        if reason is not None and (
            not isinstance(reason, str) or not reason.strip()
        ):
            raise ValueError("reason phải là chuỗi không rỗng hoặc None")
        with self._lock:
            self._conn.execute(
                "UPDATE approval_requests SET state = 'expired', expire_reason = ?"
                " WHERE short_id = ? AND state = 'pending'",
                (reason, short_id),
            )
            try:
                return self._get(short_id)
            except KeyError:
                return None

    def withdraw_auto_approval(
        self,
        short_id: str,
        *,
        reason: str,
        cancelled: int = 0,
        at: float | None = None,
        notify: bool = True,
    ) -> ApprovalRequest | None:
        """Rút một lần tự duyệt đã ghi, chỉ khi yêu cầu đang ``approved``.

        Khác ``expire`` (chỉ đổi ``pending``): dùng khi thu hồi/hết hạn ủy quyền và
        Dispatcher vẫn đang chờ duyệt, để nó quay về gửi yêu cầu mới có nút. Cùng
        giao dịch ghi thông báo chờ gửi (số job đã hủy) để tiến trình chết trước khi
        gọi Telegram vẫn báo lại được ở nhịp sau.
        """
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("reason phải là chuỗi không rỗng")
        if isinstance(cancelled, bool) or not isinstance(cancelled, int):
            raise TypeError("cancelled phải là số nguyên")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cursor = self._conn.execute(
                    "UPDATE approval_requests SET state = 'expired',"
                    " expire_reason = ?, status_text = NULL"
                    " WHERE short_id = ? AND state = 'approved'"
                    " AND delegation_id IS NOT NULL",
                    (reason.strip(), short_id),
                )
                if cursor.rowcount == 1:
                    # Yêu cầu không còn ``approved``: quyền sở hữu job chưa ghi
                    # không bao giờ được dùng để xếp hàng lại nữa.
                    self._conn.execute(
                        "DELETE FROM approval_job_claims WHERE short_id = ?",
                        (short_id,),
                    )
                if cursor.rowcount == 1 and notify:
                    self._conn.execute(
                        "INSERT OR IGNORE INTO approval_notifications"
                        " (short_id, kind, accounts, detail, created_at)"
                        " VALUES (?, ?, NULL, ?, ?)",
                        (
                            short_id,
                            NOTICE_WITHDRAWN,
                            str(int(cancelled)),
                            float(at) if at is not None else 0.0,
                        ),
                    )
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")
            try:
                return self._get(short_id)
            except KeyError:
                return None

    def reopen_manual_approval(self, short_id: str) -> bool:
        """Trả quyết định của Giám đốc về ``pending`` khi xếp hàng lỗi.

        Chỉ đụng yêu cầu ``approved`` không do ủy quyền; nhờ vậy lỗi hàng đợi
        không để lại một quyết định đã duyệt nhưng không có job nào.
        """
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE approval_requests SET state = 'pending',"
                " decided_at = NULL, decided_by = NULL, status_text = NULL"
                " WHERE short_id = ? AND state = 'approved'"
                " AND delegation_id IS NULL",
                (short_id,),
            )
            return cursor.rowcount == 1

    def reopen_auto_approval(self, short_id: str) -> ApprovalRequest | None:
        """Trả một lần tự duyệt về ``pending`` khi xếp hàng lỗi trước khi kịp ghi job.

        Chỉ đổi yêu cầu ``approved`` bởi ủy quyền, không đụng quyết định của Giám đốc.
        Quyền sở hữu đã ghi cùng quyết định bị xóa trong cùng giao dịch, để bước quét
        sau không tưởng nhầm là còn job của yêu cầu đã quay về chờ.
        """
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cursor = self._conn.execute(
                    "UPDATE approval_requests SET state = 'pending',"
                    " decided_at = NULL, decided_by = NULL, delegation_id = NULL,"
                    " status_text = NULL"
                    " WHERE short_id = ? AND state = 'approved'"
                    " AND delegation_id IS NOT NULL",
                    (short_id,),
                )
                if cursor.rowcount == 1:
                    self._conn.execute(
                        "DELETE FROM approval_job_claims WHERE short_id = ?",
                        (short_id,),
                    )
                    self._conn.execute(
                        "DELETE FROM approval_notifications WHERE short_id = ?",
                        (short_id,),
                    )
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")
            try:
                return self._get(short_id)
            except KeyError:
                return None

    def reject_auto_approval(
        self, short_id: str, decided_by: int, decided_at: float
    ) -> ApprovalRequest | None:
        """Giám đốc bấm ❌ lên thẻ đã tự duyệt: hạ quyết định thành từ chối.

        Chỉ đổi yêu cầu ``approved`` do ủy quyền; nơi gọi phải hủy job chưa gửi
        trước. Cùng giao dịch xóa quyền sở hữu tạm và đánh dấu các thông báo còn
        chờ là đã xử lý, để chúng không sửa lại thẻ sau khi dịch vụ chạy lại.
        """
        if not isinstance(short_id, str) or not short_id:
            return None
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cursor = self._conn.execute(
                    "UPDATE approval_requests SET state = 'rejected',"
                    " decided_at = ?, decided_by = ?, expire_reason = NULL,"
                    " status_text = NULL"
                    " WHERE short_id = ? AND state = 'approved'"
                    " AND delegation_id IS NOT NULL",
                    (float(decided_at), int(decided_by), short_id),
                )
                if cursor.rowcount == 1:
                    self._conn.execute(
                        "DELETE FROM approval_job_claims WHERE short_id = ?",
                        (short_id,),
                    )
                    self._settle_notifications_locked(short_id, decided_at)
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")
            try:
                return self._get(short_id)
            except KeyError:
                return None

    def record_job(
        self,
        *,
        short_id: str,
        content_id: str,
        account: str,
        approved_hash: str,
        run_at: float,
        created_at: float,
        publish_at: float | None = None,
    ) -> None:
        """Ghi job do ``short_id`` xếp hàng; bấm ✅ lại thì cập nhật danh tính mới.

        ``approved_hash`` + ``run_at`` là danh tính của lần xếp hàng, dùng khi ❌ để chỉ
        hủy đúng job mà yêu cầu này đã tạo.
        """
        if not isinstance(short_id, str) or not _SHORT_ID_RE.fullmatch(short_id):
            raise ValueError("short_id không hợp lệ")
        for name, value in (
            ("content_id", content_id),
            ("account", account),
            ("approved_hash", approved_hash),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} phải là chuỗi không rỗng")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    "INSERT INTO approval_jobs"
                    " (short_id, content_id, account, approved_hash, run_at,"
                    " publish_at, created_at, notified_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, NULL)"
                    " ON CONFLICT(short_id, account) DO UPDATE SET"
                    " content_id = excluded.content_id,"
                    " approved_hash = excluded.approved_hash,"
                    " run_at = excluded.run_at, publish_at = excluded.publish_at,"
                    " created_at = excluded.created_at, notified_at = NULL",
                    (
                        short_id,
                        content_id,
                        account,
                        approved_hash,
                        float(run_at),
                        None if publish_at is None else float(publish_at),
                        float(created_at),
                    ),
                )
                # Đã ghi danh tính thật của job thì quyền sở hữu tạm không cần nữa.
                self._conn.execute(
                    "DELETE FROM approval_job_claims"
                    " WHERE short_id = ? AND account = ?",
                    (short_id, account),
                )
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def job_claims_for(self, short_id: str) -> tuple[JobClaim, ...]:
        """Quyền sở hữu job đã ghi cùng quyết định nhưng chưa ghi job thật."""
        if not isinstance(short_id, str) or not short_id:
            return ()
        with self._lock:
            rows = self._conn.execute(
                "SELECT short_id, content_id, account, approved_hash, created_at"
                " FROM approval_job_claims WHERE short_id = ? ORDER BY account",
                (short_id,),
            ).fetchall()
        return tuple(self._claim_from_row(row) for row in rows)

    def pending_job_claims(self) -> tuple[JobClaim, ...]:
        """Mọi quyền sở hữu job chưa được ghi thật; dùng khi khởi động lại."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT short_id, content_id, account, approved_hash, created_at"
                " FROM approval_job_claims ORDER BY created_at, short_id, account"
            ).fetchall()
        return tuple(self._claim_from_row(row) for row in rows)

    def release_job_claim(self, short_id: str, account: str) -> None:
        """Bỏ một quyền sở hữu tạm khi job đã do yêu cầu khác sở hữu."""
        if not isinstance(short_id, str) or not short_id:
            return
        if not isinstance(account, str) or not account:
            return
        with self._lock:
            self._conn.execute(
                "DELETE FROM approval_job_claims"
                " WHERE short_id = ? AND account = ?",
                (short_id, account),
            )

    def release_job_claims(self, short_id: str) -> None:
        """Bỏ mọi quyền sở hữu tạm của một yêu cầu."""
        if not isinstance(short_id, str) or not short_id:
            return
        with self._lock:
            self._conn.execute(
                "DELETE FROM approval_job_claims WHERE short_id = ?",
                (short_id,),
            )

    @staticmethod
    def _claim_from_row(row: sqlite3.Row) -> JobClaim:
        return JobClaim(
            short_id=str(row["short_id"]),
            content_id=str(row["content_id"]),
            account=str(row["account"]),
            approved_hash=str(row["approved_hash"]),
            created_at=float(row["created_at"]),
        )

    def job_ownership_is_other_valid(
        self,
        short_id: str,
        content_id: str,
        account: str,
        approved_hash: str,
        run_at: float,
        now: float,
    ) -> bool:
        """Job đang có thuộc một yêu cầu khác còn hiệu lực (không phải yêu cầu này).

        Dùng khi quét thu hồi: chỉ bỏ qua một job lạ khi chứng minh được nó thuộc
        yêu cầu khác đã duyệt và ủy quyền của yêu cầu đó vẫn còn hiệu lực tại ``now``.
        Không chứng minh được thì nơi gọi phải hủy job thay vì để nó đăng.
        """
        if not isinstance(content_id, str) or not content_id:
            return False
        if not isinstance(account, str) or not account:
            return False
        active_delegation = (
            " EXISTS (SELECT 1 FROM approval_delegations d"
            " WHERE d.id = r.delegation_id AND d.revoked_at IS NULL"
            " AND d.activated_at IS NOT NULL AND d.expires_at > ?)"
        )
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM approval_jobs j"
                " JOIN approval_requests r ON r.short_id = j.short_id"
                " WHERE j.content_id = ? AND j.account = ? AND j.short_id != ?"
                " AND j.approved_hash = ? AND j.run_at = ?"
                " AND r.state = 'approved' AND (r.delegation_id IS NULL OR"
                + active_delegation
                + ")"
                " UNION ALL SELECT 1 FROM approval_job_claims c"
                " JOIN approval_requests r ON r.short_id = c.short_id"
                " WHERE c.content_id = ? AND c.account = ? AND c.short_id != ?"
                " AND c.approved_hash = ? AND r.state = 'approved'"
                " AND (r.delegation_id IS NULL OR"
                + active_delegation
                + ") AND ? >= c.created_at",
                (
                    content_id,
                    account,
                    short_id,
                    approved_hash,
                    float(run_at),
                    float(now),
                    content_id,
                    account,
                    short_id,
                    approved_hash,
                    float(now),
                    float(run_at),
                ),
            ).fetchone()
        return row is not None

    def jobs_for(self, short_id: str) -> tuple[RequestJob, ...]:
        """Các job do yêu cầu này xếp hàng, theo thứ tự tài khoản; rỗng nếu không có."""
        if not isinstance(short_id, str) or not short_id:
            return ()
        with self._lock:
            rows = self._conn.execute(
                "SELECT content_id, account, approved_hash, run_at, notified_at"
                " FROM approval_jobs WHERE short_id = ? ORDER BY account",
                (short_id,),
            ).fetchall()
        return tuple(
            RequestJob(
                content_id=row["content_id"],
                account=row["account"],
                approved_hash=row["approved_hash"],
                run_at=float(row["run_at"]),
                notified_at=row["notified_at"],
            )
            for row in rows
        )

    def unnotified_delegated_jobs(self) -> tuple[PublishNotice, ...]:
        """Job của yêu cầu tự duyệt chưa báo link; đọc một lần mỗi nhịp."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT j.short_id, j.content_id, j.account, j.approved_hash,"
                " j.run_at FROM approval_jobs j"
                " JOIN approval_requests r ON r.short_id = j.short_id"
                " WHERE j.notified_at IS NULL AND r.delegation_id IS NOT NULL"
                " ORDER BY j.created_at, j.short_id, j.account"
            ).fetchall()
        return tuple(
            PublishNotice(
                short_id=row["short_id"],
                content_id=row["content_id"],
                account=row["account"],
                approved_hash=row["approved_hash"],
                run_at=float(row["run_at"]),
            )
            for row in rows
        )

    def mark_job_notified(self, short_id: str, account: str, at: float) -> None:
        """Ghi đã báo link một job để nhịp sau không gửi lặp."""
        if not isinstance(short_id, str) or not short_id:
            raise ValueError("short_id phải là chuỗi không rỗng")
        if not isinstance(account, str) or not account:
            raise ValueError("account phải là chuỗi không rỗng")
        with self._lock:
            self._conn.execute(
                "UPDATE approval_jobs SET notified_at = ?"
                " WHERE short_id = ? AND account = ?",
                (float(at), short_id, account),
            )

    def pending_notifications(self) -> tuple[PendingNotification, ...]:
        """Thông báo ủy quyền chưa gửi xong, theo thứ tự đã ghi.

        Dòng lỗi hẳn (``failed_at``) bị loại để không bao giờ thử lại.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM approval_notifications"
                " WHERE sent_at IS NULL AND failed_at IS NULL ORDER BY id"
            ).fetchall()
        return tuple(self._notification_from_row(row) for row in rows)

    def record_notification_retry(
        self, notification_id: int, attempts: int, next_attempt_at: float
    ) -> None:
        """Ghi số lần lỗi tạm thời và mốc được gọi Telegram lại."""
        with self._lock:
            self._conn.execute(
                "UPDATE approval_notifications SET attempts = ?,"
                " next_attempt_at = ? WHERE id = ?",
                (int(attempts), float(next_attempt_at), int(notification_id)),
            )

    def fail_notification(
        self, notification_id: int, at: float, error: str
    ) -> None:
        """Đánh dấu lỗi hẳn: dòng rời hàng chờ vĩnh viễn, lỗi lưu để chẩn đoán."""
        with self._lock:
            self._conn.execute(
                "UPDATE approval_notifications SET failed_at = ?,"
                " last_error = ?, sent_at = NULL WHERE id = ?",
                (float(at), str(error)[:200], int(notification_id)),
            )

    def queue_publish_notice(
        self,
        short_id: str,
        lines: Iterable[str],
        accounts: Iterable[str],
        at: float,
    ) -> None:
        """Ghi bền thông báo link theo nhóm tài khoản; gọi lặp không nhân đôi.

        ``kind`` suy ra từ đúng tập tài khoản, nên mỗi nhịp quét lại cùng một nhóm
        chỉ chạm dòng cũ (kể cả khi đang chờ thử lại), còn nhóm mới có dòng riêng.
        """
        account_list = tuple(sorted({a for a in accounts if isinstance(a, str) and a}))
        line_list = [str(line) for line in lines if isinstance(line, str) and line]
        if not account_list or not line_list:
            return
        digest = hashlib.sha256(
            ",".join(account_list).encode("utf-8")
        ).hexdigest()[:16]
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO approval_notifications"
                " (short_id, kind, accounts, detail, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    short_id,
                    f"{NOTICE_PUBLISHED}:{digest}",
                    json.dumps(account_list, ensure_ascii=False),
                    json.dumps(line_list, ensure_ascii=False),
                    float(at),
                ),
            )

    def complete_publish_notification(
        self,
        notification_id: int,
        short_id: str,
        accounts: Iterable[str],
        at: float,
    ) -> None:
        """Đánh dấu xong thông báo link và các job nó báo, trong một giao dịch."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    "UPDATE approval_notifications SET sent_at = ?, edited_at ="
                    " COALESCE(edited_at, ?), replied_at = COALESCE(replied_at, ?),"
                    " extra_replied_at = COALESCE(extra_replied_at, ?)"
                    " WHERE id = ?",
                    (
                        float(at),
                        float(at),
                        float(at),
                        float(at),
                        int(notification_id),
                    ),
                )
                for account in accounts:
                    if not isinstance(account, str) or not account:
                        continue
                    self._conn.execute(
                        "UPDATE approval_jobs SET notified_at = ?"
                        " WHERE short_id = ? AND account = ?"
                        " AND notified_at IS NULL",
                        (float(at), short_id, account),
                    )
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def mark_notification_part(
        self, notification_id: int, part: str, at: float
    ) -> None:
        """Ghi một phần thông báo đã gửi (sửa thẻ, dòng trả lời, dòng phụ)."""
        if part not in _NOTIFICATION_PARTS:
            raise ValueError(f"part phải là {sorted(_NOTIFICATION_PARTS)}")
        column = {
            "edited": "edited_at",
            "replied": "replied_at",
            "extra": "extra_replied_at",
        }[part]
        with self._lock:
            self._conn.execute(
                f"UPDATE approval_notifications SET {column} = ? WHERE id = ?",
                (float(at), int(notification_id)),
            )

    def mark_notification_sent(self, notification_id: int, at: float) -> None:
        """Đánh dấu thông báo đã gửi đủ; nhịp sau không đọc lại dòng này."""
        with self._lock:
            self._conn.execute(
                "UPDATE approval_notifications SET sent_at = ?, edited_at ="
                " COALESCE(edited_at, ?), replied_at = COALESCE(replied_at, ?),"
                " extra_replied_at = COALESCE(extra_replied_at, ?)"
                " WHERE id = ?",
                (
                    float(at),
                    float(at),
                    float(at),
                    float(at),
                    int(notification_id),
                ),
            )

    @staticmethod
    def _notification_from_row(row: sqlite3.Row) -> PendingNotification:
        accounts: tuple[str, ...] | None = None
        raw = row["accounts"]
        if isinstance(raw, str) and raw:
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = None
            if isinstance(parsed, list) and all(
                isinstance(item, str) for item in parsed
            ):
                accounts = tuple(parsed)
        return PendingNotification(
            id=int(row["id"]),
            short_id=str(row["short_id"]),
            kind=str(row["kind"]),
            accounts=accounts,
            detail=row["detail"],
            created_at=float(row["created_at"]),
            edited_at=row["edited_at"],
            replied_at=row["replied_at"],
            extra_replied_at=row["extra_replied_at"],
            sent_at=row["sent_at"],
            attempts=int(row["attempts"] or 0),
            next_attempt_at=float(row["next_attempt_at"] or 0.0),
            failed_at=row["failed_at"],
        )

    def offset(self) -> int | None:
        """Offset ``getUpdates`` đã lưu; ``None`` nếu chưa xử lý update nào."""
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM approval_meta WHERE key = ?", (_OFFSET_KEY,)
            ).fetchone()
        if row is None:
            return None
        try:
            return int(row["value"])
        except (TypeError, ValueError):
            return None

    def set_offset(self, update_id: int) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO approval_meta (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (_OFFSET_KEY, str(int(update_id))),
            )

    def delegation_message_seen(self, chat_id: str, message_id: int) -> bool:
        """Tin ủy quyền đã xử lý trước đó hay chưa; dùng cho thu hồi."""
        if not isinstance(chat_id, str) or not chat_id:
            raise ValueError("chat_id phải là chuỗi không rỗng")
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM approval_delegation_messages"
                " WHERE chat_id = ? AND message_id = ?",
                (chat_id, int(message_id)),
            ).fetchone()
        return row is not None

    def mark_delegation_message_seen(
        self, chat_id: str, message_id: int, seen_at: float
    ) -> bool:
        """Ghi nhận tin nhắn ủy quyền đã xử lý; ``False`` nếu đã thấy trước đó.

        Khóa ``(chat_id, message_id)`` sống qua khởi động lại, nên Telegram phát lại
        update cũ hoặc offset bị tua lại không thể áp lại một lần cấp quyền cũ.
        """
        if not isinstance(chat_id, str) or not chat_id:
            raise ValueError("chat_id phải là chuỗi không rỗng")
        with self._lock:
            cursor = self._conn.execute(
                "INSERT OR IGNORE INTO approval_delegation_messages"
                " (chat_id, message_id, seen_at) VALUES (?, ?, ?)",
                (chat_id, int(message_id), float(seen_at)),
            )
            return cursor.rowcount == 1

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True

    def _get(self, short_id: str) -> ApprovalRequest:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM approval_requests WHERE short_id = ?", (short_id,)
            ).fetchone()
        if row is None:
            raise KeyError(short_id)
        return self._request_from_row(row)

    @staticmethod
    def _request_from_row(row: sqlite3.Row) -> ApprovalRequest:
        return ApprovalRequest(
            short_id=row["short_id"],
            kind=row["kind"],
            content_id=row["content_id"],
            state=row["state"],
            message_id=row["message_id"],
            created_at=float(row["created_at"]),
            package_hash=row["package_hash"],
            targets=_targets_from_db(row["targets"]),
            video_message_id=row["video_message_id"],
            decided_at=(
                float(row["decided_at"]) if row["decided_at"] is not None else None
            ),
            decided_by=(
                int(row["decided_by"]) if row["decided_by"] is not None else None
            ),
            message_text=row["message_text"],
            status_text=row["status_text"],
            expire_reason=row["expire_reason"],
            delegation_id=row["delegation_id"],
            settled_at=(
                float(row["settled_at"]) if row["settled_at"] is not None else None
            ),
            cancel_button_until=(
                float(row["cancel_button_until"])
                if row["cancel_button_until"] is not None
                else None
            ),
        )

    @staticmethod
    def _delegation_from_row(row: sqlite3.Row) -> Delegation:
        return Delegation(
            id=int(row["id"]),
            granted_at=float(row["granted_at"]),
            expires_at=float(row["expires_at"]),
            max_videos_per_day=int(row["max_videos_per_day"]),
            granted_by=int(row["granted_by"]),
            source_message_id=row["source_message_id"],
            activated_at=(
                float(row["activated_at"])
                if row["activated_at"] is not None
                else None
            ),
            revoked_at=(
                float(row["revoked_at"]) if row["revoked_at"] is not None else None
            ),
            revoke_reason=row["revoke_reason"],
        )


def _resend_key(content_id: object) -> str | None:
    if not isinstance(content_id, str) or not content_id.strip():
        return None
    return "resend_at:" + content_id.strip()


class ApprovalService:
    """Gửi yêu cầu duyệt và xử lý callback của người trong danh sách duyệt.

    ``queues`` ánh xạ tên tài khoản đích sang ``OpsQueue`` của nền tảng tương ứng; ✅ chỉ
    gọi ``approve`` (không gọi publisher). ``transport`` thay được bằng hàm giả trong
    test; mọi lỗi Bot API đều được ``telegram_channel`` che token trước khi tới log.
    """

    def __init__(
        self,
        settings: ApprovalSettings,
        store: ApprovalStore,
        queues: Mapping[str, OpsQueue],
        *,
        bot_token: str,
        api_base: str = DEFAULT_API_BASE,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        transport: Transport | None = None,
        packages_root: str | None = None,
        clock: Callable[[], float] = time.time,
        timezone: str | None = None,
        resend_dir: str | None = None,
        resend_min_interval_seconds: float = RESEND_MIN_INTERVAL_SECONDS,
        job_state_reader: Callable[[str], DispatcherJobView | None] | None = None,
        telegram_username: str | None = None,
        thread_root: Callable[[str], str | None] | None = None,
    ) -> None:
        if not isinstance(settings, ApprovalSettings):
            raise TypeError("settings phải là ApprovalSettings")
        if not isinstance(store, ApprovalStore):
            raise TypeError("store phải là ApprovalStore")
        if not isinstance(queues, Mapping) or not queues:
            raise ValueError("queues phải có ít nhất một hàng đợi theo tài khoản")
        for account, queue in queues.items():
            if not isinstance(account, str) or not account.strip():
                raise ValueError("tên tài khoản trong queues phải là chuỗi không rỗng")
            if not isinstance(queue, OpsQueue):
                raise TypeError(f"hàng đợi của {account!r} phải là OpsQueue")
        if not isinstance(bot_token, str) or not bot_token.strip():
            raise ValueError("bot_token không được rỗng")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds phải > 0")
        if not callable(clock):
            raise TypeError("clock phải là hàm gọi được")
        if resend_dir is not None and (
            not isinstance(resend_dir, str) or not resend_dir.strip()
        ):
            raise ValueError("resend_dir phải là chuỗi không rỗng hoặc None")
        if resend_min_interval_seconds <= 0:
            raise ValueError("resend_min_interval_seconds phải > 0")
        if job_state_reader is not None and not callable(job_state_reader):
            raise TypeError("job_state_reader phải là hàm gọi được hoặc None")
        if telegram_username is not None and not isinstance(
            telegram_username, str
        ):
            raise TypeError("telegram_username phải là chuỗi hoặc None")
        if thread_root is not None and not callable(thread_root):
            raise TypeError("thread_root phải là hàm gọi được hoặc None")

        self._settings = settings
        self._store = store
        self._queues = dict(queues)
        self._schedule = settings.publish_schedule
        if self._schedule is not None:
            # Hàng đợi cần lịch để dời một job lỡ khung sang khung kế tiếp thay vì đăng ngay.
            for queue in {id(queue): queue for queue in self._queues.values()}.values():
                queue.set_publish_schedule(self._schedule)
        self._token = bot_token
        self._api_base = api_base.rstrip("/")
        self._timeout = float(timeout_seconds)
        self._transport = transport or _urllib_transport
        self._root = packages_root
        self._clock = clock
        self._timezone = _process_timezone(timezone)
        self._resend_dir = resend_dir.strip() if resend_dir is not None else None
        self._resend_min_interval = float(resend_min_interval_seconds)
        self._job_state_reader = job_state_reader
        self._telegram_username = _parse_telegram_username(telegram_username)
        # T055: đọc id tin gốc của video trong topic phòng ban (chỉ khi một topic).
        self._thread_root = thread_root
        # Id của chính bot (getMe, cache); dùng để nhận ủy quyền khi trả lời lời nhân viên.
        self._bot_id: int | None = None
        self._bot_id_retry_at: float = 0.0
        self._notify_lock = threading.Lock()
        # Dùng chung cho thread callback và thread Dispatcher: kiểm hạn mức, ghi quyết
        # định tự duyệt và xếp hàng là một khối, nên hai nhịp không thể vượt trần.
        self._delegation_lock = threading.RLock()
        # Chỉ log một lần mỗi yêu cầu kịch bản khi chưa xác định được Dispatcher
        # đã dùng nó hay chưa, tránh một dòng log mỗi nhịp.
        self._script_unknown_logged: set[str] = set()
        self._poll_thread: threading.Thread | None = None
        self._poll_stop: threading.Event | None = None
        if not settings.delegation_enabled:
            # Tắt công tắc thì quyền cũ không bao giờ sống lại khi bật lại.
            for delegation in self._store.revoke_disabled_delegations(self._clock()):
                self._record_delegation_event(
                    self._clock(),
                    DELEGATION_REVOKED,
                    delegation.id,
                    actor_id=None,
                    detail=f"{DELEGATION_DISABLED}: APPROVAL_DELEGATION_ENABLED tắt",
                )
        # Bản ghi mồ côi do tiến trình chết giữa lúc tạo yêu cầu và gửi tin; xóa
        # luôn tin video đã biết để không để lại video không có nút duyệt.
        for video_message_id in self._store.delete_orphan_pending(
            self._clock() - ORPHAN_PENDING_SECONDS
        ):
            self._delete_message(video_message_id)
        # Khôi phục quyết định tự duyệt đã commit nhưng tiến trình chết trước khi
        # xếp hàng, rồi quét thu hồi/hết hạn và tắt công tắc.
        try:
            self.reconcile_delegated_jobs(self._clock())
        except Exception:
            logging.getLogger(__name__).warning(
                "Không khôi phục được job tự duyệt lúc khởi động; bỏ qua"
            )
        try:
            self.sweep_withdrawn_delegations(self._clock())
        except Exception:
            # Lỗi SQLite lúc khởi động không được làm Ops chết: nhịp sau quét lại.
            logging.getLogger(__name__).warning(
                "Quét thu hồi ủy quyền lúc khởi động thất bại; thử lại ở nhịp sau"
            )

    def __repr__(self) -> str:
        return (
            f"ApprovalService(chat_id={self._settings.chat_id!r},"
            f" message_thread_id={self._settings.message_thread_id!r})"
        )

    def post_request(
        self,
        content_id: str,
        *,
        kind: str = KIND_PACKAGE,
        summary: str | None = None,
        pinned_hash: str | None = None,
        now: float | None = None,
    ) -> ApprovalRequest:
        """Gửi tin nhắn duyệt kèm nút ✅/❌ vào topic ``#duyệt``.

        Hash gói và danh sách tài khoản đích được chốt **tại lúc gửi yêu cầu** và lưu
        cùng mã ngắn; callback ✅ chỉ xếp hàng khi hash hiện tại và ``targets`` hiện tại
        vẫn khớp, nên nội dung/đích đổi sau khi gửi không thể được duyệt nhầm. Gói tự
        tính hash; kịch bản do nơi gọi truyền ``pinned_hash`` (digest ``script.yaml``),
        thiếu thì từ chối gửi. Với gói, video đã khai trong manifest được đọc qua kiểm
        tra đường dẫn an toàn, đối chiếu digest, rồi tải lên trước tin nút; gói thiếu
        video, video quá 50 MB, symlink, hash đổi trong lúc gửi hoặc upload lỗi đều
        không để lại yêu cầu ``pending`` nào. Không đọc được manifest hoặc không tính
        được hash thì từ chối gửi, không lưu gì. Ghi mã ngắn vào SQLite **trước** khi
        gửi để callback đến ngay sau đó vẫn tra được; gửi lỗi thì xóa yêu cầu và ném
        lại ngoại lệ đã được che token.
        """
        if not isinstance(content_id, str) or not content_id.strip():
            raise ValueError("content_id phải là chuỗi không rỗng")
        if not isinstance(kind, str) or not _KIND_RE.fullmatch(kind):
            raise ValueError("kind không hợp lệ")
        package_hash: str | None = None
        targets: tuple[str, ...] | None = None
        video_bytes: bytes | None = None
        video_relpath: str | None = None
        manifest: dict[str, Any] | None = None
        captions: tuple[tuple[str, str], ...] = ()
        if kind == KIND_PACKAGE:
            content_id = package.validate_content_id(content_id)
            manifest = package.read_manifest(self._root, content_id)
            package_hash = package.current_hash_of(content_id, self._root)
            if package_hash is None:
                raise package.PackageError(
                    f"Không tính được hash hiện tại của gói {content_id};"
                    " chưa gửi yêu cầu duyệt"
                )
            targets = _manifest_targets(manifest)
            if not targets:
                raise package.ManifestError(
                    f"Gói {content_id} không có 'targets'; chưa gửi yêu cầu duyệt"
                )
            if package_requires_video_preview(manifest):
                video_relpath, video_bytes = _package_video(
                    self._root,
                    content_id,
                    manifest,
                    required_targets=tuple(
                        target
                        for target in targets
                        if target_needs_video_preview(target)
                    ),
                )
            captions = _package_captions(self._root, content_id, manifest)
            if summary is None:
                summary = _package_summary(manifest)
        else:
            if len(content_id) > MAX_CONTENT_ID_CHARS:
                raise ValueError("content_id quá dài")
            if kind == KIND_SCRIPT:
                if not isinstance(pinned_hash, str) or not pinned_hash.strip():
                    raise ValueError(
                        "Yêu cầu duyệt kịch bản phải có pinned_hash (digest)"
                        " không rỗng"
                    )
                package_hash = pinned_hash.strip()
        if summary is None:
            summary = f"Duyệt {kind} {content_id}"
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError("summary phải là chuỗi không rỗng")

        footer = FOOTER_SCRIPT if kind == KIND_SCRIPT else FOOTER_PACKAGE
        created_at = self._clock() if now is None else _require_epoch("now", now)
        schedule_note = self._schedule_note(created_at, targets)
        text = _approval_message(
            summary, targets, captions, footer, schedule_note=schedule_note
        )
        short_id = self._create_pending(
            kind, content_id, created_at, package_hash, targets
        )
        # T055: khi cả phòng ban ở một topic, tin duyệt nối vào đúng chuỗi của video
        # (tin gốc người kể chuyện giữ cho content_id) thay vì đứng rời trong topic.
        thread_root = self._thread_root_message_id(content_id)
        video_message_id: str | None = None
        try:
            if (
                kind == KIND_PACKAGE
                and package_hash is not None
                and video_bytes is not None
                and video_relpath is not None
                and manifest is not None
            ):
                self._ensure_package_hash(
                    content_id,
                    package_hash,
                    manifest,
                    video_relpath,
                    video_bytes,
                )
                video_message_id = self._send_video(
                    content_id,
                    video_bytes if video_bytes is not None else b"",
                    package_hash,
                    manifest or {},
                    reply_to=thread_root,
                )
                self._store.set_video_message_id(short_id, video_message_id)
            params: dict[str, object] = {
                "chat_id": self._settings.chat_id,
                "message_thread_id": self._settings.message_thread_id,
                "text": text,
                "disable_web_page_preview": True,
                "reply_markup": {
                    "inline_keyboard": [
                        [
                            {
                                "text": "✅ Duyệt",
                                "callback_data": callback_data(
                                    ACTION_APPROVE, kind, short_id
                                ),
                            },
                            {
                                "text": "❌ Từ chối",
                                "callback_data": callback_data(
                                    ACTION_REJECT, kind, short_id
                                ),
                            },
                        ]
                    ]
                },
            }
            if video_message_id is not None:
                # Nút nằm ngay dưới video để Giám đốc xem rồi bấm, không lạc mất.
                params["reply_parameters"] = {"message_id": int(video_message_id)}
            elif thread_root is not None:
                # Kịch bản (hoặc gói chữ không có video): trả lời tin gốc của video
                # trong chuỗi phòng ban; tin gốc bị xóa thì vẫn gửi, chỉ mất phần nối.
                params["reply_parameters"] = {
                    "message_id": int(thread_root),
                    "allow_sending_without_reply": True,
                }
            data = self._call_with_reply_fallback(
                "sendMessage", params, what="gửi yêu cầu duyệt"
            )
        except BaseException:
            if video_message_id is not None:
                # Tin nút không gửi được: xóa video vừa tải để lần thử lại không
                # để lại video mồ côi và không tải chồng thêm video nữa.
                self._delete_message(video_message_id)
            self._store.delete_request(short_id)
            raise

        result = data.get("result")
        message_id = result.get("message_id") if isinstance(result, dict) else None
        if message_id is None:
            self._store.delete_request(short_id)
            raise PermanentError("Telegram trả về ok nhưng thiếu message_id")
        self._store.set_message_id(short_id, str(message_id), text)
        self._pin_message(str(message_id))
        logging.getLogger(__name__).info(
            "Đã gửi yêu cầu duyệt %s (%s)", content_id, kind
        )
        if self._settings.delegation_enabled:
            # Quyết định tự duyệt ngay sau khi tin đi, với đồng hồ **mới**: upload
            # video có thể chậm hơn thời hạn ủy quyền hoặc qua ngày mới, và hạn
            # mức ngày phải tính theo ngày ra quyết định chứ không phải lúc tạo.
            self.auto_approve_pending(self._clock())
        request = self._store.get_request(short_id)
        assert request is not None
        return request

    def latest_request(
        self, kind: str, content_id: str, *, sent_only: bool = False
    ) -> ApprovalRequest | None:
        """Yêu cầu duyệt mới nhất của ``(loại, nội dung)``; dùng cho Dispatcher T033."""
        return self._store.latest_request(kind, content_id, sent_only=sent_only)

    def package_needs_video(self, content_id: str) -> bool:
        """Gói cần video trước khi duyệt hay chỉ là gói chữ.

        Dispatcher dùng để chỉ tái dùng yêu cầu ``pending`` cũ khi yêu cầu đó đã có
        video, tránh tái dùng yêu cầu chữ cho gói video sau khi nâng cấp.
        """
        content_id = package.validate_content_id(content_id)
        manifest = package.read_manifest(self._root, content_id)
        return package_requires_video_preview(manifest)

    def request_needs_video(self, short_id: str) -> bool:
        """Yêu cầu ``package`` đang chờ cần video nhưng chưa có ``video_message_id``.

        Dispatcher dùng để phát hiện yêu cầu tạo trước bản có video: yêu cầu đó không
        được tái dùng và phải chuyển ``expired`` để gửi yêu cầu mới kèm video.
        """
        if not isinstance(short_id, str) or not short_id.strip():
            return False
        request = self._store.get_request(short_id)
        if request is None:
            return False
        return self._request_requires_video(request)

    def expire_other_package_requests(
        self, content_id: str, keep_short_id: str
    ) -> int:
        """Expire mọi yêu cầu duyệt gói ``pending`` khác của ``content_id``.

        Tin nhắn cũ được sửa thành trạng thái "đã thay bằng yêu cầu mới" để Giám đốc
        thấy ngay vì sao nút cũ không còn tác dụng; lỗi Bot API không chặn việc gửi
        yêu cầu mới.
        """
        if not isinstance(content_id, str) or not content_id.strip():
            return 0
        if not isinstance(keep_short_id, str) or not keep_short_id.strip():
            return 0
        expired = self._store.expire_pending_except_requests(
            KIND_PACKAGE, content_id.strip(), keep_short_id
        )
        now = self._clock()
        for request in expired:
            self._notify_terminal(request, now)
        return len(expired)

    def get_request(self, short_id: str) -> ApprovalRequest | None:
        """Đọc yêu cầu theo mã ngắn mà Dispatcher đã lưu; ``None`` nếu không có."""
        return self._store.get_request(short_id)

    def expire(
        self, short_id: str, *, reason: str | None = None
    ) -> ApprovalRequest | None:
        """Đánh dấu yêu cầu đang chờ là hết hiệu lực; trả ``None`` nếu không có.

        Chỉ yêu cầu vừa chuyển từ ``pending`` sang ``expired`` mới bị sửa tin nhắn,
        nên Dispatcher gọi lại không tạo thêm dòng trạng thái; lỗi sửa tin không làm
        hỏng việc expire. ``reason`` được lưu để Dispatcher chọn đúng câu bình luận
        (ví dụ ``director_resend``).
        """
        before = self._store.get_request(short_id)
        if before is None:
            return None
        expired = self._store.expire(short_id, reason=reason)
        if (
            expired is not None
            and before.state == "pending"
            and expired.state == "expired"
        ):
            self._notify_terminal(expired, self._clock())
        return expired

    def process_resend_requests(
        self, now: float | None = None
    ) -> list[ResendOutcome]:
        """Nhận yêu cầu gửi lại duyệt do ``ops-mcp`` ghi, mỗi nhịp một lần.

        Chỉ yêu cầu đang ``pending`` và job Dispatcher còn đúng bước duyệt mới được
        thay; mỗi nội dung tối đa một lần trong ``resend_min_interval_seconds``
        (2 phút). Không bao giờ gọi ``OpsQueue.approve`` hay Publisher. Mỗi tệp yêu
        cầu đều nhận đúng một tệp trả lời để Hermes không phải đoán. Một tệp lỗi chỉ
        bị bỏ qua, không làm dừng nhịp nhận callback.
        """
        if self._resend_dir is None:
            return []
        now_value = self._clock() if now is None else _require_epoch("now", now)
        logger = logging.getLogger(__name__)
        try:
            cleanup_resend_replies(self._resend_dir)
        except Exception:
            logger.warning(
                "Không dọn được tệp trả lời gửi lại duyệt cũ; bỏ qua"
            )
        try:
            requests = pending_resend_requests(self._resend_dir)
        except Exception:
            logger.warning(
                "Không đọc được thư mục yêu cầu gửi lại duyệt; bỏ qua nhịp này"
            )
            return []
        outcomes: list[ResendOutcome] = []
        for request in requests:
            try:
                outcomes.append(self._handle_resend(request, now_value))
            except Exception:
                # Không log đường dẫn/tên tệp: chỉ nội dung đã kiểm dạng.
                logger.warning(
                    "Bỏ qua yêu cầu gửi lại duyệt content=%s do lỗi",
                    request.content_id,
                )
                self._reply_resend(
                    request,
                    ok=False,
                    error="Ops gặp lỗi khi xử lý yêu cầu gửi lại; thử lại sau.",
                )
        return outcomes

    def _handle_resend(
        self, request: ResendRequest, now: float
    ) -> ResendOutcome:
        logger = logging.getLogger(__name__)
        if resend_request_is_stale(request):
            discard_resend_request(request)
            error = (
                "Yêu cầu gửi lại đã quá cũ; gọi lại tool nếu vẫn cần."
            )
            self._reply_resend(request, ok=False, error=error)
            return ResendOutcome(request.content_id, False, error)
        try:
            content_id = read_resend_request(request)
        except ResendChannelError as exc:
            discard_resend_request(request)
            self._reply_resend(request, ok=False, error=str(exc))
            logger.warning(
                "Yêu cầu gửi lại duyệt không hợp lệ; đã bỏ qua"
            )
            return ResendOutcome(request.content_id, False, str(exc))
        discard_resend_request(request)
        pending = self._store.latest_pending_request(content_id)
        if pending is None:
            error = RESEND_UNKNOWN_CONTENT_TEXT.format(content_id=content_id)
            self._reply_resend(request, ok=False, error=error)
            logger.info(
                "Yêu cầu gửi lại duyệt content=%s outcome=not_pending", content_id
            )
            return ResendOutcome(content_id, False, error)
        allowed, refusal = self._job_allows_resend(pending)
        if not allowed:
            error = refusal or RESEND_JOB_MISMATCH_TEXT.format(
                content_id=content_id
            )
            self._reply_resend(request, ok=False, error=error)
            logger.info(
                "Yêu cầu gửi lại duyệt content=%s outcome=job_mismatch",
                content_id,
            )
            return ResendOutcome(content_id, False, error)
        last = self._store.resend_requested_at(content_id)
        if last is not None and now < last + self._resend_min_interval:
            wait = max(1, math.ceil(last + self._resend_min_interval - now))
            error = (
                f"Vừa gửi lại yêu cầu duyệt cho {content_id};"
                f" chờ thêm {wait} giây rồi thử lại."
            )
            self._reply_resend(request, ok=False, error=error)
            logger.info(
                "Yêu cầu gửi lại duyệt content=%s outcome=rate_limited",
                content_id,
            )
            return ResendOutcome(content_id, False, error)
        expired = self._store.expire(
            pending.short_id, reason=EXPIRE_REASON_DIRECTOR_RESEND
        )
        if expired is None or expired.state != "expired":
            error = (
                f"Yêu cầu duyệt của {content_id} vừa thay đổi; thử lại."
            )
            self._reply_resend(request, ok=False, error=error)
            logger.info(
                "Yêu cầu gửi lại duyệt content=%s outcome=raced", content_id
            )
            return ResendOutcome(content_id, False, error)
        # Ghi trả lời ngay sau khi expire thành công, trước khi ghi hạn mức và mọi
        # lời gọi Telegram: ghi DB/Telegram có thể gãy nhưng không được biến một lần
        # gửi lại đã expire thành lỗi.
        self._reply_resend(request, ok=True)
        try:
            self._store.record_resend_request(content_id, now)
        except sqlite3.Error:
            logger.warning(
                "Không ghi được mốc hạn mức gửi lại duyệt content=%s; bỏ qua",
                content_id,
            )
        self._notify_resend_safely(expired, now)
        logger.info(
            "Yêu cầu gửi lại duyệt content=%s outcome=expired", content_id
        )
        return ResendOutcome(content_id, True)

    def _job_allows_resend(
        self, request: ApprovalRequest
    ) -> tuple[bool, str | None]:
        """Job Dispatcher có còn chờ đúng yêu cầu này ở bước duyệt không.

        Dispatcher chỉ thay yêu cầu đã hết hiệu lực khi job còn ``script_review``/
        ``package_review`` và mã yêu cầu trên job trùng mã này; nếu không, expire sẽ
        làm mất yêu cầu mà không có bản thay thế. Không xác định được thì từ chối.
        """
        reader = self._job_state_reader
        content_id = request.content_id
        if reader is None:
            return False, RESEND_JOB_UNKNOWN_TEXT.format(content_id=content_id)
        try:
            job = reader(content_id)
        except Exception:
            logging.getLogger(__name__).warning(
                "Không đọc được trạng thái job duyệt content=%s", content_id
            )
            return False, RESEND_JOB_UNKNOWN_TEXT.format(content_id=content_id)
        if job is None:
            return False, RESEND_JOB_UNKNOWN_TEXT.format(content_id=content_id)
        if request.kind == KIND_SCRIPT:
            expected_state = JOB_STATE_SCRIPT_REVIEW
            pinned_short_id = job.script_request
        elif request.kind == KIND_PACKAGE:
            expected_state = JOB_STATE_PACKAGE_REVIEW
            pinned_short_id = job.package_request
        else:
            return False, RESEND_JOB_MISMATCH_TEXT.format(content_id=content_id)
        if job.state != expected_state or pinned_short_id != request.short_id:
            return False, RESEND_JOB_MISMATCH_TEXT.format(content_id=content_id)
        return True, None

    def _notify_resend_safely(
        self, request: ApprovalRequest, now: float
    ) -> None:
        """Sửa tin/bỏ ghim sau khi đã trả lời; lỗi bất ngờ chỉ ghi WARNING."""
        try:
            self._notify_terminal(request, now)
        except Exception:
            logging.getLogger(__name__).warning(
                "Không cập nhật được tin nhắn duyệt %s sau khi gửi lại; bỏ qua",
                request.short_id,
            )


    def _reply_resend(
        self, request: ResendRequest, *, ok: bool, error: str | None = None
    ) -> None:
        try:
            write_resend_reply(
                self._resend_dir or "", request, ok=ok, error=error
            )
        except OSError:
            logging.getLogger(__name__).warning(
                "Không ghi được trả lời yêu cầu gửi lại duyệt; bỏ qua"
            )

    def tick(self, now: float | None = None) -> list[CallbackOutcome]:
        """Đọc callback mới và xử lý; trả kết quả từng callback.

        ``getUpdates`` lỗi mạng thì bỏ qua lượt này, offset giữ nguyên để lần sau nhận
        lại. Mỗi lượt đọc tối đa ``MAX_UPDATES_PER_TICK`` update; phần còn lại đến ở
        lượt sau nhờ offset. Mỗi update được xử lý tối đa một lần trong điều kiện bình
        thường, và ``approve`` idempotent nếu phải xử lý lại sau khi tiến trình chết.
        Callback được xử lý **trước** yêu cầu gửi lại: một nút ✅ đã bấm nhưng chưa
        đọc về phải thắng, không bị yêu cầu gửi lại thay mất.
        """
        now_value = self._clock() if now is None else _require_epoch("now", now)
        outcomes: list[CallbackOutcome] = []
        try:
            # Mức-trigger mỗi nhịp: quyết định đã ghi nhưng chưa xếp hàng được vẫn
            # được thử lại, và thu hồi/hết hạn/tắt công tắc phải chặn job đăng.
            self.reconcile_delegated_jobs(now_value)
        except Exception:
            logging.getLogger(__name__).warning(
                "Khôi phục job tự duyệt thất bại; tiếp tục nhận callback"
            )
        try:
            # Mức-trigger mỗi nhịp: thu hồi/hết hạn/tắt công tắc đã ghi ở lần trước
            # nhưng job chưa hủy được (mạng/DB lỗi) vẫn phải bị chặn đăng.
            self.sweep_withdrawn_delegations(now_value)
        except Exception:
            logging.getLogger(__name__).warning(
                "Quét thu hồi ủy quyền thất bại; tiếp tục nhận callback"
            )
        try:
            updates = self._get_updates()
        except (TransientError, PermanentError) as exc:
            # Nêu mã HTTP/description đã che token để chẩn đoán 409 do webhook hoặc
            # một tiến trình khác đang getUpdates; không có chat id/nội dung tin.
            logging.getLogger(__name__).warning(
                "Không đọc được callback duyệt: %s", _safe_reason(exc)
            )
            updates = []

        last_update_id: int | None = None
        for update in updates:
            if not isinstance(update, Mapping):
                continue
            update_id = update.get("update_id")
            if isinstance(update_id, int) and not isinstance(update_id, bool):
                last_update_id = update_id
            callback = update.get("callback_query")
            if isinstance(callback, Mapping):
                outcomes.append(self._handle_callback(callback, now_value))
        failed_revoke_update_id: int | None = None
        if self._settings.delegation_enabled:
            for update in updates:
                if not isinstance(update, Mapping):
                    continue
                message = update.get("message")
                if isinstance(message, Mapping):
                    try:
                        self._handle_owner_message(message, now_value)
                    except Exception:
                        # Một tin lỗi không được chặn callback/hết hạn của nhịp này.
                        logging.getLogger(__name__).warning(
                            "Không xử lý được tin nhắn ủy quyền; bỏ qua tin này"
                        )
                        # Riêng lệnh thu hồi lỗi (ví dụ SQLite bận) phải được nhận
                        # lại thay vì trôi qua offset: dừng batch tại chính update
                        # này để nhịp sau đọc lại và thu hồi, không mất tới hạn.
                        if parse_delegation_intent(
                            message.get("text")
                        ).action == "revoke":
                            update_id = update.get("update_id")
                            if isinstance(update_id, int) and not isinstance(
                                update_id, bool
                            ):
                                failed_revoke_update_id = update_id
                            break
            try:
                self.auto_approve_pending(now_value)
            except Exception:
                logging.getLogger(__name__).warning(
                    "Tự duyệt theo ủy quyền thất bại; tiếp tục nhận callback"
                )
        if failed_revoke_update_id is not None:
            # Offset là update đầu tiên ``getUpdates`` trả lại: giữ nguyên tại
            # update lỗi để lệnh thu hồi được phát lại ở nhịp sau.
            self._store.set_offset(failed_revoke_update_id)
        elif last_update_id is not None:
            self._store.set_offset(last_update_id + 1)

        self._retry_pending_unpins(now_value)
        try:
            # T075: video đã tới giờ đăng thì nút 🛑 không còn tác dụng.
            self._expire_cancel_buttons(now_value)
        except Exception:
            logging.getLogger(__name__).warning(
                "Gỡ nút hủy hẹn giờ thất bại; tiếp tục nhận callback"
            )
        try:
            self.report_published(now_value)
        except Exception:
            logging.getLogger(__name__).warning(
                "Báo link video đã đăng thất bại; tiếp tục nhận callback"
            )
        try:
            self.process_resend_requests(now_value)
        except Exception:
            # Tệp yêu cầu lỗi hoặc DB tạm trục trặc không được làm dừng nhịp sau.
            logging.getLogger(__name__).warning(
                "Xử lý yêu cầu gửi lại duyệt thất bại; tiếp tục nhận callback"
            )
        return outcomes

    def _retry_pending_unpins(self, now: float) -> None:
        """Thử bỏ ghim lại các tin đã có kết quả cuối nhưng lần trước thất bại.

        Chỉ lỗi tạm thời (mạng/5xx/429) mới đáng thử lại; mỗi tin được thử lại theo
        backoff mũ và dừng hẳn sau ``UNPIN_RETRY_MAX_ATTEMPTS`` lần. Lỗi hẳn (thiếu
        quyền, tin đã bị xóa) dừng ngay và bỏ tin khỏi danh sách, nên một tin lỗi
        vĩnh viễn không tốn một lời gọi Telegram mỗi nhịp.
        """
        logger = logging.getLogger(__name__)
        try:
            pending = self._store.due_pending_unpins(now)
        except sqlite3.Error:
            logger.warning(
                "Không đọc được danh sách tin duyệt chờ bỏ ghim; bỏ qua"
            )
            return
        for message_id, attempts in pending:
            if self._unpin_message(message_id, log_failure=False) is _PinOutcome.DONE:
                try:
                    self._store.remove_pending_unpin(message_id)
                except sqlite3.Error:
                    return
                continue
            next_attempts = attempts + 1
            if next_attempts >= UNPIN_RETRY_MAX_ATTEMPTS:
                logger.warning(
                    "Không bỏ ghim được tin nhắn duyệt sau %s lần thử; bỏ qua",
                    next_attempts,
                )
                try:
                    self._store.remove_pending_unpin(message_id)
                except sqlite3.Error:
                    return
                continue
            delay = min(
                UNPIN_RETRY_BASE_SECONDS * 2 ** attempts,
                UNPIN_RETRY_MAX_SECONDS,
            )
            try:
                self._store.record_unpin_failure(
                    message_id,
                    attempts=next_attempts,
                    next_attempt_at=now + delay,
                )
            except sqlite3.Error:
                return

    @property
    def is_polling(self) -> bool:
        """Thread nhận callback còn chạy hay không."""
        return self._poll_thread is not None and self._poll_thread.is_alive()

    def start_polling(self, interval: float = APPROVAL_POLL_INTERVAL_SECONDS) -> None:
        """Nhận callback trong thread riêng để bước dựng/xếp hàng không chặn phản hồi.

        Thread chỉ gọi ``tick``; mọi thao tác SQLite đi qua ``ApprovalStore`` có khóa
        riêng nên Dispatcher và thread này dùng chung store an toàn. Gọi lại khi thread
        đang chạy là no-op.
        """
        if self.is_polling:
            return
        if isinstance(interval, bool) or not isinstance(interval, (int, float)):
            raise TypeError("interval phải là số giây")
        if interval <= 0:
            raise ValueError("interval phải > 0")
        stop = threading.Event()
        thread = threading.Thread(
            target=self._poll_loop,
            args=(stop, float(interval)),
            name="approval-callbacks",
            daemon=True,
        )
        self._poll_stop = stop
        self._poll_thread = thread
        thread.start()

    def stop_polling(self) -> None:
        """Yêu cầu thread dừng và chờ nó thoát (tối đa một timeout Bot API)."""
        thread = self._poll_thread
        stop = self._poll_stop
        if stop is not None:
            stop.set()
        if thread is not None:
            thread.join(timeout=max(self._timeout + 1.0, 1.0))
            if thread.is_alive():
                logging.getLogger(__name__).warning(
                    "Thread nhận callback duyệt chưa dừng hẳn; bỏ qua khi tắt"
                )
        self._poll_thread = None
        self._poll_stop = None

    def close(self) -> None:
        self.stop_polling()
        self._store.close()

    # ------------------------------------------------------------------ nội bộ

    def _poll_loop(self, stop: threading.Event, interval: float) -> None:
        # Chờ một nhịp trước lần đọc đầu để tiến trình vừa dựng xong rồi tắt không
        # phát sinh lời gọi mạng ngoài ý muốn; callback vẫn được nhận sau ≤ interval.
        while not stop.wait(interval):
            try:
                self.tick()
            except Exception:
                # Không ghi chi tiết: lỗi có thể chứa đường dẫn DB nội bộ.
                logging.getLogger(__name__).error(
                    "Lượt duyệt Telegram thất bại; sẽ thử lại"
                )

    def _get_updates(self) -> list[Any]:
        allowed = ["callback_query"]
        if self._settings.delegation_enabled:
            # Tin nhắn nhóm chỉ đến được khi bot tắt privacy mode (hoặc tin nhắc bot).
            allowed.append("message")
        params: dict[str, object] = {
            "timeout": 0,
            "limit": MAX_UPDATES_PER_TICK,
            "allowed_updates": allowed,
        }
        offset = self._store.offset()
        if offset is not None:
            params["offset"] = offset
        data = self._call("getUpdates", params)
        result = data.get("result")
        return result if isinstance(result, list) else []

    # ------------------------------------------------------------ ủy quyền

    def _own_bot_id(self) -> int | None:
        """Id của chính bot Ops lấy từ ``getMe``; cache id và cả lần lỗi.

        Dùng để nhận lệnh ủy quyền khi Giám đốc **trả lời một dòng nhân viên** trong
        topic chung (dòng đó do chính bot Ops gửi). Lỗi được nhớ ``OWN_BOT_ID_RETRY_SECONDS``
        để thread poll không gọi ``getMe`` lại cho từng tin; hết hạn thì thử lại. Trong
        lúc lỗi, mọi lệnh dạng trả lời bị từ chối (fail closed), không cấp quyền.
        """
        if self._bot_id is not None:
            return self._bot_id
        now = float(self._clock())
        if now < self._bot_id_retry_at:
            return None
        try:
            data = self._call("getMe", {})
        except (TransientError, PermanentError):
            self._bot_id_retry_at = now + OWN_BOT_ID_RETRY_SECONDS
            logging.getLogger(__name__).warning(
                "Không đọc được getMe; tạm không nhận ủy quyền bằng trả lời"
                " trong %s giây",
                int(OWN_BOT_ID_RETRY_SECONDS),
            )
            return None
        result = data.get("result")
        raw = result.get("id") if isinstance(result, Mapping) else None
        if isinstance(raw, int) and not isinstance(raw, bool):
            self._bot_id = raw
        return self._bot_id

    def _reply_is_own_bot_message(self, reply: object) -> bool:
        """Tin được trả lời do chính bot Ops gửi, trong đúng chat/topic hiện tại."""
        if not isinstance(reply, Mapping):
            return False
        chat = reply.get("chat")
        if isinstance(chat, Mapping):
            reply_chat = chat.get("id")
            if reply_chat is not None and str(reply_chat) != self._settings.chat_id:
                return False
        reply_thread = reply.get("message_thread_id")
        if isinstance(reply_thread, int) and not isinstance(reply_thread, bool):
            if reply_thread != self._settings.message_thread_id:
                return False
        sender = reply.get("from")
        sender_id = sender.get("id") if isinstance(sender, Mapping) else None
        if not isinstance(sender_id, int) or isinstance(sender_id, bool):
            return False
        own_id = self._own_bot_id()
        return own_id is not None and sender_id == own_id

    def _untrusted_delegation_message(self, message: Mapping[str, Any]) -> bool:
        """Tin chuyển tiếp/qua bot/trả lời nội dung khác chỉ là dữ liệu.

        Telegram gắn tin tạo topic vào ``reply_to_message`` của mọi tin trong topic;
        ``reply_to_message.message_id`` bằng ``message_thread_id`` là gốc topic nên
        không phải trả lời nội dung khác. Trả lời **một dòng do chính bot Ops gửi**
        (lời nhân viên, tin duyệt) trong cùng chat/topic được chấp nhận — đó là cách
        nói tự nhiên trong topic chung. Trả lời tin của người khác/bot khác vẫn bị bỏ.
        """
        for key in _UNTRUSTED_MESSAGE_KEYS:
            if key == "reply_to_message":
                continue
            if message.get(key) is not None:
                return True
        reply = message.get("reply_to_message")
        if reply is None:
            return False
        if _reply_is_topic_root(message, reply):
            return False
        return not self._reply_is_own_bot_message(reply)

    def _handle_owner_message(
        self, message: Mapping[str, Any], now: float
    ) -> None:
        """Đọc tin nhắn tự nhiên trong ``#duyệt``; chỉ tin của chủ mới có hiệu lực.

        Kiểm người gửi bằng code (không phải AI): đúng ``TELEGRAM_OWNER_ID``, đúng
        chat và đúng topic đã cấu hình. Tin của người khác, bot khác, nội dung
        thẻ/tool không đi qua đường này nên không bao giờ cấp quyền. Bộ lọc
        chuyển tiếp/tuổi tin **chỉ** áp cho cấp quyền; trả lời một dòng do chính bot
        Ops gửi trong cùng chat/topic được chấp nhận (lời nhân viên/tin duyệt), còn
        trả lời tin của người khác/bot khác thì không. Lệnh thu hồi của chủ
        trong đúng chat/topic luôn có hiệu lực, và tin đã xử lý được ghi sau khi
        thu hồi commit.
        """
        logger = logging.getLogger(__name__)
        sender = message.get("from")
        from_id = sender.get("id") if isinstance(sender, Mapping) else None
        is_bot = bool(sender.get("is_bot")) if isinstance(sender, Mapping) else False
        chat = message.get("chat")
        chat_id = chat.get("id") if isinstance(chat, Mapping) else None
        thread_id = message.get("message_thread_id")
        text = message.get("text")
        authorized = (
            isinstance(from_id, int)
            and not isinstance(from_id, bool)
            and not is_bot
            and from_id == self._settings.owner_id
            and chat_id is not None
            and str(chat_id) == self._settings.chat_id
            and isinstance(thread_id, int)
            and not isinstance(thread_id, bool)
            and thread_id == self._settings.message_thread_id
        )
        intent = parse_delegation_intent(text)
        if not authorized:
            if intent.action != "ignore":
                logger.warning(
                    "Bỏ qua tin nhắn ủy quyền từ user id %s",
                    from_id if from_id is not None else "không rõ",
                )
            return
        if intent.action == "ignore":
            return
        message_date = message.get("date")
        message_id = message.get("message_id")
        valid_date = (
            isinstance(message_date, int) and not isinstance(message_date, bool)
        )
        valid_id = (
            isinstance(message_id, int) and not isinstance(message_id, bool)
        )
        effective_now = float(message_date) if valid_date else float(now)

        if intent.action == "revoke":
            # Thu hồi phải luôn đến được: chỉ kiểm chủ + đúng chat/topic ở trên,
            # không áp bộ lọc cũ/chuyển tiếp/trả lời (chỉ dành cho cấp quyền).
            # Tin đã xử lý trước đó thì không áp lại để không thu hồi quyền mới.
            if valid_id and self._store.delegation_message_seen(
                str(chat_id), message_id
            ):
                logger.info("Bỏ qua tin thu hồi đã xử lý trước đó")
                return
            with self._delegation_lock:
                revoked = self._store.revoke_delegation(
                    effective_now, reason=DELEGATION_REVOKED, actor_id=from_id
                )
                if revoked is not None:
                    self._record_delegation_event(
                        effective_now,
                        DELEGATION_REVOKED,
                        revoked.id,
                        actor_id=from_id,
                        detail="Giám đốc nhắn thu hồi",
                    )
            # Chỉ đánh dấu đã xử lý **sau** khi thu hồi đã commit: chết giữa hai
            # bước chỉ làm tin được xử lý lại (thu hồi lần nữa là vô hại), không
            # bao giờ làm mất lệnh thu hồi.
            if valid_id:
                self._store.mark_delegation_message_seen(
                    str(chat_id), message_id, float(now)
                )
            if revoked is None:
                self._send_topic_message(
                    "Hiện chưa có ủy quyền tự duyệt nào để thu hồi.",
                    reply_to=message_id if valid_id else None,
                )
                return
            # Quyết định đã ghi xong; hủy job và báo link làm ngoài khóa để không
            # chặn Dispatcher/callback khi Telegram chậm.
            self._withdraw_auto_approved(effective_now, DELEGATION_REVOKED)
            self._send_topic_message(
                "Đã thu hồi ủy quyền tự duyệt. Từ giờ mọi yêu cầu duyệt dùng nút"
                " như cũ.",
                reply_to=message_id if valid_id else None,
            )
            logger.info("Đã thu hồi ủy quyền tự duyệt delegation=%s", revoked.id)
            return

        if self._untrusted_delegation_message(message):
            logger.info(
                "Bỏ qua tin nhắn ủy quyền chuyển tiếp/qua bot/trả lời nội dung khác"
            )
            if valid_id:
                self._reply_ignored_once(
                    str(chat_id),
                    message_id,
                    now,
                    "Tin chuyển tiếp hoặc trả lời tin của người khác không được"
                    " dùng để ủy quyền; anh nhắn tin mới nhé.",
                )
            return
        if not valid_date or not valid_id:
            logger.info("Bỏ qua tin nhắn ủy quyền thiếu ngày hoặc mã tin")
            if valid_id:
                self._reply_ignored_once(
                    str(chat_id),
                    message_id,
                    now,
                    "Em chưa dùng được tin này để ủy quyền; anh nhắn lại nhé.",
                )
            return
        if (
            float(now) - float(message_date)
            > DELEGATION_MESSAGE_MAX_AGE_SECONDS
            or float(message_date) - float(now)
            > DELEGATION_MESSAGE_MAX_AGE_SECONDS
        ):
            logger.info("Bỏ qua tin nhắn ủy quyền quá cũ hoặc sai giờ")
            self._reply_ignored_once(
                str(chat_id),
                message_id,
                now,
                "Tin quá cũ, anh nhắn lại nhé.",
            )
            return
        if not self._store.mark_delegation_message_seen(
            str(chat_id), message_id, float(now)
        ):
            logger.info("Bỏ qua tin nhắn ủy quyền đã xử lý trước đó")
            return
        reply_to = message_id
        if intent.action == "clarify":
            self._send_topic_message(
                "Em chưa rõ ý anh/chị. " + _DELEGATION_GRANT_HINT,
                reply_to=reply_to,
            )
            logger.info("Tin nhắn ủy quyền mơ hồ; đã hỏi lại và không cấp quyền")
            return
        hours, videos = delegation_limits(intent.hours, intent.videos)
        expires_at = effective_now + hours * 3600.0
        superseded_previous = False
        with self._delegation_lock:
            previous = self._store.active_delegation(effective_now)
            superseded_previous = previous is not None
            if previous is not None:
                superseded = self._store.revoke_delegation(
                    effective_now,
                    reason=DELEGATION_SUPERSEDED,
                    actor_id=from_id,
                )
                if superseded is not None:
                    self._record_delegation_event(
                        effective_now,
                        DELEGATION_SUPERSEDED,
                        superseded.id,
                        actor_id=from_id,
                        detail="Giám đốc cấp ủy quyền mới",
                    )
            delegation = self._store.grant_delegation(
                granted_at=effective_now,
                expires_at=expires_at,
                max_videos_per_day=videos,
                granted_by=from_id,
                source_message_id=str(reply_to),
                active=False,
            )
        confirmation = (
            "Đã ủy quyền tự duyệt đến "
            + datetime.fromtimestamp(expires_at, self._timezone).strftime(
                "%H:%M ngày %d/%m"
            )
            + f", tối đa {videos} video/ngày."
            + ' Nhắn "dừng tự duyệt" để thu hồi.'
        )
        if not self._send_topic_message(confirmation, reply_to=reply_to):
            # Không có tin xác nhận nghĩa là chưa có quyền (chốt an toàn của phase).
            failed = self._store.revoke_delegation(
                effective_now,
                reason=DELEGATION_CONFIRM_FAILED,
                actor_id=from_id,
            )
            if failed is not None:
                self._record_delegation_event(
                    effective_now,
                    DELEGATION_CONFIRM_FAILED,
                    failed.id,
                    actor_id=from_id,
                    detail="Không gửi được tin xác nhận",
                )
            logger.warning(
                "Không gửi được tin xác nhận ủy quyền; đã hủy ủy quyền"
            )
            if superseded_previous:
                # Quyền cũ đã bị thay thế nhưng quyền mới không thành: rút ngay
                # các job đã xếp theo quyền cũ, không chờ nhịp quét sau.
                self._withdraw_auto_approved(
                    effective_now, DELEGATION_SUPERSEDED
                )
            return
        activated = self._store.activate_delegation(delegation.id, effective_now)
        if activated is None or activated.revoked_at is not None:
            logger.warning(
                "Ủy quyền vừa bị thu hồi trước khi kích hoạt; không cấp quyền"
            )
            if superseded_previous:
                self._withdraw_auto_approved(
                    effective_now, DELEGATION_SUPERSEDED
                )
            return
        self._record_delegation_event(
            effective_now,
            DELEGATION_GRANTED,
            delegation.id,
            actor_id=from_id,
            detail=f"hours={hours:g},videos={videos}",
        )
        logger.info(
            "Đã cấp ủy quyền tự duyệt delegation=%s hours=%s videos=%s",
            delegation.id,
            hours,
            videos,
        )
        if superseded_previous:
            # Quyền mới đã kích hoạt: các tự duyệt của quyền cũ hết hiệu lực ngay,
            # kể cả job đang chờ, không đợi nhịp quét kế tiếp.
            self._withdraw_auto_approved(effective_now, DELEGATION_SUPERSEDED)

    def auto_approve_pending(self, now: float) -> list[str]:
        """Tự duyệt mọi yêu cầu đang chờ khi ủy quyền còn hiệu lực và đủ điều kiện.

        Trả mã ngắn của các yêu cầu vừa được tự duyệt. Yêu cầu thiếu bất kỳ chốt
        nào vẫn giữ nguyên nút để Giám đốc quyết định. Hết hạn/thu hồi được đánh
        dấu trong sổ ở đây, nên nhịp sau tự quay về duyệt bằng nút. Toàn bộ lượt
        chạy dưới ``_delegation_lock`` để thread callback và thread Dispatcher không
        cùng vượt hạn mức ngày.
        """
        if not self._settings.delegation_enabled:
            return []
        notifications: list[Callable[[], None]] = []
        try:
            with self._delegation_lock:
                approved, deferred = self._auto_approve_pending_locked(
                    now, notifications
                )
            # T075: thu hồi/hết hạn phát hiện trong nhịp này cũng phải xóa video đã
            # hẹn **ngoài** khóa, rồi mới hạ quyết định rút.
            for item in deferred:
                self._execute_deletions(item["scan"], now)
            if deferred:
                with self._delegation_lock:
                    for item in deferred:
                        if self._withdraw_with_scan_locked(
                            item["request"],
                            item["scan"],
                            now,
                            notifications,
                            item["reason"],
                        ):
                            self._settle_if_done(item["request"].short_id, now)
            return approved
        finally:
            # Gọi Telegram sau khi nhả khóa: Dispatcher/callback khác không phải
            # chờ mạng trong lúc quyết định đã ghi xong.
            self._flush_notifications(notifications)

    def _auto_approve_pending_locked(
        self, now: float, notifications: list[Callable[[], None]]
    ) -> tuple[list[str], list[dict]]:
        deferred: list[dict] = []
        expired_rows = self._store.expire_delegations(now)
        for expired in expired_rows:
            self._record_delegation_event(
                now,
                DELEGATION_EXPIRED,
                expired.id,
                detail="Hết thời hạn ủy quyền",
            )
            logging.getLogger(__name__).info(
                "Ủy quyền tự duyệt delegation=%s đã hết hạn", expired.id
            )
        if expired_rows:
            _, deferred = self._sweep_withdrawn_locked(now, notifications)
        delegation = self._store.active_delegation(now)
        if delegation is None:
            return [], deferred
        approved: list[str] = []
        for request in self._store.pending_requests():
            try:
                blocker = self._auto_approval_blocker(request, delegation, now)
                if blocker is not None:
                    continue
                outcome = self._apply_approval(
                    request,
                    delegation.granted_by,
                    now,
                    delegated=delegation,
                    notifications=notifications,
                )
                if outcome.accounts or request.kind == KIND_SCRIPT:
                    fresh = self._store.get_request(request.short_id)
                    if fresh is not None and fresh.state == "approved":
                        approved.append(request.short_id)
            except Exception:
                # Một yêu cầu lỗi không được chặn các yêu cầu khác trong cùng nhịp.
                logging.getLogger(__name__).warning(
                    "Không tự duyệt được yêu cầu %s; giữ nút cho Giám đốc",
                    request.short_id,
                )
        return approved, deferred

    def _auto_approval_blocker(
        self,
        request: ApprovalRequest,
        delegation: Delegation,
        now: float,
    ) -> str | None:
        """Lý do chưa được tự duyệt; ``None`` nghĩa là đạt mọi chốt của phase 02."""
        if request.state != "pending":
            return "not_pending"
        if request.message_id is None:
            # Thẻ chưa gửi: tự duyệt bây giờ sẽ không có tin để sửa trạng thái.
            return "card_not_sent"
        if request.kind not in (KIND_PACKAGE, KIND_SCRIPT):
            return "unknown_kind"
        pinned = request.pinned_hash
        if not isinstance(pinned, str) or not pinned:
            return "missing_hash"
        # Chốt rẻ trước: đã đủ suất ngày thì không đọc manifest hay hash video/
        # kịch bản mỗi nhịp chỉ để rồi từ chối.
        limit_blocker = self._daily_limit_blocker(request, delegation, now)
        if limit_blocker is not None:
            return limit_blocker
        if self._request_requires_video(request):
            # Yêu cầu gói tạo trước bản có video: Giám đốc chưa xem video, không tự duyệt.
            return "needs_video"
        try:
            manifest = package.read_manifest(self._root, request.content_id)
        except package.PackageError:
            return "manifest"
        if not _brand_guard_ok(manifest):
            return "brand_guard"
        if _manifest_red_flag(manifest):
            return "red_flag"
        targets = _manifest_targets(manifest)
        if not targets:
            return "targets"
        if request.kind == KIND_PACKAGE and request.targets != targets:
            return "targets_changed"
        if any(target not in self._queues for target in targets):
            return "unmapped_targets"
        if request.kind == KIND_SCRIPT:
            if _script_digest(self._root, request.content_id) != pinned:
                return "hash_changed"
            if not _ai_label_ok(manifest, {}):
                return "ai_label"
            return None
        if manifest.get("state") != "packaged":
            return "state"
        if package.current_hash_of(request.content_id, self._root) != pinned:
            return "hash_changed"
        if not _package_qa_passed(manifest):
            return "qa"
        report = _read_report(self._root, request.content_id)
        if report is None:
            return "report"
        if not _ai_label_ok(manifest, report):
            return "ai_label"
        if not _asset_licences_ok(report):
            return "licences"
        return None

    def _daily_limit_blocker(
        self,
        request: ApprovalRequest,
        delegation: Delegation,
        now: float,
    ) -> str | None:
        """Hạn mức ngày dùng chung số với video, tính riêng theo loại nội dung."""
        day_start, day_end = _day_bounds(now, self._timezone)
        if (
            self._store.count_auto_approved(
                request.kind, day_start, day_end
            )
            >= delegation.max_videos_per_day
        ):
            return "daily_limit"
        return None

    def report_published(self, now: float | None = None) -> list[str]:
        """Báo link video đã đăng cho các gói tự duyệt, mỗi job đúng một lần.

        Đọc ``remote_id`` mà hàng đợi đã lưu sau khi ``publish_due`` thành công;
        không gọi lại nền tảng. Trả các ``short_id`` có lời báo link gửi xong
        trong lượt này; link lỗi tạm thời nằm lại hàng chờ bền để nhịp sau gửi.
        """
        now_value = self._clock() if now is None else _require_epoch("now", now)
        grouped: dict[str, list[str]] = {}
        accounts_by_short: dict[str, list[str]] = {}
        notified: list[tuple[str, str]] = []
        for notice in self._store.unnotified_delegated_jobs():
            queue = self._queues.get(notice.account)
            if queue is None:
                continue
            job = queue.get(notice.content_id, notice.account)
            if job is None or job.state is State.CANCELLED:
                # Job đã hủy/biến mất thì không bao giờ có link để báo; đánh dấu
                # xong để nhịp sau không đọc lại dòng này mãi mãi.
                notified.append((notice.short_id, notice.account))
                continue
            if job.state is not State.SENT:
                continue
            if job.approved_hash != notice.approved_hash or not job.remote_id:
                # Job đã gửi nhưng không phải bản đã duyệt/không có mã bài: không
                # có link để báo, đánh dấu xong thay vì quét lại mỗi nhịp.
                notified.append((notice.short_id, notice.account))
                continue
            grouped.setdefault(notice.short_id, []).append(
                f"{notice.account}: "
                + _publish_link(
                    notice.account, job.remote_id, self._telegram_username
                )
                + self._published_schedule_note(job.publish_at, now_value)
            )
            accounts_by_short.setdefault(notice.short_id, []).append(
                notice.account
            )
        queued: set[str] = set()
        for short_id, lines in grouped.items():
            request = self._store.get_request(short_id)
            if request is None or not lines:
                notified.extend(
                    (short_id, account)
                    for account in accounts_by_short.get(short_id, [])
                )
                continue
            try:
                # Ghi bền trước khi gọi Telegram: lỗi tạm thời không làm mất link,
                # và job chỉ được đánh dấu đã báo khi lời trả lời đã gửi xong.
                self._store.queue_publish_notice(
                    short_id, lines, accounts_by_short[short_id], now_value
                )
            except sqlite3.Error:
                logging.getLogger(__name__).warning(
                    "Không ghi được thông báo link của %s; thử lại sau", short_id
                )
                continue
            queued.add(short_id)
        for short_id, account in notified:
            try:
                self._store.mark_job_notified(short_id, account, now_value)
            except sqlite3.Error:
                logging.getLogger(__name__).warning(
                    "Không ghi được mốc báo link của %s; bỏ qua", short_id
                )
        for short_id in {short_id for short_id, _ in notified}:
            self._settle_if_done(short_id, now_value)
        delivered: list[str] = []
        if queued:
            delivered = self._flush_pending_notifications(now_value)
        return sorted(set(delivered) & queued)

    def _published_schedule_note(
        self, publish_at: float | None, now: float
    ) -> str:
        """Đuôi cho dòng link: video đã tải lên nhưng còn chờ giờ đăng (T075)."""
        if publish_at is None or self._schedule is None or publish_at <= now:
            return ""
        return f" — hẹn lên lúc {self._schedule.describe(publish_at)}"

    def _settle_if_done(self, short_id: str, now: float) -> bool:
        """Đóng yêu cầu tự duyệt khi không còn job/link nào phải quét; log một lần."""
        try:
            settled = self._store.settle_delegated_request(short_id, now)
        except sqlite3.Error:
            logging.getLogger(__name__).warning(
                "Không đóng được yêu cầu tự duyệt %s; thử lại sau", short_id
            )
            return False
        if settled:
            logging.getLogger(__name__).info(
                "Đã đóng tự duyệt %s; không còn job nào cần quét", short_id
            )
        return settled

    def _settle_script_if_done(self, short_id: str, now: float) -> bool:
        """Đóng yêu cầu kịch bản đã dùng/đã rút và log một lần."""
        try:
            settled = self._store.settle_script_request(short_id, now)
        except sqlite3.Error:
            logging.getLogger(__name__).warning(
                "Không đóng được yêu cầu kịch bản tự duyệt %s; thử lại sau",
                short_id,
            )
            return False
        if settled:
            logging.getLogger(__name__).info(
                "Đã đóng tự duyệt kịch bản %s; không còn gì để quét", short_id
            )
        return settled

    def _script_awaiting_review(self, request: ApprovalRequest) -> bool | None:
        """Dispatcher còn chờ đúng yêu cầu này ở bước ``script_review`` hay không.

        ``None`` nghĩa là chưa xác định được (không có reader, đọc lỗi, job chưa
        có, hoặc job chưa liên kết đúng mã yêu cầu này): giữ yêu cầu chưa đóng và
        thử lại nhịp sau. ``False`` nghĩa là Dispatcher đã dùng hoặc không còn job
        cho nội dung.
        """
        reader = self._job_state_reader
        if reader is None:
            return None
        try:
            job = reader(request.content_id)
        except Exception:
            return None
        if job is None:
            # Job chưa có hoặc đã biến mất: chưa chứng minh được kịch bản đã dùng.
            return None
        if job.state not in (JOB_STATE_TEXT_DONE, JOB_STATE_SCRIPT_REVIEW):
            # Đã qua bước duyệt: Dispatcher đã dùng kịch bản, không rút nữa.
            return False
        if (
            job.state == JOB_STATE_SCRIPT_REVIEW
            and job.script_request == request.short_id
        ):
            return True
        # Còn ở text_done (chưa kịp ghi mã yêu cầu) hoặc đang chờ một yêu cầu
        # khác: giữ yêu cầu tự duyệt chưa đóng để nhịp sau còn rút được khi job
        # được liên kết đúng mã này.
        return None

    def _log_unknown_script_once(self, short_id: str) -> None:
        if short_id in self._script_unknown_logged:
            return
        self._script_unknown_logged.add(short_id)
        logging.getLogger(__name__).info(
            "Chưa xác định được kịch bản %s đã được Dispatcher dùng;"
            " giữ tự duyệt, không sửa thẻ",
            short_id,
        )

    def reconcile_delegated_jobs(self, now: float) -> list[str]:
        """Khôi phục các job tự duyệt bị kẹt giữa quyết định và xếp hàng.

        Quyết định tự duyệt ghi quyền sở hữu ``(content, account, hash)`` cùng giao
        dịch, nên sau khi tiến trình chết vẫn biết phải làm gì: nếu ủy quyền còn hiệu
        lực thì xếp hàng (và ghi danh tính job thật), nếu không thì trả yêu cầu về
        ``pending`` khi chưa có job nào. Không bao giờ mở lại ``pending`` khi job
        đang còn trong hàng đợi; trường hợp đó để bước quét hủy rồi mới rút.
        """
        if not self._settings.delegation_enabled:
            return []
        logger = logging.getLogger(__name__)
        reconciled: list[str] = []
        with self._delegation_lock:
            try:
                claims = self._store.pending_job_claims()
                approved = self._store.auto_approved_requests()
            except sqlite3.Error:
                logger.warning(
                    "Không đọc được quyền sở hữu job tự duyệt; bỏ lượt này"
                )
                return []
            grouped: dict[str, list[JobClaim]] = {}
            for claim in claims:
                grouped.setdefault(claim.short_id, []).append(claim)
            requests = {request.short_id: request for request in approved}
            for short_id in sorted(set(grouped) | set(requests)):
                request = requests.get(short_id)
                if request is None:
                    request = self._store.get_request(short_id)
                if (
                    request is None
                    or request.state != "approved"
                    or request.delegation_id is None
                ):
                    try:
                        self._store.release_job_claims(short_id)
                    except sqlite3.Error:
                        pass
                    continue
                try:
                    self._reconcile_request(
                        request, grouped.get(short_id, []), now, reconciled
                    )
                except sqlite3.Error:
                    logger.warning(
                        "Không khôi phục được job tự duyệt %s; thử lại sau",
                        short_id,
                    )
        return sorted(set(reconciled))

    def _reconcile_request(
        self,
        request: ApprovalRequest,
        claims: list[JobClaim],
        now: float,
        reconciled: list[str],
    ) -> None:
        logger = logging.getLogger(__name__)
        active = self._store.delegation_is_active(request.delegation_id, now)
        has_job = False
        unresolved = False
        for claim in claims:
            queue = self._queues.get(claim.account)
            if queue is None:
                unresolved = True
                continue
            try:
                current = queue.get(claim.content_id, claim.account)
            except Exception:
                unresolved = True
                continue
            if current is not None:
                has_job = True
                if current.approved_hash == claim.approved_hash:
                    self._record_reconciled_job(
                        request.short_id, claim.account, current, now, reconciled
                    )
                else:
                    # Job đã bị quyết định khác ghi đè; quyền sở hữu này cũ hơn.
                    self._store.release_job_claim(
                        request.short_id, claim.account
                    )
                continue
            if not active:
                continue
            try:
                job = self._approve_with_schedule(
                    queue, claim.content_id, claim.account, claim.approved_hash, now
                )
            except Exception:
                logger.warning(
                    "Chưa xếp lại được job %s/%s; thử lại sau",
                    claim.content_id,
                    claim.account,
                )
                unresolved = True
                continue
            if job is None:
                # Bật lịch mà hết khung: chưa xếp hàng, không đăng ngay thay cho lịch.
                unresolved = True
                continue
            self._record_reconciled_job(
                request.short_id, claim.account, job, now, reconciled
            )
        for recorded in self._store.jobs_for(request.short_id):
            queue = self._queues.get(recorded.account)
            if queue is None:
                continue
            try:
                current = queue.get(recorded.content_id, recorded.account)
            except Exception:
                unresolved = True
                continue
            if current is not None:
                has_job = True
        if claims:
            if not active and not unresolved and not has_job:
                # Quyết định đã ghi nhưng chưa từng xếp hàng, và quyền đã hết:
                # không có job nào để hủy nên trả về nút duyệt là an toàn.
                if self._store.reopen_auto_approval(request.short_id) is not None:
                    logger.info(
                        "Trả tự duyệt %s về chờ duyệt vì không còn job nào",
                        request.short_id,
                    )
            return
        if self._store.jobs_for(request.short_id):
            return
        if request.kind != KIND_PACKAGE:
            return
        pinned = request.pinned_hash
        targets = request.targets
        if not isinstance(pinned, str) or not pinned or not targets:
            return
        if not active:
            if self._store.reopen_auto_approval(request.short_id) is not None:
                logger.info(
                    "Trả tự duyệt %s về chờ duyệt vì quyền đã hết trước khi xếp hàng",
                    request.short_id,
                )
            return
        for account in targets:
            queue = self._queues.get(account)
            if queue is None:
                return
            try:
                current = queue.get(request.content_id, account)
            except Exception:
                return
            if current is not None:
                if current.approved_hash == pinned:
                    self._record_reconciled_job(
                        request.short_id, account, current, now, reconciled
                    )
                continue
            try:
                job = self._approve_with_schedule(
                    queue, request.content_id, account, pinned, now
                )
            except Exception:
                logger.warning(
                    "Chưa xếp lại được job %s/%s; thử lại sau",
                    request.content_id,
                    account,
                )
                return
            if job is None:
                # Hết khung giờ: giữ yêu cầu, nhịp sau thử lại; không đăng ngay.
                return
            self._record_reconciled_job(
                request.short_id, account, job, now, reconciled
            )

    def _record_reconciled_job(
        self,
        short_id: str,
        account: str,
        job: Job,
        now: float,
        reconciled: list[str],
    ) -> None:
        self._store.record_job(
            short_id=short_id,
            content_id=job.content_id,
            account=account,
            approved_hash=job.approved_hash,
            run_at=job.run_at,
            created_at=now,
            publish_at=job.publish_at,
        )
        reconciled.append(short_id)

    def sweep_withdrawn_delegations(self, now: float) -> list[str]:
        """Quét mức-trigger: rút mọi tự duyệt có ủy quyền không còn hiệu lực.

        Chạy lúc khởi động và mỗi nhịp, nên một lần thu hồi/hết hạn đã ghi mà job
        chưa hủy được (crash, mạng/DB lỗi) vẫn được xử lý tiếp thay vì để job
        ``queued``/``failed`` đăng sau khi quyền đã hết. Chỉ gọi Telegram sau khi
        nhả ``_delegation_lock``.
        """
        notifications: list[Callable[[], None]] = []
        try:
            with self._delegation_lock:
                withdrawn, deferred = self._sweep_withdrawn_locked(
                    now, notifications
                )
            # T075: xóa video đã hẹn là lời gọi mạng, phải chạy **ngoài** khóa.
            for item in deferred:
                self._execute_deletions(item["scan"], now)
            if deferred:
                with self._delegation_lock:
                    for item in deferred:
                        if self._withdraw_with_scan_locked(
                            item["request"],
                            item["scan"],
                            now,
                            notifications,
                            item["reason"],
                        ):
                            withdrawn.append(item["request"].short_id)
                            self._settle_if_done(item["request"].short_id, now)
            return withdrawn
        finally:
            self._flush_notifications(notifications)

    def _withdraw_auto_approved(self, now: float, reason: str) -> list[str]:
        """Tương thích nội bộ: tin thu hồi/hết hạn gọi cùng bước quét mức-trigger."""
        del reason  # lý do đọc từ dòng ủy quyền đã bị thu hồi/hết hạn
        return self.sweep_withdrawn_delegations(now)

    def _sweep_withdrawn_locked(
        self,
        now: float,
        notifications: list[Callable[[], None]],
    ) -> tuple[list[str], list[dict]]:
        """Phần DB/hàng đợi của bước quét; **không** gọi mạng khi đang giữ khóa.

        Trả ``(đã rút, [việc xóa chờ ngoài khóa])``. Yêu cầu cần xóa video đã hẹn được
        gom vào danh sách thứ hai; ``sweep_withdrawn_delegations`` chạy các lời gọi xóa
        sau khi nhả khóa rồi mới hạ quyết định rút.
        """
        withdrawn: list[str] = []
        deferred: list[dict] = []
        try:
            requests = self._store.delegated_requests_for_sweep(now)
        except sqlite3.Error:
            logging.getLogger(__name__).warning(
                "Không đọc được yêu cầu tự duyệt để quét thu hồi; bỏ lượt này"
            )
            return withdrawn, deferred
        logger = logging.getLogger(__name__)
        for request in requests:
            try:
                if request.delegation_id is None:
                    continue
                if request.kind == KIND_SCRIPT:
                    if request.state == "expired":
                        self._settle_script_if_done(request.short_id, now)
                        continue
                    awaiting = self._script_awaiting_review(request)
                    if awaiting is None:
                        # Chưa xác định được Dispatcher đã dùng kịch bản hay chưa:
                        # không rút để khỏi sửa thẻ đã dùng; thử lại khi đọc được.
                        self._log_unknown_script_once(request.short_id)
                        continue
                    if not awaiting:
                        self._settle_script_if_done(request.short_id, now)
                        continue
                elif self._settle_if_done(request.short_id, now):
                    continue
                try:
                    active = self._store.delegation_is_active(
                        request.delegation_id, now
                    )
                except sqlite3.Error:
                    continue
                if active:
                    continue
                delegation = self._store.get_delegation(request.delegation_id)
                reason = (
                    delegation.revoke_reason
                    if delegation is not None and delegation.revoke_reason
                    else DELEGATION_WITHDRAWN
                )
                # T075: ủy quyền **hết hạn** không xóa video đã duyệt và đã tải lên;
                # chỉ thu hồi tay của Giám đốc mới xóa. Yêu cầu đã đóng mà không có
                # thu hồi tay thì không còn gì để quét.
                allow_delete = reason == DELEGATION_REVOKED
                if not allow_delete:
                    if request.settled_at is not None:
                        continue
                    if self._has_future_scheduled_job(request, now):
                        # Ủy quyền **hết hạn**: video đã duyệt và đã hẹn vẫn lên đúng
                        # giờ; không xóa, không hủy job nào. Đóng yêu cầu để bước quét
                        # thôi đọc lại và không ghi log mỗi nhịp.
                        self._settle_if_done(request.short_id, now)
                        continue
                scan = self._scan_cancellations_locked(
                    request, now, allow_remote_delete=allow_delete
                )
                if scan.deletions:
                    deferred.append(
                        {"request": request, "scan": scan, "reason": reason}
                    )
                    continue
                if self._withdraw_with_scan_locked(
                    request, scan, now, notifications, reason
                ):
                    withdrawn.append(request.short_id)
                    self._settle_if_done(request.short_id, now)
            except sqlite3.Error:
                # Một dòng lỗi DB không được làm dừng nhịp; lượt sau thử lại.
                logger.warning(
                    "Không quét được yêu cầu tự duyệt %s; thử lại sau",
                    request.short_id,
                )
                continue
        return withdrawn, deferred

    def _scan_cancellations_locked(
        self,
        request: ApprovalRequest,
        now: float,
        *,
        allow_remote_delete: bool = True,
        scheduled_only: bool = False,
    ) -> "_CancellationScan":
        """Quét việc hủy của một yêu cầu **trong khóa**: cục bộ xong, xóa chỉ xếp hàng.

        Hủy ngay các job ``queued``/``failed`` (SQLite, không gọi mạng). Job ``sent``
        có ``publish_at`` còn ở tương lai được đưa vào ``scan.deletions`` — lời gọi xóa
        chạy **sau khi nhả khóa** bằng ``_execute_deletions``, đúng quy tắc không gọi
        mạng dưới ``_delegation_lock``. ``allow_remote_delete=False`` dùng cho ủy quyền
        **hết hạn**: video đã duyệt và đã tải lên vẫn lên đúng giờ, chỉ thu hồi tay của
        Giám đốc mới xóa; mọi job có ``publish_at`` (kể cả chưa tải lên) không bị đụng.
        ``scheduled_only=True`` dùng cho nút 🛑 Hủy hẹn giờ: chỉ xét job có
        ``publish_at``, không bao giờ hủy job đăng ngay (không có ``publish_at``);
        job ``queued`` đã qua khung cũng để ``publish_due`` dời khung, không hủy.

        Trả ``(cancelled, published, deletions, delete_failures, unresolved)`` trong
        ``_CancellationScan``: ``cancelled`` là tài khoản đã sang ``cancelled``;
        ``published`` là job ``sending``/``sent`` không hủy được; ``unresolved`` bật khi
        chưa chứng minh được mọi job chưa gửi đã hủy xong (thử lại nhịp sau).
        """
        logger = logging.getLogger(__name__)
        recorded_jobs = {
            job.account: job for job in self._store.jobs_for(request.short_id)
        }
        # Cả tài khoản đã ghi nhận lẫn tài khoản đã ghim trên yêu cầu: bản cũ có
        # thể đã xếp hàng nhưng chưa kịp ghi ``approval_jobs`` (crash giữa hai bước),
        # nên phải kiểm cả job chưa chứng minh được chủ sở hữu.
        accounts = set(recorded_jobs)
        if request.kind == KIND_PACKAGE:
            # Kịch bản không xếp hàng đăng; không đụng job cùng nội dung của loại khác.
            accounts.update(request.targets or ())
        scan = _CancellationScan()
        for account in sorted(accounts):
            queue = self._queues.get(account)
            if queue is None:
                continue
            recorded = recorded_jobs.get(account)
            try:
                current = queue.get(request.content_id, account)
            except Exception:
                scan.unresolved = True
                continue
            if current is None:
                continue
            if not allow_remote_delete and (current.publish_at is not None or (
                self._schedule is not None and self._is_x_intent(account)
                and current.state is State.QUEUED and current.run_at > now
            )):
                # Ủy quyền hết hạn: job đã hẹn giờ (đã tải lên hay chưa) vẫn lên đúng
                # giờ; không xóa, không hủy. Chỉ thu hồi tay của Giám đốc mới đụng.
                continue
            if scheduled_only:
                x_scheduled = self._is_x_intent(account) and current.publish_at is None and current.run_at > now and self._schedule is not None
                if current.publish_at is None and not x_scheduled:
                    # Job đăng ngay: không phải việc của nút 🛑 Hủy hẹn giờ.
                    continue
                if current.publish_at is not None and current.state in (State.QUEUED, State.FAILED) and current.publish_at <= now:
                    # Khung đã qua nhưng chưa tải lên: lượt đăng sẽ dời sang khung kế
                    # tiếp; nút hủy hẹn giờ chỉ áp cho khung còn ở tương lai.
                    continue
            owns_current = recorded is not None and _is_recorded_job(
                current, recorded
            )
            if current.state in (State.SENDING, State.SENT):
                # Không có dòng sở hữu thì vẫn coi là của yêu cầu tự duyệt này: nó đã
                # được ghi duyệt trước khi xếp hàng, nên tuyệt đối không rút trạng thái
                # khi job đang gửi/đã gửi. Job của một lần duyệt khác (hash khác) thì
                # không đụng tới.
                same_upload = (
                    recorded is None
                    or current.approved_hash == recorded.approved_hash
                )
                if not same_upload:
                    continue
                if (
                    current.state is State.SENT
                    and current.publish_at is not None
                    and current.remote_id
                ):
                    if (
                        allow_remote_delete
                        and current.publish_at - now >= PUBLISH_CANCEL_GUARD_SECONDS
                    ):
                        # Video đã tải lên và đang hẹn giờ: hủy trước giờ là xóa hẳn
                        # video trên kênh (T075); lời gọi mạng chạy sau khi nhả khóa.
                        scan.deletions.append(
                            _ScheduledDeletion(
                                account=account,
                                content_id=request.content_id,
                                remote_id=current.remote_id,
                                publish_at=current.publish_at,
                            )
                        )
                    else:
                        # Hết hạn ủy quyền hoặc sát giờ: video vẫn lên, không xóa.
                        scan.published.append(
                            f"{account} ({current.remote_id or current.state.value})"
                        )
                    continue
                scan.published.append(
                    f"{account} ({current.remote_id or current.state.value})"
                )
                continue
            if current.state not in (State.QUEUED, State.FAILED):
                continue
            if not owns_current:
                try:
                    other_valid = self._store.job_ownership_is_other_valid(
                        request.short_id,
                        request.content_id,
                        account,
                        current.approved_hash,
                        current.run_at,
                        now,
                    )
                except sqlite3.Error:
                    scan.unresolved = True
                    continue
                if other_valid:
                    # Chứng minh được job của một yêu cầu khác còn hiệu lực.
                    continue
                # Job chưa gửi cho đúng nội dung/tài khoản này mà không chứng minh
                # được chủ khác: hủy để không bao giờ đăng sau khi quyền đã hết.
            try:
                cancelled_job = queue.cancel(request.content_id, account)
            except Exception:
                logger.error(
                    "Không hủy được job %s/%s khi thu hồi ủy quyền; thử lại sau",
                    request.content_id,
                    account,
                )
                scan.unresolved = True
                continue
            if cancelled_job is not None:
                scan.cancelled.append(account)
                continue
            # Job vừa đổi trạng thái giữa get và cancel (sending/sent).
            try:
                after = queue.get(request.content_id, account)
            except Exception:
                scan.unresolved = True
                continue
            if after is not None and after.state in (State.SENDING, State.SENT):
                if recorded is None or after.approved_hash == recorded.approved_hash:
                    scan.published.append(
                        f"{account} ({after.remote_id or after.state.value})"
                    )
            elif after is not None and after.state in (State.QUEUED, State.FAILED):
                scan.unresolved = True
        return scan

    def _execute_deletions(self, scan: "_CancellationScan", now: float) -> "_CancellationScan":
        """Chạy các lời gọi xóa đã gom — **ngoài** ``_delegation_lock``.

        Mỗi lần xóa thành công ghi một dòng sổ trong DB hàng đợi (``cancel_scheduled``);
        lỗi tạm thời giữ nguyên để nhịp sau thử lại; lỗi hẳn (ví dụ thiếu scope
        ``youtube.force-ssl``) vào ``scan.delete_failures`` để nơi gọi báo trung thực là
        video vẫn sẽ lên.
        """
        logger = logging.getLogger(__name__)
        for item in scan.deletions:
            queue = self._queues.get(item.account)
            if queue is None:
                scan.unresolved = True
                continue
            try:
                job = queue.cancel_scheduled(
                    item.content_id, item.account, now, reason="cancel"
                )
            except TransientError:
                scan.unresolved = True
                continue
            except PermanentError as exc:
                logger.error(
                    "Không xóa được video đã hẹn của %s/%s (%s)",
                    item.content_id,
                    item.account,
                    type(exc).__name__,
                )
                scan.delete_failures.append(item)
                continue
            except Exception as exc:
                logger.warning(
                    "Chưa hủy được video đã hẹn của %s/%s (%s); thử lại sau",
                    item.content_id,
                    item.account,
                    type(exc).__name__,
                )
                scan.unresolved = True
                continue
            if job is not None and job.state is State.CANCELLED:
                scan.cancelled.append(item.account)
                continue
            # ``cancel_scheduled`` trả None khi sát giờ/không còn job: đọc lại để phân loại.
            try:
                current = queue.get(item.content_id, item.account)
            except Exception:
                scan.unresolved = True
                continue
            if current is not None and current.state is State.CANCELLED:
                scan.cancelled.append(item.account)
            elif current is not None and current.state in (State.SENDING, State.SENT):
                scan.published.append(
                    f"{item.account} ({current.remote_id or current.state.value})"
                )
            else:
                scan.unresolved = True
        return scan

    def _delete_failure_text(
        self, request: ApprovalRequest, scan: "_CancellationScan"
    ) -> str:
        """Câu trả lời trung thực khi không xóa được video đã hẹn (thường thiếu scope)."""
        schedule = self._schedule
        parts: list[str] = []
        for item in scan.delete_failures:
            when = (
                schedule.describe(item.publish_at)
                if schedule is not None
                else "giờ đã hẹn"
            )
            parts.append(
                f"{item.account}: video vẫn lên lúc {when}"
            )
        detail = "; ".join(parts)
        return (
            f"Không xóa được video đã hẹn của {request.content_id}"
            f" ({detail}) — {DELETE_SCOPE_HINT}."
        ).replace("  ", " ")

    def _withdraw_with_scan_locked(
        self,
        request: ApprovalRequest,
        scan: "_CancellationScan",
        now: float,
        notifications: list[Callable[[], None]],
        reason: str,
    ) -> bool:
        """Hạ quyết định rút tự duyệt dựa trên kết quả quét/xóa đã có.

        Gọi **trong** ``_delegation_lock`` với ``scan`` đã chạy xong (kể cả phần xóa
        ngoài khóa). Job ``sending``/``sent`` không được xóa (hoặc xóa lỗi hẳn) thì giữ
        yêu cầu ở ``approved`` để Dispatcher không tua job đã đăng về ``packaged`` và
        gửi một tin trung thực cho Giám đốc. Chưa chứng minh được (``unresolved``) thì
        trả ``False`` để nhịp sau thử lại — không bao giờ fail open.
        """
        logger = logging.getLogger(__name__)
        if scan.unresolved:
            return False
        if scan.delete_failures:
            # Video vẫn còn trên kênh và sẽ lên đúng giờ: không đánh dấu đã rút.
            text = self._delete_failure_text(request, scan)
            self._defer_notification(
                notifications, lambda: self._send_topic_message(text)
            )
            return False
        if scan.published:
            # Đã đăng/đang gửi: giữ nguyên quyết định và trạng thái yêu cầu.
            logger.info(
                "Giữ tự duyệt %s vì job đã đăng/đang gửi: %s",
                request.short_id,
                ", ".join(scan.published),
            )
            return False
        already_withdrawn = request.state == "expired"
        cancelled = scan.cancelled
        if already_withdrawn:
            # Bản cũ đã đánh dấu hết hiệu lực trước khi hủy job: chỉ dọn job còn
            # sót, không báo lại/ghi sổ lần nữa.
            logger.info(
                "Đã hủy nốt %s job còn sót của yêu cầu %s đã rút",
                len(cancelled),
                request.short_id,
            )
            return False
        expired = self._store.withdraw_auto_approval(
            request.short_id,
            reason=EXPIRE_REASON_DELEGATION,
            cancelled=len(cancelled),
            at=now,
        )
        if expired is None or expired.state != "expired":
            return False
        self._record_delegation_event(
            now,
            DELEGATION_WITHDRAWN,
            request.delegation_id,
            actor_id=None,
            content_id=request.content_id,
            short_id=request.short_id,
            kind=request.kind,
            detail=(
                f"{reason};cancelled={len(cancelled)};published={len(scan.published)}"
            ),
        )
        logger.info(
            "Đã rút tự duyệt %s content=%s (%s)",
            request.kind,
            request.content_id,
            reason,
        )
        return True

    def _flush_notifications(
        self, notifications: Iterable[Callable[[], None]]
    ) -> None:
        """Gửi thông báo đã gom và các thông báo bền còn chờ sau khi nhả khóa.

        Lỗi một mục không chặn mục sau; thông báo bền chỉ được đánh dấu xong sau
        khi mọi lời gọi Telegram của nó thành công, nên nhịp/khởi động sau còn thử lại.
        """
        for action in notifications:
            try:
                action()
            except Exception:
                logging.getLogger(__name__).warning(
                    "Không gửi được thông báo ủy quyền sau khóa; bỏ qua"
                )
        try:
            self._flush_pending_notifications(self._clock())
        except Exception:
            logging.getLogger(__name__).warning(
                "Không gửi được thông báo ủy quyền còn chờ; thử lại sau"
            )

    def _flush_pending_notifications(self, now: float) -> list[str]:
        """Gửi thông báo bền còn chờ; tuần tự hóa để hai thread không gửi trùng.

        Lỗi hẳn (ví dụ HTTP 400 vì tin đã bị xóa/mất quyền) đánh dấu
        ``failed_at`` và không bao giờ thử lại; lỗi tạm thời ghi số lần + mốc thử
        lại theo backoff (tôn trọng ``retry_after`` của 429) và dừng sau trần.
        """
        logger = logging.getLogger(__name__)
        # Nếu một thread khác đang gửi thì trả về ngay: dòng còn lại do thread đó
        # hoặc nhịp sau xử lý. Không chặn `post_request`/`tick` sau một lời gọi
        # Telegram chậm, nhưng hai thread không bao giờ cùng gửi một thông báo.
        if not self._notify_lock.acquire(blocking=False):
            return []
        try:
            try:
                rows = self._store.pending_notifications()
            except sqlite3.Error:
                logger.warning(
                    "Không đọc được thông báo ủy quyền còn chờ; bỏ qua"
                )
                return []
            delivered: list[str] = []
            for row in rows:
                if row.next_attempt_at > float(now):
                    continue
                request = self._store.get_request(row.short_id)
                if request is None:
                    self._mark_notification_sent(row.id, now)
                    continue
                try:
                    complete = self._deliver_notification(request, row, now)
                except PermanentError as exc:
                    self._store.fail_notification(
                        row.id, now, _safe_reason(exc)
                    )
                    if _is_published_notice(row.kind):
                        # Không còn đường báo link (tin bị xóa/mất quyền); đánh
                        # dấu job xong để nhịp sau không quét lại mãi.
                        self._complete_publish_notification(row, now)
                    logger.warning(
                        "Thông báo ủy quyền %s lỗi hẳn; không thử lại: %s",
                        row.short_id,
                        _safe_reason(exc),
                    )
                    continue
                except TransientError as exc:
                    self._retry_notification(row, now, exc)
                    continue
                except Exception:
                    self._retry_notification(row, now, None)
                    continue
                if complete:
                    if _is_published_notice(row.kind):
                        self._complete_publish_notification(row, now)
                    else:
                        self._mark_notification_sent(row.id, now)
                    delivered.append(row.short_id)
            return delivered
        finally:
            self._notify_lock.release()

    def _retry_notification(
        self,
        row: PendingNotification,
        now: float,
        error: TransientError | None,
    ) -> None:
        """Ghi lần lỗi tạm thời; quá trần thì dừng hẳn và log một lần."""
        logger = logging.getLogger(__name__)
        attempts = row.attempts + 1
        if attempts >= NOTIFICATION_RETRY_MAX_ATTEMPTS:
            reason = _safe_reason(error) if error is not None else "lỗi không rõ"
            self._store.record_notification_retry(row.id, attempts, 0.0)
            self._store.fail_notification(row.id, now, reason)
            logger.warning(
                "Không gửi được thông báo ủy quyền %s sau %s lần thử;"
                " dừng thử lại: %s",
                row.short_id,
                attempts,
                reason,
            )
            return
        delay = min(
            NOTIFICATION_RETRY_BASE_SECONDS * 2 ** (attempts - 1),
            NOTIFICATION_RETRY_MAX_SECONDS,
        )
        if error is not None and error.retry_after is not None:
            delay = max(delay, float(error.retry_after))
        self._store.record_notification_retry(
            row.id, attempts, float(now) + delay
        )
        logger.info(
            "Thông báo ủy quyền %s lỗi tạm thời; thử lại sau %.0fs",
            row.short_id,
            delay,
        )

    def _complete_publish_notification(
        self, row: PendingNotification, now: float
    ) -> None:
        """Đánh dấu xong thông báo link và mọi job nó đã báo."""
        try:
            self._store.complete_publish_notification(
                row.id, row.short_id, row.accounts or (), now
            )
        except sqlite3.Error:
            logging.getLogger(__name__).warning(
                "Không đánh dấu xong được thông báo link %s; thử lại sau",
                row.short_id,
            )
            return
        self._settle_if_done(row.short_id, now)

    def _deliver_notification(
        self, request: ApprovalRequest, row: PendingNotification, now: float
    ) -> bool:
        """Gửi từng phần còn thiếu của một thông báo bền; trả ``True`` khi đủ.

        Lỗi Bot API được để ném ra để nơi gọi phân loại hẳn/tạm thời.
        """
        stamp = row.created_at if row.created_at > 0 else now
        if _is_published_notice(row.kind):
            lines = _published_lines(row.detail)
            if request.message_id is None or not lines:
                return True
            if row.replied_at is None:
                text = "🎬 Đã đăng video theo ủy quyền:\n" + "\n".join(lines)
                if not self._reply_to_request(request, text, strict=True):
                    return False
                self._store.mark_notification_part(row.id, "replied", now)
            return True
        if request.message_id is None or request.status_text is not None:
            # Không có thẻ để sửa, hoặc thẻ đã được một đường khác báo xong.
            return True
        if row.kind == NOTICE_AUTO_APPROVED:
            if request.state != "approved" or not request.auto_approved:
                return True
            status = self._status_line(
                request, stamp, accounts=row.accounts
            )
        elif row.kind == NOTICE_WITHDRAWN:
            if request.state != "expired":
                return True
            status = self._status_line(request, stamp)
        else:
            return True
        if not status:
            return True
        edited = row.edited_at
        replied = row.replied_at
        extra = row.extra_replied_at
        if edited is None:
            cancel_until = (
                self._scheduled_cancel_until(request, now)
                if row.kind == NOTICE_AUTO_APPROVED
                else None
            )
            if not self._edit_status(
                request, status, strict=True, cancel_until=cancel_until
            ):
                return False
            self._store.mark_notification_part(row.id, "edited", now)
            edited = now
        if replied is None:
            if not self._reply_to_request(request, status, strict=True):
                return False
            self._store.mark_notification_part(row.id, "replied", now)
            replied = now
        if (
            row.kind == NOTICE_WITHDRAWN
            and request.kind != KIND_SCRIPT
            and extra is None
        ):
            try:
                cancelled = int(row.detail or "0")
            except (TypeError, ValueError):
                cancelled = 0
            comment = (
                "🔁 Ủy quyền đã thu hồi hoặc hết hạn."
                f" Đã hủy {cancelled} job chưa gửi."
            )
            if not self._reply_to_request(request, comment, strict=True):
                return False
            self._store.mark_notification_part(row.id, "extra", now)
            extra = now
        self._store.set_status_text(request.short_id, status)
        if self._unpin_message(request.message_id) is _PinOutcome.TRANSIENT:
            try:
                self._store.add_pending_unpin(
                    request.message_id,
                    retry_at=now + UNPIN_RETRY_BASE_SECONDS,
                )
            except sqlite3.Error:
                logging.getLogger(__name__).warning(
                    "Không ghi được tin duyệt chờ bỏ ghim; bỏ qua"
                )
        return True

    def _mark_notification_sent(self, notification_id: int, now: float) -> None:
        try:
            self._store.mark_notification_sent(notification_id, now)
        except sqlite3.Error:
            logging.getLogger(__name__).warning(
                "Không đánh dấu xong được thông báo ủy quyền; thử lại sau"
            )

    def _reply_ignored_once(
        self, chat_id: str, message_id: int, now: float, reason: str
    ) -> None:
        """Trả lời đúng một lần cho tin ủy quyền bị bỏ vì cũ/chuyển tiếp."""
        if not self._store.mark_delegation_message_seen(
            chat_id, int(message_id), float(now)
        ):
            return
        self._send_topic_message(reason, reply_to=int(message_id))

    def _send_topic_message(
        self, text: str, *, reply_to: int | None = None
    ) -> bool:
        """Gửi một tin vào đúng topic; lỗi Bot API chỉ ghi log và trả ``False``."""
        params: dict[str, object] = {
            "chat_id": self._settings.chat_id,
            "message_thread_id": self._settings.message_thread_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        if reply_to is not None:
            params["reply_parameters"] = {"message_id": reply_to}
        try:
            self._call_with_reply_fallback(
                "sendMessage", params, what="gửi tin nhắn ủy quyền"
            )
        except (TransientError, PermanentError):
            logging.getLogger(__name__).warning(
                "Không gửi được tin nhắn ủy quyền vào topic #duyệt; bỏ qua"
            )
            return False
        return True

    def _record_delegation_event(
        self,
        now: float,
        event: str,
        delegation_id: int | None,
        *,
        actor_id: int | None = None,
        content_id: str | None = None,
        short_id: str | None = None,
        kind: str | None = None,
        detail: str | None = None,
    ) -> None:
        """Ghi sổ ủy quyền; lỗi SQLite không được làm hỏng quyết định đã ghi."""
        try:
            self._store.record_delegation_event(
                at=now,
                event=event,
                delegation_id=delegation_id,
                content_id=content_id,
                short_id=short_id,
                kind=kind,
                actor_id=actor_id,
                detail=detail,
            )
        except sqlite3.Error:
            logging.getLogger(__name__).warning(
                "Không ghi được sổ sự kiện ủy quyền; bỏ qua"
            )

    def _handle_callback(
        self, callback: Mapping[str, Any], now: float
    ) -> CallbackOutcome:
        logger = logging.getLogger(__name__)
        callback_id = callback.get("id")
        sender = callback.get("from")
        from_id = sender.get("id") if isinstance(sender, Mapping) else None
        chat_id = _callback_chat_id(callback)
        fallback_text = _callback_message_text(callback)
        parsed = parse_callback_data(callback.get("data"))
        parsed_action, _, parsed_short_id = parsed or (None, None, None)
        authorized = (
            isinstance(from_id, int)
            and not isinstance(from_id, bool)
            and from_id in self._settings.approvers
            and chat_id == self._settings.chat_id
        )
        if not authorized:
            # Chỉ ID số, không log token hay dữ liệu nút.
            logger.warning(
                "Từ chối nút duyệt từ user id %s", from_id if from_id is not None else "không rõ"
            )
            self._answer(callback_id, "Bạn không có quyền duyệt bài.")
            self._log_callback(
                parsed_action, None, parsed_short_id, False, "unauthorized"
            )
            return CallbackOutcome(action=None, content_id=None, authorized=False)

        approver = _approver_label(sender, from_id)

        if parsed is None:
            self._answer(callback_id, "Nút duyệt không hợp lệ hoặc đã hết hiệu lực.")
            self._log_callback(None, None, None, True, "invalid_data")
            return CallbackOutcome(action=None, content_id=None, authorized=True)
        action, kind, short_id = parsed
        request = self._store.get_request(short_id)
        if request is None or request.kind != kind:
            self._answer(callback_id, "Yêu cầu duyệt không còn hiệu lực.")
            self._log_callback(action, None, short_id, True, "unknown_request")
            return CallbackOutcome(action=None, content_id=None, authorized=True)
        if not self._from_request_message(callback, request):
            self._answer(callback_id, "Nút duyệt không hợp lệ hoặc đã hết hiệu lực.")
            self._log_callback(
                action, request.content_id, short_id, True, "wrong_message"
            )
            return CallbackOutcome(action=None, content_id=None, authorized=True)
        if action == ACTION_CANCEL and from_id != self._settings.owner_id:
            # Hủy một video đã duyệt là quyền của Giám đốc, không chia cho danh sách
            # người duyệt: cùng người/chỗ với ❌ nhưng chỉ TELEGRAM_OWNER_ID.
            self._answer(callback_id, "Chỉ Giám đốc hủy được hẹn giờ.")
            self._log_callback(
                action, request.content_id, short_id, True, "not_owner"
            )
            return CallbackOutcome(
                action=action, content_id=request.content_id, authorized=True
            )

        if request.state == "expired":
            self._answer(callback_id, self._expired_status(request))
            self._notify_terminal(request, now, fallback_text=fallback_text)
            self._log_callback(
                action, request.content_id, short_id, True, "replaced"
            )
            return CallbackOutcome(
                action=action, content_id=request.content_id, authorized=True
            )
        if request.state == "rejected":
            self._answer(
                callback_id,
                f"Yêu cầu {request.content_id} đã bị từ chối; gửi yêu cầu mới để duyệt lại.",
            )
            self._notify_terminal(request, now, fallback_text=fallback_text)
            self._log_callback(
                action, request.content_id, short_id, True, "already_rejected"
            )
            return CallbackOutcome(
                action=action, content_id=request.content_id, authorized=True
            )
        if request.state == "approved" and action == ACTION_APPROVE:
            # Người khác đã duyệt trước: trả lời ngay, không đọc/hash gói hay xếp
            # hàng lần nữa; quyết định và job của lần bấm đầu giữ nguyên.
            self._answer(
                callback_id, f"Yêu cầu {request.content_id} đã được duyệt trước đó."
            )
            self._notify_terminal(request, now, fallback_text=fallback_text)
            self._log_callback(
                action, request.content_id, short_id, True, "already_approved"
            )
            return CallbackOutcome(
                action=action, content_id=request.content_id, authorized=True
            )

        if action == ACTION_REJECT:
            # ❌ đi cùng khóa với tự duyệt: tự duyệt vừa ghi xong mà job chưa gửi
            # thì Giám đốc vẫn thắng. Lượt quét trong khóa chỉ gom việc; lời gọi xóa
            # video đã hẹn chạy **ngoài** khóa rồi mới hạ quyết định (T075).
            notifications: list[Callable[[], None]] = []
            try:
                with self._delegation_lock:
                    fresh = self._store.get_request(short_id) or request
                    if fresh.state == "expired":
                        self._defer_notification(
                            notifications,
                            lambda: self._answer(
                                callback_id, self._expired_status(fresh)
                            ),
                        )
                        self._defer_notification(
                            notifications,
                            lambda: self._notify_terminal(
                                fresh, now, fallback_text=fallback_text
                            ),
                        )
                        self._log_callback(
                            action, fresh.content_id, short_id, True, "replaced"
                        )
                        return CallbackOutcome(
                            action=action,
                            content_id=fresh.content_id,
                            authorized=True,
                        )
                    if fresh.state == "rejected":
                        self._defer_notification(
                            notifications,
                            lambda: self._answer(
                                callback_id,
                                f"Yêu cầu {fresh.content_id} đã bị từ chối;"
                                " gửi yêu cầu mới để duyệt lại.",
                            ),
                        )
                        self._defer_notification(
                            notifications,
                            lambda: self._notify_terminal(
                                fresh, now, fallback_text=fallback_text
                            ),
                        )
                        self._log_callback(
                            action,
                            fresh.content_id,
                            short_id,
                            True,
                            "already_rejected",
                        )
                        return CallbackOutcome(
                            action=action,
                            content_id=fresh.content_id,
                            authorized=True,
                        )
                    if fresh.state == "approved" and not fresh.auto_approved:
                        self._defer_notification(
                            notifications,
                            lambda: self._answer(
                                callback_id,
                                f"Yêu cầu {fresh.content_id} đã được duyệt"
                                " trước đó.",
                            ),
                        )
                        self._log_callback(
                            action,
                            fresh.content_id,
                            short_id,
                            True,
                            "already_approved",
                        )
                        return CallbackOutcome(
                            action=action,
                            content_id=fresh.content_id,
                            authorized=True,
                        )
                    fresh = self._store.get_request(short_id) or fresh
                # Trả lời callback trước bước chậm (xóa video đã hẹn có thể tới 15 giây):
                # ngoài khóa, và trước khi ``_reject_locked`` gọi mạng.
                self._answer(callback_id, PROCESSING_TEXT)
                return self._reject_locked(
                    fresh,
                    from_id,
                    now,
                    fallback_text=fallback_text,
                    approver=approver,
                    notifications=notifications,
                )
            finally:
                self._flush_notifications(notifications)

        if action == ACTION_CANCEL:
            notifications: list[Callable[[], None]] = []
            try:
                return self._cancel_scheduled_flow(
                    request,
                    from_id,
                    now,
                    callback_id,
                    fallback_text=fallback_text,
                    notifications=notifications,
                )
            finally:
                self._flush_notifications(notifications)

        # Trả lời trước mọi bước có thể chậm (đọc/hash gói, xếp hàng) để nút không
        # hết cửa sổ callback; kết quả cuối hiện bằng cách sửa tin nhắn + dòng trả lời.
        self._answer(callback_id, PROCESSING_TEXT)

        if (
            action == ACTION_APPROVE
            and request.state == "pending"
            and self._request_requires_video(request)
        ):
            # Yêu cầu tạo trước bản có video: Giám đốc chưa từng xem video, nên
            # không được xếp hàng. Đánh dấu hết hiệu lực để Dispatcher gửi yêu cầu
            # mới kèm video (reset job về packaged).
            self._store.expire(short_id)
            logger.warning(
                "Yêu cầu duyệt gói %s không có video; đã thay bằng yêu cầu mới",
                request.content_id,
            )
            fresh = self._store.get_request(short_id) or request
            self._notify_terminal(
                fresh, now, fallback_text=fallback_text
            )
            self._log_callback(
                action, request.content_id, short_id, True, "legacy_without_video"
            )
            return CallbackOutcome(
                action=ACTION_APPROVE,
                content_id=request.content_id,
                authorized=True,
            )

        # Quyết định của Giám đốc đi cùng khóa với tự duyệt: quyết định được ghi
        # trước khi xếp hàng, nên một cú bấm luôn thắng và ở lại đường duyệt tay
        # (không mang ``delegation_id``, không bị thu hồi rút).
        notifications: list[Callable[[], None]] = []
        try:
            with self._delegation_lock:
                return self._apply_approval(
                    request,
                    from_id,
                    now,
                    fallback_text=fallback_text,
                    approver=approver,
                    notifications=notifications,
                )
        finally:
            self._flush_notifications(notifications)

    def _reject_locked(
        self,
        request: ApprovalRequest,
        decided_by: int,
        now: float,
        *,
        fallback_text: str | None,
        approver: str | None,
        notifications: list[Callable[[], None]],
    ) -> CallbackOutcome:
        """Ghi ❌; mọi việc trong khóa, riêng lời gọi xóa video đã hẹn ở ngoài khóa.

        Gọi **ngoài** ``_delegation_lock``. Nếu yêu cầu đã được tự duyệt — kể cả tự
        duyệt chen vào đúng khe giữa đọc và quyết định — thì quét trong khóa, xóa video
        đã hẹn ngoài khóa rồi mới hạ quyết định: quyết định của Giám đốc vẫn thắng và
        không có lời gọi mạng nào dưới khóa (T075).
        """
        short_id = request.short_id
        with self._delegation_lock:
            decided = self._store.decide(short_id, "rejected", decided_by, now)
            if decided is not None and decided.state == "approved":
                scan = self._scan_cancellations_locked(decided, now)
            elif decided is None or decided.state != "rejected":
                self._defer_notification(
                    notifications,
                    lambda: self._report_raced_decision(
                        request, decided, now, fallback_text
                    ),
                )
                self._log_callback(
                    ACTION_REJECT,
                    request.content_id,
                    short_id,
                    True,
                    "expired_race",
                )
                return CallbackOutcome(
                    action=ACTION_REJECT,
                    content_id=request.content_id,
                    authorized=True,
                )
            else:
                # Cập nhật tin nhắn ngay khi quyết định đã ghi; hủy job chỉ là dọn dẹp.
                self._defer_notification(
                    notifications,
                    lambda: self._notify_terminal(
                        decided,
                        now,
                        fallback_text=fallback_text,
                        approver=approver,
                    ),
                )
                # Đề phòng lần bấm ✅ trước đó lỗi giữa lượt và còn job chưa gửi.
                self._cancel_pinned_jobs(decided)
                self._log_callback(
                    ACTION_REJECT, request.content_id, short_id, True, "rejected"
                )
                return CallbackOutcome(
                    action=ACTION_REJECT,
                    content_id=request.content_id,
                    authorized=True,
                )
        # Tự duyệt đã ghi: xóa video đã hẹn **ngoài** khóa rồi mới hạ quyết định.
        self._execute_deletions(scan, now)
        with self._delegation_lock:
            current = self._store.get_request(short_id) or decided
            return self._reject_auto_approved_locked(
                current,
                decided_by,
                now,
                fallback_text=fallback_text,
                approver=approver,
                notifications=notifications,
                scan=scan,
            )

    def _reject_auto_approved_locked(
        self,
        request: ApprovalRequest,
        decided_by: int,
        now: float,
        *,
        fallback_text: str | None,
        approver: str | None,
        notifications: list[Callable[[], None]],
        scan: "_CancellationScan",
    ) -> CallbackOutcome:
        """Giám đốc ❌ một thẻ đã tự duyệt: hạ quyết định dựa trên ``scan`` đã xong.

        ``scan`` đã hủy job cục bộ trong khóa và xóa video đã hẹn **ngoài** khóa. Job
        ``sending``/``sent`` không hủy được (sát giờ, thiếu scope xóa, lỗi tạm thời) thì
        giữ nguyên ``approved`` và trả lời trung thực — không bao giờ ghi từ chối khi
        video vẫn có thể lên.
        """
        logger = logging.getLogger(__name__)
        short_id = request.short_id
        cancelled = scan.cancelled
        if scan.delete_failures or scan.published or scan.unresolved:
            if scan.delete_failures:
                text = self._delete_failure_text(request, scan)
                outcome = "delete_failed"
            elif scan.published:
                # Giữ nguyên câu cũ khi không bật lịch đăng: hành vi không đổi.
                if self._schedule is None:
                    text = (
                        f"Yêu cầu {request.content_id} đã được đăng hoặc đang gửi;"
                        " không thể từ chối nữa."
                    )
                else:
                    text = (
                        f"Yêu cầu {request.content_id} đã được đăng, đang gửi hoặc"
                        " đã hẹn giờ; không thể từ chối nữa."
                    )
                outcome = "already_published"
            else:
                text = (
                    f"Chưa hủy được job chờ đăng của {request.content_id};"
                    " bấm ❌ lại sau."
                )
                outcome = "cancel_failed"
            self._defer_notification(
                notifications,
                lambda: self._reply_to_request(request, text),
            )
            self._log_callback(
                ACTION_REJECT, request.content_id, short_id, True, outcome
            )
            return CallbackOutcome(
                action=ACTION_REJECT,
                content_id=request.content_id,
                authorized=True,
            )
        rejected = self._store.reject_auto_approval(
            short_id, decided_by, now
        )
        if rejected is None or rejected.state != "rejected":
            self._defer_notification(
                notifications,
                lambda: self._report_raced_decision(
                    request, rejected, now, fallback_text
                ),
            )
            self._log_callback(
                ACTION_REJECT, request.content_id, short_id, True, "expired_race"
            )
            return CallbackOutcome(
                action=ACTION_REJECT,
                content_id=request.content_id,
                authorized=True,
            )
        for account in cancelled:
            try:
                self._store.mark_job_notified(short_id, account, now)
            except sqlite3.Error:
                logger.warning(
                    "Không ghi được mốc báo link của %s; bỏ qua", short_id
                )
        self._settle_if_done(short_id, now)
        # Ghi đè cả dòng "Tự duyệt" đã có: quyết định sau cùng là của Giám đốc.
        self._defer_notification(
            notifications,
            lambda: self._notify_terminal(
                rejected,
                now,
                fallback_text=fallback_text,
                approver=approver,
                force=True,
            ),
        )
        logger.info(
            "Giám đốc từ chối tự duyệt %s content=%s; đã hủy %d job",
            request.kind,
            request.content_id,
            len(cancelled),
        )
        self._log_callback(
            ACTION_REJECT, request.content_id, short_id, True, "rejected"
        )
        return CallbackOutcome(
            action=ACTION_REJECT, content_id=request.content_id, authorized=True
        )

    # ------------------------------------------------------------------ lịch đăng (T075)

    def _supports_schedule(self, account: str) -> bool:
        """Tài khoản đích có nền tảng hẹn giờ (và xóa được video đã hẹn) hay không."""
        queue = self._queues.get(account)
        return queue is not None and queue.can_publish_scheduled

    def _is_x_intent(self, account: str) -> bool:
        return account == self._settings.x_intent_target and account in self._queues

    def _next_publish_slot(self, now: float) -> float | None:
        """Khung giờ trống gần nhất, tính cả các job đã xếp/đã hẹn của mọi hàng đợi."""
        schedule = self._schedule
        if schedule is None:
            return None
        occupied: list[float] = []
        for queue in {id(queue): queue for queue in self._queues.values()}.values():
            try:
                jobs = queue.list_jobs()
            except sqlite3.Error:
                continue
            occupied.extend(
                job.publish_at
                for job in jobs
                if job.publish_at is not None
                and job.state in (State.QUEUED, State.SENDING, State.SENT)
            )
            occupied.extend(
                job.run_at for job in jobs
                if self._is_x_intent(job.account) and job.publish_at is None
                and job.state in (State.QUEUED, State.SENDING)
                and job.run_at > now
            )
            # Video **đăng ngay** (không có publish_at) vừa lên cũng tính vào khoảng
            # cách tối thiểu: 3 giờ áp cho mọi video, không chỉ video hẹn giờ.
            occupied.extend(
                job.updated_at
                for job in jobs
                if job.publish_at is None
                and job.state is State.SENT
                and now - job.updated_at < MIN_GAP_SECONDS
            )
        return schedule.next_slot(now, occupied)

    def _schedule_note(
        self, now: float, targets: Iterable[str] | None
    ) -> str | None:
        """Dòng "Lên lúc …" cho tin duyệt; ``None`` khi không có tài khoản hẹn giờ."""
        schedule = self._schedule
        if schedule is None or targets is None:
            return None
        names = list(targets)
        scheduled = [name for name in names if self._supports_schedule(name)]
        has_x = any(self._is_x_intent(name) for name in names)
        if not scheduled and not has_x:
            return None
        slot = self._next_publish_slot(now)
        when = schedule.describe(slot) if slot is not None else "khung trống gần nhất sau khi duyệt (giờ VN)"
        notes = []
        if scheduled:
            label = "Lên lúc" if len(scheduled) == len(names) else "YouTube lên lúc"
            notes.append(f"{label}: {when}")
        if has_x:
            notes.append(f"X: link đăng lúc {when}")
        return "\n".join(notes)

    def _choose_publish_slot(
        self, now: float, accounts: Iterable[str]
    ) -> tuple[float | None, bool]:
        """Khung giờ dùng cho lượt ✅; ``(None, True)`` khi hết khung trong tầm nhìn.

        Chỉ chọn khung khi có ít nhất một tài khoản đích thuộc nền tảng hẹn giờ; tài
        khoản khác (Telegram) vẫn đăng ngay như cũ.
        """
        if self._schedule is None:
            return None, False
        if not any(self._supports_schedule(account) or self._is_x_intent(account) for account in accounts):
            return None, False
        slot = self._next_publish_slot(now)
        if slot is None:
            return None, True
        return slot, False

    def _scheduled_status(
        self,
        request: "ApprovalRequest",
        accounts: Iterable[str] | None = None,
    ) -> str:
        """Đuôi dòng trạng thái nêu giờ đăng đã xếp, nếu có job đang hẹn giờ."""
        schedule = self._schedule
        if schedule is None:
            return ""
        names = list(accounts) if accounts is not None else list(request.targets or ())
        youtube_moments: list[float] = []
        x_moments: list[float] = []
        for account in names:
            queue = self._queues.get(account)
            if queue is None:
                continue
            try:
                job = queue.get(request.content_id, account)
            except sqlite3.Error:
                continue
            if job is None or job.state not in (State.QUEUED, State.SENDING, State.SENT):
                continue
            if job.publish_at is not None:
                youtube_moments.append(job.publish_at)
            elif self._is_x_intent(account):
                x_moments.append(job.run_at)
        notes = []
        if youtube_moments:
            label = "Lên lúc" if len(youtube_moments) == len(names) else "YouTube lên lúc"
            notes.append(f"{label} {schedule.describe(min(youtube_moments))}")
        if x_moments:
            notes.append(f"X: link đăng lúc {schedule.describe(min(x_moments))}")
        return "".join(f" · {note}" for note in notes)

    def _cancel_scheduled_flow(
        self,
        request: ApprovalRequest,
        actor_id: int,
        now: float,
        callback_id: object,
        *,
        fallback_text: str | None,
        notifications: list[Callable[[], None]],
    ) -> CallbackOutcome:
        """Nút 🛑 Hủy hẹn giờ: quét trong khóa, xóa ngoài khóa, quyết định trong khóa."""
        del actor_id  # chỉ Giám đốc bấm được; đã kiểm ở ``_handle_callback``
        short_id = request.short_id
        with self._delegation_lock:
            fresh = self._store.get_request(short_id) or request
            if fresh.kind != KIND_PACKAGE or fresh.state != "approved":
                self._defer_notification(
                    notifications,
                    lambda: self._answer(
                        callback_id,
                        f"Yêu cầu {fresh.content_id} không còn hẹn giờ để hủy.",
                    ),
                )
                self._log_callback(
                    ACTION_CANCEL,
                    fresh.content_id,
                    short_id,
                    True,
                    "not_scheduled",
                )
                return CallbackOutcome(
                    action=ACTION_CANCEL,
                    content_id=fresh.content_id,
                    authorized=True,
                )
            scan = self._scan_cancellations_locked(
                fresh, now, scheduled_only=True
            )
        # Trả lời callback trước lời gọi xóa (có thể tới 15 giây), ngoài khóa.
        self._answer(callback_id, PROCESSING_TEXT)
        # Xóa video đã hẹn là lời gọi mạng: chạy ngoài ``_delegation_lock``.
        self._execute_deletions(scan, now)
        with self._delegation_lock:
            current = self._store.get_request(short_id) or fresh
            return self._finish_scheduled_cancel_locked(
                current, scan, now, fallback_text, notifications
            )

    def _finish_scheduled_cancel_locked(
        self,
        request: ApprovalRequest,
        scan: "_CancellationScan",
        now: float,
        fallback_text: str | None,
        notifications: list[Callable[[], None]],
    ) -> CallbackOutcome:
        """Hạ kết quả nút 🛑 trong khóa: sổ + dòng trạng thái + trả lời trung thực.

        Không gọi Telegram ở đây: ``_edit_status``/``_reply_to_request``/gỡ nút đều đi
        qua ``_defer_notification`` và chỉ chạy sau khi nhả ``_delegation_lock``. Kết quả
        hỗn hợp được báo đủ: phần đã hủy vẫn ghi sổ và đổi dòng trạng thái, phần đã
        đăng/không xóa được nêu riêng — nhánh "đã đăng" không che mất lần xóa thành công.
        """
        logger = logging.getLogger(__name__)
        short_id = request.short_id
        notes: list[str] = []
        if scan.delete_failures:
            notes.append(self._delete_failure_text(request, scan))
        if scan.published:
            notes.append(
                "Đã đăng hoặc đã sát giờ nên không hủy: "
                + ", ".join(scan.published)
                + "."
            )
        if scan.unresolved:
            notes.append("Một phần chưa hủy được; bấm 🛑 lại sau.")
        note_text = " ".join(notes)
        if scan.cancelled:
            stamp = datetime.fromtimestamp(now, self._timezone).strftime("%H:%M")
            cancelled_x = any(self._is_x_intent(account) for account in scan.cancelled)
            cancelled_other = any(not self._is_x_intent(account) for account in scan.cancelled)
            if cancelled_x and cancelled_other:
                subject = "video không lên, link X không gửi"
            elif cancelled_x:
                subject = "link X không gửi"
            else:
                subject = "video không lên"
            status = f"🛑 Đã hủy hẹn giờ lúc {stamp} — {subject}"
            if notes:
                status += " (một phần)"
            self._store.set_status_text(short_id, status)
            keep_button = bool(scan.delete_failures or scan.unresolved)
            cancel_until = (
                self._scheduled_cancel_until(request, now) if keep_button else None
            )
            if not keep_button:
                self._store.clear_cancel_button(short_id)
            self._defer_notification(
                notifications,
                lambda: self._edit_status(
                    request,
                    status,
                    fallback_text=fallback_text,
                    cancel_until=cancel_until,
                ),
            )
            when = self._cancelled_slot_text(scan)
            detail = (
                "Video đã xóa khỏi YouTube, sẽ không lên."
                if scan.deletions
                else "Video chưa tải lên nên không có gì trên kênh."
            )
            if cancelled_x:
                if cancelled_other:
                    detail += " Link X chưa gửi và đã hủy."
                else:
                    detail = "Link X chưa gửi và đã hủy."
            reply = f"Đã hủy hẹn giờ của {request.content_id}{when}. {detail}"
            if note_text:
                reply += " " + note_text
            self._defer_notification(
                notifications, lambda: self._reply_to_request(request, reply)
            )
            for account in scan.cancelled:
                try:
                    self._store.mark_job_notified(short_id, account, now)
                except sqlite3.Error:
                    logger.warning(
                        "Không ghi được mốc báo link của %s; bỏ qua", short_id
                    )
            self._settle_if_done(short_id, now)
            outcome = "cancelled" if not notes else "cancelled_partial"
        elif scan.delete_failures:
            text = self._delete_failure_text(request, scan)
            self._defer_notification(
                notifications, lambda: self._reply_to_request(request, text)
            )
            outcome = "delete_failed"
        elif scan.published:
            self._defer_notification(
                notifications,
                lambda: self._reply_to_request(
                    request,
                    f"Video của {request.content_id} đã đăng hoặc đã sát giờ;"
                    " không hủy được nữa.",
                ),
            )
            self._clear_cancel_button(request, notifications)
            outcome = "already_published"
        elif scan.unresolved:
            self._defer_notification(
                notifications,
                lambda: self._reply_to_request(
                    request,
                    f"Chưa hủy được video đã hẹn của {request.content_id};"
                    " bấm 🛑 lại sau.",
                ),
            )
            outcome = "cancel_failed"
        else:
            self._defer_notification(
                notifications,
                lambda: self._reply_to_request(
                    request,
                    f"Không còn video nào đang hẹn giờ của {request.content_id}.",
                ),
            )
            self._clear_cancel_button(request, notifications)
            outcome = "nothing_to_cancel"
        self._log_callback(
            ACTION_CANCEL, request.content_id, short_id, True, outcome
        )
        return CallbackOutcome(
            action=ACTION_CANCEL, content_id=request.content_id, authorized=True
        )

    def _cancelled_slot_text(self, scan: "_CancellationScan") -> str:
        """Đuôi câu trả lời nêu giờ đăng đã bị hủy (nếu biết)."""
        schedule = self._schedule
        if schedule is None or not scan.deletions:
            return ""
        moment = min(item.publish_at for item in scan.deletions)
        return f", bỏ khung {schedule.describe(moment)}"

    def _has_future_scheduled_job(
        self, request: ApprovalRequest, now: float
    ) -> bool:
        """Yêu cầu còn job hẹn giờ sẽ lên trong tương lai (đã tải lên hay chưa).

        Job ``queued``/``sending`` có ``publish_at`` luôn được tính: nếu khung đã qua,
        ``publish_due`` sẽ dời sang khung kế tiếp trước khi tải lên. Job ``sent`` chỉ
        tính khi khung còn ở tương lai — khung đã qua nghĩa là video đã lên.
        """
        recorded = {job.account for job in self._store.jobs_for(request.short_id)}
        accounts = set(request.targets or ()) | recorded
        for account in accounts:
            queue = self._queues.get(account)
            if queue is None:
                continue
            try:
                job = queue.get(request.content_id, account)
            except sqlite3.Error:
                continue
            if job is None:
                continue
            if self._schedule is not None and self._is_x_intent(account) and job.publish_at is None:
                if job.state in (State.QUEUED, State.SENDING) and job.run_at > now:
                    return True
                continue
            if job.publish_at is None:
                continue
            if job.state in (State.QUEUED, State.SENDING):
                return True
            if job.state is State.SENT and job.publish_at > now:
                return True
        return False

    def _scheduled_cancel_until(
        self, request: ApprovalRequest, now: float
    ) -> float | None:
        """Mốc còn được phép hủy: ``publish_at`` sớm nhất của job đang chờ/hẹn giờ.

        Còn hiện nút 🛑 từ lúc xếp hàng (job ``queued``, chưa tải lên) tới trước giờ
        đăng; job ``sent`` chỉ còn dùng được khi còn xa vùng bảo vệ 5 phút, vì sát giờ
        thì xóa có thể gỡ một video đã công khai.
        """
        if request.kind != KIND_PACKAGE or request.state != "approved":
            return None
        moments: list[float] = []
        for account in request.targets or ():
            queue = self._queues.get(account)
            if queue is None:
                continue
            try:
                job = queue.get(request.content_id, account)
            except sqlite3.Error:
                continue
            if job is None:
                continue
            if self._is_x_intent(account) and job.publish_at is None:
                if self._schedule is not None and job.state is State.QUEUED and job.run_at > now:
                    moments.append(job.run_at)
                continue
            if job.publish_at is None:
                continue
            if job.state is State.SENT:
                if job.remote_id and job.publish_at - now >= PUBLISH_CANCEL_GUARD_SECONDS:
                    moments.append(job.publish_at)
                continue
            if job.state in (State.QUEUED, State.SENDING) and job.publish_at > now:
                moments.append(job.publish_at)
        return min(moments) if moments else None

    def _cancel_keyboard(
        self, request: ApprovalRequest
    ) -> list[list[dict[str, str]]]:
        """Nút 🛑 một dòng, chỉ còn trên tin khi video đang hẹn giờ ở tương lai."""
        return [
            [
                {
                    "text": CANCEL_BUTTON_TEXT,
                    "callback_data": callback_data(
                        ACTION_CANCEL, request.kind, request.short_id
                    ),
                }
            ]
        ]

    def _clear_cancel_button(
        self,
        request: ApprovalRequest,
        notifications: list[Callable[[], None]],
    ) -> None:
        """Bỏ nút 🛑 khỏi tin duyệt (ghi bền trước, gọi Telegram sau khi nhả khóa)."""
        self._store.clear_cancel_button(request.short_id)
        self._defer_notification(
            notifications, lambda: self._remove_status_keyboard(request)
        )

    def _remove_status_keyboard(self, request: ApprovalRequest) -> None:
        """Gỡ inline keyboard của tin duyệt; ném lỗi để nơi gọi quyết định thử lại."""
        if request.message_id is None:
            return
        try:
            message_id = int(request.message_id)
        except (TypeError, ValueError):
            return
        self._call(
            "editMessageReplyMarkup",
            {
                "chat_id": self._settings.chat_id,
                "message_id": message_id,
                "reply_markup": {"inline_keyboard": []},
            },
        )

    def _expire_cancel_buttons(self, now: float) -> None:
        """Gỡ nút 🛑 khi video đã tới giờ đăng (hoặc đã bị hủy ở đường khác)."""
        logger = logging.getLogger(__name__)
        for request in self._store.due_cancel_buttons(now):
            try:
                self._remove_status_keyboard(request)
            except TransientError:
                continue  # nhịp sau thử lại
            except PermanentError:
                logger.warning(
                    "Không gỡ được nút hủy hẹn giờ của %s; bỏ qua",
                    request.short_id,
                )
            self._store.clear_cancel_button(request.short_id)

    def _approve_with_schedule(
        self,
        queue: OpsQueue,
        content_id: str,
        account: str,
        approved_hash: str,
        now: float,
    ):
        """Xếp hàng lại một job (đường khôi phục), kèm khung giờ khi tài khoản hẹn giờ.

        Trả ``None`` khi đang bật lịch mà không còn khung trống: bên gọi giữ nguyên để
        lần sau thử lại, **không** đăng ngay để thay thế lịch đã hứa.
        """
        publish_at: float | None = None
        if self._schedule is not None and (self._supports_schedule(account) or self._is_x_intent(account)):
            # Khi khôi phục sau crash, dùng lại giờ của job cùng gói đã ghi trước đó.
            for other, other_queue in self._queues.items():
                if other == account or not (
                    self._is_x_intent(account) or self._is_x_intent(other)
                ):
                    continue
                try:
                    existing = other_queue.get(content_id, other)
                except sqlite3.Error:
                    logging.getLogger(__name__).warning(
                        "Không đọc được hàng đợi của %s khi khôi phục lịch; bỏ qua", other
                    )
                    continue
                if existing is not None and existing.approved_hash == approved_hash and existing.state in (State.QUEUED, State.SENDING, State.SENT):
                    candidate = existing.publish_at if self._supports_schedule(other) else (existing.run_at if self._is_x_intent(other) else None)
                    if candidate is not None and candidate > now:
                        publish_at = candidate
                        break
            if publish_at is None:
                publish_at = self._next_publish_slot(now)
            if publish_at is None:
                return None
        if publish_at is None:
            return queue.approve(content_id, account, approved_hash, now)
        if self._is_x_intent(account):
            return queue.approve(content_id, account, approved_hash, publish_at)
        return queue.approve(
            content_id, account, approved_hash, now, publish_at=publish_at
        )

    def _apply_approval(
        self,
        request: ApprovalRequest,
        approved_by: int,
        now: float,
        *,
        fallback_text: str | None = None,
        approver: str | None = None,
        delegated: Delegation | None = None,
        notifications: list[Callable[[], None]] | None = None,
    ) -> CallbackOutcome:
        """Ghi quyết định ✅ và xếp hàng gói; dùng chung cho nút bấm và tự duyệt.

        Tự duyệt đi qua đúng các chốt của nút bấm: kiểm hash gói tại thời điểm
        duyệt, so danh sách ``targets`` đã ghim, đòi mọi tài khoản có hàng đợi, rồi
        mới ghi quyết định và xếp hàng. Khác biệt duy nhất là gắn ``delegation_id``
        và ghi sổ trước khi sửa tin nhắn, để dòng trạng thái ghi rõ "Tự duyệt".
        Khi ``notifications`` được truyền (đường tự duyệt đang giữ khóa), các lời
        gọi Telegram được gom lại để gửi sau khi nhả khóa.
        """
        logger = logging.getLogger(__name__)
        short_id = request.short_id
        if request.kind == KIND_SCRIPT:
            # T033: duyệt kịch bản chỉ ghi quyết định; Dispatcher đọc rồi chuyển sang
            # bước dựng. Không xếp hàng đăng, không gọi publisher.
            decided, applied = self._decide_approval(
                short_id,
                approved_by,
                now,
                delegated,
                claims=(),
                notify_accounts=(),
            )
            if (
                decided is None
                or decided.state != "approved"
                or (delegated is not None and not applied)
            ):
                self._defer_notification(
                    notifications,
                    lambda: self._report_raced_decision(
                        request, decided, now, fallback_text
                    ),
                )
                self._log_callback(
                    ACTION_APPROVE,
                    request.content_id,
                    short_id,
                    True,
                    "expired_race",
                )
                return CallbackOutcome(
                    action=ACTION_APPROVE,
                    content_id=request.content_id,
                    authorized=True,
                )
            decided = self._mark_delegated(decided, delegated, now)
            if delegated is None:
                self._defer_notification(
                    notifications,
                    lambda: self._notify_terminal(
                        decided,
                        now,
                        fallback_text=fallback_text,
                        approver=approver,
                    ),
                )
            self._log_callback(
                ACTION_APPROVE,
                request.content_id,
                short_id,
                True,
                "approved_script",
            )
            return CallbackOutcome(
                action=ACTION_APPROVE,
                content_id=request.content_id,
                authorized=True,
            )

        accounts, current_hash = self._current_targets_and_hash(request)
        if request.kind == KIND_PACKAGE and (
            request.package_hash is None or current_hash != request.package_hash
        ):
            # Chỉ log content_id: không log đường dẫn kho hay nội dung gói.
            logger.warning(
                "Hash gói %s đã đổi sau khi gửi yêu cầu duyệt; chưa xếp hàng",
                request.content_id,
            )
            self._defer_notification(
                notifications,
                lambda: self._reply_to_request(
                    request,
                    f"Gói {request.content_id} đã thay đổi sau khi gửi yêu cầu"
                    " duyệt; chưa xếp hàng. Hãy gửi yêu cầu duyệt mới.",
                ),
            )
            self._log_callback(
                ACTION_APPROVE, request.content_id, short_id, True, "hash_changed"
            )
            return CallbackOutcome(
                action=ACTION_APPROVE,
                content_id=request.content_id,
                authorized=True,
            )
        if request.targets is None or accounts != request.targets:
            logger.warning(
                "Danh sách tài khoản đích của %s đã đổi sau khi gửi yêu cầu duyệt;"
                " chưa xếp hàng",
                request.content_id,
            )
            self._defer_notification(
                notifications,
                lambda: self._reply_to_request(
                    request,
                    f"Danh sách tài khoản đăng của {request.content_id} đã thay đổi"
                    " sau khi gửi yêu cầu duyệt; chưa xếp hàng."
                    " Hãy gửi yêu cầu duyệt mới.",
                ),
            )
            self._log_callback(
                ACTION_APPROVE,
                request.content_id,
                short_id,
                True,
                "targets_changed",
            )
            return CallbackOutcome(
                action=ACTION_APPROVE,
                content_id=request.content_id,
                authorized=True,
            )
        current = self._store.get_request(short_id) or request
        if current.state == "approved":
            # Đua thật: request còn ``pending`` lúc đọc nhưng người khác vừa duyệt
            # trong lúc kiểm hash/targets. Giữ quyết định đầu tiên, không xếp hàng
            # lại và không đổi ``run_at`` của job đã có. Gọi Telegram sau khi nhả
            # khóa như các thông báo khác của đường tự duyệt.
            self._defer_notification(
                notifications,
                lambda: self._reply_to_request(
                    current,
                    f"Yêu cầu {current.content_id} đã được duyệt trước đó.",
                ),
            )
            self._defer_notification(
                notifications,
                lambda: self._notify_terminal(
                    current, now, fallback_text=fallback_text
                ),
            )
            self._log_callback(
                ACTION_APPROVE,
                current.content_id,
                short_id,
                True,
                "already_approved",
            )
            return CallbackOutcome(
                action=ACTION_APPROVE,
                content_id=current.content_id,
                authorized=True,
            )
        unmapped = [account for account in accounts if account not in self._queues]
        if unmapped:
            logger.error(
                "Chưa cấu hình hàng đợi cho tài khoản đích: %s", ", ".join(unmapped)
            )
            self._defer_notification(
                notifications,
                lambda: self._reply_to_request(
                    request,
                    "Chưa cấu hình hàng đợi cho tài khoản đích: "
                    + ", ".join(unmapped)
                    + "; chưa xếp hàng.",
                ),
            )
            self._log_callback(
                ACTION_APPROVE,
                request.content_id,
                short_id,
                True,
                "unmapped_targets",
            )
            return CallbackOutcome(
                action=ACTION_APPROVE,
                content_id=request.content_id,
                authorized=True,
            )

        publish_at, slots_exhausted = self._choose_publish_slot(now, accounts)
        if slots_exhausted:
            # Không xếp hàng khi không còn khung: giữ yêu cầu ``pending`` để Giám đốc thử
            # lại sau, tuyệt đối không đăng ngay để thay thế lịch đã hứa.
            self._defer_notification(
                notifications,
                lambda: self._reply_to_request(
                    request,
                    f"Không còn khung giờ đăng trống trong"
                    f" {publish_slots.HORIZON_DAYS} ngày tới;"
                    f" yêu cầu {request.content_id} vẫn chờ duyệt.",
                ),
            )
            self._log_callback(
                ACTION_APPROVE,
                request.content_id,
                short_id,
                True,
                "no_publish_slot",
            )
            return CallbackOutcome(
                action=ACTION_APPROVE,
                content_id=request.content_id,
                authorized=True,
            )
        scheduled_accounts = {
            account for account in accounts if self._supports_schedule(account)
        }

        claims = tuple((account, current_hash) for account in accounts)
        approved: list[tuple[OpsQueue, str, Job | None]] = []
        decided: ApprovalRequest | None = None
        # Luôn ghi quyết định trước khi chạm hàng đợi. Với nút của Giám đốc, quyết
        # định này không có ``delegation_id``, nên tự duyệt chen ngang không thể
        # biến nó thành quyết định bị thu hồi rút; với tự duyệt, quyền sở hữu job
        # được ghi cùng giao dịch để khởi động lại vẫn khôi phục/hủy được.
        decided, applied = self._decide_approval(
            short_id,
            approved_by,
            now,
            delegated,
            claims=claims if delegated is not None else (),
            notify_accounts=accounts if delegated is not None else None,
        )
        if decided is None or decided.state != "approved" or (
            delegated is not None and not applied
        ):
            self._defer_notification(
                notifications,
                lambda: self._report_raced_decision(
                    request, decided, now, fallback_text
                ),
            )
            self._log_callback(
                ACTION_APPROVE,
                request.content_id,
                short_id,
                True,
                "expired_race",
            )
            return CallbackOutcome(
                action=ACTION_APPROVE,
                content_id=request.content_id,
                authorized=True,
            )
        try:
            for account in accounts:
                queue = self._queues[account]
                before = queue.get(request.content_id, account)
                try:
                    if publish_at is not None and self._is_x_intent(account):
                        job = queue.approve(request.content_id, account, current_hash, publish_at)
                    elif account in scheduled_accounts:
                        job = queue.approve(
                            request.content_id,
                            account,
                            current_hash,
                            now,
                            publish_at=publish_at,
                        )
                    else:
                        # Không hẹn giờ: giữ nguyên đúng lời gọi cũ (đăng ngay như trước).
                        job = queue.approve(
                            request.content_id, account, current_hash, now
                        )
                except Exception:
                    # Hàng đợi có thể đã ghi job rồi mới lỗi; đưa vào danh sách
                    # hoàn tác để không để lại job đăng sau khi xếp hàng thất bại.
                    approved.append((queue, account, before))
                    raise
                approved.append((queue, account, before))
                if (
                    delegated is not None
                    or request.delegation_id is not None
                    or _click_creates_job(before)
                ):
                    # Quyết định tự duyệt sở hữu job nó vừa chạm, kể cả khi job đã
                    # có sẵn: lượt quét thu hồi sau đó phải tìm thấy đúng job này.
                    # Nút của Giám đốc chỉ nhận job do lần bấm này tạo, để ❌ không
                    # hủy job mà yêu cầu khác đã xếp trước.
                    self._store.record_job(
                        short_id=short_id,
                        content_id=request.content_id,
                        account=account,
                        approved_hash=job.approved_hash,
                        run_at=job.run_at,
                        created_at=now,
                        publish_at=job.publish_at,
                    )
        except Exception:
            # Hoàn tác các job do lượt này chạm để ❌ sau đó không còn gì để đăng.
            # Nút của Giám đốc chỉ hủy job do lần bấm này tạo (job đã có sẵn của
            # yêu cầu khác được giữ); đường tự duyệt đã ghi quyền sở hữu nên hủy
            # mọi job chưa gửi mà lượt này vừa đặt hash/run_at.
            cancel_failed = False
            for queue, account, before in approved:
                if delegated is None:
                    if not _click_creates_job(before):
                        continue
                elif before is not None and before.state in (
                    State.SENDING,
                    State.SENT,
                ):
                    continue
                try:
                    cancelled_job = queue.cancel(request.content_id, account)
                except Exception:
                    cancel_failed = True
                    logger.error(
                        "Không hủy được job %s/%s sau lỗi xếp hàng",
                        request.content_id,
                        account,
                    )
                    continue
                if cancelled_job is None:
                    # Job vừa đổi trạng thái giữa approve và cancel: còn
                    # queued/failed nghĩa là chưa dọn được, không được mở lại.
                    try:
                        after = queue.get(request.content_id, account)
                    except Exception:
                        cancel_failed = True
                        continue
                    if after is not None and after.state in (
                        State.QUEUED,
                        State.FAILED,
                    ):
                        cancel_failed = True
            if delegated is not None:
                if cancel_failed:
                    # Còn job chưa hủy được: giữ yêu cầu ``approved`` để bước quét
                    # tiếp tục hủy, tuyệt đối không mở lại ``pending`` khi job vẫn
                    # còn trong hàng đợi.
                    logger.error(
                        "Giữ tự duyệt %s vì chưa hủy hết job; bước quét sẽ thử lại",
                        short_id,
                    )
                else:
                    self._store.reopen_auto_approval(short_id)
            else:
                self._store.reopen_manual_approval(short_id)
            # Không log chi tiết: lỗi SQLite có thể chứa đường dẫn nội bộ.
            logger.error(
                "Không xếp hàng được %s; đã hủy các job vừa tạo", request.content_id
            )
            if delegated is None:
                self._defer_notification(
                    notifications,
                    lambda: self._reply_to_request(
                        request, "Lỗi khi xếp hàng đăng; thử bấm lại sau."
                    ),
                )
            self._log_callback(
                ACTION_APPROVE, request.content_id, short_id, True, "queue_error"
            )
            return CallbackOutcome(
                action=ACTION_APPROVE,
                content_id=request.content_id,
                authorized=True,
            )

        if decided is None or decided.state != "approved":
            # Yêu cầu vừa bị Dispatcher đánh dấu hết hiệu lực trong lúc xếp hàng:
            # hủy các job do lượt này tạo, không để lại job đăng nào. Job đã có sẵn
            # từ trước (kể cả job của yêu cầu khác) được giữ nguyên.
            for queue, account, before in approved:
                if not _click_creates_job(before):
                    continue
                try:
                    queue.cancel(request.content_id, account)
                except Exception:
                    logger.error(
                        "Không hủy được job %s/%s sau khi yêu cầu hết hiệu lực",
                        request.content_id,
                        account,
                    )
            self._defer_notification(
                notifications,
                lambda: self._report_raced_decision(
                    request, decided, now, fallback_text
                ),
            )
            self._log_callback(
                ACTION_APPROVE,
                request.content_id,
                short_id,
                True,
                "expired_race",
            )
            return CallbackOutcome(
                action=ACTION_APPROVE,
                content_id=request.content_id,
                authorized=True,
            )
        decided = self._mark_delegated(decided, delegated, now)
        if delegated is None:
            self._defer_notification(
                notifications,
                lambda: self._notify_terminal(
                    decided,
                    now,
                    accounts=accounts,
                    fallback_text=fallback_text,
                    approver=approver,
                ),
            )
        self._log_callback(
            ACTION_APPROVE, request.content_id, short_id, True, "approved"
        )
        return CallbackOutcome(
            action=ACTION_APPROVE,
            content_id=request.content_id,
            authorized=True,
            accounts=accounts,
        )

    def _decide_approval(
        self,
        short_id: str,
        approved_by: int,
        now: float,
        delegation: Delegation | None,
        *,
        claims: Iterable[tuple[str, str]] = (),
        notify_accounts: Iterable[str] | None = None,
    ) -> tuple[ApprovalRequest | None, bool]:
        """Ghi ✅ và cho biết quyết định có thực sự được ghi bởi lượt này không.

        Khi tự duyệt, điều kiện ủy quyền còn hiệu lực nằm trong cùng UPDATE; một
        cú bấm của Giám đốc chen trước làm UPDATE không đổi dòng nào, nên không
        được ghi sổ ``auto_approved`` cho quyết định của người khác. ``claims`` là
        quyền sở hữu job được ghi cùng giao dịch với quyết định.
        """
        if delegation is None:
            decided = self._store.decide(
                short_id, "approved", approved_by, now
            )
            return decided, decided is not None and decided.state == "approved"
        return self._store.decide_auto(
            short_id,
            delegation.id,
            approved_by,
            now,
            claims=claims,
            notify_accounts=notify_accounts,
        )

    @staticmethod
    def _defer_notification(
        notifications: list[Callable[[], None]] | None,
        action: Callable[[], None],
    ) -> None:
        """Chạy ngay khi không giữ khóa, hoặc gom lại để gửi sau khi nhả khóa."""
        if notifications is None:
            action()
        else:
            notifications.append(action)

    def _mark_delegated(
        self,
        decided: ApprovalRequest,
        delegation: Delegation | None,
        now: float,
    ) -> ApprovalRequest:
        """Gắn dấu tự duyệt và ghi sổ ngay sau khi quyết định đã ghi thành công."""
        if delegation is None:
            return decided
        try:
            self._store.record_delegation_event(
                at=now,
                event=DELEGATION_AUTO_APPROVED,
                delegation_id=delegation.id,
                content_id=decided.content_id,
                short_id=decided.short_id,
                kind=decided.kind,
                actor_id=delegation.granted_by,
                detail=f"limit={delegation.max_videos_per_day}/ngày",
            )
        except sqlite3.Error:
            logging.getLogger(__name__).warning(
                "Không ghi được sổ tự duyệt của %s; quyết định vẫn được giữ",
                decided.short_id,
            )
            return decided
        logging.getLogger(__name__).info(
            "Tự duyệt %s content=%s delegation=%s",
            decided.kind,
            decided.content_id,
            delegation.id,
        )
        return self._store.get_request(decided.short_id) or decided

    def _notify_terminal(
        self,
        request: ApprovalRequest,
        now: float,
        *,
        accounts: Iterable[str] | None = None,
        fallback_text: str | None = None,
        approver: str | None = None,
        force: bool = False,
    ) -> bool:
        """Sửa tin nhắn nút thành trạng thái cuối và trả lời trong đúng topic.

        Mỗi yêu cầu chỉ nhận một dòng trạng thái (``status_text``); bấm lại hoặc
        Dispatcher expire lần nữa không sửa/gửi lặp. ``force`` ghi đè dòng trạng
        thái đã có, dùng khi quyết định sau cùng của Giám đốc phải thay dòng cũ
        (ví dụ ❌ lên thẻ vừa được tự duyệt). Lỗi Bot API chỉ ghi log, không bao
        giờ làm hỏng quyết định đã ghi trong SQLite. Trả ``True`` khi không còn
        việc phải làm (đã báo xong hoặc không có thẻ), ``False`` khi còn lỗi.
        """
        with self._notify_lock:
            fresh = self._store.get_request(request.short_id) or request
            if fresh.message_id is None or (
                fresh.status_text is not None and not force
            ):
                return True
            status = self._status_line(
                fresh, now, accounts=accounts, approver=approver
            )
            if not status:
                return True
            edited = self._edit_status(
                fresh,
                status,
                fallback_text=fallback_text,
                cancel_until=self._scheduled_cancel_until(fresh, now),
            )
            replied = self._reply_to_request(fresh, status)
            self._store.set_status_text(fresh.short_id, status)
            if self._unpin_message(fresh.message_id) is _PinOutcome.TRANSIENT:
                try:
                    self._store.add_pending_unpin(
                        fresh.message_id,
                        retry_at=now + UNPIN_RETRY_BASE_SECONDS,
                    )
                except sqlite3.Error:
                    logging.getLogger(__name__).warning(
                        "Không ghi được tin duyệt chờ bỏ ghim; bỏ qua"
                    )
            return edited and replied

    def _report_raced_decision(
        self,
        request: ApprovalRequest,
        decided: ApprovalRequest | None,
        now: float,
        fallback_text: str | None,
    ) -> None:
        """Quyết định không ghi được vì trạng thái vừa đổi: báo đúng trạng thái mới."""
        if decided is None:
            self._reply_to_request(
                request, "Yêu cầu đã thay đổi; hãy xem yêu cầu duyệt mới nhất."
            )
            return
        if decided.state == "approved":
            # Người khác vừa duyệt trước; nói rõ để người bấm sau không tưởng
            # mình đã duyệt. Không hủy job: quyết định đầu tiên đã xếp hàng.
            self._reply_to_request(
                request,
                f"Yêu cầu {request.content_id} đã được duyệt trước đó.",
            )
        self._notify_terminal(decided, now, fallback_text=fallback_text)

    @staticmethod
    def _expired_status(request: ApprovalRequest) -> str:
        """Câu trả lời cho yêu cầu đã hết hiệu lực, theo đúng lý do."""
        if request.expire_reason == EXPIRE_REASON_DIRECTOR_RESEND:
            return RESENT_STATUS
        if request.expire_reason == EXPIRE_REASON_DELEGATION:
            return DELEGATION_WITHDRAWN_STATUS
        return REPLACED_STATUS

    def _status_line(
        self,
        request: ApprovalRequest,
        now: float,
        *,
        accounts: Iterable[str] | None = None,
        approver: str | None = None,
    ) -> str:
        if request.state == "expired":
            return self._expired_status(request)
        stamp = datetime.fromtimestamp(
            request.decided_at if request.decided_at is not None else now,
            self._timezone,
        ).strftime("%H:%M")
        if request.state == "approved" and request.auto_approved:
            if request.kind == KIND_SCRIPT:
                return (
                    f"🤖 Tự duyệt theo ủy quyền lúc {stamp}"
                    " — kịch bản (Giám đốc đã ủy quyền)"
                )
            count = (
                len(tuple(accounts))
                if accounts is not None
                else len(request.targets or ())
            )
            return (
                f"🤖 Tự duyệt theo ủy quyền lúc {stamp}"
                f" — {count} tài khoản xếp hàng (Giám đốc đã ủy quyền)"
                + self._scheduled_status(request, accounts)
            )
        actor = approver or _decided_by_label(request)
        suffix = f" ({actor})" if actor else ""
        if request.state == "approved":
            if request.kind == KIND_SCRIPT:
                return f"✅ Đã duyệt kịch bản lúc {stamp}{suffix}"
            count = (
                len(tuple(accounts))
                if accounts is not None
                else len(request.targets or ())
            )
            return (
                f"✅ Đã duyệt lúc {stamp}{suffix} — {count} tài khoản xếp hàng"
                + self._scheduled_status(request, accounts)
            )
        if request.state == "rejected":
            return f"❌ Đã từ chối lúc {stamp}{suffix}"
        return ""

    def _edit_status(
        self,
        request: ApprovalRequest,
        status: str,
        *,
        fallback_text: str | None = None,
        strict: bool = False,
        cancel_until: float | None = None,
    ) -> bool:
        """Thay tin nhắn bằng nội dung cũ + dòng trạng thái; chỉ giữ nút 🛑 khi còn hẹn."""
        if request.message_id is None:
            return False
        try:
            message_id = int(request.message_id)
        except (TypeError, ValueError):
            return False
        base_text = request.message_text or fallback_text
        keyboard = (
            self._cancel_keyboard(request) if cancel_until is not None else []
        )
        params: dict[str, object] = {
            "chat_id": self._settings.chat_id,
            "message_id": message_id,
            "reply_markup": {"inline_keyboard": keyboard},
        }
        method = "editMessageReplyMarkup"
        if base_text:
            params["text"] = _append_status(base_text, status)
            params["disable_web_page_preview"] = True
            method = "editMessageText"
        try:
            self._call(method, params)
        except (TransientError, PermanentError):
            if strict:
                raise
            # Không log chat id/message id/nội dung: chỉ đủ để lần theo yêu cầu.
            logging.getLogger(__name__).warning(
                "Không sửa được tin nhắn duyệt %s; quyết định vẫn được ghi",
                request.short_id,
            )
            return False
        if cancel_until is not None:
            self._store.set_cancel_button(request.short_id, cancel_until)
        else:
            self._store.clear_cancel_button(request.short_id)
        return True

    def _reply_to_request(
        self, request: ApprovalRequest, text: str, *, strict: bool = False
    ) -> bool:
        """Gửi một dòng ngắn vào đúng topic, trả lời tin nhắn duyệt (best effort)."""
        if request.message_id is None:
            return False
        try:
            message_id = int(request.message_id)
        except (TypeError, ValueError):
            return False
        try:
            self._call_with_reply_fallback(
                "sendMessage",
                {
                    "chat_id": self._settings.chat_id,
                    "message_thread_id": self._settings.message_thread_id,
                    "text": text,
                    "disable_web_page_preview": True,
                    "reply_parameters": {"message_id": message_id},
                },
                what="gửi dòng trạng thái duyệt",
            )
        except (TransientError, PermanentError):
            if strict:
                raise
            logging.getLogger(__name__).warning(
                "Không gửi được dòng trạng thái duyệt %s; bỏ qua",
                request.short_id,
            )
            return False
        return True

    def _log_callback(
        self,
        action: str | None,
        content_id: str | None,
        short_id: str | None,
        authorized: bool,
        outcome: str,
    ) -> None:
        """Một dòng INFO mỗi callback, đủ để đối chiếu server check với SQLite."""
        logging.getLogger(__name__).info(
            "Callback duyệt action=%s content=%s short_id=%s authorized=%s outcome=%s",
            action or "-",
            content_id or "-",
            short_id or "-",
            "yes" if authorized else "no",
            outcome,
        )

    def _ensure_package_hash(
        self,
        content_id: str,
        pinned_hash: str,
        manifest: Mapping[str, Any],
        video_relpath: str,
        video_bytes: bytes,
    ) -> None:
        """Tính lại hash ngay trước khi tải, dùng chính digest của byte đã đọc.

        Nhờ lấy digest video từ ``video_bytes`` trong bộ nhớ, hash tính lại khớp hash
        đã chốt khi và chỉ khi byte sắp tải lên là byte thuộc hash đó; file khác trong
        gói đổi giữa lúc đọc và lúc tải cũng bị phát hiện.
        """
        current = package.package_hash_with_bytes(
            self._root,
            content_id,
            _declared_files(manifest),
            video_relpath,
            video_bytes,
        )
        if current != pinned_hash:
            raise package.PackageError(
                f"Gói {content_id} đã thay đổi trong lúc gửi yêu cầu duyệt;"
                " chưa gửi yêu cầu duyệt"
            )

    def _thread_root_message_id(self, content_id: str) -> str | None:
        """Id tin gốc của video trong topic phòng ban, khi nơi gọi bật tra cứu.

        T055: chỉ nối chuỗi khi cả phòng ban dùng chung một topic và nơi gọi đã xác
        nhận topic đó trùng topic duyệt; lỗi tra cứu không bao giờ chặn gửi duyệt.
        """
        if self._thread_root is None:
            return None
        try:
            value = self._thread_root(content_id)
        except Exception:
            return None
        if not isinstance(value, str):
            return None
        text = value.strip()
        if not text.isascii() or not text.isdigit() or int(text) <= 0:
            return None
        return text

    def _send_video(
        self,
        content_id: str,
        video_bytes: bytes,
        package_hash: str,
        manifest: Mapping[str, Any],
        *,
        reply_to: str | None = None,
    ) -> str:
        """Tải ``video_bytes`` lên đúng chat/topic bằng multipart; trả message_id.

        Không gắn nút và không dùng ``reply_markup``: tin video chỉ để Giám đốc xem
        trước khi bấm nút ở tin nhắn duyệt bên dưới. ``reply_to`` (T055) nối video vào
        tin gốc của chuỗi phòng ban khi cả phòng ban dùng chung một topic; tin gốc đã
        bị xóa thì vẫn gửi.
        """
        fields: dict[str, object] = {
            "chat_id": self._settings.chat_id,
            "message_thread_id": self._settings.message_thread_id,
            "caption": _video_caption(manifest, content_id, package_hash),
            "supports_streaming": True,
        }
        if reply_to is not None:
            fields["reply_parameters"] = json.dumps(
                {
                    "message_id": int(reply_to),
                    "allow_sending_without_reply": True,
                }
            )
        try:
            data = _post_bot_api_multipart(
                self._api_base,
                self._token,
                "sendVideo",
                fields,
                {"video": (VIDEO_BASENAME, video_bytes, VIDEO_MIME_TYPE)},
                video_upload_timeout(
                    self._settings.video_upload_timeout_seconds, len(video_bytes)
                ),
                self._transport,
            )
        except PermanentError as exc:
            if "reply_parameters" not in fields or not _missing_reply_target(exc):
                raise
            # Tin gốc lạc topic: tải lại video không kèm trả lời, đúng một lần.
            fields.pop("reply_parameters", None)
            logging.getLogger(__name__).warning(
                "Không gửi được video duyệt vào chuỗi; gửi lại không kèm trả lời"
            )
            data = _post_bot_api_multipart(
                self._api_base,
                self._token,
                "sendVideo",
                fields,
                {"video": (VIDEO_BASENAME, video_bytes, VIDEO_MIME_TYPE)},
                video_upload_timeout(
                    self._settings.video_upload_timeout_seconds, len(video_bytes)
                ),
                self._transport,
            )
        result = data.get("result")
        message_id = result.get("message_id") if isinstance(result, dict) else None
        if message_id is None:
            raise PermanentError("Telegram trả về ok nhưng thiếu message_id")
        return str(message_id)

    def _request_requires_video(self, request: ApprovalRequest) -> bool:
        """Yêu cầu gói cần video nhưng được tạo trước khi có phần xem video.

        Đọc manifest hiện tại (hash đã chốt nghĩa là nội dung không đổi) và danh sách
        đích đã ghim; manifest không đọc được thì không coi là thiếu video để nhánh
        kiểm hash hiện có từ chối như cũ.
        """
        if request.kind != KIND_PACKAGE or request.video_message_id is not None:
            return False
        if targets_need_video_preview(request.targets):
            return True
        try:
            manifest = package.read_manifest(self._root, request.content_id)
        except package.PackageError:
            return False
        return package_requires_video_preview(manifest)

    def _current_targets_and_hash(
        self, request: ApprovalRequest
    ) -> tuple[tuple[str, ...], str | None]:
        """Đọc tài khoản đích và hash hiện tại của gói tại đúng lúc bấm ✅.

        Hash hiện tại được so với ``request.package_hash`` đã chốt lúc gửi yêu cầu, và
        danh sách đích được so với ``request.targets``; gói không đọc được trả rỗng
        (coi như lệch) để không xếp hàng. ``kind`` khác ``package`` (ví dụ ``script``
        của T033) trả rỗng cho tới khi loại đó có cách xếp hàng riêng.
        """
        if request.kind != KIND_PACKAGE:
            return (), None
        try:
            manifest = package.read_manifest(self._root, request.content_id)
        except package.PackageError:
            logging.getLogger(__name__).warning(
                "Không đọc được manifest của %s; chưa xếp hàng", request.content_id
            )
            return (), None
        current_hash = package.current_hash_of(request.content_id, self._root)
        return _manifest_targets(manifest), current_hash

    def _cancel_pinned_jobs(self, request: ApprovalRequest) -> None:
        """Hủy job chưa gửi do chính yêu cầu này xếp hàng (khi ❌).

        Chỉ hủy khi hàng đợi vẫn còn đúng job mà lần ✅ của yêu cầu này đã tạo: trạng
        thái chưa gửi và danh tính ``(approved_hash, run_at)`` còn khớp. Yêu cầu chưa
        từng xếp hàng gì thì không hủy gì; job đã được yêu cầu khác duyệt lại sau đó
        (hoặc job của yêu cầu khác) không bị đụng tới.
        """
        for recorded in self._store.jobs_for(request.short_id):
            queue = self._queues.get(recorded.account)
            if queue is None:
                continue
            try:
                current = queue.get(recorded.content_id, recorded.account)
                if current is None or not _is_recorded_job(current, recorded):
                    continue
                queue.cancel(recorded.content_id, recorded.account)
            except Exception:
                logging.getLogger(__name__).error(
                    "Không hủy được job %s/%s khi từ chối",
                    recorded.content_id,
                    recorded.account,
                )

    def _create_pending(
        self,
        kind: str,
        content_id: str,
        created_at: float,
        package_hash: str | None,
        targets: tuple[str, ...] | None,
    ) -> str:
        for _ in range(5):
            short_id = secrets.token_urlsafe(_SHORT_ID_BYTES)
            if not _SHORT_ID_RE.fullmatch(short_id):
                continue
            try:
                self._store.create_request(
                    short_id=short_id,
                    kind=kind,
                    content_id=content_id,
                    created_at=created_at,
                    package_hash=package_hash,
                    targets=targets,
                )
            except sqlite3.IntegrityError:
                continue
            return short_id
        raise RuntimeError("không sinh được mã duyệt ngắn không trùng")

    def _from_request_message(
        self, callback: Mapping[str, Any], request: ApprovalRequest
    ) -> bool:
        """Callback phải đến từ đúng tin nhắn duyệt trong topic ``#duyệt``."""
        message = callback.get("message")
        if not isinstance(message, Mapping):
            return False
        thread_id = message.get("message_thread_id")
        if isinstance(thread_id, bool) or not isinstance(thread_id, int):
            return False
        if thread_id != self._settings.message_thread_id:
            return False
        message_id = message.get("message_id")
        if isinstance(message_id, bool) or not isinstance(message_id, int):
            return False
        return request.message_id is not None and str(message_id) == request.message_id

    def _pin_message(self, message_id: str | None) -> None:
        """Ghim tin nhắn duyệt mới; thiếu quyền chỉ ghi WARNING, không chặn gửi."""
        self._set_pin(message_id, pinned=True)

    def _unpin_message(
        self, message_id: str | None, *, log_failure: bool = True
    ) -> _PinOutcome:
        """Bỏ ghim khi yêu cầu có kết quả cuối; trả lỗi tạm thời để nhịp sau thử lại."""
        return self._set_pin(
            message_id, pinned=False, log_failure=log_failure
        )

    def _set_pin(
        self,
        message_id: str | None,
        *,
        pinned: bool,
        log_failure: bool = True,
    ) -> _PinOutcome:
        if message_id is None:
            return _PinOutcome.DONE
        try:
            numeric_id = int(message_id)
        except (TypeError, ValueError):
            return _PinOutcome.DONE
        params: dict[str, object] = {
            "chat_id": self._settings.chat_id,
            "message_id": numeric_id,
        }
        if pinned:
            params["disable_notification"] = True
        try:
            self._call(
                "pinChatMessage" if pinned else "unpinChatMessage", params
            )
        except TransientError as exc:
            # Bot thường thiếu quyền "Pin messages"; việc ghim chỉ là tiện ích.
            if log_failure:
                logging.getLogger(__name__).warning(
                    "Không %s được tin nhắn duyệt; %s: %s",
                    "ghim" if pinned else "bỏ ghim",
                    "bỏ qua" if pinned else "sẽ thử lại",
                    _safe_reason(exc),
                )
            return _PinOutcome.DONE if pinned else _PinOutcome.TRANSIENT
        except PermanentError as exc:
            # Lỗi hẳn (thiếu quyền, tin đã bị xóa) không bao giờ tự khỏi: ghi một
            # WARNING đã che token và coi như xong, không thử lại mỗi nhịp.
            logging.getLogger(__name__).warning(
                "Không %s được tin nhắn duyệt; bỏ qua: %s",
                "ghim" if pinned else "bỏ ghim",
                _safe_reason(exc),
            )
            return _PinOutcome.DONE
        return _PinOutcome.DONE

    def _delete_message(self, message_id: str) -> None:
        """Xóa tin video mồ côi; lỗi mạng/API được bỏ qua, không che lỗi gốc."""
        try:
            self._call(
                "deleteMessage",
                {
                    "chat_id": self._settings.chat_id,
                    "message_id": int(message_id),
                },
            )
        except Exception:
            logging.getLogger(__name__).warning(
                "Không xóa được tin video mồ côi %s; bỏ qua", message_id
            )

    def _answer(self, callback_id: object, text: str) -> None:
        if not isinstance(callback_id, str) or not callback_id:
            return
        try:
            self._call(
                "answerCallbackQuery",
                {"callback_query_id": callback_id, "text": text},
            )
        except (TransientError, PermanentError):
            logging.getLogger(__name__).warning(
                "Không trả lời được callback duyệt; bỏ qua"
            )

    def _call(self, method: str, params: Mapping[str, object]) -> dict:
        return _post_bot_api(
            self._api_base,
            self._token,
            method,
            params,
            self._timeout,
            self._transport,
        )

    def _call_with_reply_fallback(
        self, method: str, params: Mapping[str, object], *, what: str
    ) -> dict:
        """Gọi Bot API; nếu trả lời vào chuỗi bị 400 thì gửi lại **một lần** không kèm.

        Chỉ thử lại khi Telegram trả **HTTP 400** với mô tả "message to be replied not
        found"/"thread not found" — tức là tin gốc không còn hoặc khác topic. Lỗi 400
        khác (sai chat, thiếu quyền), 413, 2xx nhưng ``ok:false`` hoặc không phải JSON
        thì **không** thử lại: gửi lặp tin duyệt/video còn tệ hơn lỗi gốc. Bỏ
        ``reply_parameters`` và gửi lại đúng một lần; phần nối chuỗi mất, nút duyệt
        thì không. Ghi WARNING không có chat/topic/token. Lỗi ở lần gửi lại được ném
        như cũ.
        """
        try:
            return self._call(method, params)
        except PermanentError as exc:
            if "reply_parameters" not in params or not _missing_reply_target(exc):
                raise
            retry = dict(params)
            retry.pop("reply_parameters", None)
            logging.getLogger(__name__).warning(
                "Không trả lời được chuỗi khi %s; gửi lại không kèm trả lời",
                what,
            )
            return self._call(method, retry)


def _process_timezone(name: str | None) -> ZoneInfo:
    """Múi giờ hiển thị trạng thái duyệt; mặc định ``Asia/Saigon``.

    Đọc ``REPORT_TIMEZONE`` khi nơi gọi không truyền tên; tên sai quay về mặc định để
    một biến môi trường hỏng không chặn việc cập nhật tin nhắn duyệt.
    """
    candidate = (name or os.environ.get(REPORT_TIMEZONE_ENV) or "").strip()
    if not candidate:
        candidate = DEFAULT_TIMEZONE
    try:
        return ZoneInfo(candidate)
    except (ZoneInfoNotFoundError, ValueError):
        logging.getLogger(__name__).warning(
            "REPORT_TIMEZONE không hợp lệ; dùng %s", DEFAULT_TIMEZONE
        )
        return ZoneInfo(DEFAULT_TIMEZONE)


def _published_lines(detail: object) -> list[str]:
    """Đọc các dòng link đã ghi trong ``detail`` của thông báo link."""
    if not isinstance(detail, str) or not detail:
        return []
    try:
        parsed = json.loads(detail)
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item) for item in parsed if isinstance(item, str) and item]


def _safe_reason(exc: BaseException, limit: int = 200) -> str:
    """Lý do lỗi Bot API một dòng, đã che token, cắt ngắn để log an toàn."""
    text = " ".join(str(exc).split())
    return text[:limit]


def _brand_guard_ok(manifest: Mapping[str, Any]) -> bool:
    """Brand Guard đạt: cờ ``passed`` thật và điểm không dưới ngưỡng.

    Thiếu ``threshold`` (manifest cũ) dùng ngưỡng 4 của dự án; điểm sai kiểu hoặc
    ngoài 1–5 là không đạt để fail closed.
    """
    guard = manifest.get("brand_guard")
    if not isinstance(guard, Mapping) or guard.get("passed") is not True:
        return False
    score = guard.get("score")
    if isinstance(score, bool) or not isinstance(score, int) or not 1 <= score <= 5:
        return False
    threshold = guard.get("threshold", 4)
    if isinstance(threshold, bool) or not isinstance(threshold, int):
        threshold = 4
    return score >= max(1, min(5, threshold))


def _manifest_red_flag(manifest: Mapping[str, Any]) -> bool:
    """Có cờ đỏ rõ ràng trong manifest thì không tự duyệt.

    Ngoài các khóa ``flags``/``red_flags``/``errors``, tiêu chí an toàn cho người thật
    bị model chấm không đạt cũng là cờ đỏ dù điểm tổng đủ ngưỡng.
    """
    for key in ("red_flags", "errors"):
        value = manifest.get(key)
        if isinstance(value, Mapping):
            if any(value.values()):
                return True
        elif isinstance(value, (list, tuple)) and value:
            return True
    flags = manifest.get("flags")
    if flags is True:
        return True
    if isinstance(flags, Mapping) and any(flags.values()):
        return True
    guard = manifest.get("brand_guard")
    if isinstance(guard, Mapping):
        reasons = guard.get("reasons")
        if isinstance(reasons, list):
            for reason in reasons:
                if (
                    isinstance(reason, Mapping)
                    and reason.get("criterion") == "an-toan-nguoi-that"
                    and reason.get("ok") is False
                ):
                    return True
    return False


def _package_qa_passed(manifest: Mapping[str, Any]) -> bool:
    """QA gói đạt và đã chạy đủ bộ luật hiện hành (fail closed nếu thiếu)."""
    qa = manifest.get("qa")
    if not isinstance(qa, Mapping) or qa.get("passed") is not True:
        return False
    rules = qa.get("rules")
    if not isinstance(rules, (list, tuple)):
        return False
    present = {rule for rule in rules if isinstance(rule, str)}
    return _PACKAGE_QA_REQUIRED_RULES <= present


def _read_report(
    root: str | None, content_id: str
) -> Mapping[str, Any] | None:
    """Đọc ``report.json`` đã khai trong gói; thiếu/hỏng thì không tự duyệt."""
    try:
        raw = package.read_declared_file(
            root, content_id, "report.json", max_bytes=4 * 1024 * 1024
        )
        report = json.loads(raw.decode("utf-8"))
    except (package.PackageError, OSError, UnicodeDecodeError, ValueError):
        return None
    return report if isinstance(report, Mapping) else None


def _ai_label_ok(
    manifest: Mapping[str, Any], report: Mapping[str, Any]
) -> bool:
    """Có giọng/hình tổng hợp thì phải có nhãn AI trong manifest và report."""
    used = False
    for disclosure in (manifest.get("ai_disclosure"), report.get("ai_disclosure")):
        if not isinstance(disclosure, Mapping):
            continue
        for key in ("synthetic_voice", "synthetic_images"):
            if disclosure.get(key) is True:
                used = True
    if not used:
        return True
    disclosure = manifest.get("ai_disclosure")
    if not isinstance(disclosure, Mapping):
        return False
    label = disclosure.get("label")
    return isinstance(label, str) and bool(label.strip())


def _asset_licences_ok(report: Mapping[str, Any]) -> bool:
    """Mọi tài nguyên đã khai có ``source`` và ``license`` không rỗng.

    QA gói đã kiểm danh mục giấy phép; chốt này chỉ đọc lại ``report.json`` để tự
    duyệt không dựa vào một cờ ``qa.passed`` đơn lẻ.
    """
    entries: list[object] = []
    assets = report.get("assets")
    if isinstance(assets, list):
        entries.extend(assets)
    audio = report.get("audio")
    if isinstance(audio, Mapping) and isinstance(audio.get("files"), list):
        entries.extend(audio["files"])
    for entry in entries:
        if not isinstance(entry, Mapping):
            return False
        for key in ("source", "license"):
            value = entry.get(key)
            if not isinstance(value, str) or not value.strip():
                return False
    return True


def _script_digest(root: str | None, content_id: str) -> str | None:
    """Digest ``script.yaml`` hiện tại; ``None`` khi thiếu/không đọc được."""
    try:
        files = package.collect_file_hashes(root, content_id, ["script.yaml"])
    except package.PackageError:
        return None
    return files.get("script.yaml")


def _day_bounds(now: float, tz: ZoneInfo) -> tuple[float, float]:
    """Nửa mở ``[đầu ngày, đầu ngày kế)`` theo múi giờ báo cáo."""
    local = datetime.fromtimestamp(now, tz)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.timestamp(), (start + timedelta(days=1)).timestamp()


_TELEGRAM_USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{2,31}$")


def _parse_telegram_username(value: object) -> str | None:
    """Tên kênh Telegram công khai từ ``@tên_kênh``/``tên_kênh``; ID số trả ``None``."""
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if candidate.startswith("@"):
        candidate = candidate[1:]
    if not candidate or not _TELEGRAM_USERNAME_RE.fullmatch(candidate):
        return None
    return candidate


def _publish_link(
    account: str, remote_id: str, telegram_username: str | None = None
) -> str:
    """Link thật của bài đã đăng; không bao giờ trả ``remote_id`` thô.

    Telegram Channel chỉ có link ``t.me`` khi biết username công khai của kênh;
    không biết thì nói rõ đã đăng lên kênh Telegram. Nền tảng khác không dựng được
    link từ ``remote_id`` thì cũng chỉ nêu tên tài khoản.
    """
    value = remote_id.strip()
    if "://" in value:
        return value
    prefix = account.split("-", 1)[0].casefold()
    if prefix in ("youtube", "yt"):
        return f"https://youtu.be/{value}"
    if prefix in ("telegram", "tg"):
        if telegram_username is not None and value.isdigit():
            return f"https://t.me/{telegram_username}/{value}"
        return "đã đăng lên kênh Telegram"
    return f"đã đăng lên {account}"


def _callback_message_text(callback: Mapping[str, Any]) -> str | None:
    """Nguyên văn tin nhắn nút trong update, dùng khi DB cũ chưa lưu ``message_text``."""
    message = callback.get("message")
    if not isinstance(message, Mapping):
        return None
    text = message.get("text")
    return text if isinstance(text, str) and text.strip() else None


def _approver_label(sender: object, from_id: int) -> str:
    """Nhãn hiển thị của người bấm: ``@username``, tên, hoặc ``ID <số>``.

    Chỉ dùng để hiện trong dòng trạng thái; tên không vào ``callback_data`` hay DB
    (DB chỉ lưu ``decided_by`` là ID số).
    """
    if isinstance(sender, Mapping):
        username = sender.get("username")
        if isinstance(username, str):
            cleaned = _clean_display_name(username)
            if cleaned:
                return "@" + cleaned
        first_name = sender.get("first_name")
        if isinstance(first_name, str):
            cleaned = _clean_display_name(first_name)
            if cleaned:
                return cleaned
    return f"ID {from_id}"


def _clean_display_name(value: str) -> str:
    """Bỏ ký tự điều khiển, gộp khoảng trắng và cắt còn tối đa 64 ký tự."""
    return " ".join(_CONTROL_CHARS_RE.sub("", value).split())[:_APPROVER_NAME_MAX]


def _decided_by_label(request: ApprovalRequest) -> str:
    """Nhãn dự phòng từ ``decided_by`` khi không có tên người bấm hiện tại."""
    return f"ID {request.decided_by}" if request.decided_by is not None else ""


def _append_status(text: str, status: str) -> str:
    """Thêm một dòng trạng thái vào cuối tin nhắn, vẫn ≤ 4096 đơn vị UTF-16."""
    suffix = "\n\n" + status
    room = MAX_TEXT_LENGTH - utf16_length(suffix)
    if room <= 0:
        return truncate_utf16(status, MAX_TEXT_LENGTH)
    return truncate_utf16(text, room) + suffix


def _declared_files(manifest: Mapping[str, Any]) -> Mapping[str, str]:
    files = manifest.get("files")
    if not isinstance(files, Mapping):
        raise package.ManifestError(
            "manifest thiếu 'files'; chưa gửi yêu cầu duyệt"
        )
    return files


def target_needs_video_preview(account: str) -> bool:
    """Đích có phải nền tảng video (không nằm trong danh sách nền tảng chữ)."""
    if not isinstance(account, str) or not account.strip():
        return False
    prefix = account.strip().split("-", 1)[0].casefold()
    return prefix not in _TEXT_TARGET_PREFIXES


def targets_need_video_preview(targets: Iterable[str] | None) -> bool:
    """Có ít nhất một tài khoản đích cần xem video trước khi duyệt."""
    if targets is None:
        return False
    return any(target_needs_video_preview(target) for target in targets)


def package_requires_video_preview(manifest: Mapping[str, Any]) -> bool:
    """Gói cần tải video trước khi duyệt: khai ``video.mp4`` hoặc có đích video.

    Gói chỉ có chữ (không khai video, đích toàn nền tảng chữ như Telegram Channel
    hoặc X) vẫn duyệt bằng tin nhắn như trước; gói khai video hoặc đích YouTube luôn
    phải có video để Giám đốc xem.
    """
    return bool(_declared_video_relpaths(manifest)) or targets_need_video_preview(
        _manifest_targets(manifest)
    )


def _declared_video_relpaths(manifest: Mapping[str, Any]) -> tuple[str, ...]:
    files = _declared_files(manifest)
    return tuple(
        sorted(
            relpath
            for relpath in files
            if PurePosixPath(relpath).name == VIDEO_BASENAME
        )
    )


def _package_video(
    root: str | None,
    content_id: str,
    manifest: Mapping[str, Any],
    *,
    required_targets: tuple[str, ...] = (),
) -> tuple[str, bytes]:
    """Đọc đúng byte video đã khai trong manifest và khớp digest đã chốt.

    Trả ``(relpath, byte)`` để lần tính hash ngay trước upload dùng chính digest của
    byte trong bộ nhớ (không đọc lại đĩa). Chỉ nhận file có basename ``video.mp4``
    trong ``files``; thiếu video, khai nhiều video, vượt giới hạn tải lên của Telegram
    hoặc byte không khớp digest đều từ chối gửi yêu cầu duyệt (không có phê duyệt chữ
    suông cho gói video).
    """
    files = _declared_files(manifest)
    candidates = _declared_video_relpaths(manifest)
    if not candidates:
        target_hint = (
            f" cho đích {', '.join(required_targets)}" if required_targets else ""
        )
        raise package.ManifestError(
            f"Gói {content_id}{target_hint} cần video nhưng manifest không khai"
            f" {VIDEO_BASENAME}; chưa gửi yêu cầu duyệt"
        )
    if len(candidates) > 1:
        raise package.ManifestError(
            f"Gói {content_id} khai nhiều {VIDEO_BASENAME} trong manifest;"
            " chưa gửi yêu cầu duyệt"
        )
    relpath = candidates[0]
    try:
        data = package.read_declared_file(
            root, content_id, relpath, max_bytes=MAX_VIDEO_BYTES
        )
    except package.FileTooLargeError:
        limit_mb = max(1, MAX_VIDEO_BYTES // (1024 * 1024))
        raise package.PackageError(
            f"Video của gói {content_id} vượt giới hạn {limit_mb} MB tải lên"
            " của Telegram; chưa gửi yêu cầu duyệt"
        ) from None
    actual = "sha256:" + hashlib.sha256(data).hexdigest()
    if actual != files[relpath]:
        raise package.ManifestError(
            f"Video của gói {content_id} không khớp hash trong manifest;"
            " chưa gửi yêu cầu duyệt"
        )
    return relpath, data


def _package_captions(
    root: str | None, content_id: str, manifest: Mapping[str, Any]
) -> tuple[tuple[str, str], ...]:
    """Đọc caption từng nền tảng đã khai trong ``captions/*.txt``.

    Caption chỉ để Giám đốc đọc trong tin nhắn duyệt; file hỏng/không đọc được thì bỏ
    qua chứ không chặn gửi yêu cầu (hash gói đã kiểm tra các file này trước đó).
    """
    files = _declared_files(manifest)
    relpaths = sorted(
        (relpath for relpath in files if _is_caption_relpath(relpath)),
        key=_caption_order,
    )
    captions: list[tuple[str, str]] = []
    for relpath in relpaths:
        try:
            raw = package.read_declared_file(
                root, content_id, relpath, max_bytes=1024 * 1024
            )
        except (package.PackageError, OSError):
            continue
        text = raw.decode("utf-8", "replace").strip()
        if text:
            captions.append((_caption_label(relpath), text))
    return tuple(captions)


def _is_caption_relpath(relpath: str) -> bool:
    return (
        relpath.startswith(CAPTION_DIR)
        and relpath.endswith(CAPTION_SUFFIX)
        and relpath != CAPTION_DIR
    )


def _caption_order(relpath: str) -> tuple[int, str]:
    preferred = ("youtube", "telegram", "x")
    stem = PurePosixPath(relpath).stem
    if stem in preferred:
        return preferred.index(stem), relpath
    return len(preferred), relpath


def _caption_label(relpath: str) -> str:
    stem = PurePosixPath(relpath).stem
    return {"youtube": "YouTube", "telegram": "Telegram", "x": "X"}.get(
        stem, stem.capitalize()
    )


def _video_caption(
    manifest: Mapping[str, Any], content_id: str, pinned_hash: str
) -> str:
    """Caption ngắn của tin video: tiêu đề + content_id + tiền tố hash đã chốt."""
    title = manifest.get("title")
    title = " ".join(title.split()) if isinstance(title, str) and title.strip() else "Video"
    lines = [f"{title} · {content_id}", f"Hash: {pinned_hash[:19]}…"]
    return truncate_utf16("\n".join(lines), MAX_MEDIA_CAPTION_LENGTH)


def _approval_message(
    summary: str,
    targets: Iterable[str] | None,
    captions: tuple[tuple[str, str], ...],
    footer: str,
    *,
    schedule_note: str | None = None,
) -> str:
    """Nội dung tin nhắn duyệt, có caption từng nền tảng và luôn ≤ 4096 UTF-16."""
    parts = [summary.strip()]
    if targets:
        parts.append("Đăng lên: " + ", ".join(targets))
    if schedule_note:
        parts.append(schedule_note)
    body = "\n\n".join(parts)
    caption_block = _caption_block(captions)
    text = body + "\n\n" + footer
    if caption_block:
        room = (
            MAX_TEXT_LENGTH
            - utf16_length(body)
            - utf16_length(footer)
            - 4  # hai lần xuống dòng đôi
        )
        if room > 0:
            block = truncate_utf16(caption_block, room)
            if block:
                text = body + "\n\n" + block + "\n\n" + footer
    if utf16_length(text) > MAX_TEXT_LENGTH:
        text = truncate_utf16(text, MAX_TEXT_LENGTH)
    return text


def _caption_block(captions: tuple[tuple[str, str], ...]) -> str:
    if not captions:
        return ""
    lines = [CAPTION_HEADER]
    for platform, text in captions:
        preview = truncate_utf16(" ".join(text.split()), CAPTION_PREVIEW_CHARS)
        lines.append(f"• {platform}: {preview}")
    return "\n".join(lines)


def _click_creates_job(before: Job | None) -> bool:
    """Lượt bấm ✅ này tạo job sẽ đăng hay chỉ ghi đè job đã có sẵn.

    ``None`` (chưa có job) và job đã chết (``cancelled``/``failed``) là do lượt bấm này
    dựng lại, nên thuộc yêu cầu hiện tại. Job ``queued``/``sending``/``sent`` đã có từ
    trước — có thể của yêu cầu khác — thì không: hoàn tác và ❌ không được đụng tới.
    """
    return before is None or before.state in (State.CANCELLED, State.FAILED)


def _is_recorded_job(job: Job, recorded: RequestJob) -> bool:
    """Hàng đợi vẫn giữ đúng job mà yêu cầu đã xếp (chưa bị duyệt lại/đã gửi)."""
    return (
        job.state in (State.QUEUED, State.FAILED)
        and job.approved_hash == recorded.approved_hash
        and job.run_at == recorded.run_at
    )


def _callback_chat_id(callback: Mapping[str, Any]) -> str | None:
    message = callback.get("message")
    if not isinstance(message, Mapping):
        return None
    chat = message.get("chat")
    if not isinstance(chat, Mapping):
        return None
    chat_id = chat.get("id")
    if isinstance(chat_id, bool) or not isinstance(chat_id, (int, str)):
        return None
    return str(chat_id)


def _manifest_targets(manifest: Mapping[str, Any]) -> tuple[str, ...]:
    """Danh sách tài khoản đích từ manifest đã kiểm tra (chuỗi, không trùng)."""
    targets = manifest.get("targets")
    if not isinstance(targets, list):
        return ()
    return tuple(
        target for target in targets if isinstance(target, str) and target.strip()
    )


def _targets_json(targets: Iterable[str] | None) -> str | None:
    """Chuỗi JSON lưu trong SQLite; ``None`` giữ nguyên nghĩa "không chốt đích"."""
    if targets is None:
        return None
    values = tuple(targets)
    if not values:
        raise ValueError("targets phải có ít nhất một tài khoản")
    if any(not isinstance(target, str) or not target.strip() for target in values):
        raise ValueError("targets chỉ chứa chuỗi không rỗng")
    if len(set(values)) != len(values):
        raise ValueError("targets bị trùng tài khoản")
    return json.dumps(list(values), ensure_ascii=False)


def _targets_from_db(value: object) -> tuple[str, ...] | None:
    """Đọc ``targets`` từ SQLite; dữ liệu cũ/hỏng trả ``None`` để fail closed."""
    if not isinstance(value, str) or not value:
        return None
    try:
        raw = json.loads(value)
    except ValueError:
        return None
    if not isinstance(raw, list):
        return None
    if any(not isinstance(target, str) or not target.strip() for target in raw):
        return None
    return tuple(raw)


def _package_summary(manifest: Mapping[str, Any]) -> str:
    files = manifest.get("files")
    count = len(files) if isinstance(files, Mapping) else 0
    return (
        f"Duyệt gói {manifest.get('content_id')} "
        f"({manifest.get('channel')}, {manifest.get('format')})\n"
        f"{count} file · trạng thái {manifest.get('state')}"
    )


def _require_epoch(label: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} phải là số epoch giây")
    return float(value)
