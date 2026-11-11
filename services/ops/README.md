# Service Ops — lõi hàng đợi đăng bài

Service Ops (Phase 3, mục 7 thiết kế) gồm tiến trình chạy nền và lõi hàng đợi: hàng đợi SQLite, khóa chống trùng
theo cặp (nội dung, tài khoản), kiểm tra hash hai lần, ghi `sending` trước khi gọi
nền tảng, phục hồi khi tắt máy giữa chừng, backoff tối đa 5 lần, `/pause` `/resume`.

Chỉ dùng thư viện chuẩn (`sqlite3`, `dataclasses`, `enum`, `threading`, `time`).
Lõi không có mạng, không đọc biến môi trường, không có bí mật, không gọi LLM.
Client nền tảng thật (YouTube, Facebook, Telegram, X) thuộc T014–T016; T016 đã có
Telegram Channel và bộ dựng link X Web Intent, T014 có client YouTube và T015 có client
Facebook Page ở dưới.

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
  nhưng phản hồi bị mất). Nếu `find_by_key` ném `TransientError` (chưa xác minh được),
  job giữ nguyên `queued` và lần chạy sau hỏi lại — với client Facebook, mỗi chu kỳ như
  vậy là một lần gọi feed, nên đặt `interval`/`lookup` phù hợp rate limit (xem mục
  Facebook Page).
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
- Vòng lặp hiện không cấu hình nền tảng vì chưa có nguồn nội dung và hash thật.
  Nó chỉ ghi heartbeat; không đăng bài dù có key hoặc job. `run_at`/
  `next_attempt_at` do nơi gọi truyền vào. `publish_due` chưa lọc theo tài khoản: khi
  tích hợp phải dùng hàng đợi riêng cho từng nền tảng hoặc bổ sung lọc an toàn.
- `pause()` không hủy job đang `sending` (bài đang gửi dở sẽ hoàn tất) — đúng với
  "hủy lịch chưa chạy".
- Chưa mã hóa token OAuth trong DB (mục 13 thiết kế); lớp này không giữ token.
- Payload gửi nền tảng chỉ có `content_id`, `account`, `approved_hash`; client thật
  tự đọc nội dung theo `content_id`.

## Gói nội dung (`package.py`)

Hợp đồng chung của dây chuyền Phase 4 (phase 01 plan `261110-2204-end-to-end-content-video-pipeline`).
Gói nằm trong volume `content-data` tại `/packages/<content_id>/`; `manifest.json` là nguồn sự thật về file
và hash, Video Factory ghi và Ops đọc:

```json
{
  "version": 1,
  "content_id": "vn-0001",
  "channel": "vn",
  "format": "short",
  "state": "packaged",
  "files": {"video.mp4": "sha256:…", "captions.srt": "sha256:…"},
  "targets": ["youtube-main", "telegram-channel"],
  "package_hash": "sha256:…"
}
```

- **Hash**: mỗi file là `sha256:<hex>` của nội dung; `package_hash` là sha256 của danh sách `files` đã sắp xếp
  theo đường dẫn, mỗi dòng `<đường dẫn>` + NUL + `<sha256:…>` + xuống dòng. `state` không tham gia hash.
  `write_manifest` tính lại hash từ file thật; `current_hash_of` cũng tính lại từ đĩa, nên sửa một byte sau khi
  duyệt là hash lệch và `publish_due` không đăng.
- **Manifest**: `state` ∈ `draft`, `script_approved`, `packaged`, `approved`. `channel` chỉ cần chuỗi chữ thường
  (`vn`, `en`, `pt-br`, …) nên thêm kênh mới không phải sửa code. Đường dẫn trong `files` là tương đối, không
  có `..`; thiếu file mà manifest liệt kê ⇒ `PackageFileMissing` nêu rõ đường dẫn.
- **Duyệt và đăng**: `approve_package(queue, content_id, account, run_at, store=…)` lấy `package_hash` hiện tại
  rồi gọi `OpsQueue.approve`; `publish_due` dùng `store.current_hash_of` làm kiểm tra hash lần hai. Gói hoặc
  manifest không có ⇒ `current_hash_of` trả `None` (coi là lệch hash). Khóa chống trùng `(content_id, account)`
  của hàng đợi giữ nguyên.
