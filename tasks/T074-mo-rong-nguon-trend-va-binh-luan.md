---
id: T074
title: "[Vuong] Mở rộng nguồn trend theo số đo và đề xuất thẻ từ bình luận của kênh"
stream: S2
issue: 376
status: inbox
wait: [T059]
---
## Mục tiêu và đầu ra
Sau khi T059 xong (chạy thật `stories --limit 10 --top 5` trên server), đo ứng viên theo nguồn và nước bằng Server check `trends`, thêm nước/nguồn theo số đo (CA, AU, PH, SG; Wikipedia most-viewed; velocity), và mỗi tuần Analyst đề xuất tối đa 3 thẻ Triage từ bình luận trên video của chính kênh.

Chi tiết: `plans/261118-0946-english-ui-skills-trends-schedule/phase-04-global-trend-capture.md`.

## Tiêu chí nghiệm thu
- [ ] Bước 1 đóng tiêu chí cuối của T059 (#290); không làm lại phần T059 đã có
- [ ] Mỗi nguồn thêm kèm số đo trước và sau trong PR; có công tắc `STORY_TREND_*`
- [ ] Bình luận đi qua bộ lọc injection/quarantine, không chép nguyên văn, không tên người bình luận; Giám đốc vẫn kéo thẻ sang Ready
- [ ] Không cào TikTok/X; không thêm `web` toolset cho Hermes

## Ghi chú
Tuần làm việc 19–25/11/2026 theo `plans/261118-0946-english-ui-skills-trends-schedule/plan.md` (mục "Chia việc 1 tuần" và "Ranh giới file trong tuần").
