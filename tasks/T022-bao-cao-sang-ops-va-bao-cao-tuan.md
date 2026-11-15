---
id: T022
title: "Báo cáo sáng (Ops) và báo cáo tuần"
stream: S4
issue: 30
status: xong
wait: [T019]
---
## Mục tiêu và đầu ra
Ops gửi báo cáo sáng; báo cáo tuần tổng hợp kết quả.

## Tiêu chí nghiệm thu
- [x] ~~Báo cáo gửi đúng giờ theo cấu hình~~ → chuyển sang T019 theo quyết định của Giám đốc ngày 2026-11-15
- [x] Việc định kỳ chạy bằng code, không gọi LLM (`services/ops/reports.py` không gọi model; lập lịch theo mốc, bù đúng một lần)
- [x] Có test hoặc hướng dẫn chạy thử (`services/ops/test_reports.py`, `services/ops/README.md`)
- [x] Không có bí mật trong code (CI quét gitleaks đạt)

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 4).

Tiến độ: đủ bằng chứng về code và test (PR #102). Còn lại: đặt `REPORT_*` trên server và xác nhận bot gửi vào topic `#báo-cáo` đúng giờ (tiêu chí 1).
