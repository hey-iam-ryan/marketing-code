# Quản lý credentials

> ⛔ File này **chỉ ghi TÊN** của key. Không bao giờ ghi giá trị.
> CI (`scripts/check_repo.py` + gitleaks) sẽ báo lỗi nếu có chuỗi giống token trong repo.

## Nguyên tắc
1. **Một nơi duy nhất giữ bí mật: Bitwarden Secrets Manager** (gói Free: 2 người dùng, 3 project, 3 machine account).
   Sửa hoặc xoay key = sửa trên giao diện web Bitwarden, rồi khởi động lại service. **Không chép tay key vào máy chủ.**
2. **Mỗi service chỉ đọc đúng project của mình** (machine account riêng, quyền Read). Hermes không đọc được token đăng bài.
3. **Mỗi máy chỉ giữ một "token khởi động"** (access token của machine account). Token này được nhập **một lần** qua trình thiết lập trong terminal, không qua chat hay Issue.
4. **Cấu hình không bí mật** (image, giới hạn RAM…) nằm ở `settings.env` trên máy. `deploy.sh` từ chối chạy nếu file này có dạng `…TOKEN=`, `…KEY=`, `…SECRET=`.
5. **Đăng nhập của đội dev** (Claude Code, Codex, Kiro, `gh`) do từng CLI tự lưu trong keychain của máy dev, không nằm trong Bitwarden Secrets Manager.
6. Tài khoản quản trị (GitHub, Bitwarden, Oracle, Cloudflare, Google, Meta) dùng **Bitwarden Password Manager** + bật **2FA**.

## Cấu trúc Bitwarden Secrets Manager (vừa đúng gói Free)

| Project | Machine account (Read) | Ai dùng | Từ phase | Cách nạp |
|---|---|---|---|---|
| `mkt-hermes` | `mkt-hermes` | Hermes | 1 | Tích hợp sẵn của Hermes: khi khởi động tự chạy `bws secret list` rồi nạp vào biến môi trường của Hermes |
| `mkt-ops` | `mkt-ops` | Service Ops (đăng bài, việc định kỳ) | 3 | Entrypoint của Ops: `bws run -- <lệnh>` |
| `mkt-deploy` | `mkt-deploy` | `scripts/notify.sh` trên máy deploy (tùy chọn) | 1 | `bws run` chỉ trong lúc gửi thông báo |

Tên secret trong Bitwarden = **tên biến môi trường** (Hermes dùng đúng tên này).

## Bảng kê

| Tên secret | Project | Dùng để | Phạm vi quyền tối thiểu | Hết hạn / xoay | Thu hồi ở đâu |
|---|---|---|---|---|---|
| `TELEGRAM_BOT_TOKEN` | `mkt-hermes` | Bot Hermes | — | Khi nghi lộ | BotFather → `/revoke` |
| `OPENROUTER_API_KEY` | `mkt-hermes` | Model cho Hermes | Đặt **trần chi tiêu** trên key | 90 ngày | openrouter.ai → Keys |
| `GITHUB_TOKEN` | `mkt-hermes` | Hermes tạo/sửa Issue, label | Fine-grained, chỉ `marketing-hq` + `marketing-code`, Issues R/W, Contents R | 90 ngày (GitHub bắt buộc có hạn) | GitHub → Settings → Developer settings |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_OWNER_ID` | `mkt-deploy` | Báo kết quả deploy | Bản sao của bot Hermes | Theo bot Hermes | Như trên |
| `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` | `mkt-ops` | OAuth YouTube | Scope `youtube.upload` (+ `youtube.readonly` cho Analyst) | Khi nghi lộ | Google Cloud Console → Credentials |
| `META_APP_ID`, `META_APP_SECRET` | `mkt-ops` | Facebook Page (+ IG/Threads sau Phase 4) | Quyền đăng Page tối thiểu | Khi nghi lộ | Meta for Developers |
| `TELEGRAM_CHANNEL_BOT_TOKEN` | `mkt-ops` | Đăng Telegram Channel | Bot riêng, chỉ là admin channel | Khi nghi lộ | BotFather |
| `OPS_DB_ENCRYPTION_KEY` | `mkt-ops` | Mã hóa **refresh token** OAuth trong database của Ops | — | Không xoay tùy tiện (cần mã hóa lại) | — |

**Token khởi động** (access token của machine account) không nằm trong bảng trên vì nó là "chìa khóa để mở Bitwarden":
| Token khởi động | Nằm ở đâu trên máy | Tạo / xoay |
|---|---|---|
| `mkt-hermes` | Volume `hermes-home` (`~/.hermes/.env` trong container) | `docker compose run --rm hermes hermes secrets bitwarden setup`; xoay: `hermes secrets bitwarden token` |
| `mkt-ops` | File bootstrap của Ops (Phase 3), chmod 600 | Bitwarden web → Machine accounts → Access tokens |
| `mkt-deploy` | `~/marketing-deploy/shared/deploy-bootstrap.env`, chmod 600 | Như trên |

**Refresh token OAuth** (YouTube, Meta) **không** nằm trong Bitwarden: chúng tự đổi mỗi lần làm mới, nên Ops lưu trong database của mình, mã hóa bằng `OPS_DB_ENCRYPTION_KEY`.

## Quy trình
- **Thêm key mới:** tạo trong Bitwarden (đúng project), ghi tên vào bảng kê qua Pull Request, khởi động lại service.
- **Xoay key:** tạo key mới ở nhà cung cấp, sửa giá trị trong Bitwarden, khởi động lại service, thu hồi key cũ.
- **Nghi bị lộ:** thu hồi ngay ở nhà cung cấp → tạo mới → sửa trong Bitwarden → khởi động lại. Nếu lộ **token khởi động**: thu hồi trong Bitwarden → Machine accounts.
- **Hằng tháng:** xem cột "Hết hạn", xóa key không còn dùng.

## Lưu ý
- Tài liệu Hermes ghi tích hợp Bitwarden **phù hợp nhất cho nhiều máy / xoay key tập trung**. Ta vẫn chọn vì yêu cầu "không chép tay", và vì từ Phase 3 sẽ có thêm Ops (và có thể máy khác).
- Hermes cần kết nối tới Bitwarden khi khởi động. Nếu lỗi mạng, Hermes vẫn chạy với key có sẵn và in cảnh báo. `healthcheck.sh` sẽ phát hiện và deploy sẽ rollback.
- Giới hạn gói Free có thể thay đổi, cần kiểm tra lại trên trang Bitwarden lúc đăng ký.
