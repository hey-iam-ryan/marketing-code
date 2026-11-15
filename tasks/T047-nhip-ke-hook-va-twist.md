---
id: T047
issue: 216
title: "Nhịp kể: hook 3 giây, twist trước giây 15, đổi cảnh 2–4 giây"
stream: S2
status: xong
wait: []
---
## Mục tiêu và đầu ra
Kịch bản và cảnh dựng chưa có nhịp của Shorts kể chuyện. Thêm tiêu chí nhịp vào Brand Guard và prompt
viết kịch bản, và yêu cầu đổi cảnh 2–4 giây vào prompt motion, để video cuốn hơn mà không cần công cụ mới.

## Tiêu chí nghiệm thu
- [x] Brand Guard chấm có hook trong 3 giây đầu và twist trước giây 15; thiếu thì trừ điểm kèm lý do
- [x] Prompt viết kịch bản nêu hướng dẫn nhịp của pipeline cho hook và twist, theo đúng khung kể chuyện
- [x] Prompt motion yêu cầu đổi cảnh mỗi 2–4 giây và đa dạng kiểu cảnh; kit gửi vào prompt vẫn nhỏ
- [x] Test với LLM giả; chạy đủ unittest `services/ops`
- [x] ~~Ba kịch bản thử mới đạt Brand Guard, Giám đốc thấy nhịp nhanh hơn~~ → chuyển sang T035 theo quyết định của Giám đốc ngày 2026-11-15

## Ghi chú
Theo lời khuyên nâng chất lượng video ngày 2026-11-14.
