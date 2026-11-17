# Service phản chiếu Kanban

Service nhỏ (chỉ thư viện chuẩn) đọc **dòng thời gian job** do Dispatcher Ops ghi trên volume
`ops-status` rồi phản chiếu mỗi video thành **một thẻ** trên board Kanban của Hermes Agent. Thẻ
hiển thị cột theo bước hiện tại, người phụ trách, bảng chi tiết (giây từng bước, lần thử, lỗi cuối,
điểm Brand Guard, thời gian chờ duyệt, link đăng) và dòng thời gian là bình luận theo từng sự kiện.

## An toàn

- **Board chỉ để xem.** Compose đặt `HERMES_KANBAN_DISPATCH_IN_GATEWAY=false` cho service `hermes`
  để bộ điều phối Kanban không bao giờ nhận, reclaim hay khởi chạy agent cho thẻ phản chiếu.
- Assignee là **tên nhân viên** (`Copywriter`, `Brand Guard`, `Dung video`, `Dong goi`, `Publisher`),
  không phải profile Hermes — chốt chặn thứ hai nếu ai đó bật lại bộ điều phối.
- Mirror **không bao giờ** gọi `unblock`, `promote` hay `reopen-review` (các lệnh này đưa thẻ về
  `ready`) và **không bao giờ** tạo thẻ ở `ready`. Hermes v0.22.5 ánh xạ
  `create --initial-status running` thành `ready` (`initial_task_state`), nên mọi bước đang chạy
  đều tạo bằng **`--triage`**; chỉ `blocked` và `triage` là trạng thái khởi tạo an toàn.
- Không mở `kanban.db`, không ghi SQLite, không gọi mạng, không mount Docker socket, không token.
  Service **chỉ gọi CLI chính thức `hermes kanban …`** bằng `subprocess` (không qua shell).
- Compose ghi đè `entrypoint` của image Hermes để chạy thẳng `python3 /mirror/mirror.py`, đặt
  `HERMES_SKIP_CONFIG_MIGRATION=1`; hook cấu hình/migration của image không chạy trên home dùng
  chung. State/idempotency của mirror nằm ngoài `HERMES_HOME`, trên volume `kanban-mirror-state`
  (mặc định `/state/state.json`).
- Chỉ một tiến trình mirror chạy tại một thời điểm: khóa `flock` cạnh tệp state; tiến trình thứ
  hai log cảnh báo và thoát 0 thay vì tranh nhau ghi thẻ.
- Mọi chuỗi lấy từ dòng thời gian được làm sạch lần nữa: bỏ URL, đường dẫn tuyệt đối, chuỗi giống
  token, chat id Telegram (cả id âm lẫn id dương); tiêu đề lọc markdown/HTML và cắt ngắn.

## Ánh xạ trạng thái

| Bước Dispatcher | Cột Kanban | Tiêu đề / lệnh dùng |
|---|---|---|
| `new` | Triage | `🆕 Mới nhận · <content_id> · …` bằng `create --triage` |
| `text_done` | Triage | `✍️ Đã viết kịch bản · …`, cập nhật bằng `edit --title` |
| `rendering` | Triage | `🎬 Đang dựng · …`, cập nhật bằng `edit --title` |
| `rendered` | Triage | `🎬 Đã dựng xong · …`, cập nhật bằng `edit --title` |
| `packaged` | Triage | `📦 Đã đóng gói · …`, cập nhật bằng `edit --title` |
| `script_review`, `package_review` | Review | `request-review --force` từ Triage |
| `queued` | Done | `complete --result …` |
| `rejected` hoặc job đã dừng sau số lần thử tối đa | Blocked | `block --kind capability` |

Mọi bước **đang chạy** đều ở Triage; tên bước nằm ở tiêu đề nên board vẫn thấy tiến độ mà không
cần trạng thái `running` (thứ v0.22.5 biến thành `ready`). Mirror lưu **trạng thái nó muốn**
(Triage/Review/Blocked/Done), không lấy trạng thái CLI trả về.

CLI Kanban không có lệnh đặt trạng thái tuỳ ý, nên khi cần đi **ngược** về một cột mà các lệnh an
toàn không đạt tới (ví dụ `script_review` → `rendering`), mirror **archive thẻ cũ** rồi tạo thẻ
mới với khóa `--idempotency-key ops:<content_id>:g<cycle>` (thế hệ tăng mỗi lần tạo lại) và phát
lại toàn bộ sự kiện thành bình luận. `archive` báo "already archived" được coi là thành công.
Mỗi chuyển thật của Dispatcher chỉ tạo lại **một lần**: không có sự kiện mới thì nhịp sau không
archive/create nữa. Nhờ vậy trên board luôn có **đúng một thẻ chưa archive** cho mỗi `content_id`,
không cần `unblock`/`promote`, và không bao giờ có thẻ `ready`.

