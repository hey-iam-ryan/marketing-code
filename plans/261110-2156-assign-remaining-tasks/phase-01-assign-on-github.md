---
phase: 1
title: "Ngày 0: PR #75, branch protection, assignee, luật duyệt"
status: pending
owner: hey-iam-ryan (quyết định, quyền admin) + Claude (thực hiện sau khi duyệt) + tranhau2005 (review)
---

# Phase 01 — Ngày 0

Mọi bước dưới đây là thao tác công khai trên GitHub: chỉ chạy sau khi Ryan duyệt plan.

## Việc cần làm

1. **tranhau2005 review PR #75** (T019 → `ready`, bỏ chờ T015). CI đã đạt. Merge sau khi có approve;
   tác giả (devops-king-max) không tự merge.
2. **Ryan bật branch protection cho `main`** (cần admin): yêu cầu 1 approve và CI đạt.
   Kiểm tra lại workflow bot (`roadmap-pull.yml`) vẫn mở PR được — bot không merge nên không bị chặn.
3. **Gán assignee:**

   ```sh
   gh issue edit 27 --add-assignee devops-king-max   # T019
   gh issue edit 29 --add-assignee devops-king-max   # T021
   gh issue edit 30 --add-assignee vuongnguyen-se    # T022
   gh issue edit 31 --add-assignee vuongnguyen-se    # T023
   gh issue edit 16 --add-assignee vuongnguyen-se    # T008
   gh issue edit 18 --add-assignee vuongnguyen-se    # T010
   gh issue edit 28 --add-assignee tranhau2005       # T020
   gh issue edit 32 --add-assignee tranhau2005       # T024
   # #6 (T004), #7 (T005) đã gán tranhau2005
   gh label edit nguoi:B --description "Vận hành kỹ thuật"
   ```

4. **Ryan chốt luật duyệt cho T021**, ghi vào comment Issue #29:
   - Ai bấm được: chỉ `TELEGRAM_OWNER_ID`, hay mọi ID trong `TELEGRAM_ALLOWED_USERS`.
   - Nút ở topic `#duyệt` của group (thiết kế mục 3) hay DM.
5. **Bổ sung tiêu chí nghiệm thu cho T004, T005** vào file task (nội dung ở phase 04), nhánh
   `docs/assign-remaining-tasks`, chạy `python3 scripts/roadmap.py render`, mở PR kèm thư mục plan này.

## Kiểm tra

- `python3 scripts/roadmap.py check`, `python3 scripts/check_repo.py`, `git diff --check`
- `gh issue list --state open --json number,assignees --jq '.[]|select(.number>=27 and .number<=32)'` — đủ assignee
- `gh api repos/hey-iam-ryan/marketing-code/branches/main/protection` trả về 200
