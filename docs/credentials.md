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
4. **Đăng nhập của đội dev** (Claude Code, Codex, `gh`) do từng CLI tự lưu trong keychain của máy dev.
5. Tài khoản quản trị (GitHub, Google, Meta, Oracle, Cloudflare) dùng **trình quản lý mật khẩu** + bật **2FA**.
6. Chế độ `file`: nên lưu thêm một bản key trong trình quản lý mật khẩu để không mất key khi hỏng máy.

## File key theo service (chế độ `file`)

| File trên máy | Mẫu trong repo | Từ phase | Key cần có |
|---|---|---|---|
| `shared/secrets/hermes.env` | `infra/secrets/hermes.env.example` | 1 | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_OWNER_ID`, `TELEGRAM_ALLOWED_USERS`, `OPENROUTER_API_KEY`, `GITHUB_TOKEN` (deploy kiểm tra) |
| `shared/secrets/dashboard.env` | `infra/secrets/dashboard.env.example` | 1 (tùy chọn, chỉ khi bật dashboard) | `HERMES_DASHBOARD_BASIC_AUTH_USERNAME`, `HERMES_DASHBOARD_BASIC_AUTH_PASSWORD` (hoặc `..._PASSWORD_HASH`), `HERMES_DASHBOARD_BASIC_AUTH_SECRET` (deploy kiểm tra khi bật) |
| `shared/secrets/ops.env` | `infra/secrets/ops.env.example` | 3 | `TELEGRAM_OWNER_ID`, `TELEGRAM_CHANNEL_BOT_TOKEN`, `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `FB_PAGE_ID`, `FB_PAGE_TOKEN`, `META_APP_ID`, `META_APP_SECRET`, `OPS_DB_ENCRYPTION_KEY` (cần khi dùng tới; deploy chỉ kiểm tra file tồn tại và ép quyền 600, không đòi key); thêm `OPENROUTER_API_KEY` cùng tên model `MODEL_CHEAP`/`MODEL_WRITER_VN`/`MODEL_REVIEWER`/`MODEL_MOTION` khi chạy `content` (T030/T032/T010); `STORY_LLM_PROVIDER`/`STORY_MODEL` (tùy chọn) chọn provider và model riêng cho chấm chuyện; `YOUTUBE_ANALYST_ACCESS_TOKEN` hoặc `YOUTUBE_REFRESH_TOKEN` khi chạy Analyst (T023, chỉ đọc); `PLANNER_GITHUB_TOKEN` khi chạy Planner `--apply` (T020) và Dispatcher đọc/ghi thẻ nội dung (T033) — fine-grained, chỉ repo `marketing-code`, Issues: Read and write, không Contents; `OPENCODE_API_KEY` khi chọn `TEXT_LLM_PROVIDER=opencode-go`, `MOTION_LLM_PROVIDER=opencode-go`, `FRAME_REVIEW_LLM_PROVIDER=opencode-go` (với `FRAME_REVIEW_ENABLED`, `FRAME_REVIEW_BUDGET_SECONDS`, `FRAME_REVIEW_MAX_REQUESTS`, `MODEL_FRAME_REVIEW`) hoặc `RENDER_DIRECTOR_LLM_PROVIDER=opencode-go` (với `RENDER_DIRECTOR_ENABLED`, `RENDER_DIRECTOR_BUDGET_SECONDS`, `RENDER_DIRECTOR_MAX_SCENES`, `MODEL_RENDER_DIRECTOR`); `TELEGRAM_CHANNEL_BOT_TOKEN` cũng được `ops-mcp` dùng để gửi kịch bản nháp vào topic duyệt |
| `shared/secrets/ops-mcp.env` | không có (sinh tự động) | 3 | `deploy.sh` (chế độ file) tạo lại mỗi lần deploy, quyền 600, chỉ chép từ `ops.env` các key `ops-mcp` cần: `TELEGRAM_CHANNEL_BOT_TOKEN`, `OPENROUTER_API_KEY`, `OPENCODE_API_KEY`, `MODEL_WRITER_VN`, `MODEL_REVIEWER`, `MODEL_CHEAP`, `TEXT_LLM_PROVIDER`, `TEXT_LLM_MAX_REQUESTS`, `STORY_LLM_PROVIDER`, `STORY_MODEL`, `STORY_LLM_MAX_REQUESTS`, `STORY_LLM_MAX_TOKENS` (ba biến `STORY_LLM_*` tùy chọn cho tool tìm chuyện). Không sửa tay; sửa `ops.env` rồi deploy |

Các key của `ops.env` và các key cấu hình Ops trong `settings.env` có thể do CI nạp/merge khi deploy
(xem mục «CI nạp `ops.env` và `settings.env` khi deploy» bên dưới); phần còn lại vẫn tạo tay như bảng trên.

## Deploy trên runner self-hosted (không SSH)

`deploy.yml` chạy trên **runner self-hosted ngay trên server production** (xem
`docs/self-hosted-runner.md`), nên deploy chạy tại chỗ chứ không SSH vào chính nó:
`scripts/deploy-ssh.sh` nhận `DEPLOY_TRANSPORT=local`, rsync mã nguồn vào `$DEPLOY_DIR/src`, ghi/merge
env tại chỗ rồi chạy `scripts/deploy.sh` (release theo SHA, healthcheck, tự rollback). Không cần
`sshpass`, không cần `sudo`, không cần Tailscale.

