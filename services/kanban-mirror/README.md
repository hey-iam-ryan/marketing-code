# Service phản chiếu Kanban

Service nhỏ (chỉ thư viện chuẩn) đọc **dòng thời gian job** do Dispatcher Ops ghi trên volume
`ops-status` rồi phản chiếu mỗi video thành **một thẻ** trên board Kanban của Hermes Agent. Thẻ
hiển thị cột theo bước hiện tại, người phụ trách, bảng chi tiết (giây từng bước, lần thử, lỗi cuối,
điểm Brand Guard, thời gian chờ duyệt, link đăng) và dòng thời gian là bình luận theo từng sự kiện.

## An toàn

- **Board chỉ để xem.** Compose đặt `HERMES_KANBAN_DISPATCH_IN_GATEWAY=false` cho service `hermes`
  để bộ điều phối Kanban không bao giờ nhận, reclaim hay khởi chạy agent cho thẻ phản chiếu.
- Assignee là **tên hiển thị của nhân viên** (`✍️ Copywriter`, `🛡️ Brand Guard`,
  `🎬 Dựng video`, `📦 Đóng gói`, `📌 Publisher`, `👔 Giám đốc`), không phải profile
  Hermes — chốt chặn thứ hai nếu ai đó bật lại bộ điều phối.
- Board tự đặt nhận diện: tên **Phòng Marketing**, icon 🎬, mô tả một dòng; và đặt
  `phong-marketing` làm **board hiện tại** để dashboard không mở nhầm board `default`
  rỗng (`KANBAN_MIRROR_SWITCH_CURRENT`, mặc định bật). Hermes không dùng Kanban cho
  việc của nó và bộ điều phối đã tắt nên đổi board hiện tại là an toàn.
- Mirror **không bao giờ** gọi `unblock`, `promote` hay `reopen-review` (các lệnh này đưa thẻ về
  `ready`) và **không bao giờ** tạo thẻ ở `ready`. Hermes v0.22.5 ánh xạ
  `create --initial-status running` thành `ready` (`initial_task_state`), nên mọi bước đang chạy
  đều tạo bằng **`--triage`**; job đã ở bước cuối (đã đăng, từ chối, chờ duyệt) tạo
  bằng **`--initial-status blocked`**. Chỉ `blocked` và `triage` là trạng thái khởi tạo an toàn.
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

| Bước Dispatcher | Cột Kanban | Tiêu đề / cách chuyển |
|---|---|---|
| `new` | Triage | `✍️ Đang viết · <content_id> · …` bằng `create --triage` |
| `text_done` | Triage | `🛡️ Chấm Brand Guard · …`, cập nhật bằng `edit --title` |
| `rendering` | Triage | `🎬 Đang dựng · …`, cập nhật bằng `edit --title` |
| `rendered` | Triage | `📦 Đóng gói · …`, cập nhật bằng `edit --title` |
| `packaged` | Triage | `⏳ Chờ duyệt gói · …`, cập nhật bằng `edit --title` |
| `script_review`, `package_review` | Blocked | `⏳ Chờ duyệt kịch bản/gói · …`, tạo thẳng bằng `create --initial-status blocked` |
| `queued` | Done | `📌 Chờ đăng · …`, có link đăng thì `✅ Đã đăng · …`; `complete --result …` |
| `rejected` | Blocked | `⛔ Bị từ chối · …`, tạo thẳng bằng `create --initial-status blocked` |
| job dừng sau số lần thử tối đa | Blocked | `🔴 Cần xử lý · …`, cùng cách trên |

