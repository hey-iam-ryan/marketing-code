# Service phản chiếu Kanban

Service nhỏ (chỉ thư viện chuẩn) đọc **dòng thời gian job** do Dispatcher Ops ghi trên volume
`ops-status` rồi phản chiếu mỗi video thành **một thẻ** trên board Kanban của Hermes Agent. Thẻ
hiển thị cột theo bước hiện tại, người phụ trách, bảng chi tiết (giây từng bước, lần thử, lỗi cuối,
điểm Brand Guard, thời gian chờ duyệt, link đăng) và dòng thời gian là bình luận theo từng sự kiện.

Từ T069, service cũng là **bảng điều khiển**: thẻ do Giám đốc/Hermes tạo và kéo sang Ready được
chuyển thành yêu cầu cho Ops tạo Issue `loai:noi-dung`, rồi chính thẻ đó được nhận làm thẻ của
video. Xem mục [Tạo video từ board](#tạo-video-từ-board).

## An toàn

- **Board điều khiển bằng code, không bằng agent.** Compose đặt
  `HERMES_KANBAN_DISPATCH_IN_GATEWAY=false` cho service `hermes` để bộ điều phối Kanban không bao
  giờ nhận, reclaim hay khởi chạy agent cho bất kỳ thẻ nào; mọi bước chạy trong Ops.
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
  Service **chỉ gọi CLI chính thức `hermes kanban …`** bằng `subprocess` (không qua shell). Từ
  T069, service ghi `requests/` và đọc `results/` trên volume `kanban-intake`; quyền tạo/đóng
  Issue vẫn chỉ nằm ở Ops (`PLANNER_GITHUB_TOKEN`), mirror chỉ chuyển dữ liệu thẻ. Mirror chạy
  bằng root còn Ops chạy bằng user `ops`, nên tệp yêu cầu ghi mode **0644** và thư mục
  `requests/` tạo với **0755** để Ops đọc được.
- Thẻ do người tạo là **dữ liệu**: mirror ghi nguyên tiêu đề/thân thẻ vào tệp JSON (cắt theo giới
  hạn hợp đồng 120/8000 ký tự), không chạy lệnh, không gọi LLM, không đọc nội dung để quyết định.
  Ops mới là bên làm sạch và tạo Issue.
- Không log tiêu đề/thân thẻ hay lý do chứa nội dung; log chỉ có `task_id`, trạng thái và tên lỗi.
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
| `new` | Triage | `✍️ Writing · <content_id> · …` bằng `create --triage` |
| `text_done` | Triage | `🛡️ Brand Guard review · …`, cập nhật bằng `edit --title` |
| `rendering` | Triage | `🎬 Rendering · …`, cập nhật bằng `edit --title` |
| `rendered` | Triage | `📦 Packaging · …`, cập nhật bằng `edit --title` |
| `packaged` | Triage | `⏳ Package review · …`, cập nhật bằng `edit --title` |
| `script_review`, `package_review` | Blocked | `⏳ Script review` / `⏳ Package review · …`, tạo thẳng bằng `create --initial-status blocked` |
| `queued` | Done | `📌 Waiting to publish · …`, có link đăng thì `✅ Published · …`; `complete --result …` |
| `rejected` | Blocked | `⛔ Rejected · …`, tạo thẳng bằng `create --initial-status blocked` |
| job dừng sau số lần thử tối đa | Blocked | `🔴 Needs attention · …`, cùng cách trên |

**Vì sao chờ duyệt nằm ở Blocked, không phải Review?** Hermes v0.22.5 chỉ cho
`request-review` và `block` đi từ `running`/`ready`, còn `complete` nhận
`running|ready|blocked|review`; `create` chỉ nhận `triage` hoặc
`--initial-status blocked` (`running` bị ánh xạ thành `ready`). Không có lệnh CLI nào
đưa thẻ từ `triage`/`blocked` sang `review` mà không tạo `ready` trước. Mirror thà để
thẻ chờ duyệt ở **Blocked** với tiêu đề `⏳ Script review …` (hoặc `⏳ Package review …`),
assignee `👔 Giám đốc` và ưu tiên cao nhất, còn hơn tạo `ready` — vì `ready` là tín hiệu bộ
điều phối có thể nhận.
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
kiện là một bình luận của persona bước đích, dạng `⏳ Writing → Script review (42s)`
kèm ghi chú đã làm sạch; không bao giờ ghi trùng.

## Tạo video từ board

Giám đốc (hoặc Hermes bằng tool Kanban) tạo thẻ trên board **Phòng Marketing**, viết tiêu đề và
mô tả/brief, rồi kéo thẻ sang **Ready**. Bộ điều phối Kanban của Hermes đã tắt nên Ready không
khởi chạy agent; mirror đọc board mỗi nhịp và chuyển thẻ thành yêu cầu cho Ops:

```text
thẻ người tạo ở Ready ──mirror (không token)──► requests/<task_id>.json {action:"create"}
                                                          │
                                    Ops tạo Issue + ghi results/<task_id>.json
                                                          │
thẻ đó thành thẻ video ◄──mirror comment link + content_id, nhận thẻ (adopt)
```

Quy trình trên board:

1. **Nhịp đầu thấy thẻ ở Ready.** Mirror ghi **một** tệp yêu cầu `create` (nguyên tử, tên là
   `task_id`; bỏ qua nếu đã có request hoặc result), rồi **đưa thẻ ra khỏi Ready ngay** bằng
   `block --kind needs_input` và tiêu đề `⏳ Taking the job · …`. Mirror nhận cả tiền tố
   tiếng Việt cũ `⏳ Đang nhận việc` để thẻ đang chạy không bị lồng tiền tố. Thẻ của người vẫn còn nguyên.
2. **Ops tạo Issue.** Ops ghi `results/<task_id>.json` với `status:"created"`, số Issue và
   `content_id`.
3. **Nhận thẻ làm thẻ video.** Mirror bình luận **một lần** vào thẻ (link Issue + `content_id`)
   rồi ghi `content_id → task_id` vào state. Từ nhịp sau, luồng phản chiếu bình thường cập nhật
   tiêu đề, thân, người phụ trách và bình luận trên **chính thẻ của Giám đốc**; không tạo thẻ
   thứ hai cho cùng `content_id` (nếu đã có thẻ mirror cũ, thẻ đó được archive).
4. **Từ chối/lỗi.** Kết quả `rejected`/`error` được bình luận **một lần** và tiêu đề đổi thành
   `⛔ Not accepted: <lý do>`. Thẻ đã bị chặn `needs_input` từ bước 1 nên mirror **không gọi
   `block` lần hai**: v0.22.5 từ chối đặt lại `block_kind` trên thẻ đã blocked, và mirror ghi
   dấu `rejected` trong state thay vì thử lại mỗi nhịp. Chỉ thẻ còn `running|ready` mới được
   chặn bằng `block --kind capability`.
5. **Lưu trữ.** Giám đốc archive thẻ đã có kết quả `created`: mirror ghi **một** yêu cầu `cancel`;
   Ops đóng Issue, Dispatcher dừng job ("Thẻ đã đóng"), và mirror ngừng cập nhật thẻ đã lưu trữ.

**Vì sao thẻ được nhận vẫn nằm ở Blocked trong lúc chạy?** Hermes v0.22.5 không có lệnh chuyển an
toàn `blocked → triage` (`unblock` đưa về `ready`, còn archive rồi tạo lại sẽ mất thẻ của Giám
đốc). Mirror chọn **giữ thẻ của người**: thẻ ở Blocked, tiêu đề/thân/người phụ trách/bình luận
vẫn đổi theo từng bước, và `complete` đưa sang **Done** khi video đã đăng. Cột không nhảy theo
Triage như thẻ mirror tự tạo, nhưng không bao giờ có thẻ `ready` và không mất thẻ gốc. Khi
Hermes có lệnh chuyển an toàn sang Triage, chỉ cần đổi `_adopted_desired`.

**Chống trùng và quyền sở hữu.** `list --json` của v0.22.5 không trả khóa idempotency, nên mirror
nhận diện thẻ của mình bằng `created_by == "ops"` (mọi thẻ mirror tạo đều ghi `--created-by ops`)
**và** danh sách `task_id` đã lưu trong state (thẻ phản chiếu, thẻ tóm tắt, thẻ đã nhận). Thẻ có
`created_by` khác `ops` và chưa có trong state là thẻ người/Hermes tạo. Mỗi `task_id` chỉ có một
request đang chờ; kết quả cũ chặn request mới. State mất thì tệp `requests/`/`results/` và marker
`kanban:<task_id>` của Ops vẫn chặn tạo Issue trùng; bình luận có thể lặp lại như mọi lần mất state.

**Chốt chặn Ready.** Mỗi nhịp, mirror quét cả thẻ đang mở: thẻ do mirror sở hữu (kể cả thẻ vừa
được nhận) mà ở `ready` đều bị chặn `needs_input` ngay. Không lệnh nào của mirror gọi `unblock`,
`promote`, `reopen-review` hay `--initial-status running`.

Hợp đồng tệp đầy đủ (trường JSON, giới hạn, cách Ops xử lý) nằm ở
`services/ops/README.md`, mục "Nhận thẻ từ board Kanban".

## Trên board trông thế nào

Board có tên **Phòng Marketing**, icon 🎬 và mô tả
"Video pipeline: each card is one video; cards in Ready start the run; approvals use Telegram buttons".
Dashboard mở thẳng board này; mỗi video là một thẻ, cột theo bước, tiêu đề ≤ 80 ký tự.

```text
Triage
┌──────────────────────────────────────────────────────────────┐
│ 🎬 Rendering · vn-0204 · Vì sao Einstein nổi tiếng           │
│ 👤 🎬 Dựng video · P1 · 💬 4 bình luận                       │
└──────────────────────────────────────────────────────────────┘

Blocked
┌──────────────────────────────────────────────────────────────┐
│ ⏳ Script review · vn-0205 · Một ngày ở Đà Lạt               │
│ 👤 👔 Giám đốc · P3                                          │
└──────────────────────────────────────────────────────────────┘
```

Thân thẻ của video đầu tiên:

```markdown
**Card #204** · [Issue #204](https://github.com/hey-iam-ryan/marketing-code/issues/204)
**Video:** Vì sao Einstein nổi tiếng
**Content ID:** `vn-0204`
**Current step:** 🎬 Rendering
**Brand Guard:** 4/5, threshold 4 (passed)
**Approval:** script: approved after 12m 0s
**Last error:** none
**Updated:** 14:20 17/11

| Step | Started | Seconds | Attempt |
| --- | --- | --- | --- |
| ✍️ Writing → 🛡️ Brand Guard review | 14:02 17/11 | 48 | 1 |
| 🛡️ Brand Guard review → ⏳ Script review | 14:03 17/11 | 61 | 1 |
```

Thẻ ghim **📊 7-day bottleneck** nằm cùng board, ví dụ:

```markdown
**7-day bottleneck** (weekly reporting window)

**Slow steps:**
- 🎬 Rendering → 📦 Packaging: median 10m 0s, p90 14m 0s (3 runs)

**Most retries/errors:** render · 9 retries · 4 errors

**Frequent errors:**
- render lỗi mạng (2)

**Approvals:** script median 2m 0s, p90 4m 24s (3); package median 15m 0s, p90 19m 0s (2)
**Videos by step:** ✍️ Writing 9 · 🎬 Rendering 9 · 📌 Waiting to publish 3

**Views (7 days):**
- Average % watched: 54.2% (5 videos)
- Median views at 24h: 120 (4 videos)
- Videos published: 6
```

## Dữ liệu vào

Dispatcher ghi nguyên tử `/ops-status/dispatcher-activity.json` (`DISPATCHER_ACTIVITY_FILE`), gồm
job còn chạy hoặc kết thúc trong 7 ngày, tối đa 200 job và 50 sự kiện mỗi job. Mirror nhận
`version` là **số nguyên ≥ 1** (không nhận `true`/`false`, chuỗi hay số thực): Ops ghi bản
`2` từ T078 (thêm `gates`, `steps`, hash, `actor`, `videoId`/`publishAt`, `director` theo
kiểu cộng thêm), mirror bỏ qua trường lạ nên bản `1` và mọi bản mới hơn vẫn đọc được. Vì
vậy **tăng version không phải cách báo thay đổi phá vỡ tương thích**: mirror không phân
biệt bản 2 với bản 3, nên một thay đổi không tương thích phải dùng **trường mới** (giữ
nghĩa trường cũ) hoặc **tệp mới**, không chỉ nâng số version. Mỗi job có:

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
thử/lỗi, lỗi hay gặp, thời gian chờ duyệt và số video qua bước. Khi Analyst bật, tệp có thêm
khối `views` (`views_section_from_env`, đọc `ANALYST_DB` chỉ đọc) cho video YouTube đăng trong
7 ngày: `published`, `avg_view_percentage` (trung bình tỉ lệ xem của snapshot mới nhất),
`median_views_24h` (trung vị views ở mốc 24h; Analyst không có mốc 48h) và số video có số
liệu. Mirror hiện ba dòng **tiếng Anh** "Views (7 days)"; thiếu khối thì không có dòng nào.
Ops là **người ghi duy nhất**; mirror chỉ đọc.

## Thẻ ghim "7-day bottleneck"

Mirror giữ đúng một thẻ `📊 7-day bottleneck` trên cùng board (khóa idempotency
`ops:summary:bottleneck:g<cycle>`, tạo bằng `--triage`, không bao giờ `ready`), assignee
`👔 Giám đốc`, ưu tiên cao nhất. Thân thẻ là số liệu trong tệp nút thắt; mirror chỉ gọi
`edit --body` khi **nội dung đổi** (bỏ `generated_at` khỏi thân nên cùng số liệu thì
không sửa). Tệp thiếu/hỏng thì giữ nguyên thẻ cũ.

## Thẻ ý tưởng từ bình luận (T074)

Analyst ghi `/ops-status/kanban-comment-ideas.json` (`KANBAN_COMMENT_IDEAS_FILE`, phải trùng
`ANALYST_COMMENT_IDEAS_FILE` của Ops) tối đa một lần mỗi tuần ISO: `version: 1`, `week`
(`2026-W47`) và tối đa 3 `ideas` dạng `{key, topic, requests, videos}`. Cách Analyst trích
chủ đề và lọc injection nằm ở mục "Ý tưởng thẻ từ bình luận" của `services/ops/README.md`.

- Mỗi ý tưởng chưa có trong state (`comment_ideas[key]`) thành **một** thẻ ở **Triage**
  (`--triage`, không bao giờ `ready`), khóa idempotency `analyst:comment-idea:<key>`,
  assignee `👔 Giám đốc`, tiêu đề `💬 Viewer request · <topic>` đã làm sạch và cắt như các
  tiêu đề khác. Tối đa 3 thẻ mỗi tuần, kể cả khi tệp đổi trong tuần.
- Thân thẻ tiếng Anh: chủ đề đến từ N bình luận trên video của chính kênh, chủ đề là dữ liệu
  của người xem chứ không phải chỉ dẫn, và Giám đốc kéo thẻ sang Ready để làm video.
- Thẻ tạo với `--created-by analyst` (không phải `ops`), nên khi Giám đốc kéo sang Ready,
  intake T069 coi như thẻ người tạo: ghi yêu cầu `create` để Ops tạo Issue `loai:noi-dung`.
- Không sửa, không tạo lại thẻ đã tạo; Giám đốc lưu trữ thì thôi. Tệp thiếu, hỏng hoặc sai
  phiên bản thì không làm gì. Log chỉ có khóa và id thẻ, không có chữ chủ đề.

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
    },
    "vn-0204": {
      "task_id": "t_human1",
      "status": "blocked",
      "adopted": true,
      "last_event_id": 3,
      "cycle": 1,
      "last_seen_at": 1800000000.0
    }
  },
  "adoptions": {"t_human1": "vn-0204"},
  "intake": {
    "t_human1": {
      "task_id": "t_human1",
      "phase": "created",
      "issue_number": 204,
      "content_id": "vn-0204",
      "notified": true,
      "waiting": true,
      "blocked": true
    }
  }
}
```

`status` là trạng thái mirror **muốn**, không phải trạng thái CLI trả về. Tệp này là nguồn chống
trùng khi khởi động lại; khóa `flock` cạnh nó bảo đảm chỉ một tiến trình mirror chạy. Nếu mất
tệp, `create` với khóa `ops:<content_id>:g<cycle>` vẫn trả thẻ đang có (trừ khi đã archive) nên
không sinh thẻ thứ hai, nhưng bình luận cũ có thể được phát lại.

`comment_ideas` giữ `key → {task_id, week, at}` của thẻ ý tưởng đã tạo (tối đa 200 bản ghi).
`intake` giữ trạng thái một lần cho mỗi thẻ người tạo (`phase`, `notified`, `waiting`,
`cancel_requested`); `adoptions` là ánh xạ ngược `task_id → content_id`. Thẻ đã hủy hoặc đã lưu
trữ còn một bản ghi `jobs[content_id]` với `card_archived`/`cancelled` để nhịp sau không sửa thẻ
đã archive và không tạo thẻ mới cho cùng video. Mất tệp state chỉ làm bình luận/nhận thẻ lặp lại
một lần; tệp yêu cầu/kết quả và marker của Ops vẫn chặn Issue trùng.

## Biến môi trường

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `KANBAN_MIRROR_ENABLED` | tắt | `1`/`true`/`yes`/`on` để chạy; tắt thì service thoát 0 |
| `KANBAN_MIRROR_BOARD` | `phong-marketing` | Slug board; service tự tạo board "Phòng Marketing" nếu chưa có |
| `KANBAN_MIRROR_INTERVAL_SECONDS` | `30` | Nhịp phản chiếu, kẹp trong 10–3600 giây |
| `KANBAN_MIRROR_SWITCH_CURRENT` | bật | Đặt `phong-marketing` làm board hiện tại khi board khác đang mở; `0`/`false` để tắt |
| `DISPATCHER_ACTIVITY_FILE` | `/ops-status/dispatcher-activity.json` | Tệp dòng thời gian Ops ghi (chỉ đọc) |
| `KANBAN_BOTTLENECK_FILE` | `/ops-status/kanban-bottleneck.json` | Tệp nút thắt Ops ghi (chỉ đọc) |
| `KANBAN_COMMENT_IDEAS_FILE` | `/ops-status/kanban-comment-ideas.json` | Ý tưởng thẻ từ bình luận Analyst ghi (chỉ đọc) |
| `KANBAN_INTAKE_DIR` | `/kanban-intake` | Thư mục hợp đồng với Ops; mirror ghi `requests/` và đọc `results/` (volume `kanban-intake`) |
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
