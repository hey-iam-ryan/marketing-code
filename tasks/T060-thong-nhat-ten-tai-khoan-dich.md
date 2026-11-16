---
id: T060
title: "[Vuong] Thống nhất tên tài khoản đích và kiểm khớp khi deploy"
stream: S3
issue: 291
status: xong
wait: []
---
## Mục tiêu và đầu ra
Brief dùng `telegram-channel`, mặc định Ops từng dùng `telegram-main`, khiến mọi lần duyệt gói bị từ chối (đã vá bằng Variable ngày 16/11). Thống nhất một tên trong code, cấu hình mẫu và tài liệu.

## Tiêu chí nghiệm thu
- [x] Mặc định `TELEGRAM_CHANNEL_TARGET`, `infra/settings.env.example` và brief cùng dùng `telegram-channel`
- [x] `scripts/check-deploy-config.sh` báo lỗi khi một đích trong brief mặc định không có trong `APPROVAL_TARGET_QUEUES`
- [x] Test cho cả hai; không đụng `approvals.py`

## Ghi chú
Chia việc theo `plans/261116-1101-living-marketing-department/team-split.md`.