- **Hạn giữ**: `store.prune_published(queue.sent_at_of, retention_days=…, now=…)` xóa các file trong `files`
  của gói đã gửi xong quá `PACKAGE_RETENTION_DAYS` ngày (mặc định 30) và luôn giữ `manifest.json`,
  `report.json`. `OpsQueue.sent_at_of(content_id)` chỉ trả mốc khi **mọi** job của nội dung đã `sent`, nên gói
  còn chờ đăng không bị xóa. Hàm này là code xác định, không gọi LLM; hiện chưa có lịch chạy tự động.

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

19 test của `package.py` phủ: hash ổn định và không phụ thuộc thứ tự file, đổi 1 byte → hash khác, thiếu file →
lỗi rõ, manifest `channel: en`/`pt-br` hợp lệ, `state` lạ và đường dẫn không an toàn bị chặn, ghi manifest tính
lại hash, sửa file sau duyệt → `publish_due` chặn (kể cả khi thiếu file), duyệt hai lần vẫn một job, gói `sent`
quá hạn bị xóa media nhưng giữ manifest/report, và đọc `PACKAGE_RETENTION_DAYS`.

### Dùng thử

```python
import time
from ops_queue import OpsQueue
from package import PackageStore, approve_package

store = PackageStore("/packages")            # hoặc biến môi trường PACKAGES_DIR
queue = OpsQueue("ops.db")

store.create_manifest(
    "vn-0001", channel="vn", format="short", state="packaged",
    files=["video.mp4", "captions.srt"], targets=["youtube-main"],
)
approve_package(queue, "vn-0001", "youtube-main", time.time(), store=store)
queue.publish_due(time.time(), platform, store.current_hash_of)
store.prune_published(queue.sent_at_of, retention_days=30)
```

Volume `content-data` (mount tại `/packages` của Ops) và các biến `PACKAGES_DIR`,
`PACKAGE_RETENTION_DAYS` có trong `infra/docker-compose.yml` và mẫu ở `infra/settings.env.example`.

## Cảnh báo hạn token (`token_expiry.py`)

Việc định kỳ của Dispatcher (mục 7 thiết kế, Publisher điểm 8): kiểm tra hạn token
Google/Meta/X và báo Giám đốc qua Telegram. Chỉ dùng thư viện chuẩn; **không đọc tệp key,
không giữ hoặc in giá trị token**, không gọi mạng, không dùng LLM. Nơi gọi truyền vào danh sách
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


## Telegram Channel và X Web Intent (`telegram_channel.py`, `x_intent.py`)

Phần đăng bài của T016. Chỉ dùng thư viện chuẩn; **không** đọc tệp key hay biến môi
trường, không gọi mạng khi test. Bot token và chat_id do nơi gọi truyền vào (Phase 3 lấy
từ `ops.env` ngoài repo, quyền 600). Token không xuất hiện trong `repr`, `str` hay thông
điệp lỗi: mọi chỗ bị thay bằng `<bot-token>`.

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

35 test của T016 phủ: gửi đúng nội dung đã duyệt, đọc nội dung theo `content_id`, chặn
nội dung rỗng/quá dài trước khi gọi mạng, phân loại 429/5xx/mạng là lỗi tạm thời và
4xx/`ok=false` là lỗi hẳn, không lộ token trong lỗi, `find_by_key` mặc định `None` (có
thể truyền `lookup`), dựng link X giữ nguyên Unicode và ký tự đặc biệt, chặn quá 280
ký tự/rỗng/có link, và chạy trọn một job qua `OpsQueue`.

### Dùng thử

```python
import time
from ops_queue import OpsQueue
from telegram_channel import TelegramChannel
from x_intent import build_intent

queue = OpsQueue("ops.db")
queue.approve("content-1", "telegram-main", approved_hash, run_at=time.time())

channel = TelegramChannel(
    bot_token=ops_env["TELEGRAM_BOT_TOKEN"],
    chat_id="@kenh_thu_nghiem",
    load_text=lambda content_id: store.read(content_id)["text"],
)
queue.publish_due(time.time(), channel, store.current_hash)

link = build_intent("content-1", "Bản EN đã duyệt")
print(link.url)   # mở trong trình duyệt, Giám đốc đính kèm media rồi bấm đăng
```

### Hành vi

- **Telegram**: gọi `sendMessage` bằng JSON, gửi **chữ thuần** (không `parse_mode` nên
  nội dung không bị hiểu là HTML/Markdown), tắt xem trước link, tối đa 4096 ký tự.
  `message_id` trả về được lưu làm `remote_id`.
- **Phân loại lỗi**: 429, 5xx và lỗi mạng/`timeout` ⇒ `TransientError` (hàng đợi thử
  lại có backoff); 4xx còn lại, phản hồi `ok=false`, thiếu `message_id`, nội dung rỗng
  hoặc quá dài ⇒ `PermanentError` (dừng, giữ gói). Khi 429, thông điệp ghi `retry_after`
  nếu Telegram trả về.