| Tên | Loại | Ghi chú |
|---|---|---|
| `DEPLOY_ENABLED` | Variable | `true` để bật CD |
| `DEPLOY_DIR` | Variable | Đường dẫn tuyệt đối, phải nằm **dưới** `$HOME` của user chạy runner (`haukun`), không chứa `..`; mặc định `~/marketing-deploy` |
| `SSH_HOST`, `SSH_USER`, `SSH_PASSWORD`, `SSH_KNOWN_HOSTS`, `SSH_PORT` | Secret/Variable | **Không còn cần cho CI.** Chỉ dùng khi chạy tay `scripts/deploy-ssh.sh` từ máy dev với `DEPLOY_TRANSPORT=ssh` (mặc định); khi đó máy chạy cần `sshpass` |
| `DOCKERHUB_USERNAME`, `DOCKERHUB_TOKEN` | Secret | Tùy chọn. Đăng nhập Docker Hub trước khi kéo image; token chỉ đọc, chỉ vào stdin của `docker login --password-stdin`, không vào argv/log. Thiếu thì bỏ qua |
| `REGISTRY_MIRROR` | Variable | Tùy chọn. Host mirror Docker Hub, ví dụ `mirror.gcr.io` (không kèm `https://`); chỉ dùng khi kéo trực tiếp hỏng |
| `TS_OAUTH_CLIENT_ID`, `TS_OAUTH_SECRET` | Secret | **Không còn dùng**, có thể xóa (CI không vào tailnet nữa) |

Server cần sẵn: Docker Compose, `rsync`, và `$DEPLOY_DIR/shared/settings.env` (chép từ `infra/settings.env.example`, không chứa bí mật).

### Registry chậm hoặc bị chặn

Deploy chỉ kéo image còn thiếu, thử lại 3 lượt (chờ 10 s, 30 s), rồi mới dừng; kéo hỏng nhưng image
đúng tag đã có trên máy thì tiếp tục kèm cảnh báo. Bật fallback mirror bằng
Variable `REGISTRY_MIRROR=mirror.gcr.io`: deploy kéo `<mirror>/<namespace>/<repo>:<tag>` rồi tag về
tên gốc, kể cả image nền trong `FROM` của Dockerfile. Chỉ những `FROM` đã ghim tag cụ thể mới được kéo
trước; `FROM` thiếu tag, dùng `:latest`, dùng `ARG`, hoặc Dockerfile không đọc được thì deploy dừng với
lỗi rõ thay vì đóng băng image cũ trong local store. Nếu Docker Hub cần tài khoản, đặt Secrets
`DOCKERHUB_USERNAME` và `DOCKERHUB_TOKEN` (token chỉ đọc); token chỉ đi qua stdin của
`docker login --password-stdin`, không vào argv hay log, và Docker dùng `DOCKER_CONFIG` tạm (0700) bị xoá
khi kéo xong nên token không nằm lại trên host. Cả hai đều tùy chọn, thiếu thì deploy vẫn chạy.

### Tailscale

CI **không** còn vào tailnet: runner nằm trên chính server nên không có đường SSH nào cần bắc qua
Tailscale, và job không chạy lệnh `tailscale` (server dùng daemon Tailscale của nó cho dashboard,
mục 12.6 thiết kế). Nếu chạy tay `deploy-ssh.sh` từ ngoài tailnet, vẫn có thể đặt `SSH_HOST` là IP
Tailscale của server (`tailscale ip -4` trên server) và `SSH_KNOWN_HOSTS` lấy bằng
`ssh-keyscan -p <SSH_PORT> <ip-tailscale>` từ một máy trong tailnet, đối chiếu fingerprint với
`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` chạy **trên server**.

## Nạp `hermes.env` từ GitHub Secrets khi deploy (chế độ `file`)

`deploy-ssh.sh` gọi `scripts/write-hermes-env.sh` trên runner: đọc các GitHub Secret cùng tên với
`infra/secrets/hermes.env.example`, dựng file rồi ghi vào `shared/secrets/hermes.env` qua stdin (SSH khi
chạy tay, hoặc tiến trình bash tại chỗ trên runner self-hosted) — quyền 600, không in giá trị.

| Key trong `hermes.env` | Tên GitHub Secret (Settings → Secrets and variables → Actions) |
|---|---|
| `TELEGRAM_BOT_TOKEN` | `TELEGRAM_BOT_TOKEN` |
| `TELEGRAM_OWNER_ID` | `TELEGRAM_OWNER_ID` |
| `TELEGRAM_ALLOWED_USERS` | `TELEGRAM_ALLOWED_USERS` |
| `OPENROUTER_API_KEY` | `OPENROUTER_API_KEY` |
| `GITHUB_TOKEN` | `HERMES_GITHUB_TOKEN` (GitHub cấm tên secret bắt đầu bằng `GITHUB_`) |

- Chưa nhập secret nào: giữ nguyên `hermes.env` đang có trên máy.
- Nhập thiếu một phần: deploy dừng, báo tên secret còn thiếu, không ghi đè file cũ.
- Thêm key mới vào file mẫu thì phải thêm secret tương ứng vào bước "Deploy trên server" của `deploy.yml`,
  nếu không deploy sẽ dừng vì thiếu biến.
- `dashboard.env` **không** được tạo từ GitHub Secrets: đây là credentials dashboard dùng chung,
  chỉ nhập một lần trên server bằng `./scripts/init-secrets.sh dashboard` (quyền 600, ngoài repo).
  Deploy chỉ kiểm tra file này khi `HERMES_DASHBOARD=1`.

## CI nạp `ops.env` và `settings.env` khi deploy (merge, không ghi đè)

`deploy-ssh.sh` gọi thêm hai script trên runner, ngay sau bước `hermes.env` và **trước** rsync/`deploy.sh`:

| Script | File trên server | Nguồn giá trị | Cách ghi |
|---|---|---|---|
| `scripts/write-ops-env.sh` | `shared/secrets/ops.env` | GitHub Secrets/Variables cùng tên với key trong `infra/secrets/ops.env.example` | Chỉ đẩy các key **đã đặt**; server merge vào file đang có |
| `scripts/write-settings-env.sh` | `shared/settings.env` | GitHub Variables của các key trong `infra/settings.env.managed` | Chỉ đẩy các key **đã đặt**; server merge + backup trước khi sửa |

**Thiết kế:** file thật nằm trên server, runner không có. Runner dựng một *patch* chỉ gồm các dòng
`KEY=VALUE` do CI quản lý (thư mục tạm trên runner, quyền 600), đẩy patch qua **stdin** (SSH khi chạy
tay, hoặc bash tại chỗ trên runner); `scripts/merge-env-patch.sh` (cài vào `shared/merge-env-patch.sh`
trong cùng lần deploy) merge
**tại chỗ**. Nhờ vậy:

