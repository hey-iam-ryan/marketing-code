# Orchestration bằng Orca cho marketing-code

Claude là master node điều phối coding agent để xây dựng repo qua Orca. Hermes tiếp tục
là Trưởng phòng marketing trong sản phẩm, theo `docs/design-phong-marketing-ai.md`.
Quy tắc đầy đủ nằm ở mục "Phối hợp coding agent" trong `AGENTS.md`; file này chỉ là
hướng dẫn thao tác nhanh.

| Vai trò | Agent | Model / chế độ |
|---|---|---|
| Orchestrator (master node) | Claude (`claude`) | `claude-opus-5-5` |
| Worker | Codex (`codex`) | `gpt-6.1-terra`, effort `xhigh` |
| Reviewer | `kiro-cli` (terminal Orca) | `--model auto` |

Cả ba chạy ở auto mode. Bật auto mode cho Claude và Codex trong Settings > Agents của Orca
desktop (cài đặt theo máy chủ Orca, không commit vào repo); `kiro-cli` dùng
`--trust-all-tools` và cần `kiro-cli login` một lần trên server. Không tự đổi agent/model
khi gặp lỗi quyền truy cập hoặc hết quota; báo lỗi cụ thể và chờ quyết định.

## Giao việc

Tạo nhánh đúng quy ước `<type>/<short-description>` (xem `AGENTS.md`), rồi:

```sh
orca orchestration worker-start --spec "<task cụ thể, có tiêu chí hoàn thành>" \
  --worktree current \
  --agent codex --model gpt-6.1-terra --effort xhigh \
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

## Review bằng kiro-cli

Khi worker xong, chạy reviewer trên cùng worktree, rồi Claude đọc kết quả và review lại:

```sh
orca terminal create --worktree current --title "kiro-review" \
  --command "kiro-cli chat --trust-all-tools --model auto --no-interactive \
  'Review the diff of this branch against origin/main for bugs, regressions and AGENTS.md violations. Report findings only; do not edit files.'"
```

## Khi không tạo worker

Việc nhỏ (sửa 1-2 dòng, chỉnh doc ngắn, câu hỏi đơn giản) làm trực tiếp.