Lỗi CLI chỉ ghi log và thử lại nhịp sau; vòng lặp không chết. Bình luận chỉ được ghi khi sự kiện
có `id` lớn hơn `last_event_id` đã lưu, nên khởi động lại không tạo bình luận trùng.

## Dữ liệu vào

Dispatcher ghi nguyên tử `/ops-status/dispatcher-activity.json` (`DISPATCHER_ACTIVITY_FILE`), gồm
job còn chạy hoặc kết thúc trong 7 ngày, tối đa 200 job và 50 sự kiện mỗi job. Mỗi job có:

- `content_id`, `card_number`, `title` (đã lọc), `state`, `active`, `stopped`, `step_attempts`;
- `last_error` đã làm sạch, `state_since`, `created_at`, `updated_at`;
- `brand_guard` (`score`, `threshold`, `passed`) nếu gói đã có `manifest.json`;
- `approvals` cho `script` và `package` (`state`, `sent_at`, `decided_at`, `wait_seconds`), do
  chính Ops đưa vào từ bộ nhớ tiến trình — mirror không mở DB duyệt;
- `publish_link` nếu hàng đợi đăng đã biết mã/link;
- `events`: `id`, `at`, `from`, `to`, `note` đã làm sạch, `seconds` của bước.

## Trạng thái của mirror

`/state/state.json` trên volume riêng `kanban-mirror-state` (ngoài `HERMES_HOME`), ghi nguyên tử
(tệp tạm + `os.replace`):

```json
{
  "version": 1,
  "board": "phong-marketing",
  "jobs": {
    "vn-0001": {
      "task_id": "t_ab12",
      "status": "triage",
      "assignee": "Dung video",
      "last_event_id": 7,
      "body_hash": "…",
      "title_hash": "…",
      "cycle": 2,
      "recreate_event": 4,
      "last_seen_at": 1800000000.0
    }
  }
}
```

`status` là trạng thái mirror **muốn**, không phải trạng thái CLI trả về. Tệp này là nguồn chống
trùng khi khởi động lại; khóa `flock` cạnh nó bảo đảm chỉ một tiến trình mirror chạy. Nếu mất
tệp, `create` với khóa `ops:<content_id>:g<cycle>` vẫn trả thẻ đang có (trừ khi đã archive) nên
không sinh thẻ thứ hai, nhưng bình luận cũ có thể được phát lại.

## Biến môi trường

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `KANBAN_MIRROR_ENABLED` | tắt | `1`/`true`/`yes`/`on` để chạy; tắt thì service thoát 0 |
| `KANBAN_MIRROR_BOARD` | `phong-marketing` | Slug board; service tự tạo board "Phòng Marketing" nếu chưa có |
| `KANBAN_MIRROR_INTERVAL_SECONDS` | `30` | Nhịp phản chiếu, kẹp trong 10–3600 giây |
| `DISPATCHER_ACTIVITY_FILE` | `/ops-status/dispatcher-activity.json` | Tệp dòng thời gian Ops ghi (chỉ đọc) |
| `HERMES_HOME` | `/opt/data` | Nơi CLI ghi `kanban.db`; **không** chứa state của mirror |
| `KANBAN_MIRROR_STATE_PATH` | `/state/state.json` | State/idempotency của mirror trên volume `kanban-mirror-state` |

## Chạy và kiểm tra

```sh
# Test (CLI hermes giả, không mạng)
python3 -m unittest discover -s services/kanban-mirror -p 'test_*.py'

# Trên server, sau khi deploy (COMPOSE_PROFILES có kanban)
docker compose -f infra/docker-compose.yml --profile kanban logs -f kanban-mirror
docker compose -f infra/docker-compose.yml exec hermes hermes kanban --board phong-marketing list --json
docker compose -f infra/docker-compose.yml exec hermes hermes kanban --board phong-marketing stats --json
```

Kiểm tra an toàn sau deploy: mọi thẻ phản chiếu phải có `assignee` là tên nhân viên và **không**
ở `ready`; `hermes kanban --board phong-marketing runs <task_id> --json` phải rỗng.
