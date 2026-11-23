---
id: T074
title: "[Vuong] Mở rộng nguồn trend theo số đo và đề xuất thẻ từ bình luận của kênh"
stream: S2
issue: 376
status: cho-duyet
wait: [T059]
---
## Mục tiêu và đầu ra
Sau khi T059 xong (chạy thật `stories --limit 10 --top 5` trên server), đo ứng viên theo nguồn và nước bằng Server check `trends`, thêm nước/nguồn theo số đo (CA, AU, PH, SG; Wikipedia most-viewed; velocity), và mỗi tuần Analyst đề xuất tối đa 3 thẻ Triage từ bình luận trên video của chính kênh.

Chi tiết: `plans/261118-0946-english-ui-skills-trends-schedule/phase-04-global-trend-capture.md`.

## Tiêu chí nghiệm thu
- [x] Bước 1 đóng tiêu chí cuối của T059 (#290); không làm lại phần T059 đã có — T059 đóng ở #419 (`stories --limit 10 --top 5` chạy thật trên server, thoát 0)
- [x] Mỗi nguồn thêm kèm số đo trước và sau trong PR; có công tắc `STORY_TREND_*` — #404 thêm Server check `trends` (số đo trước), #411 thêm CA/AU/PH/SG và Wikipedia most-viewed, tắt Reddit theo mặc định, mỗi thay đổi có công tắc `STORY_TREND_*`; bảng trước/sau đăng trên #376 ngày 19/11
- [x] Bình luận đi qua bộ lọc injection/quarantine, không chép nguyên văn, không tên người bình luận; Giám đốc vẫn kéo thẻ sang Ready — `services/ops/analyst/comments.py` dùng `_quarantine_reason` của `planner/trends.py`, chỉ giữ chủ đề tối đa 8 từ / 60 ký tự, không đọc tên/kênh người bình luận; `services/kanban-mirror/mirror.py` chỉ tạo thẻ ở Triage; test `analyst/test_comments.py` và `CommentIdeasTest` trong `kanban-mirror/test_mirror.py`; mục "Ý tưởng thẻ từ bình luận" trong `services/ops/README.md`
- [x] Không cào TikTok/X; không thêm `web` toolset cho Hermes — không có nguồn TikTok/X trong `content/trends.py`; Hermes không có toolset `web`

## Ghi chú
Tuần làm việc 19–25/11/2026 theo `plans/261118-0946-english-ui-skills-trends-schedule/plan.md` (mục "Chia việc 1 tuần" và "Ranh giới file trong tuần").

Bước 3 tắt mặc định (`ANALYST_COMMENT_IDEAS_ENABLED`). Chưa chạy thật trên server: tài khoản YouTube đang bị khóa (403 `authenticatedUserAccountSuspended`), nên mới chứng minh bằng HTTP giả; khi đó tệp ý tưởng ghi `unavailable` và không tạo thẻ. Có thể cần cấp lại OAuth kèm scope `youtube.force-ssl` cho `commentThreads.list`.
