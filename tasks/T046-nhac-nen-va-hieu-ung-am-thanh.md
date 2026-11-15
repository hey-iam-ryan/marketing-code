---
id: T046
title: "Nhạc nền và hiệu ứng âm thanh có giấy phép trong video"
stream: S2
issue: 215
status: ready
wait: []
---
## Mục tiêu và đầu ra
Video T028 chỉ có giọng đọc. Thêm nhạc nền và hiệu ứng âm thanh (whoosh, pop, nhấn) có giấy phép,
trộn bằng ffmpeg trong video-factory: nhạc tự nhỏ đi khi có lời đọc, hiệu ứng đặt tại mốc chuyển cảnh.

## Tiêu chí nghiệm thu
- [ ] Thư viện âm thanh nằm ngoài repo, mount chỉ đọc từ server; mỗi file có nguồn và giấy phép trong một manifest
- [ ] Worker chọn nhạc theo cảm xúc của kịch bản và đặt hiệu ứng tại mốc cảnh; trộn có ducking, không làm méo giọng
- [ ] Thiếu thư viện thì vẫn dựng như cũ và ghi cảnh báo, không lỗi
- [ ] `report.json` ghi nguồn và giấy phép từng file âm thanh dùng
- [ ] Test với file âm thanh giả nhỏ; thời gian dựng vẫn trong giới hạn 15 phút
- [ ] Dựng lại kịch bản T028 trên server, Giám đốc nghe thấy nhạc nền và hiệu ứng

## Ghi chú
Không commit file âm thanh. Người tải thư viện (khoảng 10 bản nhạc, 20 hiệu ứng) từ nguồn free có giấy phép rõ.