- **X Web Intent**: dựng `https://x.com/intent/post?text=<đã mã hóa>` từ đúng nội dung
  đã duyệt. Giới hạn 280 code point (X thật cân theo trọng số riêng; đây là kiểm tra
  sớm). Nội dung có `http://`, `https://` hoặc `www.` bị chặn theo D12 (bài X không đặt
  link, link để ở bio). Không tự đính kèm media: người duyệt tự đính tệp rồi bấm đăng.

### Giới hạn còn lại

- **Chưa đăng thử lên channel thật** và chưa bấm thử link X thật trong repo này; cần bot
  token + channel thử nghiệm và một lượt duyệt của Giám đốc (tiêu chí T016 còn mở).
- Telegram Bot API **không có tra cứu theo khóa chống trùng**, nên `find_by_key` mặc định
  trả `None`. Tiến trình chết đúng lúc đang gửi có thể đăng lặp một bài; muốn chắc chắn
  thì truyền `lookup` đọc từ một chỉ mục do nơi gọi duy trì.
- Chỉ đăng **một tin chữ**; media, album và chủ đề (topic) chưa hỗ trợ. Tin dài hơn 4096
  ký tự bị chặn, không tự cắt.
- X: Media và thread chưa hỗ trợ; bộ đếm 280 chỉ là xấp xỉ, X có thể từ chối nếu trọng số
  thật vượt giới hạn.

## Facebook Page (`facebook_page.py`)

Phần đăng bài của T015. Chỉ dùng thư viện chuẩn; **không** đọc tệp key hay biến môi
trường, không gọi mạng khi test. Page access token và `page_id` do nơi gọi truyền vào
(Phase 3 lấy từ `ops.env` ngoài repo, quyền 600); Meta App ở chế độ Development với Page
thử nghiệm là đủ. Token chỉ đi trong header `Authorization: Bearer …`, không nằm trong
URL hay body, không xuất hiện trong `repr`, `str` hay thông điệp lỗi: mọi chỗ bị thay
bằng `<page-token>`. Chỉ đăng **chữ** ở v1.

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

54 test của T015 phủ: đăng đúng nội dung đã duyệt qua `POST /{page-id}/feed`, token chỉ
nằm trong header, giữ nguyên Unicode, đọc nội dung theo `content_id`, chặn payload thiếu
`content_id`/nội dung rỗng/quá dài trước khi gọi mạng, phân loại mã lỗi Graph (4/32/1/2/
17/341/613/80000–80006 ⇒ lỗi tạm thời; 190/200/100 và mã lạ ⇒ lỗi hẳn), HTTP 429/5xx (luôn
tạm thời, kể cả khi body có mã Graph như `190`) và lỗi mạng ⇒ lỗi tạm thời, phản hồi 2xx
thiếu/hỏng `id` ⇒ lỗi tạm thời và lượt sau chỉ tra `find_by_key`, feed sai hình dạng ⇒ lỗi
tạm thời (hàng đợi giữ job `queued`), lỗi đọc nội dung lạ ⇒ lỗi hẳn chỉ nêu tên kiểu,
`api_base` bắt buộc https (http chỉ cho localhost/`127.0.0.1` với transport giả), không lộ
token (kể cả tiền tố token khi thông điệp bị cắt 300 ký tự, và traceback/`__cause__` của
lỗi mạng), `find_by_key` dùng `lookup` hoặc đọc feed và so đúng chữ, và chạy trọn một job
(kể cả nhánh trùng khóa sau lỗi tạm thời) qua `OpsQueue`.

### Dùng thử

```python
import time
from ops_queue import OpsQueue
from facebook_page import FacebookPage

queue = OpsQueue("ops.db")
queue.approve("content-1", "facebook-main", approved_hash, run_at=time.time())

page = FacebookPage(
    page_token=ops_env["FB_PAGE_TOKEN"],
    page_id=ops_env["FB_PAGE_ID"],
    load_text=lambda content_id: store.read(content_id)["text"],
)
queue.publish_due(time.time(), page, store.current_hash)
```

### Hành vi

- Gọi `POST /{page-id}/feed` với JSON `{"message": <chữ đã duyệt>}`; `id` trả về
  (`{page-id}_{post-id}`) được lưu làm `remote_id`. Tối đa 63 206 ký tự, không tự cắt.
