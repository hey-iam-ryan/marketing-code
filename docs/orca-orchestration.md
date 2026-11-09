# Orchestration bằng Orca cho marketing-code

Claude là master node điều phối coding agent để xây dựng repo qua Orca. Hermes tiếp tục
là Trưởng phòng marketing trong sản phẩm, theo `docs/design-phong-marketing-ai.md`.
Quy tắc đầy đủ nằm ở mục "Phối hợp coding agent" trong `AGENTS.md`; file này chỉ là
hướng dẫn thao tác nhanh.

| Vai trò | Agent | Model / chế độ |
|---|---|---|
| Orchestrator (master node) | Claude (`claude`) | `claude-opus-5-5` |
| Worker | OpenCode (`opencode`) | `opencode-go/deepseek-v4.1-flash` |
| Reviewer | OpenCode (`opencode`) | `opencode-go/deepseek-v4.1-flash` |

Cả ba chạy ở auto mode, bật cho Claude và OpenCode trong Settings > Agents của Orca desktop
(cài đặt theo máy chủ Orca, không commit vào repo). Không tự đổi agent/model
khi gặp lỗi quyền truy cập hoặc hết quota; báo lỗi cụ thể và chờ quyết định.

## Giao việc

Tạo nhánh đúng quy ước `<type>/<short-description>` (xem `AGENTS.md`), rồi:

```sh
orca orchestration worker-start --spec "<task cụ thể, có tiêu chí hoàn thành>" \
  --worktree current \
  --agent opencode --model opencode-go/deepseek-v4.1-flash \
  --task-title "<tên ngắn>"
```

Dùng `--worktree current` để worker làm trên nhánh đã đặt tên đúng quy ước. Sau khi giao việc, kết thúc turn; Orca sẽ báo khi worker xong.

## Theo dõi và nhận kết quả

```sh
orca orchestration worker-show --dispatch <dispatch_id>
orca orchestration worker-read --dispatch <dispatch_id> --source auto
orca orchestration check --run <run_id>
```

Worker báo `succeeded` chưa đồng nghĩa đạt yêu cầu: đọc transcript và diff, chạy
`python3 scripts/check_repo.py` trước khi coi là xong. Auto mode và quyền giao worker không
kèm quyền merge, deploy hoặc đăng nội dung.

## Review và giao việc sang repo khác

Khi worker xong, giao một worker OpenCode khác review trên cùng worktree (dùng `current`
hoặc `path:` của worktree đó), rồi Claude đọc kết quả và review lần cuối:

```sh
orca orchestration worker-start --worktree current \
  --agent opencode --model opencode-go/deepseek-v4.1-flash \
  --task-title "review <tên ngắn>" \
  --spec "Review the diff of this branch against origin/main for bugs, regressions and AGENTS.md violations. Report findings with file:line; do not edit files."
```

Giao việc sang repo khác đã đăng ký trong Orca (`orca repo list`): tạo worktree với nhánh
đúng quy ước, rồi giao worker vào đúng path đó. Không dùng `--worktree new-top-level` vì
Orca tự đặt tên nhánh không theo quy ước.

```sh
orca worktree create --repo name:dmp-api --name feat-driver-search \
  --branch feat/driver-search --base-branch origin/main --json
orca orchestration worker-start \
  --worktree path:/home/haukun/orca/workspaces/dmp-api/feat-driver-search \
  --agent opencode --model opencode-go/deepseek-v4.1-flash \
  --task-title "driver search API" \
  --spec "<task, file phụ trách, tiêu chí hoàn thành, kiểm tra cần chạy>"
```

Worker ở repo khác đọc `AGENTS.md` của repo đó. Việc chạm nhiều repo thì chia mỗi repo một
worker, nêu hợp đồng chung (API, event, schema) trong spec và dùng `--deps '["<task_id>"]'`
khi worker sau cần kết quả của worker trước.

## Khi không tạo worker

Việc nhỏ (sửa 1-2 dòng, chỉnh doc ngắn, câu hỏi đơn giản) làm trực tiếp.
