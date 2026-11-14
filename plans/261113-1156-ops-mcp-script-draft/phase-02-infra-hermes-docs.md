# Phase 02 — Image, Compose, Hermes, tài liệu

Phụ thuộc: Phase 01 đã xong và test đạt.

## File được sửa hoặc tạo

- `services/ops/Dockerfile`
- `.dockerignore` ở gốc repo (chỉ khi cần để build context gọn; kiểm tra ảnh hưởng tới
  `services/video-factory/Dockerfile`, vốn cũng build từ gốc repo)
- `infra/docker-compose.yml`
- `infra/settings.env.example`, `infra/secrets/ops.env.example`
- `infra/hermes/config.example.yaml`
- `skills/truong-phong/SKILL.md` (và file con liên quan nếu phù hợp hơn)
- `scripts/test-verify-hermes.sh` (ca "toolset có terminal" đang `sed` đúng chuỗi
  `telegram: [skills, todo, mcp-github]`; cập nhật theo dòng mới)
- `.github/workflows/ci.yml` (cài `services/ops/requirements.txt` thay cho `pip install pyyaml`
  nếu cần để test MCP chạy trong CI)
- `services/ops/README.md`, `docs/credentials.md`
- `tasks/T041-mcp-ops-tao-va-gui-kich-ban-nhap.md` (mới, không có `issue:`), `docs/roadmap.md`
  (chỉ sinh bằng `python3 scripts/roadmap.py render`)

## Yêu cầu

### Dockerfile

- Build context là `services/ops`; các file ngoài context được mount chỉ đọc qua Compose.
- Cài phụ thuộc từ `services/ops/requirements.txt` bằng `pip install --no-cache-dir`.
- Bố cục trong image: `/app/*.py` (các module Ops hiện có + `script_review.py`,
  `script_drafts.py`, `mcp_server.py`), `/app/content/`; các script và Channel Bible được mount
  chỉ đọc tại `/app/scripts/` và `/app/templates/`. Không copy file test.
- `CMD` mặc định giữ `python -u runner.py`; user `ops`, nhóm `content` (gid 10010) như cũ.

### Compose

- Service `ops`: chỉ đổi `build`; còn lại giữ nguyên.
- Service `ops-mcp`: cùng `build`, `command: ["python", "-u", "mcp_server.py"]`,
  `restart: unless-stopped`, `env_file` `./secrets/ops-mcp.env` (`required: false`), không `ports`,
  `mem_limit: 512m`, `security_opt: no-new-privileges:true`, logging như `ops`.
  - `environment`: `PACKAGES_ROOT`, `BRIEFS_DIR=/briefs`, `OPS_REPO_ROOT=/app`,
    `SCRIPT_REVIEW_TELEGRAM_CHAT_ID`, `SCRIPT_REVIEW_TELEGRAM_THREAD_ID`,
    `SCRIPT_DRAFT_DAILY_LIMIT`, `SCRIPT_DRAFT_DAILY_SEND_LIMIT`, `SCRIPT_DRAFT_STATE_DB`, `REPORT_TIMEZONE`, `TEXT_LLM_PROVIDER`.
  - `volumes`: `script-drafts-data:/data`, `content-data:${PACKAGES_ROOT:-/packages}`,
    `${BRIEFS_HOST_DIR:-../templates}:/briefs:ro`.
  - `healthcheck`: kết nối TCP tới `127.0.0.1:8765` bằng `python -c`.
- Service `hermes`: thêm `depends_on: ops-mcp: condition: service_healthy` để toolset có sẵn khi
  Hermes nạp MCP.

### Cấu hình mẫu