- giá trị không bao giờ nằm trên dòng lệnh (argv) hay trong log; log chỉ in **tên key** và số đếm;
- CI **không bao giờ ghi đè cả file**: chú thích, key người vận hành tự thêm và mọi key không nằm trong
  patch được giữ nguyên; **key không đặt không bao giờ bị xóa**;
- key CI quản lý được thay tại chỗ (hoặc thêm ở cuối); key trùng trong file gộp còn một dòng;
- ghi qua file tạm cùng thư mục rồi `mv` nguyên tử, quyền 600; `shared/secrets` quyền 700;
- không có key nào được đặt: không tạo patch, file trên server **không bị đụng tới**;
- giá trị nhiều dòng bị từ chối (env file chỉ nhận một dòng).

### `ops.env` — GitHub Secret/Variable cần tạo

Bí mật (Settings → Secrets and variables → Actions → **Secrets**), cùng tên key trong `ops.env`:

| Key trong `ops.env` | Tên GitHub Secret |
|---|---|
| `TELEGRAM_OWNER_ID` | `TELEGRAM_OWNER_ID` — **dùng chung** với `hermes.env`; `deploy.sh` từ chối nếu hai file lệch nhau. Phải là **chữ số** |
| `TELEGRAM_CHANNEL_BOT_TOKEN` | `TELEGRAM_CHANNEL_BOT_TOKEN` |
| `OPENROUTER_API_KEY` | `OPENROUTER_API_KEY` — cùng secret với `hermes.env` |
| `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN` | cùng tên |
| `YOUTUBE_ANALYST_ACCESS_TOKEN` | cùng tên |
| `META_APP_ID`, `META_APP_SECRET` | cùng tên |
| `FB_PAGE_ID`, `FB_PAGE_TOKEN` | cùng tên |
| `OPS_DB_ENCRYPTION_KEY` | cùng tên |
| `PLANNER_GITHUB_TOKEN` | cùng tên |
| `OPENCODE_API_KEY` | cùng tên — tùy chọn, chỉ khi `TEXT_LLM_PROVIDER=opencode-go`, `MOTION_LLM_PROVIDER=opencode-go`, `STORY_LLM_PROVIDER=opencode-go`, `FRAME_REVIEW_LLM_PROVIDER=opencode-go` (`FRAME_REVIEW_ENABLED`, `FRAME_REVIEW_BUDGET_SECONDS`, `FRAME_REVIEW_MAX_REQUESTS`, `MODEL_FRAME_REVIEW`) hoặc `RENDER_DIRECTOR_LLM_PROVIDER=opencode-go` (`RENDER_DIRECTOR_ENABLED`, `RENDER_DIRECTOR_BUDGET_SECONDS`, `RENDER_DIRECTOR_MAX_SCENES`, `MODEL_RENDER_DIRECTOR`) (khác `OPENCODE_GO_API_KEY` của `hermes.env`) |

Không phải bí mật, nhập là **Variable** cùng tên: `MODEL_CHEAP`, `MODEL_WRITER_VN`, `MODEL_REVIEWER`,
`MODEL_MOTION`, `TEXT_LLM_PROVIDER`, `MOTION_LLM_PROVIDER` (tên model và provider, xem T030/T032/T010;
`MOTION_LLM_PROVIDER` chọn riêng provider cho vai trò `motion`, T052), `STORY_LLM_PROVIDER`,
`STORY_MODEL` (provider và model riêng cho chấm chuyện; `STORY_MODEL` trống thì dùng `MODEL_CHEAP`).

- Chưa nhập secret/variable nào: giữ nguyên `ops.env` đang có trên server.
- Nhập một phần: chỉ các key đó được thay; key còn lại (kể cả key bạn tự thêm) giữ nguyên.
- `ops.env` mới do CI tạo vẫn qua được guard của `deploy.sh` (`check_secret_file ops`: file tồn tại,
  quyền 600; `TELEGRAM_OWNER_ID` nếu có phải là số và trùng `hermes.env`).
- Dòng log `Đăng Telegram tắt: thiếu TELEGRAM_CHANNEL_BOT_TOKEN, TELEGRAM_CHANNEL_CHAT_ID` của Ops
  biến mất khi đặt **Secret** `TELEGRAM_CHANNEL_BOT_TOKEN` (→ `ops.env`) và **Variable**
  `TELEGRAM_CHANNEL_CHAT_ID` (→ `settings.env`); thiếu một trong hai thì Ops vẫn chạy nhưng không đăng.
  Phần duyệt/báo cáo cần thêm `TELEGRAM_OWNER_ID` (Secret) cùng chat/thread id tương ứng (Variable).

### `settings.env` — allowlist `infra/settings.env.managed`

CI chỉ được cập nhật các key nằm trong `infra/settings.env.managed` (danh sách tường minh trong repo);
mỗi key lấy giá trị từ GitHub **Variable** cùng tên. `HERMES_*`, `SECRETS_MODE` và mọi key không có
trong allowlist do người vận hành quản lý, CI **không bao giờ** sửa. Key không đặt hoặc để trống: giữ
nguyên dòng đang có trên server.

