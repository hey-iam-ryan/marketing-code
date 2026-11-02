# Agent Orchestrator cho marketing-code

AO điều phối coding agent để xây dựng repo. Hermes tiếp tục là Trưởng phòng marketing
trong sản phẩm, theo `docs/design-phong-marketing-ai.md`.

| Vai trò | Harness | Model |
|---|---|---|
| Orchestrator | `claude-code` | `claude-opus-5-5` |
| Worker | `codex` | `gpt-6.1-terra` |

Mỗi session có Git worktree riêng, base branch `main`, prefix `mkt`. Hai vai trò dùng
permission mode `default`. Worker có thể cần duyệt thao tác trong giao diện AO.
Orchestrator được hướng dẫn dùng tối đa hai worker ban đầu; đây là chỉ dẫn cho agent,
không phải giới hạn cứng của daemon.

## Cài đặt trên máy

Cần AO desktop/Go CLI, Claude Code đã đăng nhập, Codex CLI >= 0.159.0 đã đăng nhập,
Python 3 và Git. Linux dùng tmux (AO có thể cung cấp bản bundled). GitHub CLI cần
đăng nhập nếu muốn tạo PR hoặc đọc issue private. Không lưu token trong config repo.

```bash
ao start
ao status
ao agent ls --refresh
# Nếu chưa đăng nhập: claude auth login; codex login; gh auth login

# Xem chính xác cấu hình sẽ áp dụng, rồi đăng ký project:
python3 scripts/setup-orchestrator.py
python3 scripts/setup-orchestrator.py --apply
ao project get marketing-code --json
```

AO bản hiện tại lưu project config trong `~/.ao/data/ao.db`, không tự đọc
`agent-orchestrator.yaml`. `.orchestrator/project.json` là template do script nạp;
hai file rules được đưa trực tiếp vào config, nên session mới nhận được chỉ dẫn ngay
cả trước khi các file này được commit. Các file code/tài liệu mới vẫn cần commit để
worktree mới có chúng.

Script chỉ khởi tạo project vừa tạo trong cùng lần chạy hoặc xác nhận config đã khớp. Nếu project đã có
config khác, cập nhật bằng Project Settings để giữ nguyên các trường khác và effort:
`ao project set-config` thay toàn bộ config, CLI bỏ các effort hiện có. Sau khi sửa
template/rules, dùng bản preview để cập nhật trong Project Settings. Không cần API key
riêng nếu các CLI đã đăng nhập bằng tài khoản có quyền dùng model tương ứng.

## Bắt đầu làm việc

Trong AO desktop, chọn project **Marketing Code**, tạo session **Orchestrator** và
giao yêu cầu. Hoặc chạy:

```bash
ao spawn --project marketing-code --kind orchestrator --mode chat \
  --branch chore/marketing-orchestrator \
  --name marketing-orchestrator \
  --prompt 'Đọc tài liệu repo, tóm tắt trạng thái và chờ tôi giao nhiệm vụ triển khai.'

ao orchestrator ls
ao session ls
```

Orchestrator mới sẽ dùng Opus 5.5 từ project config. Khi giao việc triển khai,
orchestrator tạo worker Codex Terra, review thay đổi và kiểm tra CI. Có thể tạo worker
trực tiếp, thí dụ:

```bash
ao spawn --project marketing-code --kind worker --mode chat \
  --branch docs/review-phase-1 \
  --name review-phase-1 \
  --prompt 'Đọc README và thiết kế Phase 1; báo các bước còn thiếu, chưa sửa file.'
```

Project mặc định đã chọn Codex và Terra; `--agent`/`--model` chỉ cần khi muốn override.
Thay đổi config chỉ áp dụng cho session mới. Dùng `ao send --session <session-id> --message <message>` để
gửi chỉ dẫn tiếp theo; xem `ao report --help` cho báo cáo worker.

## Kiểm tra và xử lý lỗi

- `ao status` phải báo daemon hoạt động; mở AO desktop bằng `ao start` nếu đang dừng.
- `ao agent ls --refresh` kiểm tra cài đặt/auth; spawn mới kiểm chứng quyền truy cập model.
- Nếu Chat không kết nối được, thử tạo session mới với `--mode tui` và kiểm tra login.
- Nếu báo thiếu quyền model, kiểm tra tài khoản trong `claude`/`codex`; không tự đổi model.
- `gh auth status` kiểm tra quyền GitHub; `ao doctor` kiểm tra môi trường chung.
- Worker chỉ nên dùng graph đúng checkout. Nếu MCP không có hoặc index thiếu `docs/`,
  `scripts/`, đọc source trực tiếp và báo giới hạn; hướng dẫn nằm trong `AGENTS.md`.

Nguồn: [AO project configuration](https://docs.orchestrator.inc/configuration/projects/),
[AO CLI](https://docs.orchestrator.inc/cli/),
[Claude Opus 5.5](https://platform.claude.com/docs/en/models/opus-5-5/overview),
[Codex models và Terra CLI](https://learn.chatgpt.com/docs/models?surface=cli).
