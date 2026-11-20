---
id: T067
title: "[Ryan] Theo dõi nhân viên AI trên trang Kanban của Hermes"
stream: S4
issue: 327
status: dang-lam
wait: []
---
## Mục tiêu và đầu ra
Plan `plans/261117-1104-hermes-kanban-monitoring/`: mỗi video của dây chuyền Ops hiện trên board "Phòng Marketing"
trong dashboard Hermes, kèm dòng thời gian từng bước và báo cáo nút thắt hằng tuần.

## Tiêu chí nghiệm thu
- [x] Kiểm Kanban trên image v0.22.5 bằng Server check `hermes-kanban`
- [x] Ops ghi dòng thời gian job (bước, giây, lần thử, lỗi, điểm Brand Guard, chờ duyệt) vào volume `ops-status`
- [x] Service `kanban-mirror` phản chiếu lên board qua CLI chính thức, không bao giờ đặt `ready`, idempotent
- [ ] Dashboard bật qua Tailscale, board hiển thị một video đi trọn luồng
- [x] Báo cáo tuần có mục "Nút thắt" (trung vị, p90, lần thử, lỗi hay gặp, chờ duyệt)

## Ghi chú
Chờ PR #317 (T065) merge. Không ghi thẳng `kanban.db`, không gọi LLM, không mount Docker socket.
