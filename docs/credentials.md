# Quản lý credentials

> ⛔ File này **chỉ ghi TÊN** của key. Không bao giờ ghi giá trị.
> CI (`scripts/check_repo.py` + gitleaks) sẽ báo lỗi nếu có chuỗi giống token trong repo.

## Hai chế độ (chọn bằng `SECRETS_MODE` trong `settings.env`)

| | **`file`** (mặc định Phase 1–2) | **`bitwarden`** (tùy chọn, sau này) |
|---|---|---|
| Key nằm ở | `~/marketing-deploy/shared/secrets/<service>.env`, **ngoài repo**, quyền 600 | Bitwarden Secrets Manager |
| Khai báo | **Một lần**: `./scripts/init-secrets.sh hermes` (hỏi từng key, nhập ẩn) | Trên web Bitwarden |
| Đổi 1 key | `./scripts/init-secrets.sh hermes OPENROUTER_API_KEY`, rồi deploy | Sửa trên web, rồi khởi động lại |
| Mỗi lần deploy | `deploy.sh` **tự đọc**, kiểm tra đủ key, ép quyền 600, nạp đúng file cho đúng container | Hermes/Ops tự kéo khi khởi động |
| Hợp với | 1 máy, 1 người, cần nhanh | Nhiều máy / nhiều người / xoay key tập trung |

Chuyển chế độ: sửa **một dòng** `SECRETS_MODE=bitwarden` trong `settings.env`, rồi deploy.

## Nguyên tắc
1. **Mỗi service chỉ nhận đúng key của mình.** Hermes ← `hermes.env` (không có token đăng bài). Dashboard (khi bật) ← `dashboard.env`. Ops ← `ops.env`.
2. **Key không bao giờ nằm trong repo, chat hay Issue.** `.gitignore` chặn `*.env` (trừ file mẫu `*.env.example`).
3. `settings.env` chỉ chứa **cấu hình không bí mật**. `deploy.sh` từ chối chạy nếu thấy dạng `…TOKEN=`, `…_KEY=`, `…SECRET…=`.
4. **Đăng nhập của đội dev** (Claude Code, Codex, Kiro, `gh`) do từng CLI tự lưu trong keychain của máy dev.
5. Tài khoản quản trị (GitHub, Google, Meta, Oracle, Cloudflare) dùng **trình quản lý mật khẩu** + bật **2FA**.
6. Chế độ `file`: nên lưu thêm một bản key trong trình quản lý mật khẩu để không mất key khi hỏng máy.

## File key theo service (chế độ `file`)

| File trên máy | Mẫu trong repo | Từ phase | Key cần có |
|---|---|---|---|
| `shared/secrets/hermes.env` | `infra/secrets/hermes.env.example` | 1 | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_OWNER_ID`, `TELEGRAM_ALLOWED_USERS`, `OPENROUTER_API_KEY`, `GITHUB_TOKEN` (deploy kiểm tra) |
| `shared/secrets/dashboard.env` | `infra/secrets/dashboard.env.example` | 1 (tùy chọn, chỉ khi bật dashboard) | `HERMES_DASHBOARD_BASIC_AUTH_USERNAME`, `HERMES_DASHBOARD_BASIC_AUTH_PASSWORD` (hoặc `..._PASSWORD_HASH`), `HERMES_DASHBOARD_BASIC_AUTH_SECRET` (deploy kiểm tra khi bật) |
| `shared/secrets/ops.env` | `infra/secrets/ops.env.example` | 3 | `TELEGRAM_BOT_TOKEN`, `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `FB_PAGE_ID`, `FB_PAGE_TOKEN`, `OPS_DB_ENCRYPTION_KEY` (cần khi dùng tới; deploy chỉ kiểm tra file tồn tại và ép quyền 600, không đòi key); thêm `OPENROUTER_API_KEY` khi chạy `content` (T030); `YOUTUBE_ANALYST_ACCESS_TOKEN` hoặc `YOUTUBE_REFRESH_TOKEN` khi chạy Analyst (T023, chỉ đọc); `PLANNER_GITHUB_TOKEN` khi chạy Planner `--apply` (T020, chỉ quyền Issues: write trên repo nội dung) |

## Deploy qua SSH bằng mật khẩu

