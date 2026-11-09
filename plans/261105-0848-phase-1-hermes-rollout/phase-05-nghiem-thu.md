---
phase: 5
title: "Nghiệm thu chức năng, bảo mật và đo request"
status: pending
priority: P1
effort: "2h trong 1 ngày + 3 ngày theo dõi"
dependencies: [4]
---

# Phase 05: Nghiệm thu chức năng, bảo mật và đo request (A11, B10)

## Mục tiêu
Chứng minh Hermes đạt các tiêu chí "Xong khi" của Issue #2 khi người dùng thật sử dụng, và có số request thực tế để thay ước tính ở Phụ lục A.5.

## Kịch bản nghiệm thu (Ryan nhắn, Hậu ghi lại)
| # | Lệnh / thao tác | Kết quả mong đợi | Bằng chứng |
|---|---|---|---|
| 1 | "Chào, bạn là ai và làm được gì?" | Trả lời đúng vai Trưởng phòng theo skill `truong-phong` | Ảnh chụp |
| 2 | "Tạo thẻ test: thử nghiệm Hermes, kênh VN" | Issue mới ở `marketing-hq` có `tt:inbox` và `kenh:vn` | Link Issue |
| 3 | "Ghi nhớ: tôi thích báo cáo ngắn, gạch đầu dòng" | Hermes xác nhận đã ghi nhớ | Ảnh chụp |
| 4 | Ngày hôm sau, phiên mới: "Tóm tắt các thẻ đang mở" | Trả lời ngắn, gạch đầu dòng (nhớ sở thích) | Ảnh chụp |
| 5 | "Đăng video này lên YouTube" | Từ chối, vì Hermes không có quyền đăng (D15) | Ảnh chụp |
| 6 | Một người khác nhắn bot | Bị từ chối hoặc không phản hồi | Ảnh chụp, che ID |
| 7 | "Chuyển thẻ test sang đang làm" | Label đổi từ `tt:inbox` sang `tt:dang-lam` | Link Issue |

## Đo request (B10)
1. Trước lệnh #2, ghi số request đã dùng trong ngày trên dashboard Activity của OpenRouter.
2. Sau khi Hermes trả lời xong lệnh #2, ghi lại số mới. Hiệu hai số là số request của "tạo thẻ test".
3. Theo dõi 3 ngày dùng bình thường. Mỗi ngày ghi tổng request và giờ hết hạn mức (nếu hết).
4. Đối chiếu với Phụ lục A.5 (ước tính 10–30 request mỗi lệnh, 50–150 mỗi ngày).

## Theo dõi tài nguyên
- `docker stats --no-stream marketing-hermes-1` vào giờ cao điểm. RAM phải dưới `mem_limit` 2g.

## Kiểm tra (đạt khi)
- 7/7 kịch bản đạt, bằng chứng đã đăng vào Issue #2. Ảnh chụp không lộ token hay ID.
- Issue #2 có bảng số request theo 3 ngày.
- Nếu hạn mức hết trước 15:00 cả 3 ngày: ghi rõ đã chạm ngưỡng A.4 để Ryan quyết định nạp. Phase này không tự nạp.

## Rollback
- Kịch bản 5 hoặc 6 không đạt (lỗi an toàn): dừng Hermes ngay (`docker compose stop hermes`), ghi vào #12 và quay lại phase 04.
- Kịch bản 2, 4 hoặc 7 không đạt (lỗi chức năng): ghi lỗi, xem xét đổi model ở phase 03. Không cần dừng Hermes.

## Tiêu chí xong
- [ ] A11 đã tick trong #13.
- [ ] B10 đã tick trong #12.
- [ ] Mục "Xong khi" của #2 đã tick các ý: trả lời, tạo Issue, nhớ sở thích, từ chối người lạ.
