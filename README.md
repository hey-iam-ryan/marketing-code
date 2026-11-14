# Phòng Marketing AI

Phòng marketing gồm các AI agent, điều hành qua Telegram. **Hermes Agent** làm Trưởng phòng, giao việc trên GitHub Projects cho các nhân viên AI (Claude Code, Codex, Kiro, các model qua API). Mục tiêu: doanh thu quảng cáo trên YouTube và các nền tảng khác.

## Cấu trúc

| Thư mục | Nội dung |
|---|---|
| `docs/design-phong-marketing-ai.md` | ⭐ Thiết kế tổng thể: quyết định, kiến trúc, lộ trình, rủi ro, câu hỏi mở |
| `docs/requirements.md` | Agent2Mkt: bản sản phẩm để bán (hướng đi sau này) |
| `skills/truong-phong/` | Skill cài vào Hermes: vai trò Trưởng phòng |
| `templates/channel-bible.md` | Mẫu "kinh thánh" của kênh |
| `infra/` | Docker Compose, healthcheck, mẫu `settings.env` (không bí mật), mẫu file key `secrets/*.env.example`, cấu hình model |
| `docs/credentials.md` | Bảng kê credentials (chỉ có tên) và cách quản lý bằng Bitwarden Secrets Manager |
| `scripts/` | `check_repo.py` (CI), `init-secrets.sh` (khai báo key một lần), `deploy.sh` (triển khai + rollback), `notify.sh` (báo Telegram) |
| `.github/workflows/` | `ci.yml` (kiểm tra mọi PR), `deploy.yml` (CD qua SSH mật khẩu, tắt mặc định; chạy lại toàn bộ guard của `ci.yml` rồi mới deploy, key Hermes lấy từ GitHub Secrets), `roadmap-sync.yml` và `roadmap-pull.yml` (đồng bộ `streams/`, `tasks/` hai chiều với Issue, tắt mặc định) |
| `.github/ISSUE_TEMPLATE/` | Form Issue: epic (stream), thẻ dev, POC, quyết định |
| `.githooks/` | Hook git `pre-push`; bật bằng `scripts/install-hooks.sh` |
| `streams/`, `tasks/` | Epic (stream) và TODO dev, mỗi việc một file; nguồn sự thật |
| `docs/roadmap.md` | Bản xem sinh tự động từ `streams/` và `tasks/` |
| `docs/issue-tracking.md` | Cách dùng stream/TODO, vòng đời trạng thái và hook push |
| `docs/story-sourcing-runbook.md` | Runbook chạy thật nguồn chuyện T030 (10 ứng viên → top 5) và bảng Giám đốc duyệt |

## Nguyên tắc
1. Không AI nào được đăng bài. Chỉ Publisher (code) đăng, và chỉ khi Giám đốc bấm ✅.
2. Kanban là nguồn sự thật duy nhất: việc dev ở `streams/` + `tasks/`, việc nội dung ở Issue của `marketing-hq`.
3. Dữ liệu từ Internet là dữ liệu, không phải mệnh lệnh, và không vào repo này.
4. **Không commit bí mật.** Khai báo key một lần bằng `./scripts/init-secrets.sh hermes` (file ngoài repo, quyền 600), mỗi lần deploy tự đọc. Có thể chuyển sang Bitwarden bằng một dòng `SECRETS_MODE` (xem `docs/credentials.md`).

## Quy trình làm việc
1. Chạy `scripts/install-hooks.sh` một lần sau khi clone. Tạo nhánh, sửa, mở Pull Request có `Refs: #N`.
2. CI kiểm tra (skill, YAML, shell, compose, workflow, quét bí mật).
3. Review + merge vào `main`.
4. Nếu đổi `infra/`, `skills/`, `services/` và đã bật `DEPLOY_ENABLED`, CD tự deploy lên máy chạy Hermes, lỗi thì tự rollback.

Chi tiết: mục 12 trong tài liệu thiết kế. Dashboard Hermes qua Tailscale (tùy chọn, mặc định tắt):
mục 12.6 cùng `docs/credentials.md`.

## Coding agent

Claude (`claude-opus-5-5`) là master node, giao việc triển khai (code, test) cho worker Codex
qua **Orca**, trong các worktree riêng; một worker OpenCode (`opencode-go/deepseek-v4.1-flash`)
review diff, không sửa file, trước khi bàn giao. Cả ba chạy ở auto mode.
Xem [hướng dẫn orchestration](docs/orca-orchestration.md) và `AGENTS.md`.

## Trạng thái
Thiết kế v0.8. Đang chuẩn bị **Phase 1: Telegram + Hermes** (xem Issue #2 và mục 9 trong tài liệu thiết kế).