`deploy.yml` chạy trên runner của GitHub, gọi `scripts/deploy-ssh.sh`: SSH vào server bằng `sshpass`,
rsync mã nguồn vào `$DEPLOY_DIR/src` rồi chạy `scripts/deploy.sh` trên server.

| Tên | Loại | Ghi chú |
|---|---|---|
| `SSH_HOST`, `SSH_USER`, `SSH_PASSWORD` | Secret | Tài khoản SSH; user cần quyền chạy `docker` (nhóm `docker`) |
| `SSH_KNOWN_HOSTS` | Secret | Dán kết quả `ssh-keyscan -p <port> <host>` (đối chiếu fingerprint trên server). Bắt buộc, chống gửi mật khẩu cho server giả |
| `SSH_PORT` | Variable | Mặc định `22` |
| `DEPLOY_DIR` | Variable | Đường dẫn tuyệt đối trên server, mặc định `~/marketing-deploy` của `SSH_USER` |
| `DEPLOY_ENABLED` | Variable | `true` để bật CD |

Server cần sẵn: Docker Compose, `rsync`, và `$DEPLOY_DIR/shared/settings.env` (chép từ `infra/settings.env.example`, không chứa bí mật).

## Nạp `hermes.env` từ GitHub Secrets khi deploy (chế độ `file`)

`deploy-ssh.sh` gọi `scripts/write-hermes-env.sh` trên runner: đọc các GitHub Secret cùng tên với
`infra/secrets/hermes.env.example`, dựng file rồi đẩy lên `shared/secrets/hermes.env` trên server qua stdin
của SSH (quyền 600, không in giá trị).

| Key trong `hermes.env` | Tên GitHub Secret (Settings → Secrets and variables → Actions) |
|---|---|
| `TELEGRAM_BOT_TOKEN` | `TELEGRAM_BOT_TOKEN` |
| `TELEGRAM_OWNER_ID` | `TELEGRAM_OWNER_ID` |
| `TELEGRAM_ALLOWED_USERS` | `TELEGRAM_ALLOWED_USERS` |
| `OPENROUTER_API_KEY` | `OPENROUTER_API_KEY` |
| `GITHUB_TOKEN` | `HERMES_GITHUB_TOKEN` (GitHub cấm tên secret bắt đầu bằng `GITHUB_`) |

- Chưa nhập secret nào: giữ nguyên `hermes.env` đang có trên máy.
- Nhập thiếu một phần: deploy dừng, báo tên secret còn thiếu, không ghi đè file cũ.
- Thêm key mới vào file mẫu thì phải thêm secret tương ứng vào bước "Ghi key Hermes" của `deploy.yml`,
  nếu không deploy sẽ dừng vì thiếu biến.
- `dashboard.env` **không** được tạo từ GitHub Secrets: đây là credentials dashboard dùng chung,
  chỉ nhập một lần trên server bằng `./scripts/init-secrets.sh dashboard` (quyền 600, ngoài repo).
  Deploy chỉ kiểm tra file này khi `HERMES_DASHBOARD=1`.

## Chế độ `bitwarden`: cấu trúc Bitwarden Secrets Manager (vừa đúng gói Free)

| Project | Machine account (Read) | Ai dùng | Từ phase | Cách nạp |
|---|---|---|---|---|
| `mkt-hermes` | `mkt-hermes` | Hermes | 1 | Tích hợp sẵn của Hermes: khi khởi động tự chạy `bws secret list` rồi nạp vào biến môi trường của Hermes |
| `mkt-ops` | `mkt-ops` | Service Ops (đăng bài, việc định kỳ) | 3 | Entrypoint của Ops: `bws run -- <lệnh>` |
| `mkt-deploy` | `mkt-deploy` | `scripts/notify.sh` trên máy deploy (tùy chọn) | 1 | `bws run` chỉ trong lúc gửi thông báo |

Tên secret trong Bitwarden = **tên biến môi trường** (Hermes dùng đúng tên này).
Nếu bật dashboard ở chế độ `bitwarden`, thêm ba tên `HERMES_DASHBOARD_BASIC_AUTH_*` vào project
`mkt-hermes`; Hermes tự kéo khi khởi động, không cần `dashboard.env`.

## Bảng kê

