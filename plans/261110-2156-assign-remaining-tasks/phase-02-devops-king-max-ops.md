---
phase: 2
title: "devops-king-max: T019, T021 (đường găng)"
status: pending
owner: devops-king-max
---

# Phase 02 — Đường găng Ops (devops-king-max)

Khu vực: `services/ops/`, `infra/`, `.github/workflows/`. Bạn chỉ giữ hai task trên đường găng;
T022 đã chuyển sang vuongnguyen-se. Việc phụ: review PR T022 của vuong (anh ấy mới vào `services/ops`).

## T019 — Chạy dry-run 1 tuần (#27) · Tuần 1 · chờ PR #75 merge

- **Đầu ra:** một tuần chạy đường đăng trên YouTube, Telegram Channel, X intent; nhật ký từng ngày trong Issue #27.
- **Tiêu chí nghiệm thu:**
  - [ ] Một gói đi trọn từ lệnh đăng đến đã đăng, không trùng, trên cả 3 nền tảng
  - [ ] Khởi động lại service giữa chừng không gây đăng trùng (ghi cách tái hiện)
  - [ ] `/pause` dừng hàng đợi trong lúc dry-run
  - [ ] Không có đường đăng nào do AI kích hoạt
  - [ ] Hướng dẫn chạy thử; không có bí mật trong code hoặc log
- **Cổng quyết định giữa tuần:** nếu hàng đợi lỗi nặng, báo Ryan để dừng code S4 của cả nhóm.
- **Kết thúc:** `status: xong` + `roadmap.py render` trong PR, `Closes: #27`. Báo nhóm để merge các nhánh S4.

## T021 — Nút ✅ Duyệt trên Telegram gọi Ops (#29) · code tuần 1, merge sau T019

- **Hiện trạng đã kiểm:** `services/ops` chưa có phần nhận update/callback từ Telegram; chỉ có
  `telegram_channel.py` để đăng. Ops dùng bot riêng `mkt-ops` (`TELEGRAM_CHANNEL_BOT_TOKEN`,
  `docs/credentials.md`), tách khỏi bot Hermes.
- **Hướng làm:** dùng bot `mkt-ops` nhận callback (không dùng chung token Hermes để tránh
  tranh `getUpdates`). Bấm Duyệt chỉ **đưa gói vào hàng đợi `ops_queue.py`** và ghi hash lúc duyệt;
  không gọi thẳng publisher.
- **Tiêu chí nghiệm thu:**
  - [ ] Chỉ ID theo luật Ryan chốt ở phase 01 bấm được; ID đọc từ cấu hình, không hardcode
  - [ ] Người lạ bấm bị từ chối, có log (không log token)
  - [ ] Bấm hai lần chỉ đăng một lần (khóa chống trùng của T013)
  - [ ] Hash nội dung kiểm lại lúc duyệt và trước khi gửi (thiết kế mục 7)
  - [ ] Test đơn vị: chủ bấm → 1 job; bấm lại → vẫn 1; người lạ → 0; không có đường đăng bỏ qua duyệt
  - [ ] Thêm key mới (nếu có) vào `infra/secrets/ops.env.example` và `docs/credentials.md`, chỉ tên key
- **Phối hợp:** báo tranhau2005 khi merge (T024 chờ T021).

## Kiểm tra trước PR

`python3 -m unittest discover -s services/ops -p 'test_*.py'`, `python3 scripts/check_repo.py`,
`git diff --check`, `roadmap.py check`; sửa workflow thì actionlint; sửa compose thì kiểm Docker Compose
theo `.github/workflows/ci.yml`.
