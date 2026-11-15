---
id: T044
title: "Nhân vật vẽ sẵn và hoạt hình Lottie trong kit video, chạy offline"
stream: S2
issue: 213
status: xong
wait: []
---
## Mục tiêu và đầu ra
Video T028 chỉ có thẻ chữ và đồ họa phẳng. Thêm nhân vật minh họa vẽ sẵn (người dạng phẳng, biểu cảm)
và hoạt hình Lottie vào kit HyperFrames để mỗi cảnh có "người kể" hoặc nhân vật phản ứng theo nhịp chuyện.
Tài nguyên đóng sẵn trong image video-factory, chạy khi container không có mạng, không tốn tiền.

## Tiêu chí nghiệm thu
- [x] Chọn thư viện có giấy phép cho dùng thương mại (ví dụ Open Peeps, Humaaans, unDraw, OpenMoji, file Lottie); đọc và ghi giấy phép từng nguồn trước khi đóng gói
- [x] Tài nguyên tải lúc build image, ghim phiên bản và sha256, kèm file giấy phép; không commit file nhị phân vào repo
- [x] Kit có mẫu cảnh dùng nhân vật (đổi màu theo Channel Bible); trình chạy Lottie đóng sẵn, `static_check` chỉ cho phép đúng file này và vẫn chặn script khác
- [x] Prompt `motion` biết chọn nhân vật/biểu cảm theo cảnh; `report.json` ghi nguồn và giấy phép từng tài nguyên dùng
- [x] Test cho `static_check`, kit và prompt; CI build image đạt
- [x] ~~Dựng lại kịch bản T028 trên server, Giám đốc thấy video có nhân vật minh họa~~ → chuyển sang T035 theo quyết định của Giám đốc ngày 2026-11-15

## Ghi chú
Quyết định của Giám đốc ngày 2026-11-14: thêm nhân vật vẽ sẵn và cả hình hoạt hình do AI tạo (T045).
Không dùng hình người trông như thật về người có thật.
- 2026-11-15: `docker build` local bằng đúng Dockerfile của CI đạt (checksum tài nguyên, runner
  nhúng animation, script build bị gỡ, runner qua `node --check`); GitHub Actions chưa chạy vì
  nhánh chưa mở PR. Việc dựng lại T028 trên server vẫn chờ.
