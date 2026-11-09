---
phase: 6
title: "Các POC còn lại"
status: pending
priority: P2
effort: "1-2 ngày (rải rác, song song)"
dependencies: []
---

# Phase 06: Các POC còn lại (T001, T002, T004, T005)

## Mục tiêu
Mỗi POC có kết luận **đạt / không đạt / đạt có điều kiện** và phương án đi tiếp, ghi trong Issue tương ứng. T003 (POC #5) đã làm ở bước 9 của phase 04.

## Thứ tự
- **Làm ngay, không chờ Hermes:** T004 (YouTube, #6) và T005 (Claude Code / Codex, #7).
- **Sau phase 04:** T001 (Topics, #3) và T002 (field Projects, #4).

## T004: YouTube API từ project chưa audit (#6, Q5)
1. Dùng Google Cloud project đã tạo cùng Ryan (A6), bật YouTube Data API v3, tạo OAuth client loại Desktop.
2. Đăng 1 video test dài 5 giây ở chế độ `unlisted`, rồi 1 video ở chế độ `public`.
3. Sau 1 giờ, kiểm tra trạng thái trong YouTube Studio: có bị chuyển sang private hoặc bị khóa không.
4. Xóa cả hai video sau khi ghi kết quả. Không lưu file OAuth trong repo.
- **Kết luận cần ghi:** có bị khóa private không. Nếu có: Phase 3 cần nộp audit, hoặc Phase 2–3 đăng tay.

## T005: Claude Code / Codex qua GitHub (#7, Q10)
1. Chờ Ryan làm A6b: cài GitHub App vào `marketing-code` (cần quyền admin).
2. Tạo Issue test nhỏ, ví dụ "sửa lỗi chính tả trong README". Comment `@claude` một lần, `@codex` một lần.
3. Ghi lại:
   - cần API key hay token gắn với gói;
   - số phút Actions đã dùng (tab Actions → usage);
   - điều khoản dùng gói cá nhân cho tự động hóa (dẫn link).
4. Đóng PR test mà không merge.
- **Kết luận cần ghi:** tốn gì mỗi tháng nếu dùng ở Phase 2. Nếu không hợp lệ hoặc tốn tiền: giữ cách dự phòng là Ryan tự giao thẻ trên máy.

## T001: Telegram Topics (#3)
1. Group đã bật Topics (A3). Tạo 3 topic `#lệnh`, `#duyệt`, `#báo-cáo`.
2. Nhắn Hermes trong từng topic, kiểm tra Hermes trả lời **đúng topic**.
- **Kết luận cần ghi:** hỗ trợ đủ hay không. Nếu không: dùng nhiều group, hoặc gộp vào một chat.

## T002: Field GitHub Projects bằng fine-grained token (#4)
1. Board đang thuộc tài khoản cá nhân. Thêm field thử `Nhân viên` (single select).
2. Nhờ Hermes đặt field cho thẻ test.
   - Nếu MCP hiện tại không có tool Projects: kiểm tra trực tiếp bằng token đó qua GraphQL `updateProjectV2ItemFieldValue` trên máy Hậu, không thêm tool vào Hermes.
- **Kết luận cần ghi:** được hay không. Nếu không: giữ label làm nguồn sự thật đến hết Phase 3, **không** cấp classic token quyền rộng.

## Kiểm tra
- 4 Issue #3, #4, #6, #7 mỗi Issue có comment kết luận theo mẫu: Kết quả, Bằng chứng, Ảnh hưởng tới thiết kế, Đề xuất.
- Không còn video test trên kênh. Không còn PR test đang mở.

## Tiêu chí xong
- [ ] T001, T002, T004, T005 có kết luận trong Issue.
- [ ] Các kết luận làm thay đổi thiết kế đã được liệt kê để phase 07 cập nhật tài liệu.
