---
id: T042
title: "LLM motion thiết kế cảnh đa dạng: hướng dẫn thiết kế và thành phần chuyển động trong kit"
stream: S2
issue: 193
status: xong
wait: []
---
## Mục tiêu và đầu ra
Ở T028, composition do LLM `motion` viết gần giống preset: prompt chỉ có quy tắc kỹ thuật và kit thiếu thành phần
chữ chuyển động. Thêm hướng dẫn thiết kế vào prompt (chọn mẫu cảnh theo `visual_type`, đổi bố cục giữa các cảnh,
nhấn số/năm/tên riêng, vùng an toàn của Shorts) và thành phần CSS thuần trong kit để video khác preset rõ rệt.

## Tiêu chí nghiệm thu
- [x] `MOTION_SYSTEM_PROMPT` có mục hướng dẫn thiết kế; test kiểm các ý chính và giữ quy tắc bảo mật/kỹ thuật cũ
- [x] Kit có thêm thành phần chuyển động thuần CSS (chữ hiện từng từ, gạch nhấn, thanh tiến độ cảnh) và mẫu cảnh mới; mọi mẫu qua `static_check`
- [x] Kit gửi vào prompt vẫn nhỏ (test chặn kích thước) để model free không tràn ngữ cảnh
- [x] Test dùng LLM giả; chạy đủ unittest `services/video-factory` và `services/ops`
- [x] Dựng lại kịch bản T028 trên server bằng model `MODEL_MOTION`, Giám đốc thấy video khác preset
  (gói `t028-0003` ngày 14/11, sau PR #192: 2 request, 1 lần sửa, 0 cảnh preset, dựng 294 s; Giám đốc xác nhận khác preset)

## Ghi chú
Không sửa `kit/styles.css`, `kit/README.md`, `worker.py` (PR #182 đang sửa). Phát sinh từ T028 (#80) và T010 (#18).
