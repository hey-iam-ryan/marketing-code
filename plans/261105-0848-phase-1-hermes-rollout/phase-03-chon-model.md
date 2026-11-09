---
phase: 3
title: "Chọn model cho Hermes"
status: pending
priority: P1
effort: "2-3h"
dependencies: []
---

# Phase 03: Chọn model cho Hermes (B3)

## Mục tiêu
Chọn trên OpenRouter 1 model `:free` chính và 1 model `:free` dự phòng thứ hai. Cả hai đều phải gọi được công cụ và có ngữ cảnh từ 64K trở lên. Ghi tên sẵn 1 model trả phí rẻ để dùng khi nâng trần, nhưng **không cấu hình** cho Hermes gọi (Q1).

Có thể làm ngay trên bất kỳ máy nào có key OpenRouter (A4 đã xong), không cần chờ phase 02.

## Tiêu chí chọn
| Tiêu chí | Ngưỡng | Cách đo |
|---|---|---|
| Function calling | Bắt buộc | Model trả về `tool_calls` đúng schema trong lệnh thử |
| Ngữ cảnh | Từ 64K token | Trường `context_length` ở `GET https://openrouter.ai/api/v1/models` |
| Tiếng Việt | Hiểu lệnh, trả lời tự nhiên | 3 lệnh mẫu tiếng Việt, Ryan chấm đạt hoặc không đạt |
| Ổn định | Không lỗi 429/5xx trong 5 lần gọi, mỗi lần cách 10 giây | Đếm mã lỗi |
| Lưu prompt | Ghi chú nếu nhà cung cấp lưu prompt | Trang của model trên OpenRouter |

## Các bước
1. Lọc ứng viên từ danh sách model: giữ model có hậu tố `:free`, có `tools` trong `supported_parameters` và `context_length` từ 65536 trở lên. Chọn 3 ứng viên.
2. Gọi thử từng ứng viên bằng một request có `tools`, khai báo một hàm giả `create_issue(title, labels)`, với lệnh tiếng Việt "Tạo thẻ test cho kênh VN". Không để key lọt vào lịch sử shell: nhập bằng `read -rs OPENROUTER_API_KEY && export OPENROUTER_API_KEY`.
3. Ghi kết quả từng ứng viên thành bảng trong Issue #2. Không dán response có dữ liệu nhạy cảm.
4. Chốt ba tên: model chính, model `:free` dự phòng, và model trả phí rẻ (chỉ ghi tên).
5. Trên server, điền `HERMES_INFERENCE_MODEL=<model chính>` vào `~/marketing-deploy/shared/settings.env`.
6. Trên trang OpenRouter, xác nhận số dư là 0 USD. Nếu có tùy chọn giới hạn chi cho key thì đặt bằng 0. Việc kiểm chứng tiếp ở phase 04.

## Kiểm tra
- Issue #2 có bảng so sánh 3 ứng viên theo đủ 5 tiêu chí.
- `grep -E '^HERMES_INFERENCE_MODEL=[^[:space:]#]+' ~/marketing-deploy/shared/settings.env` có kết quả. `deploy.sh` cũng kiểm tra đúng điều kiện này.
- Dashboard OpenRouter ghi chi phí 0 USD sau khi thử.

## Rủi ro
- Hạn mức 50 request/ngày dùng chung với việc thử. Giới hạn phase này khoảng 30 request (3 ứng viên × (1 thử tool + 3 lệnh tiếng Việt + 5 lần đo ổn định) = 27) để dành phần còn lại cho phase 05. Nên làm vào một ngày khác với phase 05.

## Tiêu chí xong
- [ ] B3 đã tick trong #12, kết quả ghi trong #2.
