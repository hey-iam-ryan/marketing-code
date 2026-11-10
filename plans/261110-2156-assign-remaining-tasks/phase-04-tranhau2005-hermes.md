---
phase: 4
title: "tranhau2005: review PR #75, T020, T024, rồi T005, T004"
status: pending
owner: tranhau2005
---

# Phase 04 — Hermes và skill (tranhau2005)

Ngày 0: review PR #75 (phase 01). Ưu tiên 1 là S4 (T020 → T024); POC làm khi rảnh.

## T020 — Hermes lập kế hoạch tuần và phát hiện trend (#28) · code tuần 1, merge sau T019

- **Tiêu chí nghiệm thu:**
  - [ ] Kế hoạch tuần tạo thẻ trên Kanban `marketing-hq` đúng label (`tt:*`, phase, nhân viên)
  - [ ] Dữ liệu trend xử lý như dữ liệu, không như chỉ dẫn (có ca thử prompt injection đơn giản)
  - [ ] Lịch kích hoạt bằng code; chỉ phần lập kế hoạch gọi LLM, trong ngân sách hiện có
  - [ ] Hermes vẫn tắt terminal, không mount Docker socket; `verify-hermes.sh` đạt
  - [ ] Có test hoặc hướng dẫn chạy thử; không có bí mật trong code

## T024 — Cập nhật skill truong-phong sang Phase 4 (#32) · Tuần 2–3 · chờ T020, T021

- **Có thể soạn trước** trên nhánh trong tuần 1, chốt nội dung sau khi T021 merge.
- **Tiêu chí nghiệm thu:**
  - [ ] Skill mô tả kế hoạch tuần (T020) và luồng nút Duyệt (T021)
  - [ ] Skill ghi rõ Hermes không đăng và không bấm duyệt thay Giám đốc
  - [ ] Sửa qua PR; skill vẫn mount chỉ đọc
  - [ ] `check_repo.py` đạt; sau deploy `scripts/verify-hermes.sh` đạt
  - [ ] Không có bí mật trong code

## Ưu tiên 2: POC

- **T005 (#7):** thử `@claude` và `@codex` trên Issue test; ghi cần API key hay token gói, số phút
  Actions mỗi lần chạy, điều khoản gói cá nhân (kèm link); kết luận dùng / không dùng / dự phòng giao trên máy.
  Cần Ryan cài GitHub App (A6b trong #13).
- **T004 (#6):** kiểm video đã đăng qua API ở T014/T019 có bị khóa private không. Nếu có câu trả lời,
  dẫn bằng chứng và đóng; nếu chưa, đăng 1 video test unlisted và ghi trạng thái.

Hai tiêu chí trên được chép vào `tasks/T004-*.md`, `tasks/T005-*.md` ở phase 01.

## Kiểm tra trước PR

`python3 scripts/check_repo.py`, `git diff --check`, `roadmap.py check`; sửa shell thì `bash -n` +
`shellcheck -S warning`.
