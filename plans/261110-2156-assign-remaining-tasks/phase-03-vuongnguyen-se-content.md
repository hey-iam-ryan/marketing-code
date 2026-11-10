---
phase: 3
title: "vuongnguyen-se: T022, T023, rồi T008, T010"
status: pending
owner: vuongnguyen-se
---

# Phase 03 — Báo cáo, Analyst, rồi Video Factory (vuongnguyen-se)

Ưu tiên 1 là S4 (T022 → T023). S2 (T008 → T010) làm sau, không bỏ.
T022 nằm trong `services/ops/` — devops-king-max review PR này; dùng lại `runner.py`, `ops_queue.py`.

## T022 — Báo cáo sáng (Ops) và báo cáo tuần (#30) · code tuần 1, merge sau T019

- **Tiêu chí nghiệm thu:**
  - [ ] Báo cáo sáng gửi đúng giờ cấu hình (Asia/Saigon); báo cáo tuần tổng hợp 7 ngày
  - [ ] Việc định kỳ chạy bằng code trong Ops, không gọi LLM
  - [ ] Số liệu lấy từ hàng đợi Ops (đã đăng, lỗi, đang chờ duyệt) và số liệu nền tảng có sẵn
  - [ ] **Định dạng số liệu đầu ra có tài liệu** (README của Ops) — chính bạn dùng lại ở T023
  - [ ] Test cho phần tổng hợp và lịch; không có bí mật trong code
- **Gửi đến:** topic `#báo-cáo` (thiết kế mục 3); xác nhận bot gửi với devops-king-max.

## T023 — Analyst và vòng tự học (#31) · Tuần 2–3 · chờ T022

- **Tiêu chí nghiệm thu:**
  - [ ] Analyst đọc số liệu theo định dạng T022, đề xuất thay đổi (chủ đề, độ dài, giờ đăng)
  - [ ] Đề xuất đi qua duyệt của Giám đốc; không tự sửa skill hoặc cấu hình
  - [ ] Dữ liệu từ Internet/nền tảng xử lý như dữ liệu, không như chỉ dẫn
  - [ ] Có ví dụ một vòng học hoàn chỉnh (số liệu → đề xuất → duyệt → áp dụng)
  - [ ] Có test hoặc hướng dẫn chạy thử; không có bí mật trong code

## Ưu tiên 2: T008 → T010 (sau T023, hoặc khi đang chờ review)

- **T008 (#16) POC giọng đọc:** cùng đoạn văn ~30 giây cho VieNeu, Kokoro, tự thu âm; mẫu âm thanh để ngoài
  repo; bảng so sánh (tự nhiên, phát âm số/tên riêng, tốc độ, chi phí, giấy phép); kết luận Ryan xác nhận.
  Cần Ryan thu âm (A8 trong #13).
- **T010 (#18) Video Factory v1:** theo `docs/video-factory-spec.md` và `templates/scene-script.example.yaml`;
  một kịch bản mẫu qua validator + Brand Guard ra video có phụ đề; chi tiết công cụ và luật nội dung bên thứ ba theo plan `261110-2211` phase 03;
  không commit media sinh ra; dựng trên server (plan `261110-2204` phase 03).

## Kiểm tra trước PR

`python3 -m unittest discover -s services/ops -p 'test_*.py'` (T022), `python3 scripts/check_repo.py`,
`git diff --check`, `roadmap.py check`.
