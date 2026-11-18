---
phase: 00
title: "Số liệu nền trước khi đổi"
status: pending
risk: low
---

# Phase 00: số liệu nền

## Mục tiêu
Chụp số liệu của mọi video đã đăng trước khi đổi prompt, trend hay giờ đăng. Mỗi PR sau so với mốc này.

## Bước
0. Dùng `ak-analytics` để chốt bộ KPI và mẫu báo cáo: chỉ số chính là tỉ lệ xem trung bình; chỉ số phụ là
   views 48 giờ và tỉ lệ vuốt qua (nếu có).
1. Từ Analyst (`services/ops/analyst`, đã thu views, `averageViewPercentage`, `averageViewDuration`,
   `subscribersGained`), lấy cho từng video: views 48 giờ đầu, tỉ lệ xem trung bình, thời lượng xem trung bình,
   giờ đăng, nguồn trend của thẻ.
2. "Viewed vs swiped away" hiện chỉ thấy trong YouTube Studio. Giám đốc hoặc orchestrator (qua trình duyệt của
   Giám đốc) ghi tay chỉ số này cho từng video mỗi tuần vào báo cáo. Kiểm lại tham chiếu Analytics API chính
   thức; nếu có thì để Analyst thu tự động.
3. Ghi báo cáo vào `plans/reports/` gồm trung vị và trung bình. Không đưa dữ liệu thô vào file được commit.

## Hiển thị trên Kanban
Thêm 3 dòng vào thẻ ghim "📊 Nút thắt 7 ngày" (Ops ghi `kanban-bottleneck.json` trong `reports.py`, kanban-mirror
hiển thị): tỉ lệ xem trung bình 7 ngày, views 48 giờ trung
vị, số video đã đăng trong tuần (viết tiếng Anh). Số liệu lấy từ Analyst qua volume `ops-status`, không gọi API
từ mirror.
- Trước khi làm: kiểm lại thẻ ghim còn tồn tại không. Lần kiểm sau deploy #362 không thấy nó ở cột Triage; nếu
  bị lưu trữ nhầm thì sửa mirror trước.
- Phần này là code (mirror + Analyst ghi snapshot), có test, làm bằng một PR nhỏ.

## Phân bố quốc gia người xem
Báo cáo nền ghi thêm tỉ lệ view theo quốc gia. Đây là căn cứ cho quyết định khung giờ Mỹ (câu hỏi 3 trong
`plan.md`).

## Lưu ý về cỡ mẫu
Hiện mới có khoảng 6 video hoàn tất. Báo cáo nền ghi rõ số video, và mọi so sánh sau này cần ít nhất 10 video
mỗi nhóm trước khi kết luận.

## Tiêu chí
Có báo cáo nền với ít nhất views 48 giờ và tỉ lệ xem trung bình cho từng video đã đăng.

## Kiểm tra
Chỉ đọc. Dùng Server check hoặc lệnh Analyst có sẵn; không đổi code.

## Nhân viên AI thay đổi trên server
Analyst ghi snapshot số liệu view; kanban-mirror hiện 3 dòng view trên thẻ ghim 📊.