Cột "Project" là project Bitwarden (chế độ `bitwarden`). Ở chế độ `file`: `mkt-hermes` → `hermes.env`, `mkt-ops` → `ops.env`, `mkt-deploy` → dùng chung `hermes.env`.

| Tên secret | Project | Dùng để | Phạm vi quyền tối thiểu | Hết hạn / xoay | Thu hồi ở đâu |
|---|---|---|---|---|---|
| `TELEGRAM_BOT_TOKEN` | `mkt-hermes` | Bot Hermes | — | Khi nghi lộ | BotFather → `/revoke` |
| `OPENROUTER_API_KEY` | `mkt-hermes`, `mkt-ops` | Model cho Hermes; chấm ứng viên chuyện của `content` (vai trò `cheap`, T030) và dây chuyền chữ (vai trò `writer-vn`, `reviewer`, T032) | Đặt **trần chi tiêu** trên key; chỉ dùng model `:free` | 90 ngày | openrouter.ai → Keys |
| `GITHUB_TOKEN` | `mkt-hermes` | Hermes tạo/sửa Issue, label | Fine-grained, chỉ `marketing-hq` + `marketing-code`, Issues R/W, Contents R | 90 ngày (GitHub bắt buộc có hạn) | GitHub → Settings → Developer settings |
| `HERMES_DASHBOARD_BASIC_AUTH_USERNAME` | `mkt-hermes` | Tên đăng nhập dashboard dùng chung cho nhóm quản trị viên | Không phải bí mật; nằm cùng file key để nhập một lần | Khi đổi người vận hành | `init-secrets.sh dashboard` |
| `HERMES_DASHBOARD_BASIC_AUTH_PASSWORD` | `mkt-hermes` | Mật khẩu dashboard (một tài khoản chung) | Chỉ dùng cho dashboard nội bộ trong tailnet | Khi nghi lộ hoặc đổi người | `init-secrets.sh dashboard`, lưu bản mới trong trình quản lý mật khẩu |
| `HERMES_DASHBOARD_BASIC_AUTH_SECRET` | `mkt-hermes` | Ký session cookie của dashboard | 32+ byte ngẫu nhiên, không dùng lại khóa service khác | Khi nghi lộ (mọi phiên đăng nhập bị đăng xuất) | `init-secrets.sh dashboard` |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_OWNER_ID` | `mkt-deploy` | Báo kết quả deploy | Bản sao của bot Hermes | Theo bot Hermes | Như trên |
| `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` | `mkt-ops` | OAuth YouTube | Scope `youtube.upload` (+ `youtube.readonly` và `yt-analytics.readonly` cho Analyst) | Khi nghi lộ | Google Cloud Console → Credentials |
| `YOUTUBE_ANALYST_ACCESS_TOKEN` | `mkt-ops` | Analyst đọc số liệu video/kênh/CTR (T023); chỉ đọc, không đăng | `youtube.readonly` + `yt-analytics.readonly`; không cấp quyền upload | Access token ngắn hạn, cấp lại từ OAuth; thu hồi quyền ở Google Cloud Console | Google Cloud Console → Credentials (thu hồi refresh token đã cấp) |
| `YOUTUBE_REFRESH_TOKEN` | `mkt-ops` | Analyst tự đổi access token mỗi lượt chạy (T023, tùy chọn) | Cùng scope như `YOUTUBE_ANALYST_ACCESS_TOKEN` (thêm `yt-analytics-monetary.readonly` nếu bật doanh thu) | Refresh token dài hạn; thu hồi khi nghi lộ | Google Cloud Console → Credentials / trang quyền tài khoản Google |
| `META_APP_ID`, `META_APP_SECRET` | `mkt-ops` | Facebook Page (+ IG/Threads sau Phase 4) | Quyền đăng Page tối thiểu | Khi nghi lộ | Meta for Developers |
| `FB_PAGE_ID`, `FB_PAGE_TOKEN` | `mkt-ops` | Đăng bài chữ lên Facebook Page (`facebook_page.py`, T015) | Page access token: `pages_manage_posts` (+ `pages_read_engagement` cho `find_by_key`) | Khi nghi lộ; token dài hạn nếu chạy thật | Meta for Developers → Graph API Explorer / Page token |
| `TELEGRAM_CHANNEL_BOT_TOKEN` | `mkt-ops` | Đăng Telegram Channel và gửi báo cáo định kỳ (T022) | Bot riêng, chỉ là admin channel + group báo cáo | Khi nghi lộ | BotFather |
| `OPS_DB_ENCRYPTION_KEY` | `mkt-ops` | Mã hóa **refresh token** OAuth trong database của Ops | — | Không xoay tùy tiện (cần mã hóa lại) | — |

T032 đọc thêm **tên** model `MODEL_WRITER_VN` và `MODEL_REVIEWER` (không phải bí mật) từ
`ops.env`; cả hai phải là model OpenRouter `:free` và khác hãng nhau. Tùy chọn
`TEXT_LLM_MAX_REQUESTS` đặt trần request mỗi vai trò. T010 đọc thêm **tên**
`MODEL_MOTION` (vai trò `motion`, model OpenRouter `:free` mạnh về code) từ cùng file.

**Token khởi động** (chỉ chế độ `bitwarden`, access token của machine account) không nằm trong bảng trên vì nó là "chìa khóa để mở Bitwarden":

| Token khởi động | Nằm ở đâu trên máy | Tạo / xoay |
|---|---|---|
| `mkt-hermes` | Volume `hermes-home` (`~/.hermes/.env` trong container) | `docker compose run --rm hermes hermes secrets bitwarden setup`; xoay: `hermes secrets bitwarden token` |
| `mkt-ops` | File bootstrap của Ops (Phase 3), chmod 600 | Bitwarden web → Machine accounts → Access tokens |
| `mkt-deploy` | `~/marketing-deploy/shared/deploy-bootstrap.env`, chmod 600 | Như trên |

`REPORT_TELEGRAM_CHAT_ID` và `REPORT_TELEGRAM_THREAD_ID` (chat/topic `#báo-cáo`) là
**cấu hình không bí mật**, nằm trong `settings.env`, không nằm trong file key; cả hai bắt buộc
khi bật báo cáo (thiếu một cái thì báo cáo tắt). Bot gửi báo cáo dùng chung
`TELEGRAM_CHANNEL_BOT_TOKEN` của Ops.

