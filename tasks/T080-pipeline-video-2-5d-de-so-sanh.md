---
id: T080
title: "[Vuong] Pipeline video 2.5D chỉ để so sánh nội bộ với Video Factory"
stream: S2
issue: 394
status: xong
wait: []
---
## Mục tiêu và đầu ra
Thêm service `services/video-2-5d` (container riêng, profile compose `video-2-5d`, GPU1) dựng
MP4 1080x1920 30 fps kiểu 2.5D từ cùng gói Video Factory đã `render.done`, kèm
`scripts/compare_video_pipelines.py` xuất `video-2-5d.mp4`, `video-factory.mp4`,
`side-by-side.mp4`, `compare.json` và `compare.md` trong
`shared/compare/<content_id>/`.

Chi tiết: `plans/261118-2124-video-2-5d-compare/plan.md` và các phase 01–04 cùng thư mục.

## Tiêu chí nghiệm thu
- [x] Image build được, chạy Blender headless trên GPU1 không mạng; EEVEE báo `EGL_BAD_MATCH` nên dùng Cycles CUDA và ghi lý do trong báo cáo spike
- [x] Render một gói thật ra đúng 1080x1920 30 fps, lệch audio–hình ≤ 0,2 giây, gói gốc không đổi hash
- [x] Lệnh so sánh tạo đủ 5 file, báo cáo thời gian dựng, VRAM/RAM đỉnh, dung lượng, fps và độ phân giải; `report.json`/`compare.json` có `internal_comparison_only: true`
- [x] Unit test service và script so sánh chạy trong CI; `README` ghi nguồn bộ script gốc và giới hạn giấy phép
- [x] Chạy lại lượt so sánh cuối trên `vn-0201` và lưu báo cáo vào `plans/261118-2124-video-2-5d-compare/reports/`

## Ghi chú
Chỉ so sánh nội bộ, **không đăng**: bộ script gốc của bên thứ ba không kèm giấy phép.
Không nối vào Ops/`render.request`, luồng duyệt hay Publisher. Profile mặc định tắt nên
`compose up` hiện có không build service mới.
