---
id: T081
title: "Đa dạng nguồn chuyện uy tín, giảm phụ thuộc Wikipedia"
stream: S2
issue: 418
status: dang-lam
wait: []
---
## Mục tiêu và đầu ra
Ứng viên `stories`/`cards` đến từ nhiều nguồn uy tín thuộc nhiều lĩnh vực (tin quốc tế, khoa học
và khám phá, lịch sử và văn hóa, báo Việt Nam) thay vì bám Wikipedia. Wikipedia chiếm khoảng 20%
ứng viên. Tin RSS thiếu nguồn đối chiếu được tra thêm GDELT DOC 2.0 API, bỏ site UGC/thông cáo.

Chi tiết: `plans/261119-1543-diversify-story-sources/plan.md` và các phase 01–03 cùng thư mục.

## Tiêu chí nghiệm thu
- [x] Danh mục mặc định có ít nhất 20 feed đã kiểm sống, xen kẽ theo nhóm và xoay theo ngày
- [x] Với `--limit 10` có tối đa 2 ứng viên Wikipedia, Wikipedia chỉ lấp chỗ trống khi thiếu tin báo
- [x] Tin RSS không có cặp trong pool được tra GDELT; kết quả chỉ thành bằng chứng khi khớp tiêu đề, khác tên miền, không bị chặn và không thuộc danh sách UGC
- [x] Lỗi GDELT hoặc tìm kiếm Wikipedia chỉ là cảnh báo, không làm mất bằng chứng khác; `STORY_GDELT_ENABLED=0` quay về hành vi cũ
- [x] Planner không loại ứng viên từ feed mới
- [ ] Chạy thật `stories --limit 10 --top 5` trước merge và sau deploy, ghi phân bố nguồn vào Issue

## Ghi chú
Giữ điều kiện mỗi tình tiết có ít nhất 2 nguồn khác tên miền và danh sách chặn của
`content/policy.py`; không thêm allow-list. Nguồn trend thuộc T074.
