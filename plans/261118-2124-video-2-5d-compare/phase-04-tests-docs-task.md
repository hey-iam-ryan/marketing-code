---
phase: 4
title: "Tài liệu, task và kiểm tra cuối"
status: completed
dependsOn: [2, 3]
---

## File
- `services/video-2-5d/README.md`: mục đích (so sánh), kiến trúc, cách tải model Whisper, cách chạy so sánh, giới hạn, ghi nguồn bộ script gốc và lưu ý giấy phép.
- `AGENTS.md`: thêm `video-2-5d/` vào dòng `services/` của bảng.
- `tasks/T080-pipeline-video-2-5d-de-so-sanh.md` (stream S2, `status: dang-lam`, không có `issue:`), rồi `python3 scripts/roadmap.py render`.
- CI: nếu `.github/workflows/ci.yml` chạy test từng service, thêm test của `video-2-5d` theo cùng mẫu.

## Kiểm tra
`python3 scripts/check_repo.py`, `git diff --check`, `python3 scripts/roadmap.py check`, test service, actionlint nếu sửa workflow.

## Kết quả
`services/video-2-5d/README.md` ghi mục đích so sánh nội bộ, nguồn và giấy phép, Cycles
CUDA thay EEVEE (`EGL_BAD_MATCH`), cách tải model Whisper, cách chạy và giới hạn.
`AGENTS.md` thêm `video-2-5d/`; `tasks/T080-pipeline-video-2-5d-de-so-sanh.md` ở trạng
thái `dang-lam`, không có `issue:`; CI chạy test service (`tests/__init__.py` để
unittest discover được). Báo cáo lượt chạy thật: [`reports/compare-vn-0201.md`](reports/compare-vn-0201.md).
