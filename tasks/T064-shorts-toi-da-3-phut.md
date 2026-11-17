---
id: T064
title: "[Ryan] Nâng giới hạn Shorts lên 3 phút"
stream: S4
issue: 315
status: xong
wait: []
---
## Mục tiêu và đầu ra
YouTube Shorts cho phép tối đa 3 phút; nâng giới hạn thời lượng từ 60 lên 180 giây ở mọi nơi
(QA gói, cổng kịch bản, lượt giọng Video Factory, prompt/checklist thẻ, Channel Bible và tài liệu).
Quyết định của Giám đốc ngày 17/11/2026, sau khi thẻ #307 (vn-0204, 116 giây) trượt QA gói với
`[QA-DURATION]`.

## Tiêu chí nghiệm thu
- [x] `MAX_SHORT_SECONDS` trong `services/ops/content/package_qa.py` là 180; test 116 giây đạt, 181 giây lỗi `QA-DURATION`
- [x] `MAX_TOTAL_SECONDS` trong `scripts/scene_script.py` là `{"short": 180.0}`; test kịch bản 170 giây đạt, 181 giây lỗi `BG-LENGTH`
- [x] Lượt giọng Video Factory dùng cùng giới hạn; test 170 giây đạt, 181 giây lỗi `too_long` với `limit_s: 180`
- [x] Prompt writer/checklist thẻ nói "tối đa 3 phút (ưu tiên 60–120 giây, chỉ dài hơn khi câu chuyện cần)"
- [x] Channel Bible, skill `truong-phong`, README Ops/Video Factory và `docs/video-factory-spec.md` cập nhật; change log thiết kế ghi quyết định 17/11/2026

## Ghi chú
Thẻ #307 (vn-0204) và #308 là ngữ cảnh. Không sửa `services/ops/approvals.py`.
