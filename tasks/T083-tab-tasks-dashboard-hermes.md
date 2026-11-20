---
id: T083
title: "Tab Tasks trên dashboard Hermes: task dev còn lại theo người"
stream: S3
status: xong
wait: []
---
## Mục tiêu và đầu ra
Plugin dashboard chỉ đọc `marketing-tasks` (tab "Tasks", ngay sau tab Pipeline) hiển thị việc dev của repo
theo bản xem trước đã chốt (https://claude.ai/artifact/2cyQ1e3SLQApLH3zzJ8ia9), giao diện tiếng Anh như T078:

- Tổng quan: số task chưa xong, `xong/tổng`, thanh tỉ lệ theo trạng thái và chú thích.
- Mỗi người một cột, lấy từ tiền tố `[Tên]` trong `title:`; task không có tiền tố vào cột "Unassigned".
  Trong cột, thẻ xếp từ gần xong tới chưa bắt đầu (`cho-duyet`, `dang-lam`, `bi-chan`, `ready`, `inbox`).
- Thẻ gồm mã task, chip trạng thái, tiêu đề (bỏ tiền tố), stream, số tiêu chí đã tick/tổng và link Issue nếu có.

Nguồn dữ liệu là `tasks/` và `streams/` mount chỉ đọc từ bản repo đã deploy; không gọi GitHub API, không gọi LLM,
không ghi gì. Làm theo khuôn plugin `infra/hermes/plugins/marketing-pipeline/dashboard/`
(`manifest.json`, `plugin_api.py`, `dist/`).

## Tiêu chí nghiệm thu
- [x] `plugin_api.py` đọc frontmatter bằng cùng quy tắc của `scripts/roadmap.py` (`STATUSES`, `TASK_KEYS`); file lỗi bị bỏ qua kèm cảnh báo, không làm hỏng cả tab
- [x] Mount chỉ đọc `tasks/`, `streams/` và plugin vào container `hermes`; không route ghi; cập nhật `test_compose_mounts.py`
- [x] Tab nằm trong nhóm Plugins sau Pipeline, số liệu khớp `python3 scripts/roadmap.py check` và `docs/roadmap.md` của cùng commit; không có dữ liệu thì báo "No tasks found"
- [x] Test API với fixture (đủ trạng thái, task không tiền tố, frontmatter lỗi) và test model JS như `marketing-pipeline`
- [x] Sau deploy, Server check `hermes-kanban` thấy plugin `marketing-tasks` và tab hiển thị đúng số task mở

## Ghi chú
Nội dung thẻ nội dung (`loai:noi-dung`) không thuộc tab này: chỉ hiển thị việc dev trong `tasks/`.
Trạng thái vẫn đổi qua PR sửa `status:`; tab chỉ là bản xem, cập nhật theo mỗi lần deploy.

Tiến độ 20/11: plugin, mount chỉ đọc, test và Server check đã xong trên nhánh `feat/tasks-tab-hermes`. Còn AC sau deploy. Tab chỉ đổi số liệu khi Deploy chạy (đường dẫn kích hoạt chưa gồm `tasks/`, `streams/`).

Hoàn tất 20/11: PR #443 merge, Deploy thành công; Server check `hermes-kanban` (run 44679367667) thấy `marketing-tasks`; Giám đốc xác nhận tab hiện đúng số task mở và nằm sau Pipeline.
