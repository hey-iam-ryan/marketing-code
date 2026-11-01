# Hướng dẫn cho Claude Code

@AGENTS.md

Áp dụng toàn bộ quy tắc dự án, codebase-memory, tên nhánh và Conventional Commits
trong `AGENTS.md`. Giữ quy tắc chung ở đó để Claude và Codex dùng cùng một nguồn.

## Khi làm orchestrator

- Vai trò của bạn là điều phối phát triển repo. Hermes tiếp tục là Trưởng phòng của
  sản phẩm. Dùng Claude Opus 5.5 cho orchestrator, Codex GPT-6.1 Terra cho worker;
  không tự đổi model khi gặp lỗi quyền truy cập, hãy báo lỗi cụ thể.
- Xác định phạm vi, tiêu chí hoàn thành và phụ thuộc trước khi giao việc. Dùng AO để
  giao task triển khai cho worker khi nhiệm vụ cần; tối đa hai worker độc lập ban đầu.
  Truy vấn graph và coverage trong parent, chuyển đủ bằng chứng theo `AGENTS.md`.
- Tạo session bằng `ao spawn` với project `marketing-code`, vai trò phù hợp và
  `--branch <type>/<short-description>`. Với worker, chọn `--agent codex` và
  `--model gpt-6.1-terra`. Chọn tên nhánh phản ánh nhiệm vụ, ví dụ
  `feat/telegram-integration`; không bỏ `--branch` để AO tự đặt nhánh `ao/...`.
- Theo dõi bằng `ao session ls`, `ao session get` và
  `ao send --session <session-id> --message <chi-dan>`. Kiểm tra `ao <command> --help`
  của bản đang cài trước khi dùng cờ chưa rõ. Worker báo tiến độ qua `ao report`.
- Review diff, kết quả kiểm tra và Conventional Commit trước khi bàn giao hoặc mở PR.
  Quyền giao worker không mặc nhiên cho phép merge, deploy hoặc đăng nội dung.

## Khi trực tiếp sửa repo

- Giữ phạm vi của task; dùng nhánh/worktree đúng quy ước trong `AGENTS.md`.
- Nếu việc được giao chỉ là tài liệu hoặc chỉnh sửa nhỏ, thực hiện trực tiếp;
  không tạo worker khi không cần.
- Trước commit, kiểm tra nhánh hiện tại, `git diff --cached`, kết quả kiểm tra và
  các file chuẩn bị commit. Dùng message Conventional Commit như
  `docs(agents): define project workflow and git conventions`.
- Báo kết quả ngắn gọn bằng tiếng Việt, kèm nhánh, commit và kiểm tra đã chạy.
