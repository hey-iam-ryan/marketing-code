---
phase: 07
title: "Tab Pipeline trên dashboard Hermes (tiếng Anh)"
status: pending
risk: medium
depends_on: [00]
---

# Phase 07: tab Pipeline trên dashboard Hermes

## Mục tiêu
Thêm một tab **Pipeline** vào dashboard Hermes để Giám đốc thấy từng video đang ở bước nào, bước nào đạt hay
không đạt, vì sao, và ai đã làm gì. **Toàn bộ giao diện bằng tiếng Anh**; tên video giữ nguyên vì đó là nội dung
tiếng Việt của kênh. Tab chỉ đọc: không có nút duyệt, đăng hay sửa; duyệt vẫn bằng nút Telegram.

**Giám đốc đã chốt giao diện ngày 2026-11-18** theo bản xem trước:
https://claude.ai/artifact/51ESqEJ1U52j86THsuZWUN (dữ liệu mẫu; tên video thật). Bản xem trước là chuẩn nghiệm thu
về bố cục, chữ tiếng Anh và hành vi tương tác.

## Khớp với dashboard Hermes đang chạy (ảnh chụp 2026-11-18)
- Dashboard thật: nền teal tối, chữ màu kem, menu trái chữ in hoa giãn cách, nhóm **Plugins** ở cuối menu đang có
  **Kanban** và **Achievements**. Tab mới **Pipeline** nằm trong nhóm Plugins, ngay dưới Kanban.
- Plugin không tự đặt màu: dùng token theme của dashboard (`--color-*`, `--radius`, `--spacing-mul`) và component
  của SDK, nên tự khớp giao diện hiện tại và theme khác nếu sau này đổi.
- Board Kanban gốc có 8 cột của Hermes (Triage, Todo, Scheduled, Ready, In Progress, Blocked, Review, Done). Tab
  Pipeline không thay board này; board gốc vẫn là nơi tạo thẻ và kéo sang Ready.
- **Cần kiểm:** ảnh chụp board hiện nhãn **"Orchestration: Auto"**, trong khi compose đặt
  `HERMES_KANBAN_DISPATCH_IN_GATEWAY=false` theo quyết định 17/11. Bước probe của phase này đọc cả cấu hình
  orchestration của board để xác nhận Hermes không tự chạy agent cho thẻ.

## Giao diện (theo bản xem trước)
- Thanh công cụ: breadcrumb, tìm thẻ, bộ lọc "Needs me" và "Failed only".
- Dải chỉ số: published 7 days, median cycle time (kèm % thời gian chờ duyệt), needs you, running, avg view %.
- Bảng: 7 cột theo trạng thái Dispatcher, có giới hạn WIP; làn **Needs you** (lỗi hoặc chờ duyệt) ở trên làn
  **Flowing**. Mỗi thẻ có vạch 14 bước, người đang giữ, thời gian ở bước hiện tại (vàng khi quá lâu).
- Ngăn chi tiết, 6 tab:
  1. **Flow:** flowchart của một video, hình thoi là điểm quyết định, nhánh trái là vòng làm lại, nhánh phải là
     kết thúc lỗi (Blocked, Rejected); đường đã đi có màu.
  2. **Steps:** đồ thị nhóm bước kiểu GitHub Actions.
  3. **UML:** state machine 8 trạng thái của Dispatcher và sequence diagram giữa Giám đốc, Hermes, Ops, nhân viên
     AI, Video Factory, Publisher.
  4. **Timeline:** Gantt, tách thời gian làm việc và thời gian chờ duyệt.
  5. **Checks:** 6 cổng (fact check, Brand Guard, frame review, package QA, 2 lần duyệt) với quy tắc và kết quả.
  6. **Audit:** ai làm gì, lúc nào, kết quả, bằng chứng (hash, tên file, callback duyệt, videoId).

## Kiểm tra khả năng áp dụng với Hermes hiện tại (đã kiểm 2026-11-18)

