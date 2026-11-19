---
id: T078
title: "[Max] Tab Pipeline trên dashboard Hermes (Flow, Steps, UML, Timeline, Checks, Audit)"
stream: S3
issue: 380
status: dang-lam
wait: []
---
## Mục tiêu và đầu ra
Plugin dashboard chỉ đọc `marketing-pipeline`, giao diện toàn bộ tiếng Anh theo bản xem trước đã chốt (https://claude.ai/artifact/51ESqEJ1U52j86THsuZWUN); Dispatcher ghi thêm bước con, kết quả cổng và hash bằng chứng vào feed trên volume `ops-status`.

Chi tiết: `plans/261118-0946-english-ui-skills-trends-schedule/phase-07-hermes-pipeline-tab.md`.

## Tiêu chí nghiệm thu
- [ ] Probe trước (chỉ đọc): dashboard nạp được plugin; kiểm nhãn "Orchestration: Auto" trên board so với `HERMES_KANBAN_DISPATCH_IN_GATEWAY=false`
- [x] Plugin mount chỉ đọc vào `/opt/hermes/plugins/marketing-pipeline`; `ops-status` mount chỉ đọc; không route ghi; cập nhật `test_compose_mounts.py`
- [ ] Feed mới có version; consumer cũ vẫn đọc được; bước chỉ thấy trong `content/` thêm sau khi PR của T072 merge
- [x] Tab nằm dưới Kanban trong nhóm Plugins, 6 tab chi tiết, khớp trạng thái thật; thiếu feed thì báo "No pipeline data yet"

## Ghi chú
Tuần làm việc 19–25/11/2026 theo `plans/261118-0946-english-ui-skills-trends-schedule/plan.md` (mục "Chia việc 1 tuần" và "Ranh giới file trong tuần").

Tiến độ 19/11: plugin, API chỉ đọc, mount và tab đã chạy trên server (#400, #401; Server check `hermes-kanban` thấy `marketing-pipeline`). Còn: Ops ghi bước con, kết quả cổng và hash vào feed (`dispatcher.py`, Max); kiểm nhãn "Orchestration: Auto".
