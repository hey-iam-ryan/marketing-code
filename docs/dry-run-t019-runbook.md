# Hướng dẫn chuẩn bị dry-run T019 (đăng thử một gói)

Tài liệu cho người chạy (Giám đốc/Hậu). Chỉ **chuẩn bị**: chưa có lượt chạy nào được ghi
nhận, nên không tick tiêu chí nào của T019 từ tài liệu này. Chỉ ghi **tên** biến; không
dán giá trị token vào Issue, chat hay log.

## 1. Phạm vi thực tế

T019 gốc: một tuần, ba nền tảng (YouTube, Telegram Channel, X Web Intent). Hiện runner
chỉ gắn **Telegram Channel** (T038); YouTube (T014) và X (T016) chưa gắn vào vòng lặp.
Vì vậy chia hai giai đoạn:

| Giai đoạn | Nội dung | Làm được khi |
|---|---|---|
| A. Diễn tập Telegram | Một gói đi từ ✅ tới `sent`, không trùng; thử dừng giữa chừng | #125 và #140 đã merge và deploy |
| B. Một tuần ba nền tảng | Tiêu chí gốc của T019 | T014, T016, T017 xong và được gắn vào runner |

Chỉ giai đoạn A nằm trong tài liệu này.

## 2. Điều kiện trước khi chạy (đối chiếu trạng thái thật)

- [ ] PR #125 (Dispatcher, hai nút duyệt) và PR #140 (T038, gắn Telegram) **đã merge và deploy**.
  CD tắt mặc định (`DEPLOY_ENABLED`): bật có chủ đích, theo `AGENTS.md`.
- [ ] Một **kênh Telegram riêng để thử** (không dùng kênh thật); bot của Ops là admin có quyền đăng.
- [ ] `secrets/ops.env` (quyền 600): `TELEGRAM_CHANNEL_BOT_TOKEN`, `TELEGRAM_OWNER_ID`
  (ID số của Giám đốc). Nếu dùng Dispatcher: `PLANNER_GITHUB_TOKEN`.
- [ ] `shared/settings.env`: `TELEGRAM_CHANNEL_CHAT_ID`, `TELEGRAM_CHANNEL_TARGET=telegram-channel`,
  `APPROVAL_ENABLED=1`, `APPROVAL_TELEGRAM_CHAT_ID`, `APPROVAL_TELEGRAM_THREAD_ID` (topic `#duyệt`),
  `APPROVAL_TARGET_QUEUES=telegram-channel=/data/ops.db`, `PACKAGES_ROOT=/packages`.
- [ ] Hàng đợi `telegram-channel` **chỉ chứa tài khoản Telegram** (`publish_due` chưa lọc theo tài khoản).
- [ ] Có gói thật trong `/packages/<content_id>/` với `captions/telegram.txt`
  (tạo bằng `python3 -m content.run_package --package <content_id> --root <PACKAGES_ROOT>`).
  Gói chỉ có chữ và chưa chạy `run_package` sẽ `failed`, không đăng nội dung khác.
- [ ] Chạy test cục bộ: `python3 -m unittest discover -s services/ops -p 'test_*.py'`.

Chưa kiểm chứng: gói chỉ có chữ đi qua `run_package` mà không cần `video.mp4`. Thử ở
bước 3.1 trước khi gửi duyệt.

## 3. Các bước diễn tập

### 3.1. Dựng gói và kiểm tra trước (không gọi Telegram)

1. Tạo gói và caption bằng `content.run_package`; mở `captions/telegram.txt` kiểm tra nội dung.
2. Nếu bước này lỗi vì thiếu `video.mp4`, **dừng và ghi lại** (đó là khoảng trống cần task riêng).

#### Cách thay thế khi chưa có gói và chưa có `MODEL_*`

Khi chưa có gói thật (chưa chạy `content.run_text`) và máy chưa có `MODEL_CHEAP` /
`OPENROUTER_API_KEY` (hoặc đã hết hạn mức), dựng **một gói thử chỉ có chữ** bằng công cụ
không LLM, không gọi Telegram:

1. Kiểm tra trước (mặc định, không ghi gì — in `package_hash` sẽ có):
   `python3 scripts/ops-package-trial.py --root <PACKAGES_ROOT> --content-id vn-9001 --text "<caption>"`
   (hoặc `--text-file <tệp UTF-8>` khi caption nhiều dòng).
2. Đối chiếu caption trong bản in rồi thêm `--yes` để ghi `captions/telegram.txt` và
   `manifest.json` (`state: packaged`, `targets: telegram-channel`). Công cụ **từ chối** ghi
   đè: thư mục gói đã có (kể cả rỗng) hoặc là symlink thì báo lỗi; xóa gói thử bằng tay nếu
   muốn dựng lại.
