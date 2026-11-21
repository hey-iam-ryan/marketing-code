# Số liệu nền view trước khi đổi prompt, trend và lịch đăng (T079)

- Thời điểm chụp: **2026-11-21 03:21 UTC** (10:21 Asia/Saigon), Server check `analyst`, run
  [44860647198](https://github.com/hey-iam-ryan/marketing-code/actions/runs/44860647198), bản đang chạy
  `1ca1b5c`.
- Nguồn: `ANALYST_ENABLED=1`, `ANALYST_DB=/data/analyst.db`, mở `mode=ro`; probe không gọi API và không
  ghi DB. Bảng gốc từng video nằm trong Issue #381, không chép vào repo này.
- Mốc so sánh: báo cáo chỉ có số **tổng hợp** (trung vị/trung bình). Không có dữ liệu thô của YouTube
  trong tệp được commit.

## Số video

| Nhóm | Số video | Có mốc 24h | Có mốc 72h | Dùng để so sánh |
|---|---:|---:|---:|---|
| Kênh cũ, đăng 16–17/11 | 6 | 0 | 0 | Không: mọi snapshot `unavailable/unavailable`, YouTube không trả thống kê |
| Kênh mới, đăng 19–20/11 | 3 | 2 | 0 | Có: 3 video dùng được, nhưng mới 2 video có mốc 24h |
| **Tổng đã đăng trên YouTube** | **9** | **2** | **0** | **3 video dùng được** |

- Hàng đợi `youtube-main` cũng ghi `sent=9`, khớp với 9 video trong DB Analyst.
- Thẻ ghim tính **3** video "đã đăng trong 7 ngày" vì `views_section_from_env` bỏ video đã có snapshot
  nhưng chưa lần nào đọc được thống kê (6 video kênh cũ). Đây là số trên thẻ, không phải tổng số video
  đã đăng.
- Video đăng 20/11 04:35 chưa tới mốc 24h tại thời điểm chụp, nên chưa có snapshot.

## Chỉ số tổng hợp

| Chỉ số | Trung vị | Trung bình | Số video có số | Ghi chú |
|---|---:|---:|---:|---|
| Views 24h (thay cho 48h) | 0 | 0,0 | 2 | Analyst không có mốc 48h; dùng 24h, mốc kế tiếp là 72h |
| Tỉ lệ xem trung bình (`averageViewPercentage`) | — | — | 0 | YouTube Analytics trả `HTTP 403 accessNotConfigured` |
| Thời lượng xem trung bình (`averageViewDuration`) | — | — | 0 | Cùng lỗi Analytics |
| Quốc gia người xem | — | — | 0 | Analyst chưa thu dimension `country`; Analytics API cũng đang 403 |
| Viewed vs swiped away | — | — | 0 | Chỉ có trong YouTube Studio; **ghi tay** ở bảng dưới |
| Nguồn trend của thẻ | — | — | 0 | Không có trong DB Analyst; nguồn nằm ở thẻ nội dung/Issue gốc |

## Số Giám đốc ghi tay từ YouTube Studio (hàng tuần)

Cột `Viewed` và `Swiped away` là phần duy nhất phải nhập tay. Ghi theo `content_id`; không cần tiêu đề,
link hay mã video. Sáu dòng kênh cũ chỉ ghi nếu Studio còn hiển thị; ba dòng kênh mới là bắt buộc.

| content_id | Đăng (UTC) | Viewed (%) | Swiped away (%) | Ghi chú |
|---|---|---|---:|---|
| vn-0213 | 2026-11-19 13:56 | _chờ Giám đốc_ | _chờ Giám đốc_ | kênh mới, bắt buộc |
| vn-0214 | 2026-11-19 13:56 | _chờ Giám đốc_ | _chờ Giám đốc_ | kênh mới, bắt buộc |
| vn-0215 | 2026-11-20 04:35 | _chờ Giám đốc_ | _chờ Giám đốc_ | kênh mới, bắt buộc; chưa đủ 24h lúc chụp |
| vn-0201 | 2026-11-16 03:50 | _tùy chọn_ | _tùy chọn_ | kênh cũ, API không còn số |
| vn-0204 | 2026-11-17 03:22 | _tùy chọn_ | _tùy chọn_ | kênh cũ, API không còn số |
| vn-0205 | 2026-11-17 05:04 | _tùy chọn_ | _tùy chọn_ | kênh cũ, API không còn số |
| vn-0209 | 2026-11-17 08:11 | _tùy chọn_ | _tùy chọn_ | kênh cũ, API không còn số |
| vn-0210 | 2026-11-17 07:17 | _tùy chọn_ | _tùy chọn_ | kênh cũ, API không còn số |
| vn-0212 | 2026-11-17 08:30 | _tùy chọn_ | _tùy chọn_ | kênh cũ, API không còn số |

## Kết luận

**Chưa kết luận.** Ngưỡng của plan là **≥ 10 video mỗi nhóm**; hiện nhóm kênh mới có 3 video dùng được
(2 video có mốc 24h), nhóm kênh cũ có 0 video có số. Cả hai nhóm đều dưới ngưỡng, nên báo cáo này chỉ là
mốc so sánh, không nói thay đổi nào tốt hơn hay kém hơn.

## Luồng số liệu lên thẻ ghim (đã kiểm)

1. `services/ops/reports.py::views_section_from_env` đọc `ANALYST_DB` chỉ đọc và trả khối `views` gồm
   `published`, `avg_view_percentage`, `avg_view_percentage_videos`, `median_views_24h`,
   `views_24h_videos`.
2. `BottleneckSnapshotWriter` ghi khối đó vào `kanban-bottleneck.json` (ghi nguyên tử, tối đa 15 phút/lần).
3. `services/kanban-mirror/mirror.py::_summary_view_lines` hiện đúng ba dòng tiếng Anh dưới mục
   `**Views (7 days):**`: average % watched, median views at 24h, videos published.
4. Test: `services/ops/test_reports.py::ViewsSectionTest` (3 test: số liệu, thiếu DB, bộ ghi) và
   `services/kanban-mirror/test_mirror.py::SummaryViewLinesTest` (2 test: ba dòng, thiếu số thì "no data
   yet").

**Kiểm thẻ ghim trước khi làm:** Server check `hermes-kanban` lúc 03:18 21/11 (run
[44860351620](https://github.com/hey-iam-ryan/marketing-code/actions/runs/44860351620), bản `1ca1b5c`)
thấy board `phong-marketing` có **0 thẻ đang mở, 13 thẻ đã lưu trữ** — thẻ ghim không còn hiển thị. Fix
tạo lại thẻ sau khi bị lưu trữ đã có trong `449468e`; Server check lúc 05:47 21/11 (run
[44872430139](https://github.com/hey-iam-ryan/marketing-code/actions/runs/44872430139)) thấy **1 thẻ ở
triage, 13 thẻ đã lưu trữ**. Probe chỉ in số lượng, không in tiêu đề thẻ, nên bước xác nhận tiêu đề vẫn
là việc của người mở dashboard.

## Ranh giới với T072

Prompt `analyst/proposals.py` (kể cả khối ràng buộc) **đã sang tiếng Anh** trong `2ca9d2d`, đúng như
bảng "Ranh giới file trong tuần" của plan: `analyst/proposals.py` thuộc T079, không thuộc T072. T072
đã ghi rõ điều này ở tiêu chí thứ 5. Không có thay đổi prompt nào khác trong PR này; test
`services/ops/analyst/test_proposals.py::EnglishPromptTest` giữ nguyên các ràng buộc (dữ liệu không đáng
tin, không sửa tệp, không tự đăng, ≥ 3 video, schema JSON).

## Việc còn lại

- **Giám đốc:** nhập `Viewed` / `Swiped away` cho ba video `vn-0213`, `vn-0214`, `vn-0215` vào bảng trên
  (và sáu video kênh cũ nếu Studio còn hiện).
- **Max:** bật YouTube Analytics API cho kênh mới trong Google Cloud; hiện tại mọi lượt Analytics trả
  `HTTP 403 accessNotConfigured`, nên chưa có % xem và thời lượng xem.
- **Analyst (T023):** thêm dimension `country` cho báo cáo nền; hiện DB Analyst không có trường này.
- **Analyst (T023/T079 sau):** đọc `prompt_version` từ manifest gói (T072 đã ghi trường này) để tách
  nhóm theo prompt; DB Analyst hiện chưa có cột này nên báo cáo nền chưa so được nhóm prompt cũ/mới.
- **Khi đủ mẫu:** chạy lại đúng báo cáo này sau khi mỗi nhóm có ≥ 10 video; chỉ lúc đó mới kết luận
  thay đổi prompt/trend/lịch có làm tăng view hay không.
