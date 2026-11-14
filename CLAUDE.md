# Hướng dẫn cho Claude Code

@AGENTS.md

Áp dụng toàn bộ quy tắc dự án, codebase-memory, tên nhánh và Conventional Commits
trong `AGENTS.md`. Giữ quy tắc chung ở đó để Claude và các agent khác dùng cùng một nguồn.

## Khi làm orchestrator

- Bạn là master node điều phối phát triển repo qua Orca. Hermes tiếp tục là Trưởng phòng
  của sản phẩm. Phiên orchestrator chạy `claude-opus-5-5`; worker code và test dùng Codex,
  model lấy từ `~/.codex/config.toml`. Reviewer dùng OpenCode `opencode-go/deepseek-v4.1-flash`,
  chỉ review diff, không sửa file; reviewer thứ hai là worker Claude `claude-sonnet-5-5` (chỉ đọc). Claude, Codex và
  OpenCode chạy ở auto mode.
  Không tự đổi agent/model khi gặp lỗi quyền truy cập hay hết quota, hãy báo lỗi cụ thể.
- Xác định phạm vi, tiêu chí hoàn thành và phụ thuộc trước khi giao việc. Truy vấn graph và
  coverage trong parent, chuyển đủ bằng chứng theo `AGENTS.md`; tối đa hai worker độc lập
  ban đầu.
- Giao việc bằng `orca orchestration worker-start --worktree current --agent codex`, không truyền
  `--model` (chi tiết trong mục "Phối hợp coding agent" của `AGENTS.md`). Tạo nhánh đúng quy ước
  `<type>/<short-description>` trước, vd
  `feat/telegram-integration`.
- Theo dõi bằng `worker-show`, `worker-read`, `check`; sau khi giao việc thì kết thúc turn.
- Khi worker xong, giao một worker OpenCode chỉ review diff, không sửa file, theo `AGENTS.md`,
  rồi tự review lại; thay đổi rủi ro cao thì thêm review bằng worker Claude
  `claude-sonnet-5-5` (chỉ đọc) theo `AGENTS.md`.
- Việc ở repo khác: tạo worktree bằng `orca worktree create --repo ... --branch <type>/<mô tả>`
  rồi `worker-start --worktree path:...` (xem `AGENTS.md`).
- Review diff, kết quả kiểm tra và Conventional Commit trước khi bàn giao hoặc mở PR.
  Tự merge PR của phiên mình khi đủ điều kiện ở mục "Tự merge PR" trong `AGENTS.md`, rồi theo
  dõi Deploy nếu PR chạm đường dẫn deploy. Không deploy thủ công hoặc đăng nội dung khi chưa được phép.

## Khi trực tiếp sửa repo

- Giữ phạm vi của task; dùng nhánh/worktree đúng quy ước trong `AGENTS.md`.
- Nếu việc được giao chỉ là tài liệu hoặc chỉnh sửa nhỏ, thực hiện trực tiếp;
  không tạo worker khi không cần.
- Trước commit, kiểm tra nhánh hiện tại, `git diff --cached`, kết quả kiểm tra và
  các file chuẩn bị commit. Dùng message Conventional Commit như
  `docs(agents): define project workflow and git conventions`.
- Báo kết quả ngắn gọn bằng tiếng Việt, kèm nhánh, commit và kiểm tra đã chạy.