| Nhóm | GitHub Variable (cùng tên key trong `settings.env`) |
|---|---|
| Kênh Telegram | `TELEGRAM_CHANNEL_CHAT_ID`, `TELEGRAM_CHANNEL_TARGET` |
| Một topic (T055) | `TELEGRAM_SINGLE_TOPIC_CHAT_ID`, `TELEGRAM_SINGLE_TOPIC_THREAD_ID` |
| Duyệt | `APPROVAL_ENABLED`, `APPROVAL_TELEGRAM_CHAT_ID`, `APPROVAL_TELEGRAM_THREAD_ID`, `APPROVAL_STATE_DB`, `APPROVAL_TARGET_QUEUES`, `APPROVAL_APPROVER_IDS`, `APPROVAL_VIDEO_UPLOAD_TIMEOUT_SECONDS`, `APPROVAL_DELEGATION_ENABLED` |
| Kho gói | `PACKAGES_ROOT`, `PACKAGE_RETENTION_DAYS` |
| Báo cáo | `REPORT_MORNING_TIME`, `REPORT_WEEKLY_DAY`, `REPORT_WEEKLY_TIME`, `REPORT_TIMEZONE`, `REPORT_TELEGRAM_CHAT_ID`, `REPORT_TELEGRAM_THREAD_ID`, `REPORT_STATE_DB`, `OPS_REPORT_QUEUES` |
| Phòng ban sống | `DEPARTMENT_CHAT_ENABLED`, `DEPARTMENT_CHAT_TELEGRAM_CHAT_ID`, `DEPARTMENT_CHAT_TELEGRAM_THREAD_ID`, `DEPARTMENT_CHAT_STATE_DB`, `DEPARTMENT_CHAT_BACKFILL_WINDOW_SECONDS` |
| Dispatcher | `DISPATCHER_ENABLED`, `DISPATCHER_GITHUB_REPO`, `DISPATCHER_INTERVAL_SECONDS`, `DISPATCHER_STATE_DB`, `DISPATCHER_REPO_ROOT`, `VIDEO_FACTORY_DIR`, `DISPATCHER_RENDER_TIMEOUT_SECONDS`, `DISPATCHER_MAX_STEP_ATTEMPTS` |
| Image Factory / Compose | `IMAGE_FACTORY_ENABLED`, `COMPOSE_PROFILES`, `IMAGE_MODEL_HOST_DIR`, `IMAGE_PASS_BUDGET_SECONDS` |
| Kanban (Hermes) | `KANBAN_MIRROR_ENABLED`, `KANBAN_MIRROR_BOARD`, `KANBAN_MIRROR_INTERVAL_SECONDS` |
| Analyst | `ANALYST_ENABLED`, `ANALYST_DB`, `ANALYST_QUEUES`, `ANALYST_PROPOSALS_DIR`, `ANALYST_MONETARY_REVENUE`, `ANALYST_COMMENT_IDEAS_ENABLED`, `ANALYST_COMMENT_IDEAS_FILE`, `ANALYST_COMMENT_IDEAS_MIN_REQUESTS` |
| Planner | `PLANNER_SLOTS`, `PLANNER_TIMEZONE`, `PLANNER_SLOT_BUDGET_USD`, `PLANNER_REPO`, `PLANNER_RSS_FEEDS`, `PLANNER_ALLOWED_DOMAINS` |

- Khi đặt `COMPOSE_PROFILES`, giữ đầy đủ các profile đang chạy; giá trị mới thay toàn bộ danh sách cũ.
- **Variable rỗng không xoá** giá trị đang có trên server (CI chỉ đẩy key đã đặt). Ví dụ
  `APPROVAL_APPROVER_IDS`: muốn bỏ bớt người duyệt, đặt lại Variable với **danh sách đầy đủ
  mới**, hoặc sửa `shared/settings.env` trên server rồi deploy lại; đặt Variable về rỗng
  không có tác dụng.
- Trước mỗi lần sửa, server tạo backup `shared/settings.env.bak-<YYYYMMDD-HHMMSS>`. Giá trị CI quản lý
  không đổi thì **không ghi file, không tạo backup**.
- Nếu server **chưa có** `settings.env`, CI tạo file chỉ với các key đã đặt; `deploy.sh` vẫn từ chối
  chạy cho tới khi bạn thêm các key của Hermes (`HERMES_INFERENCE_MODEL`, ...) vào file đó.
- `settings.env` không được chứa bí mật: `write-settings-env.sh` và `merge-env-patch.sh --no-secrets`
  từ chối tên key dạng `TOKEN`, `_KEY`, `SECRET`, `PASSWORD`; `deploy.sh` kiểm tra lại lần nữa.
- **Rollback:** trên server chạy `cp -p shared/settings.env.bak-<mốc> shared/settings.env` rồi deploy lại
  (hoặc sửa/xóa Variable tương ứng rồi deploy). Chỉ key nằm trong allowlist mới bị CI ghi đè: key bạn
  sửa tay mà **không** có Variable sẽ giữ nguyên; key có Variable sẽ bị CI đặt lại ở lần deploy kế tiếp.
- Thêm key: thêm vào `infra/settings.env.example` + `infra/settings.env.managed` + `vars.<KEY>` trong
  `deploy.yml`, rồi cập nhật bảng trên (qua Pull Request). `scripts/test-write-settings-env.sh` kiểm tra
  ba nơi này khớp nhau.

## Kiểm tra trước khi deploy (T039)

Chạy trước khi tạo/sửa Secrets để biết còn thiếu tên nào (chỉ tải **tên**, không gọi API
riêng để lấy giá trị và không in giá trị):

```sh
scripts/check-deploy-config.sh
```

- Repo lấy từ `GITHUB_REPOSITORY`; nếu biến này trống, script dùng `gh repo view`.
  Cần `gh` đã đăng nhập và có quyền xem Secrets/Variables của repo.
- Script chỉ gọi `gh secret list --json name` và `gh variable list --json name` (không tải
  giá trị), đối chiếu với `.github/workflows/deploy.yml`, `infra/secrets/hermes.env.example`,
  `infra/secrets/ops.env.example` và `infra/settings.env.managed`, rồi in theo nhóm.
- Mỗi tên có một mức: **bắt buộc** (thiếu là thoát `1`), **khuyến nghị** (không chặn deploy),
  **khi có lịch báo cáo** (chỉ bắt buộc khi đã đặt `REPORT_MORNING_TIME` hoặc
  `REPORT_WEEKLY_DAY`/`REPORT_WEEKLY_TIME`) và **không bắt buộc**.
- Thoát `0` khi đủ mọi tên bắt buộc; thoát `1` khi thiếu tên bắt buộc, tên bắt buộc nằm sai
  loại (Secret ↔ Variable) hoặc `deploy.yml` dùng tên script chưa khai báo (kể cả tên gõ sai
  gần giống tên thật).

Bảng dưới chỉ ghi **tên**, mức bắt buộc và nguồn lấy giá trị. Mọi giá trị thật nằm ngoài repo.

