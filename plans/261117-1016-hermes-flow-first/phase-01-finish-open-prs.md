---
phase: 01
title: "Đóng các PR đang mở của luồng Hermes"
status: in-progress
---

# Phase 01: Đóng các PR đang mở của luồng Hermes

| PR | Việc | Trạng thái 17/11 |
|---|---|---|
| #317 | #308: Dispatcher ghi log từng bước, bình luận thẻ khi bắt đầu dựng/đóng gói, tool `list_dispatcher_jobs` cho Hermes | CI xanh, đang review |
| #318 | T054: người kể chuyện phòng ban (mặc định tắt) | CI xanh, đang review |
| #298 | T058: AI tự duyệt khi Giám đốc ủy quyền (mặc định tắt) | sửa lượt 5 |

## Việc

1. Review OpenCode cho #317, #318; #298 thêm review Claude Sonnet (rủi ro cao). Sửa hết phát hiện trước khi merge.
2. Merge theo thứ tự #317 → #318 → #298 (cùng chạm `runner.py`/`settings`; rebase khi cần), mỗi PR theo dõi Deploy.
3. Sau #317: Server check `dispatcher` có dòng log Dispatcher; Hermes gọi `list_dispatcher_jobs` trả đúng job.

## Kiểm tra

Unittest `services/ops`; `check_repo.py`; `test-check-deploy-config.sh`; Deploy thành công; Server check `dispatcher`.
