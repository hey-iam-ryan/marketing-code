---
phase: 02
title: "Trỏ mọi thứ về marketing-code"
status: done
---

# Phase 02: Trỏ mọi thứ về `marketing-code`

## File (quét lại bằng `rg -n "marketing-hq"` trước khi sửa)

- Code và cấu hình: `services/ops/planner/settings.py`, `planner/github.py`, `planner/__main__.py`,
  `services/ops/dispatcher.py`, `services/ops/content/__main__.py`, `infra/docker-compose.yml`,
  `infra/settings.env.example`, `infra/settings.env.managed`, `scripts/check-deploy-config.sh`,
  `scripts/test-ops-preflight.sh`, `scripts/test_bible_single_source.py`
- Hermes: `skills/truong-phong/SKILL.md`, `mau-the-kanban.md`, `bang-giao-viec.md`, `nhat-ky-thoi-gian.md`,
  `xu-ly-su-co.md`
- Tài liệu: `AGENTS.md` (bảng trách nhiệm, mục "Ràng buộc của sản phẩm"), `docs/design-phong-marketing-ai.md`
  (D4 và mục 4.3, ghi lý do đổi), `docs/credentials.md` (token: chỉ Issues R/W trên `marketing-code`),
  `docs/issue-tracking.md`, `docs/dry-run-t019.md`, `services/ops/README.md`
- Không sửa lịch sử: `plans/`, file `tasks/` đã `xong` (chỉ sửa task đang mở nếu chúng chỉ dẫn sai repo).

## Việc

1. Giá trị mặc định của repo thẻ nội dung là `hey-iam-ryan/marketing-code` (hoặc lấy từ biến môi trường như hiện
   tại; không hardcode tên repo ở nhiều chỗ).
2. `AGENTS.md`: thẻ nội dung là Issue có `loai:noi-dung` trong repo này; dữ liệu Internet chỉ nằm trong Issue đó,
   không bao giờ vào file commit; `roadmap.py` không chạm thẻ nội dung.
3. D4: ghi quyết định mới (một repo, ngày 2026-11-15) và ba ranh giới ở `plan.md`; giữ dòng lịch sử 2 repo.
4. Test repo-wide: không còn chuỗi `marketing-hq` trong code, cấu hình, skill, `AGENTS.md` (trừ dòng lịch sử D4 và
   nhật ký).

## Kiểm tra

Như phase 01, cộng `python3 scripts/check_repo.py`, `git diff --check`, Docker Compose config với cấu hình giả nếu
CLI chạy được mà không mở app.

## Rollback

Revert PR và đặt lại Variable về `marketing-hq`.
