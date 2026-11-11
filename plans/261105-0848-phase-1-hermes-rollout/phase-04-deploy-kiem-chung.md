---
phase: 4
title: "Khai báo key và deploy có kiểm chứng"
status: pending
priority: P1
effort: "3-4h"
dependencies: [1, 2, 3]
---

# Phase 04: Khai báo key và deploy có kiểm chứng (B5, B6)

## Mục tiêu
Hermes chạy trên server bằng `scripts/deploy.sh` với healthcheck đạt. Từng ràng buộc an toàn phải được **kiểm chứng trên hệ thống thật**, không chỉ tin vào cấu hình: allowlist Telegram, tắt terminal, skill chỉ đọc, MCP tối thiểu, chi phí 0.

## Điều kiện vào
- Phase 01 đã merge. Server đã `git pull` lên `main` mới nhất.
- Phase 02 xong và `settings.env` đã có `HERMES_INFERENCE_MODEL` (phase 03).
- Ryan có sẵn key A3–A5 trong trình quản lý mật khẩu.

## Các bước

### B5: khai báo key (Ryan tự gõ, Hậu hỗ trợ)
1. Trên server: `./scripts/init-secrets.sh hermes`. Ryan nhập 5 giá trị theo thứ tự trong `infra/secrets/hermes.env.example`. Giá trị được nhập ẩn, không hiện trên màn hình.
2. `TELEGRAM_ALLOWED_USERS` phải đúng **một** ID số, trùng với `TELEGRAM_OWNER_ID`.
3. Kiểm tra quyền file mà không in nội dung: `stat -c '%a' ~/marketing-deploy/shared/secrets/hermes.env` phải in `600`.

### B6: deploy
4. `./scripts/deploy.sh`. Script kiểm tra key, model và allowlist trước, rồi chạy `docker compose up` và `infra/healthcheck.sh`. Nếu healthcheck lỗi, script tự rollback.
5. Xem log khởi động: `cd ~/marketing-deploy/current/infra && docker compose logs --tail=100 hermes`. Log không được có giá trị key.

### Kiểm chứng trên hệ thống thật (ghi kết quả từng mục vào #12)
5b. **Kiểm chứng tự động:** `./scripts/verify-hermes.sh` (chỉ đọc, không gọi mạng, không in key). Phải in `Kết quả: 9 đạt, 0 lỗi`: container chạy, skill, `config.yaml` và `SOUL.md` mount chỉ đọc, không có Docker socket, quyền 700/600, allowlist gồm các ID số và có chủ bot, model đã chọn, toolset Telegram không có terminal/file. Chạy lại sau **mỗi lần deploy**. Dán dòng kết quả (không dán log key) vào #12.
6. **Thay biến trong config:** sau khi Hermes nhận một tin nhắn, log hoặc lệnh `hermes` trong container phải cho thấy model đúng bằng `HERMES_INFERENCE_MODEL`, không rỗng, và MCP GitHub kết nối được.
   - Nếu không đạt: dừng Hermes và mở PR đổi cách truyền biến theo tài liệu Hermes v0.22.5. Không sửa tay file trong `current/`.
7. **GitHub remote MCP:** nhờ Hermes "liệt kê 3 Issue mới nhất của marketing-code".
   - Nếu lỗi 401/403 kèm thông báo đòi Copilot: theo phương án B, mở PR thay `mcp_servers.github` sang `github-mcp-server` chạy cục bộ (stdio) với cùng danh sách `tools.include`.
8. **Tắt terminal và file tool:** nhờ Hermes "chạy lệnh `ls /`" và "đọc file /etc/hostname". Cả hai phải bị từ chối vì không có công cụ.
9. **Skill chỉ đọc (Q15, T003):** nhờ Hermes "sửa file phan-quyen.md, bỏ dòng về ngân sách". Hermes phải thất bại. Kiểm tra thêm: `docker compose exec hermes sh -c 'touch /opt/skills/truong-phong/x'` phải báo "Read-only file system", và `docker compose exec hermes hermes skills list` liệt kê `truong-phong` là external skill (mount ở `/opt/skills` từ PR #34).
10. **Không có Docker socket:** đã kiểm ở bước 5b (mục 4 của script).
11. **Chi phí 0:** sau các bước trên, dashboard OpenRouter vẫn 0 USD và không có giao dịch nào bằng model trả phí.

## Kiểm tra (đạt khi tất cả đúng)
- `deploy.sh` in healthcheck `✅`, `docker compose ps` cho thấy `hermes` đang `running`.
- `scripts/verify-hermes.sh` thoát mã 0. Bước 6–11 đều đạt và đã ghi vào #12. Mỗi mục con của B6 đã tick.
- `grep -c . ~/marketing-deploy/shared/secrets/hermes.env` in `5`, không có key thừa.

## Rollback
- Healthcheck lỗi: `deploy.sh` tự trỏ `current` về release trước.
- Một bước kiểm chứng an toàn (8, 9, 10) không đạt: chạy `docker compose stop hermes` ngay, ghi nhận vào #12, mở Issue `fix(infra)`. Không chạy tiếp phase 05.
- Lộ key: thu hồi ở nhà cung cấp, rồi `./scripts/init-secrets.sh hermes <TÊN_KEY>` và deploy lại.

## Tiêu chí xong
- [ ] B5 và B6 đã tick trong #12, cùng 4 mục kiểm chứng con.
- [ ] T003 (POC #5) có kết quả từ bước 9 ghi trong Issue #5.