**Refresh token OAuth** (YouTube, Meta) của Publisher **không** nằm trong Bitwarden: chúng tự đổi mỗi lần làm mới, nên Ops lưu trong database của mình, mã hóa bằng `OPS_DB_ENCRYPTION_KEY`. Riêng Analyst (T023) đọc **tên** `YOUTUBE_REFRESH_TOKEN` từ `ops.env` cho token chỉ đọc của nó; token này không dùng để đăng bài.

## Quy trình
- **Thêm key mới:** thêm tên vào file mẫu `infra/secrets/<service>.env.example` và bảng kê (qua Pull Request), rồi `./scripts/init-secrets.sh <service> <TÊN_KEY>` (hoặc tạo trong Bitwarden), rồi deploy.
- **Xoay key:** tạo key mới ở nhà cung cấp → `init-secrets.sh <service> <TÊN_KEY>` (hoặc sửa trong Bitwarden) → deploy → thu hồi key cũ.
- **Nghi bị lộ:** thu hồi ngay ở nhà cung cấp → tạo mới → cập nhật như trên → deploy. Chế độ `bitwarden`, nếu lộ **token khởi động**: thu hồi trong Bitwarden → Machine accounts.
- **Hằng tháng:** xem cột "Hết hạn", xóa key không còn dùng.

## Lưu ý
- Tài liệu Hermes ghi tích hợp Bitwarden **phù hợp nhất cho nhiều máy / xoay key tập trung**, nên Phase 1–2 dùng chế độ `file`.
- Hermes cần kết nối tới Bitwarden khi khởi động. Nếu lỗi mạng, Hermes vẫn chạy với key có sẵn và in cảnh báo. `healthcheck.sh` sẽ phát hiện và deploy sẽ rollback.
- Giới hạn gói Free có thể thay đổi, cần kiểm tra lại trên trang Bitwarden lúc đăng ký.

## Dashboard Hermes (tùy chọn, mặc định tắt)

Dashboard dùng **một tài khoản basic auth chung** cho nhóm quản trị viên (allowlist 1–4
thiết bị), không phải tài khoản riêng từng người. Chỉ nhập trên server; không đưa vào repo,
Issue, chat hay GitHub Secrets.

