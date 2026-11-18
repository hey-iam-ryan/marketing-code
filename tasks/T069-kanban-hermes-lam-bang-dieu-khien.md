---
id: T069
title: "[Ryan] Kanban của Hermes làm bảng điều khiển luồng việc"
stream: S4
issue: 349
status: ready
wait: []
---
## Mục tiêu và đầu ra
Plan `plans/261117-1352-kanban-control-surface/`: tạo, khởi chạy và hủy video ngay trên board Phòng Marketing của
Hermes; Ops vẫn chạy dây chuyền, duyệt vẫn bằng nút Telegram.

## Tiêu chí nghiệm thu
- [ ] Thẻ người tạo ở Ready thành Issue `loai:noi-dung` `tt:ready` đúng một lần trong 1 phút
- [ ] Thẻ đó tự đổi cột/tiêu đề theo bước Dispatcher, không trùng thẻ
- [ ] Lưu trữ thẻ đóng Issue và dừng job
- [ ] Skill Hermes tạo thẻ trên board; D4, AGENTS, README cập nhật
- [ ] Chạy thật một video từ thẻ tạo trên board tới chờ duyệt gói
