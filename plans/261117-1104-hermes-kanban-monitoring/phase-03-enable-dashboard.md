---
phase: 03
title: "Bật dashboard và kiểm trên server"
status: pending
---

# Phase 03: Bật dashboard và kiểm trên server

## Việc

1. Giám đốc bật dashboard theo hạ tầng sẵn có: `HERMES_DASHBOARD=1`, thêm `dashboard` vào `COMPOSE_PROFILES`, đặt
   IP Tailscale được phép, tạo `secrets/dashboard.env` (quyền 600) theo `infra/settings.env.example`.
2. Bật `KANBAN_MIRROR_ENABLED=true` và profile `kanban`; deploy.
3. Mở tab Kanban, chọn board "Phòng Marketing": kiểm một video thử đi trọn cột Triage → Done với dòng thời gian.

## Kiểm tra

Server check `hermes-kanban` sau deploy; ảnh chụp board do Giám đốc gửi; `runs` rỗng cho mọi thẻ phản chiếu.
