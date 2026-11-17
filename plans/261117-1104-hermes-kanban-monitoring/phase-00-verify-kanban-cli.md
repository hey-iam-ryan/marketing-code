---
phase: 00
title: "Kiểm Kanban trên đúng image v0.22.5"
status: pending
---

# Phase 00: Kiểm Kanban trên đúng image v0.22.5

Tài liệu Hermes mô tả bản mới nhất; một số lệnh (`boards`, `request-review`, `--json`) có thể mới hơn v0.22.5.

## Việc

1. Thêm kiểm tra chỉ đọc `hermes-kanban` vào Server check (`scripts/server-check-ssh.sh`): trong container
   `hermes`, chạy `hermes --version`, `hermes kanban --help` và `--help` của `boards`, `create`, `edit`, `comment`,
   `block`, `unblock`, `complete`, `request-review`, `list`, `show`; in cấu hình `kanban.*` hiệu lực (không in bí mật).
2. Ghi kết quả vào phase 02: lệnh nào có, cờ `--json`, `--idempotency-key`, `--author`, cách đưa task sang
   `running`/`review` không qua bộ điều phối, và bộ điều phối có quét mọi board hay chỉ board hiện tại.
3. Nếu v0.22.5 thiếu Kanban hoặc thiếu lệnh cần thiết: dừng, báo Giám đốc, đề xuất nâng image (PR riêng).

## Kiểm tra

`bash -n`, `shellcheck`; chạy Server check `hermes-kanban` trên server, báo cáo vào Issue của plan.
