---
id: T041
title: "MCP Ops tạo và gửi kịch bản nháp"
stream: S4
issue: 172
status: xong
wait: []
---
## Mục tiêu và đầu ra
Hermes gọi MCP Ops để tạo kịch bản từ brief và gửi bản nháp cùng điểm Brand Guard vào topic duyệt.

## Tiêu chí nghiệm thu
- [x] Test tạo gói và gửi đúng chat/topic với model và Telegram giả.
- [x] Tin dài được chia theo dòng, tối đa 4096 đơn vị UTF-16 mỗi tin.
- [x] Từ chối mã và symlink không an toàn, job đồng thời, vượt trần ngày và thiếu đích hoặc token.
- [x] CLI dây chuyền chữ giữ đầu ra và mã thoát; kiểm tra tự động của repo đạt.
- [x] Tool chỉ đọc `get_bot_info` báo trạng thái bot trong chat duyệt, không gửi tin.
- [x] Docker Compose config đạt với cấu hình giả; kiểm tra này không cần Docker daemon.
- [x] ~~Chạy thật một lần trên server; cần master chạy thật sau khi Giám đốc cho phép.~~ → chuyển sang T036 theo quyết định của Giám đốc ngày 2026-11-15

Nguồn: `plans/261113-1156-ops-mcp-script-draft/plan.md`.
