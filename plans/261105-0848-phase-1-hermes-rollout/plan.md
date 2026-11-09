---
title: "Hoàn tất Phase 1: Hermes chạy thật trên Telegram"
description: "Đưa Hermes từ cấu hình đã merge (PR #15) thành Trưởng phòng chạy 24/7 trên server của Hậu, nghiệm thu đủ tiêu chí Phase 1 và có kết quả 5 POC."
status: pending
priority: P1
effort: "4-6 ngày làm việc (2 người, có việc song song)"
issue: 2
branch: main
tags: [infra, docs, experimental]
blockedBy: []
blocks: []
created: 2026-11-05
---

# Hoàn tất Phase 1: Hermes chạy thật trên Telegram

## Tổng quan

Phần code của T006 đã xong (PR #15) và các quyết định Phase 1 đã được ghi vào tài liệu (PR #33).
Việc còn lại phần lớn là thao tác vận hành trên server và các POC. Plan này là **runbook thực thi**:
thứ tự, cổng kiểm tra, cách rollback và bằng chứng nghiệm thu.

**Nguồn sự thật không đổi:** `streams/`, `tasks/` và Issue vẫn là nơi theo dõi trạng thái việc
(AGENTS.md). Plan này không thay thế chúng; mỗi phase trỏ tới task/Issue tương ứng và cập nhật
`status:` trong `tasks/` qua PR.

## Quyết định đã chốt (không mở lại)

| # | Quyết định | Nguồn |
|---|---|---|
| Q14 | Hermes chạy trên server 24/7 do Hậu (`tranhau2005`) quản lý | Issue #1, tài liệu thiết kế v0.9 |
| Q12 | Chưa nạp OpenRouter, chỉ dùng model `:free` (50 request/ngày) | Issue #1 |
| Q1 | Trần chi 0 USD/ngày; hết free thì Hermes dừng tới hôm sau | Issue #1 |
| Q13 | Hậu là người vận hành kỹ thuật | Issue #1 |
| — | Model trả phí chỉ ghi tên, chưa cấu hình cho Hermes gọi | Issue #12 (B3) |

## Ràng buộc

- Không commit, in log hoặc dán key vào Issue/chat. Key chỉ nằm ở `~/marketing-deploy/shared/secrets/` (quyền 600).
- Hermes: tắt terminal/file tool, skill `truong-phong` mount chỉ đọc, không mount Docker socket, GitHub MCP chỉ các tool Issue/label.
- Mọi thay đổi repo đi qua nhánh `<type>/<mô-tả>` + PR, CI xanh; không push thẳng `main`.
- Không đăng nội dung lên bất kỳ nền tảng nào (POC #6 chỉ đăng video test ở chế độ unlisted rồi xóa).
- Không bật `DEPLOY_ENABLED` hay self-hosted runner nếu chưa xong phase 04 (B11 là tùy chọn).

## Ngoài phạm vi

- Service Ops, Video Factory, đăng bài tự động (Phase 2–4).
- Nạp tiền OpenRouter hoặc nâng trần chi (chỉ xem lại khi chạm ngưỡng ở Phụ lục A.4).
- Chuyển sang Bitwarden (`SECRETS_MODE=bitwarden`).
- Chọn chủ đề kênh (A7) và thu âm giọng (A8): Ryan làm song song ở #13, không chặn plan này.

## Các phase

| # | Phase | Người làm | Phụ thuộc | Task / Issue | Trạng thái |
|---|---|---|---|---|---|
| 01 | [Đồng bộ cấu hình còn lệch trước khi deploy](./phase-01-dong-bo-cau-hinh.md) | Coding agent (Claude) | — | #1, #12 | Pending |
| 02 | [Chuẩn bị server](./phase-02-chuan-bi-server.md) | Hậu | — | T006 (B1, B4) | Pending |
| 03 | [Chọn model cho Hermes](./phase-03-chon-model.md) | Hậu | — (cần key OpenRouter từ A4) | T006 (B3) | Pending |
| 04 | [Khai báo key và deploy có kiểm chứng](./phase-04-deploy-kiem-chung.md) | Hậu + Ryan | 01, 02, 03 | T006 (B5, B6), T003 | Pending |
| 05 | [Nghiệm thu chức năng, bảo mật và đo request](./phase-05-nghiem-thu.md) | Ryan + Hậu | 04 | T006 (B10), #13 (A11) | Pending |
| 06 | [Các POC còn lại](./phase-06-poc.md) | Hậu (+ Ryan cho A6b) | T004, T005: không; T001, T002: 04 | T001, T002, T004, T005 | Pending |
| 07 | [Đóng Phase 1 và bàn giao sang Phase 2](./phase-07-dong-phase-1.md) | Coding agent + Ryan duyệt | 05, 06 | S1 (#2) | Pending |

Đường găng: **01 + 02 + 03 → 04 → 05 → 07**. Phase 06 (T004, T005) bắt đầu được ngay hôm nay, song song.

## Tiêu chí hoàn thành (khớp mục "Xong khi" của Issue #2)

- [ ] Nhắn lệnh trên Telegram → Hermes trả lời, tạo Issue có label đúng quy ước, nhớ được sở thích.
- [ ] Tài khoản lạ nhắn → bị từ chối (có ảnh chụp hoặc log làm bằng chứng, không lộ ID).
- [ ] Hermes nhờ sửa skill `truong-phong` → thất bại (POC #5/Q15).
- [ ] Có kết quả ghi trong Issue của cả 5 POC (#3–#7).
- [ ] Đã chọn model chính (`:free`) và ghi tên model trả phí dự phòng (chưa bật) trong #2.
- [ ] Đã đo số request của lệnh "tạo thẻ test" và cập nhật Phụ lục A.5.
- [ ] Không phát sinh chi phí OpenRouter (dashboard 0 USD).
- [ ] `tasks/T001–T007` có `status:` đúng thực tế, `docs/roadmap.md` render lại, S1 chuyển `xong`.

## Rủi ro chính

| Rủi ro | Khả năng | Ảnh hưởng | Cách xử lý |
|---|---|---|---|
| Hermes không thay `${VAR}` trong `config.yaml` | Trung bình | Model rỗng, MCP không xác thực | Kiểm chứng ở phase 04 bước 6; nếu sai thì PR đổi sang biến môi trường Hermes hỗ trợ |
| GitHub remote MCP đòi gói Copilot | Trung bình | Hermes không tạo được Issue | Phương án B ở phase 04: chạy `github-mcp-server` cục bộ (stdio) trong image, PR riêng |
| 50 request/ngày hết trước giờ chiều | Cao | Hermes ngừng trả lời tới hôm sau | Chấp nhận theo Q1; đo ở phase 05; ngưỡng nạp ở Phụ lục A.4 |
| Model `:free` không ổn định / bị gỡ | Trung bình | Phải chọn lại model | Phase 03 chọn 1 model chính + 1 model `:free` dự phòng thứ hai |
| Lộ key khi ngồi cùng nhập (B5) | Thấp | Phải thu hồi key | Ryan tự gõ qua `init-secrets.sh` (nhập ẩn); không chia sẻ màn hình lúc nhập |
| Server thiếu tài nguyên | Thấp | Container bị kill | `mem_limit 2g`, `cpus 1.0` đã đặt; kiểm tra `docker stats` ở phase 05 |

## Rollback chung

- Deploy: `scripts/deploy.sh` tự rollback về release trước nếu healthcheck lỗi (symlink `current`).
- Dừng khẩn cấp: `cd ~/marketing-deploy/current/infra && docker compose stop hermes`.
- Lộ key: thu hồi ngay trên trang nhà cung cấp (BotFather `/revoke`, OpenRouter, GitHub), tạo key mới, chạy `./scripts/init-secrets.sh hermes <KEY>`.
