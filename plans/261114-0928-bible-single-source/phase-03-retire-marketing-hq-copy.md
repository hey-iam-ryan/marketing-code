---
phase: 3
title: "Bỏ bản Bible trong marketing-hq"
status: done
repo: marketing-hq
blockedBy: [phase-01, phase-02, "Hermes đã deploy skill mới và đọc được file trong marketing-code"]
---

# Phase 03: Bỏ bản sao trong `marketing-hq`

**Xong 2026-11-14:** marketing-hq#2 đã merge (`1732381`). Merge trước khi deploy lại Hermes theo quyết định của Giám đốc; xác nhận Hermes đọc Bible 1.0 vẫn chờ Hậu.

## Thay đổi (PR riêng trong `hey-iam-ryan/marketing-hq`)

- Xóa `channel-bible/vn.md` (khung trống 0.1, chưa từng được điền).
- Viết lại `channel-bible/README.md`: Bible duy nhất nằm ở
  `https://github.com/hey-iam-ryan/marketing-code/blob/main/templates/channel-bible.vn.md`;
  sửa qua PR ở `marketing-code`, Giám đốc duyệt; Hermes chỉ đọc.

## Điều kiện trước khi merge

1. PR phase 01–02 đã merge vào `marketing-code`.
2. Hậu deploy Hermes với skill mới.
3. Hậu (hoặc Giám đốc trên Telegram) hỏi Hermes "đọc phiên bản Channel Bible" và Hermes trả về `1.0` từ `marketing-code`.

## Rollback

Khôi phục `channel-bible/vn.md` từ lịch sử git của `marketing-hq` (file chỉ là khung trống, không mất dữ liệu).
