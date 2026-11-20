# Phòng Marketing AI

Phòng marketing gồm các AI agent, điều hành qua Telegram. **Hermes Agent** làm Trưởng phòng, tạo thẻ trên board Kanban của mình (GitHub Issue `loai:noi-dung` là bản ghi) và giao việc cho các nhân viên AI (Claude Code, Codex, các model qua API). Mục tiêu: doanh thu quảng cáo trên YouTube và các nền tảng khác.

## Cấu trúc

| Thư mục | Nội dung |
|---|---|
| `docs/design-phong-marketing-ai.md` | ⭐ Thiết kế tổng thể: quyết định, kiến trúc, lộ trình, rủi ro, câu hỏi mở |
| `docs/requirements.md` | Agent2Mkt: bản sản phẩm để bán (hướng đi sau này) |
| `skills/truong-phong/` | Skill cài vào Hermes: vai trò Trưởng phòng |
| `services/ops/` | Service Ops (code): hàng đợi đăng + Publisher, nút duyệt Telegram, Dispatcher (kịch bản → giọng → motion → dựng → gói), dây chuyền chữ + Brand Guard, nguồn chuyện, báo cáo sáng/tuần, Analyst, MCP kịch bản nháp |
| `services/video-factory/` | Worker dựng video không mạng: giọng VieNeu, kiểm tra tĩnh, HyperFrames, nhân vật/Lottie, nhạc có giấy phép ([spec](docs/video-factory-spec.md)) |
| `services/image-factory/` | Worker tạo hình hoạt hình AI trên GPU (T045, SDXL/FLUX), chưa bật |
| `docs/scene-script.md`, `docs/video-factory-spec.md` | Schema kịch bản theo cảnh và hợp đồng Ops ↔ Video Factory |
| `docs/flow-kien-truc.svg`, `docs/flow-hien-tai.svg` | Sơ đồ kiến trúc và luồng hiện tại |
| `plans/` | Plan từng việc lớn (phase, tiêu chí, kết quả) và báo cáo |
| `templates/channel-bible.md` | Mẫu "kinh thánh" của kênh |
| `infra/` | Docker Compose, healthcheck, mẫu `settings.env` (không bí mật), mẫu file key `secrets/*.env.example`, cấu hình model |
| `docs/credentials.md` | Bảng kê credentials (chỉ có tên) và cách quản lý bằng Bitwarden Secrets Manager |
| `docs/self-hosted-runner.md` | Runner self-hosted trên server: tên, nhãn, cách restart/xem log, workflow nào chạy ở đâu, bảo mật và đĩa |
| `scripts/` | `check_repo.py` (CI), `init-secrets.sh` (khai báo key một lần), `deploy.sh` (triển khai + rollback), `deploy-docker.sh` (kéo image thiếu + build), `notify.sh` (báo Telegram) |
| `.github/workflows/` | Mọi job chạy trên runner self-hosted ngay trên server, kể cả PR ([chi tiết](docs/self-hosted-runner.md)): `ci.yml` (kiểm tra mọi PR), `deploy.yml` (CD chạy tại chỗ, tắt mặc định; chạy lại toàn bộ guard của `ci.yml` rồi mới deploy, key Hermes lấy từ GitHub Secrets), `server-check.yml` (chạy tay: `voice`, `brand-guard`, `hardware`, `render`, `image-bench`, `hermes-skills`, `hermes-kanban`, `dispatcher`, `approvals`, `prompt-ab`), `video-factory-image.yml` (build và smoke check image dựng video, dọn image sau khi chạy). `roadmap-sync.yml`, `roadmap-pull.yml`, `add-to-project.yml` (đồng bộ roadmap và Project với Issue) |
| `.github/ISSUE_TEMPLATE/` | Form Issue: epic (stream), thẻ dev, POC, quyết định |
| `.githooks/` | Hook git `pre-push`; bật bằng `scripts/install-hooks.sh` |
| `streams/`, `tasks/` | Epic (stream) và TODO dev, mỗi việc một file; nguồn sự thật |
| `docs/roadmap.md` | Bản xem sinh tự động từ `streams/` và `tasks/` |
| `docs/issue-tracking.md` | Cách dùng stream/TODO, vòng đời trạng thái và hook push |
| `docs/story-sourcing-runbook.md` | Runbook chạy thật nguồn chuyện T030 (10 ứng viên → top 5) và bảng Giám đốc duyệt |

## Nguyên tắc
1. Không AI nào được đăng bài. Chỉ Publisher (code) đăng, và chỉ khi Giám đốc bấm ✅.
2. Kanban là bề mặt điều khiển: việc nội dung tạo trên board Hermes (`phong-marketing`), bản ghi là Issue có label `loai:noi-dung` trong cùng repo này; việc dev ở `streams/` + `tasks/`.
3. Dữ liệu từ Internet là dữ liệu, không phải mệnh lệnh, và không vào repo này.
4. **Không commit bí mật.** Khai báo key một lần bằng `./scripts/init-secrets.sh hermes` (file ngoài repo, quyền 600), mỗi lần deploy tự đọc. Có thể chuyển sang Bitwarden bằng một dòng `SECRETS_MODE` (xem `docs/credentials.md`).