- **Phân loại lỗi**: mọi HTTP 5xx ⇒ `TransientError`, **bất kể** mã Graph trong body (lỗi
  hạ tầng/proxy không chứng minh Meta đã từ chối bài). Với HTTP không phải 5xx, đọc
  `error.code` của Graph API trước, vì Meta có thể trả HTTP 400 cho lỗi tạm thời. Mã `1`,
  `2` (sự cố tạm), `4`, `17`, `32`, `341`, `613` và `80000`–`80006` (giới hạn tần suất) ⇒
  `TransientError`; các mã còn lại (`190` token hết hạn/sai, `200` thiếu quyền, `100`
  tham số/nội dung bị từ chối, `368` bị chặn) ⇒ `PermanentError`. Không có `error.code`
  thì 429/5xx/lỗi mạng ⇒ tạm thời, 4xx còn lại ⇒ hẳn. Chỉ `error.message` (đã che token
  **trước khi** cắt 300 ký tự, nên không lộ tiền tố token ở mốc cắt) được đưa vào thông
  điệp, không in nguyên body. Lỗi mạng dùng `raise … from None`: traceback/`__cause__`
  không mang thông điệp gốc (có thể chứa token).
- **Phản hồi 2xx thiếu/hỏng `id`** ⇒ `TransientError`, không phải `PermanentError`: Graph
  API không có idempotency nên bài **có thể** đã đăng; lỗi tạm thời giữ job `queued` để
  lượt sau hỏi `find_by_key` trước khi gửi lại. 2xx mà body không đọc được cũng xử lý
  như vậy.
- **Lỗi đọc nội dung**: `load_text` ném bất kỳ exception nào (không chỉ `LookupError`) ⇒
  `PermanentError`, thông điệp chỉ nêu **tên kiểu** (`RuntimeError`, `KeyError`, …), không
  chứa thông điệp gốc. `find_by_key` vẫn trả `None` khi `LookupError` (nội dung chưa có
  thì không xác minh được; `publish` sẽ báo lỗi hẳn).
- **`api_base` phải là `https`** vì token Page đi trong header. Chỉ test cục bộ được dùng
  `http` với `localhost`/`127.0.0.1` **và** truyền `transport` giả; mọi trường hợp khác
  ném `ValueError` ngay khi khởi tạo.
- **Chống trùng**: Graph API không có khóa idempotency cho `/feed`. `find_by_key` dùng
  `lookup` nếu nơi gọi truyền vào; nếu không, đọc 25 bài gần nhất của Page
  (`fields=id,message`) và trả `id` của bài có **chữ giống hệt**. Khóa `job_key`
  (`account::content_id`) được tách để biết `content_id` cần đọc nội dung.
- **Không xác minh được thì không fail-open**: feed trả hình dạng bất ngờ (thiếu/không có
  list `data`), 2xx không đọc được, lỗi mạng hay 5xx ⇒ `find_by_key` ném
  `TransientError` thay vì trả `None`. `TransientError` từ `find_by_key` khiến hàng đợi
  **giữ nguyên job `queued` và hỏi lại `find_by_key` ở mỗi lượt**: không đăng trùng, nhưng
  mỗi chu kỳ `publish_due` lại gọi feed. Nơi gọi nên đặt `interval` của vòng lặp và/hoặc
  truyền `lookup` (chỉ mục nội bộ, không gọi Graph) phù hợp rate limit; lõi hàng đợi cố ý
  không đổi hành vi này (chấp nhận cho v1).
- Phiên bản Graph API mặc định `v24.0`; truyền `api_version` khi Meta ngừng phiên bản đó.

### Chạy thử trên Page thử nghiệm

1. Trong Meta for Developers, tạo **App ở chế độ Development**, gắn Page thử nghiệm và
   cấp quyền `pages_manage_posts` (thêm `pages_read_engagement` nếu muốn `find_by_key`
   đọc feed). Lấy **Page access token** trong Graph API Explorer.
2. Lưu token **ngoài repo**, ví dụ `infra/ops.env` với `chmod 600` chứa `FB_PAGE_ID` và
   `FB_PAGE_TOKEN` (hai tên key này có trong `infra/secrets/ops.env.example` và
   `docs/credentials.md`); không commit, không dán vào Issue/chat/log.
3. Chạy một job thật bằng đoạn mã ở mục "Dùng thử" trong tiến trình của bạn, với
   `load_text`/`current_hash_of` trỏ vào kho nội dung thật. **Không** chạy qua
   `runner.py`: vòng lặp hiện chưa cấu hình nền tảng (xem giới hạn của service Ops).
   Mỗi lần chạy chỉ đăng khi hash khớp hash đã duyệt.
