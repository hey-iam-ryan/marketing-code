---
title: "Ưu tiên S4: chia task còn lại cho tranhau2005, vuongnguyen-se, devops-king-max"
description: "Rút ngắn đường găng T019 → T021 → T024 bằng cách code S4 song song tuần dry-run"
status: pending
priority: P1
effort: "~3 tuần lịch từ ngày 0"
branch: docs/assign-remaining-tasks
tags: [roadmap, planning, phase-4]
blockedBy: []
blocks: []
created: 2026-11-10
---

# Ưu tiên S4: hệ thống tự đăng sau khi duyệt

## Kết quả mong muốn (đã chốt với Ryan qua /ak-advise)

Hermes lập kế hoạch tuần, Giám đốc bấm ✅ Duyệt trên Telegram, Ops đăng; có báo cáo và Analyst.

**Done means**

1. T019–T024 có `status: xong` trong `tasks/`, Issue #27–#32 đã đóng.
2. Bấm Duyệt trên Telegram làm Ops đăng thật đúng 1 lần; người không có quyền bấm bị từ chối (0 bài).
3. `scripts/verify-hermes.sh` đạt sau deploy; Hermes vẫn không có đường đăng.

**Ngoài phạm vi:** T015 Facebook (hoãn). S2 (T008, T010) và POC T004/T005 **hạ ưu tiên, không bỏ**.

**Ràng buộc:** chỉ Publisher (code) đăng, sau khi Giám đốc duyệt; việc định kỳ chạy bằng code;
mọi thay đổi qua PR có review chéo; **code S4 được viết trên nhánh trong tuần dry-run nhưng chỉ
merge sau khi T019 xong**.

## Phân công

| Người | Ưu tiên 1 (S4) | Ưu tiên 2 | Lý do |
|---|---|---|---|
| devops-king-max | T019, T021 | review chéo | Nhanh nhất, giữ đúng đường găng trong `services/ops` |
| vuongnguyen-se | T022, T023 | T008, T010 | Báo cáo → Analyst cùng một người, tự chốt định dạng số liệu |
| tranhau2005 | T020, T024 | T005, T004 | Hermes + skill; review PR #75 |

T007 vẫn của Ryan. Chuyển T022 từ devops sang vuong là thay đổi so với bản đầu, Ryan đã xác nhận.

## Lịch

```text
Ngày 0   : merge PR #75 (Hậu review) · gán assignee · Ryan chốt luật duyệt T021
Tuần 1   : devops T019 dry-run + code T021 trên nhánh
           hau T020 trên nhánh            vuong T022 trên nhánh
Đầu tuần 2: T019 xong → merge T021, T020, T022 (review chéo)
Tuần 2–3 : hau T024 (chờ T020, T021)    vuong T023 (chờ T022)    devops review + deploy
Sau đó   : vuong T008 → T010 · hau T005, T004
```

Đường găng: **T019 → T021 → T024**.

## Các phase

| Phase | Nội dung | Người | Trạng thái |
|---|---|---|---|
| [01](phase-01-assign-on-github.md) | Ngày 0: PR #75, branch protection, assignee, luật duyệt | Ryan + Claude + Hậu | pending |
| [02](phase-02-devops-king-max-ops.md) | T019, T021 | devops-king-max | pending |
| [03](phase-03-vuongnguyen-se-content.md) | T022, T023, rồi T008, T010 | vuongnguyen-se | pending |
| [04](phase-04-tranhau2005-hermes.md) | T020, T024, rồi T005, T004 | tranhau2005 | pending |

## Chỉ số thành công

- T024 `xong` trong ~3 tuần kể từ ngày 0.
- Không task S4 nào chờ người quá 2 ngày (đo bằng thời gian giữa task phụ thuộc merge và PR kế tiếp mở).
- Test T021: bấm Duyệt → 1 bài; bấm lại → vẫn 1 bài; người lạ → 0 bài.

## Rủi ro

| Rủi ro | Xử lý |
|---|---|
| Dry-run lỗi nặng ở hàng đợi | Dừng code S4, dồn người sửa Ops; chỉ mất phần code trên nhánh |
| Code viết trước phải làm lại | Chỉ merge sau T019; nhánh rebase lên `main` trước khi review |
| Vuong chưa quen `services/ops` | devops review PR T022; dùng lại `ops_queue.py`, `runner.py` |
| Ba người merge song song đụng `docs/roadmap.md` | Làm theo hướng dẫn giải xung đột roadmap (#45): render lại thay vì sửa tay |

## Câu hỏi còn mở

1. Ai được bấm Duyệt: chỉ `TELEGRAM_OWNER_ID` hay cả `TELEGRAM_ALLOWED_USERS`? Nút đặt ở topic `#duyệt` của group hay DM? (Ryan quyết trước khi T021 code phần quyền.)
2. Tên git "Thuận Đào" (26 commit) là ai trong ba người — ảnh hưởng ước lượng tải.
