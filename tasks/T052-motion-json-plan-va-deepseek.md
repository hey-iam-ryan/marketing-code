---
id: T052
title: "Motion: kế hoạch cảnh JSON + HTML tự do, chạy OpenCode Go deepseek-v4.1-flash"
stream: S2
issue: 265
status: dang-lam
wait: []
---
## Mục tiêu và đầu ra
Bước motion hiện để LLM viết tay cả `composition.html` (một lần gọi, tối đa 8000 token, prompt
gửi kèm toàn bộ kit), nên dễ trượt kiểm tra tĩnh, tốn token và các cảnh hay giống nhau. Chuyển
sang **kế hoạch cảnh JSON**: mỗi cảnh chọn template kit kèm biến thể bố cục và nội dung chữ,
rồi code dựng HTML một cách xác định. Cảnh đánh dấu `custom` vẫn được viết HTML tự do và đi
qua kiểm tra/sửa như trước. Vai trò `motion` chạy được trên OpenCode Go (`deepseek-v4.1-flash`).
Kế hoạch chi tiết: [`plans/261115-1800-motion-json-plan-deepseek/plan.md`](../plans/261115-1800-motion-json-plan-deepseek/plan.md).

## Tiêu chí nghiệm thu
- [x] `MOTION_LLM_PROVIDER` (`openrouter` mặc định | `opencode-go`) chọn provider cho vai trò `motion`; `MODEL_MOTION=deepseek-v4.1-flash` chạy qua OpenCode Go với JSON mode; biến này đi qua deploy vào `ops.env`
- [x] Video Factory có bộ dựng cảnh xác định từ JSON (10 template kit, mỗi template 2–3 biến thể bố cục), escape mọi chữ, HTML dựng ra luôn đạt `static_check`
- [x] Motion gửi prompt JSON gọn (danh mục template + slot, không dump toàn bộ kit), parse/validate kế hoạch, dựng cảnh template bằng code; cảnh `custom` viết HTML tự do, kiểm tra và sửa tối đa 2 lần, còn lỗi thì preset
- [x] Kế hoạch không hợp lệ (JSON hỏng, id/template/slot sai) được sửa một lần, vẫn hỏng thì cảnh đó dùng preset; hết hạn mức thì không ghi file dở như trước
- [x] `render.request`/`report.json` ghi số cảnh template/custom/preset; test với LLM giả; unittest `services/ops`, `services/video-factory`, `scripts` đều đạt
- [ ] Render thử trên server bằng deepseek-v4.1-flash, Giám đốc xem video thấy cảnh đa dạng hơn bản trước

## Ghi chú
Không đổi giao thức `render.request` giữa Ops và Video Factory ngoài các trường thống kê thêm.
Đổi provider trên server cần đặt repo variable `MOTION_LLM_PROVIDER=opencode-go`,
`MODEL_MOTION=deepseek-v4.1-flash` và secret `OPENCODE_API_KEY` (chủ dự án làm).
