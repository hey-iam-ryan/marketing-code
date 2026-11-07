# Service Ops — lõi hàng đợi đăng bài

Lõi của service Ops (Phase 3, mục 7 thiết kế): hàng đợi SQLite, khóa chống trùng
theo cặp (nội dung, tài khoản), kiểm tra hash hai lần, ghi `sending` trước khi gọi
nền tảng, phục hồi khi tắt máy giữa chừng, backoff tối đa 5 lần, `/pause` `/resume`.

Chỉ dùng thư viện chuẩn (`sqlite3`, `dataclasses`, `enum`, `threading`, `time`).
Không có mạng, không đọc biến môi trường, không có bí mật, không gọi LLM.
Client nền tảng thật (YouTube, Facebook, Telegram, X) thuộc T014–T016.

## Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

18 test phủ: chống trùng, hash sai ở lần kiểm tra 2, `sending` ghi trước khi gọi
nền tảng, tắt máy giữa chừng (có/không có `remote_id`), backoff và giới hạn 5 lần,
lỗi hẳn, `/pause` hủy job chưa chạy, `/resume` không tự khôi phục.

## Dùng thử

```python
import time
from ops_queue import OpsQueue

queue = OpsQueue("ops.db")            # ":memory:" cũng được, dùng cho test
queue.approve("content-1", "youtube-main", approved_hash, run_at=time.time())

queue.publish_due(time.time(), platform, current_hash_of)
queue.pause()    # hủy mọi job queued chưa chạy, trả số job đã hủy
queue.resume()   # không tự khôi phục job đã hủy; phải approve lại
```

`platform` chỉ cần hai phương thức (xem `Platform` trong `ops_queue.py`):
`find_by_key(key) -> remote_id | None` và `publish(key, payload) -> remote_id`,
ném `TransientError` (thử lại) hoặc `PermanentError` (dừng hẳn).
Khóa chống trùng lấy từ `job_key(content_id, account)`.

## Mô hình trạng thái

```
            approve                 publish_due (hash khớp)
 (chưa có) ────────> queued ─────────────────────────────> sending
                        ↑                                    │  │
        transient <5    │                                    │  └─ PermanentError ──> failed
        (backoff)       └────────────────────────────────────┘
                                                             └─ thành công ────────> sent
 pause: queued ──> cancelled
 resume: cancelled giữ nguyên (phải approve lại)
 khởi động lại: sending ──find_by_key──> sent (đã có) | queued (chưa có, thử lại)
 hash lần 2 sai: queued ──> failed (không gọi nền tảng)
```

## Bảo đảm chính

- **UNIQUE (content_id, account)**: duyệt lại không tạo bản trùng; job đã `sent`
  không bị đăng lại.
- **Hash hai lần**: `approved_hash` ghi lúc duyệt; `publish_due` gọi
  `current_hash_of(content_id)` ngay trước khi gửi, lệch thì `failed` và không gọi
  nền tảng.
- **Ghi `sending` trước khi gọi nền tảng** trong một transaction riêng; kết quả
  (`sent` + `remote_id`) ghi sau.
- **Không đăng trùng sau khi tắt máy**: job `sending` khi chạy lại được hỏi
  `find_by_key` trước; đã có `remote_id` thì chỉ đánh dấu `sent`. Job từng lỗi tạm
  thời cũng được hỏi khóa trước khi thử lại (phòng trường hợp nền tảng đã nhận bài
  nhưng phản hồi bị mất).
- **Backoff**: lỗi tạm thời tăng `attempts`, hẹn `now + base × factor^(attempts-1)`
  (mặc định 30s × 2ⁿ); sau `max_retries` (mặc định 5) lần thử lại, tức tối đa 6 lần gọi, thì `failed`. Lỗi hẳn thì
  `failed` ngay, giữ nguyên job/gói.
- **`/pause`**: đặt cờ trong DB, hủy mọi job `queued`, `publish_due` không làm gì
  khi đang tạm dừng. Cờ bền qua lần khởi động lại.

## Giới hạn còn lại

- Giả định **một tiến trình ghi** (Phase 3 chỉ có một Ops). SQLite + khóa trong bộ
  nhớ tuần tự hóa thao tác trong cùng tiến trình; chưa có khóa giữa nhiều tiến
  trình/máy.
- Vẫn còn khe rất nhỏ giữa lúc kiểm tra hash và lúc gọi nền tảng; nội dung của một
  `content_id` phải bất biến sau khi duyệt.
