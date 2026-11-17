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
  `ready`) và **không bao giờ** tạo thẻ ở `ready`: mỗi lần tạo dùng `--triage` hoặc
  `--initial-status running|blocked`.
- Không mở `kanban.db`, không ghi SQLite, không gọi mạng, không mount Docker socket, không token.
  Chỉ gọi CLI chính thức `hermes kanban …` bằng `subprocess` (không qua shell).
- Mọi chuỗi lấy từ dòng thời gian được làm sạch lần nữa: bỏ URL, đường dẫn tuyệt đối, chuỗi giống
  token, chat id Telegram; tiêu đề lọc markdown/HTML và cắt ngắn.

## Ánh xạ trạng thái

| Bước Dispatcher | Cột Kanban | Lệnh dùng |
|---|---|---|
| `new` | Triage | `create --triage` |
| `text_done`, `rendering`, `rendered`, `packaged` | Running | `create --initial-status running` |
| `script_review`, `package_review` | Review | `request-review --force` (từ `running`) |
| `queued` | Done | `complete --result …` |
| `rejected` hoặc job đã dừng sau số lần thử tối đa | Blocked | `create --initial-status blocked` / `block --kind capability` |

CLI Kanban không có lệnh đặt trạng thái tuỳ ý, nên khi cần đi **ngược** về một cột mà các lệnh an
toàn không đạt tới (ví dụ `script_review` → `rendering`, hoặc `new` → `text_done`), mirror
**archive thẻ cũ** rồi tạo thẻ mới với cùng khóa `--idempotency-key ops:<content_id>` và phát lại
toàn bộ sự kiện thành bình luận. Nhờ vậy trên board luôn có **đúng một thẻ chưa archive** cho mỗi
`content_id`, không cần `unblock`/`promote`, và không bao giờ có thẻ `ready`.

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

`$HERMES_HOME/kanban-mirror/state.json`, ghi nguyên tử (tệp tạm + `os.replace`):

```json
{
  "version": 1,
  "board": "phong-marketing",
  "jobs": {
    "vn-0001": {
      "task_id": "t_ab12",
      "status": "running",
      "assignee": "Dung video",
      "last_event_id": 7,
      "body_hash": "…",
      "title_hash": "…",
      "cycle": 2,
      "last_seen_at": 1800000000.0
    }
  }
}
```

Tệp này là nguồn chống trùng khi khởi động lại. Nếu mất tệp, `create` với khóa
`ops:<content_id>` vẫn trả thẻ đang có (trừ khi đã archive) nên không sinh thẻ thứ hai, nhưng
bình luận cũ có thể được phát lại.

## Biến môi trường

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `KANBAN_MIRROR_ENABLED` | tắt | `1`/`true`/`yes`/`on` để chạy; tắt thì service thoát 0 |
| `KANBAN_MIRROR_BOARD` | `phong-marketing` | Slug board; service tự tạo board "Phòng Marketing" nếu chưa có |
| `KANBAN_MIRROR_INTERVAL_SECONDS` | `30` | Nhịp phản chiếu, kẹp trong 10–3600 giây |
| `DISPATCHER_ACTIVITY_FILE` | `/ops-status/dispatcher-activity.json` | Tệp dòng thời gian Ops ghi (chỉ đọc) |
| `HERMES_HOME` | `/opt/data` | Nơi CLI ghi `kanban.db` và mirror ghi state |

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