- Tạo/đổi: `./scripts/init-secrets.sh dashboard` (nhập ẩn từng key, file 600 ngoài repo).
- Compose đọc `dashboard.env` với `format: raw`: giá trị được lấy **nguyên văn**. Không nội
  suy `$`/`${VAR}`, không cắt phần sau `#`, không bỏ nháy, không trim khoảng trắng. Vì vậy
  mật khẩu hoặc hash `scrypt$...` nhập đúng như giá trị thật, **không** cần nhân đôi `$` và
  **không** thêm nháy; khoảng trắng đầu/cuối dòng là một phần của giá trị. Không dùng tiền tố
  `export`, không đặt dấu cách quanh `=` (Compose từ chối key có khoảng trắng).
- `HERMES_DASHBOARD_BASIC_AUTH_PASSWORD` là mật khẩu đăng nhập. Có thể thay bằng
  `HERMES_DASHBOARD_BASIC_AUTH_PASSWORD_HASH` (scrypt của Hermes) nếu tự tạo hash an toàn;
  không bắt buộc và không cần cài thêm công cụ.
- `HERMES_DASHBOARD_BASIC_AUTH_SECRET` ký session cookie; dùng 32+ byte ngẫu nhiên
  (`openssl rand -base64 48`). Đổi secret sẽ đăng xuất mọi phiên.
- Chế độ `bitwarden`: thêm ba tên trên vào project `mkt-hermes`; không tạo `dashboard.env`.
- Sao lưu `settings.env` và `dashboard.env` trước khi bật/đổi IP. Rollback: tắt
  `HERMES_DASHBOARD=0`, bỏ `dashboard` khỏi `COMPOSE_PROFILES`, deploy lại.
- 1–4 IPv4 Tailscale (thêm dần, không bắt buộc đủ bốn) và cách kiểm allow/deny nằm ở mục 12.6
  của `docs/design-phong-marketing-ai.md`. Không ghi IP thật vào repo.

## Hermes Phase 1

`TELEGRAM_ALLOWED_USERS` là allowlist chính thức của Hermes: ID số của mọi thành viên
được ra lệnh, cách nhau bằng dấu phẩy (ví dụ `111,222,333,444`). Các thành viên ngang quyền,
đều là "Giám đốc" với Hermes. `TELEGRAM_OWNER_ID` là **một** ID trong danh sách đó, nhận
thông báo deploy; `deploy.sh` từ chối danh sách thiếu ID này, có `*` hoặc giá trị không phải số.
Không duyệt pairing cho tài khoản ngoài danh sách; pairing cũ trong volume cần được thu hồi.
Mọi thành viên dùng chung `GITHUB_TOKEN` và quota OpenRouter của Hermes.

Thêm hoặc bớt thành viên:
1. Mỗi người mở Telegram, nhắn bất kỳ tin nào cho `@userinfobot`; bot trả lời dòng `Id: <số>`.
   Người đó gửi số này cho người vận hành (ID không phải bí mật, nhưng đừng đăng công khai).
2. Mỗi người mở bot Hermes và bấm **Start** để bot được phép nhắn lại.
3. Người vận hành chạy `./scripts/init-secrets.sh hermes TELEGRAM_ALLOWED_USERS` trong terminal
   thật, nhập cả danh sách mới, rồi deploy lại. Bớt người: nhập danh sách không còn ID đó.
Cấu hình `infra/hermes/config.example.yaml` được mount chỉ đọc và chỉ bật toolset
Telegram cùng GitHub MCP giới hạn; `GITHUB_TOKEN` được tham chiếu qua biến môi trường.
Điền `HERMES_INFERENCE_MODEL` trong `settings.env` sau B3. Muốn Hermes dùng gói OpenCode Go thay
OpenRouter: đặt `HERMES_INFERENCE_PROVIDER=opencode-go`, model tên trần (vd `deepseek-v4.1-flash`),
thêm `OPENCODE_GO_API_KEY` bằng `./scripts/init-secrets.sh hermes OPENCODE_GO_API_KEY`, rồi deploy lại. Xác minh hoạt động thực tế
khi B6, bao gồm skill mount chỉ đọc và quyền GitHub; không coi cấu hình là kết quả POC.
Nguồn: [Telegram](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/website/docs/user-guide/messaging/index.md),
[MCP](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/website/docs/reference/mcp-config-reference.md).