3. `ApprovalService.post_request("<content_id>")` nhận gói này: manifest hợp lệ,
   `current_hash_of` khớp `package_hash`, và `targets` không rỗng — đúng các điều kiện
   `approvals.py` kiểm tra. Caption bị giới hạn 4096 đơn vị UTF-16 như `telegram_channel`.

Chạy trên server: image Ops chỉ có file lõi, không có `scripts/`, nên copy script vào
container rồi chạy với `PYTHONPATH=/app` (kho gói trong container là `/packages`):

```sh
cd ~/marketing-deploy/current/infra
docker compose cp ../scripts/ops-package-trial.py ops:/tmp/ops-package-trial.py
docker compose exec -e PYTHONPATH=/app ops python3 /tmp/ops-package-trial.py \
  --root /packages --content-id vn-9001 --text "<caption>"          # kiểm tra, không ghi
docker compose exec -e PYTHONPATH=/app ops python3 /tmp/ops-package-trial.py \
  --root /packages --content-id vn-9001 --text "<caption>" --yes    # ghi thật
```

Giới hạn: công cụ **bỏ qua** caption + QA của `content.run_package` và không tạo
`script.yaml`/`report.json`/media. Vì vậy nó **không** xác minh mục "gói chỉ có chữ đi qua
`run_package` mà không cần `video.mp4`" ở mục 2 — mục đó vẫn phải thử bằng `run_package`
khi có model. Nó chỉ dựng đầu vào cho mục 3.2–3.3, không thay bước duyệt.

### 3.2. Gửi yêu cầu duyệt và duyệt

1. Đường chính: Dispatcher tạo yêu cầu từ thẻ nguồn (`tt:ready` có khối brief YAML) và
   gửi vào topic `#duyệt`. Đường thủ công qua `ApprovalService.post_request(<content_id>)`
   là API có thật nhưng **chưa chạy thử trên server**; dùng khi chưa bật Dispatcher.
2. Giám đốc (đúng `TELEGRAM_OWNER_ID`) bấm ✅ trên tin nhắn trong `#duyệt`.
3. Người khác bấm: phải bị từ chối, không có job.

### 3.3. Quan sát một gói đi tới đã đăng

1. Log Ops lúc khởi động có dòng đã gắn Telegram Channel (không có token).
2. Kênh thử có **đúng một** tin có nội dung của `captions/telegram.txt`.
3. `OpsQueue.get(<content_id>, telegram-channel)` cho `state=sent`, `remote_id` là `message_id`.
4. Bấm ✅ lần nữa: vẫn một tin, không có tin thứ hai.
5. Sửa file gói sau khi duyệt rồi để job chạy: job phải `failed`, không có tin mới.

### 3.4. Thử tắt giữa chừng (tiêu chí "không đăng trùng")

Cửa sổ trạng thái `sending` chỉ vài mili-giây, không bắt được bằng tay. Bằng chứng
chính là test `test_restart_while_sending_without_lookup_fails_closed`. Mô phỏng trên **DB
thử** (không phải DB đang chạy thật):

1. Dừng Ops (`docker compose stop ops`), sao lưu DB, đưa một job thử về `sending` trên bản sao.
2. Khởi động lại Ops trên bản sao.
3. Kỳ vọng: job thành `failed` với thông báo không xác minh được; **không** có tin mới trên kênh.
4. Hệ quả cần biết: Telegram Bot API không tra cứu được theo khóa, nên Ops **không tự đăng
   lại**; người vận hành kiểm tra kênh rồi đăng tay nếu cần. Lỗi gửi tạm thời (mạng) cũng
   không tự thử lại.

## 4. Ghi kết quả

- Mỗi bước ở mục 3.2–3.4: kết quả, thời điểm, `content_id`. Không ghi token, không dán log thô có ID nhạy cảm.
- Chỉ tick tiêu chí T019 trong PR riêng, kèm bằng chứng lượt chạy thật. Vì giai đoạn B
  chưa làm được, T019 chưa thể `xong` chỉ nhờ giai đoạn A.

## 5. Rollback

Xóa `TELEGRAM_CHANNEL_CHAT_ID` rồi khởi động lại Ops: không gắn binding, job đã duyệt nằm
nguyên trong hàng đợi. Dừng riêng Ops: `docker compose stop ops` trong
`~/marketing-deploy/current/infra`. Xóa tin trên kênh thử sau khi xác minh.

## 6. Việc còn thiếu để làm giai đoạn B

- Gắn YouTube (T014) và X Web Intent (T016) vào runner; mỗi nền tảng một hàng đợi riêng.
- Chỉ mục `khóa → message_id` thật nếu muốn Telegram tự thử lại an toàn.
- Cần quyết định cách tính "một tuần": số gói/ngày và ai duyệt.
