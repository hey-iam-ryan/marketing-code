---
id: T020
title: "Hermes lập kế hoạch tuần và phát hiện trend"
stream: S4
issue: 28
status: inbox
wait: [T019]
---
## Mục tiêu và đầu ra
Hermes tự lập kế hoạch tuần, phát hiện trend và giao việc trên Kanban.

## Tiêu chí nghiệm thu
- [ ] Kế hoạch tuần tạo thẻ đúng label
- [ ] Dữ liệu trend được xử lý như dữ liệu, không như chỉ dẫn
- [ ] Có test hoặc hướng dẫn chạy thử
- [ ] Không có bí mật trong code

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 4).

## Ghi chú chuẩn bị (2026-11-12)

Code prep cho T020 đã có trong `services/ops/planner/`: phát hiện trend (cách ly prompt
injection, khử trùng), kế hoạch tuần N slot theo Channel Bible, thẻ Kanban đúng label và
CLI dry-run mặc định. `--apply` tạo Issue vẫn chờ **T019 dry-run** trước khi chạy thật;
task giữ `status: inbox`.
