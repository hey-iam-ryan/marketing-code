---
phase: 03
title: "Tài liệu, task và chạy thật"
status: completed
risk: low
---

# Phase 03: tài liệu, task T081 và một lượt chạy thật

## File được sửa
- `docs/story-sourcing-runbook.md`: mục "Nguồn mặc định", phần đối chiếu (GDELT, thứ tự, cảnh báo), biến mới
- `services/ops/README.md`: phần nguồn chuyện
- `infra/settings.env.example`: `STORY_RSS_FEEDS` (trống, dùng danh mục), `STORY_GDELT_ENABLED=1`, `STORY_FEED_BUDGET_SECONDS=90`
- `tasks/T081-da-dang-nguon-chuyen-uy-tin.md` (mới, không có `issue:`), rồi chạy `python3 scripts/roadmap.py render`
- `docs/roadmap.md` (sinh tự động)

## Yêu cầu
- Tài liệu chỉ mô tả hành vi đã có trong code; trỏ tới `content/sources.py` cho danh mục feed thay vì chép lại cả danh sách.
- Task T081: stream S2, `status: dang-lam` khi mở PR (hoặc theo quy ước trong `docs/issue-tracking.md`); tiêu chí lấy từ `plan.md`.
- Không chạy deploy hoặc gửi thông báo thật.

## Chạy thật (master, Giám đốc đã cho phép 2026-11-19; không giao worker)
Trên server, chạy `python3 -m content stories --limit 10 --top 5 --json` một lần trước khi merge (bản `main`)
và một lần sau khi deploy (bản mới). Ghi vào Issue T081: số ứng viên theo tên miền và nhóm, số ứng viên Wikipedia, số chuyện
qua kiểm chứng, số request GDELT/OpenRouter, các cảnh báo. Không ghi bí mật hay nội dung thô của bài.

## Tiêu chí nghiệm thu
- [x] `python3 scripts/roadmap.py check`, `python3 scripts/check_repo.py`, `git diff --check` đạt.
- [x] Runbook nêu đúng thứ tự đối chiếu và công tắc `STORY_GDELT_ENABLED`.
- [x] Issue T081 có số đo trước và sau.

## Kết quả chạy thật (Issue #418)

- Trước khi đổi (`f63161b`, run 44494973009): thoát 0; top 5 có 2 Wikipedia/5.
- Sau deploy PR #417 (`a948d41`, run 44498839895): thoát 0; top 5 **0 Wikipedia**, 4 nhóm nguồn.
- Sau deploy PR #430 (`44587401414`): thoát 0 sau 232 s; bỏ 4/10; top 5 có 1 Wikipedia/5
  (20%, đúng mục tiêu "khoảng 20%") và các nguồn nasa.gov, livescience.com,
  theconversation.com, npr.org.
- Bản đang chạy `1ca1b5c` (run 44873796858, 2026-11-21 06:08 UTC): thoát 0 sau 240 s; 10 ứng viên,
  bỏ 6, còn 4 qua kiểm chứng; nguồn popsci.com, theguardian.com, thanhnien.vn, aljazeera.com;
  **0 Wikipedia**, 4 tên miền.

PR đóng T081 chỉ ghi lại bằng chứng; không đổi code và không deploy.

## Kiểm tra
```sh
python3 scripts/roadmap.py render && python3 scripts/roadmap.py check
python3 scripts/check_repo.py && git diff --check
```
