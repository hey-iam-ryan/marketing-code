---
id: T033
title: "Dispatcher và hai nút duyệt (kịch bản, gói) nối vào hàng đợi đăng"
stream: S4
issue: 87
status: inbox
wait: [T031, T021]
---
## Mục tiêu và đầu ra
Dispatcher trong `services/ops/runner.py` đọc thẻ Ready trên `marketing-hq`, chạy máy trạng thái job (new → script_review → rendering → packaged → package_review → queued); duyệt kịch bản và duyệt gói qua cơ chế nút của T021; chỉ duyệt gói mới gọi `ops_queue.approve`.

## Tiêu chí nghiệm thu
- [ ] Test: khởi động lại ở mọi trạng thái không lặp bước đã xong
- [ ] Test: không có đường tới `queued` mà không qua 2 lần ✅ của người có quyền
- [ ] Test: ❌ → không dựng/không đăng, lý do ghi lên thẻ
- [ ] Token GitHub mới chỉ ghi tên key; không bí mật trong code/log

## Ghi chú
AI không có quyền đăng: chỉ Publisher (code) đăng, và chỉ sau khi Giám đốc duyệt.

Nguồn: `plans/261110-2204-end-to-end-content-video-pipeline/phase-04-dispatcher-approvals.md`.
