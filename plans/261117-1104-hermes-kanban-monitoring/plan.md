---
title: "Theo dõi nhân viên AI trên trang Kanban của Hermes"
description: "Đưa từng video của dây chuyền Ops lên board Kanban trong dashboard Hermes, kèm dòng thời gian từng bước, thời gian, lần thử, lỗi, điểm Brand Guard và thời gian chờ duyệt; báo cáo nút thắt hằng tuần"
status: pending
priority: P2
effort: "~2–3 ngày code (OpenCode), 1 lần bật dashboard trên server"
branch: "feat/hermes-kanban-mirror"
tags: [hermes, kanban, dashboard, ops, dispatcher, observability]
blockedBy: ["PR #317 (bản trạng thái Dispatcher trên volume ops-status)"]
created: 2026-11-17
---

# Theo dõi nhân viên AI trên trang Kanban của Hermes

## Yêu cầu của Giám đốc (2026-11-17)

Xem trên **trang Kanban của Hermes Agent** từng nhân viên AI đang làm gì, chi tiết **từng bước và nút thắt**, để
cải tiến bất cứ lúc nào.

## Sự thật định hình thiết kế

- Hermes Agent có Kanban tích hợp: CLI `hermes kanban …`, tab Kanban trong dashboard (cổng 9119), dữ liệu SQLite
  `kanban.db` trong `$HERMES_HOME`, board đặt tên ở `$HERMES_HOME/kanban/boards/<slug>/`. CLI, dashboard và tool
  của agent cùng đọc/ghi một DB ([tài liệu](https://hermes-agent.nousresearch.com/docs/user-guide/features/kanban)).
- Bộ điều phối Kanban của Hermes chạy trong gateway, mỗi 60 giây **nhận task `ready`** và khởi chạy profile được
  giao. Task phản chiếu từ Ops **không bao giờ được ở `ready`**, nếu không Hermes sẽ tự chạy agent cho nó.
- Tài liệu là bản mới nhất; server chạy `nousresearch/hermes-agent:v0.22.5`. Lệnh, cờ và JSON phải được kiểm trên
  đúng image trước khi viết code (phase 00).
- Dây chuyền thật nằm trong Ops: `dispatcher_jobs` và `job_events` (from_state, to_state, at, note) trong DB
  Dispatcher. PR #317 thêm bản trạng thái JSON trên volume `ops-status` (Ops ghi, service khác chỉ đọc).
- Ràng buộc: không mount Docker socket; terminal Hermes tắt; việc định kỳ thuộc code, không gọi LLM; không ghi
  thẳng vào `kanban.db` (chỉ dùng CLI chính thức); không đưa bí mật hay nội dung Internet thô lên board.
- Dashboard đang **tắt** (`HERMES_DASHBOARD=0`); hạ tầng bật qua Tailscale + Caddy (profile `dashboard`) đã có sẵn.

## Kết quả mong đợi

Board **"Phòng Marketing"** trong dashboard Hermes:

| Cột Kanban | Bước Dispatcher |
|---|---|
| Triage | thẻ mới nhận (`new`) |
| Todo | `text_done`, `rendered`, `packaged` (chờ bước sau) |
| Running | đang viết, dựng, đóng gói |
| Review | `script_review`, `package_review` (chờ Giám đốc) |
| Blocked | lỗi "cần người xử lý", `rejected` |
| Done | đã đăng |

Mỗi thẻ: người phụ trách hiện tại (✍️ Copywriter, 🛡️ Brand Guard, 🎬 Dựng video, 📦 Đóng gói, 📌 Publisher),
bảng chi tiết (thời gian từng bước, lần thử, lỗi cuối, điểm Brand Guard, phút chờ duyệt, link đăng), và dòng thời
gian là bình luận theo từng sự kiện. Thêm một thẻ ghim "Nút thắt tuần".

## Phase

| # | Phase | Trạng thái |
|---|---|---|
| 00 | [Kiểm Kanban trên đúng image v0.22.5](phase-00-verify-kanban-cli.md) | pending |
| 01 | [Dữ liệu dòng thời gian từ Ops](phase-01-activity-feed.md) | pending |
| 02 | [Service phản chiếu lên board Hermes](phase-02-kanban-mirror.md) | pending |
| 03 | [Bật dashboard và kiểm trên server](phase-03-enable-dashboard.md) | pending |
| 04 | [Báo cáo nút thắt hằng tuần](phase-04-bottleneck-report.md) | pending |

Phase 01 và 04 song song được (khác file). Phase 02 cần 00 và 01. Phase 03 cần 02.

## Tiêu chí hoàn thành

- [ ] Mỗi video đang chạy hoặc đã xong trong 7 ngày có đúng một thẻ trên board "Phòng Marketing", đúng cột trong
  vòng 1 phút sau khi Dispatcher đổi bước
- [ ] Thẻ có dòng thời gian từng bước kèm số giây, lần thử, lỗi đã làm sạch, điểm Brand Guard, phút chờ duyệt
- [ ] Không thẻ phản chiếu nào bị bộ điều phối Hermes nhận hay khởi chạy agent (kiểm `task_runs` rỗng)
- [ ] Board cập nhật khi Ops hoặc service phản chiếu khởi động lại; không trùng thẻ, không trùng bình luận
- [ ] Báo cáo tuần có thời gian trung vị và p90 từng bước, lỗi hay gặp nhất, số lần thử, thời gian chờ duyệt
- [ ] Không bí mật, chat id, đường dẫn file hay nội dung Internet thô trên board

## Ngoài phạm vi

- Điều khiển dây chuyền từ board (kéo thẻ để duyệt hay chạy lại): quyết định vẫn là nút Telegram.
- Theo dõi chi phí model (Giám đốc chọn mức "từng bước + nút thắt").
- Thay GitHub Issue làm nguồn sự thật của thẻ nội dung.

## Câu hỏi còn mở

- Giám đốc bật dashboard qua Tailscale (cần `HERMES_DASHBOARD=1`, profile `dashboard`, IP được phép, file
  `secrets/dashboard.env`) hay muốn cách truy cập khác?