4. Kiểm tra bài trên Page thử nghiệm, rồi xóa bài thử sau khi xác minh. Lần chạy thử này
   vẫn cần một lượt duyệt của Giám đốc; AI không tự đăng.

### Giới hạn còn lại

- **Chưa đăng thử lên Page thật trong repo này** và chưa gọi Graph API thật: cần Page
  thử nghiệm + token + một lượt duyệt của Giám đốc (tiêu chí T015 còn mở).
- Graph API **không có khóa idempotency**. Cách so đúng chuỗi chữ có hai điểm yếu: hai
  gói nội dung khác nhau mà chữ giống nhau sẽ bị coi là một, và bài cũ hơn cửa sổ 25 bài
  (hoặc khác chữ do Page tự sửa) không thấy. Muốn chắc chắn, truyền `lookup` đọc từ chỉ
  mục của nơi gọi (ví dụ chính các job đã `sent` trong `ops.db`).
- Đọc feed cần `pages_read_engagement`. Thiếu quyền đó, `find_by_key` ném
  `PermanentError`; hàng đợi đánh job đang phục hồi là `failed` thay vì đăng lặp — an
  toàn nhưng phải xử lý tay.
- Khi feed không xác minh được (mạng, 5xx, hình dạng lạ), `find_by_key` ném
  `TransientError` và job nằm `queued` cho tới khi tra được: không đăng trùng, nhưng
  **gọi feed mỗi lượt** của vòng lặp. Đây là lựa chọn cho v1 (an toàn hơn fail-open);
  muốn giảm số lần gọi, tăng `interval` của vòng lặp hoặc truyền `lookup` đọc chỉ mục
  nội bộ thay vì gọi Graph. Lõi hàng đợi không đổi.
- Chỉ **một bài chữ**; media, album, link preview tùy biến và bài dài hơn 63 206 ký tự
  chưa hỗ trợ. Bài có URL vẫn được Graph API tự tạo preview.
- Token Page hết hạn hoặc sai quyền là lỗi hẳn: job `failed`, giữ gói, báo Giám đốc;
  lớp này không tự gia hạn token. Token lấy nhanh trong Graph API Explorer thường ngắn
  hạn, nên đổi sang token dài hạn (ngoài repo) trước khi chạy thật.

## YouTube (`youtube_channel.py`)

Client đăng video của T014, dùng YouTube Data API v3 qua **resumable upload**. Chỉ dùng
thư viện chuẩn; **không** đọc tệp key hay biến môi trường: nơi gọi truyền **access token
OAuth** vào (refresh token đọc ngoài repo, quyền 600) và tự làm mới token khi hết hạn.
Token không xuất hiện trong `repr`, `str` hay thông điệp lỗi: mọi chỗ bị thay bằng
`<oauth-token>`; URL phiên tải lên (chứa `upload_id`) cũng không được in ra lỗi.

**Mặc định `privacyStatus=private`** — đúng tiêu chí T014 là đăng thử một video riêng tư.
POC T004 (Q5: video đăng từ project Google Cloud **chưa audit** có bị khóa riêng tư không)
**chưa có kết luận**, nên client **chặn `public`** trừ khi nơi gọi bật rõ ràng
`allow_public=True`. Vì vậy repo này chưa đăng video công khai.

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

