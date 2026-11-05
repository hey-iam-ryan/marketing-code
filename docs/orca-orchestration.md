# Orchestration bằng Orca cho marketing-code

Claude là master node điều phối coding agent để xây dựng repo qua Orca. Hermes tiếp tục
là Trưởng phòng marketing trong sản phẩm, theo `docs/design-phong-marketing-ai.md`.
Quy tắc đầy đủ nằm ở mục "Phối hợp coding agent" trong `AGENTS.md`; file này chỉ là
hướng dẫn thao tác nhanh.

| Vai trò | Agent | Model |
|---|---|---|
| Orchestrator (master node) | Claude | theo phiên Claude Code |
| Worker mặc định | `opencode` | `opencode-go/deepseek-v4.1-flash` |

`opencode2` KHÔNG hỗ trợ chọn model lúc khởi chạy, phải dùng `opencode`. Không tự đổi
agent/model khi gặp lỗi quyền truy cập hoặc hết quota; báo lỗi cụ thể và chờ quyết định.

## Giao việc

Tạo nhánh đúng quy ước `<type>/<short-description>` (xem `AGENTS.md`), rồi:

```sh
orca orchestration worker-start --spec "<task cụ thể, có tiêu chí hoàn thành>" \
  --worktree current \
  --agent opencode --model opencode-go/deepseek-v4.1-flash \
  --task-title "<tên ngắn>"
```

`--worktree current` là bắt buộc: chọn model cho `opencode` chỉ hoạt động trên worktree đã
tồn tại. Sau khi giao việc, kết thúc turn; Orca sẽ báo khi worker xong.

## Theo dõi và nhận kết quả

```sh
orca orchestration worker-show --dispatch <dispatch_id>
orca orchestration worker-read --dispatch <dispatch_id> --source auto
orca orchestration check --run <run_id>
```

Worker báo `succeeded` chưa đồng nghĩa đạt yêu cầu: đọc transcript và diff, chạy
`python3 scripts/check_repo.py` trước khi coi là xong. Quyền giao worker không kèm quyền
merge, deploy hoặc đăng nội dung.

## Khi không tạo worker

Việc nhỏ (sửa 1-2 dòng, chỉnh doc ngắn, câu hỏi đơn giản) làm trực tiếp.
