---
id: T084
title: "Kết quả Đạo diễn dựng trên tab Pipeline của dashboard Hermes"
stream: S3
status: dang-lam
wait: []
---
## Mục tiêu và đầu ra
Đạo diễn dựng (T070) đã chạy trên production nhưng dashboard chỉ hiện một dòng "Edit direction" với chuỗi
chung chung. Feed `dispatcher-activity.json` thêm khối `director` cho mỗi job (đọc từ `director.json` trong
thư mục gói, theo kiểu cộng thêm, giữ `version: 1`), và tab Pipeline hiển thị: trạng thái lượt
(ok/changed/skipped/reverted), số cảnh đã xem/đã chỉnh, nhãn lỗi trình tự kèm số lần, model, prompt_version,
lý do bỏ qua và thời điểm.

## Tiêu chí nghiệm thu
- [ ] Feed có `director` (chỉ trường đã làm sạch, nhãn lỗi thuộc danh mục đóng, không đường dẫn tuyệt đối hay nội dung Internet); thiếu/hỏng `director.json` thì không có khối, không làm hỏng feed; tính vào ngân sách byte của feed
- [ ] Tab Pipeline: thẻ video có huy hiệu Đạo diễn; tab Steps/Checks hiện chi tiết lượt; feed cũ không có `director` vẫn hiển thị như trước
- [ ] Test Ops (feed) và test plugin (API + model JS) đạt; `kanban-mirror` vẫn đọc được feed
- [ ] Sau deploy, một video có Đạo diễn hiện đúng trên dashboard

## Ghi chú
Chỉ đọc; không đổi luồng Đạo diễn, không gọi LLM thêm. Làm sau T078 (feed `steps`/`gates`).