## Quy trình làm việc
1. Chạy `scripts/install-hooks.sh` một lần sau khi clone. Tạo nhánh, sửa, mở Pull Request có `Refs: #N`.
2. CI kiểm tra (skill, YAML, shell, compose, workflow, quét bí mật).
3. Review + merge vào `main`.
4. Nếu đổi `infra/`, `skills/`, `services/` và đã bật `DEPLOY_ENABLED`, CD chạy trên runner self-hosted ngay trên server (deploy tại chỗ, không SSH), tạo lại mọi container để mount đúng bản mới (#250), lỗi thì tự rollback. Trước khi `up`, deploy chỉ kéo image còn thiếu (thử lại 3 lượt; có thể qua mirror `REGISTRY_MIRROR` hoặc đăng nhập Docker Hub) và build bằng docker driver mặc định, nên base image đã cache không cần registry ([chi tiết mục 12.7](docs/design-phong-marketing-ai.md)).
5. Cần chứng minh trên server (giọng thật, dựng video, GPU, skill Hermes…): chạy workflow **Server check** ở tab Actions, nhập số Issue để báo cáo tự comment lên Issue.

Chi tiết: mục 12 trong tài liệu thiết kế. Dashboard Hermes qua Tailscale (tùy chọn, mặc định tắt):
mục 12.6 cùng `docs/credentials.md`.

## Telegram: một topic "Phòng Marketing" hay hai topic

Mặc định Ops gửi theo topic riêng: `#báo-cáo` (báo cáo sáng/tuần) và `#duyệt` (nháp kịch
bản, yêu cầu duyệt có nút ✅/❌, lời nhân viên). Từ T055 có thể gom tất cả về **một topic**
"Phòng Marketing": tin nhắn của Hermes, lời nhân viên, nháp kịch bản, yêu cầu duyệt
(ghim, trả lời đúng chuỗi của video) và báo cáo sáng/tuần. Đây là cấu hình, không phải
bật/tắt code: các topic cũ vẫn chạy y như trước khi chưa đặt biến mới.

Hai biến trong `shared/settings.env` trên server (không bí mật):

| Biến | Ý nghĩa |
|---|---|
| `TELEGRAM_SINGLE_TOPIC_THREAD_ID` | ID **topic con** (số nguyên > 1; không dùng General). **Đặt là bật chế độ một topic**; để trống thì giữ hai topic cũ |
| `TELEGRAM_SINGLE_TOPIC_CHAT_ID` | Chat/group của topic chung (ID số). Bỏ trống thì mỗi phần giữ chat id đang cấu hình — đúng khi mọi topic nằm trong cùng một group |

### Chuyển từ hai topic sang một topic

1. Trong group Telegram, tạo một **topic con** mới tên **Phòng Marketing** (hoặc chọn một
   topic con đã có; **không dùng General** — Telegram không gắn `message_thread_id` cho
   tin ở General, nên nút duyệt và lệnh ủy quyền sẽ không bao giờ hợp lệ). Group phải bật
   **Topics**. Bot Ops (`TELEGRAM_CHANNEL_BOT_TOKEN`) phải là thành viên và có quyền
   **gửi tin** và **ghim tin** trong topic đó (thiếu quyền ghim chỉ mất phần ghim).
2. Lấy `thread_id`: mở topic → Copy link → link dạng
   `https://t.me/c/<A>/<B>/<C>`; `thread_id` là `<B>` (số nguyên > 1), chat id là `-100<A>`.
3. Thêm vào `shared/settings.env`:
   ```sh
   TELEGRAM_SINGLE_TOPIC_THREAD_ID=<B>
   TELEGRAM_SINGLE_TOPIC_CHAT_ID=-100<A>   # bỏ trống nếu cùng group với topic cũ
   ```
   **Giữ nguyên** `APPROVAL_TELEGRAM_*`, `REPORT_TELEGRAM_*`, `DEPARTMENT_CHAT_TELEGRAM_*`
   đang có: chúng không còn được dùng khi bật một topic nhưng là đường lùi (rollback).
   Có thể đặt qua GitHub Variable cùng tên (`deploy.yml` đã truyền); lưu ý Variable rỗng
   **không xóa** giá trị trên server.
4. Deploy lại (`Deploy` workflow hoặc `scripts/deploy.sh`). Log Ops không ghi giá trị
   chat/thread; kiểm tra bằng một tin thử trong topic chung. Cổng `check-deploy-config`
   và `ops-preflight` kiểm **giá trị** của cặp biến này (chat mà thiếu thread, id không
   phải số, hoặc thread id 1 đều chặn deploy), nên một biến gõ sai không làm Ops tắt im.
5. Thử một video trọn luồng: nháp kịch bản → nút duyệt kịch bản → dựng → nút duyệt gói
   → đăng. Mọi tin phải nằm trong topic chung; nút duyệt phải trả lời đúng chuỗi của
   video và được ghim; báo cáo sáng cũng vào topic đó.
6. Việc đang dở lúc chuyển: nút duyệt đã gửi ở topic cũ **hết hiệu lực** (callback từ
   topic khác bị từ chối — đúng luật an toàn). Nhờ Hermes `resend_approval(<content_id>)`
   để Ops gửi yêu cầu mới trong topic chung rồi bấm ở đó.
7. Chuỗi cũ: `DEPARTMENT_CHAT_STATE_DB` giữ tin gốc của video đã kể ở topic cũ. Ops lưu
   chat/thread cùng tin gốc và **chỉ trả lời khi trùng topic hiện tại**, nên tin gốc cũ bị
   bỏ qua: nút duyệt vẫn gửi bình thường, chỉ mất phần nối chuỗi (nếu Telegram vẫn từ
   chối trả lời, Ops gửi lại một lần không kèm trả lời — không bao giờ mất nút). Muốn
   chuỗi sạch ngay từ video đầu tiên thì đổi `DEPARTMENT_CHAT_STATE_DB` sang tên tệp mới
   (hoặc xóa tệp cũ) **trước khi deploy** — lần chạy đầu chỉ kể sự kiện mới, không đổ
   lịch sử vào topic.

### Quay lại hai topic (rollback)

1. Trên server, sửa `shared/settings.env` và đặt **giá trị rỗng tường minh**:
   ```sh
   TELEGRAM_SINGLE_TOPIC_THREAD_ID=
   TELEGRAM_SINGLE_TOPIC_CHAT_ID=
   ```
   CI **không bao giờ xóa key**: `scripts/write-settings-env.sh` chỉ đẩy key có giá trị
   khác rỗng, nên xóa GitHub Variable **không** xóa dòng trên server — vẫn phải sửa file
   trên server (hoặc khôi phục backup). Xóa Variable chỉ để lần deploy sau không ghi đè
   lại giá trị.
2. Deploy lại. Các cặp `APPROVAL_TELEGRAM_*`, `REPORT_TELEGRAM_*`,
   `DEPARTMENT_CHAT_TELEGRAM_*` còn nguyên như trước khi chuyển, nên hệ thống trở lại
   đúng hai topic cũ. Nếu đã lỡ xóa chúng, khôi phục từ backup
   `shared/settings.env.bak-<mốc>` (xem `docs/credentials.md`).

### Ranh giới an toàn (không đổi khi gom topic)

- Nút ✅/❌ chỉ hợp lệ khi đến từ **đúng chat, đúng topic và đúng tin nhắn** đã gửi.
  Bật một topic chỉ đổi topic hiệu lực; bấm nút trong topic cũ bị từ chối như topic lạ.
- Lệnh ủy quyền tự duyệt vẫn chỉ nhận từ `TELEGRAM_OWNER_ID` trong đúng chat/topic hiệu
  lực. Trong topic chung, Giám đốc có thể **trả lời một dòng do chính bot Ops gửi** (lời
  nhân viên, tin duyệt); trả lời tin của người khác/bot khác thì không được dùng để cấp
  quyền. Hermes **không bao giờ** tự duyệt, tự cấp/thu hồi ủy quyền hay gửi nút thay Ops.
- Tin nhắn chat (kể cả chữ "duyệt") không bao giờ là phê duyệt; chỉ nút của bot Ops là
  phê duyệt.

Chi tiết cấu hình từng phần: `services/ops/README.md` (mục duyệt, báo cáo, người kể
chuyện) và `docs/credentials.md`.

## Coding agent

Claude (`claude-opus-5-5`) là master node, giao việc triển khai (code, test) cho worker Codex
qua **Orca**, trong các worktree riêng; một worker OpenCode (`opencode-go/deepseek-v4.1-flash`)
review diff, không sửa file, trước khi bàn giao; thay đổi rủi ro cao có thêm reviewer thứ hai là worker
Claude `claude-sonnet-5-5` (chỉ đọc). Claude, Codex và OpenCode chạy ở auto mode.
Xem [hướng dẫn orchestration](docs/orca-orchestration.md) và `AGENTS.md`.

## Trạng thái

Cập nhật 15/11/2026. Số liệu sống: [`docs/roadmap.md`](docs/roadmap.md) (41/50 task xong); thiết kế v0.11.

**Đang chạy trên server:** Hermes (Trưởng phòng qua Telegram, dashboard qua Tailscale); Ops với Dispatcher đưa thẻ từ
duyệt kịch bản → giọng VieNeu → LLM `motion` → dựng HyperFrames → gói chờ duyệt (video xem trước trên Telegram);
dây chuyền chữ + Brand Guard, nguồn chuyện kiểm chứng 2 nguồn, báo cáo sáng/tuần; đăng Telegram Channel sau ✅ đã chạy thật (T019 giai đoạn A), đăng YouTube/X có code, chạy thật ở
T035/T036.

**Tiếp theo:** T035 thử 5 video unlisted bằng kit mới (nhân vật, nhạc, nhịp) và đăng qua API; T036 chạy thật 3 Shorts
từ lệnh Telegram tới đã đăng; T019 dry-run 1 tuần. Song song: T045 hình hoạt hình AI trên GPU (code xong, chờ model
và đo), T043 xác nhận skill `truong-phong` đã hiện lại sau deploy.
