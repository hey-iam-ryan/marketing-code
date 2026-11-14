---
id: T042
title: "LLM motion thiết kế cảnh đa dạng: hướng dẫn thiết kế và thành phần chuyển động trong kit"
stream: S2
status: dang-lam
wait: []
---
## Mục tiêu và đầu ra
Ở T028, composition do LLM `motion` viết gần giống preset: prompt chỉ có quy tắc kỹ thuật và kit thiếu thành phần
chữ chuyển động. Thêm hướng dẫn thiết kế vào prompt (chọn mẫu cảnh theo `visual_type`, đổi bố cục giữa các cảnh,
nhấn số/năm/tên riêng, vùng an toàn của Shorts) và thành phần CSS thuần trong kit để video khác preset rõ rệt.

## Tiêu chí nghiệm thu
- [ ] `MOTION_SYSTEM_PROMPT` có mục hướng dẫn thiết kế; test kiểm các ý chính và giữ quy tắc bảo mật/kỹ thuật cũ
- [ ] Kit có thêm thành phần chuyển động thuần CSS (chữ hiện từng từ, gạch nhấn, thanh tiến độ cảnh) và mẫu cảnh mới; mọi mẫu qua `static_check`
- [ ] Kit gửi vào prompt vẫn nhỏ (test chặn kích thước) để model free không tràn ngữ cảnh
- [ ] Test dùng LLM giả; chạy đủ unittest `services/video-factory` và `services/ops`
- [ ] Dựng lại kịch bản T028 trên server bằng model `MODEL_MOTION`, Giám đốc thấy video khác preset

## Ghi chú
Không sửa `kit/styles.css`, `kit/README.md`, `worker.py` (PR #182 đang sửa). Phát sinh từ T028 (#80) và T010 (#18).