Test của T014 chạy với transport giả, không gọi mạng và không cần token thật; phủ: tải
video riêng tư thành công (metadata, `privacyStatus`, `notifySubscribers`, dấu khóa,
`video_id`), token bị cắt khoảng trắng khi lưu, đọc nội dung theo `content_id`,
`find_by_key` tìm đúng bài đã đăng và bỏ qua **mọi** kết quả tìm mờ trong top-N (kể cả khi
dấu khóa nằm ở kết quả thứ N), khóa chống trùng chỉ nhận ký tự an toàn và không trùng tiền
tố `ops-key:`, chặn `public`, chặn nội dung không hợp lệ trước khi gọi mạng (thiếu tiêu đề,
tiêu đề/mô tả/tag quá dài kể cả **dấu phẩy nối tag**, tệp rỗng/không đọc được/quá lớn,
payload thiếu `content_id`), phân loại lỗi tạm thời (408, 429, 5xx, **403
`quotaExceeded`/`RESOURCE_EXHAUSTED`**, 308, `PUT` **404/410**, lỗi mạng/timeout) và lỗi
hẳn (400, 401, 403 sai quyền, 404 khi tra cứu, thiếu `Location`, thiếu `video id`, JSON
hỏng), ngoại lệ lạ từ `load_video`/đọc tệp thành `PermanentError`, token không lộ trong
`repr`/lỗi/**traceback và `__cause__`/`__context__`**, và chạy trọn một job qua `OpsQueue`
— kể cả trường hợp lỗi tạm thời rồi `find_by_key` thấy bài đã đăng nên **không tải lên lần
hai**, và trường hợp `load_video` ném lỗi lạ thì job `failed` chứ tiến trình không sập.

### Dùng thử (đăng một video riêng tư)

Chuẩn bị ngoài repo (không commit): access token OAuth của kênh, một tệp video ngắn, và
`content_id` đã duyệt. Google Cloud project phải bật YouTube Data API v3 và OAuth ở chế độ
"In production" (mục 7 thiết kế, ghi chú YouTube). Scope OAuth cần là **`youtube.upload`**
(khai báo và cấp quyền theo `docs/credentials.md`).

```python
import time
from ops_queue import OpsQueue
from youtube_channel import Video, YoutubeChannel

queue = OpsQueue("ops.db")
queue.approve("content-1", "youtube-main", approved_hash, run_at=time.time())

channel = YoutubeChannel(
    access_token=access_token,                  # đọc từ ops.env ngoài repo, quyền 600
    load_video=lambda content_id: Video(        # nơi gọi đọc nội dung theo content_id
        file_path="/duong/dan/video-thu.mp4",
        title="Video thử riêng tư",
        description="Đăng thử qua Ops, chưa công khai.",
        tags=("thu-nghiem",),
    ),
    # privacy_status="private" là mặc định
)
queue.publish_due(time.time(), channel, current_hash_of)
```

Muốn đăng thì **chỉ chạy qua hàng đợi**: sau khi Giám đốc duyệt, gọi
`OpsQueue.approve("content-1", "youtube-main", approved_hash, run_at=…)` rồi để
`publish_due` gọi client. **Không** gọi thẳng `channel.publish(...)`: cách đó bỏ qua kiểm
tra hash hai lần, khóa chống trùng và trạng thái job của hàng đợi. Video sẽ hiện trong
YouTube Studio với chế độ **Riêng tư**.

### Hành vi

- **Hai bước resumable upload**: `POST /upload/youtube/v3/videos?uploadType=resumable`
  với metadata (`snippet.title/description/tags/categoryId`, `status.privacyStatus`,
  `selfDeclaredMadeForKids`), nhận `Location`, rồi `PUT` toàn bộ tệp lên `Location` đó và
  trả `id`. Tham số `notifySubscribers` mặc định `false` (video thử không đánh thức người
  đăng ký); nơi gọi bật bằng `notify_subscribers=True`.
- **Chống đăng trùng**: khóa `job_key(content_id, account)` được ghi vào cuối description
  dưới dạng `[ops-key: <khóa>]`. `find_by_key` gọi `search.list` với `forMine=true`, rồi
  `videos.list` để xác minh **đúng dấu khóa** trong description; kết quả tìm mờ không bị
  coi là trùng. Nhờ vậy job `sending` bị tắt máy giữa chừng hoặc job lỗi tạm thời được
  nhận ra là đã đăng thay vì tải lên lần hai.
- **Khóa chống trùng chỉ nhận ký tự an toàn** (chữ, số, `:`, `_`, `-`, `.`) và không
  được bắt đầu bằng `ops-key:` (trùng tiền tố dấu khóa); khóa khác bị `PermanentError`
  trước khi gọi mạng.
- **Phân loại lỗi**: 408, 429, 5xx, 403 với lý do hết hạn mức/tạm thời (`quotaExceeded`,
  `rateLimitExceeded`, `RESOURCE_EXHAUSTED`, `backendError`, …), `HTTP 308`, `PUT` trả
  **404/410** (phiên resumable upload đã mất) và lỗi mạng/timeout ⇒ `TransientError`
  (hàng đợi thử lại có backoff). 400/401/403 sai quyền, thiếu `Location`, thiếu
  `video id`, phản hồi không phải JSON ⇒ `PermanentError`. Ngoại lệ lạ từ `load_video`
  hoặc từ việc đọc tệp cũng thành `PermanentError` chỉ nêu **tên kiểu** (không nêu nội
  dung, không kèm ngoại lệ gốc) để thông điệp lỗi không mang token.
- **401 và hạn token**: access token OAuth của Google sống khoảng **1 giờ**. Client không
  tự làm mới; nơi gọi phải làm mới token rồi **tạo lại** `YoutubeChannel` với token mới
  (client giữ token lúc khởi tạo). 401 vẫn là `PermanentError` nên job chuyển `failed`;
  muốn đăng lại phải **duyệt lại** bằng `OpsQueue.approve`, không sửa trạng thái tay.
- **Payload** từ hàng đợi chỉ có `content_id`, `account`, `approved_hash`; client tự gọi
  `load_video(content_id)` để lấy `Video` (tệp + tiêu đề + mô tả + tag). Chỉ Publisher
  (code) gọi client này, và chỉ sau khi Giám đốc duyệt.

### Giới hạn còn lại

- **Chưa đăng video thật** trong repo này: cần access token của kênh và một lượt duyệt
  (tiêu chí T014 còn mở). POC T004 (Q5) **chưa có kết luận** ⇒ chưa đăng công khai.
- **Chưa audit project Google Cloud**: nếu Google khóa video riêng tư từ project chưa
  audit thì `video_id` vẫn trả về nhưng video có thể không xem được; đó chính là câu hỏi Q5.
- **Tải lại từ đầu**: khi gặp 308 hoặc lỗi mạng giữa lúc `PUT`, lần thử sau mở **phiên
  mới** và gửi lại toàn bộ tệp (không nối tiếp theo `Range`). Đúng nhưng tốn thời gian và
  hạn mức với video lớn; hàng đợi giới hạn tối đa 6 lần gọi.
- **Đọc cả tệp vào bộ nhớ** (`max_upload_bytes` mặc định 256 MiB) và transport nhận `bytes`;
  video dài/nặng cần transport phát trực tiếp, chưa hỗ trợ.
- **Description bị thêm dấu khóa** `[ops-key: …]` sau nội dung đã duyệt; tiêu đề/tag/mô tả
  vẫn là nội dung đã duyệt, chỉ thêm dòng dấu khóa ở cuối.
- `find_by_key` phụ thuộc **chỉ mục tìm kiếm của YouTube** (có độ trễ vài phút sau khi
  đăng), nên ngay sau khi tải lên thành công mà job chưa kịp ghi `sent` thì lần thử lại
  vẫn có thể đăng lặp. Chưa có chỉ mục cục bộ để bịt khe này. Mỗi lần tra tốn **100 đơn vị
  hạn mức** cho `search.list` (cộng 1 cho `videos.list`), nên chỉ tra khi cần chống trùng.
- **Giới hạn của tìm kiếm chống trùng**: `search.list` **token hóa** từ khóa (client gửi
  phần sau `::` của khóa, YouTube tách từ và có thể khớp một phần) và chỉ trả **top-N**
  kết quả mới nhất — N là `search_max_results`, mặc định 10, tối đa 50. Client chỉ xác
  minh dấu khóa trong N kết quả đó, nên bài đã đăng nằm ngoài top-N sẽ **không được tìm
  thấy** và có thể bị đăng lặp; tăng N làm tăng hạn mức phải trả. Xác minh dấu khóa chỉ
  chống **dương tính giả** (kết quả tìm mờ), không bù được **âm tính giả** này.
- Tổng độ dài tag được tính **cả dấu phẩy nối** (`len(",".join(tags))`), đúng như giới hạn
  500 ký tự của YouTube; tag bị cắt khoảng trắng và tag rỗng bị bỏ.
- Access token được **cắt khoảng trắng đầu/cuối** khi lưu; nơi gọi vẫn phải truyền token
  sạch và làm mới sau khoảng 1 giờ (xem mục Hành vi ở trên).
- Chưa hỗ trợ **thumbnail, phụ đề, playlist, `containsSyntheticMedia`** (nhãn AI, mục 6.3
  thiết kế) và chưa đăng Shorts riêng — mọi video đi qua cùng một luồng `videos.insert`.

## Đăng thử một bài bằng một lệnh (`scripts/ops-publish-trial.py`)

Lệnh cho Giám đốc chạy thử T014 (một video riêng tư) hoặc T015 (một bài chữ) **qua đúng
hàng đợi**. Mặc định là **dry-run**: kiểm tra đầu vào, in kế hoạch và hash nội dung,
**không gọi mạng, không tạo DB**.

```sh
python3 scripts/ops-publish-trial.py --platform youtube \
  --token-file ~/ops/youtube-token --video ~/ops/video-thu.mp4 --title "Video thử riêng tư"

python3 scripts/ops-publish-trial.py --platform facebook \
  --token-file ~/ops/fb-page-token --page-id 1234567890 --text "Bài thử trên Page thử nghiệm"
```

- Token đọc từ tệp **ngoài repo**, quyền không rộng hơn `600`; tệp nằm trong repo hoặc
  quyền rộng hơn bị từ chối. Script không đọc biến môi trường, không ghi token ở đâu và
  che token trong mọi thông điệp lỗi.
- `--db` mặc định ở thư mục tạm (`$TMPDIR/ops-publish-trial.db`) và bị từ chối nếu trỏ
  vào repo.
- DB phải **dành riêng cho đăng thử**: ở đường đăng thật (`--yes` + hash khớp), nếu DB
  còn job của nội dung khác chưa xong (`queued`/`sending`) thì script từ chối (mã thoát
  `2`, liệt kê `content_id` của các job đó) trước khi in kế hoạch, ghi DB hoặc gọi mạng —
  vì `publish_due` xử lý mọi job đến hạn còn loader trong script bỏ qua `content_id`.
  Không trỏ `--db` vào hàng đợi dịch vụ đang chạy.
- **Đăng thật** chỉ khi dán lại đúng hash mà dry-run in ra, kèm `--yes`:
  `… --yes --approved-hash <hash>`. Đây là bước duyệt của Giám đốc; hash lệch thì script
  dừng trước khi `approve`.
- Đường đăng dùng `OpsQueue.approve` rồi `publish_due`, nên vẫn giữ khóa chống trùng,
  kiểm tra hash hai lần và trạng thái job; kết quả in `state` và `remote_id`.
- YouTube **luôn riêng tư** (script không có cờ công khai); Facebook chỉ đăng chữ.
- Test: `python3 -m unittest discover -s scripts -p 'test_*.py'` — 21 test với transport
  giả, không gọi mạng. Lần chạy với token thật vẫn là việc của Giám đốc (tiêu chí
  T014/T015 còn mở).

## Vận hành service Ops

Compose chạy `runner.py` bằng user không phải root, không mở port và không mount
Docker socket. Vòng lặp cập nhật `/tmp/ops-heartbeat` mỗi 10 giây; Docker đánh dấu
unhealthy khi heartbeat từ 45 giây trở lên. Deploy chỉ thành công khi Hermes và Ops
đều chạy và Ops healthy. Volume `ops-data` được dành cho dữ liệu bền vững về sau; volume `content-data` mount tại
`/packages` để Ops và Video Factory dùng chung gói nội dung (xem mục Gói nội dung).
Thiếu `ops.env` không cản khởi động; nếu có file, deploy đặt quyền 600 và không yêu
cầu key YouTube/Meta. Hiện chưa có nguồn nội dung/hash thật nên service chỉ chạy
heartbeat, không tạo hoặc duyệt job và không gửi bài. Chưa có nguồn hạn token phù hợp
nên chưa lên lịch cảnh báo hạn token. Trạng thái healthy chỉ chứng minh tiến trình
đang chạy, không chứng minh khả năng đăng hoặc cảnh báo token.

### Chạy thử và xác minh sau deploy

Chạy test ở trên. Sau khi merge và CD hoàn tất, trên máy chủ tại thư mục
`~/marketing-deploy/current/infra`, dùng `docker compose ps` để xác nhận Hermes
đang chạy và Ops `healthy`; xem log Ops bằng `docker compose logs --tail=50 ops`.
Chỉ kiểm tra server sau khi deploy được cho phép. Khi chưa có nguồn nội dung thật,
không có bài nào được đăng trong lần thử này.

### Rollback và dừng Ops

- Nếu deploy mới không khởi động được hoặc healthcheck thất bại, `scripts/deploy.sh`
  tự trỏ `current` về release trước và khởi chạy lại release đó. Nếu không có release
  trước, cần người vận hành xử lý; bước khởi chạy rollback cũng có thể thất bại.
- Rollback thủ công: mở GitHub Actions → Deploy → Run workflow, nhập SHA hoặc tag của
  release tốt trước đó vào `ref`. Workflow chạy lại CI trước khi deploy release đó.
- Để dừng riêng Ops trên máy chủ, trong `~/marketing-deploy/current/infra` chạy
  `docker compose stop ops`; Hermes tiếp tục chạy, volume vẫn được giữ. Lệnh
  `docker compose up -d ops` khởi động lại Ops; deploy kế tiếp cũng có thể khởi động
  lại service. Trong khi Ops dừng, healthcheck của release này sẽ thất bại.
