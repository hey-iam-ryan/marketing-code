---
phase: 02
title: "Service phản chiếu lên board Hermes"
status: done
---

# Phase 02: Service phản chiếu lên board Hermes

## Kết quả phase 00 (tóm tắt)

Hermes v0.22.5 có đủ lệnh cần dùng: `boards {list,create}`, `create --triage|--initial-status
{blocked,running} --idempotency-key`, `assign`, `edit --title/--body`, `comment --author
--max-len`, `request-review --force`, `block --kind`, `complete`, `archive`. Không có lệnh đặt
trạng thái tuỳ ý; `unblock` đưa thẻ về `ready` nên không dùng. Chi tiết ở phase 00.

## Thiết kế

- Service mới `kanban-mirror` trong `infra/docker-compose.yml`, dùng **cùng image Hermes** (`HERMES_IMAGE`), lệnh là
  một script Python trong repo chạy vòng lặp (mặc định 30 giây). Mount `hermes-home` (đọc/ghi, để CLI ghi
  `kanban.db`) và `ops-status` (chỉ đọc). Không token, không mạng ra ngoài, không Docker socket.
- Chỉ gọi CLI chính thức `hermes kanban --board phong-marketing …` (theo kết quả phase 00), không ghi thẳng SQLite.
- Một task mỗi `content_id`, khóa idempotency `ops:<content_id>`; lưu ánh xạ `content_id → task id` và id sự kiện
  cuối đã phản chiếu trong một tệp trạng thái nhỏ của mirror.
- Ánh xạ trạng thái theo bảng ở `plan.md`; **không bao giờ đặt `ready`**. Thêm chốt chặn thứ hai: assignee là tên
  nhân viên không phải profile Hermes và cấu hình `kanban.dispatch_profiles` của gateway chỉ gồm profile thật.
- Mỗi sự kiện Dispatcher thành một bình luận (`--author` là nhân viên phụ trách); thân thẻ là bảng chi tiết, cập
  nhật khi đổi.
- Bật/tắt bằng `KANBAN_MIRROR_ENABLED` (mặc định tắt), thêm vào `settings.env.*`, `check-deploy-config.sh` (tùy
  chọn), compose profile `kanban`.

## Việc (TDD)

Script với CLI giả (ghi lại lệnh đã gọi): vòng đời đủ cột, idempotent khi khởi động lại, không gọi trạng thái
`ready`, lỗi CLI không làm chết vòng lặp, làm sạch nội dung.

## Kiểm tra

Unittest script; `docker compose config`; actionlint nếu sửa workflow; sau deploy: `hermes kanban --board
phong-marketing list --json` có đủ thẻ, `runs` của mọi thẻ rỗng.
