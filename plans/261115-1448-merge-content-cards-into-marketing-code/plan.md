---
title: "Bỏ marketing-hq: thẻ nội dung về marketing-code"
description: "Một repo duy nhất cho thẻ nội dung và việc dev; Dispatcher, Planner, Hermes đọc thẻ nội dung ở marketing-code; archive marketing-hq"
status: completed
priority: P1
effort: "~1–1,5 ngày code + 1 lần chuyển thẻ trên GitHub"
branch: refactor/content-cards-in-marketing-code
tags: [ops, dispatcher, planner, hermes, kanban, d4]
blockedBy: []
blocks: [T019, T035, T036]
created: 2026-11-15
---

# Bỏ marketing-hq: thẻ nội dung về marketing-code

## Quyết định (Giám đốc, 2026-11-15)

Bỏ repo `hey-iam-ryan/marketing-hq`. Thẻ nội dung (mỗi video một Issue) chuyển sang Issue của
`hey-iam-ryan/marketing-code`. Lý do: Giám đốc không muốn theo dõi hai nơi. Thay đổi quyết định D4 (2 repo).

Đánh đổi đã nêu với Giám đốc trước khi chốt: dữ liệu lấy từ Internet sẽ nằm trong Issue của repo code, và token
đọc/ghi thẻ nội dung có quyền Issues trên repo code. Giữ an toàn bằng ba ranh giới bên dưới.

## Ranh giới giữ nguyên sau khi gộp

1. **Dữ liệu Internet chỉ nằm trong Issue thẻ nội dung**, không bao giờ vào file được commit (giữ quy tắc
   `AGENTS.md`, chỉ đổi chữ "repo" thành "file trong repo").
2. **Thẻ nội dung tách khỏi việc dev bằng label `loai:noi-dung`.** Thẻ dev đã dùng `tt:*` (chiếu từ `tasks/`), nên
   Dispatcher/Planner/`cards` **chỉ đọc thẻ có cả `loai:noi-dung`**; `roadmap.py` không bao giờ chạm thẻ có label này.
3. **Token thẻ nội dung (`PLANNER_GITHUB_TOKEN`) chỉ có Issues: Read and write** trên `marketing-code`, không có
   Contents, nên không sửa được code dù token lộ.

## Rủi ro chính

| Rủi ro | Hậu quả | Chặn bằng |
|---|---|---|
| Dispatcher lấy nhầm thẻ dev `tt:ready` (vd T019) | Viết kịch bản cho thẻ dev | Bộ lọc bắt buộc `loai:noi-dung`; test thẻ dev không bao giờ được chọn |
| `roadmap.py sync/pull` đổi label thẻ nội dung | Mất trạng thái thẻ nội dung | `roadmap.py` bỏ qua Issue có `loai:noi-dung`; test |
| Chuyển Issue làm mất label hoặc số | Thẻ #4 `tt:ready` mất trạng thái | Tạo label đích trước; `gh issue transfer`; kiểm sau chuyển |
| Server còn trỏ `marketing-hq` sau deploy | Dispatcher không thấy thẻ | Đổi Variable cùng PR deploy; `check-deploy-config.sh`; Server check |

## Phase

| # | Phase | Trạng thái |
|---|---|---|
| 01 | [Tách thẻ nội dung bằng `loai:noi-dung`](phase-01-content-label-guard.md) | xong 2026-11-15 |
| 02 | [Trỏ mọi thứ về `marketing-code`](phase-02-point-to-marketing-code.md) | xong 2026-11-15 |
| 03 | [Chuyển thẻ, đổi Variable, archive `marketing-hq`](phase-03-migrate-and-archive.md) | xong 2026-11-16 |

Phase 01 và 02 cùng một PR code (worker OpenCode, TDD). Phase 03 chạy sau khi PR merge và deploy.

## Tiêu chí hoàn thành

- [ ] Dispatcher, Planner, `content cards`, Hermes đọc/ghi thẻ nội dung ở `marketing-code`; không còn tham chiếu
  `marketing-hq` trong code, cấu hình, skill (trừ lịch sử trong `plans/`, `tasks/` đã xong và nhật ký thay đổi)
- [ ] Thẻ dev có `tt:ready` không bao giờ được Dispatcher chọn; `roadmap.py` không đổi thẻ nội dung (test)
- [ ] 3 thẻ đang mở (#1, #3, #4) đã sang `marketing-code`, giữ label và nội dung, có `loai:noi-dung`
- [ ] Variable `DISPATCHER_GITHUB_REPO`, `PLANNER_REPO` = `hey-iam-ryan/marketing-code`; token mới chỉ quyền Issues
- [ ] D4 trong `docs/design-phong-marketing-ai.md`, `AGENTS.md`, `docs/credentials.md`, `docs/issue-tracking.md` ghi
  quyết định mới
- [ ] `marketing-hq` được **archive** (không xóa), README trỏ sang `marketing-code`
- [ ] Unittest `services/ops`, `scripts` đạt; `check_repo.py`, `roadmap.py check` đạt; Server check sau deploy đạt

## Ngoài phạm vi

- Xóa repo `marketing-hq` (chỉ archive, có thể mở lại).
- Đổi cấu trúc thẻ (brief YAML, label `nv:*`, `kenh:*`, `tt:*` giữ nguyên).
- Bật lại GitHub Project.
