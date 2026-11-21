---
id: T078
title: "[Max] Tab Pipeline trên dashboard Hermes (Flow, Steps, UML, Timeline, Checks, Audit)"
stream: S3
issue: 380
status: xong
wait: []
---
## Mục tiêu và đầu ra
Plugin dashboard chỉ đọc `marketing-pipeline`, giao diện toàn bộ tiếng Anh theo bản xem trước đã chốt (https://claude.ai/artifact/51ESqEJ1U52j86THsuZWUN); Dispatcher ghi thêm bước con, kết quả cổng và hash bằng chứng vào feed trên volume `ops-status`.

Chi tiết: `plans/261118-0946-english-ui-skills-trends-schedule/phase-07-hermes-pipeline-tab.md`.

## Tiêu chí nghiệm thu
- [x] Probe trước (chỉ đọc): dashboard nạp được plugin; nhãn "Orchestration: Auto" đã tắt so với `HERMES_KANBAN_DISPATCH_IN_GATEWAY=false`
- [x] Plugin mount chỉ đọc vào `/opt/hermes/plugins/marketing-pipeline`; `ops-status` mount chỉ đọc; không route ghi; cập nhật `test_compose_mounts.py`
- [x] Feed mới có version; consumer cũ vẫn đọc được; bước chỉ thấy trong `content/` thêm sau khi PR của T072 merge
- [x] Tab nằm dưới Kanban trong nhóm Plugins, 6 tab chi tiết, khớp trạng thái thật; thiếu feed thì báo "No pipeline data yet"

## Ghi chú
Tuần làm việc 19–25/11/2026 theo `plans/261118-0946-english-ui-skills-trends-schedule/plan.md` (mục "Chia việc 1 tuần" và "Ranh giới file trong tuần").

Tiến độ 19/11: plugin, API chỉ đọc, mount và tab đã chạy trên server (#400, #401; Server check `hermes-kanban` thấy `marketing-pipeline`). Còn: Ops ghi bước con, kết quả cổng và hash vào feed (`dispatcher.py`, Max); kiểm nhãn "Orchestration: Auto".

Tiến độ 19/11 (tiếp, nhánh `feat/380-pipeline-feed`): Ops đã ghi bước con, kết quả cổng và hash bằng chứng vào feed.

- Bảng mới `job_step_events` (append-only, tạo bằng `CREATE TABLE IF NOT EXISTS` nên DB cũ mở lên có bảng mới mà không mất job) thay vì thêm dòng vào `job_events`: `reports.py` (phần Nút thắt), `department_narrator.py` và `kanban-mirror` coi **mỗi** dòng `job_events` là một lần chuyển trạng thái, nên dòng cùng trạng thái sẽ làm hỏng số liệu nút thắt và bắn tin thừa lên Telegram. Orchestrator đã chốt hướng này (option 1) sau khi đo lại hai premise của plan.
- Bước con ghi được: `voice`, `motion`, `frame_review`, `render_director`, `render`, `factcheck` (thẻ brief, chỉ ghi nhận), `package_qa`. Lỗi ghi bước con chỉ là WARNING, không đổi bước chính; `detail` đi qua bộ lọc làm sạch của feed trước khi lưu.
- Feed là **bản 2** theo kiểu cộng thêm: mọi trường bản 1 giữ nguyên nghĩa, thêm `gates` (6 cổng), `steps` (tối đa 40 bước con mỗi job), `script_hash`, `package_hash`, `actor`, `videoId`/`publishAt`, `publish_account` và `director` (T084). `kanban-mirror` và plugin nhận `version` là số nguyên `>= 1`, nên bản 2 đọc được mà không phải chờ service nào; `dispatcher-status.json` vẫn bản 1.
- `publishAt` lấy từ mapping của `runner.py`: `remote_id`/`video_id` từ hàng đợi (chỉ gán `videoId` cho tài khoản YouTube) và `published_at` là giờ hẹn T075; job đã hủy trong hàng đợi không báo giờ hẹn/tài khoản.
- AC "Feed mới có version" **đã tick**: bảy bước con chỉ thấy trong `content/` (voice, motion, frame_review, render_director, render, factcheck, package_qa) có test chứng minh đã vào feed sau khi T072 merge; consumer cũ bỏ qua trường lạ.

Tiến độ 20/11: feed bản 2, `kanban-mirror` nhận `>= 1`, `publishAt` từ mapping `runner.py`; test Ops, `kanban-mirror` và plugin đều đạt.

Vòng review 19/11 (Claude Sonnet + OpenCode), đã sửa 9 phát hiện: lỗi QA có tên luật trong `last_error` thay vì JSON cắt cụt; ghi cổng đóng gói/factcheck không làm hỏng bước chính (chỉ WARNING); feed có ngân sách byte 1,5 MB (cắt bước con job cũ trước, rồi sự kiện, cuối cùng bỏ job cũ); tab đọc `gates`/`steps`/`actor`/hash/`videoId`/`publishAt` (Checks, Steps, Audit, thẻ); `attempt` là số lần thử (`step_attempts + 1`); đủ vai cho mọi cặp chuyển trạng thái; README khớp code (Brand Guard không có `at`, job `rejected` không có `actor`); link từ mapping chỉ nhận `http(s)`.

Tiến độ 21/11: AC probe **đã tick** bằng bằng chứng chỉ đọc, không bấm và không đổi cấu hình.

- Server check `hermes-kanban` lúc 10:18 21/11 (run [44860351620](https://github.com/hey-iam-ryan/marketing-code/actions/runs/44860351620), release `1ca1b5c`): `GET /api/dashboard/plugins` tại `127.0.0.1:9119` trong container `hermes` thấy `marketing-pipeline`; file `config.yaml` đang mount có `kanban.dispatch_in_gateway: false`, `review_dispatch: false`, `auto_decompose: false`, `dispatch_profiles: []`; compose đặt `HERMES_KANBAN_DISPATCH_IN_GATEWAY=false` (check đọc là "tắt"). Container `hermes` khởi động lại 20/11 23:05 (sau deploy `1ca1b5c`).
- Chuỗi render: pill đọc `GET /api/plugins/kanban/orchestration`, trả `auto_decompose: bool(kanban_cfg.get("auto_decompose", True))` từ `load_config()` (cache theo chữ ký file), rồi `plugins/kanban/dashboard/dist/index.js` chọn "Orchestration: Manual" khi `auto_decompose` là false (v0.22.5). Với config đang chạy, giá trị render là **Manual**.
- Giới hạn: dashboard yêu cầu phiên đăng nhập (`/login`), nên probe đọc đúng nguồn mà endpoint đọc (config đang mount + mã v0.22.5) thay vì mở phiên trình duyệt; không có thay đổi nào trên server.
