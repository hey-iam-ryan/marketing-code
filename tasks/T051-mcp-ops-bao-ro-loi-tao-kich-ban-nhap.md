---
id: T051
title: "MCP Ops báo rõ lỗi tạo kịch bản nháp và nhận content_id"
stream: S4
issue: 253
status: xong
wait: []
---
## Mục tiêu và đầu ra
Hermes gọi `create_script_draft` với brief mẫu nhưng chỉ nhận "Brief hoặc kịch bản không hợp lệ"
nên không biết lỗi ở brief, schema hay model; gọi bằng `content_id` thì báo không tìm thấy brief.
Trả lỗi theo giai đoạn kèm trường hoặc mã lỗi an toàn, báo số request model đã dùng và hạn mức
ngày đã trừ, nhận `content_id` khi chỉ một brief khớp, và liệt kê file brief bị bỏ qua kèm lý do.

## Tiêu chí nghiệm thu
- [x] Lỗi `create_script_draft` có `stage`, `detail` an toàn và vẫn giữ khóa `error`.
- [x] Mọi lỗi của `create_script_draft` báo `requests` và `quota_consumed`; lỗi trước lời gọi model hoàn lượt.
- [x] `brief_id` nhận `content_id` khi chỉ một brief khớp; nhiều brief khớp thì lỗi liệt kê các `brief_id`.
- [x] `list_briefs` trả thêm `skipped_files` gồm tên file và lý do ngắn.
- [x] Lỗi chỉ chứa chữ cố định, tên trường/đường dẫn finding và số đếm; URL hay câu lệnh trong brief không lọt vào lỗi.
- [x] Hoàn lượt hạn mức lỗi không thay lỗi gốc; báo thêm `quota_warning`.
- [x] Brief mẫu `templates/brief.example.yaml` tạo được draft với model giả; có test hồi quy.
- [x] README mô tả các trường lỗi MCP; unittest `services/ops` và `scripts` đạt.

## Ghi chú
Brief mẫu tự nó hợp lệ với `content.load_brief` và schema hiện tại; nguyên nhân Hermes không thấy
được lỗi là thông điệp gộp chung và việc dùng `content_id` thay `brief_id`. Lỗi chỉ chứa chữ cố
định, tên trường/đường dẫn finding và số đếm; không chép giá trị từ brief, kịch bản, model hay
Internet. Nếu hoàn lượt hạn mức thất bại, lỗi gốc được giữ và thêm `quota_warning`. Không đổi
luồng Dispatcher hay luồng duyệt.
