---
id: T059
title: "[Ryan] Nguồn xu hướng toàn cầu cho chọn chuyện"
stream: S2
issue: 290
status: cho-duyet
wait: []
---
## Mục tiêu và đầu ra
YouTube thịnh hành nhiều nước, Google Trends, Reddit, RSS báo; điểm xu hướng cộng vào xếp hạng; kiểm chứng 2 nguồn giữ nguyên. PR #280 đang sửa theo review.

## Tiêu chí nghiệm thu
- [x] Link trend không bao giờ được tính là nguồn kiểm chứng
- [x] Một nguồn lỗi không làm hỏng `stories`; tổng thời gian lấy trend có giới hạn
- [ ] Chạy thật `stories --limit 10 --top 5` trên server một lần

## Ghi chú
Chia việc theo `plans/261116-1101-living-marketing-department/team-split.md`.
