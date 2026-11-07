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
