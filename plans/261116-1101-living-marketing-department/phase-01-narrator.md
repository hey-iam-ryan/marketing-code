---
phase: 01
title: "Người kể chuyện: sự kiện → lời nhân viên"
status: in-progress
---

# Phase 01: Người kể chuyện

## Ý tưởng

Dispatcher đã ghi mọi lần chuyển bước vào `job_events` và bình luận lên thẻ (`_comment_card`). Thêm một
"người kể chuyện" (module mới trong `services/ops/`) đọc các sự kiện đó và gửi **một tin ngắn** vào topic phòng ban,
dưới tên nhân viên phụ trách bước đó.

| Sự kiện | Nhân viên | Mẫu câu (ví dụ) |
|---|---|---|
| tạo job từ thẻ | Trưởng phòng | Nhận thẻ #281 "…" · vn-0202, giao Copywriter. |
| new → text_done | ✍️ Copywriter | Viết xong kịch bản "…", 8 cảnh, 56 giây. |
| Brand Guard chấm | 🛡️ Brand Guard | 84/100, đạt (hoặc: 61/100, chưa đạt vì …; trả Copywriter sửa). |
| rendering / rendered | 🎬 Dựng video | Bắt đầu dựng… / Xong: 54 giây, nhạc mysterious. |
| packaged | 📦 Đóng gói | Gói đủ 12 file, caption 3 nền tảng. |
| queued / sent | 📌 Publisher | Đã đăng: YouTube <link> · Telegram <link>. |
| lỗi / bi-chan | người phụ trách bước | Kẹt ở …, lý do ngắn; đã báo Trưởng phòng. |

## Việc (TDD)

1. Mẫu câu tiếng Việt cố định theo từng sự kiện, điền số liệu từ job/report (không LLM). Tiêu đề chuyện chỉ hiện dạng
   đã lọc và cắt ngắn.
2. Mỗi `content_id` một chuỗi trả lời: tin đầu tiên là gốc, các tin sau trả lời vào đó; lưu message id trong DB của Ops.
3. Không trùng: mỗi sự kiện gửi đúng một lần (khóa theo id sự kiện); gửi lỗi thì thử lại có giới hạn, không chặn Dispatcher.
4. Bật/tắt bằng cấu hình (`DEPARTMENT_CHAT_ENABLED`, chat/topic đích); mặc định tắt cho tới khi Giám đốc bật.

## Kiểm tra

Unittest `services/ops` (transport Telegram giả, đủ một vòng đời job); `check_repo.py`.
