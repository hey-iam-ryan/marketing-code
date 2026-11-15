---
id: T027
title: "Điền Channel Bible VN cho kênh kể chuyện"
stream: S2
issue: 82
status: cho-duyet
wait: [T026]
---
## Mục tiêu và đầu ra
Điền `templates/channel-bible.md` bản VN cho "Biết Thêm": định vị, nhân vật, giọng văn, trụ cột, ≥ 5 khung kể chuyện, mục định kỳ, nhận diện (màu, font đủ dấu), điều không bao giờ làm; ghi 2 chủ đề dự phòng vào #13 (D7: "Tội phạm ngớ ngẩn", "Luật lạ có thật").

## Tiêu chí nghiệm thu
- [x] Không còn trường `<…>` ở mục 1–8 (Bible 1.0, Giám đốc chốt D1 ngày 2026-11-13)
- [x] 3 kịch bản thử qua `scene_script.py check`; Brand Guard ≥ 4 cho ≥ 2/3 (sau T029)
  (14/11, workflow Server check `brand-guard` trên server: brief 1 đạt 5/5, brief 2 đạt 4/5, brief 3 lỗi hợp đồng
  phản hồi reviewer; kết quả trên #82)
- [x] Không có bí mật trong file

## Ghi chú
Người làm: Giám đốc. Nháp đề xuất có trong plan.

Không còn phụ thuộc vòng: T029 đã xong (bộ kiểm tra có sẵn), nên 3 kịch bản thử chạy bằng `scene_script.py check` và Brand Guard của T029 ngay khi Bible chốt.

Nguồn: `plans/261110-2211-storytelling-channel-direction/phase-00-decisions-and-bible.md`.

Bộ 3 brief + kịch bản thử: [plans/261113-1654-t027-test-scripts/](../plans/261113-1654-t027-test-scripts/) —
cả 3 qua `scene_script.py check`; điểm Brand Guard thật chờ chấm trên server (xem README trong thư mục).
