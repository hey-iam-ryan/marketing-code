---
id: T081
title: "Đa dạng nguồn chuyện uy tín, giảm phụ thuộc Wikipedia"
stream: S2
issue: 418
status: xong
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
- [x] Chạy thật `stories --limit 10 --top 5` trước merge và sau deploy, ghi phân bố nguồn vào Issue

## Ghi chú
Giữ điều kiện mỗi tình tiết có ít nhất 2 nguồn khác tên miền và danh sách chặn của
`content/policy.py`; không thêm allow-list. Nguồn trend thuộc T074.

Tiến độ 21/11: tiêu chí chạy thật đã có đủ số đo trước và sau trong Issue #418, không cần
chạy lại hoặc deploy thêm.

| Lượt | Bản chạy | Kết quả | Top 5 theo tên miền nguồn |
|---|---|---|---|
| Trước khi đổi | Server check `trends` run 44494973009, `f63161b` | thoát 0 sau 130 s; 10 ứng viên, bỏ 5 | en.wikipedia.org 2, theguardian.com 1, bbc.co.uk 1, asiaone.com 1 |
| Sau deploy PR #417 | run 44498839895, `a948d41` | thoát 0 sau 170 s; 10 ứng viên, bỏ 2 | dw.com, atlasobscura.com, aljazeera.com, bbc.co.uk, livescience.com; **0 Wikipedia**, 4 nhóm nguồn |
| Sau deploy PR #426 | run 44577495399 | thoát 1; cả 10 bị loại ở bước model | nguyên nhân là model OpenRouter free, không phải nguồn |
| Sau deploy PR #430 (OpenCode Go) | run 44587401414 | thoát 0 sau 232 s; 10 ứng viên, bỏ 4 | nasa.gov, livescience.com, theconversation.com, npr.org, Wikipedia (1/5 = 20%) |
| Bản đang chạy `1ca1b5c` | Server check `trends` run 44873796858, 2026-11-21 06:08 UTC | thoát 0 sau 240 s; 10 ứng viên, bỏ 6, còn 4 qua kiểm chứng | popsci.com, theguardian.com, thanhnien.vn, aljazeera.com; **0 Wikipedia**, 4 tên miền |

Kết luận: phân bố trước/sau đã ghi trong Issue #418; bản đang chạy có **0 Wikipedia** trong nhóm
qua kiểm chứng và 4 tên miền, đạt mục tiêu "khoảng 20%" và trần 2 ứng viên Wikipedia trong 10.
PR này chỉ ghi bằng chứng và đóng task, không đổi code và không deploy.