| Điều kiện | Bằng chứng | Kết luận |
|---|---|---|
| Hermes v0.22.5 cho thêm tab dashboard | Tài liệu `extending-the-dashboard.md` tại tag `v0.22.5`: plugin = `dashboard/manifest.json` + một file JS dựng sẵn + tùy chọn `plugin_api.py` (FastAPI, mount ở `/api/plugins/<name>/`, nằm sau auth gate của dashboard). Tab đặt bằng `tab.position`, ví dụ `after:kanban` | Được, không cần fork hay build lại Hermes |
| Không phải bundle React | SDK `window.__HERMES_PLUGIN_SDK__` có React, hooks, Card/Badge/Tabs, `fetchJSON` (tự gắn token phiên) | File JS nhỏ, dùng component và màu theme của dashboard |
| Image Hermes giữ nguyên | Compose dùng image chính thức `nousresearch/hermes-agent:v0.22.5` | Đưa plugin vào bằng bind mount chỉ đọc từ repo, giống cách mount skill |
| Dashboard đã chạy | `HERMES_DASHBOARD` + profile `dashboard` (Caddy, allowlist IP, basic auth); probe trước đó thấy plugin kanban đóng gói tại `/opt/hermes/plugins/kanban/dashboard` | Tab mới xuất hiện cạnh tab Kanban |
| Dữ liệu có sẵn | Volume `ops-status` có `dispatcher-status.json` (job, trạng thái, số lần thử, lỗi đã làm sạch) và `dispatcher-activity.json` (sự kiện chuyển trạng thái có thời gian từ bảng `job_events`, thời điểm gửi/quyết định duyệt, điểm Brand Guard, link bài đăng) | Đủ cho bảng, chỉ số thời gian, state machine, Timeline ở mức trạng thái, 2 cổng duyệt và Brand Guard |
| Dữ liệu còn thiếu | `job_events` chỉ ghi chuyển giữa 8 trạng thái; bước con trong `RENDERING` (giọng đọc, motion, kiểm frame, Đạo diễn dựng, dựng video) và kết quả fact check, frame review, package QA chưa ghi vào feed; feed chưa có hash bằng chứng | Phải bổ sung vào feed trước khi tab Flow, Steps, Checks, Audit đầy đủ |

**Kết luận:** áp dụng được với Hermes hiện tại mà không đổi image. Phần việc chính nằm ở phía Ops (ghi đủ dữ
liệu); plugin chỉ đọc và hiển thị.

**Lưu ý thang điểm:** Brand Guard trong manifest dùng thang 1–5 (`score`, `threshold`), không phải /10 như bản
xem trước. Giao diện thật hiển thị đúng thang 1–5.

## Thiết kế
- **Plugin** `infra/hermes/plugins/marketing-pipeline/dashboard/`:
  - `manifest.json`: `name: marketing-pipeline`, `label: Pipeline`, `tab.path: /pipeline`,
    `tab.position: after:kanban`, `entry: dist/index.js`, `css: dist/style.css`, `api: plugin_api.py`.
  - `dist/index.js`: một file IIFE viết tay hoặc build bằng esbuild (React external), dùng SDK của dashboard.
    Sơ đồ vẽ bằng SVG thuần trong component, không thêm thư viện.
  - `plugin_api.py`: các route `GET /jobs`, `GET /jobs/{content_id}` chỉ **đọc** hai file JSON trên
    `/ops-status`, kiểm phiên bản schema, giới hạn kích thước, trả lỗi rõ khi thiếu file. Dùng `async` hoặc
    `asyncio.to_thread` để không chặn event loop của gateway.
- **Compose** (service `hermes`):
  - `../infra/hermes/plugins/marketing-pipeline:/opt/hermes/plugins/marketing-pipeline:ro`. Mount vào thư mục
    plugin đóng gói của image, **không** mount vào `/opt/data` (tránh Docker tạo thư mục root trong
    `hermes-home`, cùng lý do skill được mount ngoài HERMES_HOME).
  - `ops-status:/ops-status:ro`. Hermes chỉ đọc; Ops vẫn là người ghi duy nhất.
  - Cập nhật test mount liên quan (`services/ops/test_compose_mounts.py`) trong cùng PR.
