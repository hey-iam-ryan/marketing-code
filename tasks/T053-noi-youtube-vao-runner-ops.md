---
id: T053
title: "Nối YouTube vào runner Ops để đăng gói video đã duyệt"
stream: S4
issue: 274
status: xong
wait: [T014, T038]
---
## Mục tiêu và đầu ra
`services/ops/runner.py` chỉ gắn binding Telegram Channel (T038); client `YoutubeChannel` (T014) có sẵn nhưng không được khởi tạo ở đâu, nên gói có đích `youtube-*` được duyệt mà không bao giờ đăng. Gắn YouTube làm nền tảng thứ hai: đọc video, tiêu đề, mô tả từ gói, nhãn AI từ manifest, tự làm mới access token OAuth, mặc định `unlisted`/`private`, không bao giờ `public` nếu chưa bật rõ ràng.

## Tiêu chí nghiệm thu
- [x] Đủ `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN` và hàng đợi cho `YOUTUBE_TARGET` trong `APPROVAL_TARGET_QUEUES` thì `runner.main` gắn binding YouTube cạnh Telegram; thiếu thì log một dòng nêu tên biến, Ops vẫn chạy
- [x] Video, tiêu đề, mô tả đọc từ `video.mp4` và `captions/youtube.txt` của gói, chống symlink/thoát kho; nhãn AI lấy từ `manifest.ai_disclosure`
- [x] Access token làm mới bằng refresh token, cache tới gần hết hạn; lỗi làm mới là lỗi tạm, không lộ token ra log
- [x] `YOUTUBE_PRIVACY_STATUS` mặc định `private`; `public` bị từ chối khi chưa có `YOUTUBE_ALLOW_PUBLIC=1`
- [x] Mẫu cấu hình và compose khai tên biến mới; test phủ các nhánh trên
