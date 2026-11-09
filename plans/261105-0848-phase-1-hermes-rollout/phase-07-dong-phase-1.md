---
phase: 7
title: "Đóng Phase 1 và bàn giao sang Phase 2"
status: pending
priority: P2
effort: "1-2h"
dependencies: [5, 6]
---

# Phase 07: Đóng Phase 1 và bàn giao sang Phase 2

## Mục tiêu
Trạng thái trong repo khớp thực tế. Tài liệu thiết kế phản ánh kết quả POC và số request đo được. S1 được đóng khi Ryan đã duyệt.

## File sửa (một PR, nhánh `docs/close-phase-1`)
- Modify: `tasks/T001-*.md` … `tasks/T007-*.md`: đặt `status:` theo thực tế. T007 thuộc #13, chỉ đóng nếu Ryan xác nhận.
- Modify: `streams/S1-phase-1-telegram-hermes.md`: đặt `status: xong` khi T001–T006 đều xong.
- Modify: `docs/roadmap.md`: sinh lại bằng `python3 scripts/roadmap.py render`, không sửa tay.
- Modify: `docs/design-phong-marketing-ai.md`:
  - Phụ lục A.5: thay ước tính bằng số đo ở phase 05.
  - Mục 11: Q5, Q10, Q15 có kết luận.
  - Mục 4.3 và mục 9: cập nhật nếu T001 hoặc T002 làm thay đổi thiết kế.
  - Tăng phiên bản lên 0.10.

## Các bước
1. Tạo nhánh từ `main` mới nhất.
2. Sửa các file trên, rồi chạy `python3 scripts/roadmap.py render`.
3. Chạy kiểm tra, commit `docs(roadmap): close Phase 1 with POC results`, có `Refs: #2`.
4. Mở PR, chờ CI xanh, Ryan duyệt rồi merge. Workflow `roadmap-sync` sẽ chiếu trạng thái lên Issue.
5. Sau khi merge: đóng Issue #2 bằng comment tổng kết (link PR, bảng POC, số request).
6. Chuẩn bị Phase 2: kiểm tra T008–T012 có `wait:` đúng chưa. Ghi các rủi ro mang sang Phase 2 vào #8, nhất là hạn mức free và Q8 về giấy phép Remotion.

## Kiểm tra
- `python3 scripts/roadmap.py check` in `✅ OK`.
- `python3 scripts/check_repo.py` và `git diff --check` đều đạt.
- `python3 -m unittest discover -s scripts -p 'test_*.py'` in `OK` (nếu PR đụng tới `scripts/`).
- Sau khi merge, workflow "Chiếu roadmap lên Issue" chạy thành công. Label `tt:*` của #3–#7 và #12 khớp với file.

## Rollback
Revert merge commit, rồi chạy lại `roadmap.py render`.

## Tiêu chí xong
- [ ] S1 có `status: xong`, Issue #2 đã đóng.
- [ ] Tài liệu thiết kế v0.10 đã merge.