- Chưa có vòng lặp định kỳ gọi `publish_due` (T018) và chưa có client nền tảng
  thật (T014–T016). `run_at`/`next_attempt_at` do nơi gọi truyền vào.
- `pause()` không hủy job đang `sending` (bài đang gửi dở sẽ hoàn tất) — đúng với
  "hủy lịch chưa chạy".
- Chưa mã hóa token OAuth trong DB (mục 486 thiết kế); lớp này không giữ token.
- Payload gửi nền tảng chỉ có `content_id`, `account`, `approved_hash`; client thật
  tự đọc nội dung theo `content_id`.

## Cảnh báo hạn token (`token_expiry.py`)

Việc định kỳ của Dispatcher (mục 7.8 thiết kế): kiểm tra hạn token Google/Meta/X và
báo Giám đốc qua Telegram. Chỉ dùng thư viện chuẩn; **không đọc tệp key, không giữ
hoặc in giá trị token**, không gọi mạng, không dùng LLM. Nơi gọi truyền vào danh sách
`TokenInfo(name, expires_at)` (chỉ tên + hạn epoch giây) và một hàm `send(text)`;
client Telegram thật (bot token của Hermes) do nơi gọi cài đặt.

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

31 test của `token_expiry` phủ: ngưỡng 7 ngày/1 ngày và đúng biên, đã hết hạn, không
rõ hạn, sắp xếp theo độ gấp, không báo lặp, nhắc lại khi hết hạn sau 24 giờ, gia hạn
xóa trạng thái, `send` lỗi không mất cảnh báo, tin nhắn không lộ mốc hạn, đầu vào sai,
lưu/đọc JSON.

### Dùng thử

```python
import time
from token_expiry import AlertState, TokenInfo, run_check

state = AlertState()                                # lần đầu
# các lần sau: state = AlertState.load("token_state.json")

try:
    outcome = run_check(
        [TokenInfo("google-oauth", expires_at_epoch), TokenInfo("meta", None)],
        now=time.time(),
        state=state,
        send=telegram_send,                         # send(text) -> None
    )
finally:
    state.save("token_state.json")                  # luôn lưu; khi send lỗi chỉ mất phần "đã báo"
```

Hành vi:

- `warn_before_seconds` mặc định `(7*86400, 1*86400)`; mỗi lượt mỗi token chỉ sinh một
  cảnh báo `warn` ở ngưỡng chặt nhất đã vượt, nên tên token không lặp trong tin nhắn.
  Khi token còn ít thời gian hơn, ngưỡng chặt hơn lại báo (khóa chống lặp theo ngưỡng).
- `expired`: báo một lần, sau đó nhắc lại khi đã qua `repeat_after_seconds` (mặc định 24 giờ).
- `unknown` (`expires_at is None`): báo một lần.
- Hạn mới xa hơn hạn đã thấy của cùng token ⇒ xóa trạng thái cũ của token đó (gia hạn).
- `send` ném lỗi ⇒ `AlertSendError`; trạng thái **không** đánh dấu đã báo, lần sau báo lại.
- `format_message` chỉ nêu tên token, thời gian còn lại và việc cần làm (gia hạn/ủy quyền
  lại); không in giá trị token hay mốc hạn thô.

### Giới hạn

- Chưa có lịch chạy định kỳ và chưa có client Telegram thật (bot token của Hermes):
  nơi gọi tự đặt lịch và truyền `send`; phần này **chưa xác minh** trong repo.
- Tin nhắn không được cắt theo giới hạn độ dài của Telegram (**chưa xác minh** trong repo).
- Trạng thái lưu tên token + mốc thời gian dạng JSON, không mã hóa nhưng cũng không chứa
  giá trị token. `AlertState.save` ghi nguyên tử (tệp tạm cùng thư mục + `os.replace`) nên tiến trình
  chết giữa chừng không làm hỏng tệp cũ; nơi gọi nên ghi vào đường dẫn riêng của tiến trình. Token biến mất khỏi đầu vào thì mục trạng thái
  cũ được giữ lại, không tự dọn.
- Hạn mới **ngắn hơn** hạn đã thấy không được coi là gia hạn; chỉ hạn xa hơn mới xóa
  trạng thái. Khi `send` lỗi, `AlertState.expiry` vẫn có thể đã được cập nhật an toàn;
  chỉ phần "đã báo" là không đổi.
