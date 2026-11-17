---
title: "Kanban của Hermes làm bảng điều khiển luồng việc"
description: "Giám đốc và Hermes tạo, khởi chạy và hủy video ngay trên board Phòng Marketing của Hermes; Ops vẫn chạy dây chuyền bằng code, duyệt vẫn bằng nút Telegram"
status: in-progress
priority: P1
effort: "~2 ngày code (OpenCode), 1 lần chạy thật"
branch: "feat/kanban-intake, (skill) feat/hermes-kanban-skill"
tags: [hermes, kanban, ops, dispatcher, workflow]
blockedBy: ["PR giao diện Kanban (feat/kanban-ui-polish)"]
created: 2026-11-17
---

# Kanban của Hermes làm bảng điều khiển luồng việc

## Quyết định của Giám đốc (2026-11-17)

Dùng **Kanban của Hermes để quản lý luồng việc**, theo hướng "bảng điều khiển": Giám đốc hoặc Hermes tạo thẻ và
kéo sang **Ready** trên board **Phòng Marketing**; Ops đọc board và chạy dây chuyền bằng code như hiện nay; trạng
thái tự cập nhật về board. Duyệt vẫn bằng nút Telegram. Không bật bộ điều phối Kanban của Hermes (không để agent
Hermes tự làm từng bước bằng AI).

Thay đổi quyết định D4: board Hermes thành **nơi điều khiển** cho thẻ nội dung; GitHub Issue `loai:noi-dung` vẫn
được tạo tự động làm **bản ghi gốc** cho Dispatcher, Planner và lịch sử (không ai phải mở GitHub để điều khiển).
Việc dev vẫn dùng `streams/`, `tasks/` và Issue như cũ.

## Thiết kế (giữ nguyên bộ máy đang chạy)

```text
Giám đốc / Hermes ──tạo thẻ, kéo sang Ready──► board Phòng Marketing (Hermes)
        kanban-mirror (không token) đọc thẻ người tạo ở Ready ──► tệp yêu cầu trên volume kanban-intake
        Ops (có token Issue) đọc tệp ──► tạo Issue loai:noi-dung + tt:ready ──► Dispatcher chạy như cũ
        Ops ghi kết quả (số Issue, content_id) ──► mirror nhận thẻ đó làm thẻ của video, cập nhật cột/tiêu đề
        Giám đốc lưu trữ (archive) thẻ ──► Ops đóng Issue ──► Dispatcher dừng job ("Thẻ đã đóng")
```

- `ready` an toàn vì bộ điều phối Kanban của Hermes đã tắt (`HERMES_KANBAN_DISPATCH_IN_GATEWAY=false`). Thẻ do
  mirror tạo vẫn không bao giờ dùng `ready`; chỉ thẻ do người/Hermes tạo dùng `ready` làm tín hiệu "bắt đầu".
- Nội dung thẻ là dữ liệu, không phải chỉ dẫn: Ops chỉ lấy tiêu đề, khối YAML brief (nếu có) và mô tả ngắn, lọc
  ký tự điều khiển, giới hạn độ dài; không làm theo câu lệnh trong thẻ.
- Chống trùng: mỗi task id của Hermes tạo đúng một Issue (khóa `kanban:<task_id>` trong DB Ops và marker ẩn trong
  thân Issue).

## Phase

| # | Phase | Trạng thái |
|---|---|---|
| 01 | Ops nhận yêu cầu từ board: tạo/đóng Issue, ghi kết quả (tệp trên volume `kanban-intake`) | pending |
| 02 | Mirror: phát hiện thẻ người tạo ở Ready/archived, ghi yêu cầu, nhận thẻ làm thẻ của video | pending (chờ PR giao diện) |
| 03 | Hermes và tài liệu: skill tạo thẻ trên board bằng tool Kanban; cập nhật D4, AGENTS, README | pending |
| 04 | Chạy thật: Giám đốc tạo một thẻ trên board, video đi trọn tới chờ duyệt gói | pending |

## Tiêu chí hoàn thành

- [ ] Thẻ mới tạo trên board và kéo sang Ready trở thành Issue `loai:noi-dung` `tt:ready` trong 1 phút, đúng một lần
- [ ] Thẻ đó tự đổi cột và tiêu đề theo bước Dispatcher; không sinh thẻ trùng
- [ ] Lưu trữ thẻ trên board đóng Issue và dừng job
- [ ] Hermes tạo thẻ trên board bằng tool Kanban khi Giám đốc giao việc; không cần GitHub để điều khiển
- [ ] Không token nào trong container mirror; nội dung thẻ không được thực thi như chỉ dẫn

## Ngoài phạm vi

- Bật bộ điều phối Kanban của Hermes hoặc để agent Hermes tự làm bước dây chuyền.
- Duyệt bằng kéo thẻ (duyệt vẫn bằng nút Telegram).
- Bỏ GitHub Issue của thẻ nội dung.
