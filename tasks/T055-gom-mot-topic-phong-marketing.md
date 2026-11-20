---
id: T055
title: "[Max] Gom mọi trao đổi về một topic và Trưởng phòng nói như trưởng phòng"
stream: S4
issue: 287
status: cho-duyet
wait: [T054, T056]
---
## Mục tiêu và đầu ra
Một topic "Phòng Marketing" cho tin Hermes, kịch bản nháp, yêu cầu duyệt (ghim), báo cáo sáng và lời nhân viên. Phần lớn là cấu hình và skill. Chi tiết: `phase-02-single-topic.md` của plan phòng ban sống.

## Tiêu chí nghiệm thu
- [x] Yêu cầu duyệt trả lời vào chuỗi của đúng video và được ghim
- [x] `skills/truong-phong/` và `infra/hermes/SOUL.md`: giới thiệu nhân viên, giao việc như trưởng phòng, vẫn không tự duyệt
- [x] Cấu hình hai topic cũ vẫn chạy; hướng dẫn chuyển trong README
- [ ] Một video thử đi trọn trong một topic trên server

## Ghi chú
Chia việc theo `plans/261116-1101-living-marketing-department/team-split.md`.
Code và tài liệu xong: công tắc `TELEGRAM_SINGLE_TOPIC_THREAD_ID` (tùy chọn chat id) gom
duyệt/báo cáo/nháp lời nhân viên về một topic; để trống thì hai topic cũ chạy y như trước.
Tiêu chí cuối (chạy thật một video trong một topic) do orchestrator làm trên server sau khi
bật biến và deploy.