| Tên (loại) | Nhóm | Bắt buộc ở phase này | Dùng để | Lấy ở đâu |
|---|---|---|---|---|
| `SSH_HOST`, `SSH_USER`, `SSH_PASSWORD`, `SSH_KNOWN_HOSTS` (Secret) | Deploy/SSH | Không | Chỉ để chạy tay `deploy-ssh.sh` với `DEPLOY_TRANSPORT=ssh`; CI chạy tại chỗ trên runner | IP/hostname server, tài khoản thuộc nhóm `docker`, mật khẩu trong trình quản lý mật khẩu, `ssh-keyscan` đối chiếu fingerprint; không dán vào repo/chat |
| `DEPLOY_ENABLED` (Variable) | Deploy/SSH | Có | Công tắc CD | Đặt `true` để bật deploy khi push `main`; để trống/tắt thì không deploy |
| `DOCKERHUB_USERNAME`, `DOCKERHUB_TOKEN` (Secret) | Deploy/SSH | Không | Đăng nhập Docker Hub khi kéo image; token chỉ đọc | hub.docker.com → Account settings → Personal access tokens (Read-only); token chỉ vào stdin của `docker login` |
| `REGISTRY_MIRROR` (Variable) | Deploy/SSH | Không | Mirror Docker Hub khi kéo trực tiếp hỏng | Đặt host mirror, ví dụ `mirror.gcr.io` (không kèm `https://`) |
| `TELEGRAM_BOT_TOKEN` (Secret) | Hermes | Có | Bot của Hermes | BotFather (`/newbot` hoặc `/token`) |
| `TELEGRAM_OWNER_ID` (Secret) | Hermes | Có | ID số của Giám đốc; nhận thông báo deploy, luôn nằm trong danh sách người duyệt | Mỗi người nhắn `@userinfobot`, lấy dòng `Id: <số>`; phải là chữ số |
| `TELEGRAM_ALLOWED_USERS` (Secret) | Hermes | Có | Allowlist ID số được ra lệnh, cách nhau dấu phẩy; phải chứa `TELEGRAM_OWNER_ID` | Như trên, lấy ID của từng thành viên |
| `OPENROUTER_API_KEY` (Secret) | Hermes | Có | Model cho Hermes, chấm ứng viên chuyện và dây chuyền chữ | openrouter.ai → Keys; đặt trần chi tiêu, chỉ dùng model `:free` |
| `HERMES_GITHUB_TOKEN` (Secret) | Hermes | Có | Token GitHub cho Hermes (ghi vào `GITHUB_TOKEN` của `hermes.env`) | Fine-grained token, chỉ repo `marketing-code`, Issues read/write, Contents read |
| `APPROVAL_ENABLED` (Variable) | Telegram duyệt | Có | Bật nút ✅ duyệt | Đặt `1` (code nhận `1`, `true`, `yes`, `on`) |
| `TELEGRAM_SINGLE_TOPIC_THREAD_ID` (Variable) | Một topic (T055) | Không (mặc định hai topic) | Topic "Phòng Marketing" chung cho duyệt, báo cáo, nháp kịch bản và lời nhân viên; đặt là bật chế độ một topic. Phải là **topic con** (> 1), không dùng General | Số nguyên > 1 lấy từ link `t.me/c/<A>/<B>/<C>` (phần `<B>`); đặt giá trị rỗng tường minh trên `shared/settings.env` thì quay lại hai topic (xóa Variable không xóa dòng trên server) |
| `TELEGRAM_SINGLE_TOPIC_CHAT_ID` (Variable) | Một topic (T055) | Không | Chat/group của topic chung; bỏ trống thì mỗi phần giữ chat id đang cấu hình (cùng group). Đặt chat mà thiếu thread id là lỗi cấu hình (deploy bị chặn) | ID số của group; từ link trên thì chat id là `-100<A>`. Chỉ đặt khi cần chat khác chat của topic duyệt |
| `APPROVAL_TELEGRAM_CHAT_ID` (Variable) | Telegram duyệt | Có | Chat/group chứa topic `#duyệt` | ID số của group (có thể âm); từ link `t.me/c/<A>/<B>/<C>` thì chat id là `-100<A>` |
| `APPROVAL_TELEGRAM_THREAD_ID` (Variable) | Telegram duyệt | Có | Topic `#duyệt` | Số dương lấy từ link `t.me/c/<A>/<B>/<C>` (phần `<B>`) |
| `APPROVAL_APPROVER_IDS` (Variable) | Telegram duyệt | Không (mặc định chỉ `TELEGRAM_OWNER_ID`) | Danh sách ID số người được bấm ✅/❌ trong `#duyệt`, cách nhau bằng dấu phẩy; một người bất kỳ bấm là đủ, người bấm trước có hiệu lực | Mỗi người nhắn `@userinfobot`, lấy dòng `Id: <số>`; chỉ ID số dương, không `*`/username/tên |
| `APPROVAL_TARGET_QUEUES` (Variable) | Telegram duyệt | Có | Hàng đợi đích dạng `tài_khoản=đường_dẫn_db` | Mặc định `telegram-channel=/data/ops.db,youtube-main=/data/youtube.db`; phải chứa mọi đích mặc định của brief và tài khoản phải khớp `TELEGRAM_CHANNEL_TARGET` |
| `APPROVAL_DELEGATION_ENABLED` (Variable) | Telegram duyệt | Không (mặc định tắt) | Bật ủy quyền tự duyệt bằng tin nhắn của `TELEGRAM_OWNER_ID` trong `#duyệt` (T058) | Đặt `1` để bật; bot Ops phải tắt privacy mode hoặc tin nhắn phải nhắc bot |
| `TELEGRAM_CHANNEL_BOT_TOKEN` (Secret) | Telegram Channel | Có | Bot Ops đăng Channel, gửi báo cáo, nhận nút duyệt | BotFather tạo bot riêng; thêm bot làm admin channel và group duyệt/báo cáo |
| `TELEGRAM_CHANNEL_CHAT_ID` (Variable) | Telegram Channel | Có | Kênh đích để đăng gói đã duyệt | `@tên_kênh` hoặc ID số `-100...` của kênh |
| `TELEGRAM_CHANNEL_TARGET` (Variable) | Telegram Channel | Không (mặc định `telegram-channel`) | Tên tài khoản đích trong `APPROVAL_TARGET_QUEUES` | Để trống thì dùng `telegram-channel`; nếu đặt thì phải trùng vế trái của một mục trong `APPROVAL_TARGET_QUEUES` |
| `DISPATCHER_ENABLED` (Variable) | Dispatcher | Có | Bật Dispatcher | Đặt `true` (code nhận `1`, `true`, `yes`, `on`) |
| `DISPATCHER_GITHUB_REPO` (Variable) | Dispatcher | Không (mặc định `marketing-code`) | Repo chứa thẻ nội dung `tt:ready` + `loai:noi-dung` | `hey-iam-ryan/marketing-code` (đúng dạng `owner/repo`); để trống thì dùng mặc định này |
| `KANBAN_MIRROR_ENABLED` (Variable) | Kanban (Hermes) | Không (mặc định tắt) | Bật service phản chiếu job Ops lên board Kanban của Hermes | Đặt `1` (code nhận `1`, `true`, `yes`, `on`) **và** thêm `kanban` vào `COMPOSE_PROFILES`; không cần token |
| `KANBAN_MIRROR_BOARD` (Variable) | Kanban (Hermes) | Không (mặc định `phong-marketing`) | Slug board trong dashboard Hermes | Chữ thường, số, `-`, `_`; service tự tạo board hiển thị "Phòng Marketing" nếu chưa có |
| `KANBAN_MIRROR_INTERVAL_SECONDS` (Variable) | Kanban (Hermes) | Không (mặc định `30`) | Nhịp phản chiếu trạng thái sang Kanban | Số nguyên giây 10–3600; giá trị ngoài khoảng được kẹp lại |
| `PLANNER_REPO` (Variable) | Planner/thẻ nội dung | Không (mặc định `marketing-code`) | Repo để Planner `--apply` tạo thẻ nội dung | `hey-iam-ryan/marketing-code` (đúng dạng `owner/repo`); để trống thì dùng mặc định này |
| `PLANNER_GITHUB_TOKEN` (Secret) | Planner/thẻ nội dung | Có | Planner tạo Issue; Dispatcher đọc thẻ, ghi label và bình luận | Fine-grained token, **chỉ** repo `marketing-code`, quyền **Issues: Read and write**, **không Contents** |
| `REPORT_MORNING_TIME` (Variable) | Báo cáo | Khuyến nghị | Giờ báo cáo sáng | Giờ `HH:MM` (24 giờ) do Giám đốc chọn; múi giờ theo `REPORT_TIMEZONE` (mặc định `Asia/Saigon`) |
| `REPORT_TELEGRAM_CHAT_ID` (Variable) | Báo cáo | Khi có lịch báo cáo | Chat/group chứa topic `#báo-cáo` | ID số của group, cùng cách lấy như `APPROVAL_TELEGRAM_CHAT_ID` |
| `REPORT_TELEGRAM_THREAD_ID` (Variable) | Báo cáo | Khi có lịch báo cáo | Topic `#báo-cáo` | Số nguyên dương từ link `t.me/c/<A>/<B>/<C>` (phần `<B>`) |
| `DEPARTMENT_CHAT_ENABLED` (Variable) | Phòng ban sống | Không (mặc định tắt) | Bật người kể chuyện: sự kiện Dispatcher thành tin của nhân viên trong topic phòng ban | Đặt `1` (code nhận `1`, `true`, `yes`, `on`); cần thêm chat/thread id bên dưới, nếu thiếu thì phần này tắt và Ops vẫn chạy |
| `DEPARTMENT_CHAT_TELEGRAM_CHAT_ID` (Variable) | Phòng ban sống | Không (cần khi bật) | Chat/group chứa topic phòng ban | Cùng cách lấy như `REPORT_TELEGRAM_CHAT_ID`; bot Ops phải ở trong group |
| `DEPARTMENT_CHAT_TELEGRAM_THREAD_ID` (Variable) | Phòng ban sống | Không (cần khi bật) | Topic phòng ban nhận lời kể chuyện | Số nguyên dương từ link `t.me/c/<A>/<B>/<C>` (phần `<B>`) |
| `DEPARTMENT_CHAT_STATE_DB` (Variable) | Phòng ban sống | Không (mặc định `/data/ops-department-narrator.db`) | SQLite riêng: sự kiện đã kể + tin gốc mỗi `content_id` | Để trống dùng mặc định; phải nằm trên volume `ops-data` để bền qua khởi động lại |
| `DEPARTMENT_CHAT_BACKFILL_WINDOW_SECONDS` (Variable) | Phòng ban sống | Không (mặc định `7200`) | Bật lại sau thời gian dài: bỏ qua sự kiện Dispatcher cũ hơn số giây này, chỉ gửi một dòng tổng | Số giây `>= 0`; `0` để kể cả tồn đọng cũ. Để trống dùng 2 giờ |
| `OPS_DB_ENCRYPTION_KEY` (Secret) | Ops DB | Không (chưa dùng) | Khóa mã hóa refresh token OAuth trong database của Ops (theo thiết kế) | Chưa có code đọc trong repo (T013 ghi chưa có mã hóa token) nên chưa có định dạng cố định; tạo khóa ngẫu nhiên 32 byte, ví dụ `openssl rand -base64 32`. Giữ cố định; đổi khóa cần mã hóa lại dữ liệu cũ |

