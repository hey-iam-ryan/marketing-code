---
phase: 01
title: "Tách thẻ nội dung bằng label loai:noi-dung"
status: done
---

# Phase 01: Tách thẻ nội dung bằng `loai:noi-dung`

## Vì sao

Sau khi gộp, thẻ dev (chiếu từ `tasks/` bởi `scripts/roadmap.py`) và thẻ nội dung cùng dùng `tt:*` trong một repo.
Hiện `marketing-code` đã có `tt:ready` trên thẻ dev (T019). Không có ranh giới thì Dispatcher sẽ viết kịch bản cho
thẻ dev, còn `roadmap.py` sẽ ghi đè trạng thái thẻ nội dung.

## File

- `services/ops/dispatcher.py` (~2544–2570 đọc thẻ `tt:ready` qua `planner.github.list_issues_by_label`)
- `services/ops/planner/github.py`, `planner/__main__.py`, `planner/cards.py` (tạo thẻ: thêm `loai:noi-dung`)
- `services/ops/content/cards.py`, `content/__main__.py` (`cards --apply`, cấp `content_id` theo thẻ đã có)
- `scripts/roadmap.py` (sync/pull/create-issues bỏ qua Issue có `loai:noi-dung`)
- Test tương ứng: `services/ops/test_dispatcher.py`, `planner/test_*.py`, `content/test_cards.py`, `scripts/test_*.py`

## Việc (TDD, test đỏ trước)

1. Hằng `CONTENT_LABEL = "loai:noi-dung"` ở một chỗ dùng chung (module planner), không chép tay.
2. Dispatcher chỉ chọn Issue có **cả** `tt:ready` và `CONTENT_LABEL`. Test: thẻ dev `tt:ready` không có label này
   không bao giờ được tạo job.
3. Planner và `cards --apply` luôn gắn `CONTENT_LABEL` khi tạo thẻ; cấp `content_id` chỉ quét thẻ có label này.
4. `roadmap.py`: mọi lệnh ghi (sync, pull, create-issues) bỏ qua Issue có `CONTENT_LABEL`; `check` báo lỗi nếu một
   file `tasks/` trỏ tới Issue có label này. Test.
5. Hermes/skill: `mau-the-kanban.md`, `bang-giao-viec.md` ghi rằng thẻ nội dung phải có `loai:noi-dung`.

## Kiểm tra

`uv run -q --python 3.12 --no-project --with pyyaml python -m unittest discover -s services/ops -p 'test_*.py'`,
cùng lệnh cho `scripts`; `python3 scripts/roadmap.py check`; `bash scripts/test-pre-push.sh`,
`bash scripts/test-roadmap-pr.sh` (vì sửa `roadmap.py`).

## Rollback

Revert PR; thẻ nội dung vẫn ở `marketing-hq` nếu phase 03 chưa chạy.