**Vì sao chờ duyệt nằm ở Blocked, không phải Review?** Hermes v0.22.5 chỉ cho
`request-review` và `block` đi từ `running`/`ready`, còn `complete` nhận
`running|ready|blocked|review`; `create` chỉ nhận `triage` hoặc
`--initial-status blocked` (`running` bị ánh xạ thành `ready`). Không có lệnh CLI nào
đưa thẻ từ `triage`/`blocked` sang `review` mà không tạo `ready` trước. Mirror thà để
thẻ chờ duyệt ở **Blocked** với tiêu đề `⏳ Chờ duyệt …`, assignee `👔 Giám đốc` và ưu
tiên cao nhất, còn hơn tạo `ready` — vì `ready` là tín hiệu bộ điều phối có thể nhận.
Khi Hermes có lệnh chuyển an toàn sang `review`, chỉ cần đổi `desired_status`. Vì
`create --initial-status blocked` không nhận `block_kind`, thân thẻ ghi rõ
`needs_input` (chờ duyệt) hoặc `capability` (lỗi/từ chối) để Giám đốc phân loại.

Ưu tiên (`--priority`, Hermes sắp giảm dần): chờ Giám đốc **3**, lỗi/bị chặn **2**,
đang chạy **1**, đã xong **0** — việc cần chú ý nằm trên cùng.

Mọi bước **đang chạy** đều ở Triage; tên bước nằm ở tiêu đề nên board vẫn thấy tiến độ mà
không cần trạng thái `running` (thứ v0.22.5 biến thành `ready`). Mirror lưu **trạng thái
vật lý nó muốn** (Triage/Blocked/Done), không lấy trạng thái CLI trả về.

CLI Kanban không có lệnh đặt trạng thái tuỳ ý, nên khi cần đi **ngược** hoặc sang một
cột mà lệnh an toàn không đạt tới (ví dụ `script_review` → `rendering`, hoặc
`triage` → `blocked`), mirror **archive thẻ cũ** rồi tạo thẻ mới với khóa
`--idempotency-key ops:<content_id>:g<cycle>` (thế hệ tăng mỗi lần tạo lại) và phát lại
toàn bộ sự kiện thành bình luận. `archive` báo "already archived" được coi là thành
công. Mỗi chuyển thật của Dispatcher chỉ tạo lại **một lần**: không có sự kiện mới thì
nhịp sau không archive/create nữa. Nhờ vậy trên board luôn có **đúng một thẻ chưa
archive** cho mỗi `content_id`, không cần `unblock`/`promote`, và không bao giờ có thẻ
`ready`. Job đã ở bước cuối ngay lần đầu thấy (đã đăng, bị từ chối, chờ duyệt) được tạo
thẳng ở trạng thái an toàn đích thay vì tạo Triage rồi chuyển.

Lỗi CLI chỉ ghi log và thử lại nhịp sau; vòng lặp không chết. Bình luận chỉ được ghi khi sự kiện
có `id` lớn hơn `last_event_id` đã lưu, nên khởi động lại không tạo bình luận trùng. Mỗi sự
kiện là một bình luận của persona bước đích, dạng `⏳ Đang viết → Chờ duyệt kịch bản (42s)`
kèm ghi chú đã làm sạch; không bao giờ ghi trùng.

## Trên board trông thế nào

Board có tên **Phòng Marketing**, icon 🎬 và mô tả
"Dây chuyền video: mỗi thẻ là một video, chỉ để xem; duyệt bằng nút Telegram".
Dashboard mở thẳng board này; mỗi video là một thẻ, cột theo bước, tiêu đề ≤ 80 ký tự.

```text
Triage
┌──────────────────────────────────────────────────────────────┐
│ 🎬 Đang dựng · vn-0204 · Vì sao Einstein nổi tiếng          │
│ 👤 🎬 Dựng video · P1 · 💬 4 bình luận                       │
└──────────────────────────────────────────────────────────────┘

Blocked
┌──────────────────────────────────────────────────────────────┐
│ ⏳ Chờ duyệt kịch bản · vn-0205 · Một ngày ở Đà Lạt          │
│ 👤 👔 Giám đốc · P3                                          │
└──────────────────────────────────────────────────────────────┘
```

Thân thẻ của video đầu tiên:

```markdown
**Thẻ #204** · [Issue #204](https://github.com/hey-iam-ryan/marketing-code/issues/204)
**Video:** Vì sao Einstein nổi tiếng
**Mã nội dung:** `vn-0204`
**Bước hiện tại:** 🎬 Đang dựng
**Brand Guard:** 4/5, ngưỡng 4 (đạt)
**Duyệt:** kịch bản: đã duyệt sau 12 phút 0 giây
**Lỗi cuối:** không có
**Cập nhật:** 14:20 17/11

| Bước | Bắt đầu | Giây | Lần thử |
| --- | --- | --- | --- |
| ✍️ Đang viết → 🛡️ Chấm Brand Guard | 14:02 17/11 | 48 | 1 |
| 🛡️ Chấm Brand Guard → ⏳ Chờ duyệt kịch bản | 14:03 17/11 | 61 | 1 |
```

Thẻ ghim **📊 Nút thắt 7 ngày** nằm cùng board, ví dụ:

```markdown
**Nút thắt 7 ngày** (cửa sổ báo cáo tuần)

**Bước chậm:**
- 🎬 Đang dựng → 📦 Đóng gói: trung vị 10 phút, p90 14 phút (3 lượt)

**Nhiều lần thử/lỗi:** render · 9 lần thử lại · 4 lỗi

**Lỗi hay gặp:**
- render lỗi mạng (2)

**Chờ duyệt:** kịch bản trung vị 2 phút, p90 4 phút (3); gói trung vị 15 phút, p90 19 phút (2)
**Video qua bước:** ✍️ Đang viết 9 · 🎬 Đang dựng 9 · 📌 Chờ đăng 3
```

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

Ops cũng ghi **nguyên tử** `/ops-status/kanban-bottleneck.json`
(`KANBAN_BOTTLENECK_FILE`) tối đa **15 phút một lần**, đúng dict "Nút thắt" của báo
cáo tuần (`bottleneck_section_from_env`): bước chậm (trung vị/p90), bước nhiều lần
thử/lỗi, lỗi hay gặp, thời gian chờ duyệt và số video qua bước. Ops là **người ghi
duy nhất**; mirror chỉ đọc.

## Thẻ ghim "Nút thắt 7 ngày"

Mirror giữ đúng một thẻ `📊 Nút thắt 7 ngày` trên cùng board (khóa idempotency
`ops:summary:bottleneck:g<cycle>`, tạo bằng `--triage`, không bao giờ `ready`), assignee
`👔 Giám đốc`, ưu tiên cao nhất. Thân thẻ là số liệu trong tệp nút thắt; mirror chỉ gọi
`edit --body` khi **nội dung đổi** (bỏ `generated_at` khỏi thân nên cùng số liệu thì
không sửa). Tệp thiếu/hỏng thì giữ nguyên thẻ cũ.

## Trạng thái của mirror

`/state/state.json` trên volume riêng `kanban-mirror-state` (ngoài `HERMES_HOME`), ghi nguyên tử
(tệp tạm + `os.replace`):

```json
{
  "version": 1,
  "board": "phong-marketing",
  "summary": {"task_id": "t_sum1", "body_hash": "…", "cycle": 1},
  "jobs": {
    "vn-0001": {
      "task_id": "t_ab12",
      "status": "blocked",
      "assignee": "👔 Giám đốc",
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
| `KANBAN_MIRROR_SWITCH_CURRENT` | bật | Đặt `phong-marketing` làm board hiện tại khi board khác đang mở; `0`/`false` để tắt |
| `DISPATCHER_ACTIVITY_FILE` | `/ops-status/dispatcher-activity.json` | Tệp dòng thời gian Ops ghi (chỉ đọc) |
| `KANBAN_BOTTLENECK_FILE` | `/ops-status/kanban-bottleneck.json` | Tệp nút thắt Ops ghi (chỉ đọc) |
| `REPORT_TIMEZONE` | `Asia/Ho_Chi_Minh` | Múi giờ cho giờ trên thẻ và bình luận (`HH:MM dd/mm`) |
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