`REPORT_MORNING_TIME` là khuyến nghị (Giám đốc muốn báo cáo sáng ở phase này) nhưng không
chặn deploy: `services/ops/reports.py` chỉ bật báo cáo khi có lịch, và chỉ khi có lịch mới cần
`REPORT_TELEGRAM_CHAT_ID`/`REPORT_TELEGRAM_THREAD_ID`. `TELEGRAM_CHANNEL_TARGET` mặc định
`telegram-channel` (`services/ops/runner.py`). `OPS_DB_ENCRYPTION_KEY` chưa được code nào đọc;
`infra/secrets/ops.env.example` mới chỉ khai báo tên.

Chưa bắt buộc ở phase hiện tại: `YOUTUBE_*` (bắt buộc từ T035; `scripts/check-deploy-config.sh`
ghi rõ là không bắt buộc), `FB_*`/`META_*` (T015 tạm dừng), `ANALYST_*` (T023, mặc định tắt) và
các tên tùy chọn khác. Riêng `YOUTUBE_REFRESH_TOKEN` hiện **chưa có script helper** trong repo:
lấy bằng luồng OAuth của Google Cloud Console như bảng kê bên dưới, chỉ sau khi T035 bắt đầu.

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
| `OPENCODE_API_KEY` | `mkt-ops` | Model OpenCode Go cho dây chuyền chữ, `motion`, review frame và Đạo diễn dựng | Chỉ khi chọn `TEXT_LLM_PROVIDER=opencode-go` (hoặc `MOTION_LLM_PROVIDER`, `FRAME_REVIEW_LLM_PROVIDER` với `FRAME_REVIEW_*`, `RENDER_DIRECTOR_LLM_PROVIDER` với `RENDER_DIRECTOR_*`) | Khi nghi lộ | Nhà cung cấp OpenCode |
| `OPENROUTER_API_KEY` | `mkt-hermes`, `mkt-ops` | Model cho Hermes; chấm ứng viên chuyện của `content` (vai trò `cheap`, T030) và dây chuyền chữ (vai trò `writer-vn`, `reviewer`, T032) | Đặt **trần chi tiêu** trên key; chỉ dùng model `:free` | 90 ngày | openrouter.ai → Keys |
| `GITHUB_TOKEN` | `mkt-hermes` | Hermes tạo/sửa Issue, label | Fine-grained, chỉ `marketing-code`, Issues R/W, Contents R | 90 ngày (GitHub bắt buộc có hạn) | GitHub → Settings → Developer settings |
| `HERMES_DASHBOARD_BASIC_AUTH_USERNAME` | `mkt-hermes` | Tên đăng nhập dashboard dùng chung cho nhóm quản trị viên | Không phải bí mật; nằm cùng file key để nhập một lần | Khi đổi người vận hành | `init-secrets.sh dashboard` |
| `HERMES_DASHBOARD_BASIC_AUTH_PASSWORD` | `mkt-hermes` | Mật khẩu dashboard (một tài khoản chung) | Chỉ dùng cho dashboard nội bộ trong tailnet | Khi nghi lộ hoặc đổi người | `init-secrets.sh dashboard`, lưu bản mới trong trình quản lý mật khẩu |
| `HERMES_DASHBOARD_BASIC_AUTH_SECRET` | `mkt-hermes` | Ký session cookie của dashboard | 32+ byte ngẫu nhiên, không dùng lại khóa service khác | Khi nghi lộ (mọi phiên đăng nhập bị đăng xuất) | `init-secrets.sh dashboard` |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_OWNER_ID` | `mkt-deploy` | Báo kết quả deploy | Bản sao của bot Hermes | Theo bot Hermes | Như trên |
| `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` | `mkt-ops` | OAuth YouTube | Một lần đồng ý: `youtube.upload` + `youtube.readonly` (+ `yt-analytics.readonly` cho Analyst); `youtube.force-ssl` thay `upload`+`readonly`. Hủy video đã hẹn giờ (T075, `videos.delete`) **bắt buộc** `youtube.force-ssl` (hoặc `youtube`): `upload`+`readonly` không xóa được video đã hẹn | Khi nghi lộ | Google Cloud Console → Credentials |
| `YOUTUBE_ANALYST_ACCESS_TOKEN` | `mkt-ops` | Analyst đọc số liệu video/kênh/CTR (T023); chỉ đọc, không đăng | `youtube.readonly` + `yt-analytics.readonly`; không cấp quyền upload | Access token ngắn hạn, cấp lại từ OAuth; thu hồi quyền ở Google Cloud Console | Google Cloud Console → Credentials (thu hồi refresh token đã cấp) |
| `YOUTUBE_REFRESH_TOKEN` | `mkt-ops` | Analyst tự đổi access token (T023) và Publisher đăng video (T053); cùng một biến env | Một lần đồng ý: `youtube.upload` + `youtube.readonly` (+ `yt-analytics.readonly`, thêm `yt-analytics-monetary.readonly` nếu bật doanh thu); `youtube.force-ssl` thay `upload`+`readonly`. Hủy video đã hẹn giờ (T075, `videos.delete`) **bắt buộc** `youtube.force-ssl` (hoặc `youtube`): `upload`+`readonly` không xóa được video đã hẹn. Ý tưởng thẻ từ bình luận (T074, `commentThreads.list`) có thể cần `youtube.force-ssl`; thiếu thì tệp ý tưởng báo `unavailable` với mã lý do của API | Refresh token dài hạn; thu hồi khi nghi lộ | Google Cloud Console → Credentials / trang quyền tài khoản Google |
| `META_APP_ID`, `META_APP_SECRET` | `mkt-ops` | Facebook Page (+ IG/Threads sau Phase 4) | Quyền đăng Page tối thiểu | Khi nghi lộ | Meta for Developers |
| `FB_PAGE_ID`, `FB_PAGE_TOKEN` | `mkt-ops` | Đăng bài chữ lên Facebook Page (`facebook_page.py`, T015) | Page access token: `pages_manage_posts` (+ `pages_read_engagement` cho `find_by_key`) | Khi nghi lộ; token dài hạn nếu chạy thật | Meta for Developers → Graph API Explorer / Page token |
| `TELEGRAM_CHANNEL_BOT_TOKEN` | `mkt-ops` | Đăng Telegram Channel, gửi báo cáo định kỳ (T022), nhận nút duyệt (T021) và gửi kịch bản nháp của `ops-mcp` vào topic duyệt | Bot riêng, chỉ là admin channel + group báo cáo/duyệt | Khi nghi lộ | BotFather |
| `TELEGRAM_OWNER_ID` | `mkt-ops` | **ID số** (không phải key/token) của Giám đốc — luôn nằm trong danh sách người duyệt (T021, cùng `APPROVAL_APPROVER_IDS`); Ops đọc từ env nên đặt cùng `ops.env` quyền 600 | Một ID số, không dùng `TELEGRAM_ALLOWED_USERS` của Hermes | Khi đổi Giám đốc | Cập nhật `ops.env` rồi deploy |
| `OPS_DB_ENCRYPTION_KEY` | `mkt-ops` | Mã hóa **refresh token** OAuth trong database của Ops | — | Không xoay tùy tiện (cần mã hóa lại) | — |

T032 đọc thêm **tên** model `MODEL_WRITER_VN` và `MODEL_REVIEWER` (không phải bí mật) từ
`ops.env`; cả hai phải khác hãng; với OpenRouter phải là model `:free`, với OpenCode Go dùng các model được hỗ trợ. Tùy chọn
`TEXT_LLM_MAX_REQUESTS` đặt trần request mỗi vai trò. T010/T052 đọc thêm **tên**
`MODEL_MOTION` (vai trò `motion`, lập kế hoạch cảnh JSON) và tùy chọn `MOTION_LLM_PROVIDER`
(`openrouter` mặc định hoặc `opencode-go`) từ cùng file.

**Token khởi động** (chỉ chế độ `bitwarden`, access token của machine account) không nằm trong bảng trên vì nó là "chìa khóa để mở Bitwarden":

| Token khởi động | Nằm ở đâu trên máy | Tạo / xoay |
|---|---|---|
| `mkt-hermes` | Volume `hermes-home` (`~/.hermes/.env` trong container) | `docker compose run --rm hermes hermes secrets bitwarden setup`; xoay: `hermes secrets bitwarden token` |
| `mkt-ops` | File bootstrap của Ops (Phase 3), chmod 600 | Bitwarden web → Machine accounts → Access tokens |
| `mkt-deploy` | `~/marketing-deploy/shared/deploy-bootstrap.env`, chmod 600 | Như trên |

`REPORT_TELEGRAM_CHAT_ID` và `REPORT_TELEGRAM_THREAD_ID` (chat/topic `#báo-cáo`) là
**cấu hình không bí mật**, nằm trong `settings.env`, không nằm trong file key; cả hai bắt buộc
khi bật báo cáo (thiếu một cái thì báo cáo tắt), trừ khi đã bật một topic chung bằng
`TELEGRAM_SINGLE_TOPIC_THREAD_ID`. Bot gửi báo cáo dùng chung
`TELEGRAM_CHANNEL_BOT_TOKEN` của Ops.