- `settings.env.example`: thêm khối chú thích và các biến `SCRIPT_REVIEW_TELEGRAM_CHAT_ID`,
  `SCRIPT_REVIEW_TELEGRAM_THREAD_ID`, `SCRIPT_DRAFT_DAILY_LIMIT`, `SCRIPT_DRAFT_STATE_DB`,
  `BRIEFS_HOST_DIR`, `TEXT_LLM_PROVIDER`. Hướng dẫn lấy chat id và thread id từ link tin nhắn
  trong topic (`t.me/c/<A>/<B>/<C>` → chat id `-100<A>`, thread id `<B>`). Tên biến không được
  khớp bộ lọc bí mật của `scripts/verify-hermes.sh` cho `settings.env`; chạy test để chắc.
- `ops.env.example`: thêm `OPENCODE_API_KEY=` kèm chú thích "Tùy chọn: chỉ cần khi
  TEXT_LLM_PROVIDER=opencode-go". Kiểm tra `scripts/init-secrets.sh` vẫn xử lý đúng.

### Hermes

- `config.example.yaml`:
  ```yaml
  platform_toolsets:
    telegram: [skills, todo, mcp-github, mcp-ops]
  mcp_servers:
    ops:
      url: http://ops-mcp:8765/mcp
      timeout: 900
      tools:
        include: [list_briefs, list_script_drafts, get_bot_info, create_script_draft, send_script_draft]
        prompts: false
        resources: false
  ```
  Kèm chú thích dẫn tài liệu Hermes v0.22.5 như khối `github` hiện có.
- Skill `truong-phong`: khi Giám đốc yêu cầu viết hoặc gửi kịch bản nháp thì dùng tool `mcp-ops`;
  chỉ gọi `create_script_draft` một lần cho mỗi yêu cầu và **không tự gọi lại khi lỗi** (tốn
  request trả phí), báo lỗi nguyên văn cho Giám đốc; không tự viết lại hay dán nội dung kịch bản
  vào chat; nhắc rằng tin trong `#duyệt` là bản nháp chưa duyệt và chưa có nút duyệt.

### Tài liệu và thẻ

- `services/ops/README.md`: mục mới mô tả 5 tool, biến môi trường, cách thêm brief, cách chạy
  test, giới hạn (chưa có nút duyệt, trần ngày, một job).
- `docs/credentials.md`: bảng kê thêm `OPENCODE_API_KEY` của Ops và vai trò `TELEGRAM_CHANNEL_BOT_TOKEN`
  trong `ops.env`; chỉ ghi tên key.
- Thẻ `tasks/T041-...md`: `stream: S4`, `status: dang-lam` (đối chiếu giá trị hợp lệ trong
  `docs/issue-tracking.md`), tiêu chí nghiệm thu lấy từ `plan.md`. Chạy `roadmap.py render`.

## Kiểm tra

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
python3 -m unittest discover -s scripts -p 'test_*.py'
bash scripts/test-verify-hermes.sh
(cd infra && touch .env && HERMES_IMAGE=placeholder/hermes:ci docker compose config -q)   # nếu có docker
for f in scripts/*.sh infra/*.sh; do bash -n "$f"; done
python3 scripts/roadmap.py check
python3 scripts/check_repo.py
git diff --check
```

Máy này không có quyền `docker` cho tài khoản thường và không cài `shellcheck`; ghi rõ trong báo
cáo kiểm tra nào chưa chạy được. Không chạy `docker build`, deploy hay gửi Telegram thật.

## Tiêu chí nghiệm thu

- Cấu hình Compose hợp lệ về cú pháp YAML (kiểm bằng `python3 -c "import yaml..."` nếu không có
  docker) và đủ các khóa nêu trên.
- `scripts/test-verify-hermes.sh` đạt với toolset mới.
- `roadmap.py check` đạt; `docs/roadmap.md` chỉ thay đổi do `render`.
- Không có bí mật, chat id thật hay token trong diff.

## Rollback

`deploy.sh` trỏ `current` về release trước. Volume `ops-data` chỉ có thêm file
`script-drafts.db`, xoá được mà không ảnh hưởng dữ liệu khác.
