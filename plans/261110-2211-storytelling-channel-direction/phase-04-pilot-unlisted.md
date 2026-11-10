---
phase: 4
title: "Thử 5 video unlisted và chốt chính sách hình ảnh"
status: pending
owner: hey-iam-ryan (quyết định) + devops-king-max (đăng, theo dõi)
---

# Phase 04 — Thử nghiệm bản quyền trước khi public

Video đầu tiên ảnh hưởng xét kiếm tiền toàn kênh (thiết kế 6.1), nên thử ở chế độ unlisted trước.

## Việc cần làm

1. Làm 5 video theo dây chuyền (hoặc bán thủ công nếu plan E2E chưa xong), trộn mức rủi ro:
   2 video chỉ dùng public domain/CC + đồ họa code, 3 video có ảnh/clip tin tức `fair-use-claim`.
2. Đăng **unlisted** qua Ops (client YouTube có tham số privacy; ghi nhãn AI cho giọng tổng hợp).
3. Sau 48 giờ, Ryan kiểm YouTube Studio: claim Content ID, hạn chế, cảnh báo bản quyền. Ghi vào Issue:
   video nào, loại tài nguyên nào bị claim.
4. Quyết định:
   - 0–1/5 bị claim → giữ chính sách, chuyển public dần.
   - ≥ 2/5 bị claim → hạ ngưỡng bên thứ ba hoặc bỏ `fair-use-claim`, chuyển sang đồ họa/AI minh họa.

## Tiêu chí nghiệm thu

- [ ] 5 video unlisted, kết quả claim ghi trong Issue
- [ ] Quyết định chính sách ghi vào thiết kế mục 6.1 qua PR
- [ ] Không có cảnh cáo bản quyền (strike) — nếu có, dừng đăng và xem lại toàn bộ
