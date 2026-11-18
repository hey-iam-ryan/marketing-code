---
id: T079
title: "[Vuong] Số liệu nền view và 3 dòng view trên thẻ ghim Kanban"
stream: S2
issue: 381
status: ready
wait: []
---
## Mục tiêu và đầu ra
Chụp số liệu nền của mọi video đã đăng (views 48 giờ, tỉ lệ xem trung bình, thời lượng xem, quốc gia; "viewed vs swiped" ghi tay từ Studio), thêm 3 dòng view tiếng Anh vào thẻ ghim "📊 Nút thắt 7 ngày", và đọc `prompt_version` để tách nhóm khi so sánh.

Chi tiết: `plans/261118-0946-english-ui-skills-trends-schedule/phase-00-baseline-metrics.md`.

## Tiêu chí nghiệm thu
- [ ] Báo cáo nền trong `plans/reports/` ghi rõ số video; so sánh chỉ kết luận khi mỗi nhóm ≥ 10 video
- [ ] Kiểm thẻ ghim còn tồn tại trước khi làm; số liệu qua `reports.py` → `kanban-bottleneck.json` → mirror
- [ ] Prompt `analyst/proposals.py` sang tiếng Anh cùng khối ràng buộc (không nằm trong T072)

## Ghi chú
Tuần làm việc 19–25/11/2026 theo `plans/261118-0946-english-ui-skills-trends-schedule/plan.md` (mục "Chia việc 1 tuần" và "Ranh giới file trong tuần").
