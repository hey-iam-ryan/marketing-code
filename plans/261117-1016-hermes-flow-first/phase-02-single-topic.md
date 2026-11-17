---
phase: 02
title: "Một topic, Trưởng phòng nói như trưởng phòng"
status: pending
---

# Phase 02: Một topic, Trưởng phòng nói như trưởng phòng

Thực hiện T055 (Max, Issue #287) theo `plans/261116-1101-living-marketing-department/phase-02-single-topic.md`.
Giám đốc giữ T055 cho Max (17/11/2026).

## Việc chính

1. Một topic "Phòng Marketing": tin Hermes, kịch bản nháp, nút duyệt, báo cáo sáng, lời nhân viên (T054).
2. Nút duyệt gửi trả lời vào chuỗi của video và được ghim khi đang chờ.
3. Hermes nói như trưởng phòng ("em giao Copywriter…"), tóm tắt tiến độ bằng `list_dispatcher_jobs` (#317).
4. Giữ được cấu hình hai topic cũ.

## Phụ thuộc

PR #317 và #318 đã merge (phase 01).

## Kiểm tra

Unittest; Server check `dispatcher` và `approvals` sau deploy; một video thử đi trọn trong một topic.
