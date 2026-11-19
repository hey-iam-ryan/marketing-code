---
id: T072
title: "[Ryan] Prompt làm video bằng tiếng Anh, lời kể tiếng Việt, hook theo playbook và công cụ revise_script"
stream: S2
issue: 374
status: dang-lam
wait: []
---
## Mục tiêu và đầu ra
Chuyển system prompt của Copywriter, caption, Motion Designer, Kiểm frame, Đạo diễn dựng, scoring sang tiếng Anh với khối ràng buộc đầu ra tiếng Việt; thêm quy tắc hook/twist/tiêu đề từ hook playbook (00b); ghi `prompt_version` vào manifest gói; thêm công cụ MCP `revise_script(content_id, note)` dùng lại đường gửi nháp.

Chi tiết: `plans/261118-0946-english-ui-skills-trends-schedule/phase-02-english-prompts-vietnamese-output.md`.

## Tiêu chí nghiệm thu
- [x] Mọi system prompt trong `services/ops/content/` có khối ràng buộc tiếng Việt; test chặn đầu ra tiếng Anh
- [x] A/B dry-run 5 brief: tỉ lệ qua cổng không thấp hơn prompt cũ; Giám đốc chọn bản mới ở ≥ 3/5 cặp chấm mù
- [x] `prompt_version` có trong manifest gói (không sửa `package.py`); tên trường báo Vuong cho T079
- [ ] `revise_script` chỉ cho kịch bản đang chờ duyệt, trần 3 lần/ngày, qua Brand Guard, không sửa `approvals.py`, không gọi Publisher; có review Claude Sonnet
- [x] `analyst/proposals.py` không thuộc task này (Vuong)

## Ghi chú
Tuần làm việc 19–25/11/2026 theo `plans/261118-0946-english-ui-skills-trends-schedule/plan.md` (mục "Chia việc 1 tuần" và "Ranh giới file trong tuần").