`APPROVAL_TELEGRAM_CHAT_ID` và `APPROVAL_TELEGRAM_THREAD_ID` (chat/topic `#duyệt`) cũng là
**cấu hình không bí mật** trong `settings.env`; đặt `TELEGRAM_SINGLE_TOPIC_THREAD_ID` (và
tùy chọn `TELEGRAM_SINGLE_TOPIC_CHAT_ID`) thì phần duyệt dùng topic chung và hai biến này
được phép để trống. `APPROVAL_TARGET_QUEUES` (ánh xạ tài khoản
đích → DB hàng đợi của nền tảng, dạng `tên=đường_dẫn`) cũng nằm trong `settings.env`.
`TELEGRAM_CHANNEL_CHAT_ID` (kênh đích để đăng gói đã duyệt) và `TELEGRAM_CHANNEL_TARGET`
(tên tài khoản đích trong `APPROVAL_TARGET_QUEUES`, mặc định `telegram-channel`) cũng là cấu
hình không bí mật trong `settings.env`; bot token vẫn là `TELEGRAM_CHANNEL_BOT_TOKEN` trong
`ops.env`. Ngược lại, `TELEGRAM_OWNER_ID` là **ID số**
(không phải key/token) của Giám đốc — luôn thuộc danh sách người duyệt (thêm người bằng
`APPROVAL_APPROVER_IDS` trong `settings.env`) — nằm trong `ops.env` quyền 600 vì Ops đọc
từ env; không dùng chung `TELEGRAM_ALLOWED_USERS` của Hermes.

