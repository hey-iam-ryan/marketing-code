---
phase: 03
title: "Tài liệu, task và chạy thật"
status: in-progress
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
- [ ] `python3 scripts/roadmap.py check`, `python3 scripts/check_repo.py`, `git diff --check` đạt.
- [ ] Runbook nêu đúng thứ tự đối chiếu và công tắc `STORY_GDELT_ENABLED`.
- [ ] Issue T081 có số đo trước và sau.

## Kiểm tra
```sh
python3 scripts/roadmap.py render && python3 scripts/roadmap.py check
python3 scripts/check_repo.py && git diff --check
```
