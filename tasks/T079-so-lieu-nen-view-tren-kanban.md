---
id: T079
title: "[Vuong] Số liệu nền view và 3 dòng view trên thẻ ghim Kanban"
stream: S2
issue: 381
status: xong
wait: []
---
## Mục tiêu và đầu ra
Chụp số liệu nền của mọi video đã đăng (views 48 giờ, tỉ lệ xem trung bình, thời lượng xem, quốc gia; "viewed vs swiped" ghi tay từ Studio), thêm 3 dòng view tiếng Anh vào thẻ ghim "📊 Nút thắt 7 ngày", và đọc `prompt_version` để tách nhóm khi so sánh.

Chi tiết: `plans/261118-0946-english-ui-skills-trends-schedule/phase-00-baseline-metrics.md`.

## Tiêu chí nghiệm thu
- [x] Báo cáo nền trong `plans/reports/` ghi rõ số video; so sánh chỉ kết luận khi mỗi nhóm ≥ 10 video
- [x] Kiểm thẻ ghim còn tồn tại trước khi làm; số liệu qua `reports.py` → `kanban-bottleneck.json` → mirror
- [x] Prompt `analyst/proposals.py` sang tiếng Anh cùng khối ràng buộc (không nằm trong T072)

## Ghi chú
Tuần làm việc 19–25/11/2026 theo `plans/261118-0946-english-ui-skills-trends-schedule/plan.md` (mục "Chia việc 1 tuần" và "Ranh giới file trong tuần").

Tiến độ 21/11:

- Báo cáo nền: `plans/reports/baseline-views-261121.md`, chụp 21/11 03:21 UTC bằng Server check `analyst`
  (run [44860647198](https://github.com/hey-iam-ryan/marketing-code/actions/runs/44860647198), bản `1ca1b5c`):
  9 video YouTube đã đăng, 3 video dùng được (2 video kênh mới có mốc 24h, views trung vị 0), 6 video kênh cũ
  không còn thống kê. Mỗi nhóm dưới 10 video nên báo cáo **không kết luận**. Cột `Viewed`/`Swiped away` ghi tay
  từ YouTube Studio còn trống, có bảng theo `content_id` cho Giám đốc.
- Thẻ ghim: Server check `hermes-kanban` 03:18 (run
  [44860351620](https://github.com/hey-iam-ryan/marketing-code/actions/runs/44860351620)) thấy 0 thẻ mở, 13 thẻ
  đã lưu trữ; fix `449468e` tạo lại thẻ sau archive, và check 05:47 (run
  [44872430139](https://github.com/hey-iam-ryan/marketing-code/actions/runs/44872430139)) thấy 1 thẻ ở triage,
  13 thẻ đã lưu trữ. Probe chỉ đếm, không in tiêu đề thẻ.
- Luồng số liệu: `reports.views_section_from_env` → `BottleneckSnapshotWriter` →
  `kanban-bottleneck.json` → `mirror._summary_view_lines`; test `test_reports.py::ViewsSectionTest` và
  `test_mirror.py::SummaryViewLinesTest`.
- Prompt `analyst/proposals.py` và khối ràng buộc đã sang tiếng Anh từ `2ca9d2d` (Refs #381), test
  `test_proposals.py::EnglishPromptTest`; đúng ranh giới, không thuộc T072.
- Còn phụ thuộc bên ngoài: Giám đốc nhập `Viewed`/`Swiped away`; Max bật YouTube Analytics API (hiện trả
  `HTTP 403 accessNotConfigured`), nên % xem và thời lượng xem chưa có. Analyst chưa thu `country` và chưa
  có cột `prompt_version` trong DB nên chưa tách nhóm theo prompt.
