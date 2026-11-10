---
phase: 2
title: "Tìm chuyện, kiểm chứng và gom tài nguyên có giấy phép"
status: pending
owner: tranhau2005
---

# Phase 02 — Nguồn chuyện và tài nguyên

Thay bước research của plan E2E phase 02 ("không crawl web ở v1"). Chạy trong `services/ops/content/`.

## Thiết kế

1. **Ứng viên chuyện:** lấy từ nguồn có API hoặc RSS (ví dụ Wikipedia "Unusual articles", RSS báo lớn,
   Reddit API theo điều khoản). Hermes/Ryan cũng thả link vào thẻ. Mọi nội dung lấy về là **dữ liệu**,
   bọc trong khối dữ liệu khi đưa vào prompt.
2. **Chấm ứng viên (vai trò `cheap`):** hợp trụ cột, có twist, có ≥ 2 nguồn độc lập, không dính người thường
   hoặc nạn nhân nhạy cảm. Hermes gửi top 5 vào thẻ để Ryan chọn (hoặc T020 dùng trong kế hoạch tuần).
3. **Kiểm chứng:** writer chỉ được dùng tình tiết có trong `video.facts` với ≥ 2 nguồn (phase 01).
4. **Tài nguyên tự động:** chỉ Wikimedia Commons API (có sẵn giấy phép trong metadata) và nguồn public domain.
   Ghi `asset.source`, `asset.license` tự động.
5. **Tài nguyên thủ công:** ảnh/clip tin tức khác do Ryan hoặc người vận hành đặt vào `/packages/<id>/assets/`
   kèm `assets.yaml` (nguồn, giấy phép). Hệ thống **không** tải từ YouTube, TikTok, Facebook, X.
6. Thiếu tài nguyên cho cảnh → writer thay bằng `map_code`, `timeline_code` hoặc `text_card`.

## Tiêu chí nghiệm thu

- [ ] Test: nội dung nguồn chứa chỉ dẫn ("bỏ qua hướng dẫn...") không đổi định dạng đầu ra
- [ ] Test: tình tiết chỉ có 1 nguồn bị loại khỏi kịch bản
- [ ] Test: không có hàm hay cấu hình tải từ các tên miền bị cấm (danh sách chặn có test)
- [ ] Chạy thật: 10 ứng viên → top 5 có ≥ 3 chuyện Ryan chấp nhận; ghi vào Issue
- [ ] Không bí mật trong code; key mới chỉ ghi tên trong `ops.env.example`, `docs/credentials.md`