- **Cấu hình:** nếu dashboard yêu cầu, thêm `marketing-pipeline` vào `plugins.enabled` trong
  `infra/hermes/config.example.yaml`. Plugin không đăng ký tool hay hook nào cho agent Hermes, nên không đổi
  `ALLOWED_TOOLSETS`.
- **Ops bổ sung dữ liệu** (`services/ops/dispatcher.py`, Video Factory):
  - Ghi sự kiện ở `dispatcher.py`, nơi Dispatcher điều khiển từng bước. Bước chỉ thấy được bên trong `content/`
    (đang do Ryan sửa prompt ở phase 02) thì thêm sau khi PR 02 merge, để không conflict.
  - Ghi sự kiện bước con vào `job_events` (`note` có cấu trúc: `step`, `outcome`, `attempt`, `detail` đã làm
    sạch): voice, motion, frame_review, render_director, render, factcheck, package_qa.
  - Feed thêm: kết quả từng cổng, `script_hash`, `package_hash` (đã có trong `dispatcher_jobs`), người thực hiện
    theo vai, và `videoId`/`publishAt` khi có.
  - Giữ quy tắc làm sạch hiện có: không user id, không nguyên văn tin duyệt, không token, không đường dẫn tuyệt
    đối.
- **Ngôn ngữ:** mọi nhãn, trạng thái, tooltip, thông báo lỗi bằng tiếng Anh. Mapping trạng thái:
  `NEW` Writing, `TEXT_DONE` Brand Guard, `SCRIPT_REVIEW` Awaiting script approval, `RENDERING` Producing,
  `RENDERED` Packaging, `PACKAGE_REVIEW` Awaiting package approval, `QUEUED` Scheduled, published Published,
  blocked Blocked, rejected Rejected.

## Bước (TDD)
1. **Probe trước (chỉ đọc):** thêm vào Server check `hermes-kanban` dòng kiểm `GET /api/dashboard/plugins` có
   `marketing-pipeline` và quyền đọc `/ops-status` từ container Hermes. Chạy trên nhánh để xác nhận mount và
   việc nạp plugin trước khi viết giao diện.
2. Test Ops: sự kiện bước con và kết quả cổng xuất hiện trong feed đúng schema, đã làm sạch; feed cũ vẫn đọc được
   (tăng `version`, consumer cũ bỏ qua trường lạ).
3. Test `plugin_api.py` (pytest/unittest với file JSON mẫu): thiếu file, sai version, file quá lớn, job không
   tồn tại; không có route ghi.
4. Viết `dist/index.js` theo bản xem trước, toàn bộ chuỗi tiếng Anh; kiểm bằng file JSON mẫu.
5. Deploy, mở dashboard, so 5 thẻ thật với Telegram và Issue.

## Tiêu chí
- Tab **Pipeline** xuất hiện sau tab Kanban, đúng 6 tab chi tiết, toàn bộ chữ giao diện bằng tiếng Anh.
- Số thẻ và trạng thái khớp `dispatcher-status.json`; một video lỗi thật hiển thị đúng bước dừng và lý do.
- Không có route ghi; container Hermes chỉ mount `ops-status` và plugin ở chế độ chỉ đọc.
- Dashboard vẫn chạy bình thường khi thiếu file feed (tab báo "No pipeline data yet").

## Kiểm tra
- Test Ops và test plugin
- `python3 scripts/check_repo.py`, `git diff --check`
- Docker Compose config với cấu hình giả theo `ci.yml`
- Server check `hermes-kanban` sau deploy

## Rủi ro và rollback
- Plugin lỗi JS: dashboard bỏ qua plugin và chạy tiếp (theo tài liệu), không ảnh hưởng Telegram.
- Route chậm chặn event loop của gateway: đọc file bằng `asyncio.to_thread`, giới hạn kích thước file.
- Rollback: bỏ hai dòng mount và mục `plugins.enabled`, deploy lại.

## Nhân viên AI thay đổi trên server
Không đổi hành vi của nhân viên nào. Dispatcher và Video Factory ghi thêm nhật ký bước; Hermes dashboard có thêm
tab xem.