**Refresh token OAuth** (YouTube, Meta) của Publisher **không** nằm trong Bitwarden: chúng tự đổi mỗi lần làm mới, nên Ops lưu trong database của mình, mã hóa bằng `OPS_DB_ENCRYPTION_KEY`. Analyst (T023) và Publisher (T053) cùng đọc **tên** `YOUTUBE_REFRESH_TOKEN` từ `ops.env`, nên refresh token đó phải được cấp **một lần** với đủ scope cho cả hai: `youtube.upload` (đăng), `youtube.readonly` (tra lại video đã đăng + đọc số liệu) và `yt-analytics.readonly` (Analyst); `youtube.force-ssl` thay được `upload` + `readonly`. **Hủy video đã hẹn giờ** (T075, `videos.delete`) cần `youtube.force-ssl` (hoặc `youtube`); `youtube.upload` + `youtube.readonly` **không đủ** — thiếu scope thì YouTube từ chối lời gọi xóa, Ops báo "Không xóa được video đã hẹn … video vẫn lên lúc HH:MM", giữ job `sent` và giữ nút 🛑 để thử lại sau khi cấp scope, chứ không đánh dấu đã hủy.

## Quy trình
- **Thêm key mới:** thêm tên vào file mẫu `infra/secrets/<service>.env.example` và bảng kê (qua Pull Request), thêm `secrets.<TÊN>`/`vars.<TÊN>` vào bước "Deploy trên server" của `deploy.yml` (với `ops.env`, `scripts/test-write-ops-env.sh` sẽ báo nếu thiếu), rồi `./scripts/init-secrets.sh <service> <TÊN_KEY>` (hoặc tạo trong Bitwarden/GitHub Secrets), rồi deploy.
- **Thêm key `settings.env` do CI quản lý:** thêm vào `infra/settings.env.example` + `infra/settings.env.managed` + `vars.<TÊN>` trong `deploy.yml` + bảng trong tài liệu này; `scripts/test-write-settings-env.sh` kiểm tra ba nơi khớp nhau.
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
  `export`; key có thể thụt lề (Compose trim key), còn value vẫn nguyên văn.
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
